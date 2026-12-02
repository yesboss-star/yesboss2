"""Getting tasks into people's own To-Do lists (Zoho To-Do, Google Tasks): retries that used to give up for good.

A task that could not be pushed is retried a few times and then marked "error" with "Max retry attempts reached". That
was permanent: the scheduler skips tasks at the cap, and the catch-up that runs when a person connects their account
hit the same cap and gave up at once. So a task could stay out of someone's To-Do forever, even after they connected.

`reopen_failed_syncs` puts such tasks back in the queue with a fresh count of attempts:
* when a person connects their account (their own open tasks), and
* once a day for open tasks whose assignee IS connected now (the usual reason for the first failures was temporary).
Finished tasks are left alone, so connecting does not fill someone's To-Do with old completed work.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any

logger = logging.getLogger("yesboss.provider_sync")

PROVIDERS = ("zoho", "google")
OPEN = {"$nin": ["completed", "approved"]}
SWEEP_EVERY_SECONDS = 24 * 3600
SWEEP_LIMIT = 100
_last_sweep: dict[str, float] = {}


def _fields(provider: str) -> tuple[str, str, str]:
    if provider not in PROVIDERS:
        raise ValueError(f"unknown provider {provider!r}")
    return f"{provider}_sync_status", f"{provider}_sync_attempts", f"{provider}_sync_error"


def reopen_failed_syncs(db, provider: str, email: str | None = None, task_ids: list[Any] | None = None) -> int:
    """Put failed or waiting tasks back in the queue (status pending, attempts 0). With `email`, only that person's
    open tasks; with `task_ids`, only those. Returns how many tasks were reopened."""
    status, attempts, error = _fields(provider)
    query: dict[str, Any] = {status: {"$in": ["pending", "error"]}, "status": OPEN}
    if email:
        mail = email.strip().lower()
        query["$or"] = [{"assignee_email": {"$regex": f"^{re.escape(mail)}$", "$options": "i"}}, {"assignee_id": mail}]
    if task_ids is not None:
        query["_id"] = {"$in": list(task_ids)}
    result = db.tasks.update_many(query, {"$set": {status: "pending", attempts: 0, error: ""}})
    return int(getattr(result, "modified_count", 0) or 0)


async def sweep_capped_tasks(db, provider: str, resolve_token, limit: int = SWEEP_LIMIT, force: bool = False) -> int:
    """Once a day: reopen open tasks that gave up at the retry cap but whose assignee has a working connection.

    `resolve_token(db, email, org_id)` is the provider's own lookup of a person's token. Returns how many were reopened."""
    now = time.monotonic()
    if not force and now - _last_sweep.get(provider, -SWEEP_EVERY_SECONDS) < SWEEP_EVERY_SECONDS:
        return 0
    _last_sweep[provider] = now
    status, attempts, _ = _fields(provider)
    capped = list(db.tasks.find({status: "error", attempts: {"$gte": 5}, "status": OPEN}).limit(limit))
    reopen: list[Any] = []
    for task in capped:
        emails = task.get("assignee_id") or []
        emails = [emails] if isinstance(emails, str) else list(emails)
        for email in emails:
            if "@" not in str(email):
                continue
            try:
                if await resolve_token(db, str(email), str(task.get("organization_id") or "")):
                    reopen.append(task["_id"])
                    break
            except Exception as e:  # one bad lookup must not stop the sweep
                logger.debug("token lookup failed for %s: %s", email, e.__class__.__name__)
    count = reopen_failed_syncs(db, provider, task_ids=reopen) if reopen else 0
    if count:
        logger.info("Reopened %s %s tasks that had hit the retry cap", count, provider)
    return count


def has_todo_connection(db, email: str) -> bool:
    """Whether this person has connected Zoho or Google. Without one, a task cannot reach their own To-Do list, so the
    message that tells them about the task also says how to connect."""
    mail = (email or "").strip().lower()
    if not mail:
        return False
    try:
        user = db.users.find_one({"email": {"$regex": f"^{re.escape(mail)}$", "$options": "i"}}) or {}
        ids = [i for i in (mail, user.get("uid")) if i]
        for collection in ("zoho_tokens", "google_tokens"):
            if db[collection].find_one({"$or": [{"user_id": {"$in": ids}}, {"email": {"$regex": f"^{re.escape(mail)}$", "$options": "i"}}]}):
                return True
    except Exception as e:
        logger.debug("connection check failed: %s", e.__class__.__name__)
        return True   # when in doubt say nothing, rather than telling a connected person to connect
    return False


def connect_hint(db, email: str) -> str:
    """The line added to the Cliq assignment message for a person with no connection (empty for everyone else)."""
    if has_todo_connection(db, email):
        return ""
    from .config import settings

    base = (getattr(settings, "FRONTEND_URL", "") or "").rstrip("/")
    return f"\n\nTo see this task in your own Zoho To-Do or Google Tasks, connect your account here: {base}/dashboard/profile?section=integrations"
