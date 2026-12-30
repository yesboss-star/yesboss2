import asyncio
import logging
import re
import threading
import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from ..core.deadline_history import record_change
from ..core.recipients import is_current_member
from ..utils.dates import google_due_change, normalize_due_date
from ..utils.dates import parse_meeting_dt as _parse_meeting_dt

logger = logging.getLogger("yesboss.scheduler")

CHECK_INTERVAL = 300  # 5 min base — Zoho syncs use this; other jobs use counters

_scheduler_thread: threading.Thread | None = None
_scheduler_stop = threading.Event()

# Every uvicorn worker starts its own scheduler thread. A Mongo lease makes sure only one
# of them runs the jobs, otherwise every email / notification / Zoho + Google import and
# Cliq DM is sent once per worker.
_SCHEDULER_ID = uuid.uuid4().hex
LEADER_LEASE_SECONDS = CHECK_INTERVAL * 3
# The lease document's _id. Every process that shares this Mongo database competes for the SAME lease, so a stale
# copy of the backend running older code (an old laptop, a forgotten container) can win it and run the old jobs while
# the real deployment sits idle. Bumping this key moves the real deployment to a fresh lease; the old key can then be
# parked (owner "retired", expiry years ahead) so old code can no longer become leader.
SCHEDULER_LEASE_KEY = "scheduler-v2"
LEGACY_SCHEDULER_LEASE_KEY = "scheduler"


def acquire_scheduler_lease(db, now: datetime | None = None) -> bool:
    """Take or renew the scheduler leadership lease. True if this process is the leader."""
    from pymongo.errors import DuplicateKeyError

    now = now or datetime.utcnow()
    try:
        db.scheduler_locks.find_one_and_update(
            {"_id": SCHEDULER_LEASE_KEY, "$or": [{"owner": _SCHEDULER_ID}, {"expires_at": {"$lt": now}}]},
            {"$set": {"owner": _SCHEDULER_ID, "renewed_at": now,
                      "expires_at": now + timedelta(seconds=LEADER_LEASE_SECONDS)}},
            upsert=True,
        )
        return True
    except DuplicateKeyError:
        return False  # another worker holds an unexpired lease
    except Exception as e:
        logger.warning("Scheduler lease check failed (skipping this cycle): %s", e)
        return False


def _days_overdue(due_date):
    """Parse a due_date string safely; returns days overdue or None."""
    if not due_date:
        return 0
    try:
        due = datetime.fromisoformat(str(due_date).strip().replace("Z", "+00:00"))
        if due.tzinfo is not None:
            due = due.astimezone(UTC).replace(tzinfo=None)
        return (datetime.utcnow() - due).days
    except Exception:
        return None


def _first_assignee(task) -> str:
    """Return a single assignee identifier (email preferred, else first uid)."""
    email = task.get("assignee_email")
    if email:
        return email
    aids = task.get("assignee_id")
    if isinstance(aids, str) and aids:
        return aids
    if isinstance(aids, list) and aids:
        first = aids[0]
        return first if isinstance(first, str) else str(first)
    return ""


def start_scheduler() -> threading.Thread:
    """Run the scheduler on its own daemon thread + event loop.

    The scheduler does synchronous pymongo / network work (list(db.*.find(...)),
    SMTP sends, etc.). Running it on the uvicorn event loop would block HTTP
    handling for the duration of every cycle (including the heavy first one at
    startup), causing browser requests to hang and fail. A dedicated thread keeps
    the API responsive.
    """
    global _scheduler_thread
    if _scheduler_thread is not None and _scheduler_thread.is_alive():
        return _scheduler_thread

    def _run() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(scheduler_loop())
        except Exception:
            logger.exception("Scheduler loop crashed")
        finally:
            try:
                for task in asyncio.all_tasks(loop):
                    task.cancel()
            finally:
                loop.close()

    _scheduler_thread = threading.Thread(
        target=_run, daemon=True, name="yesboss-scheduler"
    )
    _scheduler_thread.start()
    return _scheduler_thread


def stop_scheduler() -> None:
    _scheduler_stop.set()


async def find_manager_email(db, assignee_id: str) -> str | None:
    member = db.org_chart_members.find_one({"email": assignee_id.lower()})
    if member:
        mgr_email = member.get("manager_email")
        if mgr_email:
            return mgr_email.strip().lower()
    return None


async def get_direct_report_emails(db, manager_email: str) -> list[str]:
    members = db.org_chart_members.find({"manager_email": {"$regex": manager_email, "$options": "i"}})
    return [m["email"] for m in members]


async def get_org_owner_info(db, org_id: str) -> tuple[str | None, str | None]:
    from bson import ObjectId
    org = None
    try:
        org = db.organizations.find_one({"_id": ObjectId(org_id)})
    except Exception:
        org = db.organizations.find_one({"owner_id": org_id})
    if not org:
        return None, None
    owner_id = org.get("owner_id")
    if not owner_id:
        return None, None
    from ..core.notification_service import get_user_email
    email = get_user_email(owner_id)
    return owner_id, email


async def check_mom_reminders(db, now: datetime | None = None):
    """Ask the person who booked a meeting for its minutes after it ends, then once more; see core/mom_followup.py."""
    try:
        from ..core import mom_followup as mf
        from ..core.notification_service import create_and_deliver

        now_utc = mf.naive_utc(now) if now else datetime.utcnow()

        # end_dt is stored as a string in several formats, so it can't be range-queried in Mongo; mf.decide
        # filters in Python. MoM has its own flags so a pre-meeting reminder doesn't suppress it.
        candidates = list(db.meetings.find({
            "mom_uploaded": {"$ne": True},
            "mom_not_needed": {"$ne": True},
            "mom_followup_sent": {"$ne": True},
            "status": {"$nin": list(mf.CANCELLED)},
            "end_dt": {"$exists": True, "$ne": None},
        }))

        for mt in candidates:
            action = mf.decide(mt, now_utc)
            if action == "wait":
                continue
            if action == "retire":
                # stop looking at this meeting every tick
                db.meetings.update_one({"_id": mt["_id"]}, {"$set": {"mom_reminder_sent": True, "mom_followup_sent": True}})
                continue

            first = action == "remind"
            flag = "mom_reminder_sent" if first else "mom_followup_sent"
            # claim it first, so two workers (or two ticks) cannot both send
            claimed = db.meetings.update_one(
                {"_id": mt["_id"], flag: {"$ne": True}},
                {"$set": {flag: True, ("mom_reminder_at" if first else "mom_followup_at"): now_utc, "updated_at": now_utc}},
            )
            if not claimed.matched_count:
                continue
            who = mf.organiser_of(db, mt)
            if not who:
                continue

            title = mt.get("title") or "Untitled meeting"
            ended = mf.when_text(mf.naive_utc(mt.get("end_dt")) or now_utc)
            if first:
                heading = f"Upload the minutes for {title}"
                text = (f"'{title}' ended on {ended}. Upload the minutes (paste them or attach the file) and I'll turn the "
                        "action items into tasks. Open the Meetings card and press Upload meeting.")
            else:
                heading = f"Still no minutes for {title}"
                text = (f"'{title}' ({ended}) has no minutes yet. Upload them, or open the meeting and choose "
                        "\"No minutes needed\" and I'll stop asking.")
            await create_and_deliver(
                user_id=who, org_id=mt.get("organization_id", ""),
                type="mom_reminder",
                title=heading,
                message=text,
                link="/dashboard",
                metadata={"meeting_id": str(mt["_id"]), "follow_up": not first},
                cliq_link=True,   # Cliq has no buttons, so the link goes in the text
            )
            logger.info("MoM %s sent for meeting '%s'", "reminder" if first else "follow-up", title)
    except Exception as e:
        logger.warning("MoM reminder check failed: %s", e)


