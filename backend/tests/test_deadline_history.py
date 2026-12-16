"""Deadline history: every move of a task's due date is kept with from, to, who and where from.

Offline (mongomock). The Google Tasks side is covered in test_sync_back.py.
"""
from datetime import datetime
from types import SimpleNamespace

import pytest
from bson import ObjectId

import app.api.tasks as tasks_api
from app.core import deadline_history as dh

NOW = datetime(2026, 12, 16, 9, 30, 15, 123)


def person(uid, email, claims=None):
    return SimpleNamespace(id=uid, uid=uid, email=email, custom_claims=claims or {})


def test_a_move_is_one_line_with_the_days_and_who_and_where():
    e = dh.change_entry("2026-12-22T23:59:59", "2026-12-30T23:59:59", by_name="Asha Verma", by_email="Asha@X.com",
                        by_id="u1", source="yesboss", now=NOW)
    assert e == {"from": "2026-12-22", "to": "2026-12-30", "by_name": "Asha Verma", "by_email": "asha@x.com",
                 "by_id": "u1", "source": "yesboss", "at": "2026-12-16T09:30:15"}


def test_the_same_day_is_not_a_move_but_a_first_date_or_a_removed_date_is():
    assert dh.change_entry("2026-12-22T17:00:00", "2026-12-22T23:59:59") is None
    assert dh.change_entry(None, "2026-12-22")["from"] is None
    assert dh.change_entry("2026-12-22", None)["to"] is None
    assert dh.change_entry(None, None) is None


def test_an_unknown_source_is_kept_as_yesboss_and_blanks_become_none():
    e = dh.change_entry("2026-12-01", "2026-12-02", source="mystery", by_name="  ")
    assert e["source"] == "yesboss" and e["by_name"] is None and e["by_email"] is None


def test_record_keeps_the_newest_fifty_in_order(offline_db):
    tid = offline_db.db.tasks.insert_one({"title": "t"}).inserted_id
    for i in range(55):
        assert dh.record_change(offline_db.db, tid, f"2026-01-{i % 28 + 1:02d}", f"2026-02-{i % 28 + 1:02d}",
                                by_name=f"n{i}")
    history = offline_db.db.tasks.find_one({"_id": tid})["due_date_history"]
    assert len(history) == dh.MAX_ENTRIES
    assert history[0]["by_name"] == "n5" and history[-1]["by_name"] == "n54"


def test_record_never_raises(offline_db):
    class Broken:
        class tasks:  # noqa: N801
            @staticmethod
            def update_one(*a, **k):
                raise RuntimeError("down")

    assert dh.record_change(Broken, "x", "2026-01-01", "2026-01-02") is False
    assert dh.record_change(None, "x", "2026-01-01", "2026-01-02") is False
    assert dh.record_change(offline_db.db, "x", "2026-01-01", "2026-01-01") is False


@pytest.fixture
def world(offline_db):
    offline_db.owner = person(offline_db.owner_uid, offline_db.owner_email, {"role": "owner"})
    offline_db.emp_user = person("emp-uid", offline_db.emp)
    return offline_db


def add_task(w, **doc):
    base = {"organization_id": w.org, "title": "Write the plan", "status": "pending", "priority": "medium",
            "assignee_id": [w.emp], "assignee_email": w.emp, "reviewers": [], "created_by": w.owner_uid,
            "due_date": "2026-12-22T23:59:59"}
    return str(w.db.tasks.insert_one({**base, **doc}).inserted_id)


async def test_changing_the_deadline_in_yesboss_records_who_moved_it(world):
    tid = add_task(world)
    await tasks_api.update_task(tid, tasks_api.TaskUpdate(due_date="2026-12-30"), current_user=world.emp_user)
    await tasks_api.update_task(tid, tasks_api.TaskUpdate(due_date="2027-01-05"), current_user=world.owner)
    history = world.db.tasks.find_one({"_id": ObjectId(tid)})["due_date_history"]
    assert [(h["from"], h["to"], h["by_email"], h["source"]) for h in history] == [
        ("2026-12-22", "2026-12-30", world.emp.lower(), "yesboss"),
        ("2026-12-30", "2027-01-05", world.owner_email.lower(), "yesboss"),
    ]
    assert all(h["by_name"] for h in history)


async def test_saving_the_same_date_or_other_fields_adds_nothing(world):
    tid = add_task(world)
    await tasks_api.update_task(tid, tasks_api.TaskUpdate(due_date="2026-12-22"), current_user=world.owner)
    await tasks_api.update_task(tid, tasks_api.TaskUpdate(title="New title"), current_user=world.owner)
    assert "due_date_history" not in world.db.tasks.find_one({"_id": ObjectId(tid)})


async def test_the_history_comes_back_with_the_task(world):
    tid = add_task(world)
    await tasks_api.update_task(tid, tasks_api.TaskUpdate(due_date="2026-12-30"), current_user=world.owner)
    got = (await tasks_api.get_task(tid, current_user=world.owner))["task"]
    assert got["due_date_history"][0]["to"] == "2026-12-30"
