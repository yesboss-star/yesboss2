"""Follow-ups to assignees: one message per person per day, paced by priority, paused by activity."""
import asyncio
from datetime import datetime, timedelta

import app.core.scheduler as sched
from app.core.followups import interval_for, is_due_for_followup, send_overdue_followups


def iso(dt):
    return dt.replace(microsecond=0).isoformat()


def notifs(db, **q):
    return list(db.notifications.find(q))


async def settle():
    await asyncio.sleep(0.3)


def add_task(o, title, due, **extra):
    doc = {"title": title, "status": "pending", "organization_id": o.org, "assignee_email": o.emp,
           "assignee_id": [o.emp], "due_date": due, "escalation_level": 0}
    doc.update(extra)
    return o.db.tasks.insert_one(doc).inserted_id


def followups(o, uid="emp-uid"):
    """The follow-up messages for one person (notifications are stored under the person's account id)."""
    return notifs(o.db, user_id=uid, title={"$regex": "need[s]? an update"})


def late(days):
    return iso(datetime.utcnow() - timedelta(days=days))


def test_cadence_follows_priority():
    assert interval_for({"priority": "critical"}) == timedelta(days=1)
    assert interval_for({"priority": "high"}) == timedelta(days=1)
    assert interval_for({"priority": "medium"}) == timedelta(days=2)
    assert interval_for({}) == timedelta(days=2)
    assert interval_for({"priority": "low"}) == timedelta(days=7)


async def test_several_late_tasks_become_one_message(offline_db):
    o = offline_db
    add_task(o, "a", late(3), priority="high")
    add_task(o, "b", late(5), priority="critical")
    add_task(o, "c", late(4), priority="medium")
    assert await send_overdue_followups(o.db) == 1
    await settle()
    msgs = followups(o)
    assert len(msgs) == 1 and msgs[0]["title"] == "3 tasks need an update"
    m = msgs[0]["message"]
    assert m.index("• b") < m.index("• a") < m.index("• c")  # critical first, then high, then medium


async def test_at_most_once_a_day_per_person(offline_db):
    o = offline_db
    add_task(o, "late", late(3), priority="high")
    assert await send_overdue_followups(o.db) == 1
    assert await send_overdue_followups(o.db) == 0
    await settle()
    assert len(followups(o)) == 1


async def test_each_task_comes_back_at_its_own_pace(offline_db):
    o = offline_db
    now = datetime.utcnow()
    add_task(o, "high", late(4), priority="high")
    add_task(o, "medium", late(4), priority="medium")
    add_task(o, "low", late(4), priority="low")
    assert await send_overdue_followups(o.db, now) == 1  # high + medium + low all overdue for >= their interval? low is 7d
    msg = followups(o)[0]["message"]
    assert "• high" in msg and "• medium" in msg and "• low" not in msg  # low is only followed up weekly
    # next day: only high is due again; the medium one waits until the day after
    await send_overdue_followups(o.db, now + timedelta(days=1))
    await settle()
    second = [n for n in followups(o) if "• medium" not in n["message"]]
    assert len(second) == 1 and "• high" in second[0]["message"]
    # two days after the first: medium is due again
    await send_overdue_followups(o.db, now + timedelta(days=2))
    await settle()
    assert any("• medium" in n["message"] for n in followups(o)[1:])


async def test_recent_activity_pauses_a_task(offline_db):
    o = offline_db
    add_task(o, "touched", late(3), priority="high", updated_at=datetime.utcnow() - timedelta(hours=3))
    add_task(o, "idle", late(3), priority="high", updated_at=datetime.utcnow() - timedelta(days=3))
    assert await send_overdue_followups(o.db) == 1
    await settle()
    m = followups(o)[0]["message"]
    assert "• idle" in m and "• touched" not in m


async def test_not_sent_for_finished_future_or_fresh_overdue_tasks(offline_db):
    o = offline_db
    add_task(o, "done", late(5), priority="high", status="completed")
    add_task(o, "future", iso(datetime.utcnow() + timedelta(days=2)), priority="high")
    add_task(o, "just late", iso(datetime.utcnow() - timedelta(hours=3)), priority="high")  # the first overdue message covers it
    assert await send_overdue_followups(o.db) == 0


async def test_two_people_each_get_their_own_message(offline_db):
    o = offline_db
    add_task(o, "mine", late(3), priority="high")
    add_task(o, "theirs", late(3), priority="high", assignee_email=o.mgr, assignee_id=[o.mgr])
    assert await send_overdue_followups(o.db) == 2
    await settle()
    assert len(followups(o, "emp-uid")) == 1
    assert len(followups(o, "mgr-uid")) == 1


async def test_owner_is_not_copied_on_assignee_followups(offline_db):
    o = offline_db
    add_task(o, "late", late(8), priority="medium")
    await send_overdue_followups(o.db)
    await settle()
    assert not notifs(o.db, user_id=o.owner_uid)


async def test_bookkeeping_and_escalation_level_after_followup(offline_db):
    o = offline_db
    tid = add_task(o, "very late", late(8), priority="high")
    await send_overdue_followups(o.db)
    t = o.db.tasks.find_one({"_id": tid})
    assert t["followup_count"] == 1 and t["last_followup_at"] and t["escalation_level"] == 3