async def check_meeting_reminders():
    try:
        from ..core.database import get_database
        from ..core.notification_service import create_and_deliver

        db = get_database()
        if db is None:
            return

        now = datetime.now(UTC)
        upcoming = list(db.meetings.find({
            "status": {"$ne": "cancelled"},
            "reminder_sent": {"$ne": True},
            "start_dt": {"$ne": None, "$exists": True},
        }))

        sent = 0
        for mt in upcoming:
            try:
                start_utc = _parse_meeting_dt(mt.get("start_dt"))
                if start_utc is None:
                    continue
                remind_before = int(mt.get("remind_before_minutes", 30) or 30)
                remind_at = start_utc - timedelta(minutes=remind_before)
                if now >= start_utc + timedelta(minutes=10):
                    # Window passed without a reminder; stop re-scanning this meeting.
                    db.meetings.update_one({"_id": mt["_id"]}, {"$set": {"reminder_sent": True}})
                    continue
                if remind_at <= now:
                    for att in mt.get("attendees") or []:
                        await create_and_deliver(
                            user_id=att,
                            org_id=mt.get("organization_id", ""),
                            type="meeting_reminder",
                            title=f"Reminder: {mt.get('title', 'Meeting')}",
                            message=f"Your meeting '{mt.get('title', 'Meeting')}' starts in {remind_before} minutes.",
                            link="/dashboard",
                            metadata={"meeting_id": str(mt.get("_id", ""))},
                        )
                        sent += 1
                    db.meetings.update_one(
                        {"_id": mt["_id"]},
                        {"$set": {"reminder_sent": True, "updated_at": now.replace(tzinfo=None)}},
                    )
            except Exception as e:
                logger.warning("Meeting reminder failed for %s: %s", mt.get("_id"), e)
                continue
        if sent:
            logger.info(f"Meeting reminders sent to {sent} recipients")
    except Exception as e:
        logger.warning(f"Meeting reminder check failed: {e}")


async def interrupt_owner(db, item, subject: str, lead: str, now_dt, kind: str = "tasks") -> bool:
    """Tell the owner now about one task or goal. False when there is no owner or today's interrupts are used up
    (the item is in the morning digest and tries again tomorrow)."""
    from ..core.notification_service import create_and_deliver
    from ..core.owner_alerts import take_interrupt_slot

    if item.get("source") == "daily_checkin":      # belt and braces: never interrupt the owner about their own check-in list
        return False
    if item.get("personal") is True:               # nor about what an employee keeps to themselves ("only for me")
        return False
    org_id = item.get("organization_id", "")
    assigned_to = _first_assignee(item)
    if assigned_to and (item.get("assignee_email") or item.get("assignee_id")) and not is_current_member(db, org_id, assigned_to):
        return False   # that person has been removed
    owner_id, owner_email = await get_org_owner_info(db, org_id)
    if not owner_id or not take_interrupt_slot(db, org_id, owner_id, now_dt):
        return False
    title = item.get("title", "Unknown")
    assignee = _first_assignee(item) or "Unassigned"
    if not item.get("assignee_email") and not item.get("assignee_id"):
        assignee = "Unassigned"
    link = f"/{kind}/{item.get('_id')}"
    text = f"{lead} '{title}' ({assignee}) needs your attention."
    await create_and_deliver(
        user_id=owner_id,
        org_id=org_id,
        type="escalation_owner",
        title=subject,
        message=text,
        link=link,
        email=owner_email,
        skip_channels=("email",),  # no email for these: the morning digest is the owner's one mail
    )
    return True


# kind: (title, message, title for several tasks, wording of the Cliq webhook reminder)
_DEADLINE_WORDING = {
    "due_soon": ("Task Due Tomorrow", "Task '{}' is due tomorrow", "{} tasks are due tomorrow", "upcoming"),
    "due_3_days": ("Task Due in 3 Days", "Task '{}' is due in 3 days", "{} tasks are due in 3 days", "upcoming"),
    "overdue": ("Task Overdue", "Task '{}' is overdue!", "{} tasks are overdue", "overdue"),
}
REMINDER_ROW_LIMIT = 6  # tasks named in one message; the rest are counted


async def _send_deadline_reminders(db, tasks: list[dict], kind: str, flags: dict, skip_for) -> None:
    """One reminder per person: a single task is named as before, several are rolled into one message, so a bulk
    import of old to-dos cannot send a reminder for each. Each task is marked with `flags` once it is covered."""
    from ..core.notification_service import create_and_deliver
    from ..core.zoho.taz import send_reminder, send_task_reminder

    title, single, several, taz_kind = _DEADLINE_WORDING[kind]
    by_person: dict[tuple[str, str], list[dict]] = {}
    for task in tasks:
        assignee = _first_assignee(task)
        if assignee and is_current_member(db, task.get("organization_id", ""), assignee):
            by_person.setdefault((task.get("organization_id", ""), assignee), []).append(task)

    for (org_id, assignee), mine in by_person.items():
        if len(mine) == 1:
            task = mine[0]
            heading = title
            message = single.format(task.get("title"))
            link = f"/tasks/{task.get('_id')}"
            metadata = {"task_id": str(task.get("_id", "")), "due_date": str(task.get("due_date", ""))}
        else:
            heading = several.format(len(mine))
            lines = [f"• {t.get('title') or 'Untitled task'}" for t in mine[:REMINDER_ROW_LIMIT]]
            if len(mine) > REMINDER_ROW_LIMIT:
                lines.append(f"… and {len(mine) - REMINDER_ROW_LIMIT} more")
            message = "\n".join(lines)
            link = "/dashboard/task"
            metadata = {"task_ids": [str(t.get("_id", "")) for t in mine]}
        # skip the bot only if the assigner's own account reminds about every one of these
        skip = ("cliq",) if all(skip_for(t) for t in mine) else ()
        await create_and_deliver(
            user_id=assignee, org_id=org_id, type="task_deadline", title=heading, message=message,
            link=link, metadata=metadata, skip_channels=skip,
        )
        if len(mine) == 1:
            asyncio.create_task(send_task_reminder(
                task_title=mine[0].get("title", ""), due_date=str(mine[0].get("due_date", ""))[:10],
                assignee_email=assignee, task_id=str(mine[0].get("_id", "")), reminder_type=taz_kind,
            ))
        else:
            asyncio.create_task(send_reminder(message, title=heading, assignee_email=assignee))
        for task in mine:
            db.tasks.update_one({"_id": task["_id"]}, {"$set": dict(flags)})


async def check_deadline_reminders():
    try:
        from ..agents.task_interaction_agent import personal_reminders_cover
        from ..core.database import get_database

        db = get_database()
        if db is None:
            return

        def _no_bot_dm(task) -> tuple:
            # when the assigner's own account sends the Cliq reminder (check_personal_reminders), the bot must not repeat it
            return ("cliq",) if personal_reminders_cover(db, task) else ()

        now_dt = datetime.utcnow()
        now = now_dt.replace(microsecond=0).isoformat()
        tomorrow = (now_dt + timedelta(days=1)).replace(microsecond=0).isoformat()
        in_3_days = (now_dt + timedelta(days=3)).replace(microsecond=0).isoformat()

        tasks_due_soon = list(db.tasks.find({
            "due_date": {"$gte": now, "$lte": tomorrow},
            "status": {"$nin": ["completed", "approved"]},
            "deadline_reminded_1day": {"$ne": True},
        }))

        await _send_deadline_reminders(
            db, tasks_due_soon, "due_soon", {"deadline_reminded_1day": True}, _no_bot_dm)

        tasks_due_3 = list(db.tasks.find({
            "due_date": {"$gte": tomorrow, "$lte": in_3_days},
            "status": {"$nin": ["completed", "approved"]},
            "deadline_reminded_3day": {"$ne": True},
        }))

        await _send_deadline_reminders(
            db, tasks_due_3, "due_3_days", {"deadline_reminded_3day": True}, _no_bot_dm)

        tasks_overdue = list(db.tasks.find({
            "due_date": {"$gt": "", "$lt": now},
            "status": {"$nin": ["completed", "approved"]},
            "overdue_notified": {"$ne": True},
        }))

        await _send_deadline_reminders(
            db, tasks_overdue, "overdue", {"overdue_notified": True, "overdue_notified_at": now_dt}, _no_bot_dm)

        # The owner is interrupted only for what needs them (core/owner_alerts.py): a high or critical task a day or more
        # overdue, or one blocked for a day, and at most a few a day. Everything else waits in the morning digest.
        # The assignee still gets the repeat overdue nudges below, and the owner is not copied on them.
        from ..core.owner_alerts import as_naive_utc, is_high_priority

        days_1_ago = (now_dt - timedelta(days=1)).replace(microsecond=0).isoformat()

        high_overdue = list(db.tasks.find({
            "due_date": {"$gt": "", "$lt": days_1_ago},
            "status": {"$nin": ["completed", "approved"]},
            "owner_escalated": {"$ne": True},
            "source": {"$ne": "daily_checkin"},     # the owner's own check-in list never interrupts the owner
            "personal": {"$ne": True},              # nor does what an employee keeps to themselves ("only for me")
        }))
        for task in high_overdue:
            if not is_high_priority(task) or not task.get("organization_id"):
                continue
            days_overdue = _days_overdue(task.get("due_date"))
            if days_overdue is None or days_overdue < 1:
                continue
            if await interrupt_owner(db, task, "High-priority task overdue", f"Overdue by {days_overdue}d:", now_dt):
                db.tasks.update_one(
                    {"_id": task["_id"]},
                    {"$set": {"owner_escalated": True, "owner_escalated_at": now_dt}},
                )

        blocked_high = list(db.tasks.find({
            "status": {"$in": ["blocked", "at_risk"]},
            "owner_blocked_alerted": {"$ne": True},
            "source": {"$ne": "daily_checkin"},
            "personal": {"$ne": True},
        }))
        for task in blocked_high:
            if not is_high_priority(task) or not task.get("organization_id"):
                continue
            since = as_naive_utc(task.get("updated_at")) or as_naive_utc(task.get("created_at"))
            if since is None or since > now_dt - timedelta(days=1):
                continue
            if await interrupt_owner(db, task, "High-priority task is blocked", "Blocked for over a day:", now_dt):
                db.tasks.update_one({"_id": task["_id"]}, {"$set": {"owner_blocked_alerted": True}})

        # Repeat follow-ups to the assignee are one roll-up a day per person, at 10:00 (core/followups.py).

        await check_mom_reminders(db)
        logger.info(f"Deadline check done: {len(tasks_due_soon)} due tomorrow, {len(tasks_due_3)} due in 3 days, {len(tasks_overdue)} overdue")
    except Exception as e:
        logger.error(f"Deadline check failed: {e}")


