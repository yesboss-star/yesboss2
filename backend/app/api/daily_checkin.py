"""The owner's daily 5-minute check-in bot.

Every answer the owner gives the bot is saved here, one record per owner per day (``daily_checkins``). The
owner's own settings (how often to be asked, a snooze, where the bubble sits on a phone) live on their ``users``
record under ``daily_checkin``. Owners only: the bot is for the person who runs the company.
"""
import asyncio
import json
import logging
import re
from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from ..core.database import get_database
from ..dependencies.auth import get_current_user
from ..dependencies.scope import is_org_owner, user_email, user_id
from ..utils.dates import default_due_date, today_local

logger = logging.getLogger("yesboss.daily_checkin")
router = APIRouter()

MAX_PRIORITIES = 10
MOODS = ("great", "good", "meh", "rough")
DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


# ---------------------------------------------------------------- shapes
class Progress(BaseModel):
    """Whatever the bot has learned so far. Only the fields that are sent are saved."""
    organization_id: str
    engage: Literal["every_day", "custom"] | None = None
    days: list[str] | None = None
    mood: Literal["great", "good", "meh", "rough"] | None = None
    mood_note: str | None = Field(None, max_length=1000)
    priorities: list[str] | None = None
    weekly_goal: str | None = Field(None, max_length=300)
    suggestion: str | None = Field(None, max_length=1000)
    suggestion_source: Literal["own", "A", "B", "C", "other"] | None = None
    open_answer: str | None = Field(None, max_length=1000)
    yesterday_result: Literal["all", "some", "none"] | None = None   # how yesterday's priorities went
    carried_over: list[str] | None = None                             # unfinished ones the owner moved to today


class React(BaseModel):
    organization_id: str
    step: Literal["mood_note", "priorities", "goal", "suggestion", "open_answer"]
    text: str = Field(..., max_length=1000)


class OrgOnly(BaseModel):
    organization_id: str


class Snooze(BaseModel):
    organization_id: str
    mode: Literal["hour", "tomorrow", "skip"]


class Prefs(BaseModel):
    organization_id: str
    bubble_side: Literal["left", "right"] | None = None
    bubble_y: float | None = Field(None, ge=0, le=1)   # 0 = top of the screen, 1 = bottom


class SuggestAsk(BaseModel):
    organization_id: str
    mood: str | None = Field(None, max_length=20)
    priorities: list[str] = []
    weekly_goal: str | None = Field(None, max_length=300)
    idea: str | None = Field(None, max_length=1000)


# ---------------------------------------------------------------- helpers
def _db():
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")
    return db


async def _owner(db, organization_id: str, current_user) -> str:
    """The signed-in owner's id (403 for anyone else)."""
    if not await is_org_owner(db, organization_id, current_user):
        raise HTTPException(status_code=403, detail="Only the owner has the daily check-in")
    uid = user_id(current_user) or user_email(current_user)
    if not uid:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return uid


def _clean_list(items: list[str] | None, limit: int, size: int) -> list[str]:
    out: list[str] = []
    for raw in items or []:
        text = re.sub(r"\s+", " ", str(raw or "")).strip()[:size]
        if text and text not in out:
            out.append(text)
    return out[:limit]


def _day_doc(db, org: str, uid: str, day: str) -> dict | None:
    return db.daily_checkins.find_one({"organization_id": org, "user_id": uid, "date": day})


def _public(doc: dict | None) -> dict | None:
    if not doc:
        return None
    out = {k: v for k, v in doc.items() if k not in ("_id", "script")}
    for key in ("created_at", "updated_at", "completed_at"):
        if isinstance(out.get(key), datetime):
            out[key] = out[key].isoformat() + "Z"
    return out


def _prefs(db, uid: str, email: str | None) -> dict:
    row = db.users.find_one({"uid": uid}, {"daily_checkin": 1}) if uid else None
    if not row and email:
        row = db.users.find_one({"email": email}, {"daily_checkin": 1})
    p = (row or {}).get("daily_checkin") or {}
    return {
        "engage": p.get("engage") or "every_day",
        "engage_set": bool(p.get("engage")),     # False until the owner has answered "how do you want to engage?" once
        "days": p.get("days") or [],
        "snooze_until": p.get("snooze_until"),
        "skip_date": p.get("skip_date"),
        "bubble_side": p.get("bubble_side") or "right",
        "bubble_y": p.get("bubble_y") if isinstance(p.get("bubble_y"), (int, float)) else 0.6,
    }


