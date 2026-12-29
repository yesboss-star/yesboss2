"""The employee's own home page (Phase 1): what is on my plate today, and a way to say "I'm stuck".

Separate from the owner dashboard on purpose: nothing here touches ``api/dashboard.py``.

  GET  /home      my tasks (late, today, coming up, new, done this week), my meetings today, my goals, my manager.
                  Everything is looked up from the signed-in person. There is no email or user id in the URL to change.
  POST /blocked   "I'm stuck": tells my manager (or the owner when I have none). Limited to a few a day.
  POST /onboarding/dismiss   hide my "getting started" list.
  PUT  /enabled   owner only: switch the employee dashboard on or off for the company, and whether it is the front door.

Every number here is about the caller only. Late means open and past its due day, counted in India time, the same
way the assistant counts it.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..core.dashboard_profiles import employee_dashboard_enabled, employee_landing_is_my_day, resolve_profile
from ..core.database import get_database
from ..core.identity import identities
from ..core.kpi_packs import KPI_PACKS
from ..dependencies.auth import get_current_user
from ..dependencies.scope import is_org_owner, resolve_user_org_ids, user_email, user_id
from ..utils.dates import today_local

router = APIRouter()
logger = logging.getLogger("yesboss.employee_dashboard")

FINISHED = {"completed", "complete", "done", "approved", "cancelled", "canceled", "closed", "rejected", "archived"}
DONE = {"completed", "complete", "done", "approved"}
MAX_BLOCKED_PER_DAY = 5
MAX_NOTE = 500


class BlockedReport(BaseModel):
    task_id: str | None = None
    note: str | None = None


class EnabledBody(BaseModel):
    organization_id: str
    enabled: bool | None = None          # the dashboard itself
    landing: bool | None = None          # employees open on My Day instead of Let's Talk (needs the dashboard on)


def _db():
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")
    return db


def _org_oid(org_id: str):
    try:
        return ObjectId(str(org_id))
    except (InvalidId, TypeError):
        return str(org_id)


def _is_open(task: dict[str, Any]) -> bool:
    return str(task.get("status") or "pending").strip().lower() not in FINISHED


def _due_day(task: dict[str, Any]) -> date | None:
    raw = str(task.get("due_date") or "")[:10]
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        return None


def _nice_name(name: Any, email: Any = "") -> str:
    name = str(name or "").strip()
    if name:
        return name
    local = str(email or "").split("@")[0]
    return re.sub(r"[._\-\d]+", " ", local).strip().title() or str(email or "")


def _assigned_to_me(org_id: str, email: str, uid: str) -> dict[str, Any]:
    """Tasks where I am an assignee. Not tasks I only created for others, and not ones merely shared with me."""
    ids = identities(uid, email)
    clauses: list[dict[str, Any]] = [{"assignee_email": email}, {"assigned_to": email}]
    if ids:
        clauses.append({"assignee_id": {"$in": ids}})
    return {"organization_id": org_id, "$or": clauses}


async def _context(db, current_user, organization_id: str | None) -> tuple[str, dict[str, Any] | None]:
    """The company to show and the caller's own team-list entry in it (None for someone not on the list, such as the owner)."""
    email = user_email(current_user) or ""
    orgs = sorted(str(o) for o in await resolve_user_org_ids(db, current_user))
    if organization_id:
        if str(organization_id) not in orgs:
            raise HTTPException(status_code=403, detail="Access denied")
        orgs = [str(organization_id)]
    if not orgs:
        raise HTTPException(status_code=404, detail="You are not part of a company yet")
    pattern = {"$regex": f"^{re.escape(email)}$", "$options": "i"} if email else None
    member = db.org_chart_members.find_one({"organization_id": {"$in": orgs}, "email": pattern}) if pattern else None
    org_id = str(member["organization_id"]) if member else orgs[0]
    return org_id, member


def _names(db, org_id: str, keys: set[str]) -> dict[str, str]:
    """Display names for ids/emails seen in `created_by` and similar fields."""
    keys = {k for k in keys if k}
    if not keys:
        return {}
    lowered = {k.lower() for k in keys}
    out: dict[str, str] = {}
    for doc in db.users.find({"$or": [{"uid": {"$in": list(keys)}}, {"email": {"$in": list(lowered)}}]}):
        label = _nice_name(doc.get("full_name"), doc.get("email"))
        if doc.get("uid"):
            out[str(doc["uid"])] = label
        if doc.get("email"):
            out[str(doc["email"]).lower()] = label
    for doc in db.org_chart_members.find({"organization_id": org_id, "email": {"$in": list(lowered)}}):
        if (doc.get("full_name") or "").strip():
            out[str(doc["email"]).lower()] = doc["full_name"].strip()
    return out


