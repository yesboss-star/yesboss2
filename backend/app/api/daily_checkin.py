"""The owner's daily 5-minute check-in bot.

Every answer the owner gives the bot is saved here, one record per owner per day (``daily_checkins``). The
owner's own settings (how often to be asked, a snooze, where the bubble sits on a phone) live on their ``users``
record under ``daily_checkin``. Owners only: the bot is for the person who runs the company.
"""
import asyncio
import json
import logging
import re
import time
from collections import defaultdict, deque
from datetime import date, datetime, timedelta
from typing import Literal

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from ..core.database import get_database
from ..dependencies.auth import get_current_user
from ..dependencies.scope import is_org_owner, user_email, user_id
from ..utils.dates import default_due_date, normalize_due_date, today_local

logger = logging.getLogger("yesboss.daily_checkin")
router = APIRouter()

MAX_PRIORITIES = 10
SOURCE = "daily_checkin"            # marks the tasks and goals the bot made, so owner alerts and digests can leave them alone
LOCK_SECONDS = 60                   # how long one "add my tasks" request holds the day's claim
AI_CALLS_PER_HOUR = 30              # per owner, for /react, /suggestions and /script (cost control, normal use never hits it)
_ai_calls: dict[str, deque] = defaultdict(deque)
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
    goal_check: Literal["changed", "other", "same"] | None = None     # "has your goal changed / are you working on something else?"
    goal_check_note: str | None = Field(None, max_length=500)
    # questions the owner was asked today and passed on (skipped, or nothing to answer): never asked again today, even after a refresh
    focus_answer: str | None = Field(None, max_length=500)             # the answer to the one question the daily plan asked about a real item
    seen: list[Literal["prios", "goal", "sug", "open", "team", "links", "focus"]] | None = None


class React(BaseModel):
    organization_id: str
    step: Literal["mood_note", "priorities", "goal", "suggestion", "open_answer", "focus_answer"]
    text: str = Field(..., max_length=1000)


class ActionBody(BaseModel):
    """One change the bot proposed and the owner said yes to. Everything is checked again here; nothing is trusted from the page."""
    organization_id: str
    kind: Literal["add_priority", "create_task", "reschedule"]
    text: str | None = Field(None, max_length=200)
    task_id: str | None = Field(None, max_length=40)
    date: str | None = Field(None, max_length=10)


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