def test_is_due_uses_first_overdue_message_as_the_starting_point():
    now = datetime.utcnow()
    task = {"priority": "high", "status": "pending", "due_date": iso(now - timedelta(days=5)),
            "overdue_notified_at": now - timedelta(hours=2)}
    assert not is_due_for_followup(task, now)  # told two hours ago
    task["overdue_notified_at"] = now - timedelta(days=1)
    assert is_due_for_followup(task, now)


async def test_scheduler_records_when_the_first_overdue_message_went_out(offline_db):
    o = offline_db
    tid = add_task(o, "late", iso(datetime.utcnow() - timedelta(hours=5)), priority="high")
    await sched.check_deadline_reminders()
    assert o.db.tasks.find_one({"_id": tid}).get("overdue_notified_at")


# ------------------------------------------------------------------ managers: one roll-up a day, not a message per item
async def test_manager_gets_one_team_rollup_not_one_message_per_task(offline_db):
    from app.core.followups import send_manager_rollups

    o = offline_db  # the fixture makes MGR the manager of EMP
    add_task(o, "late one", late(3), priority="high")
    add_task(o, "late two", late(2))
    add_task(o, "due tomorrow", iso(datetime.utcnow() + timedelta(hours=20)))
    o.db.goals.insert_one({"title": "late goal", "status": "active", "organization_id": o.org, "assignee_id": [o.emp], "due_date": late(4)})
    assert await send_manager_rollups(o.db) == 1
    assert await send_manager_rollups(o.db) == 0  # once a day
    await settle()
    msgs = notifs(o.db, user_id="mgr-uid", title={"$regex": "Your team today"})
    assert len(msgs) == 1
    assert msgs[0]["title"] == "Your team today: 3 overdue, 1 due soon"
    assert "late one" in msgs[0]["message"] and "late goal" in msgs[0]["message"]
    assert "emp@test.local" in msgs[0]["message"]


async def test_no_team_rollup_when_the_team_has_nothing_late(offline_db):
    from app.core.followups import send_manager_rollups

    o = offline_db
    add_task(o, "fine", iso(datetime.utcnow() + timedelta(days=9)))
    add_task(o, "done", late(5), status="completed")
    assert await send_manager_rollups(o.db) == 0


async def test_owner_who_is_also_a_manager_gets_only_the_company_digest(offline_db):
    from app.core.followups import send_manager_rollups

    o = offline_db
    o.db.org_chart_members.update_one({"email": o.emp}, {"$set": {"manager_email": o.owner_email}})
    add_task(o, "late", late(3))
    assert await send_manager_rollups(o.db) == 0


async def test_scheduler_no_longer_messages_the_manager_per_task(offline_db):
    import app.core.scheduler as sched

    o = offline_db
    add_task(o, "late", late(1), priority="medium")
    add_task(o, "tomorrow", iso(datetime.utcnow() + timedelta(hours=20)))
    o.db.goals.insert_one({"title": "g", "status": "active", "organization_id": o.org, "assignee_id": [o.emp], "due_date": late(1)})
    await sched.check_deadline_reminders()
    await sched.check_goal_deadlines(o.db)
    await settle()
    assert not notifs(o.db, user_id="mgr-uid")
    assert notifs(o.db, user_id="emp-uid")  # the person doing the work is still told


async def test_late_goals_follow_the_same_owner_rule_as_tasks(offline_db):
    import app.core.scheduler as sched

    o = offline_db
    o.db.goals.insert_many([
        {"title": "minor goal", "priority": "low", "status": "active", "organization_id": o.org, "assignee_id": [o.emp], "due_date": late(9)},
        {"title": "big goal", "priority": "critical", "status": "active", "organization_id": o.org, "assignee_id": [o.emp], "due_date": late(2)},
    ])
    await sched.check_goal_deadlines(o.db)
    await sched.check_goal_deadlines(o.db)
    await settle()
    esc = notifs(o.db, type="escalation_owner")
    assert len(esc) == 1 and "big goal" in esc[0]["message"]


async def test_owner_digest_includes_late_goals_marked_as_goals(offline_db):
    from app.core.owner_alerts import send_owner_digests

    o = offline_db
    o.db.goals.insert_many([
        {"title": "late goal", "priority": "high", "status": "active", "organization_id": o.org, "assignee_id": [o.emp], "due_date": late(4)},
        {"title": "soon goal", "status": "active", "organization_id": o.org, "assignee_id": [o.emp], "due_date": iso(datetime.utcnow() + timedelta(hours=30))},
        {"title": "finished goal", "status": "completed", "organization_id": o.org, "assignee_id": [o.emp], "due_date": late(4)},
    ])
    assert await send_owner_digests(o.db) == 1
    await settle()
    d = notifs(o.db, type="owner_digest")[0]
    assert d["title"] == "Your daily digest: 1 overdue, 1 due soon"
    assert "late goal — emp@test.local (4d late, high, goal)" in d["message"]
    assert "soon goal" in d["message"] and "finished goal" not in d["message"]
