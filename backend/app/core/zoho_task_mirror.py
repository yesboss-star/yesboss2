"""Keep tasks imported from Zoho in step with Zoho: a moved due date, and a to-do that left the Zoho list.

Only tasks YesBoss imported from Zoho (`source: zoho_sync`) are touched. A task made in YesBoss keeps its own deadline
and is never removed because of what someone does with their Zoho copy.

A to-do that is no longer in Zoho's list is NOT proof it was deleted: asked for it by id, Zoho still returns it. So
nothing is destroyed. The task is moved to `zoho_removed_tasks`, and moved back if Zoho lists it again.
"""
import logging
from datetime import datetime, timedelta
from typing import Any

from ..utils.dates import normalize_due_date
from .deadline_history import record_change
from .zoho.mail_tasks import ZohoMailTasks

logger = logging.getLogger("yesboss.zoho_task_mirror")

MISSING_GRACE = timedelta(hours=1)  # one odd answer from Zoho must not take a task away
DONE = ("completed", "approved")


def _day(value: Any) -> str:
    return str(value or "")[:10]


def sync_due_date(db: Any, task: dict[str, Any], zoho_task: dict[str, Any], now: datetime | None = None) -> bool:
    """Apply a due date changed in Zoho. Returns True when the task's date moved.

    `zoho_due_date` remembers what Zoho last said, so only a change made IN Zoho is applied: a date moved in YesBoss
    is not overwritten by the old one still in Zoho."""
    if task.get("source") != "zoho_sync" or str(task.get("zoho_personal_task_id")) != str(zoho_task.get("id")):
        return False
    now = now or datetime.utcnow()
    theirs = normalize_due_date(ZohoMailTasks.parse_zoho_date(zoho_task.get("dueDate", ""))) or ""
    seen = task.get("zoho_due_date")
    if seen is not None:
        moved = _day(theirs) != _day(seen)
    else:
        # imported before the date was remembered: follow Zoho unless someone has moved the date in YesBoss
        moved = bool(theirs) and not task.get("due_date_history")
    moved = moved and _day(theirs) != _day(task.get("due_date"))

    updates: dict[str, Any] = {}
    if seen is None or _day(seen) != _day(theirs):
        updates["zoho_due_date"] = theirs
    if moved:
        updates["due_date"] = theirs or None
        updates["updated_at"] = now
        if not theirs or theirs > now.isoformat():  # a new deadline ahead gets its own reminders
            updates.update({
                "overdue_notified": False, "overdue_notified_at": None, "last_followup_at": None,
                "deadline_reminded_1day": False, "deadline_reminded_3day": False,
                "personal_reminded_due_soon": False, "personal_reminded_overdue": False,
                "owner_escalated": False, "owner_escalated_at": None, "escalation_level": 0,
            })
    if updates:
        db.tasks.update_one({"_id": task["_id"]}, {"$set": updates})
    if moved:
        record_change(db, task["_id"], task.get("due_date"), theirs, source="zoho_tasks")
    return moved


def restore_returned(db: Any, assignee: str, org_id: str, present: set[str]) -> int:
    """Put back tasks that Zoho lists again."""
    back = 0
    for doc in list(db.zoho_removed_tasks.find({"assignee_email": assignee, "organization_id": org_id})):
        if str(doc.get("zoho_personal_task_id")) not in present:
            continue
        doc.pop("removed_at", None)
        doc.pop("zoho_missing_since", None)
        db.tasks.replace_one({"_id": doc["_id"]}, doc, upsert=True)
        db.zoho_removed_tasks.delete_one({"_id": doc["_id"]})
        back += 1
    return back


def retire_missing(db: Any, assignee: str, org_id: str, present: set[str], now: datetime | None = None) -> list[dict]:
    """Move aside open imported tasks that have been gone from Zoho's list for MISSING_GRACE. Returns those moved.

    Call only with `present` taken from a COMPLETE read of the open and the completed list."""
    now = now or datetime.utcnow()
    mine = list(db.tasks.find({
        "source": "zoho_sync", "assignee_email": assignee, "organization_id": org_id, "status": {"$nin": list(DONE)},
    }))
    missing = [t for t in mine if str(t.get("zoho_personal_task_id")) not in present]
    missing_ids = {t["_id"] for t in missing}
    for task in mine:
        if task["_id"] not in missing_ids and task.get("zoho_missing_since"):
            db.tasks.update_one({"_id": task["_id"]}, {"$unset": {"zoho_missing_since": ""}})
    # Nothing of theirs listed at all looks like another Zoho account or a bad answer, not a clear-out.
    if len(missing) > 1 and len(missing) == len(mine):
        logger.warning("None of %s's %d Zoho tasks are listed; leaving them alone", assignee, len(mine))
        return []

    removed = []
    for task in missing:
        if len(task.get("assignee_id") or []) > 1:
            continue  # other people are still working on it
        since = task.get("zoho_missing_since")
        if not since:
            db.tasks.update_one({"_id": task["_id"]}, {"$set": {"zoho_missing_since": now}})
        elif now - since >= MISSING_GRACE:
            db.zoho_removed_tasks.replace_one({"_id": task["_id"]}, {**task, "removed_at": now}, upsert=True)
            db.tasks.delete_one({"_id": task["_id"]})
            removed.append(task)
    return removed


async def announce_removed(assignee: str, org_id: str, removed: list[dict]) -> None:
    """Say so in YesBoss only (no email, push or Cliq)."""
    if not removed:
        return
    from .notification_service import create_and_deliver

    names = ", ".join(f"'{t.get('title') or 'Untitled task'}'" for t in removed[:5])
    more = f" and {len(removed) - 5} more" if len(removed) > 5 else ""
    await create_and_deliver(
        user_id=assignee, org_id=org_id, type="task_deleted",
        title="Task removed (not in Zoho)" if len(removed) == 1 else f"{len(removed)} tasks removed (not in Zoho)",
        message=f"No longer in your Zoho list: {names}{more}",
        link="/dashboard/task", skip_channels=("email", "push", "cliq"),
    )
