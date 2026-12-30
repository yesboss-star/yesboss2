"""What reaches the owner, and how.

The owner is not a task chaser. Two channels, kept apart:

  * Interrupt (push / email now): only for things the owner has to act on, and only a few a day. A high or critical
    task that is a day or more overdue, or one that has sat blocked for a day. At most DAILY_INTERRUPT_CAP a day per
    owner; anything over the cap is not lost, it waits for the next day's slots and is in the digest meanwhile.
  * Digest (one in-app message and one email each morning): everything else, grouped, so the owner can see the whole
    picture without being pinged for each item. Nothing is sent when there is nothing to report.

Reminders to the people doing the work are not handled here (they come from the assigner's own account, see
agents/task_interaction_agent.py), and the owner is not copied on them.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo.errors import DuplicateKeyError

from ..utils.dates import normalize_due_date

logger = logging.getLogger("yesboss.owner_alerts")

HIGH_PRIORITIES = frozenset({"high", "urgent", "critical", "p0", "p1"})
CRITICAL_PRIORITIES = frozenset({"urgent", "critical", "p0"})
DONE_STATUSES = ("completed", "approved")
BLOCKED_STATUSES = frozenset({"blocked", "at_risk"})
DAILY_INTERRUPT_CAP = 3
DIGEST_MAX_ROWS = 6  # per section; the rest is a count with a link
IST_OFFSET = timedelta(hours=5, minutes=30)  # the company works in India: "today" means the Indian date


def is_high_priority(task: dict[str, Any]) -> bool:
    return str(task.get("priority") or "").strip().lower() in HIGH_PRIORITIES


def _rank(task: dict[str, Any]) -> int:
    """Smaller sorts first: critical, high, medium, low."""
    p = str(task.get("priority") or "").strip().lower()
    if p in CRITICAL_PRIORITIES:
        return 0
    if p in HIGH_PRIORITIES:
        return 1
    return 3 if p == "low" else 2


def as_naive_utc(value: Any) -> datetime | None:
    """A stored date as naive UTC. Accepts datetimes and the several string shapes tasks carry; None if unreadable."""
    if value is None or value == "":
        return None
    try:
        dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(normalize_due_date(value)).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC).replace(tzinfo=None)
    return dt


def _day_key(now: datetime) -> str:
    return (now + IST_OFFSET).date().isoformat()


def take_interrupt_slot(db: Any, org_id: str, owner_id: str, now: datetime | None = None, cap: int = DAILY_INTERRUPT_CAP) -> bool:
    """Claim one of the owner's interrupts for today. False once the cap is used up. Atomic, so two workers
    cannot both take the last slot."""
    now = now or datetime.utcnow()
    key = f"{org_id}:{owner_id}:{_day_key(now)}"
    try:
        db.owner_alert_log.find_one_and_update(
            {"_id": key, "count": {"$lt": cap}},
            {"$inc": {"count": 1}, "$setOnInsert": {"org_id": org_id, "owner_id": owner_id, "created_at": now}},
            upsert=True,
        )
        return True
    except DuplicateKeyError:
        return False  # the document exists and is at the cap


def _row(task: dict[str, Any], now: datetime) -> dict[str, Any]:
    due = as_naive_utc(task.get("due_date"))
    who = task.get("assignee_email") or ""
    if not who:
        ids = task.get("assignee_id")
        who = ids if isinstance(ids, str) else (ids[0] if isinstance(ids, list) and ids else "")
    return {
        "id": str(task.get("_id", "")),
        "title": task.get("title") or "Untitled task",
        "who": str(who) or "Unassigned",
        "priority": str(task.get("priority") or "medium").lower(),
        "due": due,
        "days_overdue": max((now - due).days, 0) if due and due < now else 0,
        "rank": _rank(task),
        "goal": bool(task.get("_is_goal")),
    }


def group_for_digest(items: list[dict[str, Any]], now: datetime, owner_email: str = "") -> dict[str, list[dict[str, Any]]]:
    """Open tasks (and goals) grouped for a morning read. Most pressing first inside each group."""
    soon = now + timedelta(hours=48)
    owner_email = (owner_email or "").strip().lower()
    overdue, due_soon, blocked, yours = [], [], [], []
    for task in items:
        row = _row(task, now)
        due = row["due"]
        status = str(task.get("status") or "").lower()
        is_overdue = bool(due and due < now)
        is_soon = bool(due and now <= due <= soon)
        if status in BLOCKED_STATUSES:
            blocked.append(row)
        elif is_overdue:
            overdue.append(row)
        elif is_soon:
            due_soon.append(row)
        if owner_email and row["who"].strip().lower() == owner_email and (is_overdue or is_soon) and status not in BLOCKED_STATUSES:
            yours.append(row)
    far = datetime.max
    overdue.sort(key=lambda r: (r["rank"], -r["days_overdue"]))
    due_soon.sort(key=lambda r: (r["rank"], r["due"] or far))
    blocked.sort(key=lambda r: r["rank"])
    yours.sort(key=lambda r: (r["rank"], r["due"] or far))
    return {"overdue": overdue, "due_soon": due_soon, "blocked": blocked, "yours": yours}


def build_owner_digest(db: Any, org_id: str, owner_email: str = "", now: datetime | None = None) -> dict[str, list[dict[str, Any]]]:
    """Open tasks and goals of the company, grouped for the owner's morning read."""
    from .mom_followup import meetings_without_minutes

    now = now or datetime.utcnow()
    digest = group_for_digest(open_items_of(db, org_id), now, owner_email)
    digest["no_mom"] = meetings_without_minutes(db, org_id, now)
    return digest


