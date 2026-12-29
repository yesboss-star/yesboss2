"""A salesperson's own CRM numbers, for the Sales tab of My Day. Read-only, like `crm_data` (which does the reading).

Everything here belongs to one person: only records they own are counted, even if their Zoho sign-in can see more.
The rules for open, won, late, stuck and quiet are the owner dashboard's (`crm_dashboard`), so a number never changes
meaning between pages. The screen only adds things up and filters; each record carries the flags it needs.

* calls made     outbound calls (not inbound, not missed) that have already started
* new leads      leads created in the period
* deals won      won deals whose closing date is in the period
* revenue won    the amount of those deals
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from ...utils.dates import today_local
from ..kpi_packs import period_bounds
from .crm_dashboard import deal_row, lead_row
from .crm_data import _day, _name

KEEP_DAYS = 35  # calls and meetings older than this are never needed (a month plus a week)


def _dt(value: Any) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return d if d.tzinfo else d.astimezone()


def _owner_email(r: dict[str, Any]) -> str:
    owner = r.get("Owner")
    return str((owner or {}).get("email") or "").strip().lower() if isinstance(owner, dict) else ""


def owned(rows: list[dict[str, Any]], emails: set[str]) -> list[dict[str, Any]]:
    """The records this person owns. If Zoho did not say who owns any of them there is nothing to filter by, so what
    Zoho let this sign-in see is used as it is."""
    mine = {e.strip().lower() for e in emails if e}
    if not mine or not any(_owner_email(r) for r in rows):
        return list(rows)
    return [r for r in rows if _owner_email(r) in mine]


NOT_MADE = ("scheduled", "overdue", "cancelled", "canceled", "not connected", "no answer")


def _made(call: dict[str, Any]) -> bool:
    """An outbound call that really happened. Zoho keeps planned calls in the same list, marked Scheduled or Overdue."""
    if str(call.get("Call_Type") or "").strip().lower() in ("inbound", "missed"):
        return False
    return str(call.get("Call_Status") or "").strip().lower() not in NOT_MADE


def _between(d: date | None, bounds: tuple[date, date]) -> bool:
    return d is not None and bounds[0] <= d <= bounds[1]


def _item(kind: str, r: dict[str, Any], title: str, when: str, start: datetime | None, today: date) -> dict[str, Any]:
    day = start.date() if start else _day(when)
    return {"kind": kind, "title": str(r.get(title) or ""), "about": _name(r.get("What_Id")), "when": when,
            "day": day.isoformat() if day else None, "age": (today - day).days if day else None}


def build(data: dict[str, Any], emails: set[str], today: date | None = None, now: datetime | None = None) -> dict[str, Any]:
    today = today or today_local()
    now = now or datetime.now().astimezone()
    week, month = period_bounds("week", today), period_bounds("month", today)

    deals = [deal_row(d, today) for d in owned(data.get("Deals") or [], emails)]
    for d in deals:
        closed = _day(d["close"]) if d["status"] == "won" else None
        d["closed_week"], d["closed_month"] = _between(closed, week), _between(closed, month)
    leads = [lead_row(r, today) for r in owned(data.get("Leads") or [], emails)]
    for r in leads:
        created = _day(r["created"])
        r["created_week"], r["created_month"] = _between(created, week), _between(created, month)

    calls, meetings, plan = [], [], []
    for r in owned(data.get("Calls") or [], emails):
        when = str(r.get("Call_Start_Time") or "")
        start = _dt(when)
        if start is None or str(r.get("Call_Type") or "").strip().lower() in ("inbound", "missed"):
            continue
        row = _item("call", r, "Subject", when, start, today)
        made = _made(r) and start <= now
        if row["day"] == today.isoformat():
            plan.append({**row, "future": not made})  # "future": still to do (planned, or planned and not done yet)
        if made and row["age"] is not None and 0 <= row["age"] <= KEEP_DAYS:
            day = start.date()
            calls.append({**row, "week": _between(day, week), "month": _between(day, month)})
    for r in owned(data.get("Events") or [], emails):
        when = str(r.get("Start_DateTime") or "")
        start = _dt(when)
        if start is None:
            continue
        row = _item("meeting", r, "Event_Title", when, start, today)
        if row["day"] == today.isoformat():
            plan.append({**row, "future": start > now})
        if start <= now and row["age"] is not None and 0 <= row["age"] <= KEEP_DAYS:
            meetings.append(row)
    calls.sort(key=lambda c: c["when"], reverse=True)
    meetings.sort(key=lambda c: c["when"], reverse=True)
    plan.sort(key=lambda c: c["when"])

    def days(pairs: list[tuple[date | None, float]]) -> list[dict[str, Any]]:
        out = []
        for back in range(6, -1, -1):
            d = (today - timedelta(days=back)).isoformat()
            out.append({"day": d, "value": round(sum(v for day, v in pairs if day and day.isoformat() == d), 2)})
        return out

    won = [d for d in deals if d["status"] == "won"]
    call_days = [(_day(c["day"]), 1.0) for c in calls]
    lead_days = [(_day(r["created"]), 1.0) for r in leads]
    won_days = [(_day(d["close"]), 1.0) for d in won]
    money_days = [(_day(d["close"]), d["amount"]) for d in won]
    kpis = {
        "calls": {"week": sum(1 for c in calls if c["week"]), "month": sum(1 for c in calls if c["month"]), "days": days(call_days)},
        "leads": {"week": sum(1 for r in leads if r["created_week"]), "month": sum(1 for r in leads if r["created_month"]), "days": days(lead_days)},
        "won": {"week": sum(1 for d in won if d["closed_week"]), "month": sum(1 for d in won if d["closed_month"]), "days": days(won_days)},
        "revenue": {"week": round(sum(d["amount"] for d in won if d["closed_week"]), 2), "month": round(sum(d["amount"] for d in won if d["closed_month"]), 2), "days": days(money_days)},
    }

    chances: dict[str, list[float]] = {}
    for d in deals:
        if d["status"] == "open":
            chances.setdefault(d["stage"] or "(blank)", []).append(d["probability"] if d["probability"] is not None else 50)
    read_at = data.get("read_at")
    return {
        "state": "live",
        "read_at": datetime.fromtimestamp(read_at).astimezone().isoformat() if read_at else None,
        "kpis": kpis,
        "deals": deals,
        "leads": leads,
        "calls": calls,
        "meetings": meetings,
        "plan": plan,
        "stage_order": sorted(chances, key=lambda s: (sum(chances[s]) / len(chances[s]), s)),
        "partial": list(data.get("partial") or []),
        "unreadable": list(data.get("unreadable") or []),
    }