def _ai_budget(uid: str) -> None:
    """Allow at most AI_CALLS_PER_HOUR AI-backed requests an hour for one owner; 429 after that."""
    now = time.monotonic()
    calls = _ai_calls[uid]
    while calls and now - calls[0] > 3600:
        calls.popleft()
    if len(calls) >= AI_CALLS_PER_HOUR:
        raise HTTPException(status_code=429, detail="Too many requests, please try again in a little while")
    calls.append(now)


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
    out = {k: v for k, v in doc.items() if k not in ("_id", "script", "team_watch", "team_watch_sent", "link_suggestions")}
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
        # this week's goal as the owner last said it (the Daily brief shows it)
        "week_goal": next((d["weekly_goal"] for d in db.daily_checkins.find(
            {"organization_id": organization_id, "user_id": uid, "weekly_goal": {"$nin": [None, ""]},
             "date": {"$gte": (today - timedelta(days=today.weekday())).isoformat()}}).sort("date", -1).limit(1)), None),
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
    if body.goal_check is not None:
        sets["goal_check"] = body.goal_check
    if body.focus_answer is not None:
        sets["focus_answer"] = re.sub(r"[ \t]+", " ", body.focus_answer).strip()
    if body.goal_check_note is not None:
        sets["goal_check_note"] = re.sub(r"[ \t]+", " ", body.goal_check_note).strip()
    if body.engage is not None:
        days = [d for d in (body.days or []) if d in DAY_NAMES] if body.engage == "custom" else []
        if body.engage == "custom" and not days:
            raise HTTPException(status_code=422, detail="Pick at least one day")
        sets["engage"] = body.engage
        sets["days"] = days
        _save_prefs(db, uid, user_email(current_user), {"engage": body.engage, "days": days})
    now = datetime.utcnow()
    sets["updated_at"] = now
    update: dict = {"$set": sets, "$setOnInsert": {"email": user_email(current_user), "created_at": now, "completed": False,
                                                   "tasks_added": False, "goal_saved": False}}
    if body.seen:
        update["$addToSet"] = {"seen": {"$each": list(dict.fromkeys(body.seen))}}
    db.daily_checkins.update_one({"organization_id": body.organization_id, "user_id": uid, "date": today}, update, upsert=True)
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
    _ai_budget(uid)
    email = user_email(current_user)
    today = today_local()
    day = today.isoformat()
    _ensure_day(db, organization_id, uid, email, day)
    doc = _day_doc(db, organization_id, uid, day) or {}
    if doc.get("script"):
        return {"script": doc["script"]}
    prefs = _prefs(db, uid, email)
    from ..core import goal_links as gl
    from ..core import team_watch as tw

    ctx = talk.build_context(db, organization_id, uid, today, _streak(db, organization_id, uid, today), prefs["engage_set"],
                             digest=talk.company_digest(db, organization_id, email),
                             goal_check=tw.ungoaled(db, organization_id), team_count=len(tw.underperformers(db, organization_id)),
                             links_possible=gl.possible(db, organization_id), owner_email=email or "")
    script = talk.rule_script(ctx)
    script = talk.apply_plan(script, await talk.ai_plan(ctx, script), ctx)      # which topics, in what order, with which chips (checked against real data)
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
    uid = await _owner(db, body.organization_id, current_user)
    _ai_budget(uid)
    email = user_email(current_user)
    if body.step not in talk.ACTION_STEPS:
        line = await talk.ai_reaction(body.step, body.text)
        return {"line": line, "action": None, "source": "ai" if line else "rules"}
    # understand it with the owner's real work in view; a change is only proposed here, never made
    out = await talk.ai_understand(body.step, body.text, {"company_right_now": talk.company_digest(db, body.organization_id, email)},
                                   _my_open_tasks(db, body.organization_id, email), today_local())
    return {"line": out["line"], "action": out["action"], "source": "ai" if (out["line"] or out["action"]) else "rules"}


def _mine_query(org: str, email: str | None, with_bot_tasks: bool = False) -> dict:
    """The owner's own open tasks (the bot's own are left out unless asked for)."""
    e = (email or "").lower()
    q = {"organization_id": org, "$or": [{"assignee_email": e}, {"assignee_id": e}],
         "status": {"$nin": ["completed", "approved", "archived", "cancelled", "canceled", "done"]}}
    if not with_bot_tasks:
        q["source"] = {"$ne": SOURCE}
    return q


def _my_open_tasks(db, org: str, email: str | None, limit: int = 15) -> list[dict]:
    if not email:
        return []
    return list(db.tasks.find(_mine_query(org, email), {"title": 1, "due_date": 1, "status": 1}).sort("due_date", 1).limit(limit))