async def check_goal_deadlines(db):
    try:
        from ..core.notification_service import create_and_deliver
        from ..core.zoho.taz import send_task_reminder as taz_remind

        now_dt = datetime.utcnow()
        now = now_dt.replace(microsecond=0).isoformat()
        tomorrow = (now_dt + timedelta(days=1)).replace(microsecond=0).isoformat()
        in_3_days = (now_dt + timedelta(days=3)).replace(microsecond=0).isoformat()
        days_3_ago = (now_dt - timedelta(days=3)).replace(microsecond=0).isoformat()
        days_7_ago = (now_dt - timedelta(days=7)).replace(microsecond=0).isoformat()

        def _first_assignee(g):
            aids = g.get("assignee_id") or []
            return aids[0] if aids else (g.get("assignee_email") or None)

        goals_due_soon = list(db.goals.find({
            "due_date": {"$gte": now, "$lte": tomorrow},
            "status": {"$ne": "completed"},
            "goal_deadline_reminded_1day": {"$ne": True},
        }))

        for g in goals_due_soon:
            aid = _first_assignee(g)
            if not aid or not is_current_member(db, g.get("organization_id", ""), aid):
                continue
            await create_and_deliver(
                user_id=aid,
                org_id=g.get("organization_id", ""),
                type="goal_deadline",
                title="Goal Due Tomorrow",
                message=f"Goal '{g.get('title')}' is due tomorrow",
                link=f"/goals/{g.get('_id')}",
                metadata={"goal_id": str(g.get("_id", "")), "due_date": str(g.get("due_date", ""))},
            )
            asyncio.create_task(taz_remind(
                task_title=g.get("title", ""), due_date=str(g.get("due_date", ""))[:10],
                assignee_email=aid, task_id=str(g.get("_id", "")), reminder_type="upcoming",
            ))
            db.goals.update_one(
                {"_id": g["_id"]},
                {"$set": {"goal_deadline_reminded_1day": True}},
            )

        goals_due_3 = list(db.goals.find({
            "due_date": {"$gte": tomorrow, "$lte": in_3_days},
            "status": {"$ne": "completed"},
            "goal_deadline_reminded_3day": {"$ne": True},
        }))

        for g in goals_due_3:
            aid = _first_assignee(g)
            if not aid or not is_current_member(db, g.get("organization_id", ""), aid):
                continue
            await create_and_deliver(
                user_id=aid,
                org_id=g.get("organization_id", ""),
                type="goal_deadline",
                title="Goal Due in 3 Days",
                message=f"Goal '{g.get('title')}' is due in 3 days",
                link=f"/goals/{g.get('_id')}",
                metadata={"goal_id": str(g.get("_id", "")), "due_date": str(g.get("due_date", ""))},
            )
            asyncio.create_task(taz_remind(
                task_title=g.get("title", ""), due_date=str(g.get("due_date", ""))[:10],
                assignee_email=aid, task_id=str(g.get("_id", "")), reminder_type="upcoming",
            ))
            db.goals.update_one(
                {"_id": g["_id"]},
                {"$set": {"goal_deadline_reminded_3day": True}},
            )

        goals_overdue = list(db.goals.find({
            "due_date": {"$gt": "", "$lt": now},
            "status": {"$ne": "completed"},
            "goal_overdue_notified": {"$ne": True},
        }))

        for g in goals_overdue:
            aid = _first_assignee(g)
            if not aid or not is_current_member(db, g.get("organization_id", ""), aid):
                continue
            await create_and_deliver(
                user_id=aid,
                org_id=g.get("organization_id", ""),
                type="goal_deadline",
                title="Goal Overdue",
                message=f"Goal '{g.get('title')}' is overdue!",
                link=f"/goals/{g.get('_id')}",
                metadata={"goal_id": str(g.get("_id", "")), "due_date": str(g.get("due_date", ""))},
            )
            asyncio.create_task(taz_remind(
                task_title=g.get("title", ""), due_date=str(g.get("due_date", ""))[:10],
                assignee_email=aid, task_id=str(g.get("_id", "")), reminder_type="overdue",
            ))
            db.goals.update_one(
                {"_id": g["_id"]},
                {"$set": {"goal_overdue_notified": True}},
            )

        # The owner hears about a goal now only if it is high or critical and a day or more overdue (the same rule and
        # daily limit as tasks, core/owner_alerts.py). Every other late goal is in the owner's morning digest.
        from ..core.owner_alerts import is_high_priority

        days_1_ago = (now_dt - timedelta(days=1)).replace(microsecond=0).isoformat()
        for g in db.goals.find({
            "due_date": {"$gt": "", "$lt": days_1_ago},
            "status": {"$ne": "completed"},
            "goal_owner_escalated": {"$ne": True},
            "personal": {"$ne": True},
        }):
            if not is_high_priority(g) or not g.get("organization_id"):
                continue
            days = _days_overdue(g.get("due_date"))
            if days is None or days < 1:
                continue
            if await interrupt_owner(db, g, "High-priority goal overdue", f"Overdue by {days}d:", now_dt, kind="goals"):
                db.goals.update_one({"_id": g["_id"]}, {"$set": {"goal_owner_escalated": True, "goal_owner_escalated_at": now_dt}})

        # Repeat nudges to the assignee at 3 and 7 days overdue. Nothing goes to the owner from here.
        goals_3d_overdue = list(db.goals.find({
            "due_date": {"$gt": "", "$lt": days_3_ago},
            "status": {"$ne": "completed"},
            "goal_escalation_level": {"$lt": 2},
        }))
        for g in goals_3d_overdue:
            aid = _first_assignee(g)
            if not aid or not g.get("organization_id"):
                continue
            asyncio.create_task(taz_remind(
                task_title=g.get("title", ""), due_date=str(g.get("due_date", ""))[:10],
                assignee_email=aid, task_id=str(g.get("_id", "")), reminder_type="overdue",
            ))
            db.goals.update_one({"_id": g["_id"]}, {"$set": {"goal_escalation_level": 2}})

        goals_7d_overdue = list(db.goals.find({
            "due_date": {"$gt": "", "$lt": days_7_ago},
            "status": {"$ne": "completed"},
            "goal_escalation_level": {"$lt": 3},
        }))
        for g in goals_7d_overdue:
            if not g.get("organization_id"):
                continue
            asyncio.create_task(taz_remind(
                task_title=g.get("title", ""), due_date=str(g.get("due_date", ""))[:10],
                assignee_email=_first_assignee(g) or "",
                task_id=str(g.get("_id", "")), reminder_type="overdue",
            ))
            db.goals.update_one({"_id": g["_id"]}, {"$set": {"goal_escalation_level": 3}})

        if goals_due_soon or goals_due_3 or goals_overdue or goals_3d_overdue or goals_7d_overdue:
            logger.info(f"Goal deadline check: {len(goals_due_soon)} due tomorrow, {len(goals_due_3)} due in 3d, {len(goals_overdue)} overdue, {len(goals_3d_overdue)} at 3d nudge, {len(goals_7d_overdue)} at 7d nudge")
    except Exception as e:
        logger.error(f"Goal deadline check failed: {e}")