def _save_prefs(db, uid: str, email: str | None, changes: dict) -> None:
    sets = {f"daily_checkin.{k}": v for k, v in changes.items()}
    res = db.users.update_one({"uid": uid}, {"$set": sets})
    if not res.matched_count and email:
        db.users.update_one({"email": email}, {"$set": sets})


def _streak(db, org: str, uid: str, today: date) -> int:
    """How many days in a row (ending today, or yesterday if today is not done yet) the owner finished the check-in."""
    done = {d["date"] for d in db.daily_checkins.find(
        {"organization_id": org, "user_id": uid, "completed": True}, {"date": 1}).sort("date", -1).limit(120)}
    day = today if today.isoformat() in done else today - timedelta(days=1)
    n = 0
    while day.isoformat() in done:
        n += 1
        day -= timedelta(days=1)
    return n


def _is_due(prefs: dict, doc: dict | None, now: datetime, today: date) -> bool:
    if doc and doc.get("completed"):
        return False
    if prefs["skip_date"] == today.isoformat():
        return False
    until = prefs.get("snooze_until")
    if until:
        try:
            if datetime.fromisoformat(str(until).replace("Z", "")) > now:
                return False
        except ValueError:
            pass
    if prefs["engage"] == "custom" and prefs["days"]:
        return DAY_NAMES[today.weekday()] in prefs["days"]
    return True


# ---------------------------------------------------------------- today's state
@router.get("/today")
async def today_state(organization_id: str = Query(...), current_user=Depends(get_current_user)):
    db = _db()
    uid = await _owner(db, organization_id, current_user)
    today = today_local()
    doc = _day_doc(db, organization_id, uid, today.isoformat())
    prefs = _prefs(db, uid, user_email(current_user))
    return {
        "date": today.isoformat(),
        "due": _is_due(prefs, doc, datetime.utcnow(), today),
        "completed": bool(doc and doc.get("completed")),
        "checkin": _public(doc),
        "prefs": prefs,
        "streak": _streak(db, organization_id, uid, today),
    }


@router.put("/progress")
async def save_progress(body: Progress, current_user=Depends(get_current_user)):
    """Save what the owner has answered so far (called after every answer, so nothing is lost if they close the bot)."""
    db = _db()
    uid = await _owner(db, body.organization_id, current_user)
    today = today_local().isoformat()
    sets: dict = {}
    if body.mood is not None:
        sets["mood"] = body.mood
    if body.mood_note is not None:
        sets["mood_note"] = re.sub(r"[ \t]+", " ", body.mood_note).strip()
    if body.priorities is not None:
        sets["priorities"] = _clean_list(body.priorities, MAX_PRIORITIES, 200)
    if body.weekly_goal is not None:
        sets["weekly_goal"] = re.sub(r"[ \t]+", " ", body.weekly_goal).strip()
    if body.suggestion is not None:
        sets["suggestion"] = re.sub(r"[ \t]+", " ", body.suggestion).strip()
    if body.suggestion_source is not None:
        sets["suggestion_source"] = body.suggestion_source
    if body.open_answer is not None:
        sets["open_answer"] = re.sub(r"[ \t]+", " ", body.open_answer).strip()
    if body.yesterday_result is not None:
        sets["yesterday_result"] = body.yesterday_result
    if body.carried_over is not None:
        sets["carried_over"] = _clean_list(body.carried_over, MAX_PRIORITIES, 200)
    if body.engage is not None:
        days = [d for d in (body.days or []) if d in DAY_NAMES] if body.engage == "custom" else []
        if body.engage == "custom" and not days:
            raise HTTPException(status_code=422, detail="Pick at least one day")
        sets["engage"] = body.engage
        sets["days"] = days
        _save_prefs(db, uid, user_email(current_user), {"engage": body.engage, "days": days})
    now = datetime.utcnow()
    sets["updated_at"] = now
    db.daily_checkins.update_one(
        {"organization_id": body.organization_id, "user_id": uid, "date": today},
        {"$set": sets, "$setOnInsert": {"email": user_email(current_user), "created_at": now, "completed": False,
                                        "tasks_added": False, "goal_saved": False}},
        upsert=True,
    )
    return {"checkin": _public(_day_doc(db, body.organization_id, uid, today))}


@router.post("/complete")
async def complete(body: OrgOnly, current_user=Depends(get_current_user)):
    db = _db()
    uid = await _owner(db, body.organization_id, current_user)
    today = today_local()
    now = datetime.utcnow()
    db.daily_checkins.update_one(
        {"organization_id": body.organization_id, "user_id": uid, "date": today.isoformat()},
        {"$set": {"completed": True, "completed_at": now, "updated_at": now},
         "$setOnInsert": {"email": user_email(current_user), "created_at": now, "tasks_added": False, "goal_saved": False}},
        upsert=True,
    )
    _save_prefs(db, uid, user_email(current_user), {"snooze_until": None, "skip_date": None})
    return {"completed": True, "streak": _streak(db, body.organization_id, uid, today)}