@router.post("/apply-action")
async def apply_action(body: ActionBody, current_user=Depends(get_current_user)):
    """Carry out ONE change the bot proposed and the owner confirmed. Only the owner's own list and tasks can change; nobody is notified."""
    from ..core.deadline_history import record_change
    from ..core.identity import canonical_assignee_payload
    from .tasks import push_new_task_to_providers, sync_task_to_provider

    db = _db()
    uid = await _owner(db, body.organization_id, current_user)
    org = body.organization_id
    email = user_email(current_user)
    today = today_local()
    day = today.isoformat()
    now = datetime.utcnow()
    text = re.sub(r"\s+", " ", body.text or "").strip()

    if body.kind == "add_priority":
        if not text:
            raise HTTPException(status_code=422, detail="Nothing to add")
        have = _clean_list((_day_doc(db, org, uid, day) or {}).get("priorities"), MAX_PRIORITIES, 200)
        if text.lower() in {h.lower() for h in have}:
            return {"done": False, "message": "That is already on today's list 👍", "priorities": have}
        if len(have) >= MAX_PRIORITIES:
            return {"done": False, "message": f"Today's list is full ({MAX_PRIORITIES}).", "priorities": have}
        have.append(text[:200])
        db.daily_checkins.update_one({"organization_id": org, "user_id": uid, "date": day},
                                     {"$set": {"priorities": have, "updated_at": now},
                                      "$setOnInsert": {"email": email, "created_at": now, "completed": False, "tasks_added": False, "goal_saved": False}},
                                     upsert=True)
        return {"done": True, "message": "Added to today's priorities ✅", "priorities": have}

    if body.kind == "create_task":
        if not text:
            raise HTTPException(status_code=422, detail="Give the task a title")
        norm = text.lower()
        if any(re.sub(r"\s+", " ", str(t.get("title") or "")).strip().lower() == norm
               for t in db.tasks.find(_mine_query(org, email, True), {"title": 1})):
            return {"done": False, "message": "You already have that task 👍"}
        canon = canonical_assignee_payload(db, org, assignee_email=email)
        task_doc = {
            "title": text, "description": "Added from my daily check-in", "priority": "medium", "status": "pending",
            "goal_id": None, "assignee_id": canon["assignee_id"], "assignee_email": canon["assignee_email"],
            "department": None, "due_date": normalize_due_date(default_due_date()), "dependencies": [], "reviewers": [],
            "organization_id": org, "created_by": uid, "created_at": now, "updated_at": now,
            "escalation_level": 0, "owner_escalated": False, "owner_escalated_at": None, "source": SOURCE,
        }
        res = db.tasks.insert_one(task_doc)
        task_doc["_id"] = str(res.inserted_id)
        push_new_task_to_providers(db, task_doc, org)
        return {"done": True, "message": "Task created for you ✅"}

    # reschedule: only the owner's own open task, one person only, a date from today to 60 days ahead
    try:
        when = date.fromisoformat((body.date or "")[:10])
        oid = ObjectId(body.task_id or "")
    except Exception:
        raise HTTPException(status_code=422, detail="That task or date is not valid")
    if not (today <= when <= date.fromordinal(today.toordinal() + 60)):
        raise HTTPException(status_code=422, detail="Pick a date from today to 60 days ahead")
    task = db.tasks.find_one({"_id": oid, **_mine_query(org, email, True)})
    if not task:
        raise HTTPException(status_code=404, detail="I could not find that open task of yours")
    ids = task.get("assignee_id")
    if isinstance(ids, list) and len({str(i).lower() for i in ids if i}) > 1:
        raise HTTPException(status_code=409, detail="This task is shared with others, so change its date from the Tasks page")
    new_due = normalize_due_date(when.isoformat())
    db.tasks.update_one({"_id": oid}, {"$set": {"due_date": new_due, "updated_at": now}})
    record_change(db, oid, task.get("due_date"), new_due, by_name=_owner_name(db, uid, email), by_email=email or "", by_id=uid, source="yesboss")
    fresh = db.tasks.find_one({"_id": oid})
    fresh["_id"] = str(fresh["_id"])
    asyncio.create_task(sync_task_to_provider(db, fresh, org, task))          # the same Google / Zoho update the Tasks page does
    return {"done": True, "message": f"Moved to {when.strftime('%d %b')} ✅"}


# ---------------------------------------------------------------- the team: who is falling behind
class NotifyBody(BaseModel):
    organization_id: str
    employee_email: str
    to: Literal["manager", "employee"] = "manager"


class AssignManager(BaseModel):
    organization_id: str
    employee_email: str
    manager_email: str


def _owner_name(db, uid: str, email: str | None) -> str:
    row = db.users.find_one({"uid": uid}) or {}
    return row.get("full_name") or row.get("name") or row.get("display_name") or (email or "the owner").split("@")[0].title()


def _members_list(db, org: str) -> list[dict]:
    from ..core import team_watch as tw

    return sorted(({"email": e, "name": tw._name(m, e)} for e, m in tw._members(db, org).items()), key=lambda m: m["name"].lower())