async def send_followup_job():
    """Once a day, 10:00 India time: one follow-up per person with late work, and one team roll-up per manager."""
    try:
        from ..core.database import get_database
        from ..core.followups import send_manager_rollups, send_overdue_followups

        db = get_database()
        if db is None:
            return
        sent = await send_overdue_followups(db)
        logger.info("Overdue follow-ups sent to %s people", sent)
        teams = await send_manager_rollups(db)
        logger.info("Team roll-ups sent to %s managers", teams)
    except Exception as e:
        logger.error("Follow-up job failed: %s", e)


async def send_owner_digest_job():
    """The owner's one morning read of everything that is late, blocked, due soon or waiting on them."""
    try:
        from ..core.database import get_database
        from ..core.owner_alerts import send_owner_digests

        db = get_database()
        if db is None:
            return
        sent = await send_owner_digests(db)
        logger.info("Owner digests sent: %s", sent)
    except Exception as e:
        logger.error("Owner digest job failed: %s", e)


async def send_digests():
    try:
        from ..core.database import get_database
        from ..core.notification_service import send_digest

        db = get_database()
        if db is None:
            return

        prefs = list(db["notification_preferences"].find({
            "digest.enabled": True,
            "digest.frequency": "daily",
        }))

        for pref in prefs:
            user_id = pref.get("user_id", "")
            org_id = pref.get("organization_id", "")
            if user_id and org_id:
                await send_digest(user_id, org_id, "daily")

        logger.info(f"Daily digests sent to {len(prefs)} users")
    except Exception as e:
        logger.error(f"Digest send failed: {e}")


async def send_morning_journal_prompts():
    try:
        from ..core.database import get_database
        from ..core.notification_service import create_and_deliver

        db = get_database()
        if db is None:
            return

        today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        users = list(db.users.find({"organization_id": {"$ne": None}}))
        sent = 0
        for user in users:
            uid = user.get("uid")
            org_id = user.get("organization_id")
            if not uid or not org_id:
                continue
            existing = db.journal_entries.find_one({
                "user_id": uid,
                "type": "journal",
                "created_at": {"$gte": today_start},
            })
            if existing:
                continue
            try:
                await create_and_deliver(
                    user_id=uid,
                    org_id=org_id,
                    type="journal_prompt",
                    title="Good morning!",
                    message="Start your day with a quick journal entry. Capture your thoughts, ideas, or reflections.",
                    link="/dashboard/journal",
                )
                sent += 1
            except Exception:
                pass

        if sent:
            logger.info(f"Morning journal prompts sent to {sent} users")
    except Exception as e:
        logger.error(f"Morning journal prompt send failed: {e}")


async def _send_cliq_weekly_digests(db, org_id: str, reports: list[dict]) -> None:
    """Opt-in per-assignee weekly Cliq summary (never breaks the report run)."""
    try:
        from ..core.zoho.cliq import ZohoCliq, _cliq_allowed

        cliq = ZohoCliq(db)
    except Exception:
        return
    for report in reports or []:
        email = str(report.get("employee_email") or "")
        if not email or not _cliq_allowed(email):
            continue
        try:
            user = (
                db.users.find_one({"email": email.lower()})
                or db.users.find_one({"email": email})
                or {}
            )
            uid = user.get("uid") or user.get("user_id") or email
            prefs = db["notification_preferences"].find_one({
                "user_id": uid,
                "organization_id": org_id,
            }) or {}
            if not bool((prefs.get("cliq") or {}).get("weekly_digest")):
                continue
            eng = report.get("cliq_engagement") or {}
            text = (
                "*Weekly Cliq summary*\n"
                f"Threads: {eng.get('threads', 0)} · Replies: {eng.get('replies', 0)}\n"
                f"Avg response: {eng.get('avg_response_hours', 0)}h · Nudges: {eng.get('nudges', 0)}\n"
                f"{(report.get('ai_feedback') or '')[:240]}"
            )
            await cliq.send_dm(email, text, org_id=org_id)
        except Exception as e:
            logger.debug("weekly Cliq digest failed for %s: %s", email, e)


async def send_auto_reports():
    try:
        from ..core.database import get_database
        from ..core.notification_service import create_and_deliver
        from ..core.report_generator import (
            generate_cliq_rollup,
            generate_employee_report,
            generate_weekly_dept_pdf,
        )

        db = get_database()
        if db is None:
            return

        now = datetime.now(ZoneInfo("Asia/Kolkata"))
        is_monday = now.weekday() == 0
        hour = now.hour

        if not is_monday:
            return
        if hour != 9:
            return

        orgs = list(db.organizations.find({}))
        for org in orgs:
            org_id = str(org["_id"])
            org_name = org.get("name") or "Your Org"

            try:
                # Determine recipient: owner first, fallback to root org chart member
                _, recipient_email = await get_org_owner_info(db, org_id)
                if not recipient_email:
                    root = db.org_chart_members.find_one(
                        {"organization_id": org_id, "manager_email": {"$in": [None, ""]}}
                    )
                    if root:
                        recipient_email = root.get("email")
                if not recipient_email:
                    logger.warning(f"No owner or root user found for org {org_id}, skipping reports")
                    continue

                members = list(db.org_chart_members.find({"organization_id": org_id}))
                reports = []
                for m in members:
                    emp_email = m.get("email", "")
                    if not emp_email:
                        continue
                    try:
                        reports.append(await generate_employee_report(db, org_id, emp_email, "weekly"))
                    except Exception as e:
                        logger.warning(f"Failed to generate report for {emp_email}: {e}")

                if not reports:
                    continue

                from ..core.performance_watch import performance_watch, summary_line
                from ..core.weekly_pulse import build_pulse, save_values
                from ..core.weekly_pulse import summary_line as pulse_line

                watch = performance_watch(db, org_id)
                pulse = build_pulse(db, org_id, watch=watch)
                save_values(db, org_id, datetime.utcnow(), pulse)    # so next Monday can show how each number moved
                pdf_bytes = generate_weekly_dept_pdf(reports, org_name, watch, pulse)
                rollup = generate_cliq_rollup(db, org_id, reports)

                await create_and_deliver(
                    user_id=recipient_email,
                    org_id=org_id,
                    type="report_weekly",
                    title="Weekly Performance Report",
                    message=(
                        f"{pulse_line(pulse)} {summary_line(watch)} "
                        f"{len(reports)} employee report(s) attached, grouped department-wise. "
                        f"Cliq: {rollup['at_risk_count']} at-risk thread(s), "
                        f"{len(rollup['escalations'])} escalation(s)."
                    ),
                    link="/dashboard/reports",
                    email=recipient_email,
                    attachments=[("Weekly-Performance-Report.pdf", pdf_bytes, "application/pdf")],
                    metadata={
                        "pulse": {"tiles": pulse.get("tiles"), "needs_you": pulse.get("needs_you")},
                        "needs_attention": [
                            {"name": n["name"], "email": n["email"], "reasons": n["reasons"], "actions": n["actions"]}
                            for n in watch.get("needs_attention", [])
                        ],
                        "cliq_rollup": rollup,
                        "cliq_engagement": {
                            r.get("employee_email", ""): r.get("cliq_engagement")
                            for r in reports
                        },
                    },
                )
                await _send_cliq_weekly_digests(db, org_id, reports)
                logger.info(f"Weekly report PDF sent to {recipient_email} for org {org_id} ({len(reports)} employees)")
            except Exception as e:
                logger.error(f"Auto-report failed for org {org_id}: {e}")
    except Exception as e:
        logger.error(f"Auto-report send failed: {e}")


