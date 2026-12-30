"""Follow-ups to the people doing the work: at most one message per person per day.

A task that is past its deadline is followed up, but never more than once a day for a person, however many late
tasks they have: those are rolled into ONE message. How often a single task comes back depends on its priority:

    critical / high   every day
    medium            every 2 days
    low               every 7 days

Any sign of life on a task (a status change, a comment, an edit in the last day) pauses it. Nothing goes out at night:
the job runs once, at 10:00 India time. The owner is not copied; the owner reads the morning digest instead
(see core/owner_alerts.py).

The first "this is overdue" message, and the reminders before the deadline, are sent by core/scheduler.py as before.
"""

import logging
from datetime import datetime, timedelta
from typing import Any

from pymongo.errors import DuplicateKeyError

from .owner_alerts import (
    DONE_STATUSES,
    _day_key,
    _rank,
    as_naive_utc,
    digest_is_empty,
    format_owner_digest,
    group_for_digest,
    open_items_of,
)
from .recipients import is_current_member

logger = logging.getLogger("yesboss.followups")

ROW_LIMIT = 6  # tasks listed in one message; the rest are counted
PAUSE_AFTER_ACTIVITY = timedelta(days=1)
SLACK = timedelta(hours=4)  # the job runs at the same hour each day; this stops a few minutes' drift skipping a day


def interval_for(task: dict[str, Any]) -> timedelta:
    rank = _rank(task)
    if rank <= 1:
        return timedelta(days=1)
    return timedelta(days=7) if rank == 3 else timedelta(days=2)


def _assignee(task: dict[str, Any]) -> str:
    email = task.get("assignee_email")
    if isinstance(email, str) and email:
        return email.strip().lower()
    ids = task.get("assignee_id")
    first = ids if isinstance(ids, str) else (ids[0] if isinstance(ids, list) and ids else "")
    return str(first).strip().lower()


def is_due_for_followup(task: dict[str, Any], now: datetime) -> bool:
    """Overdue, not finished, not recently touched, and long enough since the last message about it."""
    if str(task.get("status") or "").lower() in DONE_STATUSES:
        return False
    due = as_naive_utc(task.get("due_date"))
    if due is None or due >= now:
        return False
    touched = as_naive_utc(task.get("updated_at"))
    if touched is not None and touched > now - PAUSE_AFTER_ACTIVITY:
        return False
    last = as_naive_utc(task.get("last_followup_at")) or as_naive_utc(task.get("overdue_notified_at")) or due
    return now - last >= interval_for(task) - SLACK


