"""Messages about a task: someone commented on it, someone changed its due date.

* A comment goes to the people on the task (the person who created it, the assignees and the reviewers it was shared
  with), never to the person who wrote it. In YesBoss it is a notification that opens the task; on the other channels
  (Cliq, push) the person has switched on, the first comment is sent at once, and further comments on the same task
  within a few minutes stay in-app only, so a back-and-forth does not turn into a stream of Cliq messages.
* A changed due date goes to the person who created the task, and only to them. If the date is changed twice within
  a minute (someone adjusting it), one message is sent with the date it ended up on.

Nothing here raises: a problem with a message must never break saving a comment or a task.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from bson import ObjectId

from .notification_service import create_and_deliver, get_user_email, resolve_uid

logger = logging.getLogger("yesboss.task_notifications")

COMMENT_QUIET = timedelta(minutes=3)   # a second comment on the same task in this time is in-app only
DUE_DEBOUNCE_SECONDS = 45              # wait this long, so a date adjusted twice is reported once
COMMENT_TYPE = "task_comment"
DUE_TYPE = "task_due_changed"

# task id -> the due date before the first change in the current waiting window
_pending_due: dict[str, str] = {}


def _email_of(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    if "@" in text:
        return text.lower()
    found = get_user_email(text)
    return found.strip().lower() if found else None


def _emails(value: Any) -> list[str]:
    items = value if isinstance(value, (list, tuple, set)) else [value]
    out = []
    for item in items:
        email = _email_of(item)
        if email and email not in out:
            out.append(email)
    return out


def creator_email(db, task: dict[str, Any]) -> str | None:
    """Who created the task. Older tasks do not say (about two thirds of them), so the organization's owner stands in."""
    email = _email_of(task.get("created_by"))
    if email:
        return email
    org_id = str(task.get("organization_id") or "")
    if ObjectId.is_valid(org_id):
        org = db.organizations.find_one({"_id": ObjectId(org_id)}) or {}
        return _email_of(org.get("owner_email")) or _email_of(org.get("owner_id"))
    return None


def people_on(db, task: dict[str, Any]) -> list[str]:
    """The creator, the assignees and the reviewers, each once."""
    people: list[str] = []
    for email in [creator_email(db, task), *_emails(task.get("assignee_id")), *_emails(task.get("assignee_email")),
                  *_emails(task.get("reviewers"))]:
        if email and email not in people:
            people.append(email)
    return people


def actor_of(db, user: Any) -> tuple[str, str, str]:
    """(email, id, display name) of the person who did something. Never fails; falls back to the email's first part."""
    email = str(getattr(user, "email", "") or "").strip().lower()
    uid = str(getattr(user, "id", "") or getattr(user, "uid", "") or "")
    name = next((str(v).strip() for v in (getattr(user, "full_name", None), getattr(user, "name", None),
                                          getattr(user, "display_name", None)) if v and str(v).strip()), "")
    if not name and email:
        for collection in ("users", "employees", "org_chart_members"):
            try:
                doc = db[collection].find_one({"email": email}) or {}
            except Exception:
                doc = {}
            name = str(doc.get("full_name") or doc.get("name") or "").strip()
            if name:
                break
    if not name:
        name = email.split("@")[0].replace(".", " ").replace("_", " ").title() if email else "Someone"
    return email, uid, name


def _clip(text: Any, limit: int) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= limit else t[: limit - 1].rstrip() + "…"


def _norm_date(value: Any) -> str:
    return str(value or "").strip()[:10]


def _when(value: str) -> str:
    if not value:
        return "no date"
    try:
        d = datetime.strptime(value, "%Y-%m-%d")
        return f"{d.day} {d.strftime('%b %Y')}"
    except ValueError:
        return value


def _task_link(task_id: str) -> str:
    return f"/dashboard/task?task={task_id}"


def _recent(db, email: str, task_id: str, kind: str, window: timedelta):
    since = datetime.now(UTC) - window
    return db.notifications.find_one(
        {"type": kind, "metadata.task_id": task_id, "user_id": {"$in": [email, resolve_uid(email)]}, "created_at": {"$gte": since}}
    )