def _card(t: dict[str, Any], today: date, names: dict[str, str], me: set[str]) -> dict[str, Any]:
    due = _due_day(t)
    creator = str(t.get("created_by") or "")
    if creator and creator.lower() in me:
        by = "You"
    else:
        by = names.get(creator) or names.get(creator.lower()) or None
    return {
        "id": str(t.get("_id")),
        "title": t.get("title") or "Untitled task",
        "status": t.get("status") or "pending",
        "priority": t.get("priority") or "medium",
        "due": due.isoformat() if due else None,
        "days_late": (today - due).days if due and _is_open(t) else None,
        "assigned_by": by,
    }


def _meetings_today(db, org_id: str, email: str, today: date) -> list[dict[str, Any]]:
    day = today.strftime("%Y%m%d")
    nxt = (today + timedelta(days=1)).strftime("%Y%m%d")
    query = {
        "organization_id": org_id,
        "status": {"$nin": ["cancelled", "canceled"]},
        "start_dt": {"$gte": day, "$lt": nxt},
        "$or": [{"attendees": email}, {"created_by": email}],
    }
    out: list[dict[str, Any]] = []
    for m in db.meetings.find(query).sort("start_dt", 1).limit(8):
        start = end = ""
        try:
            start = datetime.strptime(str(m.get("start_dt")), "%Y%m%dT%H%M%S%z").strftime("%H:%M")
            end = datetime.strptime(str(m.get("end_dt")), "%Y%m%dT%H%M%S%z").strftime("%H:%M")
        except ValueError:
            pass
        who = [str(a).strip().lower() for a in (m.get("attendees") or []) if a and "@" in str(a)]
        out.append({"id": str(m["_id"]), "title": m.get("title") or "Meeting", "start": start, "end": end,
                    "people": len([a for a in (m.get("attendees") or []) if a]),
                    "attendees": who, "organizer": str(m.get("created_by") or "").strip().lower(),
                    "meeting_link": str(m.get("meeting_link") or "")})
    return out


def _my_goals(db, org_id: str, email: str, uid: str) -> list[dict[str, Any]]:
    ids = identities(uid, email)
    query = {"organization_id": org_id, "status": {"$nin": ["completed", "cancelled", "canceled", "archived"]},
             "$or": [{"assignee_email": email}, {"assignee_id": {"$in": ids}}]}
    out = []
    for g in db.goals.find(query).sort("updated_at", -1).limit(5):
        counts = g.get("task_counts") or {}
        total, done = int(counts.get("total") or 0), int(counts.get("completed") or 0)
        out.append({"id": str(g["_id"]), "title": g.get("title") or "Goal", "due": str(g.get("due_date") or "")[:10] or None,
                    "status": g.get("status"), "total": total, "done": done,
                    "percent": round(100 * done / total) if total else None})
    return out


def _manager(db, org_id: str, member: dict[str, Any] | None) -> dict[str, Any] | None:
    boss = str((member or {}).get("manager_email") or "").strip().lower()
    if not boss:
        return None
    doc = db.org_chart_members.find_one({"organization_id": org_id, "email": {"$regex": f"^{re.escape(boss)}$", "$options": "i"}})
    return {"email": boss, "name": _nice_name((doc or {}).get("full_name"), boss)}


ONBOARDING_DAYS = 45


def _brief(today: date, late: list[dict[str, Any]], due_today: list[dict[str, Any]], meetings: list[dict[str, Any]]) -> list[str]:
    """A morning brief in a few plain sentences, worked out from the lists the page already has. No AI, so it is instant and exact."""
    lines: list[str] = []
    if meetings:
        first = meetings[0]
        when = f" at {first['start']}" if first.get("start") else ""
        lines.append(f"You have {len(meetings)} meeting{'s' if len(meetings) != 1 else ''} today, the first{when}: {first['title']}.")
    if due_today:
        lines.append(f"{len(due_today)} task{'s are' if len(due_today) != 1 else ' is'} due today, starting with \"{due_today[0]['title']}\".")
    if late:
        oldest = late[0]
        lines.append(f"{len(late)} task{'s are' if len(late) != 1 else ' is'} late. Start with \"{oldest['title']}\" ({oldest['days_late']} day{'s' if oldest['days_late'] != 1 else ''} late).")
    if not lines:
        lines.append("Your day is clear. No meetings, nothing due, nothing late.")
    return lines[:3]