def organization_of_user(db, user_id: str) -> str:
    """The organisation a person belongs to, as owner, co-owner or member of the org chart; "" when there is none.

    A Zoho connection carries an org_id only for the owner, so an employee's imported tasks must be placed by looking
    the person up: a task with no organisation is on nobody's Task page."""
    user = db.users.find_one({"uid": user_id}) or {}
    email = (user.get("email") or "").strip()
    ids = [i for i in (user_id, email) if i]
    org = db.organizations.find_one({"$or": [{"owner_id": {"$in": ids}}, {"co_owners": {"$in": ids}}]})
    if org:
        return str(org["_id"])
    if not email:
        return ""
    member = db.org_chart_members.find_one({"email": {"$regex": f"^{re.escape(email)}$", "$options": "i"}})
    return str((member or {}).get("organization_id") or "")


def assignee_of_user(db, user_id: str) -> str:
    """How a task names its assignee: the e-mail address. The Task list matches people by it; an account id stored
    there matches nothing."""
    user = db.users.find_one({"uid": user_id}) or {}
    return (user.get("email") or "").strip().lower() or user_id


async def announce_zoho_imports(user_id: str, org_id: str, imported: list[dict]) -> None:
    """One notification per person per sync. A first sync brings in every open to-do, and one e-mail each floods
    the inbox with the person's own tasks."""
    if not imported:
        return
    from ..core.notification_service import create_and_deliver

    if len(imported) == 1:
        title = "New Task from Zoho Sync"
        message = f"Task '{imported[0]['title']}' synced from your Zoho Mail"
        link = f"/tasks/{imported[0]['_id']}"
    else:
        title = f"{len(imported)} Tasks from Zoho Sync"
        names = ", ".join(f"'{t['title']}'" for t in imported[:5])
        more = f" and {len(imported) - 5} more" if len(imported) > 5 else ""
        message = f"{len(imported)} tasks synced from your Zoho Mail: {names}{more}"
        link = "/dashboard/task"
    await create_and_deliver(user_id=user_id, org_id=org_id, type="task_assigned", title=title, message=message, link=link)


async def sync_zoho_tasks():
    try:
        from datetime import datetime

        from ..core.database import get_database
        from ..core.zoho import ZohoMailTasks, ZohoOAuth
        from ..core.zoho.mail_tasks import ZohoTasksIncomplete
        from ..core.zoho_task_mirror import announce_removed, restore_returned, retire_missing, sync_due_date

        db = get_database()
        if db is None:
            return
        zmt = ZohoMailTasks(db)
        zoho = ZohoOAuth(db)
        now_iso = datetime.utcnow().isoformat()

        # A task given to several people has one Zoho copy per person, but only the first copy's id is in
        # `zoho_personal_task_id`; the others are only in the per-assignee map. Without this list those copies looked
        # like unknown Zoho tasks and were imported as new YesBoss tasks (duplicates, with no organisation).
        linked_copies: set[str] = set()
        copy_to_task: dict = {}   # Zoho copy id -> YesBoss task id, so a change on ANY assignee's copy reaches the task
        for t in db.tasks.find({"zoho_task_ids": {"$type": "object"}}, {"zoho_task_ids": 1}):
            for v in (t.get("zoho_task_ids") or {}).values():
                linked_copies.add(str(v))
                copy_to_task[str(v)] = t["_id"]

        users = list(db.zoho_tokens.find({"scope": {"$regex": "ZohoMail"}}))
        for token_doc in users:
            user_id = token_doc.get("user_id", "")
            if not user_id:
                continue
            # Not written back to the token: a token tagged with an organisation is used as a company-wide fallback.
            org_id = token_doc.get("org_id") or organization_of_user(db, user_id)
            if not org_id:
                continue   # nothing is read, so last_task_sync_at stays and the tasks are imported once they join
            token = await zoho.get_valid_token(user_id)
            if not token:
                continue
            last_sync = token_doc.get("last_task_sync_at", "")
            if not last_sync:
                last_sync = "2000-01-01T00:00:00+05:30"

            complete = True
            try:
                listed = await zmt.list_personal_tasks(token)   # everything: a task's absence matters too
            except ZohoTasksIncomplete as e:
                # import what was read, but leave last_task_sync_at so the rest is asked for again
                logger.warning(f"Zoho task list incomplete for {user_id}: {e}")
                listed, complete = e.tasks, False
            assignee = assignee_of_user(db, user_id)
            present = {str(t.get("id")) for t in listed}
            restore_returned(db, assignee, org_id, present)
            # due dates are compared for every listed task, the rest only for those changed since the last sync
            zoho_tasks = [t for t in listed if not (t.get("modifiedTime") and t["modifiedTime"] <= last_sync)]
            changed = {str(t.get("id")) for t in zoho_tasks}
            for zt in listed:
                if str(zt.get("id")) not in changed:
                    known = db.tasks.find_one({"zoho_personal_task_id": zt.get("id")})
                    if known:
                        sync_due_date(db, known, zt)
            imported: list[dict] = []
            for zt in zoho_tasks:
                zoho_id = zt.get("id")
                existing = db.tasks.find_one({"zoho_personal_task_id": zoho_id})
                if existing is None and str(zoho_id) in copy_to_task:
                    existing = db.tasks.find_one({"_id": copy_to_task[str(zoho_id)]})   # another assignee's copy of a task
                if existing:
                    updates = {}
                    zoho_status = zt.get("status", "")
                    mapped = ZohoMailTasks.map_zoho_status(zoho_status)
                    current = existing.get("status")
                    # Zoho only knows "open" (its API reports every open to-do as In Progress, even one nobody has touched)
                    # and "closed" (Completed). So only a CLOSED copy says anything about the task: it completes it. An open
                    # copy leaves the status alone: it must not turn a pending task into in_progress, and it must not
                    # reopen a finished one (with several assignees the others' copies stay open).
                    if mapped == "completed" and current not in ("completed", "approved"):
                        updates["status"] = "completed"
                    new_title = zt.get("title", "")
                    if new_title and new_title != existing.get("title"):
                        updates["title"] = new_title
                    if updates:
                        updates["updated_at"] = datetime.utcnow()
                        db.tasks.update_one({"_id": existing["_id"]}, {"$set": updates})
                    sync_due_date(db, existing, zt)
                elif str(zoho_id) in linked_copies:
                    continue   # another assignee's copy of a YesBoss task: already linked, not a new task
                elif ZohoMailTasks.map_zoho_status(zt.get("status", "")) == "completed":
                    continue   # a finished to-do that YesBoss never had is history, not a new task to import
                else:
                    new_task = {
                        "title": zt.get("title", "Untitled"),
                        "description": zt.get("description", ""),
                        "priority": zt.get("priority", "normal").lower().replace("high", "high").replace("low", "low"),
                        "status": ZohoMailTasks.map_zoho_status(zt.get("status", "")),
                        "assignee_id": [assignee],
                        "assignee_email": assignee,
                        "organization_id": org_id,
                        "due_date": normalize_due_date(ZohoMailTasks.parse_zoho_date(zt.get("dueDate", ""))),
                        "zoho_personal_task_id": zoho_id,
                        "zoho_due_date": normalize_due_date(ZohoMailTasks.parse_zoho_date(zt.get("dueDate", ""))) or "",
                        "zoho_sync_status": "synced",
                        "zoho_last_synced_at": now_iso,
                        "source": "zoho_sync",
                        "created_at": datetime.utcnow(),
                        "updated_at": datetime.utcnow(),
                        "escalation_level": 0,
                        "owner_escalated": False,
                        "owner_escalated_at": None,
                        "reviewers": [],
                        "dependencies": [],
                    }
                    result = db.tasks.insert_one(new_task)
                    new_task["_id"] = str(result.inserted_id)
                    imported.append(new_task)

            await announce_zoho_imports(user_id, org_id, imported)

            if complete:
                await announce_removed(assignee, org_id, retire_missing(db, assignee, org_id, present))
                db.zoho_tokens.update_one(
                    {"user_id": user_id},
                    {"$set": {"last_task_sync_at": now_iso}},
                )
    except Exception as e:
        logger.warning(f"Zoho task sync error: {e}")