@router.post("/snooze")
async def snooze(body: Snooze, current_user=Depends(get_current_user)):
    db = _db()
    uid = await _owner(db, body.organization_id, current_user)
    now = datetime.utcnow()
    today = today_local()
    if body.mode == "hour":
        changes = {"snooze_until": (now + timedelta(hours=1)).isoformat(), "skip_date": None}
    else:   # "tomorrow" and "skip" both leave today alone: the bot is due again on the next day
        changes = {"snooze_until": None, "skip_date": today.isoformat()}
    _save_prefs(db, uid, user_email(current_user), changes)
    return {"snoozed": body.mode}


@router.put("/prefs")
async def save_prefs(body: Prefs, current_user=Depends(get_current_user)):
    """Where the bubble sits on a phone (so it is in the same place next time)."""
    db = _db()
    uid = await _owner(db, body.organization_id, current_user)
    changes = {}
    if body.bubble_side is not None:
        changes["bubble_side"] = body.bubble_side
    if body.bubble_y is not None:
        changes["bubble_y"] = round(body.bubble_y, 3)
    if changes:
        _save_prefs(db, uid, user_email(current_user), changes)
    return {"saved": True}


# ---------------------------------------------------------------- what the bot says today
def _ensure_day(db, org: str, uid: str, email: str | None, day: str) -> None:
    now = datetime.utcnow()
    db.daily_checkins.update_one(
        {"organization_id": org, "user_id": uid, "date": day},
        {"$setOnInsert": {"email": email, "created_at": now, "updated_at": now, "completed": False,
                          "tasks_added": False, "goal_saved": False}},
        upsert=True)


@router.get("/script")
async def todays_script(organization_id: str = Query(...), current_user=Depends(get_current_user)):
    """Today's lines for the bot, built from the owner's own history (yesterday, patterns, what they skip).
    Built once a day and saved, so reopening the bot says the same things and the AI is asked only once."""
    from ..core import daily_checkin_talk as talk

    db = _db()
    uid = await _owner(db, organization_id, current_user)
    email = user_email(current_user)
    today = today_local()
    day = today.isoformat()
    _ensure_day(db, organization_id, uid, email, day)
    doc = _day_doc(db, organization_id, uid, day) or {}
    if doc.get("script"):
        return {"script": doc["script"]}
    prefs = _prefs(db, uid, email)
    ctx = talk.build_context(db, organization_id, uid, today, _streak(db, organization_id, uid, today), prefs["engage_set"])
    script = talk.rule_script(ctx)
    script = await talk.ai_script(ctx, script)
    # only the first request of the day saves; a second one at the same moment just reads it back
    db.daily_checkins.update_one(
        {"organization_id": organization_id, "user_id": uid, "date": day, "script": {"$exists": False}},
        {"$set": {"script": script, "script_source": script["source"], "open_question": script["open_question"],
                  "updated_at": datetime.utcnow()}})
    saved = _day_doc(db, organization_id, uid, day) or {}
    return {"script": saved.get("script") or script}


@router.post("/react")
async def react(body: React, current_user=Depends(get_current_user)):
    """One short reply to what the owner just wrote. `line` is null when the AI is off, and the bot uses a prepared line."""
    from ..core import daily_checkin_talk as talk

    db = _db()
    await _owner(db, body.organization_id, current_user)
    line = await talk.ai_reaction(body.step, body.text)
    return {"line": line, "source": "ai" if line else "rules"}


# ---------------------------------------------------------------- suggestions (A, B, C)
FALLBACK = [
    "Send me a 2-line summary every morning",
    "Nudge me about approvals that are waiting on me",
    "Draft my weekly review on Friday evening",
]


def _parse_options(raw: str) -> list[str]:
    """Three short ideas out of whatever the AI returned (a JSON list, or one idea per line)."""
    text = (raw or "").strip()
    items: list = []
    match = re.search(r"\[.*\]", text, re.S)
    if match:
        try:
            items = json.loads(match.group(0))
        except ValueError:
            items = []
    if not items:
        items = [re.sub(r"^[\s\-*\d.)]+", "", line) for line in text.splitlines()]
    return _clean_list([str(i) for i in items if isinstance(i, (str, int, float))], 3, 110)