@router.get("/team-watch")
async def team_watch(organization_id: str = Query(...), current_user=Depends(get_current_user)):
    """The 2 or 3 people most behind (numbers, likely causes, a suggested improvement plan). Built once a day and saved."""
    from ..core import team_watch as tw

    db = _db()
    uid = await _owner(db, organization_id, current_user)
    email = user_email(current_user)
    day = today_local().isoformat()
    _ensure_day(db, organization_id, uid, email, day)
    cached = (_day_doc(db, organization_id, uid, day) or {}).get("team_watch")
    if not cached:
        _ai_budget(uid)
        items = [tw.entry(p) for p in tw.underperformers(db, organization_id)]
        source = await tw.ai_polish(items)
        db.daily_checkins.update_one(
            {"organization_id": organization_id, "user_id": uid, "date": day, "team_watch": {"$exists": False}},
            {"$set": {"team_watch": {"people": items, "source": source, "built_at": datetime.utcnow()}}})
        cached = (_day_doc(db, organization_id, uid, day) or {}).get("team_watch") or {"people": items, "source": source}
    members = tw._members(db, organization_id)
    people = []
    for p in cached["people"]:
        mgr = str((members.get(p["email"]) or {}).get("manager_email") or "").strip().lower()
        fresh = mgr if mgr in members else None            # the manager may have been set after the list was built
        people.append({**p, "manager_email": fresh, "manager_name": tw._name(members.get(fresh), fresh) if fresh else None})
    return {"people": people, "members": _members_list(db, organization_id), "source": cached.get("source", "rules")}


@router.post("/team-watch/notify")
async def team_watch_notify(body: NotifyBody, current_user=Depends(get_current_user)):
    """Send the flag about one person to their reporting manager (or, if the owner chooses, to the person directly).
    Only a message: no task is created or changed. The text is built here from the saved numbers, never taken from the page."""
    from ..core import team_watch as tw
    from ..core.notification_service import create_and_deliver

    db = _db()
    uid = await _owner(db, body.organization_id, current_user)
    org = body.organization_id
    today = today_local()
    day = today.isoformat()
    who = body.employee_email.strip().lower()
    doc = _day_doc(db, org, uid, day) or {}
    item = next((p for p in (doc.get("team_watch") or {}).get("people", []) if p["email"] == who), None)
    if not item:
        raise HTTPException(status_code=404, detail="That person is not on today's list")
    members = tw._members(db, org)
    mgr = str((members.get(who) or {}).get("manager_email") or "").strip().lower()
    if body.to == "manager":
        if mgr not in members:
            raise HTTPException(status_code=409, detail="This person has no reporting manager yet")
        recipient = mgr
        item = {**item, "manager_name": tw._name(members.get(mgr), mgr)}
    else:
        recipient = who
    # once per person and recipient a week: the same message must not go out twice
    week_ago = (today - timedelta(days=7)).isoformat()
    if db.daily_checkins.find_one({"organization_id": org, "user_id": uid, "date": {"$gte": week_ago},
                                   "team_watch_sent": {"$elemMatch": {"employee": who, "to": body.to}}}):
        return {"sent": False, "already": True, "to": recipient}
    owner = _owner_name(db, uid, user_email(current_user))
    title, text = (tw.manager_message if body.to == "manager" else tw.employee_message)(item, owner)
    mark = {"employee": who, "to": body.to, "recipient": recipient, "at": datetime.utcnow()}
    db.daily_checkins.update_one({"organization_id": org, "user_id": uid, "date": day}, {"$push": {"team_watch_sent": mark}})
    try:
        await create_and_deliver(user_id=recipient, org_id=org, type="performance_flag", title=title, message=text,
                                 link="/dashboard/task", actor_id=uid, actor_name=owner, email=recipient)
    except Exception:
        db.daily_checkins.update_one({"organization_id": org, "user_id": uid, "date": day}, {"$pull": {"team_watch_sent": {"employee": who, "to": body.to}}})
        raise
    return {"sent": True, "already": False, "to": recipient}


@router.post("/team-watch/assign-manager")
async def team_watch_assign_manager(body: AssignManager, current_user=Depends(get_current_user)):
    """The owner picks a reporting manager for someone who has none (the same field the org chart uses)."""
    from ..core import team_watch as tw

    db = _db()
    await _owner(db, body.organization_id, current_user)
    members = tw._members(db, body.organization_id)
    emp, mgr = body.employee_email.strip().lower(), body.manager_email.strip().lower()
    if emp not in members or mgr not in members:
        raise HTTPException(status_code=404, detail="Both people must be on the org chart")
    if emp == mgr:
        raise HTTPException(status_code=422, detail="A person cannot report to themselves")
    up, seen = mgr, set()                                  # the manager must not already report (even far down) to this person
    while up and up not in seen:
        if up == emp:
            raise HTTPException(status_code=422, detail="That would make a reporting loop")
        seen.add(up)
        up = str((members.get(up) or {}).get("manager_email") or "").strip().lower()
    db.org_chart_members.update_one({"_id": members[emp]["_id"]}, {"$set": {"manager_email": mgr, "updated_at": datetime.utcnow()}})
    return {"assigned": True, "manager_name": tw._name(members[mgr], mgr)}


