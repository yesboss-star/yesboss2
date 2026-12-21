"""Numbers for the employee dashboard packs (Phases 2 and 4): log them, see progress against a target, weekly summary.

Separate from the owner dashboard on purpose: nothing here touches ``api/dashboard.py``. The numbers a pack tracks are in
``core/kpi_packs.py``.

  GET    /packs            my packs and, for each number, this period's value, the target and the last 7 days
  POST   /entries          log a number (mine only; only numbers that belong to one of my own packs)
  DELETE /entries/{id}     take back one of my own entries
  GET    /weekly-summary   my week in a few plain sentences, compared with last week
  GET    /targets          owner only: every pack's numbers with the targets set so far
  PUT    /targets          owner only: set (or clear) a target for a whole pack, or for one person
  GET    /team-summary     owner only: one line per team member for the week

Who the numbers belong to always comes from the login. No email or user id is read from the URL or the body.
"""

from __future__ import annotations

import logging
import math
import re
from datetime import date, datetime, timedelta
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..core.dashboard_profiles import PACKS, employee_dashboard_enabled, resolve_profile
from ..core.database import get_database
from ..core.kpi_packs import (
    KPI_PACKS,
    MAX_BACKDATE_DAYS,
    MAX_ENTRIES_PER_DAY,
    MAX_VALUE,
    PERIODS,
    find_kpi,
    kpis_for_pack,
    percent_of_target,
    period_bounds,
    value_for_period,
)
from ..dependencies.auth import get_current_user
from ..dependencies.scope import is_org_owner, user_email, user_id
from ..utils.dates import today_local
from .employee_dashboard import DONE, _assigned_to_me, _context, _due_day, _is_open, _nice_name

router = APIRouter()
logger = logging.getLogger("yesboss.employee_kpis")


class EntryIn(BaseModel):
    kpi: str
    value: float
    day: str | None = None
    note: str | None = None


class TargetIn(BaseModel):
    organization_id: str
    pack: str
    kpi: str
    target: float | None = None          # None clears
    email: str | None = None             # a person's own target; omitted = the whole pack
    period: str | None = None            # "week" or "month"; omitted = the number's usual period


def _db():
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")
    return db


async def _gate(db, org_id: str, current_user) -> bool:
    """Owner, or anyone in a company that has the employee dashboard on. Returns whether the caller is the owner."""
    owner = await is_org_owner(db, org_id, current_user)
    if not (owner or employee_dashboard_enabled(db, org_id)):
        raise HTTPException(status_code=403, detail="The employee dashboard is not turned on for your company yet")
    return owner


def _my_packs(member: dict[str, Any] | None) -> list[str]:
    profile = resolve_profile(member)
    return [p for p in [profile["pack"], *profile["extra_packs"]] if p in KPI_PACKS and KPI_PACKS[p]]


def _find_target(rows: list[dict[str, Any]], pack: str, kpi: str, email: str) -> tuple[float | None, str | None, str | None]:
    """A person's own target beats the pack's. Returns (target, period, who set it: "person" | "pack")."""
    mine = next((r for r in rows if r.get("pack") == pack and r.get("kpi") == kpi and (r.get("email") or "") == email), None)
    if mine:
        return float(mine["target"]), mine.get("period"), "person"
    shared = next((r for r in rows if r.get("pack") == pack and r.get("kpi") == kpi and not r.get("email")), None)
    if shared:
        return float(shared["target"]), shared.get("period"), "pack"
    return None, None, None


