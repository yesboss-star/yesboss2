"""Let's Talk: split one message that holds several requests into separate rows for ONE confirmation card.

This endpoint creates nothing. It only reads the message and the team, and answers with the requests it found and
what is still missing for each (who should do a task, who a meeting is with). The chat shows the rows; creating
the tasks and finding meeting times stays with the existing, confirmed flows.
"""
import logging
from typing import Any

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..core.database import get_database
from ..core.request_splitter import MAX_ITEMS, SPLIT_SYSTEM, build_prompt, clean_results, looks_like_several, parse_response, settle
from ..dependencies.auth import get_current_user
from ..utils.dates import default_due_date, today_local
from .assistant import _employee_assignee_spec, _find_employee, _get_session_or_404, _list_team_members, _resolve_assignees

logger = logging.getLogger("yesboss.api.request_split")
router = APIRouter()

NOT_SEVERAL: dict[str, Any] = {"multi": False, "items": []}


async def _ask_model(prompt: str, system: str) -> str:
    from ..core.ai_client import get_ai_response

    return await get_ai_response(prompt=prompt, system_prompt=system, temperature=0.1, max_tokens=1800)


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
            matched, unresolved = _resolve_assignees(db, body.organization_id, assignee_name=item["assignee_name"])
            assignees = [_employee_assignee_spec(m) for m in matched]
        elif item["kind"] == "meeting":
            for name in item["attendee_names"]:
                found = _find_employee(db, body.organization_id, name)
                if found:
                    attendees.append(found.get("full_name") or found.get("name") or found.get("email") or name)
                else:
                    unresolved_attendees.append(name)
        rows.append(settle(item, index, assignees, unresolved, attendees, unresolved_attendees, default_due_date(today)))
    return {"multi": True, "items": rows, "omitted": omitted}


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