async def sync_zoho_calendar():
    try:
        from datetime import datetime, timedelta

        from ..core.database import get_database
        from ..core.zoho import ZohoCalendar, ZohoOAuth

        db = get_database()
        if db is None:
            return
        zoho = ZohoOAuth(db)

        users = list(db.zoho_tokens.find({"scope": {"$regex": "ZohoCalendar"}}))
        for token_doc in users:
            user_id = token_doc.get("user_id", "")
            org_id = token_doc.get("org_id", "")
            token = await zoho.get_valid_token(user_id)
            if not token:
                continue

            cal_uid = await ZohoCalendar.get_default_calendar_uid(token)
            if not cal_uid:
                continue

            now = datetime.utcnow()
            range_start = now.strftime("%Y%m%d")
            range_end = (now + timedelta(days=30)).strftime("%Y%m%d")

            events = await ZohoCalendar.get_events(token, cal_uid, range_start, range_end)
            for ev in events:
                zoho_id = ev.get("uid")
                if not zoho_id:
                    continue
                dt = ev.get("dateandtime", {})
                doc = {
                    "zoho_event_id": zoho_id,
                    "calendar_uid": cal_uid,
                    "organization_id": org_id,
                    "user_email": user_id,
                    "title": ev.get("title", ""),
                    "description": ev.get("description", ""),
                    "start": dt.get("start", ""),
                    "end": dt.get("end", ""),
                    "attendees": [a.get("email") for a in ev.get("attendees", []) if a.get("email")],
                    "location": ev.get("location", ""),
                    "raw_data": ev,
                    "synced_at": datetime.utcnow().isoformat(),
                }
                existing = db.calendar_events.find_one({"zoho_event_id": zoho_id})
                if existing:
                    db.calendar_events.update_one({"_id": existing["_id"]}, {"$set": doc})
                else:
                    db.calendar_events.insert_one(doc)
    except Exception as e:
        logger.warning(f"Zoho calendar sync error: {e}")


async def sync_google_tasks():
    try:
        from datetime import datetime

        from ..core.database import get_database
        from ..core.google import GoogleOAuth, GoogleTasks

        db = get_database()
        if db is None:
            return
        google = GoogleOAuth(db)
        now_iso = datetime.utcnow().isoformat()

        users = list(db.google_tokens.find({"scope": {"$regex": "tasks"}}))
        for token_doc in users:
            user_id = token_doc.get("user_id", "")
            org_id = token_doc.get("org_id", "")
            if not user_id:
                continue
            token = await google.get_valid_token(user_id)
            if not token:
                continue

            gtasks = GoogleTasks(db)

            # Reverse sync: scan all of this user's lists so a task completed in any
            # Google list reflects back in yesboss as completed.
            from ..api.tasks import sync_google_completions
            email = token_doc.get("email", "")
            await sync_google_completions(db, email or user_id, token=token, org_id=org_id)

            # Forward-ish: pull in tasks created directly in Google Tasks (not pushed by
            # yesboss), limited to the 'YesBoss' list to avoid importing unrelated tasks.
            list_id = await gtasks.ensure_list(token)
            if not list_id:
                continue

            google_tasks = await gtasks.list_tasks(token, list_id, show_completed=True)
            for gt in google_tasks:
                gtask_id = gt.get("id")
                existing = db.tasks.find_one({"google_task_id": gtask_id})
                if existing:
                    updates = {}
                    google_status = gt.get("status", "")
                    mapped = GoogleTasks.map_google_status(google_status)
                    if mapped not in ("completed", "") and mapped != existing.get("status"):
                        updates["status"] = mapped
                    new_title = gt.get("title", "")
                    if new_title and new_title != existing.get("title"):
                        updates["title"] = new_title
                    # A deadline moved in Google Tasks. Skipped while a change made in YesBoss is still waiting to be
                    # pushed (pending / error), or this pull would put the old date back over it.
                    if existing.get("google_sync_status") not in ("pending", "error"):
                        new_due = google_due_change(existing.get("due_date"), gt.get("due"))
                        if new_due:
                            updates["due_date"] = new_due
                    if updates:
                        updates["updated_at"] = datetime.utcnow()
                        db.tasks.update_one({"_id": existing["_id"]}, {"$set": updates})
                        if "due_date" in updates:
                            # Google cannot say who moved it, only whose list the task sits in
                            record_change(db, existing["_id"], existing.get("due_date"), updates["due_date"],
                                          by_email=token_doc.get("email") or user_id, source="google_tasks")
                else:
                    # Only pull in tasks created directly in Google Tasks (not pushed by yesboss).
                    notes = gt.get("notes", "") or ""
                    if "YesBoss" in notes or "yesboss" in notes.lower():
                        continue
                    new_task = {
                        "title": gt.get("title", "Untitled"),
                        "description": notes,
                        "priority": "medium",
                        "status": GoogleTasks.map_google_status(gt.get("status", "")),
                        "assignee_id": [user_id],
                        "assignee_email": user_id,
                        "organization_id": org_id,
                        "due_date": normalize_due_date((gt.get("due") or "")[:10] or None),
                        "google_task_id": gtask_id,
                        "google_task_list_id": list_id,
                        "google_sync_status": "synced",
                        "google_last_synced_at": now_iso,
                        "source": "google_sync",
                        "created_at": datetime.utcnow(),
                        "updated_at": datetime.utcnow(),
                        "escalation_level": 0,
                        "owner_escalated": False,
                        "owner_escalated_at": None,
                        "reviewers": [],
                        "dependencies": [],
                    }
                    result = db.tasks.insert_one(new_task)
                    new_task["_id"] = str(result.inserted_id)
                    from ..core.notification_service import create_and_deliver
                    await create_and_deliver(
                        user_id=user_id, org_id=org_id, type="task_assigned",
                        title="New Task from Google Sync",
                        message=f"Task '{new_task['title']}' synced from your Google Tasks",
                        link=f"/tasks/{new_task['_id']}",
                    )

            db.google_tokens.update_one(
                {"user_id": user_id},
                {"$set": {"last_task_sync_at": now_iso}},
            )
    except Exception as e:
        logger.warning(f"Google task sync error: {e}")


async def sync_pending_google_tasks(limit: int = 50):
    """Retry tasks that failed to push to Google Tasks (google_sync_status is
    'pending' or 'error'). Each sync_task_to_google call honours its own max-attempts
    cap via the task's google_sync_attempts field, so retries are bounded."""
    try:
        from ..api.tasks import sync_task_to_google
        from ..core.database import get_database as _gd

        db = _gd()
        if db is None:
            return
        # once a day: open tasks that gave up at the cap, whose assignee is connected now, get a fresh start.
        # Only a person's OWN Google connection counts, not the organization fallback.
        from .providers import _resolve_google_token
        from .provider_sync import sweep_capped_tasks

        async def own_google_token(_db, email, org_id):
            return await _resolve_google_token(_db, email, org_id, include_org_fallback=False)

        await sweep_capped_tasks(db, "google", own_google_token)
        pending = list(
            db.tasks.find(
                {
                    "google_sync_status": {"$in": ["pending", "error"]},
                    "google_sync_attempts": {"$lt": 5},
                }
            ).sort("google_last_synced_at", 1).limit(limit)  # least-recently tried first: no starvation
        )
        for task_doc in pending:
            task_doc["_id"] = str(task_doc["_id"])
            org_id = task_doc.get("organization_id", "")
            try:
                await sync_task_to_google(db, task_doc, org_id)
            except Exception as e:
                logger.warning("Retry of pending google task %s failed: %s", task_doc["_id"], e)
        if pending:
            logger.info("Retried %s pending google tasks", len(pending))
    except Exception as e:
        logger.warning(f"sync_pending_google_tasks error: {e}")


async def sync_pending_zoho_tasks(limit: int = 50):
    """Retry tasks that failed to push to Zoho (zoho_sync_status is 'pending' or
    'error'). Each sync_task_to_zoho call honours its own max-attempts cap via the
    task's zoho_sync_attempts field, so retries are bounded.

    This also serves as a backfill: tasks recorded as pending because an assignee
    had no Zoho token get pushed automatically once that assignee connects Zoho.
    """
    try:
        from ..api.tasks import sync_task_to_zoho
        from ..core.database import get_database as _gd

        db = _gd()
        if db is None:
            return
        # once a day: open tasks that gave up at the cap, whose assignee is connected now, get a fresh start
        from ..api.meetings import _resolve_token_for_email
        from .provider_sync import sweep_capped_tasks

        await sweep_capped_tasks(db, "zoho", _resolve_token_for_email)
        pending = list(
            db.tasks.find(
                {
                    "zoho_sync_status": {"$in": ["pending", "error"]},
                    "zoho_sync_attempts": {"$lt": 5},
                }
            ).sort("zoho_last_synced_at", 1).limit(limit)  # least-recently tried first: no starvation
        )
        for task_doc in pending:
            task_doc["_id"] = str(task_doc["_id"])
            org_id = task_doc.get("organization_id", "")
            if not org_id:
                continue
            try:
                await sync_task_to_zoho(db, task_doc, org_id)
            except Exception as e:
                logger.warning("Retry of pending zoho task %s failed: %s", task_doc["_id"], e)
        if pending:
            logger.info("Retried %s pending zoho tasks", len(pending))
    except Exception as e:
        logger.warning(f"sync_pending_zoho_tasks error: {e}")


