"""The owner's "pulse": five numbers on page 1 of the weekly report, and the few things that need the owner.

Cash runway, money owed to the company, sales, goals at risk, and people who need attention. Each is a tile with a
plain value, a red / amber / green tone, one line of detail and, from the second week on, how it moved since last week.

Rules this module keeps:
* Nothing is invented. Money comes only from the Zoho Books snapshot (``books_snapshot`` / ``finance_cards``); goals and
  people come from the task list. A tile with no data says why ("Zoho Books is not connected") instead of showing a
  zero. An estimate (sales pace) is labelled as one.
* Only amounts in the company's own currency are shown, as the snapshot already guarantees.
* For the owner only: it holds the company's finances and names people. The callers enforce that.

``compute`` holds all the rules and touches no database, so every tile can be tested with made-up inputs.
"""
import calendar
import logging
from datetime import date, datetime, timedelta
from typing import Any

from .books_snapshot import SNAPSHOT_SCHEMA, parse_date
from .finance_cards import _month_covered, _runway_card
from .owner_alerts import DONE_STATUSES, as_naive_utc

logger = logging.getLogger("yesboss.weekly_pulse")

TONES = ("good", "warn", "bad", "neutral")
GOAL_SOON = timedelta(days=14)     # a goal due within this long, and under half done, is at risk
GOAL_HALF = 0.5
SLIPPING_SHARE = 1 / 3             # a third of a goal's tasks overdue (at least 3 tasks) is slipping
STALE_BOOKS_DAYS = 3               # Zoho Books figures older than this are labelled with their date
PACE_FROM_DAY = 7                  # before this day of the month a pace estimate is too noisy to show
MAX_NEEDS_YOU = 3
IGNORED_TASKS = {"archived", "cancelled", "canceled", "deleted"}
OPEN_GOAL = {"active", ""}
BOT_SOURCE = "daily_checkin"


# ---------------------------------------------------------------- money
def _indian(n: int) -> str:
    s = str(n)
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts) + "," + tail


def money(value: float, currency: str | None) -> str:
    """A short amount the way the company writes it: lakh / crore for rupees, K / M otherwise."""
    sign = "-" if value < 0 else ""
    v = abs(float(value))
    if (currency or "").upper() == "INR":
        if v >= 1e7:
            return f"{sign}₹{v / 1e7:.1f} crore"
        if v >= 1e5:
            return f"{sign}₹{v / 1e5:.1f} lakh"
        return f"{sign}₹{_indian(round(v))}"
    code = (currency or "").upper()
    prefix = f"{code} " if code else ""
    if v >= 1e6:
        return f"{sign}{prefix}{v / 1e6:.1f}M"
    if v >= 1e4:
        return f"{sign}{prefix}{v / 1e3:.0f}K"
    return f"{sign}{prefix}{v:,.0f}"


def _tile(tile_id: str, label: str, display: str, tone: str, detail: str, available: bool = True) -> dict[str, Any]:
    return {"id": tile_id, "label": label, "display": display, "tone": tone if tone in TONES else "neutral",
            "detail": detail, "change": None, "available": available}


def _no_data(tile_id: str, label: str, why: str) -> dict[str, Any]:
    return _tile(tile_id, label, "—", "neutral", why, available=False)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


# ---------------------------------------------------------------- the money tiles (Zoho Books only)
def _books_data(snap_doc: dict[str, Any] | None) -> dict[str, Any] | None:
    data = (snap_doc or {}).get("data")
    if not data or (data.get("schema") or 1) < SNAPSHOT_SCHEMA:
        return None
    return data


def _runway_tile(data: dict[str, Any], as_of: date, cur: str | None) -> tuple[dict[str, Any], str | None, float | None]:
    card, note = _runway_card(data, as_of)
    if not card:
        return _no_data("cash_runway", "Cash runway", "Not enough Zoho Books history to work it out yet."), None, None
    head = card["headline"]
    months = head.get("value") if head.get("kind") == "months" else None
    lines = card.get("lines") or []
    detail = ""
    if len(lines) >= 2:
        detail = f"Cash {money(lines[0]['value'], cur)} · spends about {money(lines[1]['value'], cur)} a month"
    display = f"{months:.1f} months" if months is not None else str(head.get("text") or "—")
    tile = _tile("cash_runway", "Cash runway", display, card["tone"], detail)
    return tile, (note if card["tone"] in ("bad", "warn") else None), months


