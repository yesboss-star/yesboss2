"""Phase 3: look at the documents a person uploaded and *suggest* which dashboard pack fits their work.

The rules that matter:

  * It only ever suggests. The suggestion is saved on the team member as ``dashboard_suggestion`` (status "suggested")
    and does nothing until the owner approves it. It never touches an owner's own choice (``dashboard_profile``).
  * It only reads the person's OWN uploaded documents (``documents.user_id`` is the uploader).
  * A suggestion carries a confidence, a one-sentence reason and a short quote from the document as evidence. The quote
    is checked against the document's text; one that is not really in the document is dropped and the confidence is
    capped, so an invented quote can never make a suggestion look strong.
  * Only the extracted result is kept (pack, confidence, a quote of at most 200 characters, the file name). The
    document text itself is not copied anywhere.
  * If the AI is unavailable or answers badly, a plain word-count fallback is used and labelled as such.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta
from typing import Any

from .dashboard_profiles import PACKS, resolve_profile

logger = logging.getLogger("yesboss.pack_suggestion")

MAX_DOCS = 6
EXCERPT_CHARS = 1500
MAX_EVIDENCE = 200
MIN_CONFIDENCE = 0.4           # below this, nothing is suggested at all
UNVERIFIED_CAP = 0.5           # the most confidence a suggestion can have when its quote could not be found
RETRY_AFTER = timedelta(minutes=10)

_PACK_WORDS: dict[str, re.Pattern[str]] = {
    "sales": re.compile(r"\b(?:lead|leads|prospect\w*|pipeline|quotation|quote|proposal|deal|deals|closing|crm|client visit|customer acquisition|target achieved|revenue target|follow[- ]?up call|cold call\w*|conversion)\b", re.I),
    "finance": re.compile(r"\b(?:invoice\w*|ledger|reconcil\w+|gst|tds|balance sheet|profit and loss|p&l|accounts (?:payable|receivable)|payable|receivable|journal entr\w+|trial balance|audit|bank statement|expense\w*|cash ?flow|budget)\b", re.I),
    "hr": re.compile(r"\b(?:recruit\w*|candidate\w*|interview\w*|onboarding|payroll|attendance|leave (?:policy|balance|request)|appraisal|job description|offer letter|employee (?:handbook|engagement)|resume|cv|joiner\w*|attrition)\b", re.I),
}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def gather_documents(db, org_id: str, uid: str) -> list[dict[str, Any]]:
    """The person's most recent documents, trimmed down to what a classifier needs."""
    if not uid:
        return []
    out = []
    for d in db.documents.find({"org_id": org_id, "user_id": uid}).sort("created_at", -1).limit(MAX_DOCS):
        text = str(d.get("text") or "")
        insights = d.get("insights") or {}
        if not text.strip() and not insights.get("summary"):
            continue
        out.append({
            "filename": str(d.get("filename") or "document"),
            "category": str(insights.get("document_category") or d.get("file_type") or ""),
            "summary": str(insights.get("summary") or "")[:400],
            "text": text,
            "excerpt": re.sub(r"\s+", " ", text).strip()[:EXCERPT_CHARS],
        })
    return out