async def sync_google_calendar():
    try:
        from datetime import datetime, timedelta

        from ..core.database import get_database
        from ..core.google import GoogleCalendar, GoogleOAuth

        db = get_database()
        if db is None:
            return
        google = GoogleOAuth(db)

        users = list(db.google_tokens.find({"scope": {"$regex": "calendar"}}))
        for token_doc in users:
            user_id = token_doc.get("user_id", "")
            org_id = token_doc.get("org_id", "")
            token = await google.get_valid_token(user_id)
            if not token:
                continue

            cal_id = await GoogleCalendar.get_primary_calendar_id(token)
            if not cal_id:
                continue

            now = datetime.utcnow()
            time_min = now.isoformat()
            time_max = (now + timedelta(days=30)).isoformat()

            events = await GoogleCalendar.list_events(token, cal_id, time_min, time_max)
            for ev in events:
                gid = ev.get("id")
                if not gid:
                    continue
                doc = {
                    "google_event_id": gid,
                    "calendar_uid": cal_id,
                    "organization_id": org_id,
                    "user_email": user_id,
                    "title": ev.get("summary", ""),
                    "description": ev.get("description", ""),
                    "start": (ev.get("start") or {}).get("dateTime", ""),
                    "end": (ev.get("end") or {}).get("dateTime", ""),
                    "attendees": [a.get("email") for a in ev.get("attendees", []) if a.get("email")],
                    "location": ev.get("location", ""),
                    "raw_data": ev,
                    "synced_at": datetime.utcnow().isoformat(),
                }
                existing = db.calendar_events.find_one({"google_event_id": gid})
                if existing:
                    db.calendar_events.update_one({"_id": existing["_id"]}, {"$set": doc})
                else:
                    db.calendar_events.insert_one(doc)
    except Exception as e:
        logger.warning(f"Google calendar sync error: {e}")


async def check_owner_check_ins():
    try:
        from ..core.check_in_service import (
            check_org_due_for_check_in,
            generate_check_in,
            send_check_in_notification,
            store_check_in,
        )
        from ..core.database import get_database

        db = get_database()
        if db is None:
            return

        orgs = list(db.organizations.find({}))
        checked = 0
        for org in orgs:
            org_id = str(org["_id"])
            due = await check_org_due_for_check_in(db, org)
            if not due:
                continue
            owner_ids = set()
            if org.get("owner_id"):
                owner_ids.add(org["owner_id"])
            for co in (org.get("co_owners") or []):
                owner_ids.add(co)
            org_checked = False
            for owner_id in owner_ids:
                if not owner_id:
                    continue
                check_in_data = await generate_check_in(db, org_id, owner_id)
                if not check_in_data.get("should_send"):
                    continue
                await store_check_in(db, check_in_data)
                await send_check_in_notification(db, check_in_data)
                checked += 1
                org_checked = True

            if org_checked:
                db.organizations.update_one(
                    {"_id": org["_id"]},
                    {"$set": {"last_check_in": datetime.utcnow()}}
                )

        if checked:
            logger.info(f"Check-in reminders sent to {checked} owner(s)")
    except Exception as e:
        logger.error(f"Check-in check failed: {e}")


async def aggregate_cross_company_patterns():
    try:
        from ..core.learning import learning
        logger.info("Running cross-company pattern aggregation...")
        result = learning.aggregate_industry_patterns()
        if result.get("success"):
            logger.info(f"Aggregated {result.get('aggregated', 0)} industry/vertical patterns")
    except Exception as e:
        logger.error(f"Pattern aggregation failed: {e}")


async def record_performance_snapshots():
    try:
        from ..core.database import get_database as _gd
        from ..core.learning import learning
        db = _gd()
        if db is None:
            return
        orgs = list(db.organizations.find({}, {"_id": 1}))
        for org in orgs:
            org_id = str(org["_id"])
            await asyncio.to_thread(learning.record_performance_snapshot, org_id)
        logger.info(f"Recorded performance snapshots for {len(orgs)} orgs")
    except Exception as e:
        logger.error(f"Performance snapshot recording failed: {e}")


async def generate_weekly_owner_briefings():
    try:
        from ..core.database import get_database as _gd
        from ..core.learning import learning
        from ..core.notification_service import create_and_deliver
        db = _gd()
        if db is None:
            return
        import hashlib

        orgs = list(db.organizations.find({}, {"_id": 1, "name": 1, "owner_id": 1}))
        for org in orgs:
            org_id = str(org["_id"])
            owner_id = org.get("owner_id")
            if not owner_id:
                continue

            org_ref = hashlib.sha256(org_id.encode()).hexdigest()[:16]
            trends = learning.get_performance_trends(org_id, weeks=8)
            freqs = list(db.employee_frequencies.find({"org_ref": org_ref}))
            goals = list(db.goals.find({"organization_id": org_id, "status": "active", "personal": {"$ne": True}}))
            tasks = list(db.tasks.find({"organization_id": org_id, "personal": {"$ne": True}}))

            overloaded = []
            top_performers = []
            emp_patterns = {}
            for f in freqs:
                emp = f.get("employee_role", "")
                if emp not in emp_patterns:
                    emp_patterns[emp] = {"categories": set(), "total_freq": 0, "total_hours": 0}
                emp_patterns[emp]["categories"].add(f.get("work_category", ""))
                emp_patterns[emp]["total_freq"] += f.get("frequency_per_week", 0)
                emp_patterns[emp]["total_hours"] += f.get("avg_completion_hours", 0)

            for emp, data in emp_patterns.items():
                if data["total_freq"] > 5 or len(data["categories"]) > 4:
                    overloaded.append(emp)

            for t in trends:
                if t.get("direction") == "improving":
                    top_performers.append(t["email"])

            completed_count = len([t for t in tasks if t.get("status") == "completed"])
            overdue_count = len([t for t in tasks if t.get("status") in ("pending", "in_progress") and t.get("due_date") and t["due_date"] < datetime.utcnow().isoformat()])
            escalation_count = len([t for t in tasks if t.get("escalation_level", 0) >= 1])
            completion_rate = round((completed_count / len(tasks) * 100) if tasks else 0, 1)

            skill_gaps = []
            goal_cats = set()
            for g in goals:
                goal_cats.add(g.get("department", "general"))
            all_proven = set()
            for f in freqs:
                all_proven.add(f.get("work_category", ""))
            for c in goal_cats:
                if c.lower() not in [p.lower() for p in all_proven]:
                    skill_gaps.append(c)

            briefing_lines = [
                f"--- Weekly Owner Briefing for {org.get('name', 'Your Org')} ---",
                f"Active Goals: {len(goals)}",
                f"Tasks: {len(tasks)} total, {completion_rate}% completion",
                f"Overdue: {overdue_count} | Escalated: {escalation_count}",
            ]
            if overloaded:
                briefing_lines.append(f"Overloaded Employees: {', '.join(overloaded[:5])}")
            if top_performers:
                briefing_lines.append(f"Top Performers (improving): {', '.join(top_performers[:5])}")
            if skill_gaps:
                briefing_lines.append(f"Skill Gaps: {', '.join(skill_gaps[:5])}")
            briefing_lines.append(f"--- Generated {datetime.utcnow().strftime('%Y-%m-%d %H:%M')} UTC ---")

            briefing_text = "\n".join(briefing_lines)
            db.owner_briefings.insert_one({
                "organization_id": org_id,
                "owner_id": owner_id,
                "content": briefing_text,
                "generated_at": datetime.utcnow(),
            })

            await create_and_deliver(
                user_id=owner_id,
                org_id=org_id,
                type="weekly_briefing",
                title="Weekly Owner Briefing",
                message=f"Your weekly briefing is ready. {len(goals)} active goals, {completion_rate}% task completion.",
                link="/dashboard/reports",
            )

        logger.info(f"Generated weekly briefings for {len(orgs)} orgs")
    except Exception as e:
        logger.error(f"Weekly briefing generation failed: {e}")


