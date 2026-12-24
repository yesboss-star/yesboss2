"""Someone with no account who is not on the org chart gets no reminders, though their tasks remain."""
from datetime import datetime, timedelta

import app.core.scheduler as sched
from app.core.followups import send_overdue_followups
from app.core.recipients import is_current_member
from tests.test_scheduler_reminders import add_task, iso, notifs, settle

GONE = "gone@test.local"


def late(o, who, days=3, **extra):
    return add_task(o, f"late for {who}", iso(datetime.utcnow() - timedelta(days=days)),
                    assignee_email=who, assignee_id=[who], **extra)


def test_who_counts_as_a_member(offline_db):
    o = offline_db
    o.db.org_chart_members.insert_one({"organization_id": o.org, "email": "Invited@test.local"})
    o.db.employees.insert_one({"email": GONE, "organization_id": o.org})  # left over after removal
    for who in (o.emp, o.emp.upper(), "invited@test.local", o.owner_uid, o.owner_email):
        assert is_current_member(o.db, o.org, who), who
    assert not is_current_member(o.db, o.org, GONE)
    assert not is_current_member(o.db, o.org, "")


async def test_a_removed_person_gets_no_reminder_or_follow_up(offline_db):
    o = offline_db
    tid = late(o, GONE, priority="high")
    await sched.check_deadline_reminders()
    await send_overdue_followups(o.db, datetime.utcnow() + timedelta(days=2))
    await settle()
    assert not notifs(o.db, user_id=GONE)
    assert not any(GONE in m["to"] for m in o.mail)
    assert not notifs(o.db, type="escalation_owner")
    assert o.db.tasks.find_one({"_id": tid})  # kept, so it can be reassigned


async def test_a_member_is_still_reminded(offline_db):
    o = offline_db
    late(o, o.emp)
    await sched.check_deadline_reminders()
    await settle()
    assert len(notifs(o.db, title="Task Overdue")) == 1
