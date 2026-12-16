"""The owner's weekly report sections that follow the pulse: money, goals, and what is waiting on the owner.

Rules this module keeps (the same as the pulse, ``weekly_pulse``):
* Nothing is invented. Money comes only from the Zoho Books snapshot; goals and the owner's list come from the task,
  goal, meeting and request records. A section with no data says why instead of showing zeros.
* Zoho Books figures are kept by month, not by week, so the money section compares the month so far with last
  month in full. A pace estimate (an "on pace for") is only shown from the 7th and is labelled as an estimate.
* A forecast is an estimate from the last two weeks of finished tasks, and says so.
* For the owner only: it holds the company's finances and names people. The callers enforce that.

``money_section``, ``goals_section`` and ``owner_list`` hold all the rules and touch no database.
"""
import calendar
import logging
import math
from datetime import datetime, timedelta
from typing import Any

from .books_snapshot import month_key, parse_date, shift_month
from .finance_cards import COSTS, _bills_card, _jumps_card, _month_covered
from .owner_alerts import DONE_STATUSES, IST_OFFSET, _row, as_naive_utc
from .performance_watch import _assignees
from .weekly_pulse import (
    BOT_SOURCE,
    IGNORED_TASKS,
    OPEN_GOAL,
    PACE_FROM_DAY,
    STALE_BOOKS_DAYS,
    _books_data,
    goals_at_risk,
    money,
)

logger = logging.getLogger("yesboss.weekly_sections")

BLOCKED = {"blocked", "at_risk"}
PACE_WINDOW = timedelta(days=14)     # the forecast looks at what was finished in this long
MAX_GOALS = 8
MAX_ITEMS = 5
OWN_SOON = timedelta(days=7)        # "due this week" for the owner's own tasks
SIGNOFF_SLOW_DAYS = 7                # a goal waiting this long for the owner's sign-off is shown red
FORECAST_SLACK_DAYS = 3              # a forecast within this many days of the date counts as on time


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _short(text: Any, n: int = 60) -> str:
    s = str(text or "").strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


# ================================================================================================ money
def _line(line_id: str, label: str, display: str, detail: str, tone: str = "neutral") -> dict[str, Any]:
    return {"id": line_id, "label": label, "display": display, "detail": detail, "tone": tone}