async def send_overdue_followups(db: Any, now: datetime | None = None) -> int:
    """One roll-up message per person with late work. Returns how many people were messaged."""
    from ..agents.task_interaction_agent import personal_reminders_cover
    from .notification_service import create_and_deliver

    now = now or datetime.utcnow()
    by_person: dict[tuple[str, str], list[dict[str, Any]]] = {}
    # a person's own "only for me" task is theirs to run: nobody is chased about it
    for task in db.tasks.find({"due_date": {"$gt": ""}, "status": {"$nin": list(DONE_STATUSES)}, "source": {"$ne": "daily_checkin"}, "personal": {"$ne": True}}):
        org_id = task.get("organization_id") or ""
        who = _assignee(task)
        if org_id and who and is_due_for_followup(task, now) and is_current_member(db, org_id, who):
            by_person.setdefault((org_id, who), []).append(task)

    messaged = 0
    for (org_id, who), tasks in by_person.items():
        try:
            try:
                db.followup_log.insert_one({"_id": f"{org_id}:{who}:{_day_key(now)}", "sent_at": now})
            except DuplicateKeyError:
                continue  # this person already had their follow-up today
            tasks.sort(key=lambda t: (_rank(t), as_naive_utc(t.get("due_date")) or now))
            lines = []
            for t in tasks[:ROW_LIMIT]:
                days = max((now - (as_naive_utc(t.get("due_date")) or now)).days, 0)
                p = str(t.get("priority") or "").lower()
                tag = f", {p}" if _rank(t) < 2 else ""
                lines.append(f"• {t.get('title') or 'Untitled task'} ({days}d late{tag})")
            if len(tasks) > ROW_LIMIT:
                lines.append(f"… and {len(tasks) - ROW_LIMIT} more")
            lines.append("Update the status or leave a comment and I'll stop reminding you about it.")
            n = len(tasks)
            await create_and_deliver(
                user_id=who,
                org_id=org_id,
                type="task_deadline",
                title="1 task needs an update" if n == 1 else f"{n} tasks need an update",
                message="\n".join(lines),
                link="/dashboard/task",
                skip_channels=("cliq",) if all(personal_reminders_cover(db, t) for t in tasks) else (),
            )
            for t in tasks:
                days = (now - (as_naive_utc(t.get("due_date")) or now)).days
                level = 3 if days >= 7 else 2 if days >= 3 else int(t.get("escalation_level") or 0)
                db.tasks.update_one(
                    {"_id": t["_id"]},
                    {"$set": {"last_followup_at": now, "escalation_level": max(level, int(t.get("escalation_level") or 0))},
                     "$inc": {"followup_count": 1}},
                )
            messaged += 1
        except Exception as e:  # one person's problem must not stop the others
            logger.error("Follow-up failed for %s: %s", who, e)
    return messaged


async def send_manager_rollups(db: Any, now: datetime | None = None) -> int:
    """One message a day to each manager about their direct reports' late, blocked and soon-due work (tasks and goals).

    This replaces the separate "your team member's task is due / overdue" message for every single item. The owner gets
    the company-wide digest instead (core/owner_alerts.py), so an owner who is also someone's manager is not sent both.
    Returns how many managers were messaged."""
    from .notification_service import create_and_deliver, get_user_email

    now = now or datetime.utcnow()
    team: dict[tuple[str, str], set[str]] = {}
    for m in db.org_chart_members.find({"manager_email": {"$exists": True, "$nin": [None, ""]}}):
        org_id, mgr, email = m.get("organization_id") or "", str(m.get("manager_email") or "").strip().lower(), str(m.get("email") or "").strip().lower()
        if org_id and mgr and email:
            team.setdefault((org_id, mgr), set()).add(email)

    owners: dict[str, str] = {}
    for org in db.organizations.find({}, {"owner_id": 1}):
        owners[str(org["_id"])] = (get_user_email(org.get("owner_id")) or "").strip().lower() if org.get("owner_id") else ""

    open_by_org: dict[str, list[dict[str, Any]]] = {}

    def open_items(org_id: str) -> list[dict[str, Any]]:
        if org_id not in open_by_org:
            open_by_org[org_id] = open_items_of(db, org_id)
        return open_by_org[org_id]

    sent = 0
    for (org_id, mgr), reports in team.items():
        if mgr == owners.get(org_id):
            continue  # the owner reads the company digest
        try:
            mine = [i for i in open_items(org_id) if _assignee(i) in reports]
            digest = group_for_digest(mine, now)
            digest["yours"] = []
            if digest_is_empty(digest):
                continue
            try:
                db.manager_digest_log.insert_one({"_id": f"{org_id}:{mgr}:{_day_key(now)}", "sent_at": now})
            except DuplicateKeyError:
                continue
            title, message = format_owner_digest(digest)
            await create_and_deliver(
                user_id=mgr,
                org_id=org_id,
                type="team_digest",
                title=title.replace("Your daily digest", "Your team today", 1),
                message=message,
                link="/dashboard/task",
                skip_channels=("push", "cliq"),  # a morning read, not a ping
            )
            sent += 1
        except Exception as e:
            logger.error("Team roll-up failed for %s: %s", mgr, e)
    return sent