def open_items_of(db: Any, org_id: str) -> list[dict[str, Any]]:
    """Every unfinished task and goal of a company; goals are marked so they read as goals."""
    # the owner's own list from the daily check-in is theirs to run, not company work to report on
    # nor what an employee keeps to themselves ("only for me")
    tasks = list(db.tasks.find({"organization_id": org_id, "status": {"$nin": list(DONE_STATUSES)}, "source": {"$ne": "daily_checkin"}, "personal": {"$ne": True}}))
    goals = [dict(g, _is_goal=True) for g in db.goals.find({"organization_id": org_id, "status": {"$ne": "completed"}, "source": {"$ne": "daily_checkin"}, "personal": {"$ne": True}})]
    return tasks + goals


def _line(row: dict[str, Any], kind: str) -> str:
    tag = f", {row['priority']}" if row["rank"] < 2 else ""
    if row.get("goal"):
        tag += ", goal"
    if kind == "overdue":
        return f"• {row['title']} — {row['who']} ({row['days_overdue']}d late{tag})"
    if kind == "due_soon":
        due = row["due"].strftime("%d %b") if row["due"] else "soon"
        return f"• {row['title']} — {row['who']} (due {due}{tag})"
    if kind == "yours":
        return f"• {row['title']} (yours{tag})"
    return f"• {row['title']} — {row['who']} (blocked{tag})"


def format_owner_digest(digest: dict[str, list[dict[str, Any]]]) -> tuple[str, str]:
    """(title, message). The message lists a few of each group, most pressing first; the rest are counted."""
    titles = {"overdue": "Overdue", "due_soon": "Due in the next 48 hours", "blocked": "Blocked", "yours": "Waiting on you"}
    parts, lines = [], []
    for kind in ("overdue", "blocked", "due_soon", "yours"):
        rows = digest.get(kind) or []
        if not rows:
            continue
        if kind != "yours":
            parts.append(f"{len(rows)} {'due soon' if kind == 'due_soon' else kind}")
        lines.append(f"{titles[kind]} ({len(rows)})")
        lines.extend(_line(r, kind) for r in rows[:DIGEST_MAX_ROWS])
        if len(rows) > DIGEST_MAX_ROWS:
            lines.append(f"… and {len(rows) - DIGEST_MAX_ROWS} more")
        lines.append("")
    meetings = digest.get("no_mom") or []
    if meetings:
        parts.append(f"{len(meetings)} meeting{'' if len(meetings) == 1 else 's'} without minutes")
        lines.append(f"Meetings without minutes ({len(meetings)})")
        lines.extend(f"• {m['title']} ({(m['ended'] + IST_OFFSET).strftime('%a %d %b')})" for m in meetings[:DIGEST_MAX_ROWS])
        if len(meetings) > DIGEST_MAX_ROWS:
            lines.append(f"… and {len(meetings) - DIGEST_MAX_ROWS} more")
        lines.append("")
    title = "Your daily digest: " + ", ".join(parts) if parts else "Your daily digest: items waiting on you"
    return title, "\n".join(lines).strip()


def digest_is_empty(digest: dict[str, list[dict[str, Any]]]) -> bool:
    return not any(digest.get(k) for k in ("overdue", "due_soon", "blocked", "yours", "no_mom"))


async def send_owner_digests(db: Any, now: datetime | None = None) -> int:
    """One digest per company owner per day, only when there is something in it. Returns how many were sent."""
    from .notification_service import create_and_deliver, get_user_email

    now = now or datetime.utcnow()
    sent = 0
    for org in list(db.organizations.find({}, {"_id": 1, "owner_id": 1})):
        owner_id = org.get("owner_id")
        org_id = str(org["_id"])
        if not owner_id:
            continue
        try:
            owner_email = get_user_email(owner_id) or ""
            digest = build_owner_digest(db, org_id, owner_email, now)
            if digest_is_empty(digest):
                continue
            try:
                db.owner_digest_log.insert_one({"_id": f"{org_id}:{_day_key(now)}", "sent_at": now})
            except DuplicateKeyError:
                continue  # already sent today (another run or worker)
            title, message = format_owner_digest(digest)
            await create_and_deliver(
                user_id=owner_id,
                org_id=org_id,
                type="owner_digest",
                title=title,
                message=message,
                link="/dashboard",
                email=owner_email or None,
                skip_channels=("push", "cliq"),  # a morning read, not a ping
            )
            sent += 1
        except Exception as e:  # one company's problem must not stop the others
            logger.error("Owner digest failed for org %s: %s", org_id, e)
    return sent