async def send_weekly_review_emails():
    """Monday 08:00 IST: each person's weekly review (opt-out per person, once per person per week)."""
    from .database import get_database
    from .weekly_review import send_weekly_reviews

    db = get_database()
    if db is not None:
        await send_weekly_reviews(db)


async def send_weekly_idea_digest():
    try:
        from ..core.database import get_database
        from ..core.notification_service import create_and_deliver

        db = get_database()
        if db is None:
            return

        now = datetime.utcnow()
        week_ago = now - timedelta(days=7)
        orgs = list(db.organizations.find({}))
        for org in orgs:
            org_id = str(org["_id"])
            owner_id = org.get("owner_id")
            if not owner_id:
                continue
            new_ideas = db.journal_entries.count_documents({
                "org_id": org_id,
                "type": {"$ne": "journal"},
                "created_at": {"$gte": week_ago},
            })
            total_ideas = db.journal_entries.count_documents({"org_id": org_id, "type": {"$ne": "journal"}})
            unworked = db.journal_entries.count_documents({
                "org_id": org_id,
                "type": {"$ne": "journal"},
                "$or": [
                    {"linked_tasks": {"$exists": False}},
                    {"linked_tasks": []},
                    {"linked_goals": {"$exists": False}},
                    {"linked_goals": []},
                ],
            })
            await create_and_deliver(
                user_id=owner_id,
                org_id=org_id,
                type="weekly_idea_digest",
                title="Your Weekly Ideas Digest",
                message=f"You had {new_ideas} new idea(s) this week. {total_ideas} total ideas, {unworked} still unlinked.",
                link="/dashboard/ideas",
            )
            members = list(db.users.find({"organization_id": org_id, "uid": {"$ne": owner_id}}))
            for member in members:
                uid = member.get("uid")
                if not uid:
                    continue
                member_ideas = db.journal_entries.count_documents({
                    "org_id": org_id,
                    "user_id": uid,
                    "type": {"$ne": "journal"},
                    "created_at": {"$gte": week_ago},
                })
                if member_ideas > 0:
                    await create_and_deliver(
                        user_id=uid,
                        org_id=org_id,
                        type="weekly_idea_digest",
                        title="Your Weekly Ideas Digest",
                        message=f"You logged {member_ideas} idea(s) this week. Keep them coming!",
                        link="/dashboard/ideas",
                    )
        logger.info("Weekly idea digest sent")
    except Exception as e:
        logger.error(f"Weekly idea digest failed: {e}")


# A reminder that goes out under a person's own name is only sent in working hours (IST).
PERSONAL_REMINDER_START_HOUR = 9
PERSONAL_REMINDER_END_HOUR = 19


async def check_personal_reminders(db, now_utc: datetime | None = None):
    """Remind assignees about a deadline from the ASSIGNER's own Cliq account (never the bot).

    Only tasks whose assignment message was sent that way (`cliq_assigned_by`) are covered; everyone else keeps the
    in-app / email / bot reminders from check_deadline_reminders. Each task gets at most one "due soon" (within 48h) and
    one "overdue" reminder (within a week of the deadline), per assignee, and only between 9:00 and 19:00 IST. An assigner
    can switch this off with the notification preference cliq.reminders_as_me. Never raises into the loop.
    """
    if db is None:
        return
    try:
        from ..agents.task_interaction_agent import (
            _assignee_emails,
            _parse_due,
            personal_reminders_cover,
            send_reminder_as_assigner,
        )

        now = now_utc or datetime.utcnow()
        ist_hour = now.replace(tzinfo=UTC).astimezone(ZoneInfo("Asia/Kolkata")).hour
        if not (PERSONAL_REMINDER_START_HOUR <= ist_hour < PERSONAL_REMINDER_END_HOUR):
            return

        sent = 0
        tasks = list(db.tasks.find({
            "cliq_assigned_by": {"$exists": True},
            "status": {"$nin": ["completed", "approved"]},
        }).limit(500))
        for task in tasks:
            try:
                if not personal_reminders_cover(db, task):
                    continue
                due = _parse_due(task.get("due_date"))
                if due is None:
                    continue
                if due.tzinfo is not None:
                    due = due.astimezone(UTC).replace(tzinfo=None)

                kind = flag = ""
                if due < now:
                    if now - due <= timedelta(days=7) and not task.get("personal_reminded_overdue"):
                        kind, flag = "overdue", "personal_reminded_overdue"
                elif due - now <= timedelta(hours=48) and not task.get("personal_reminded_due_soon"):
                    assigned_at = task.get("cliq_assigned_at")
                    just_assigned = isinstance(assigned_at, datetime) and now - assigned_at < timedelta(hours=12)
                    if not just_assigned:   # the assignment message was only just sent, a reminder on top of it is noise
                        kind, flag = "due_soon", "personal_reminded_due_soon"
                if not kind:
                    continue

                members = [e for e in _assignee_emails(task) if is_current_member(db, task.get("organization_id", ""), e)]
                if not members:
                    continue
                for email in members:
                    if await send_reminder_as_assigner(db, task, email, kind):
                        sent += 1
                db.tasks.update_one({"_id": task["_id"]}, {"$set": {flag: True}})
            except Exception as e:
                logger.warning("personal reminder failed for task %s: %s", task.get("_id"), e)
        if sent:
            logger.info("Personal Cliq reminders sent: %s", sent)
    except Exception as e:
        logger.error("Personal reminder check failed: %s", e)


async def scheduler_loop():
    logger.info("Scheduler started")
    deadline_counter = 0
    cal_sync_counter = 0
    google_sync_counter = 0
    import os
    is_dev = os.getenv("ENVIRONMENT", "development").lower() in ("development", "dev", "")
    google_sync_every = 1 if is_dev else 6  # every 60s in dev, every ~5 min in prod
    # Defer the first heavy cycle so the API is responsive right after startup.
    await asyncio.sleep(30)
    while not _scheduler_stop.is_set():
        try:
            from ..core.database import get_database as _lease_db
            _db = _lease_db()
            if _db is None or not acquire_scheduler_lease(_db):
                await asyncio.sleep(CHECK_INTERVAL)
                continue
        except Exception as e:
            logger.error(f"Scheduler lease error: {e}")
            await asyncio.sleep(CHECK_INTERVAL)
            continue
        try:
            if deadline_counter % 12 == 0:  # every ~60 min
                await check_deadline_reminders()
                db = None
                try:
                    from ..core.database import get_database as _gd
                    db = _gd()
                except Exception:
                    pass
                if db is not None:
                    await check_goal_deadlines(db)
                    await check_personal_reminders(db)
                    try:
                        from .journal_intel import run_journal_jobs
                        _now_ist = datetime.now(ZoneInfo("Asia/Kolkata"))
                        await run_journal_jobs(db, _now_ist.hour, _now_ist.weekday())
                    except Exception as e:
                        logger.error("Journal jobs failed: %s", e)
                hour = datetime.now(ZoneInfo("Asia/Kolkata")).hour
                if hour == 10:
                    await send_followup_job()
                if hour == 8:
                    await send_owner_digest_job()
                    await send_digests()
                    await send_morning_journal_prompts()
                    await send_weekly_review_emails()
                if hour == 9:
                    await send_auto_reports()
                    await send_weekly_idea_digest()
                    await record_performance_snapshots()
                    await generate_weekly_owner_briefings()
                if hour == 3:
                    await aggregate_cross_company_patterns()
                await check_owner_check_ins()

            try:
                from .capture_analysis import sweep_pending_captures

                await sweep_pending_captures()
            except Exception as e:
                logger.error("Capture sweep failed: %s", e)

            await sync_zoho_tasks()
            await sync_pending_zoho_tasks()
            if google_sync_counter % google_sync_every == 0:
                await sync_google_tasks()
                await sync_pending_google_tasks()
                google_sync_counter = 0

            if cal_sync_counter % 3 == 0:  # every ~15 min (stub until G3)
                await sync_zoho_calendar()
                await sync_google_calendar()

            await check_meeting_reminders()

            deadline_counter += 1
            google_sync_counter += 1
            cal_sync_counter += 1
        except Exception as e:
            logger.error(f"Scheduler cycle error: {e}")
        await asyncio.sleep(CHECK_INTERVAL)