def money_section(snap_doc: dict[str, Any] | None, now: datetime) -> dict[str, Any]:
    """Sales, money collected, spending, profit (an estimate), bills, who owes most, and expense jumps."""
    data = _books_data(snap_doc)
    if data is None:
        return {"available": False, "why": "Zoho Books is not connected, so there are no money figures.",
                "lines": [], "unpaid": [], "jumps": [], "jumps_note": None, "notes": []}
    cur = data.get("currency")
    as_of = parse_date(data.get("as_of")) or now.date()
    this_key, last_key = month_key(as_of), month_key(shift_month(as_of, -1))
    days_in_month = calendar.monthrange(as_of.year, as_of.month)[1]
    so_far = as_of.day < days_in_month
    monthly = data.get("monthly") or {}

    def m(key: str, field: str) -> float:
        return float((monthly.get(key) or {}).get(field) or 0.0)

    suffix = " so far" if so_far else ""
    lines: list[dict[str, Any]] = []

    def stream(line_id: str, label: str, field: str, sections: tuple[str, ...], pace: bool) -> dict[str, Any]:
        this, last = m(this_key, field), m(last_key, field)
        ok = _month_covered(data, sections, last_key) and _month_covered(data, sections, this_key)
        display = f"{money(this, cur)}{suffix}"
        if not ok:
            return _line(line_id, label, display, "Last month was not fully read from Zoho Books, so there is no comparison.")
        base = f"Last month in full: {money(last, cur)}"
        if pace and so_far and as_of.day >= PACE_FROM_DAY and last > 0:
            pct = (this / as_of.day * days_in_month - last) / last * 100
            return _line(line_id, label, display, f"{base}. On pace for {pct:+.0f}% vs that (an estimate).",
                         "good" if pct >= 0 else "warn" if pct > -15 else "bad")
        if not so_far and last > 0:
            pct = (this - last) / last * 100
            return _line(line_id, label, display, f"{pct:+.0f}% vs last month's {money(last, cur)}",
                         "neutral" if field == "costs" else "good" if pct >= 0 else "warn" if pct > -15 else "bad")
        return _line(line_id, label, display, base)

    lines.append(stream("invoiced", "Invoiced this month", "invoiced", ("sales",), True))
    lines.append(stream("collected", "Collected this month", "collected", ("collections",), True))
    lines.append(stream("spent", "Spent this month", "costs", COSTS, False))
    profit = m(this_key, "invoiced") - m(this_key, "costs")
    lines.append(_line("profit", "Profit this month (an estimate)", f"{money(profit, cur)}{suffix}",
                       "Invoiced sales minus expenses and bills, so it is approximate.",
                       "neutral" if so_far and as_of.day < PACE_FROM_DAY else "good" if profit >= 0 else "bad"))

    # bills to pay, against the cash in the bank (the same rule as the dashboard card)
    pay = data.get("payables") or {}
    card, _ = _bills_card(data)
    if card:
        need = float(card["headline"]["value"])
        verdict = str(card.get("foot") or "").split(" · ")[0]
        lines.append(_line(
            "bills", "Bills to pay", money(need, cur),
            f"{money(float(pay.get('overdue_total') or 0), cur)} overdue, {money(float(pay.get('due_next_7') or 0), cur)} due in "
            f"7 days, {money(float(pay.get('due_next_30') or 0), cur)} due in 30 days (with overdue, to pay by day 30). {verdict}.",
            card["tone"]))
    else:
        lines.append(_line("bills", "Bills to pay", money(0, cur), "No open bills.", "good"))

    recv = data.get("receivables") or {}
    unpaid = [{"customer": str(c.get("customer") or "Unknown customer"), "display": money(float(c.get("amount") or 0), cur)}
              for c in (recv.get("top_overdue") or [])[:3]]

    jumps_card, _ = _jumps_card(data, as_of)
    jumps: list[dict[str, str]] = []
    jumps_note = None
    if jumps_card is None:
        jumps_note = "Expense categories for this and last month were not fully read, so jumps are not checked."
    elif jumps_card["tone"] == "good":
        jumps_note = "No category rose sharply against last month."
    else:
        for ln in jumps_card["lines"]:
            pct, prev = ln.get("pct"), float(ln.get("prev") or 0)
            tail = f"up {pct:.0f}% from {money(prev, cur)}" if pct is not None else "new this month"
            jumps.append({"label": str(ln["label"]), "display": f"{money(float(ln['value']), cur)} ({tail})"})

    notes = []
    age = (now.date() - as_of).days
    if age > STALE_BOOKS_DAYS:
        notes.append(f"These are Zoho Books figures as of {as_of.strftime('%d %b')}, {_plural(age, 'day')} ago.")
    notes.extend((data.get("notes") or [])[:2])
    notes.append("Zoho Books gives figures by month, so this compares the month so far with last month, not week by week.")
    return {"available": True, "why": None, "currency": cur, "as_of": as_of.isoformat(), "lines": lines, "unpaid": unpaid,
            "jumps": jumps, "jumps_note": jumps_note, "notes": notes}


# ================================================================================================ goals
def _done_time(task: dict[str, Any]) -> datetime | None:
    return as_naive_utc(task.get("completed_at")) or as_naive_utc(task.get("updated_at"))


def _goal_who(goal: dict[str, Any]) -> str:
    names = goal.get("assignee_name") or goal.get("assignee_email") or ""
    names = names if isinstance(names, list) else [names]
    names = [str(n) for n in names if n]
    return ", ".join(names[:2]) + (f" and {len(names) - 2} more" if len(names) > 2 else "")


def _forecast(open_n: int, done_recent: int, due: datetime | None, now: datetime) -> tuple[str, bool]:
    """(the forecast sentence, whether it says the goal will miss its date)."""
    if open_n == 0:
        return "Every task is done.", False
    if done_recent == 0:
        return "No task was finished in the last two weeks, so there is no forecast.", False
    weeks = open_n / (done_recent / 2)
    finish = now + timedelta(days=weeks * 7)
    if due is None:
        return f"At the last two weeks' pace, about {math.ceil(weeks)} more week{'' if math.ceil(weeks) == 1 else 's'} of work (an estimate).", False
    gap = (finish - due).days
    if gap > FORECAST_SLACK_DAYS:
        return f"At the last two weeks' pace it finishes about {_plural(gap, 'day')} after its date (an estimate).", True
    return "At the last two weeks' pace it finishes by its date (an estimate).", False