def _owed_tile(data: dict[str, Any], cur: str | None) -> tuple[dict[str, Any], str | None, float | None]:
    recv = data.get("receivables") or {}
    total = float(recv.get("total") or 0.0)
    overdue = float(recv.get("overdue_total") or 0.0)
    if total <= 0:
        return _tile("owed_to_you", "Owed to you", money(0, cur), "good", "Customers owe nothing right now."), None, 0.0
    share = overdue / total
    tone = "bad" if share >= 0.5 else "warn" if share >= 0.2 else "good"
    top = (recv.get("top_overdue") or [{}])[0].get("customer")
    if overdue > 0:
        detail = f"{money(overdue, cur)} overdue ({_plural(int(recv.get('overdue_count') or 0), 'invoice')})"
        detail += f", most from {top}" if top else ""
    else:
        detail = "Nothing is overdue."
    note = None
    if tone != "good":
        note = f"{money(overdue, cur)} is overdue from customers" + (f", most of it from {top}." if top else ".")
    return _tile("owed_to_you", "Owed to you", money(total, cur), tone, detail), note, overdue


def _sales_tile(data: dict[str, Any], as_of: date, cur: str | None) -> dict[str, Any]:
    sales = data.get("sales") or {}
    this, last = float(sales.get("this_month") or 0.0), float(sales.get("last_month") or 0.0)
    if not this and not last:
        return _no_data("sales", "Sales this month", "No invoices in Zoho Books for this or last month.")
    days = calendar.monthrange(as_of.year, as_of.month)[1]
    so_far = as_of.day < days
    last_key = f"{(date(as_of.year, as_of.month, 1) - timedelta(days=1)):%Y-%m}"
    last_ok = bool(last) and _month_covered(data, ("sales",), last_key)
    display = f"{money(this, cur)} so far" if so_far else money(this, cur)
    if not last_ok:
        detail = "Last month's invoices were not fully read, so there is no comparison." if last else "No sales last month to compare with."
        return _tile("sales", "Sales this month", display, "neutral", detail)
    if so_far and as_of.day < PACE_FROM_DAY:
        return _tile("sales", "Sales this month", display, "neutral", f"The month has just started. Last month: {money(last, cur)}.")
    basis = this / as_of.day * days if so_far else this
    pct = (basis - last) / last * 100
    tone = "good" if pct >= 0 else "warn" if pct > -15 else "bad"
    detail = (f"On pace for {money(basis, cur)}, {pct:+.0f}% vs last month's {money(last, cur)} (an estimate)" if so_far
              else f"{pct:+.0f}% vs last month's {money(last, cur)}")
    return _tile("sales", "Sales this month", display, tone, detail)