def kpi_cards(db, org_id: str, email: str, packs: list[str], today: date) -> list[dict[str, Any]]:
    """For each of the person's packs: every number with its value this period, target, and the last seven days."""
    since = (today - timedelta(days=70)).isoformat()
    entries = list(db.kpi_entries.find({"organization_id": org_id, "user_email": email, "day": {"$gte": since}}).sort("created_at", 1))
    targets = list(db.kpi_targets.find({"organization_id": org_id, "pack": {"$in": packs}, "$or": [{"email": ""}, {"email": None}, {"email": email}]}))
    out = []
    for pack in packs:
        cards = []
        for k in kpis_for_pack(pack):
            mine = [e for e in entries if e.get("pack") == pack and e.get("kpi") == k["key"]]
            target, t_period, who = _find_target(targets, pack, k["key"], email)
            period = t_period if t_period in PERIODS else k["period"]
            start, end = period_bounds(period, today)
            value = value_for_period(k["kind"], mine, start, end)
            week = []
            for back in range(6, -1, -1):
                d = (today - timedelta(days=back)).isoformat()
                week.append({"day": d, "value": round(sum(float(e["value"]) for e in mine if e.get("day") == d), 2)})
            last = mine[-1] if mine else None
            cards.append({
                **k, "period": period, "value": round(value, 2), "target": target, "target_for": who,
                "percent": percent_of_target(value, target), "period_start": start.isoformat(), "period_end": end.isoformat(),
                "days": week,
                "last_entry": {"id": str(last["_id"]), "value": last["value"], "day": last["day"]} if last else None,
            })
        out.append({"pack": pack, "label": PACKS[pack], "kpis": cards})
    return out


@router.get("/packs")
async def my_packs(organization_id: str | None = None, current_user=Depends(get_current_user)):
    db = _db()
    org_id, member = await _context(db, current_user, organization_id)
    await _gate(db, org_id, current_user)
    email = (user_email(current_user) or "").lower()
    return {"today": today_local().isoformat(), "packs": kpi_cards(db, org_id, email, _my_packs(member), today_local())}