async def notify_comment(db, task: dict[str, Any], text: str, user: Any, in_app_only: bool = False) -> int:
    """Tell the other people on the task about a new comment. Returns how many people were told.

    `in_app_only` is for a comment that came IN through Cliq: the people on the task see it in YesBoss, and no second
    Cliq / push message is sent about a conversation that already happened in Cliq."""
    try:
        task_id = str(task.get("_id") or "")
        org_id = str(task.get("organization_id") or "")
        actor_email, actor_id, actor_name = actor_of(db, user)
        recipients = [e for e in people_on(db, task) if e != actor_email]
        title = f"New comment on '{_clip(task.get('title'), 60)}'"
        message = f"{actor_name}: {_clip(text, 180)}"
        for email in recipients:
            # email is never used for comments; a second comment within the quiet window stays in-app only
            quiet = in_app_only or _recent(db, email, task_id, COMMENT_TYPE, COMMENT_QUIET)
            skip = {"email"} | ({"push", "cliq"} if quiet else set())
            await create_and_deliver(
                user_id=email, org_id=org_id, type=COMMENT_TYPE, title=title, message=message,
                link=_task_link(task_id), actor_id=actor_id, actor_name=actor_name,
                metadata={"task_id": task_id}, email=email, skip_channels=skip, cliq_link=True,
            )
        return len(recipients)
    except Exception as e:
        logger.warning("Comment notification failed: %s", e.__class__.__name__)
        return 0


COMMENT_MAX_CHARS = 2000


class _Author:
    """The person who wrote a Cliq reply, shaped like the signed-in user `notify_comment` expects."""

    def __init__(self, email: str, uid: str):
        self.email, self.id, self.uid = email, uid, uid


async def save_cliq_reply_as_comment(db, thread: dict[str, Any], text: str, cliq_msg_id: str = "") -> bool:
    """Keep what someone replied in Cliq about a task as a comment on that task, so it shows in YesBoss too.

    The reply is stored once (the same Cliq message id is never saved twice), marked `source: "cliq"`, and the other
    people on the task are told in YesBoss. Returns True when a comment was saved. Nothing here raises: a problem with
    the comment must never break the follow-up handling that called it."""
    try:
        body = str(text or "").strip()
        task_id = str(thread.get("task_id") or "")
        email = str(thread.get("assignee_email") or "").strip().lower()
        if not body or not task_id or not ObjectId.is_valid(task_id):
            return False
        if cliq_msg_id and db.task_comments.find_one({"task_id": task_id, "cliq_msg_id": cliq_msg_id}):
            return False
        task = db.tasks.find_one({"_id": ObjectId(task_id)})
        if not task:
            return False
        uid = resolve_uid(email) or email
        db.task_comments.insert_one({
            "task_id": task_id, "content": body[:COMMENT_MAX_CHARS], "user_id": uid, "user_email": email,
            "created_at": datetime.utcnow(), "source": "cliq", "cliq_msg_id": cliq_msg_id,
        })
        await notify_comment(db, task, body, _Author(email, uid), in_app_only=True)
        return True
    except Exception as e:
        logger.warning("Saving a Cliq reply as a comment failed: %s", e.__class__.__name__)
        return False


async def notify_due_date_changed(db, old_task: dict[str, Any], new_task: dict[str, Any], user: Any,
                                  wait: float | None = None) -> bool:
    """Tell the person who created the task that someone changed its due date. Returns True when a message was sent."""
    wait = DUE_DEBOUNCE_SECONDS if wait is None else wait
    task_id = str(new_task.get("_id") or old_task.get("_id") or "")
    old_date = _norm_date(old_task.get("due_date"))
    if not task_id or old_date == _norm_date(new_task.get("due_date")):
        return False
    if task_id in _pending_due:
        return False   # an earlier change is already waiting to be reported, and it will report the latest date
    _pending_due[task_id] = old_date
    try:
        if wait:
            await asyncio.sleep(wait)
        fresh = db.tasks.find_one({"_id": ObjectId(task_id)}) if ObjectId.is_valid(task_id) else None
        task = fresh or new_task
        new_date = _norm_date(task.get("due_date"))
        if new_date == old_date:
            return False   # it was put back to what it was
        actor_email, actor_id, actor_name = actor_of(db, user)
        creator = creator_email(db, task)
        if not creator or creator == actor_email:
            return False   # nobody to tell, or the creator changed it themselves
        await create_and_deliver(
            user_id=creator, org_id=str(task.get("organization_id") or ""), type=DUE_TYPE, title="Due date changed",
            message=f"{actor_name} changed the due date of the task you created, '{_clip(task.get('title'), 70)}': "
                    f"from {_when(old_date)} to {_when(new_date)}.",
            link=_task_link(task_id), actor_id=actor_id, actor_name=actor_name,
            metadata={"task_id": task_id, "from": old_date, "to": new_date}, email=creator, cliq_link=True,
        )
        return True
    except Exception as e:
        logger.warning("Due-date notification failed: %s", e.__class__.__name__)
        return False
    finally:
        _pending_due.pop(task_id, None)