def keyword_suggestion(docs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Count pack-specific words across the documents. Crude, but honest, and it needs no AI."""
    scores = {pack: 0 for pack in _PACK_WORDS}
    best_doc: dict[str, tuple[int, dict[str, Any]]] = {}
    for d in docs:
        blob = f"{d['filename']} {d['summary']} {d['text'][:20000]}"
        for pack, pattern in _PACK_WORDS.items():
            n = len(pattern.findall(blob))
            scores[pack] += n
            if n > best_doc.get(pack, (0, d))[0]:
                best_doc[pack] = (n, d)
    total = sum(scores.values())
    if total < 5:
        return None
    pack = max(scores, key=lambda p: scores[p])
    share = scores[pack] / total
    if share < 0.6:          # a tie or a near-tie is "unclear", not a guess
        return None
    doc = best_doc[pack][1]
    match = _PACK_WORDS[pack].search(doc["text"])
    quote = ""
    if match:
        a = max(0, match.start() - 60)
        quote = re.sub(r"\s+", " ", doc["text"][a:match.end() + 100]).strip()[:MAX_EVIDENCE]
    return {"pack": pack, "confidence": round(min(0.75, 0.35 + share * 0.45), 2), "evidence": quote or None,
            "reason": f"The documents mention {PACKS[pack].lower()} terms {scores[pack]} times.", "file": doc["filename"], "source": "keywords"}


def _prompt(docs: list[dict[str, Any]]) -> str:
    parts = []
    for i, d in enumerate(docs, 1):
        parts.append(f"[Document {i}] file: {d['filename']}\ncategory: {d['category']}\nsummary: {d['summary']}\nstart of text: {d['excerpt']}")
    return (
        "You decide which work dashboard fits one employee, judging ONLY from the documents they uploaded.\n"
        'Dashboards: "sales" (leads, pipeline, deals, revenue), "finance" (invoices, ledgers, reconciliation, tax, collections), '
        '"hr" (hiring, interviews, payroll, attendance, onboarding), "generic" (none of these fit, or it is unclear).\n'
        "Rules: pick generic when unsure. Never guess from the file name alone. The evidence must be a SHORT exact quote "
        "(max 150 characters) copied from the text above.\n"
        'Reply with JSON only: {"pack": "...", "confidence": 0.0-1.0, "reason": "one sentence", "evidence": "exact quote", "document": 1}\n\n'
        + "\n\n".join(parts)
    )


def _parse(raw: str) -> dict[str, Any] | None:
    match = re.search(r"\{.*\}", str(raw or ""), re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def verify_suggestion(data: dict[str, Any], docs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Turn the AI's answer into a safe suggestion, or None. The quote must really be in a document."""
    pack = str(data.get("pack") or "").strip().lower()
    if pack not in PACKS or pack == "generic":
        return None
    try:
        confidence = float(data.get("confidence"))
    except (TypeError, ValueError):
        return None
    confidence = max(0.0, min(1.0, confidence))
    quote = re.sub(r"\s+", " ", str(data.get("evidence") or "")).strip()[:MAX_EVIDENCE]
    found_in = None
    if len(quote) >= 12:
        for d in docs:
            if _norm(quote) in _norm(d["text"]):
                found_in = d
                break
    if not found_in:
        quote = ""
        confidence = min(confidence, UNVERIFIED_CAP)
    if confidence < MIN_CONFIDENCE:
        return None
    if not found_in:
        try:
            idx = int(data.get("document")) - 1
            found_in = docs[idx] if 0 <= idx < len(docs) else docs[0]
        except (TypeError, ValueError):
            found_in = docs[0]
    return {"pack": pack, "confidence": round(confidence, 2), "evidence": quote or None,
            "reason": str(data.get("reason") or "").strip()[:240] or None, "file": found_in["filename"], "source": "ai"}


async def classify(docs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """AI first, word counts when the AI is unavailable or gives nothing usable."""
    if not docs:
        return None
    try:
        from .ai_client import get_ai_response

        raw = await get_ai_response(_prompt(docs), system_prompt="You classify employee work. Reply with JSON only.", temperature=0.0, max_tokens=300)
        found = verify_suggestion(_parse(raw) or {}, docs) if _parse(raw) else None
        if found:
            return found
        if _parse(raw) and str(_parse(raw).get("pack") or "").lower() == "generic":
            return None          # the AI looked and said nothing fits: believe it rather than falling back to word counts
    except Exception:
        logger.warning("AI pack suggestion failed; using word counts", exc_info=False)
    return keyword_suggestion(docs)


async def suggest_for_member(db, org_id: str, member: dict[str, Any], uid: str) -> dict[str, Any]:
    """Work out and save a suggestion for one team member. Returns {"status": ..., "suggestion": ...}.

    status: "suggested" | "nothing_to_suggest" | "no_documents" | "already_that" | "manual" | "rejected_before" | "too_soon"
    """
    now = datetime.utcnow()
    existing = member.get("dashboard_suggestion") or {}
    stamp = existing.get("suggested_at")
    if existing.get("status") == "suggested" and isinstance(stamp, datetime) and now - stamp < RETRY_AFTER:
        return {"status": "too_soon", "suggestion": resolve_profile(member)["suggestion"]}

    profile = resolve_profile(member)
    if profile["source"] == "manual":
        return {"status": "manual", "suggestion": None}

    docs = gather_documents(db, org_id, uid)
    if not docs:
        return {"status": "no_documents", "suggestion": None}

    found = await classify(docs)
    if not found:
        return {"status": "nothing_to_suggest", "suggestion": None}
    if found["pack"] == profile["pack"]:
        db.org_chart_members.update_one({"_id": member["_id"]}, {"$unset": {"dashboard_suggestion": ""}})
        return {"status": "already_that", "suggestion": None}
    if (member.get("dashboard_suggestion_rejected") or {}).get("pack") == found["pack"]:
        return {"status": "rejected_before", "suggestion": None}

    record = {**found, "status": "suggested", "suggested_at": now}
    db.org_chart_members.update_one({"_id": member["_id"]}, {"$set": {"dashboard_suggestion": record}})
    fresh = db.org_chart_members.find_one({"_id": member["_id"]})
    return {"status": "suggested", "suggestion": resolve_profile(fresh)["suggestion"]}