def _onboarding(db, org_id: str, email: str, uid: str, member: dict[str, Any] | None, profile: dict[str, Any]) -> dict[str, Any]:
    """A short "getting started" list for people who joined recently. Every tick comes from what the person really did."""
    hidden = {"show": False, "items": [], "done": 0}
    joined = (member or {}).get("created_at")
    if not member or not isinstance(joined, datetime) or datetime.utcnow() - joined > timedelta(days=ONBOARDING_DAYS) or member.get("onboarding_dismissed_at"):
        return hidden
    items = [
        {"id": "document", "label": "Upload a document that shows your work", "link": "/dashboard/profile",
         "done": bool(uid) and db.documents.count_documents({"org_id": org_id, "user_id": uid}, limit=1) > 0},
        {"id": "task", "label": "Finish your first task", "link": "/dashboard/task",
         "done": db.tasks.count_documents({**_assigned_to_me(org_id, email, uid), "status": {"$in": sorted(DONE)}}, limit=1) > 0},
    ]
    if any(KPI_PACKS.get(p) for p in [profile["pack"], *profile["extra_packs"]]):
        items.append({"id": "number", "label": "Log your first number on your work tab", "link": None,
                      "done": db.kpi_entries.count_documents({"organization_id": org_id, "user_email": email}, limit=1) > 0})
    done = sum(1 for i in items if i["done"])
    return {"show": done < len(items), "items": items, "done": done}


def build_home(db, org_id: str, email: str, uid: str, member: dict[str, Any] | None, today: date | None = None) -> dict[str, Any]:
    """Everything the employee home shows, for one person. `email` is already lower-case."""
    today = today or today_local()
    now = datetime.utcnow()
    docs = list(db.tasks.find(_assigned_to_me(org_id, email, uid)).sort("created_at", -1).limit(300))
    me = {x.lower() for x in identities(uid, email)}
    names = _names(db, org_id, {str(d.get("created_by") or "") for d in docs})

    def card(t):
        return _card(t, today, names, me)

    open_docs = [t for t in docs if _is_open(t)]
    late = sorted((t for t in open_docs if (_due_day(t) or today) < today), key=lambda t: _due_day(t))
    due_today = [t for t in open_docs if _due_day(t) == today]
    soon = sorted((t for t in open_docs if _due_day(t) and today < _due_day(t) <= today + timedelta(days=7)), key=_due_day)
    later = [t for t in open_docs if not _due_day(t) or _due_day(t) > today + timedelta(days=7)]
    fresh_cut = now - timedelta(days=3)
    new_for_you = [t for t in open_docs
                   if str(t.get("created_by") or "").lower() not in me
                   and isinstance(t.get("created_at"), datetime) and t["created_at"] >= fresh_cut]
    week_cut = now - timedelta(days=7)

    def finished_at(t):
        stamp = t.get("completed_at") or t.get("updated_at")
        return stamp if isinstance(stamp, datetime) else None

    done = sorted((t for t in docs if str(t.get("status") or "").lower() in DONE and (finished_at(t) or datetime.min) >= week_cut),
                  key=lambda t: finished_at(t), reverse=True)

    profile = resolve_profile(member)
    late_cards = [card(t) for t in late[:10]]
    today_cards = [card(t) for t in due_today[:10]]
    meetings = _meetings_today(db, org_id, email, today)
    return {
        "today": today.isoformat(),
        "brief": _brief(today, late_cards, today_cards, meetings),
        "onboarding": _onboarding(db, org_id, email, uid, member, profile),
        "suggestion": profile["suggestion"],
        "me": {
            "email": email,
            "name": _nice_name((member or {}).get("full_name"), email),
            "department": profile["primary_department"],
            "departments": profile["department_packs"],
            "pack": profile["pack"], "pack_label": profile["pack_label"], "extra_packs": profile["extra_packs"],
        },
        "manager": _manager(db, org_id, member),
        "counts": {"open": len(open_docs), "late": len(late), "due_today": len(due_today), "done_this_week": len(done)},
        "late": late_cards,
        "due_today": today_cards,
        "coming_up": [card(t) for t in soon[:5]],
        "later": [card(t) for t in later[:5]],
        "new_for_you": [card(t) for t in new_for_you[:5]],
        "done_recently": [card(t) for t in done[:5]],
        "meetings_today": meetings,
        "goals": _my_goals(db, org_id, email, uid),
    }


@router.get("/home")
async def home(organization_id: str | None = None, current_user=Depends(get_current_user)):
    db = _db()
    org_id, member = await _context(db, current_user, organization_id)
    if not (await is_org_owner(db, org_id, current_user) or employee_dashboard_enabled(db, org_id)):
        raise HTTPException(status_code=403, detail="The employee dashboard is not turned on for your company yet")
    email = user_email(current_user) or ""
    uid = str(user_id(current_user) or "")
    return build_home(db, org_id, email, uid, member)


