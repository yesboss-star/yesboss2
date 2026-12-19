"""Task Interaction Agent: tells assignees about a task in Zoho Cliq.

  * on_task_assigned: the assignment message, from the ASSIGNER's own Cliq account (their Zoho connection) or, when that
    is not possible, a plain YesBoss bot message that names who assigned it. No buttons, no follow-up thread.
  * reminder helpers: deadline reminders sent from that same account (scheduled by core.scheduler.check_personal_reminders).
  * on_reply / on_button / summarize_thread: kept only for follow-up threads and bot cards that existed before this
    change, so replies and taps on those still work. New tasks do not create threads.

Every Zoho Cliq send goes through ZohoCliq, which is a no-op (logs only) until Cliq is enabled and never raises into the
task/scheduler flows.
"""

import asyncio
import json
import logging
import uuid
from datetime import datetime, timedelta
from typing import Any

from bson import ObjectId

from ..core.identity import normalize_email

logger = logging.getLogger("yesboss.task_interaction_agent")

# ── status / criticality vocabulary ─────────────────────────────────────────
STATUS_ASSIGNED = "assigned"
STATUS_ACKNOWLEDGED = "acknowledged"
STATUS_IN_PROGRESS = "in_progress"
STATUS_BLOCKED = "blocked"
STATUS_AT_RISK = "at_risk"
STATUS_EXTENSION = "extension_requested"
STATUS_COMPLETED = "completed"
STATUS_OVERDUE = "overdue"
STATUS_SUMMARIZED = "summarized"

CLOSED_STATUSES = (STATUS_COMPLETED, STATUS_SUMMARIZED)

INTENT_TO_STATUS = {
    "started": STATUS_IN_PROGRESS,
    "progress": STATUS_IN_PROGRESS,
    "blocked": STATUS_BLOCKED,
    "extension_requested": STATUS_EXTENSION,
    "completed": STATUS_COMPLETED,
    "unclear": None,
}

BUTTON_TO_STATUS = {
    "started": STATUS_IN_PROGRESS,
    "blocked": STATUS_BLOCKED,
    "extension": STATUS_EXTENSION,
    "extension_requested": STATUS_EXTENSION,
    "completed": STATUS_COMPLETED,
}

# Ordered (intent, keywords, confidence, suggested_criticality).
_REPLY_RULES: list[tuple[str, tuple[str, ...], float, str]] = [
    ("completed", ("done", "completed", "finished", "complete", "shipped", "closed"), 0.75, "low"),
    ("extension_requested", ("extension", "extend", "more time", "extra time", "postpone", "delay"), 0.7, "medium"),
    ("blocked", ("blocked", "blocker", "stuck", "waiting on", "waiting for", "cannot proceed", "can't proceed", "dependent on"), 0.8, "high"),
    ("started", ("started", "start", "working on", "in progress", "began", "on it", "picked up"), 0.7, "low"),
    ("progress", ("progress", "halfway", "almost", "on track", "50%", "70%", "90%"), 0.6, "low"),
]

_NEGATED_START = ("not start", "haven't start", "have not start", "didn't start", "yet to start", "not yet")


def _utcnow() -> datetime:
    return datetime.utcnow()


def _parse_due(due_date: Any) -> datetime | None:
    if not due_date:
        return None
    try:
        v = str(due_date).strip().replace("Z", "").replace("+00:00", "")
        return datetime.fromisoformat(v)
    except Exception:
        return None


def classify_reply(text: str) -> dict[str, Any]:
    """Rule-based reply classifier (Phase 1). Deterministic + offline-safe."""
    low = (text or "").lower().strip()
    if any(neg in low for neg in _NEGATED_START):
        return {
            "intent": "unclear",
            "confidence": 0.3,
            "blocker_severity": "none",
            "sentiment": "neutral",
            "suggested_criticality": "medium",
            "risk_summary": "Assignee replied but status is not explicit.",
            "next_action": "Ask assignee to confirm current status.",
        }
    for intent, keywords, confidence, suggested in _REPLY_RULES:
        if any(kw in low for kw in keywords):
            return {
                "intent": intent,
                "confidence": confidence,
                "blocker_severity": "high" if intent == "blocked" else "none",
                "sentiment": "negative" if intent in ("blocked", "extension_requested") else "neutral",
                "suggested_criticality": suggested,
                "risk_summary": _summarize_intent(intent, text),
                "next_action": _next_action(intent),
            }
    return {
        "intent": "unclear",
        "confidence": 0.3,
        "blocker_severity": "none",
        "sentiment": "neutral",
        "suggested_criticality": "medium",
        "risk_summary": "Assignee replied but status is not explicit.",
        "next_action": "Ask assignee to confirm current status.",
    }