@router.post("/entries")
async def add_entry(body: EntryIn, organization_id: str | None = None, current_user=Depends(get_current_user)):
    db = _db()
    org_id, member = await _context(db, current_user, organization_id)
    await _gate(db, org_id, current_user)
    email = (user_email(current_user) or "").lower()
    today = today_local()

    found = find_kpi(_my_packs(member), body.kpi)
    if not found:
        raise HTTPException(status_code=422, detail="That number is not part of your dashboard")
    pack, kpi = found

    if not math.isfinite(body.value) or body.value < 0:
        raise HTTPException(status_code=422, detail="Enter a number that is zero or more")
    if body.value > MAX_VALUE:
        raise HTTPException(status_code=422, detail="That number looks too big. Please check it")
    if kpi["unit"] == "count" and body.value != int(body.value):
        raise HTTPException(status_code=422, detail=f"{kpi['label']} is a whole number")
    value = round(body.value, 2)

    day = today
    if body.day:
        try:
            day = datetime.strptime(body.day[:10], "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(status_code=422, detail="The date should look like 2026-12-21")
    if day > today:
        raise HTTPException(status_code=422, detail="You cannot log a number for a day that has not happened yet")
    if (today - day).days > MAX_BACKDATE_DAYS:
        raise HTTPException(status_code=422, detail=f"You can log numbers up to {MAX_BACKDATE_DAYS} days back")
    note = (body.note or "").strip()[:200]

    started = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    if db.kpi_entries.count_documents({"organization_id": org_id, "user_email": email, "created_at": {"$gte": started}}) >= MAX_ENTRIES_PER_DAY:
        raise HTTPException(status_code=429, detail="That is a lot of entries for one day. Please try again tomorrow")

    saved = db.kpi_entries.insert_one({
        "organization_id": org_id, "user_email": email, "pack": pack, "kpi": kpi["key"], "value": value,
        "day": day.isoformat(), "note": note, "created_at": datetime.utcnow(),
    })
    cards = kpi_cards(db, org_id, email, _my_packs(member), today)
    return {"id": str(saved.inserted_id), "packs": cards}


@router.delete("/entries/{entry_id}")
async def delete_entry(entry_id: str, organization_id: str | None = None, current_user=Depends(get_current_user)):
    db = _db()
    org_id, member = await _context(db, current_user, organization_id)
    email = (user_email(current_user) or "").lower()
    try:
        oid = ObjectId(entry_id)
    except (InvalidId, TypeError):
        raise HTTPException(status_code=404, detail="Entry not found")
    removed = db.kpi_entries.delete_one({"_id": oid, "organization_id": org_id, "user_email": email})
    if not removed.deleted_count:
        raise HTTPException(status_code=404, detail="Entry not found")     # not yours, or not there
    return {"packs": kpi_cards(db, org_id, email, _my_packs(member), today_local())}


# ---- weekly summary ---------------------------------------------------------------------------------------------------

def _finished_at(t: dict[str, Any]) -> datetime | None:
    stamp = t.get("completed_at") or t.get("updated_at")
    return stamp if isinstance(stamp, datetime) else None


def _week_counts(docs: list[dict[str, Any]], today: date) -> dict[str, int]:
    """Tasks finished this week and last week (Monday to Sunday), by the day they were finished."""
    this_start, _ = period_bounds("week", today)
    last_start = this_start - timedelta(days=7)
    done_now = done_before = 0
    for t in docs:
        if str(t.get("status") or "").lower() not in DONE:
            continue
        stamp = _finished_at(t)
        if not stamp:
            continue
        d = stamp.date()
        if d >= this_start:
            done_now += 1
        elif d >= last_start:
            done_before += 1
    return {"done_this_week": done_now, "done_last_week": done_before}


def build_weekly_summary(db, org_id: str, email: str, uid: str, member: dict[str, Any] | None, today: date | None = None) -> dict[str, Any]:
    today = today or today_local()
    docs = list(db.tasks.find(_assigned_to_me(org_id, email, uid)).limit(500))
    counts = _week_counts(docs, today)
    late = [t for t in docs if _is_open(t) and (_due_day(t) or today) < today]
    open_count = sum(1 for t in docs if _is_open(t))

    lines: list[str] = []
    now_n, before_n = counts["done_this_week"], counts["done_last_week"]
    if now_n:
        change = "" if before_n == now_n else (f", up from {before_n} last week" if now_n > before_n else f", down from {before_n} last week")
        lines.append(f"You finished {now_n} task{'s' if now_n != 1 else ''} this week{change}.")
    elif before_n:
        lines.append(f"You have not finished a task yet this week (last week: {before_n}).")
    else:
        lines.append("No tasks finished this week or last week yet.")
    if late:
        lines.append(f"{len(late)} task{'s are' if len(late) != 1 else ' is'} late. The oldest is \"{min(late, key=lambda t: _due_day(t) or today).get('title')}\".")
    else:
        lines.append("Nothing is late. Nice.")
    lines.append(f"{open_count} task{'s' if open_count != 1 else ''} still open.")

    kpi_rows = []
    for pack in kpi_cards(db, org_id, email, _my_packs(member), today):
        for k in pack["kpis"]:
            if k["value"] or k["target"]:
                kpi_rows.append({"pack": pack["pack"], "label": k["label"], "unit": k["unit"], "value": k["value"], "target": k["target"],
                                 "percent": k["percent"], "period": k["period"]})
                if k["target"]:
                    lines.append(f"{k['label']}: {k['percent']}% of the {k['period']}ly target.")
    return {"week_start": period_bounds("week", today)[0].isoformat(), **counts, "late": len(late), "open": open_count,
            "kpis": kpi_rows, "lines": lines}


@router.get("/weekly-summary")
async def weekly_summary(organization_id: str | None = None, current_user=Depends(get_current_user)):
    db = _db()
    org_id, member = await _context(db, current_user, organization_id)
    await _gate(db, org_id, current_user)
    return build_weekly_summary(db, org_id, (user_email(current_user) or "").lower(), str(user_id(current_user) or ""), member)


# ---- owner: targets and team summary ------------------------------------------------------------------------------------

@router.get("/targets")
async def get_targets(organization_id: str, current_user=Depends(get_current_user)):
    db = _db()
    if not await is_org_owner(db, organization_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")
    rows = list(db.kpi_targets.find({"organization_id": organization_id}))
    packs = []
    for pack, kpis in KPI_PACKS.items():
        if not kpis:
            continue
        items = []
        for k in kpis:
            shared = next((r for r in rows if r.get("pack") == pack and r.get("kpi") == k["key"] and not r.get("email")), None)
            people = [{"email": r["email"], "target": r["target"], "period": r.get("period")} for r in rows
                      if r.get("pack") == pack and r.get("kpi") == k["key"] and r.get("email")]
            items.append({**k, "target": shared["target"] if shared else None, "target_period": (shared or {}).get("period"), "people": people})
        packs.append({"pack": pack, "label": PACKS[pack], "kpis": items})
    return {"packs": packs}


@router.put("/targets")
async def set_target(body: TargetIn, current_user=Depends(get_current_user)):
    db = _db()
    if not await is_org_owner(db, body.organization_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")
    kpi = next((k for k in KPI_PACKS.get(body.pack, []) if k["key"] == body.kpi), None)
    if not kpi:
        raise HTTPException(status_code=422, detail="Unknown pack or number")
    period = (body.period or "").strip().lower() or None
    if period and period not in PERIODS:
        raise HTTPException(status_code=422, detail="Period must be week or month")
    email = (body.email or "").strip().lower()
    if email and not db.org_chart_members.find_one({"organization_id": body.organization_id, "email": {"$regex": f"^{re.escape(email)}$", "$options": "i"}}):
        raise HTTPException(status_code=404, detail="That person is not on your team list")
    key = {"organization_id": body.organization_id, "pack": body.pack, "kpi": body.kpi, "email": email}
    if body.target is None:
        db.kpi_targets.delete_one(key)
        return {"cleared": True}
    if not math.isfinite(body.target) or body.target <= 0 or body.target > MAX_VALUE:
        raise HTTPException(status_code=422, detail="A target must be more than zero")
    db.kpi_targets.update_one(key, {"$set": {"target": round(body.target, 2), "period": period or kpi["period"],
                                              "updated_by": user_email(current_user), "updated_at": datetime.utcnow()}}, upsert=True)
    return {"cleared": False, "target": round(body.target, 2), "period": period or kpi["period"]}


@router.get("/team-summary")
async def team_summary(organization_id: str, current_user=Depends(get_current_user)):
    """One line per team member: open, late, done this week, and how their numbers stand against targets."""
    db = _db()
    if not await is_org_owner(db, organization_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")
    today = today_local()
    members = list(db.org_chart_members.find({"organization_id": organization_id}).sort("full_name", 1).limit(300))
    rows = []
    for m in members:
        email = str(m.get("email") or "").strip().lower()
        if not email:
            continue
        uid = str((db.users.find_one({"email": {"$regex": f"^{re.escape(email)}$", "$options": "i"}}) or {}).get("uid") or "")
        docs = list(db.tasks.find(_assigned_to_me(organization_id, email, uid)).limit(300))
        counts = _week_counts(docs, today)
        late = sum(1 for t in docs if _is_open(t) and (_due_day(t) or today) < today)
        percents = [k["percent"] for p in kpi_cards(db, organization_id, email, _my_packs(m), today) for k in p["kpis"] if k["percent"] is not None]
        profile = resolve_profile(m)
        rows.append({
            "email": email, "name": _nice_name(m.get("full_name"), email), "department": profile["primary_department"], "pack": profile["pack_label"],
            "open": sum(1 for t in docs if _is_open(t)), "late": late, "done_this_week": counts["done_this_week"],
            "kpi_percent": round(sum(percents) / len(percents)) if percents else None,
        })
    return {"week_start": period_bounds("week", today)[0].isoformat(), "members": rows}