def _recipient_email(db, org_id: str, member: dict[str, Any] | None) -> str:
    boss = str((member or {}).get("manager_email") or "").strip().lower()
    if boss:
        return boss
    org = db.organizations.find_one({"_id": _org_oid(org_id)}, {"owner_id": 1}) or {}
    owner = str(org.get("owner_id") or "").strip()
    if "@" in owner:
        return owner.lower()
    doc = db.users.find_one({"uid": owner}) if owner else None
    return str((doc or {}).get("email") or "").strip().lower()


@router.post("/blocked")
async def blocked(body: BlockedReport, organization_id: str | None = None, current_user=Depends(get_current_user)):
    """"I'm stuck on this." Tells the person's manager, or the owner when they have no manager."""
    db = _db()
    org_id, member = await _context(db, current_user, organization_id)
    email = user_email(current_user) or ""
    uid = str(user_id(current_user) or "")
    note = (body.note or "").strip()
    if len(note) > MAX_NOTE:
        raise HTTPException(status_code=422, detail=f"Please keep it under {MAX_NOTE} characters")

    task = None
    if body.task_id:
        try:
            oid = ObjectId(body.task_id)
        except (InvalidId, TypeError):
            raise HTTPException(status_code=404, detail="Task not found")
        task = db.tasks.find_one({"_id": oid, **_assigned_to_me(org_id, email, uid)})
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")   # not yours, or not there
    if not task and not note:
        raise HTTPException(status_code=422, detail="Say what you are stuck on, or pick the task")

    recipient = _recipient_email(db, org_id, member)
    if not recipient:
        raise HTTPException(status_code=422, detail="There is nobody to tell yet: no manager or owner is set up")
    if recipient == email:
        raise HTTPException(status_code=422, detail="You are the person who would be told")

    day_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    if db.employee_blockers.count_documents({"organization_id": org_id, "user_email": email, "created_at": {"$gte": day_start}}) >= MAX_BLOCKED_PER_DAY:
        raise HTTPException(status_code=429, detail="You have already sent a few today. Your manager has them")

    who = _nice_name((member or {}).get("full_name"), email)
    title_part = f' on "{task.get("title")}"' if task else ""
    inserted = db.employee_blockers.insert_one({
        "organization_id": org_id, "user_email": email, "task_id": str(task["_id"]) if task else None,
        "note": note, "to": recipient, "created_at": datetime.utcnow(),
    })
    try:
        from ..core.notification_service import create_and_deliver

        await create_and_deliver(
            user_id=recipient, org_id=org_id, type="task_blocked", title=f"{who} is stuck{title_part}",
            message=(note or f"{who} asked for help{title_part}."), link="/dashboard/task",
            actor_id=uid, actor_name=who, email=recipient,
        )
    except Exception:
        logger.exception("could not deliver a blocked report")
        db.employee_blockers.delete_one({"_id": inserted.inserted_id})
        raise HTTPException(status_code=502, detail="Could not send that right now. Please try again")
    return {"sent": True, "to": recipient}


@router.post("/onboarding/dismiss")
async def dismiss_onboarding(organization_id: str | None = None, current_user=Depends(get_current_user)):
    db = _db()
    org_id, member = await _context(db, current_user, organization_id)
    if not member:
        raise HTTPException(status_code=404, detail="You are not on your company's team list yet")
    db.org_chart_members.update_one({"_id": member["_id"]}, {"$set": {"onboarding_dismissed_at": datetime.utcnow()}})
    return {"dismissed": True}


@router.get("/settings")
async def get_settings(organization_id: str, current_user=Depends(get_current_user)):
    """Owner only: is the employee dashboard on, and is it the front door for employees?"""
    db = _db()
    if not await is_org_owner(db, organization_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")
    return {"organization_id": organization_id, "enabled": employee_dashboard_enabled(db, organization_id),
            "landing": employee_landing_is_my_day(db, organization_id)}


@router.put("/enabled")
async def set_enabled(body: EnabledBody, current_user=Depends(get_current_user)):
    db = _db()
    if not await is_org_owner(db, body.organization_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")
    changes: dict[str, bool] = {}
    if body.enabled is not None:
        changes["features.employee_dashboard"] = bool(body.enabled)
        if not body.enabled:
            changes["features.employee_landing"] = False      # no dashboard, so nothing to open on
    if body.landing is not None:
        if body.landing and not employee_dashboard_enabled(db, body.organization_id) and not body.enabled:
            raise HTTPException(status_code=422, detail="Turn the employee dashboard on first")
        changes["features.employee_landing"] = bool(body.landing)
    if changes:
        db.organizations.update_one({"_id": _org_oid(body.organization_id)}, {"$set": changes})
    return {"organization_id": body.organization_id, "enabled": employee_dashboard_enabled(db, body.organization_id),
            "landing": employee_landing_is_my_day(db, body.organization_id)}
