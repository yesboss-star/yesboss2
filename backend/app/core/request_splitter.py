"""Let's Talk: one message with several requests ("add a task for X ... schedule a review with Y ... handle Z").

The assistant answers one action per message, so the extra requests used to be dropped without a word. This module
decides when a message may hold several requests, tells the AI how to split it, and checks what the AI sent back.

Pure functions only (no network, no database): the model's answer is passed in, so every rule can be tested.
Nothing here creates anything. The owner sees every request and confirms once.
"""
from __future__ import annotations

import json
import re
from datetime import date
from typing import Any

from ..utils.dates import stated_date, today_local

MAX_ITEMS = 8       # rows on the card
HARD_CAP = 20       # read from the AI's answer, so requests beyond the card's rows can be counted and reported
KINDS = ("task", "meeting", "other")
PRIORITIES = ("low", "medium", "high")

_ACTION_WORDS = re.compile(
    r"\b(add|assign|schedule|book|arrange|set up|handle|create|send|remind|follow up|prepare|update|review|call|ask|tell|"
    r"organi[sz]e|maintain|keep|check|share|forward|plan|coordinate|collect|submit|confirm|test|write|fix|draft|finish|"
    r"complete|verify)\b",
    re.IGNORECASE,
)
# "ask Krisha to ...", "tell Prince to ...": handing a piece of work to a named person. Two of these in one message are
# two requests even when they are joined by "and" in a single sentence.
_HANDED_TO_SOMEONE = re.compile(r"\b(?:ask|tell|get|have|let)\s+(?!to\b)[A-Za-z][\w'.-]*(?:\s+[A-Za-z][\w'.-]*)?\s+to\s+[A-Za-z]+", re.IGNORECASE)
_QUESTION_START = re.compile(r"^\s*(how|what|why|when|which|who|where|can you explain|explain|tell me)\b", re.IGNORECASE)
_BREAKS = re.compile(r"[\n;•]|\s\d+[.)]\s")
_SENTENCES = re.compile(r"(?<=[.!?;])\s+|\n+|•")


def _action_sentences(text: str) -> list[str]:
    """Sentences that ask for something to be done: they hold an action word and are not questions."""
    found = []
    for part in _SENTENCES.split(text):
        s = part.strip()
        if len(s) < 12 or s.endswith("?") or _QUESTION_START.match(s):
            continue
        if _ACTION_WORDS.search(s):
            found.append(s)
    return found


def looks_like_several(text: str | None) -> bool:
    """A cheap guard, so ordinary messages never cost an extra AI call. True only when the message is long enough
    and either uses several different action words, lists lines of work, or has two or more separate sentences that
    each ask for something ("Add a task for X. Add a task for Y." uses the same word twice and is still two requests)."""
    t = (text or "").strip()
    if len(t) < 60 or _QUESTION_START.match(t):
        return False
    verbs = {m.group(1).lower() for m in _ACTION_WORDS.finditer(t)}
    parts = [p for p in _BREAKS.split(t) if len(p.strip()) > 12]
    handed = len(_HANDED_TO_SOMEONE.findall(t))
    return len(verbs) >= 3 or (len(verbs) >= 2 and len(parts) >= 2) or len(_action_sentences(t)) >= 2 or handed >= 2


SPLIT_SYSTEM = """You split one message from a business owner into the separate requests it contains. You do not do anything: you only list the requests.

Return ONLY valid JSON (no markdown, no code fences):
{"requests":[{"kind":"task"|"meeting"|"other","text":"the part of the message this request came from","title":"short title, 2-8 words","description":"every detail of the request, in the owner's words","assignee_name":"exact full name from the team list, or empty","priority":"low|medium|high","due_date":"YYYY-MM-DD, or empty","attendee_names":["exact full names from the team list"],"meeting_title":"short title for a meeting, or empty"}]}

Rules:
- One entry per separate request. Do not merge two requests and do not drop any. A single request with several parts (for example "keep folders AND update each status") is ONE entry: put all of its parts in "description".
- "task": something a person has to do. "meeting": schedule, book or arrange a meeting or call. "other": you cannot tell what action is wanted.
- assignee_name and attendee_names must be written exactly as in the team list. If the person is not in the list, use the name as written. If no person is named, leave assignee_name empty. Never invent a person.
- due_date: only when the message states a deadline for THAT request ("by Friday", "before 12 December", "next week"). Work it out from today's date, which is given below the team list, and write it as YYYY-MM-DD. If no deadline is stated, leave it empty: never invent one.
- Keep the owner's own words. Do not add steps, dates or people that the message does not contain.
- A message with only one request returns exactly one entry."""