# ---------------------------------------------------------------- Roger: related tasks -> one goal, or merge into a goal
LINK_SOURCE = "roger_group"          # goals Roger creates are real company work, so (unlike the bot's own) they stay in digests
MAX_DISMISSED = 300


class LinkApply(BaseModel):
    organization_id: str
    suggestion_id: str
    title: str | None = Field(None, max_length=120)


class LinkDismiss(BaseModel):
    organization_id: str
    suggestion_id: str


def _dismissed(db, uid: str, email: str | None) -> set[str]:
    row = db.users.find_one({"uid": uid}, {"daily_checkin": 1}) or (db.users.find_one({"email": email}, {"daily_checkin": 1}) if email else None)
    return set(((row or {}).get("daily_checkin") or {}).get("link_dismissed") or [])


def _set_link_state(db, org: str, uid: str, day: str, sid: str, frm: str, to: str, extra: dict | None = None):
    sets = {"link_suggestions.items.$.state": to, **{f"link_suggestions.items.$.{k}": v for k, v in (extra or {}).items()}}
    return db.daily_checkins.update_one(
        {"organization_id": org, "user_id": uid, "date": day, "link_suggestions.items": {"$elemMatch": {"id": sid, "state": frm}}}, {"$set": sets})


def _still_free(db, org: str, items: list[dict]) -> list[dict]:
    """Keep the open suggestions that are still true: their tasks still have no goal (and the goal is still there)."""
    out = []
    for it in items:
        if it.get("state") != "open":
            continue
        oids = [ObjectId(i) for i in it["task_ids"] if ObjectId.is_valid(i)]
        free = db.tasks.count_documents({"_id": {"$in": oids}, "organization_id": org, "goal_id": {"$in": [None, ""]}})
        if free < (2 if it["kind"] == "group" else 1):
            continue
        if it["kind"] == "merge" and not db.goals.find_one({"_id": ObjectId(it["goal_id"]), "organization_id": org}):
            continue
        out.append({k: it[k] for k in ("id", "kind", "title", "goal_title", "reason", "tasks")})
    return out


@router.get("/goal-links")
async def goal_links(organization_id: str = Query(...), current_user=Depends(get_current_user)):
    """Roger's suggestions for today: groups of related tasks (one new goal) and tasks that fit an existing goal. Built once a day."""
    from ..core import capture_analysis as ca
    from ..core import goal_links as gl
    from ..core import team_watch as tw

    db = _db()
    uid = await _owner(db, organization_id, current_user)
    email = user_email(current_user)
    day = today_local().isoformat()
    _ensure_day(db, organization_id, uid, email, day)
    cached = (_day_doc(db, organization_id, uid, day) or {}).get("link_suggestions")
    if cached is None:
        tasks, goals = gl.free_tasks(db, organization_id), gl.active_goals(db, organization_id)
        members, dismissed = tw._members(db, organization_id), _dismissed(db, uid, email)
        items, source = [], "rules"
        if ca.llm_available() and tasks:
            _ai_budget(uid)
            found = await gl.ai_find(tasks, goals, members)
            items = gl.build(found, tasks, goals, members, dismissed) if found else []
            source = "ai" if items else "rules"
        if not items and tasks:
            items = gl.build(gl.rule_find(tasks, goals), tasks, goals, members, dismissed)
        db.daily_checkins.update_one(
            {"organization_id": organization_id, "user_id": uid, "date": day, "link_suggestions": {"$exists": False}},
            {"$set": {"link_suggestions": {"items": items, "source": source, "built_at": datetime.utcnow()}}})
        cached = (_day_doc(db, organization_id, uid, day) or {}).get("link_suggestions") or {"items": items, "source": source}
    return {"suggestions": _still_free(db, organization_id, cached["items"]), "source": cached.get("source", "rules")}


