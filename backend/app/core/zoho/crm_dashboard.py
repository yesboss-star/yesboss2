"""The owner dashboard's CRM box: this person's own Zoho CRM records, each one marked with what it counts toward.

Read-only, like `crm_data` (which does the reading). The rules for "open", "won", "lost", "closing this month",
"past the closing date", "no change for 14+ days", "new lead" and "quiet lead" are the same ones Let's Talk uses,
so a number on the dashboard and the number in a chat answer always agree. The screen only adds things up.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from .crm_data import QUIET_DAYS, STUCK_DAYS, _amount, _closed, _day, _name

SHOWN_ACTIVITY = 8


def _iso(day: date | None) -> str | None:
    return day.isoformat() if day else None


def deal_row(d: dict[str, Any], today: date) -> dict[str, Any]:
    status = _closed(d) or "open"
    is_open = status == "open"
    close, changed = _day(d.get("Closing_Date")), _day(d.get("Modified_Time"))
    return {
        "id": str(d.get("id") or ""),
        "name": str(d.get("Deal_Name") or ""),
        "company": _name(d.get("Account_Name")),
        "owner": _name(d.get("Owner")),
        "amount": _amount(d),
        "stage": str(d.get("Stage") or ""),
        "probability": d.get("Probability") if isinstance(d.get("Probability"), (int, float)) else None,
        "status": status,
        "close": _iso(close),
        "changed": _iso(changed),
        "this_month": is_open and close is not None and close.isoformat()[:7] == today.isoformat()[:7],
        "past_due": is_open and (close or today) < today,
        "stuck": is_open and (changed or today) < today - timedelta(days=STUCK_DAYS),
    }


def lead_row(r: dict[str, Any], today: date) -> dict[str, Any]:
    created, last = _day(r.get("Created_Time")), _day(r.get("Last_Activity_Time"))
    week_ago = today - timedelta(days=QUIET_DAYS)
    return {
        "id": str(r.get("id") or ""),
        "name": str(r.get("Full_Name") or ""),
        "company": str(r.get("Company") or ""),
        "status": str(r.get("Lead_Status") or ""),
        "source": str(r.get("Lead_Source") or ""),
        "owner": _name(r.get("Owner")),
        "created": _iso(created),
        "last_activity": _iso(last),
        "is_new": (created or date.min) >= week_ago,
        "quiet": (last or date.min) < week_ago,
    }


def _activity(data: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for module, kind, title, when in (("Calls", "call", "Subject", "Call_Start_Time"), ("Events", "meeting", "Event_Title", "Start_DateTime")):
        for r in data.get(module) or []:
            rows.append({"kind": kind, "title": str(r.get(title) or ""), "about": _name(r.get("What_Id")),
                         "owner": _name(r.get("Owner")), "when": str(r.get(when) or "")})
    rows.sort(key=lambda r: r["when"], reverse=True)
    return rows[:SHOWN_ACTIVITY]


def build(data: dict[str, Any], today: date | None = None) -> dict[str, Any]:
    """What the CRM box shows. `data` is what `crm_data.read` returned for this person."""
    today = today or datetime.now().date()
    deals = [deal_row(d, today) for d in data.get("Deals") or []]
    leads = [lead_row(r, today) for r in data.get("Leads") or []]

    # earlier stages first: a stage with a lower win chance comes before one with a higher chance
    chances: dict[str, list[float]] = {}
    for d in deals:
        if d["status"] == "open":
            chances.setdefault(d["stage"] or "(blank)", []).append(d["probability"] if d["probability"] is not None else 50)
    stage_order = sorted(chances, key=lambda s: (sum(chances[s]) / len(chances[s]), s))

    people = {d["owner"] for d in deals if d["owner"]} | {r["owner"] for r in leads if r["owner"]}
    read_at = data.get("read_at")
    return {
        "state": "live",
        "read_at": datetime.fromtimestamp(read_at).astimezone().isoformat() if read_at else None,
        "deals": deals,
        "leads": leads,
        "activity": _activity(data),
        "stage_order": stage_order,
        # more than one salesperson in what this Zoho sign-in can see: show the team view
        "sees_team": len(people) > 1,
        "partial": list(data.get("partial") or []),
        "unreadable": list(data.get("unreadable") or []),
    }
