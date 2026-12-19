"""Let's Talk: split one message that holds several requests into separate rows for ONE confirmation card.

This endpoint creates nothing. It only reads the message and the team, and answers with the requests it found and
what is still missing for each (who should do a task, who a meeting is with). The chat shows the rows; creating
the tasks and finding meeting times stays with the existing, confirmed flows.
"""
import logging
import re
from typing import Any

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..core.database import get_database
from ..core.request_splitter import (
    MAX_ITEMS,
    SPLIT_SYSTEM,
    auto_assignable,
    build_prompt,
    clean_results,
    looks_like_several,
    parse_response,
    settle,
)
from ..dependencies.auth import get_current_user
from ..utils.dates import default_due_date, today_local
from .assistant import (
    _employee_assignee_spec,
    _find_employee,
    _get_session_or_404,
    _list_team_members,
    _parse_assignee_names,
    _resolve_assignees,
)

logger = logging.getLogger("yesboss.api.request_split")
router = APIRouter()

NOT_SEVERAL: dict[str, Any] = {"multi": False, "items": []}


async def _ask_model(prompt: str, system: str) -> str:
    from ..core.ai_client import get_ai_response

    return await get_ai_response(prompt=prompt, system_prompt=system, temperature=0.1, max_tokens=1800)


def _is_me(user: Any, name: str) -> bool:
    """The name written in the message is the person asking ("with Prince and Krisha" from Krisha): every word of it is a
    word of their own name or of the start of their email. The owner often has no team record, so the team list cannot say."""
    mine: set[str] = set()
    for field in ("name", "display_name", "full_name"):
        mine.update(re.findall(r"[a-z]+", str(getattr(user, field, "") or "").lower()))
    mine.update(re.findall(r"[a-z]+", str(getattr(user, "email", "") or "").split("@")[0].lower()))
    said = set(re.findall(r"[a-z]+", (name or "").lower()))
    return bool(said) and said <= mine


_ME_WORDS = {"me", "myself", "i", "my", "self"}


def _me_spec(user: Any) -> dict[str, Any] | None:
    """The person asking, as a task owner. None when their email is not known (then they are asked who should do it)."""
    email = str(getattr(user, "email", "") or "").strip().lower()
    if not email:
        return None
    name = next((str(getattr(user, f)).strip() for f in ("name", "display_name", "full_name") if getattr(user, f, None)), "") or email
    return {"id": email, "name": name, "email": email, "role": None, "department": None}


class SplitBody(BaseModel):
    message: str
    organization_id: str


@router.post("/split-requests")
async def split_requests(body: SplitBody, current_user=Depends(get_current_user)):
    """`multi` is true only when the message really holds two or more requests. Any problem (no database, the AI
    failing, an unreadable answer) answers "not several", so the normal chat carries on exactly as before."""
    if not looks_like_several(body.message):
        return NOT_SEVERAL
    db = get_database()
    if db is None:
        return NOT_SEVERAL
    team = _list_team_members(db, body.organization_id, 60)
    today = today_local()
    try:
        raw = await _ask_model(build_prompt(body.message, [m["name"] for m in team], today), SPLIT_SYSTEM)
    except Exception as e:  # the chat must not break because this helper did
        logger.warning("Splitting a message failed: %s", e.__class__.__name__)
        return NOT_SEVERAL
    parsed = parse_response(raw, today)
    if len(parsed) < 2:
        return NOT_SEVERAL

    omitted = max(0, len(parsed) - MAX_ITEMS)   # requests beyond the card's rows: the card says how many were left out
    rows = []
    for index, item in enumerate(parsed[:MAX_ITEMS]):
        assignees: list[dict[str, Any]] = []
        unresolved: list[str] = []
        attendees: list[str] = []
        unresolved_attendees: list[str] = []
        if item["kind"] == "task" and item["assignee_name"]:
            # "Prince and me": "me" (or your own name) is you, who may have no team record; the others are looked up
            others, mine = [], False
            for nm in _parse_assignee_names(item["assignee_name"]):
                if nm.lower() in _ME_WORDS or _is_me(current_user, nm):
                    mine = True
                else:
                    others.append(nm)
            matched, unresolved = _resolve_assignees(db, body.organization_id, assignee_name=others) if others else ([], [])
            assignees = [_employee_assignee_spec(m) for m in matched]
            me = _me_spec(current_user) if mine else None
            if me and me["email"].lower() not in {str(a.get("email") or "").lower() for a in assignees}:
                assignees.append(me)
        elif item["kind"] == "meeting":
            for name in item["attendee_names"]:
                found = _find_employee(db, body.organization_id, name)
                if not found and _is_me(current_user, name):
                    continue            # the meeting is yours already: you do not need to be found on the team to be in it
                if found:
                    attendees.append(found.get("full_name") or found.get("name") or found.get("email") or name)
                else:
                    unresolved_attendees.append(name)
        rows.append(settle(item, index, assignees, unresolved, attendees, unresolved_attendees, default_due_date(today)))
    return {"multi": True, "items": rows, "omitted": omitted, "auto": auto_assignable(rows, omitted)}


class ResultsBody(BaseModel):
    timestamp: int           # the card's message, as the chat numbers its messages (milliseconds)
    results: dict[str, Any]


@router.patch("/sessions/{session_id}/multi-results")
async def save_multi_results(session_id: str, body: ResultsBody, current_user=Depends(get_current_user)):
    """Remember what happened to each row of a several-requests card, so that after a reload the card shows the
    results instead of a Confirm button that would create the same tasks twice."""
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")
    _get_session_or_404(db, session_id, getattr(current_user, "id", None))
    results = clean_results(body.results)
    if not results:
        raise HTTPException(status_code=400, detail="No valid results to save")
    done = db.assistant_sessions.update_one(
        {"_id": ObjectId(session_id), "messages.timestamp": body.timestamp},
        {"$set": {"messages.$.multi_results": results}},
    )
    return {"saved": done.matched_count == 1}