def _blocker(tasks: list[dict[str, Any]], now: datetime) -> str | None:
    open_ = [t for t in tasks if str(t.get("status") or "").lower() not in DONE_STATUSES]
    blocked = [t for t in open_ if str(t.get("status") or "").lower() in BLOCKED]
    if blocked:
        first = blocked[0]
        who = _row(first, now)["who"]
        return f"{_plural(len(blocked), 'task')} blocked, starting with “{_short(first.get('title'), 40)}” ({who})."
    late = sorted(((_row(t, now) for t in open_)), key=lambda r: -r["days_overdue"])
    if late and late[0]["days_overdue"] > 0:
        r = late[0]
        return f"“{_short(r['title'], 40)}” is {_plural(r['days_overdue'], 'day')} late, with {r['who']}."
    unassigned = [t for t in open_ if _row(t, now)["who"] == "Unassigned"]
    if unassigned:
        return f"{_plural(len(unassigned), 'open task')} {'has' if len(unassigned) == 1 else 'have'} nobody assigned."
    return None


def goals_section(goals: list[dict[str, Any]], tasks: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    """Each open goal: how far along, days left, a finish forecast and what is in the way. Riskiest first."""
    by_goal: dict[str, list[dict[str, Any]]] = {}
    for t in tasks:
        if str(t.get("status") or "").lower() in IGNORED_TASKS or t.get("source") == BOT_SOURCE:
            continue
        if t.get("goal_id"):
            by_goal.setdefault(str(t["goal_id"]), []).append(t)
    risk = {r["id"]: r for r in goals_at_risk(goals, tasks, now)}
    since = now - PACE_WINDOW
    rows = []
    for g in goals:
        if str(g.get("status") or "active").lower() not in OPEN_GOAL or g.get("source") == BOT_SOURCE:
            continue
        gid = str(g.get("_id"))
        mine = by_goal.get(gid, [])
        total = len(mine)
        done = sum(1 for t in mine if str(t.get("status") or "").lower() in DONE_STATUSES)
        done_recent = sum(1 for t in mine if str(t.get("status") or "").lower() in DONE_STATUSES
                          and (d := _done_time(t)) and d >= since)
        due = as_naive_utc(g.get("due_date"))
        days_left = None if due is None else (due - now).days if due >= now else -(now - due).days
        flagged = risk.get(gid)
        level = flagged["level"] if flagged else ("no_tasks" if total == 0 else "on_track")
        tone = {"late": "bad", "soon": "warn", "slipping": "warn", "no_tasks": "neutral"}.get(level, "good")
        forecast, misses = _forecast(total - done, done_recent, due, now) if total else ("", False)
        # the numbers (done, days left) are shown beside this line, so it says why the goal is flagged, not the numbers again
        status_line = ({"late": "Past its date and not finished.", "soon": "Due soon and under half done.",
                        "slipping": flagged["reason"].capitalize() + "."}[level] if flagged
                       else "Nothing is planned for it yet." if total == 0 else "On track by its tasks and dates.")
        if total and done == total:
            level, tone, status_line = "all_done", "good", "Every task is done, waiting for review."
        elif level == "on_track" and misses:
            # fine by its tasks and dates today, but the recent pace says it will miss: worth a look, not counted as at risk
            level, tone, status_line = "pace", "warn", "Under way, but at the recent pace it will miss its date."
        rows.append({
            "id": gid, "title": str(g.get("title") or "Untitled goal"), "who": _goal_who(g), "level": level, "tone": tone,
            "done": done, "total": total, "percent": round(done / total * 100) if total else None,
            "days_left": days_left, "due": due.date().isoformat() if due else None,
            "status_line": status_line,
            "forecast": forecast,
            "blocker": _blocker(mine, now),
            "_sort": (flagged["rank"] if flagged else 2.5 if level == "pace" else 3, due or datetime.max),
        })
    rows.sort(key=lambda r: r.pop("_sort"))
    shown = rows[:MAX_GOALS]
    return {"count": len(rows), "at_risk": sum(1 for r in rows if r["level"] in ("late", "soon", "slipping")),
            "goals": shown, "more": max(len(rows) - len(shown), 0),
            "note": "Forecasts are estimates from the tasks finished in the last two weeks."}


# ================================================================================================ the owner's list
def _age(when: Any, now: datetime) -> int:
    t = as_naive_utc(when)
    return max((now - t).days, 0) if t else 0


def _group(group_id: str, label: str, tone: str, lines: list[str]) -> dict[str, Any] | None:
    if not lines:
        return None
    shown = lines[:MAX_ITEMS]
    if len(lines) > MAX_ITEMS:
        shown.append(f"and {len(lines) - MAX_ITEMS} more")
    return {"id": group_id, "label": label, "count": len(lines), "tone": tone, "items": shown}


def owner_list(goals: list[dict[str, Any]], tasks: list[dict[str, Any]], requests: list[dict[str, Any]],
               no_mom: list[dict[str, Any]], owner_emails: set[str], now: datetime) -> dict[str, Any]:
    """What is waiting on the owner: goals to sign off, access requests, escalations, their own tasks, meetings
    without minutes. Only things the owner can act on, worst first."""
    groups: list[dict[str, Any] | None] = []

    review = [g for g in goals if str(g.get("status") or "").lower() == "pending_review" and g.get("source") != BOT_SOURCE]
    review.sort(key=lambda g: as_naive_utc(g.get("updated_at")) or now)
    waited = [(_age(g.get("updated_at"), now), g) for g in review]
    lines = [f"“{_short(g.get('title'))}” is finished and waiting for your sign-off ({_plural(d, 'day')})" for d, g in waited]
    groups.append(_group("signoff", "Goals to sign off", "bad" if any(d >= SIGNOFF_SLOW_DAYS for d, _ in waited) else "warn", lines))

    pending = sorted((r for r in requests if str(r.get("status") or "") == "pending"), key=lambda r: as_naive_utc(r.get("created_at")) or now)
    lines = [f"{r.get('requester_name') or r.get('requester_email') or 'Someone'} asked to become a co-owner "
             f"({_plural(_age(r.get('created_at'), now), 'day')} ago)" for r in pending]
    groups.append(_group("access", "Access requests", "warn", lines))

    open_tasks = [t for t in tasks if str(t.get("status") or "").lower() not in DONE_STATUSES
                  and str(t.get("status") or "").lower() not in IGNORED_TASKS and t.get("source") != BOT_SOURCE]
    escalated = sorted((_row(t, now) for t in open_tasks if t.get("owner_escalated") is True), key=lambda r: (r["rank"], -r["days_overdue"]))
    lines = [f"“{_short(r['title'])}” with {r['who']}" + (f" ({_plural(r['days_overdue'], 'day')} late)" if r["days_overdue"] else "")
             for r in escalated]
    groups.append(_group("escalated", "Escalated to you", "bad", lines))

    mine = [t for t in open_tasks if owner_emails & _assignees(t)]
    rows = sorted((_row(t, now) for t in mine), key=lambda r: (r["due"] is None, r["due"] or datetime.max))
    overdue = [r for r in rows if r["days_overdue"] > 0]
    soon = [r for r in rows if r["due"] and now <= r["due"] <= now + OWN_SOON]
    groups.append(_group("yours_overdue", "Your own tasks that are late", "bad",
                         [f"“{_short(r['title'])}” ({_plural(r['days_overdue'], 'day')} late)" for r in overdue]))
    groups.append(_group("yours_soon", "Your own tasks due this week", "neutral",
                         [f"“{_short(r['title'])}” (due {r['due']:%a %d %b})" for r in soon]))

    groups.append(_group("no_mom", "Meetings without minutes", "warn",
                         [f"{_short(m_.get('title'), 50)} ({(m_['ended'] + IST_OFFSET):%a %d %b})" for m_ in no_mom]))

    kept = [g for g in groups if g]
    return {"total": sum(g["count"] for g in kept), "groups": kept}


# ================================================================================================ the database side
def owner_identity(db: Any, org_id: str) -> set[str]:
    """The emails of the company's owner and co-owners (stored by email or by user id)."""
    from bson import ObjectId

    from .notification_service import get_user_email

    org = db.organizations.find_one({"_id": ObjectId(org_id)}, {"owner_id": 1, "co_owners": 1}) if ObjectId.is_valid(str(org_id)) else None
    ids = {i for i in [(org or {}).get("owner_id"), *((org or {}).get("co_owners") or [])] if i}
    emails = {str(i).lower() for i in ids if "@" in str(i)}
    emails |= {(get_user_email(i) or "").lower() for i in ids if "@" not in str(i)}
    return {e for e in emails if e}


def build_sections(db: Any, org_id: str, now: datetime, snap_doc: dict[str, Any] | None,
                   goals: list[dict[str, Any]], tasks: list[dict[str, Any]]) -> dict[str, Any]:
    """The three sections for one company. Never raises: a section that fails says it could not be worked out."""
    from .mom_followup import meetings_without_minutes

    def attempt(name: str, build):
        try:
            return build()
        except Exception as e:      # one broken section must not take the page down
            logger.warning("weekly section %s failed for %s: %s", name, org_id, e)
            return {"error": True}

    def owner_part():
        requests = list(db.owner_requests.find({"org_id": org_id, "status": "pending"}, {"token": 0}))
        return owner_list(goals, tasks, requests, meetings_without_minutes(db, org_id, now), owner_identity(db, org_id), now)

    return {
        "money": attempt("money", lambda: money_section(snap_doc, now)),
        "goals": attempt("goals", lambda: goals_section(goals, tasks, now)),
        "owner_list": attempt("owner_list", owner_part),
    }
