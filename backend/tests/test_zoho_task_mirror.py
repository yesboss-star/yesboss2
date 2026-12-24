"""A due date moved in Zoho reaches the task; a to-do gone from Zoho's list is moved aside, and comes back."""
from datetime import datetime, timedelta

import app.core.zoho_task_mirror as mirror

WHO = "emp@test.local"


def add(db, zid="z1", **extra):
    doc = {"source": "zoho_sync", "assignee_email": WHO, "assignee_id": [WHO], "organization_id": "org",
           "status": "in_progress", "title": zid, "zoho_personal_task_id": zid, "due_date": "2026-12-01T23:59:59",
           "zoho_due_date": "2026-12-01T23:59:59", **extra}
    return db.tasks.insert_one(doc).inserted_id


def get(db, oid):
    return db.tasks.find_one({"_id": oid})


def test_a_date_moved_in_zoho_is_applied_and_reminders_start_again(offline_db):
    db = offline_db.db
    oid = add(db, overdue_notified=True, deadline_reminded_1day=True)
    assert mirror.sync_due_date(db, get(db, oid), {"id": "z1", "dueDate": "15/06/2099"})
    task = get(db, oid)
    assert task["due_date"] == "2099-06-15T23:59:59" and not task["overdue_notified"]
    assert task["due_date_history"][-1]["source"] == "zoho_tasks"


def test_a_date_moved_in_yesboss_is_not_overwritten_by_the_old_zoho_one(offline_db):
    db = offline_db.db
    oid = add(db, due_date="2099-01-01T23:59:59")
    assert not mirror.sync_due_date(db, get(db, oid), {"id": "z1", "dueDate": "01/12/2026"})
    assert get(db, oid)["due_date"] == "2099-01-01T23:59:59"


def test_a_date_missed_before_it_was_remembered_is_caught_up(offline_db):
    db = offline_db.db
    oid = add(db)
    db.tasks.update_one({"_id": oid}, {"$unset": {"zoho_due_date": ""}})
    assert mirror.sync_due_date(db, get(db, oid), {"id": "z1", "dueDate": "05/12/2026"})
    assert get(db, oid)["due_date"] == "2026-12-05T23:59:59"


def test_a_task_made_in_yesboss_keeps_its_date(offline_db):
    db = offline_db.db
    oid = add(db, source="yesboss")
    assert not mirror.sync_due_date(db, get(db, oid), {"id": "z1", "dueDate": "15/06/2099"})


def test_a_missing_task_is_moved_only_after_the_grace_time_and_comes_back(offline_db):
    db = offline_db.db
    kept, gone = add(db, "z1"), add(db, "z2")
    start = datetime(2026, 12, 24, 10, 0)
    assert mirror.retire_missing(db, WHO, "org", {"z1"}, start) == []
    assert mirror.retire_missing(db, WHO, "org", {"z1"}, start + timedelta(minutes=5)) == []
    moved = mirror.retire_missing(db, WHO, "org", {"z1"}, start + timedelta(hours=2))
    assert [t["_id"] for t in moved] == [gone]
    assert get(db, gone) is None and get(db, kept) and db.zoho_removed_tasks.count_documents({}) == 1
    assert mirror.restore_returned(db, WHO, "org", {"z1", "z2"}) == 1
    assert get(db, gone) and "zoho_missing_since" not in get(db, gone)
    assert db.zoho_removed_tasks.count_documents({}) == 0


def test_a_task_that_shows_up_again_within_the_grace_time_stays(offline_db):
    db = offline_db.db
    oid = add(db, "z1")
    add(db, "z2")
    start = datetime(2026, 12, 24, 10, 0)
    mirror.retire_missing(db, WHO, "org", {"z2"}, start)
    mirror.retire_missing(db, WHO, "org", {"z1", "z2"}, start + timedelta(hours=2))
    assert "zoho_missing_since" not in get(db, oid)


def test_nothing_is_moved_when_none_are_listed_or_the_task_is_finished_or_shared(offline_db):
    db = offline_db.db
    add(db, "z1")
    add(db, "z2")
    start = datetime(2026, 12, 24, 10, 0)
    for hours in (0, 2):
        assert mirror.retire_missing(db, WHO, "org", set(), start + timedelta(hours=hours)) == []
    add(db, "z3", status="completed")
    add(db, "z4", assignee_id=[WHO, "other@test.local"])
    for hours in (3, 5):
        moved = mirror.retire_missing(db, WHO, "org", {"z1", "z2"}, start + timedelta(hours=hours))
        assert moved == []
    assert db.tasks.count_documents({}) == 4
