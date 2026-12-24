"""A task's deadline history: every time its due date moved, from what, to what, who moved it, and where.

Kept on the task itself (`due_date_history`, oldest first, newest 50 only) so it comes back with the task and needs
no extra query. Only the calendar day is compared, because Google Tasks keeps no time of day. Recording never
raises: losing a history line must not stop the deadline change itself.
"""
import logging
from datetime import datetime
from typing import Any

logger = logging.getLogger("yesboss.deadline_history")

MAX_ENTRIES = 50
SOURCES = ("yesboss", "google_tasks", "zoho_tasks")


def _day(value: Any) -> str | None:
    text = str(value or "").strip()[:10]
    return text or None


def change_entry(old_due: Any, new_due: Any, *, by_name: str = "", by_email: str = "", by_id: str = "",
                 source: str = "yesboss", now: datetime | None = None) -> dict[str, Any] | None:
    """One history line, or None when the day did not change (a new time on the same day is not a move)."""
    before, after = _day(old_due), _day(new_due)
    if before == after:
        return None
    return {
        "from": before,
        "to": after,
        "by_name": (by_name or "").strip() or None,
        "by_email": (by_email or "").strip().lower() or None,
        "by_id": (by_id or "").strip() or None,
        "source": source if source in SOURCES else "yesboss",
        "at": (now or datetime.utcnow()).replace(microsecond=0).isoformat(),
    }


def record_change(db: Any, task_id: Any, old_due: Any, new_due: Any, **who: Any) -> bool:
    """Add a line to the task's deadline history. Returns True when one was added."""
    try:
        entry = change_entry(old_due, new_due, **who)
        if entry is None or db is None:
            return False
        db.tasks.update_one(
            {"_id": task_id},
            {"$push": {"due_date_history": {"$each": [entry], "$slice": -MAX_ENTRIES}}},
        )
        return True
    except Exception as exc:
        logger.warning("Could not record a deadline change for task %s: %s", task_id, exc)
        return False