# ---------------------------------------------------------------- goals at risk (the task list)
def goals_at_risk(goals: list[dict[str, Any]], tasks: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """Open goals that are late, due soon and under half done, or whose tasks are slipping. Most serious first."""
    by_goal: dict[str, list[dict[str, Any]]] = {}
    for t in tasks:
        if str(t.get("status") or "").lower() in IGNORED_TASKS or t.get("source") == BOT_SOURCE:
            continue
        gid = str(t.get("goal_id") or "")
        if gid:
            by_goal.setdefault(gid, []).append(t)
    out = []
    for g in goals:
        if str(g.get("status") or "active").lower() not in OPEN_GOAL or g.get("source") == BOT_SOURCE:
            continue
        mine = by_goal.get(str(g.get("_id")), [])
        total = len(mine)
        done = sum(1 for t in mine if str(t.get("status") or "").lower() in DONE_STATUSES)
        if total and done == total:
            continue
        overdue = sum(1 for t in mine if str(t.get("status") or "").lower() not in DONE_STATUSES
                      and (d := as_naive_utc(t.get("due_date"))) and d < now)
        due = as_naive_utc(g.get("due_date"))
        title = str(g.get("title") or "Untitled goal")
        if due and due < now:
            late = max((now - due).days, 1)
            out.append({"id": str(g.get("_id")), "title": title, "rank": 0, "level": "late",
                        "reason": f"{_plural(late, 'day')} past its date" + (f", {done} of {total} tasks done" if total else "")})
        elif due and due - now <= GOAL_SOON and total and done / total < GOAL_HALF:
            left = max((due - now).days, 0)
            out.append({"id": str(g.get("_id")), "title": title, "rank": 1, "level": "soon",
                        "reason": f"due in {_plural(left, 'day')}, only {done} of {total} tasks done"})
        elif total >= 3 and overdue / total >= SLIPPING_SHARE:
            out.append({"id": str(g.get("_id")), "title": title, "rank": 2, "level": "slipping",
                        "reason": f"{overdue} of {total} tasks are overdue"})
    out.sort(key=lambda r: (r["rank"], r["title"]))
    return out


def _goals_tile(risky: list[dict[str, Any]], any_goal: bool) -> tuple[dict[str, Any], str | None]:
    if not any_goal:
        return _no_data("goals_at_risk", "Goals at risk", "There are no open goals yet."), None
    if not risky:
        return _tile("goals_at_risk", "Goals at risk", "None", "good", "Every open goal is on track by its tasks and dates."), None
    late = any(r["level"] == "late" for r in risky)
    tone = "bad" if late or len(risky) >= 3 else "warn"
    shown = "; ".join(f"“{r['title'][:40]}” ({r['reason']})" for r in risky[:2])
    more = f" and {len(risky) - 2} more" if len(risky) > 2 else ""
    top = risky[0]
    note = f"“{top['title'][:50]}” is {top['reason']}." if top["level"] != "slipping" else f"“{top['title'][:50]}”: {top['reason']}."
    return _tile("goals_at_risk", "Goals at risk", f"{len(risky)} at risk", tone, shown + more), note


def _people_tile(watch: dict[str, Any] | None) -> tuple[dict[str, Any], str | None]:
    if not watch or watch.get("error"):
        return _no_data("people", "People needing attention", "The people check could not be worked out just now."), None
    needs = watch.get("needs_attention") or []
    if not needs:
        return _tile("people", "People needing attention", "Nobody stands out", "good", "No one has a pile of late or untouched work."), None
    names = ", ".join(n["name"] for n in needs[:3])
    tone = "bad" if len(needs) >= 3 else "warn"
    top = needs[0]
    reason = (top.get("reasons") or [""])[0]
    return (_tile("people", "People needing attention", _plural(len(needs), "person") if len(needs) == 1 else f"{len(needs)} people", tone, names),
            f"{top['name']}: {reason}." if reason else f"Look at {top['name']}'s open work.")


# ---------------------------------------------------------------- week on week
def _delta(tile: dict[str, Any], cur: float | None, prev: float | None, higher_is_better: bool, fmt) -> None:
    if cur is None or prev is None:
        return
    diff = cur - prev
    if abs(diff) < 0.05:
        tile["change"] = {"text": "same as last week", "tone": "neutral", "direction": 0}
        return
    up = diff > 0
    tile["change"] = {"text": f"{'up' if up else 'down'} {fmt(abs(diff))} from last week",
                      "tone": "good" if up == higher_is_better else "bad", "direction": 1 if up else -1}


# ---------------------------------------------------------------- the whole pulse
def compute(snap_doc: dict[str, Any] | None, goals: list[dict[str, Any]], tasks: list[dict[str, Any]],
            watch: dict[str, Any] | None, now: datetime, previous: dict[str, float] | None = None) -> dict[str, Any]:
    """The pulse for one company. Never raises for a bad tile: that tile says it could not be worked out."""
    data = _books_data(snap_doc)
    cur = (data or {}).get("currency")
    as_of = (parse_date(data.get("as_of")) if data else None) or now.date()
    tiles: list[dict[str, Any]] = []
    needs: list[tuple[int, str]] = []
    values: dict[str, float] = {}
    notes: list[str] = []

    def safe(tile_id: str, label: str, build):
        try:
            return build()
        except Exception as e:     # one broken tile must not take the page down
            logger.warning("pulse tile %s failed: %s", tile_id, e)
            return _no_data(tile_id, label, "Could not be worked out just now.")

    if data is None:
        why = "Zoho Books is not connected, so there are no money figures."
        for tid, label in (("cash_runway", "Cash runway"), ("owed_to_you", "Owed to you"), ("sales", "Sales this month")):
            tiles.append(_no_data(tid, label, why))
    else:
        runway = safe("cash_runway", "Cash runway", lambda: _runway_tile(data, as_of, cur))
        if isinstance(runway, tuple):
            tile, note, months = runway
            _delta(tile, months, (previous or {}).get("cash_runway"), True, lambda x: f"{x:.1f} months")
            if months is not None:
                values["cash_runway"] = months
            if note:
                needs.append((0 if tile["tone"] == "bad" else 1, note))
            tiles.append(tile)
        else:
            tiles.append(runway)
        owed = safe("owed_to_you", "Owed to you", lambda: _owed_tile(data, cur))
        if isinstance(owed, tuple):
            tile, note, overdue = owed
            _delta(tile, overdue, (previous or {}).get("overdue"), False, lambda x: money(x, cur))
            if overdue is not None:
                values["overdue"] = overdue
            if note:
                needs.append((0 if tile["tone"] == "bad" else 1, note))
            tiles.append(tile)
        else:
            tiles.append(owed)
        tiles.append(safe("sales", "Sales this month", lambda: _sales_tile(data, as_of, cur)))
        age = (now.date() - as_of).days
        if age > STALE_BOOKS_DAYS:
            notes.append(f"The money figures are from Zoho Books as of {as_of.strftime('%d %b')}, {_plural(age, 'day')} ago.")
        notes.extend((data.get("notes") or [])[:2])

    risky: list[dict[str, Any]] = []
    try:
        risky = goals_at_risk(goals, tasks, now)
        any_open = any(str(g.get("status") or "active").lower() in OPEN_GOAL and g.get("source") != BOT_SOURCE for g in goals)
        tile, note = _goals_tile(risky, any_open)
    except Exception as e:
        logger.warning("pulse goals failed: %s", e)
        tile, note = _no_data("goals_at_risk", "Goals at risk", "Could not be worked out just now."), None
    if tile["available"]:
        _delta(tile, float(len(risky)), (previous or {}).get("goals_at_risk"), False, lambda x: str(int(round(x))))
        values["goals_at_risk"] = float(len(risky))
    if note:
        needs.append((0 if tile["tone"] == "bad" else 1, note))
    tiles.append(tile)

    tile, note = _people_tile(watch)
    if tile["available"]:
        count = float(len((watch or {}).get("needs_attention") or []))
        _delta(tile, count, (previous or {}).get("people"), False, lambda x: str(int(round(x))))
        values["people"] = count
    if note:
        needs.append((1, note))
    tiles.append(tile)

    needs.sort(key=lambda n: n[0])
    return {
        "as_of": now.isoformat(),
        "currency": cur,
        "books": {"connected": data is not None, "as_of": as_of.isoformat() if data else None},
        "tiles": tiles,
        "needs_you": [text for _, text in needs[:MAX_NEEDS_YOU]],
        "compared": bool(previous),
        "notes": notes,
        "values": values,
    }


def summary_line(pulse: dict[str, Any] | None) -> str:
    """One line for the notification that carries the weekly report."""
    if not pulse:
        return ""
    parts = []
    for t in pulse.get("tiles") or []:
        if t.get("available"):
            parts.append(f"{t['label']}: {t['display']}")
    return ("This week: " + " · ".join(parts) + ".") if parts else ""


# ---------------------------------------------------------------- the database side
def week_key(now: datetime) -> str:
    """The Monday of the week `now` falls in, as a date string (one stored pulse per company per week)."""
    return (now.date() - timedelta(days=now.weekday())).isoformat()


def previous_values(db: Any, org_id: str, now: datetime) -> dict[str, float] | None:
    """The numbers saved in the latest earlier week, to show how each tile moved. None in the first week."""
    try:
        row = db.pulse_history.find_one({"organization_id": org_id, "week": {"$lt": week_key(now)}}, sort=[("week", -1)])
    except Exception as e:
        logger.warning("pulse history unreadable for %s: %s", org_id, e)
        return None
    return dict((row or {}).get("values") or {}) or None


def save_values(db: Any, org_id: str, now: datetime, pulse: dict[str, Any]) -> None:
    """Remember this week's numbers (once per week: running it again replaces them). Never raises."""
    try:
        db.pulse_history.update_one(
            {"organization_id": org_id, "week": week_key(now)},
            {"$set": {"values": pulse.get("values") or {}, "saved_at": datetime.utcnow()}}, upsert=True)
    except Exception as e:
        logger.warning("pulse history not saved for %s: %s", org_id, e)


def build_pulse(db: Any, org_id: str, now: datetime | None = None, watch: dict[str, Any] | None = None) -> dict[str, Any]:
    """The pulse for one company, from the database. Never raises: a problem here must not stop the weekly report."""
    from .performance_watch import performance_watch

    now = now or datetime.utcnow()
    try:
        snap = db.books_snapshots.find_one({"organization_id": org_id})
        goals = list(db.goals.find({"organization_id": org_id, "personal": {"$ne": True}}))   # not what a person keeps to themselves
        tasks = list(db.tasks.find({"organization_id": org_id, "personal": {"$ne": True}}))
        if watch is None:
            watch = performance_watch(db, org_id, now)
        from .weekly_sections import build_sections

        pulse = compute(snap, goals, tasks, watch, now, previous_values(db, org_id, now))
        pulse["sections"] = build_sections(db, org_id, now, snap, goals, tasks)     # money, goals, what waits on the owner
        return pulse
    except Exception as e:
        logger.warning("weekly pulse failed for %s: %s", org_id, e)
        return {"as_of": now.isoformat(), "currency": None, "books": {"connected": False, "as_of": None}, "tiles": [],
                "needs_you": [], "compared": False, "notes": [], "values": {}, "sections": {}, "error": True}