def _parse_llm_json(raw: str) -> dict[str, Any] | None:
    """Parse a JSON object out of an LLM response (tolerates code fences)."""
    if not raw:
        return None
    text = raw.strip()
    if text.startswith("```"):
        text = text.strip("`").strip()
        if text.lower().startswith("json"):
            text = text[4:]
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    intent = str(data.get("intent") or "").lower()
    if intent not in INTENT_TO_STATUS:
        return None
    try:
        confidence = float(data.get("confidence") or 0)
    except Exception:
        confidence = 0.0
    suggested = str(data.get("suggested_criticality") or "").lower()
    if suggested not in ("low", "medium", "high", "critical"):
        suggested = ""
    return {
        "intent": intent,
        "confidence": max(0.0, min(confidence, 1.0)),
        "blocker_severity": str(data.get("blocker_severity") or "none").lower(),
        "sentiment": str(data.get("sentiment") or "neutral").lower(),
        "suggested_criticality": suggested,
        "risk_summary": str(data.get("risk_summary") or ""),
        "next_action": str(data.get("next_action") or ""),
    }


async def classify_reply_llm(text: str, task: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Optional LLM classifier (§9). Fail-safe: any error → None (rules win)."""
    task = task or {}
    try:
        from ..core.ai_client import get_ai_response

        prompt = (
            f"Classify the assignee's reply for task {task.get('title', '')} "
            f"due {str(task.get('due_date') or '')[:10]} priority {task.get('priority', '')}.\n"
            f'Reply: "{text}".\n'
            "Return JSON ONLY: {intent: started|progress|blocked|extension_requested|completed|unclear, "
            "confidence 0-1, blocker_severity: none|low|med|high, sentiment, "
            "suggested_criticality: low|medium|high|critical, risk_summary (1-2 lines, manager-safe), next_action}."
        )
        raw = await get_ai_response(
            prompt,
            system_prompt="You are a strict JSON classifier. Return JSON only, no prose.",
            temperature=0.0,
            max_tokens=300,
        )
        return _parse_llm_json(raw)
    except Exception as e:
        logger.debug("cliq llm classify failed: %s", e)
        return None


def _merge_classification(rules: dict[str, Any], llm: dict[str, Any] | None) -> dict[str, Any]:
    """Rules-first merge: LLM may only resolve an `unclear` rules result."""
    merged = dict(rules)
    if not llm or float(llm.get("confidence") or 0) < 0.7:
        return merged
    if merged.get("intent") == "unclear" and llm.get("intent") in INTENT_TO_STATUS:
        merged["intent"] = llm["intent"]
        merged["confidence"] = float(llm.get("confidence") or merged.get("confidence", 0.3))
        if llm.get("risk_summary"):
            merged["risk_summary"] = llm["risk_summary"]
        if llm.get("next_action"):
            merged["next_action"] = llm["next_action"]
    return merged


def _summarize_intent(intent: str, text: str) -> str:
    snippet = (text or "").strip().replace("\n", " ")[:140]
    phrases = {
        "blocked": "Assignee reports being blocked.",
        "extension_requested": "Assignee is requesting more time.",
        "completed": "Assignee reports the task complete.",
        "started": "Assignee has started the task.",
        "progress": "Assignee reports progress.",
        "unclear": "Assignee replied; status unclear.",
    }
    base = phrases.get(intent, "Assignee replied.")
    return f"{base} \u201c{snippet}\u201d" if snippet else base


def _next_action(intent: str) -> str:
    return {
        "blocked": "Manager review of the blocker may be required.",
        "extension_requested": "Evaluate a new due date.",
        "completed": "Verify and close.",
        "started": "Continue monitoring.",
        "progress": "Continue monitoring.",
        "unclear": "Clarify status with assignee.",
    }.get(intent, "Continue monitoring.")


def evaluate_criticality(
    task: dict[str, Any] | None,
    thread: dict[str, Any] | None,
    llm: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Hybrid rules (+ optional LLM adjust) criticality scorer (guide §9)."""
    task = task or {}
    thread = thread or {}
    now = _utcnow()
    score = 0

    due = _parse_due(task.get("due_date"))
    if due:
        overdue_days = max((now - due).days, 0)
        score += overdue_days * 15
        hours_to_due = (due - now).total_seconds() / 3600
        if 0 <= hours_to_due <= 24:
            score += 25
        elif 24 < hours_to_due <= 72:
            score += 12

    priority = str(task.get("priority") or "").lower()
    score += {"critical": 30, "high": 20, "medium": 10, "low": 0}.get(priority, 0)
    score += int(task.get("escalation_level") or 0) * 10
    score += min(int(thread.get("nudge_count") or 0) * 5, 15)
    if thread.get("status") == STATUS_BLOCKED:
        score += 15

    score = max(0, min(score, 100))
    criticality = "low"
    if score >= 80:
        criticality = "critical"
    elif score >= 60:
        criticality = "high"
    elif score >= 40:
        criticality = "medium"

    risk_notes = thread.get("risk_notes") or _rules_risk_note(criticality, task, thread)

    # Optional LLM adjust (Phase 2 wiring). Never overrides with low confidence.
    if llm and float(llm.get("confidence") or 0) >= 0.7:
        suggested = str(llm.get("suggested_criticality") or "").lower()
        levels = ["low", "medium", "high", "critical"]
        if suggested in levels and suggested != criticality:
            idx = levels.index(criticality)
            target = levels.index(suggested)
            idx += 1 if target > idx else -1
            criticality = levels[idx]
        if llm.get("risk_summary"):
            risk_notes = str(llm["risk_summary"])

    return {"criticality": criticality, "risk_score": score, "risk_notes": risk_notes}


def _rules_risk_note(criticality: str, task: dict[str, Any], thread: dict[str, Any]) -> str:
    if thread.get("status") == STATUS_BLOCKED:
        return "Assignee reports a blocker."
    due = task.get("due_date")
    if due:
        return f"Task due {str(due)[:10]}; criticality {criticality}."
    return f"Criticality {criticality} based on priority and activity."


def compute_next_followup(
    criticality: str,
    status: str,
    due_date: Any = None,
    nudge_count: int = 0,
    now: datetime | None = None,
) -> datetime:
    """Follow-up cadence (guide §11): critical +2h, high +8h, med +24h, low +48h.

    Clamped so a follow-up never overshoots the due-date window.
    """
    now = now or _utcnow()
    deltas = {
        "critical": timedelta(hours=2),
        "high": timedelta(hours=8),
        "medium": timedelta(hours=24),
        "low": timedelta(hours=48),
    }
    base = now + deltas.get(criticality, timedelta(hours=24))

    if status == STATUS_ASSIGNED:
        base = min(base, now + timedelta(hours=4))

    due = _parse_due(due_date)
    if due is not None:
        cap = due - timedelta(hours=2)
        if cap > now and base > cap:
            base = cap
    return base


# ── persistence helpers (db may be None → all no-op, safe for tests) ────────


def _thread_key(thread: dict[str, Any]) -> dict[str, Any]:
    return {"task_id": thread.get("task_id", ""), "assignee_email": thread.get("assignee_email", "")}


def _load_thread(db: Any, task_id: str, email: str) -> dict[str, Any] | None:
    if db is None or not task_id or not email:
        return None
    try:
        return db.task_followups.find_one(_thread_key({"task_id": task_id, "assignee_email": email}))
    except Exception as e:
        logger.debug("load thread failed: %s", e)
        return None


def _load_thread_by_id(db: Any, thread_id: str) -> dict[str, Any] | None:
    if db is None or not thread_id:
        return None
    try:
        oid = ObjectId(str(thread_id)) if ObjectId.is_valid(str(thread_id)) else thread_id
        return db.task_followups.find_one({"_id": oid})
    except Exception as e:
        logger.debug("load thread by id failed: %s", e)
        return None


def _find_open_thread(db: Any, email: str) -> dict[str, Any] | None:
    if db is None or not email:
        return None
    query = {"assignee_email": email, "status": {"$nin": list(CLOSED_STATUSES)}}
    try:
        # Latest open thread wins when a sender has several in-flight tasks.
        return db.task_followups.find_one(query, sort=[("updated_at", -1)])
    except TypeError:
        # Some lightweight db doubles don't accept sort; fall back gracefully.
        try:
            return db.task_followups.find_one(query)
        except Exception as e:
            logger.debug("find open thread failed: %s", e)
            return None
    except Exception as e:
        logger.debug("find open thread failed: %s", e)
        return None


def _persist_thread(db: Any, thread: dict[str, Any]) -> None:
    if db is None:
        return
    try:
        if thread.get("_id") is not None:
            db.task_followups.update_one({"_id": thread["_id"]}, {"$set": thread})
        else:
            db.task_followups.update_one(_thread_key(thread), {"$set": thread}, upsert=True)
    except Exception as e:
        logger.warning("persist thread failed: %s", e)


def _load_task(db: Any, task_id: str) -> dict[str, Any] | None:
    if db is None or not task_id:
        return None
    try:
        if ObjectId.is_valid(str(task_id)):
            return db.tasks.find_one({"_id": ObjectId(str(task_id))})
        return db.tasks.find_one({"_id": task_id})
    except Exception as e:
        logger.debug("load task failed: %s", e)
        return None


# ── public API ──────────────────────────────────────────────────────────────


def _person(db: Any, ident: Any) -> tuple[str, str]:
    """(email, display name) for an email or a user id; ("", "") when it can't be told."""
    text = str(ident or "").strip()
    if not text:
        return "", ""
    email = normalize_email(text) if "@" in text else ""
    if not email:
        try:
            doc = db.users.find_one({"uid": text}) or db.users.find_one({"id": text}) or {}
        except Exception:
            doc = {}
        email = normalize_email(str(doc.get("email") or ""))
    if not email:
        return "", ""
    name = ""
    for collection in ("users", "employees", "org_chart_members"):
        try:
            doc = db[collection].find_one({"email": email}) or {}
        except Exception:
            doc = {}
        name = str(doc.get("full_name") or doc.get("name") or "").strip()
        if name:
            break
    if not name:
        name = email.split("@")[0].replace(".", " ").replace("_", " ").title()
    return email, name


def _due_text(task_doc: dict[str, Any]) -> str:
    full = str(task_doc.get("due_date") or "").strip()
    raw = full[:10]
    if not raw:
        return "no deadline set"
    try:
        d = datetime.strptime(raw, "%Y-%m-%d")
    except ValueError:
        return raw
    text = f"{d.day} {d.strftime('%b %Y')}"
    # a stored time of day is shown; the end-of-day / midnight placeholders of a date-only deadline are not
    clock = full[11:16]
    if len(full) > 10 and clock not in ("", "23:59", "00:00"):
        try:
            t = datetime.strptime(clock, "%H:%M")
            text += f", {t.hour % 12 or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"
        except ValueError:
            pass
    return text


DETAIL_LIMIT = 140   # the chat message shows a hint of the description, not all of it; the full text is in the task


def _link(label: str, url: str, provider: str | None = None) -> str:
    """A link for the chat app it goes to. Cliq shows [label](url) as a short clickable label (a bare address would add a big
    preview card). A message written by a person in Google Chat has no label syntax: "<url|label>" shows up as typed, so
    Google gets the label and the plain address, which Chat turns into a link."""
    return f"{label}: {url}" if provider == "google" else f"[{label}]({url})"


def _short(text: str, limit: int = DETAIL_LIMIT) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def assigned_by_you_text(task_doc: dict[str, Any], assigner_name: str, assignee_name: str, provider: str | None = None) -> str:
    """The message the assignee sees when it arrives from the assigner's own chat account (Cliq, or Google Chat when `provider` is "google")."""
    task_id = str(task_doc.get("_id") or task_doc.get("id") or "")
    first = (assignee_name or "").split(" ")[0]
    lines = [
        f"Hi{(' ' + first) if first else ''}, the task *{task_doc.get('title', '')}* has been assigned to you by {assigner_name}.",
    ]
    detail = _short(task_doc.get("description") or "")
    if detail and detail.lower() != str(task_doc.get("title") or "").strip().lower():
        lines.append(f"Details: {detail}")
    lines.append(f"Deadline: {_due_text(task_doc)}")
    link = _task_link(task_id)
    if link:
        lines.append(_link("Open task in YesBoss", link, provider))
    return "\n".join(lines)


def _task_link(task_id: str) -> str:
    from ..core.config import settings

    return f"{settings.FRONTEND_URL.rstrip('/')}/dashboard/task?task={task_id}" if task_id else ""


def _due_short(task_doc: dict[str, Any]) -> str:
    return "no deadline" if not str(task_doc.get("due_date") or "").strip() else f"due {_due_text(task_doc)}"


def _by_deadline(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Soonest deadline first, tasks without one last; the order they came in is kept within a date."""
    return sorted(tasks, key=lambda t: (not str(t.get("due_date") or "").strip(), str(t.get("due_date") or "")[:10]))


def _list_rows(tasks: list[dict[str, Any]]) -> list[str]:
    return [f"{i}. {t.get('title', '')} — {_due_short(t)}" for i, t in enumerate(_by_deadline(tasks), 1)]


def _list_link(label: str, provider: str | None = None) -> str:
    from ..core.config import settings

    return _link(label, f"{settings.FRONTEND_URL.rstrip('/')}/dashboard/task", provider)


def assigned_list_text(tasks: list[dict[str, Any]], assigner_name: str, assignee_name: str, provider: str | None = None) -> str:
    """One message for several tasks given to the same person together: each task's title and deadline, nothing else."""
    first = (assignee_name or "").split(" ")[0]
    greeting = f"Hi{(' ' + first) if first else ''}"
    who = f"{assigner_name} has assigned you" if assigner_name else "you have been assigned"
    head = f"{greeting}, {who} {len(tasks)} tasks:"
    return head + "\n\n" + "\n".join(_list_rows(tasks)) + "\n\n" + _list_link("Open them in YesBoss", provider)


def _bot_assignment_list_text(tasks: list[dict[str, Any]], assigner_name: str) -> str:
    head = f"📋 *{len(tasks)} new tasks*" + (f" from {assigner_name}" if assigner_name else "")
    return head + "\n" + "\n".join(_list_rows(tasks)) + "\n" + _list_link("Open them in YesBoss")


async def _send_as_assigner(
    db: Any, task_doc: dict[str, Any], assignee_email: str, assigner: Any, tasks: list[dict[str, Any]] | None = None,
) -> tuple[bool, str, str, str]:
    """Try to deliver the assignment message from the assigner's own account, in the assignee's chat app: Cliq for a Zoho
    person, Google Chat for a Google person (core/channel_router.py). `tasks` (two or more) are sent as one list message.

    Returns (sent, assigner_name, assigner_email, provider). The name and email are filled whenever the assigner is known,
    so the bot fallback can still say who assigned the task.
    """
    sender_email, sender_name = _person(db, assigner or task_doc.get("created_by"))
    if not sender_email or sender_email == assignee_email:
        return False, "", "", ""
    try:
        from ..core.channel_router import provider_for, send_personal_chat

        _, assignee_name = _person(db, assignee_email)
        provider = provider_for(db, assignee_email)
        text = (
            assigned_list_text(tasks, sender_name, assignee_name, provider)
            if tasks and len(tasks) > 1
            else assigned_by_you_text(task_doc, sender_name, assignee_name, provider)
        )
        res = await send_personal_chat(db, sender_email, assignee_email, text)
        return res is not None, sender_name, sender_email, (res or {}).get("provider", "")
    except Exception as e:
        logger.warning("personal chat as-assigner send failed: %s", e)
        return False, sender_name, sender_email, ""


def _task_oid(task_id: str) -> Any:
    return ObjectId(str(task_id)) if ObjectId.is_valid(str(task_id)) else task_id


def _claim_notification(db: Any, task_id: str, email: str) -> bool:
    """True the first time this person is told about this task; a repeat call for the same task and person is a no-op."""
    if db is None or not task_id:
        return True
    try:
        task = _load_task(db, task_id) or {}
        if email in (task.get("cliq_notified") or []):
            return False
        db.tasks.update_one({"_id": _task_oid(task_id)}, {"$addToSet": {"cliq_notified": email}})
    except Exception as e:
        logger.debug("cliq notified-claim failed: %s", e)
    return True


def _record_personal_assignment(db: Any, task_id: str, sender_email: str, provider: str = "zoho") -> None:
    """Remember who the assignment message came from (and in which chat app); reminders for this task are sent from the same account."""
    if db is None or not task_id:
        return
    try:
        db.tasks.update_one(
            {"_id": _task_oid(task_id)},
            {"$set": {"cliq_assigned_by": sender_email, "cliq_assigned_at": _utcnow(), "chat_provider": provider or "zoho"}},
        )
    except Exception as e:
        logger.warning("record personal assignment failed: %s", e)


def _bot_assignment_text(task_doc: dict[str, Any], assigner_name: str) -> str:
    lines = [f"📋 *New task:* {task_doc.get('title', '')}"]
    if assigner_name:
        lines.append(f"Assigned by: {assigner_name}")
    lines.append(f"Due: {_due_text(task_doc)}")
    link = _task_link(str(task_doc.get("_id") or task_doc.get("id") or ""))
    if link:
        lines.append(_link("Open task in YesBoss", link))
    return "\n".join(lines)


async def on_task_assigned(db: Any, task_doc: dict[str, Any], assignee_email: str, assigner: Any = None) -> str | None:
    """Tell the assignee about a new task, once per task and person.

    The message comes from the person who assigned the task (their own Cliq account) when they have connected Zoho;
    otherwise it is a plain YesBoss bot message that names who assigned it. `assigner` is that person's email or user id;
    it defaults to the task's creator. Returns "assigner", "bot", or None when nothing was sent.
    """
    email = normalize_email(assignee_email)
    if not email or "@" not in email:
        return None
    task_id = str(task_doc.get("_id") or task_doc.get("id") or "")
    if not task_id:
        return None
    if not _claim_notification(db, task_id, email):
        return None
    return await _deliver_assignments(db, [task_doc], email, assigner)


async def _deliver_assignments(db: Any, tasks: list[dict[str, Any]], email: str, assigner: Any) -> str | None:
    """Send the assignment message now: one message for the task, or one list message when several were given together."""
    task_doc = tasks[0]
    try:
        from ..core.channel_router import use_cliq
        from ..core.provider_sync import connect_hint
        from ..core.zoho.cliq import ZohoCliq

        sent, assigner_name, sender_email, provider = await _send_as_assigner(db, task_doc, email, assigner, tasks)
        if sent:
            for t in tasks:
                _record_personal_assignment(db, str(t.get("_id") or t.get("id") or ""), sender_email, provider)
            return "assigner"
        if not use_cliq(db, email):
            return None   # a Google person is not sent a Cliq bot message; they still get it in the app, by email and by push
        body = _bot_assignment_list_text(tasks, assigner_name) if len(tasks) > 1 else _bot_assignment_text(task_doc, assigner_name)
        text = body + connect_hint(db, email)   # no Zoho/Google yet: how to get the task into their To-Do
        res = await ZohoCliq(db).send_dm(email, text, org_id=str(task_doc.get("organization_id") or ""))
        return "bot" if res is not None else None
    except Exception as e:
        logger.warning("cliq assignment send failed: %s", e)
        return None


# Tasks given to one person by one assigner go out as ONE list message, not a message per task (a meeting's action items
# are assigned one after another). The message is sent once no new task has arrived for this many seconds, but never
# later than the maximum after the first one. The waiting tasks sit in the database, so it also holds when the requests
# land on different server workers.
ASSIGNMENT_BATCH_SECONDS = 8
ASSIGNMENT_BATCH_MAX_SECONDS = 90


async def queue_task_assignment(db: Any, task_doc: dict[str, Any], assignee_email: str, assigner: Any = None) -> None:
    """Like on_task_assigned, but waits a few seconds so tasks assigned together reach the person as one message."""
    email = normalize_email(assignee_email)
    task_id = str(task_doc.get("_id") or task_doc.get("id") or "")
    if not email or "@" not in email or not task_id:
        return
    if not _claim_notification(db, task_id, email):
        return
    sender_email, _ = _person(db, assigner or task_doc.get("created_by"))
    try:
        db.assignment_queue.insert_one({
            "task_id": task_id, "assignee_email": email, "sender_email": sender_email, "assigner": assigner,
            "claimed_by": None, "created_at": _utcnow(),
        })
    except Exception as e:
        logger.warning("assignment queue failed, sending now: %s", e)
        await _deliver_assignments(db, [task_doc], email, assigner)
        return
    await asyncio.sleep(ASSIGNMENT_BATCH_SECONDS)
    await _flush_assignments(db, email, sender_email)


async def _flush_assignments(db: Any, email: str, sender_email: str) -> None:
    """Send everything waiting for this person from this assigner as one message, once the assigning has gone quiet.
    Whichever call gets here first claims the waiting tasks (one atomic update each); the others find nothing left."""
    token = uuid.uuid4().hex
    mine: list[dict[str, Any]] = []
    try:
        while True:
            waiting = list(db.assignment_queue.find({"assignee_email": email, "sender_email": sender_email, "claimed_by": None}))
            if not waiting:
                return
            now = _utcnow()
            stamps = [w["created_at"] for w in waiting if isinstance(w.get("created_at"), datetime)]
            quiet = (now - max(stamps)).total_seconds() if stamps else ASSIGNMENT_BATCH_SECONDS
            waited = (now - min(stamps)).total_seconds() if stamps else ASSIGNMENT_BATCH_MAX_SECONDS
            if quiet >= ASSIGNMENT_BATCH_SECONDS or waited >= ASSIGNMENT_BATCH_MAX_SECONDS:
                break
            await asyncio.sleep(max(ASSIGNMENT_BATCH_SECONDS - quiet, 0.05))   # another task came in: wait for the next quiet moment
        for item in waiting:
            res = db.assignment_queue.update_one({"_id": item["_id"], "claimed_by": None}, {"$set": {"claimed_by": token}})
            if getattr(res, "modified_count", 0) == 1:
                mine.append(item)
    except Exception as e:
        logger.warning("assignment queue claim failed: %s", e)
        return
    tasks = [t for t in (_load_task(db, str(item.get("task_id"))) for item in mine) if t]
    if tasks:
        await _deliver_assignments(db, tasks, email, mine[0].get("assigner"))


def _assignee_emails(task_doc: dict[str, Any]) -> list[str]:
    candidates: list[Any] = []
    aid = task_doc.get("assignee_id")
    if isinstance(aid, (list, tuple)):
        candidates.extend(aid)
    elif isinstance(aid, str):
        candidates.append(aid)
    ae = task_doc.get("assignee_email")
    if isinstance(ae, (list, tuple)):
        candidates.extend(ae)
    elif isinstance(ae, str):
        candidates.append(ae)

    seen: list[str] = []
    for raw in candidates:
        email = normalize_email(str(raw or ""))
        if email and "@" in email and email not in seen:
            seen.append(email)
    return seen


def notify_cliq_assignments(db: Any, task_doc: dict[str, Any], assigner: Any = None) -> None:
    """Tell a task's assignees about it in Cliq (fire-and-forget).

    Call this immediately after a task is inserted (i.e. once ``_id`` is set) from
    any creation path — AI executive chat, assistant delegation, goals, meetings,
    bulk import, etc. It is a safe no-op when the task has no email assignee and it
    never raises into the caller. Idempotent per (task_id, assignee_email).
    """
    if db is None or not task_doc:
        return
    for email in _assignee_emails(task_doc):
        try:
            asyncio.create_task(queue_task_assignment(db, task_doc, email, assigner))
        except Exception as e:
            logger.warning("cliq assign dispatch failed for %s: %s", email, e)


# ── reminders, sent from the assigner's own account ─────────────────────────


def reminder_text(task_doc: dict[str, Any], assignee_name: str, kind: str, provider: str | None = None) -> str:
    """kind: "due_soon" | "overdue". Short and plain; it arrives as a normal message from the assigner."""
    first = (assignee_name or "").split(" ")[0]
    title = task_doc.get("title", "")
    due = _due_text(task_doc)
    if kind == "overdue":
        head = f"the task *{title}* is overdue (the deadline was {due})."
    else:
        head = f"the task *{title}* is due soon (deadline: {due})."
    lines = [f"Hi{(' ' + first) if first else ''}, a reminder that {head}"]
    link = _task_link(str(task_doc.get("_id") or task_doc.get("id") or ""))
    if link:
        lines.append(_link("Update its status in YesBoss", link, provider))
    return "\n".join(lines)


def reminders_as_assigner_enabled(db: Any, assigner_email: str, org_id: str) -> bool:
    """Each assigner can switch reminders-from-my-account off (notification preference cliq.reminders_as_me); on by default."""
    try:
        user = db.users.find_one({"email": assigner_email}) or {}
        uid = user.get("uid") or user.get("user_id") or assigner_email
        prefs = db["notification_preferences"].find_one({"user_id": uid, "organization_id": org_id}) or {}
        return (prefs.get("cliq") or {}).get("reminders_as_me", True) is not False
    except Exception:
        return True


def personal_reminders_cover(db: Any, task_doc: dict[str, Any]) -> bool:
    """True when this task's deadline reminders go out from the assigner's account, so the bot must not repeat them."""
    sender = normalize_email(str(task_doc.get("cliq_assigned_by") or ""))
    return bool(sender) and reminders_as_assigner_enabled(db, sender, str(task_doc.get("organization_id") or ""))


async def send_reminder_as_assigner(db: Any, task_doc: dict[str, Any], assignee_email: str, kind: str) -> bool:
    sender = normalize_email(str(task_doc.get("cliq_assigned_by") or ""))
    email = normalize_email(assignee_email)
    if not sender or not email or sender == email:
        return False
    try:
        from ..core.channel_router import provider_for, send_personal_chat

        _, assignee_name = _person(db, email)
        res = await send_personal_chat(db, sender, email, reminder_text(task_doc, assignee_name, kind, provider_for(db, email)))
        return res is not None
    except Exception as e:
        logger.warning("personal chat reminder as assigner failed: %s", e)
        return False


async def on_reply(
    db: Any,
    thread: dict[str, Any],
    text: str,
    modality: str = "text",
    cliq_msg_id: str = "",
    use_llm: bool = False,
) -> dict[str, Any]:
    """Capture an assignee reply: classify (rules + optional LLM), update status/risk, ack."""
    if cliq_msg_id and cliq_msg_id in (thread.get("cliq_message_ids") or []):
        return {"deduped": True, "thread_id": str(thread.get("_id") or "")}

    now = _utcnow()
    task = _load_task(db, thread.get("task_id", ""))
    classification = classify_reply(text)
    llm = await classify_reply_llm(text, task) if use_llm else None
    classification = _merge_classification(classification, llm)
    intent = classification["intent"]

    thread.setdefault("messages", []).append({
        "dir": "in",
        "text": text,
        "modality": modality,
        "intent": intent,
        "confidence": classification["confidence"],
        "ts": now,
        "cliq_msg_id": cliq_msg_id,
    })
    if cliq_msg_id:
        thread.setdefault("cliq_message_ids", []).append(cliq_msg_id)

    new_status = INTENT_TO_STATUS.get(intent)
    if new_status:
        thread["status"] = new_status
    elif thread.get("status") == STATUS_ASSIGNED:
        thread["status"] = STATUS_ACKNOWLEDGED

    thread["last_reply_at"] = now
    crit = evaluate_criticality(task, thread, llm)
    thread["criticality"] = crit["criticality"]
    thread["risk_score"] = crit["risk_score"]
    thread["risk_notes"] = (llm or {}).get("risk_summary") or crit["risk_notes"]
    thread["next_followup_at"] = compute_next_followup(
        thread["criticality"], thread["status"], (task or {}).get("due_date"), thread.get("nudge_count", 0), now
    )
    thread["updated_at"] = now
    _persist_thread(db, thread)

    # the reply is also a comment on the task, so it shows in YesBoss next to what people write there
    from ..core.task_notifications import save_cliq_reply_as_comment

    await save_cliq_reply_as_comment(db, thread, text, cliq_msg_id)

    await _send_dm(db, thread, f"Got it — marked *{thread['status']}*. Next check-in {_fmt(thread['next_followup_at'])}.")

    if thread["criticality"] in ("high", "critical") or thread["status"] in (STATUS_BLOCKED, STATUS_EXTENSION):
        await escalate_risk_summary(db, thread)

    return {
        "deduped": False,
        "intent": intent,
        "status": thread["status"],
        "criticality": thread["criticality"],
        "next_followup_at": thread["next_followup_at"].isoformat(),
        "thread_id": str(thread.get("_id") or ""),
    }


async def on_button(db: Any, thread: dict[str, Any], action: str) -> dict[str, Any]:
    """Handle a Cliq button tap: started | blocked | extension."""
    action = (action or "").strip().lower()
    new_status = BUTTON_TO_STATUS.get(action)
    now = _utcnow()

    if new_status:
        thread["status"] = new_status
    thread.setdefault("messages", []).append({
        "dir": "in",
        "text": f"[button] {action}",
        "modality": "button",
        "intent": action or "unclear",
        "confidence": 1.0,
        "ts": now,
        "cliq_msg_id": "",
    })
    thread["last_reply_at"] = now

    task = _load_task(db, thread.get("task_id", ""))
    crit = evaluate_criticality(task, thread)
    thread["criticality"] = crit["criticality"]
    thread["risk_score"] = crit["risk_score"]
    thread["risk_notes"] = crit["risk_notes"]
    thread["next_followup_at"] = compute_next_followup(
        thread["criticality"], thread["status"], (task or {}).get("due_date"), thread.get("nudge_count", 0), now
    )
    thread["updated_at"] = now
    _persist_thread(db, thread)

    await _send_dm(db, thread, f"Marked *{thread['status']}*. Next check-in {_fmt(thread['next_followup_at'])}.")

    if thread["criticality"] in ("high", "critical") or thread["status"] in (STATUS_BLOCKED, STATUS_EXTENSION):
        await escalate_risk_summary(db, thread)

    return {
        "action": action,
        "status": thread["status"],
        "criticality": thread["criticality"],
        "thread_id": str(thread.get("_id") or ""),
    }


async def escalate_risk_summary(db: Any, thread: dict[str, Any]) -> None:
    """Notify manager + owner with a RISK SUMMARY ONLY (never the transcript)."""
    if db is None or not thread.get("org_id"):
        return
    if thread.get("escalated_at"):
        return
    try:
        from ..core.notification_service import create_and_deliver
        from ..core.scheduler import find_manager_email, get_org_owner_info

        email = thread.get("assignee_email", "")
        org_id = thread.get("org_id", "")
        task_id = thread.get("task_id", "")

        targets: list[str] = []
        mgr = await find_manager_email(db, email)
        if mgr:
            targets.append(mgr)
        _, owner_email = await get_org_owner_info(db, org_id)
        if owner_email and owner_email not in targets:
            targets.append(owner_email)

        # Manager-safe: summary + counts only, no `thread.messages`.
        summary = thread.get("risk_notes") or f"Task at risk ({thread.get('criticality')})."
        message = (
            f"{summary} (criticality={thread.get('criticality')}, "
            f"status={thread.get('status')}, replies={len(thread.get('messages') or [])})"
        )
        for target in targets:
            try:
                await create_and_deliver(
                    user_id=target,
                    org_id=org_id,
                    type="task_escalation",
                    title="Task at risk",
                    message=message,
                    link=f"/tasks/{task_id}",
                    metadata={
                        "task_id": task_id,
                        "thread_id": str(thread.get("_id") or ""),
                        "criticality": thread.get("criticality"),
                    },
                )
            except Exception as e:
                logger.warning("escalation notify failed for %s: %s", target, e)
        thread["escalated_at"] = _utcnow()
        _persist_thread(db, thread)
    except Exception as e:
        logger.warning("escalate_risk_summary failed: %s", e)


def _rules_summary(thread: dict[str, Any]) -> str:
    """Deterministic, manager-safe thread summary (LLM polish lands in Phase 3)."""
    messages = thread.get("messages") or []
    replies = len([m for m in messages if m.get("dir") == "in"])
    blockers = len([m for m in messages if m.get("intent") == "blocked"])
    parts = [
        f"Status: {thread.get('status', 'unknown')}",
        f"Criticality: {thread.get('criticality', 'low')}",
        f"Replies: {replies}",
    ]
    if blockers:
        parts.append(f"Blockers raised: {blockers}")
    note = thread.get("risk_notes")
    if note:
        parts.append(f"Risk: {note}")
    return "Task summary — " + "; ".join(parts)


async def summarize_thread(db: Any, thread_id: str) -> dict[str, Any]:
    """Summarize a thread, persist the outbound summary and post it to the DM."""
    thread = _load_thread_by_id(db, thread_id)
    if thread is None:
        return {"summarized": False, "thread_id": thread_id, "reason": "not_found"}
    if thread.get("summarized"):
        return {"summarized": True, "thread_id": str(thread.get("_id") or thread_id), "deduped": True}

    now = _utcnow()
    summary = _rules_summary(thread)
    thread.setdefault("messages", []).append({
        "dir": "out",
        "text": summary,
        "modality": "summary",
        "intent": "summary",
        "confidence": 1.0,
        "ts": now,
        "cliq_msg_id": "",
    })
    thread["summarized"] = True
    thread["updated_at"] = now
    _persist_thread(db, thread)
    await _send_dm(db, thread, summary)
    logger.info("thread summarized thread_id=%s", thread_id)
    return {
        "summarized": True,
        "thread_id": str(thread.get("_id") or thread_id),
        "summary": summary,
    }


# ── internal helpers ────────────────────────────────────────────────────────


def _fmt(dt: datetime) -> str:
    try:
        return dt.strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""


async def _send_dm(db: Any, thread: dict[str, Any], text: str) -> None:
    try:
        from ..core.zoho.cliq import ZohoCliq

        await ZohoCliq(db).send_dm(thread.get("assignee_email", ""), text, org_id=thread.get("org_id", ""))
    except Exception as e:
        logger.warning("cliq DM failed: %s", e)