@router.post("/suggestions")
async def suggestions(body: SuggestAsk, current_user=Depends(get_current_user)):
    db = _db()
    await _owner(db, body.organization_id, current_user)
    options: list[str] = []
    source = "fallback"
    try:
        from ..core.ai_client import get_ai_response
        from ..core.capture_analysis import llm_available
        if llm_available():
            facts = [
                f"Mood today: {body.mood}" if body.mood else "",
                "Top priorities: " + "; ".join(_clean_list(body.priorities, MAX_PRIORITIES, 200)) if body.priorities else "",
                f"Weekly goal: {body.weekly_goal}" if body.weekly_goal else "",
                f"Their own idea so far: {body.idea}" if body.idea else "",
            ]
            prompt = (
                "A business owner just did a daily check-in with their work assistant.\n"
                + "\n".join(f for f in facts if f)
                + "\n\nSuggest 3 different, practical ways the assistant could help this owner. Each is one short "
                  "sentence (under 90 characters), starts with a verb, and is specific to what they said. "
                  'Reply with only a JSON list of 3 strings, like ["...","...","..."].'
            )
            raw = await asyncio.wait_for(get_ai_response(
                prompt, system_prompt="You are a concise, friendly assistant for a company owner.",
                temperature=0.8, max_tokens=300), timeout=20)
            options = _parse_options(raw)
            source = "ai" if len(options) == 3 else "fallback"
    except Exception as e:  # the AI being down must never break the check-in
        logger.warning("daily check-in suggestions fell back: %s", e)
    if len(options) != 3:
        options, source = FALLBACK, "fallback"
    return {"options": options, "source": source}


# ---------------------------------------------------------------- turn answers into real work
@router.post("/add-tasks")
async def add_tasks(body: OrgOnly, current_user=Depends(get_current_user)):
    """Create today's priorities as tasks for the owner (once a day), through the normal task code."""
    from .tasks import TaskCreate, create_task

    db = _db()
    uid = await _owner(db, body.organization_id, current_user)
    today = today_local().isoformat()
    doc = _day_doc(db, body.organization_id, uid, today) or {}
    if doc.get("tasks_added"):
        return {"created": 0, "already": True}
    titles = _clean_list(doc.get("priorities"), MAX_PRIORITIES, 200)
    if not titles:
        raise HTTPException(status_code=400, detail="No priorities saved today")
    owner_email = user_email(current_user)
    ids = []
    for title in titles:
        res = await create_task(
            TaskCreate(title=title, description="Added from my daily check-in", priority="high",
                       assignee_email=owner_email, due_date=default_due_date(), organization_id=body.organization_id),
            organization_id=body.organization_id, current_user=current_user)
        ids.append(str(res["task"]["_id"]))
    db.daily_checkins.update_one(
        {"organization_id": body.organization_id, "user_id": uid, "date": today},
        {"$set": {"tasks_added": True, "task_ids": ids, "updated_at": datetime.utcnow()}})
    return {"created": len(ids), "already": False}


@router.post("/save-goal")
async def save_goal(body: OrgOnly, current_user=Depends(get_current_user)):
    """Save today's weekly goal as a real goal that ends this Sunday (once a day)."""
    from .goals import GoalCreate, create_goal

    db = _db()
    uid = await _owner(db, body.organization_id, current_user)
    today = today_local()
    doc = _day_doc(db, body.organization_id, uid, today.isoformat()) or {}
    if doc.get("goal_saved"):
        return {"saved": False, "already": True}
    title = (doc.get("weekly_goal") or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="No weekly goal saved today")
    sunday = today + timedelta(days=6 - today.weekday())
    res = await create_goal(
        GoalCreate(title=title, description="Weekly goal from my daily check-in", priority="medium",
                   goal_type="short_term", duration="one_time", due_date=sunday.isoformat(),
                   assignee_email=user_email(current_user), organization_id=body.organization_id),
        current_user=current_user)
    goal_id = str((res.get("goal") or {}).get("_id") or "")
    db.daily_checkins.update_one(
        {"organization_id": body.organization_id, "user_id": uid, "date": today.isoformat()},
        {"$set": {"goal_saved": True, "goal_id": goal_id, "updated_at": datetime.utcnow()}})
    return {"saved": True, "already": False}


@router.get("/history")
async def history(organization_id: str = Query(...), limit: int = Query(14, ge=1, le=60),
                  current_user=Depends(get_current_user)):
    """The last days of check-ins, newest first (mood trend and what the owner said)."""
    db = _db()
    uid = await _owner(db, organization_id, current_user)
    rows = db.daily_checkins.find({"organization_id": organization_id, "user_id": uid}).sort("date", -1).limit(limit)
    return {"checkins": [_public(r) for r in rows]}