@router.post("/goal-links/apply")
async def goal_links_apply(body: LinkApply, current_user=Depends(get_current_user)):
    """The owner said yes. A group becomes one new goal (owned by the owner) with the tasks linked to it; a merge links one task to
    an existing goal. Only the goal link of a task changes. Nobody is notified. The suggestion comes from the saved list, never from the page."""
    db = _db()
    uid = await _owner(db, body.organization_id, current_user)
    org, email = body.organization_id, user_email(current_user)
    day = today_local().isoformat()
    items = ((_day_doc(db, org, uid, day) or {}).get("link_suggestions") or {}).get("items") or []
    item = next((i for i in items if i["id"] == body.suggestion_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="That suggestion is not on today's list")
    if item["state"] == "done":
        return {"applied": 0, "already": True}
    if not _set_link_state(db, org, uid, day, item["id"], "open", "applying").modified_count:
        raise HTTPException(status_code=409, detail="That suggestion is being applied or was dismissed")
    try:
        oids = [ObjectId(i) for i in item["task_ids"] if ObjectId.is_valid(i)]
        free = list(db.tasks.find({"_id": {"$in": oids}, "organization_id": org, "goal_id": {"$in": [None, ""]}}))
        goal_id, goal_title = item.get("goal_id"), item.get("goal_title") or item["title"]
        if item["kind"] == "merge":
            if not db.goals.find_one({"_id": ObjectId(goal_id), "organization_id": org}):
                raise HTTPException(status_code=409, detail="That goal no longer exists")
        elif len(free) >= 2:
            goal_id, goal_title = _make_group_goal(db, org, uid, email, free, (body.title or "").strip() or item["title"])
        if not free or (item["kind"] == "group" and len(free) < 2):
            _set_link_state(db, org, uid, day, item["id"], "applying", "done", {"gone": True})
            return {"applied": 0, "already": False, "gone": True}
        now = datetime.utcnow()
        db.tasks.update_many({"_id": {"$in": [t["_id"] for t in free]}, "goal_id": {"$in": [None, ""]}}, {"$set": {"goal_id": goal_id, "updated_at": now}})
    except Exception:
        _set_link_state(db, org, uid, day, item["id"], "applying", "open")
        raise
    _set_link_state(db, org, uid, day, item["id"], "applying", "done", {"goal_id": goal_id})
    return {"applied": len(free), "already": False, "goal_id": goal_id, "goal_title": goal_title}


def _make_group_goal(db, org: str, uid: str, email: str | None, tasks: list[dict], title: str) -> tuple[str, str]:
    """One new goal for a group of tasks. Written directly (no notifications, no provider sync): the owner owns it, the tasks keep their assignees."""
    from ..core.identity import canonical_assignee_payload
    from ..core.owner_alerts import as_naive_utc

    title = re.sub(r"\s+", " ", title).strip()[:120] or "Related tasks"
    canon = canonical_assignee_payload(db, org, assignee_email=email)
    rank = {"urgent": 3, "high": 2, "medium": 1, "low": 0}
    top = max(tasks, key=lambda t: rank.get(str(t.get("priority") or "medium").lower(), 1))
    depts = [t.get("department") for t in tasks if t.get("department")]
    dues = [d for d in (as_naive_utc(t.get("due_date")) for t in tasks) if d]
    now = datetime.utcnow()
    doc = {"title": title, "description": f"Grouped by Roger from {len(tasks)} related tasks.", "priority": str(top.get("priority") or "medium").lower(),
           "timeline": None, "due_date": max(dues).date().isoformat() if dues else None,
           "department": max(set(depts), key=depts.count) if depts else None,
           "assignee_id": canon["assignee_id"], "assignee_name": canon["assignee_name"], "assignee_email": canon["assignee_email"],
           "reviewer_id": [], "reviewer_name": [], "organization_id": org, "created_by": uid, "status": "active", "goal_type": "short_term",
           "duration": "one_time", "end_date": None, "parent_goal_id": None, "sub_goal_ids": [], "is_default": False, "industry": "",
           "micro_vertical": "", "source": LINK_SOURCE, "created_at": now, "updated_at": now}
    return str(db.goals.insert_one(doc).inserted_id), title


@router.post("/goal-links/dismiss")
async def goal_links_dismiss(body: LinkDismiss, current_user=Depends(get_current_user)):
    """The owner said no. Roger remembers and does not suggest the same thing again."""
    db = _db()
    uid = await _owner(db, body.organization_id, current_user)
    org, email = body.organization_id, user_email(current_user)
    day = today_local().isoformat()
    items = ((_day_doc(db, org, uid, day) or {}).get("link_suggestions") or {}).get("items") or []
    item = next((i for i in items if i["id"] == body.suggestion_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="That suggestion is not on today's list")
    _set_link_state(db, org, uid, day, item["id"], "open", "dismissed")
    kept = (list(_dismissed(db, uid, email)) + [item["key"]])[-MAX_DISMISSED:]
    _save_prefs(db, uid, email, {"link_dismissed": list(dict.fromkeys(kept))})
    return {"dismissed": True}


# ---------------------------------------------------------------- suggestions (A, B, C)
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
    uid = await _owner(db, body.organization_id, current_user)
    _ai_budget(uid)
    options: list[str] = []
    source = "none"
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
            source = "ai" if len(options) == 3 else "none"
    except Exception as e:  # the AI being down must never break the check-in
        logger.warning("daily check-in suggestions unavailable: %s", e)
    if len(options) != 3:
        return {"options": [], "source": "none"}      # no made-up ideas: the bot tells the owner and lets them write their own
    return {"options": options, "source": source}


# ---------------------------------------------------------------- turn answers into real work
def _claim(db, org: str, uid: str, day: str, lock: str, done: str) -> bool:
    """Take today's claim on a one-time action (tasks or goal). False if it is already done or another request holds it
    right now, so two clicks or two tabs cannot both run it. A claim that was never released (a crash) expires."""
    now = datetime.utcnow()
    res = db.daily_checkins.update_one(
        {"organization_id": org, "user_id": uid, "date": day, done: {"$ne": True},
         "$or": [{lock: {"$exists": False}}, {lock: None}, {lock: {"$lt": now - timedelta(seconds=LOCK_SECONDS)}}]},
        {"$set": {lock: now}})
    return res.matched_count == 1


def _release(db, org: str, uid: str, day: str, lock: str, extra: dict | None = None) -> None:
    update: dict = {"$unset": {lock: ""}}
    if extra:
        update["$set"] = extra
    db.daily_checkins.update_one({"organization_id": org, "user_id": uid, "date": day}, update)


@router.post("/add-tasks")
async def add_tasks(body: OrgOnly, current_user=Depends(get_current_user)):
    """Create today's priorities as tasks for the owner, once a day.

    They are the owner's own list, so they are Medium priority, marked as made by the check-in (owner alerts and the
    digest leave them alone) and nobody is notified about them. Each task is recorded as it is made, so a retry after a
    failure only makes the missing ones, and the claim stops a second click or tab from doubling them.
    """
    from ..core.identity import canonical_assignee_payload
    from .tasks import push_new_task_to_providers

    db = _db()
    uid = await _owner(db, body.organization_id, current_user)
    org = body.organization_id
    day = today_local().isoformat()
    doc = _day_doc(db, org, uid, day) or {}
    if doc.get("tasks_added"):
        return {"created": 0, "already": True}
    titles = _clean_list(doc.get("priorities"), MAX_PRIORITIES, 200)
    if not titles:
        raise HTTPException(status_code=400, detail="No priorities saved today")
    if not _claim(db, org, uid, day, "tasks_lock", "tasks_added"):
        if (_day_doc(db, org, uid, day) or {}).get("tasks_added"):
            return {"created": 0, "already": True}
        raise HTTPException(status_code=409, detail="Your tasks are being added, please wait a moment")
    created = existing = 0
    try:
        have = set((_day_doc(db, org, uid, day) or {}).get("task_titles") or [])
        owner_email = user_email(current_user)
        canon = canonical_assignee_payload(db, org, assignee_email=owner_email)
        # a priority that is already one of the owner's open tasks (a chip Roger offered from their real list) is not made twice
        mine = {re.sub(r"\s+", " ", str(t.get("title") or "")).strip().lower() for t in db.tasks.find(
            {"organization_id": org, "$or": [{"assignee_email": (owner_email or "").lower()}, {"assignee_id": (owner_email or "").lower()}],
             "status": {"$nin": ["completed", "approved", "archived", "cancelled"]}}, {"title": 1})}
        for title in titles:
            if title in have:
                continue
            # "Finish: X" and "Unblock: X" are Roger's chips for a task that already exists
            if re.sub(r"^(finish|unblock):\s*", "", re.sub(r"\s+", " ", title).strip().lower()) in mine:
                existing += 1
                continue
            now = datetime.utcnow()
            task_doc = {
                "title": title, "description": "Added from my daily check-in", "priority": "medium", "status": "pending",
                "goal_id": None, "assignee_id": canon["assignee_id"], "assignee_email": canon["assignee_email"],
                "department": None, "due_date": normalize_due_date(default_due_date()), "dependencies": [], "reviewers": [],
                "organization_id": org, "created_by": uid, "created_at": now, "updated_at": now,
                "escalation_level": 0, "owner_escalated": False, "owner_escalated_at": None, "source": SOURCE,
            }
            res = db.tasks.insert_one(task_doc)
            db.daily_checkins.update_one(
                {"organization_id": org, "user_id": uid, "date": day},
                {"$push": {"task_ids": str(res.inserted_id), "task_titles": title}})
            created += 1
            task_doc["_id"] = str(res.inserted_id)
            push_new_task_to_providers(db, task_doc, org)   # into the owner's own Google Tasks / Zoho To-Do, as before
    except Exception:
        _release(db, org, uid, day, "tasks_lock")        # what was made stays recorded; a retry makes the rest
        raise
    _release(db, org, uid, day, "tasks_lock", {"tasks_added": True, "updated_at": datetime.utcnow()})
    return {"created": created, "existing": existing, "already": False}


@router.post("/save-goal")
async def save_goal(body: OrgOnly, current_user=Depends(get_current_user)):
    """Save today's weekly goal as a real goal that ends this Sunday (once a day, guarded the same way as the tasks)."""
    from .goals import GoalCreate, create_goal

    db = _db()
    uid = await _owner(db, body.organization_id, current_user)
    org = body.organization_id
    today = today_local()
    day = today.isoformat()
    doc = _day_doc(db, org, uid, day) or {}
    if doc.get("goal_saved"):
        return {"saved": False, "already": True}
    title = (doc.get("weekly_goal") or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="No weekly goal saved today")
    if not _claim(db, org, uid, day, "goal_lock", "goal_saved"):
        if (_day_doc(db, org, uid, day) or {}).get("goal_saved"):
            return {"saved": False, "already": True}
        raise HTTPException(status_code=409, detail="Your goal is being saved, please wait a moment")
    try:
        sunday = today + timedelta(days=6 - today.weekday())
        res = await create_goal(
            GoalCreate(title=title, description="Weekly goal from my daily check-in", priority="medium",
                       goal_type="short_term", duration="one_time", due_date=sunday.isoformat(),
                       assignee_email=user_email(current_user), organization_id=org),
            current_user=current_user)
    except Exception:
        _release(db, org, uid, day, "goal_lock")
        raise
    goal_id = str((res.get("goal") or {}).get("_id") or "")
    if goal_id and ObjectId.is_valid(goal_id):
        db.goals.update_one({"_id": ObjectId(goal_id)}, {"$set": {"source": SOURCE}})
    _release(db, org, uid, day, "goal_lock", {"goal_saved": True, "goal_id": goal_id, "updated_at": datetime.utcnow()})
    return {"saved": True, "already": False}


@router.get("/history")
async def history(organization_id: str = Query(...), limit: int = Query(14, ge=1, le=60),
                  current_user=Depends(get_current_user)):
    """The last days of check-ins, newest first (mood trend and what the owner said)."""
    db = _db()
    uid = await _owner(db, organization_id, current_user)
    rows = db.daily_checkins.find({"organization_id": organization_id, "user_id": uid}).sort("date", -1).limit(limit)
    return {"checkins": [_public(r) for r in rows]}