def build_prompt(message: str, team_names: list[str], today: date | None = None) -> str:
    team = "\n".join(f"- {n}" for n in team_names if n) or "(no team members found)"
    today = today or today_local()
    return f"Team list:\n{team}\n\nToday is {today.strftime('%A')} {today.isoformat()}.\n\nMessage:\n{message.strip()[:4000]}"


def parse_response(raw: str | None, today: date | None = None) -> list[dict[str, Any]]:
    """The model's answer as a list of clean request dicts. Anything unreadable gives an empty list. A deadline is
    kept only when it is a real date that is not in the past; otherwise it is left empty."""
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text).strip()
        text = re.sub(r"```$", "", text).strip()
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        # a model sometimes wraps the JSON in a sentence: take the outermost object
        found = re.search(r"\{.*\}", text, re.DOTALL)
        try:
            data = json.loads(found.group(0)) if found else None
        except ValueError:
            data = None
    items = data.get("requests") if isinstance(data, dict) else data if isinstance(data, list) else None
    if not isinstance(items, list):
        return []
    clean: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "").strip().lower()
        kind = kind if kind in KINDS else "other"
        text_part = str(item.get("text") or "").strip()[:500]
        title = str(item.get("title") or "").strip()[:120]
        description = str(item.get("description") or "").strip()[:1500]
        if not (title or description or text_part):
            continue
        priority = str(item.get("priority") or "").strip().lower()
        attendees = item.get("attendee_names")
        clean.append({
            "kind": kind,
            "text": text_part or description or title,
            "title": title or (description or text_part)[:80],
            "description": description or text_part,
            "assignee_name": str(item.get("assignee_name") or "").strip()[:120],
            "priority": priority if priority in PRIORITIES else "medium",
            "due_date": stated_date(item.get("due_date"), today),
            "attendee_names": [str(a).strip()[:120] for a in attendees if str(a).strip()][:6] if isinstance(attendees, list) else [],
            "meeting_title": str(item.get("meeting_title") or "").strip()[:120],
        })
        if len(clean) >= HARD_CAP:
            break
    return clean


RESULT_STATES = ("working", "done", "failed", "pick_time", "waiting", "skipped")


def clean_results(raw: Any) -> dict[str, dict[str, Any]]:
    """What happened to each row of the card, checked before it is stored with the chat message: only known states,
    short text, at most MAX_ITEMS rows, and for a meeting the people it is with. Anything else is dropped.

    "working" is saved BEFORE any task is created, so a reload in the middle of a confirm shows the card as already
    started (with no Confirm button) instead of offering to create the same tasks again."""
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(raw, dict):
        return out
    for key, value in raw.items():
        if len(out) >= MAX_ITEMS or not isinstance(value, dict):
            continue
        state = str(value.get("state") or "")
        if state in RESULT_STATES and re.fullmatch(r"r\d{1,2}", str(key)):
            row: dict[str, Any] = {"state": state, "message": str(value.get("message") or "")[:300]}
            people = value.get("attendees")
            if isinstance(people, list):
                row["attendees"] = [str(p).strip()[:120] for p in people if str(p).strip()][:6]
            out[str(key)] = row
    return out


def settle(item: dict[str, Any], index: int, assignees: list[dict[str, Any]], unresolved: list[str],
           attendees: list[str], unresolved_attendees: list[str], default_due: str | None = None) -> dict[str, Any]:
    """The card row for one request, given who could be found in the team.

    `status` is "ready" (can go ahead once the owner confirms) or "needs_answer" (the owner has to say something
    first). A request is never dropped and never guessed."""
    row: dict[str, Any] = {
        "id": f"r{index + 1}", "kind": item["kind"], "text": item["text"], "title": item["title"],
        "description": item["description"], "priority": item["priority"], "status": "ready", "note": "",
        "assignees": [], "attendees": [], "meeting_title": item["meeting_title"] or item["title"],
        # a task always carries a deadline: the one stated in the message, else the default (the owner can change or clear it)
        "due_date": (item.get("due_date") or default_due) if item["kind"] != "meeting" else None,
        "due_is_default": not item.get("due_date"),
    }
    if item["kind"] == "task":
        if assignees and not unresolved:
            row["assignees"] = assignees
        elif unresolved:
            row.update(status="needs_answer", note=f"I couldn't find {', '.join(unresolved)} in your team. Who should do this?")
        else:
            row.update(status="needs_answer", note="Who should do this?")
    elif item["kind"] == "meeting":
        row["attendees"] = attendees
        if unresolved_attendees:
            row.update(status="needs_answer", note=f"I couldn't find {', '.join(unresolved_attendees)} in your team.")
        elif not attendees:
            row.update(status="needs_answer", note="Who is this meeting with?")
    else:
        row.update(status="needs_answer", note="I'm not sure what you want done here. Tell me, for example “make it a task for …”.")
    return row
