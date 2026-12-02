"""Messages about a task: a comment, and a changed due date. All offline (mongomock, no real Cliq, mail or push)."""
import asyncio
from types import SimpleNamespace

import pytest
from bson import ObjectId

import app.api.tasks as tasks_api
import app.core.task_notifications as tn


def person(uid, email, claims=None):
    return SimpleNamespace(id=uid, uid=uid, email=email, custom_claims=claims or {})


@pytest.fixture
def world(offline_db, monkeypatch):
    offline_db.owner = person(offline_db.owner_uid, offline_db.owner_email, {"role": "owner"})
    offline_db.emp_user = person("emp-uid", offline_db.emp)
    offline_db.mgr_user = person("mgr-uid", offline_db.mgr)
    offline_db.db.users.update_one({"uid": "emp-uid"}, {"$set": {"full_name": "Eve Employee"}})
    monkeypatch.setattr(tn, "DUE_DEBOUNCE_SECONDS", 0)
    tn._pending_due.clear()
    return offline_db


def add_task(w, **doc):
    base = {"organization_id": w.org, "title": "Write the plan", "status": "pending", "priority": "medium",
            "assignee_id": [w.emp], "assignee_email": w.emp, "reviewers": [w.mgr], "created_by": w.owner_uid,
            "due_date": "2026-12-05"}
    return str(w.db.tasks.insert_one({**base, **doc}).inserted_id)


def stored(w, kind):
    return list(w.db.notifications.find({"type": kind}))


@pytest.fixture
def spy(monkeypatch):
    """Records how each message was delivered while still really creating the in-app notification."""
    calls = []
    real = tn.create_and_deliver

    async def wrapper(**kw):
        calls.append(kw)
        return await real(**kw)

    monkeypatch.setattr(tn, "create_and_deliver", wrapper)
    return calls


# ============================================================================================ comments
async def test_a_comment_tells_the_other_people_on_the_task_never_the_author(world):
    tid = add_task(world)
    task = world.db.tasks.find_one({"_id": ObjectId(tid)})
    told = await tn.notify_comment(world.db, task, "Can we move this to Friday?", world.emp_user)
    assert told == 2                                                   # the creator (owner) and the reviewer (manager)
    notes = stored(world, "task_comment")
    assert {n["user_id"] for n in notes} == {world.owner_uid, "mgr-uid"}, "the assignee who wrote it is not told"
    one = notes[0]
    assert one["title"] == "New comment on 'Write the plan'"
    assert one["message"] == "Eve Employee: Can we move this to Friday?"
    assert one["link"] == f"/dashboard/task?task={tid}" and one["metadata"] == {"task_id": tid}


async def test_when_the_creator_comments_the_assignee_and_reviewer_are_told(world):
    tid = add_task(world)
    task = world.db.tasks.find_one({"_id": ObjectId(tid)})
    await tn.notify_comment(world.db, task, "Thanks", world.owner)
    assert {n["user_id"] for n in stored(world, "task_comment")} == {"emp-uid", "mgr-uid"}


async def test_a_second_comment_within_minutes_stays_in_app_and_email_is_never_used(world, spy):
    tid = add_task(world, reviewers=[])
    task = world.db.tasks.find_one({"_id": ObjectId(tid)})
    await tn.notify_comment(world.db, task, "First", world.emp_user)
    await tn.notify_comment(world.db, task, "Second", world.emp_user)
    assert [set(c["skip_channels"]) for c in spy] == [{"email"}, {"email", "push", "cliq"}]
    assert len(stored(world, "task_comment")) == 2, "each comment is still a notification on the task in YesBoss"
    assert world.mail == [], "no email is sent for a comment"
    assert all(c["cliq_link"] is True for c in spy), "the Cliq message carries a link to the task"


async def test_a_task_with_no_recorded_creator_falls_back_to_the_owner(world):
    for created_by in (None, "", "not-a-known-person"):
        w_task = add_task(world, created_by=created_by, assignee_id=[world.emp], reviewers=[])
        task = world.db.tasks.find_one({"_id": ObjectId(w_task)})
        assert tn.creator_email(world.db, task) == world.owner_email
    by_email = world.db.tasks.find_one({"_id": ObjectId(add_task(world, created_by=world.mgr))})
    assert tn.creator_email(world.db, by_email) == world.mgr, "an email in created_by is used as it is"
    by_uid = world.db.tasks.find_one({"_id": ObjectId(add_task(world, created_by="mgr-uid"))})
    assert tn.creator_email(world.db, by_uid) == world.mgr, "a user id is turned into the person's email"


async def test_the_comment_route_tells_people_and_never_fails_because_of_it(world, monkeypatch):
    tid = add_task(world)
    out = await tasks_api.add_comment(tid, tasks_api.TaskComment(content="Looks good"), current_user=world.emp_user)
    await asyncio.sleep(0.05)
    assert out["comment"]["content"] == "Looks good"
    assert {n["user_id"] for n in stored(world, "task_comment")} == {world.owner_uid, "mgr-uid"}

    async def boom(*a, **k):
        raise RuntimeError("cliq is down")

    monkeypatch.setattr(tn, "create_and_deliver", boom)
    again = await tasks_api.add_comment(tid, tasks_api.TaskComment(content="Still saved"), current_user=world.emp_user)
    await asyncio.sleep(0.05)
    assert again["comment"]["content"] == "Still saved"
    assert world.db.task_comments.count_documents({}) == 2
    assert await tn.notify_comment(world.db, {}, "x", world.emp_user) == 0, "a malformed task is ignored, not raised"


# ============================================================================================ due dates
async def test_a_changed_due_date_tells_the_person_who_created_the_task(world):
    tid = add_task(world)
    old = world.db.tasks.find_one({"_id": ObjectId(tid)})
    world.db.tasks.update_one({"_id": old["_id"]}, {"$set": {"due_date": "2026-12-09"}})
    new = world.db.tasks.find_one({"_id": old["_id"]})
    assert await tn.notify_due_date_changed(world.db, old, new, world.emp_user) is True
    (note,) = stored(world, "task_due_changed")
    assert note["user_id"] == world.owner_uid, "only the creator is told"
    assert note["title"] == "Due date changed"
    assert note["message"] == "Eve Employee changed the due date of the task you created, 'Write the plan': from 5 Dec 2026 to 9 Dec 2026."
    assert note["metadata"] == {"task_id": tid, "from": "2026-12-05", "to": "2026-12-09"}


async def test_setting_or_clearing_a_date_reads_naturally(world):
    tid = add_task(world, due_date=None)
    old = world.db.tasks.find_one({"_id": ObjectId(tid)})
    world.db.tasks.update_one({"_id": old["_id"]}, {"$set": {"due_date": "2026-12-09T00:00:00"}})
    await tn.notify_due_date_changed(world.db, old, world.db.tasks.find_one({"_id": old["_id"]}), world.emp_user)
    assert stored(world, "task_due_changed")[0]["message"].endswith("from no date to 9 Dec 2026.")


async def test_no_message_when_nobody_needs_telling(world):
    tid = add_task(world)
    old = world.db.tasks.find_one({"_id": ObjectId(tid)})
    # the creator changed it themselves
    world.db.tasks.update_one({"_id": old["_id"]}, {"$set": {"due_date": "2026-12-09"}})
    new = world.db.tasks.find_one({"_id": old["_id"]})
    assert await tn.notify_due_date_changed(world.db, old, new, world.owner) is False
    # the date is the same
    assert await tn.notify_due_date_changed(world.db, new, new, world.emp_user) is False
    # it was put back before the message was sent
    world.db.tasks.update_one({"_id": old["_id"]}, {"$set": {"due_date": "2026-12-05"}})
    assert await tn.notify_due_date_changed(world.db, old, new, world.emp_user) is False
    assert stored(world, "task_due_changed") == []


async def test_a_date_adjusted_twice_in_a_row_is_reported_once_with_the_final_date(world, monkeypatch):
    monkeypatch.setattr(tn, "DUE_DEBOUNCE_SECONDS", 0.05)
    tid = add_task(world)
    first = world.db.tasks.find_one({"_id": ObjectId(tid)})
    mid = {**first, "due_date": "2026-12-07"}
    world.db.tasks.update_one({"_id": first["_id"]}, {"$set": {"due_date": "2026-12-09"}})   # where it finally ended up
    last = world.db.tasks.find_one({"_id": first["_id"]})
    sent = await asyncio.gather(
        tn.notify_due_date_changed(world.db, first, mid, world.emp_user),
        tn.notify_due_date_changed(world.db, mid, last, world.emp_user),
    )
    assert sorted(sent) == [False, True]
    (note,) = stored(world, "task_due_changed")
    assert note["message"].endswith("from 5 Dec 2026 to 9 Dec 2026.")


async def test_the_update_route_reports_a_changed_date_but_not_other_edits(world):
    tid = add_task(world)
    await tasks_api.update_task(tid, tasks_api.TaskUpdate(title="Renamed"), current_user=world.emp_user)
    await asyncio.sleep(0.05)
    assert stored(world, "task_due_changed") == [], "editing something else is not a date change"
    await tasks_api.update_task(tid, tasks_api.TaskUpdate(due_date="2026-12-12"), current_user=world.emp_user)
    await asyncio.sleep(0.1)
    (note,) = stored(world, "task_due_changed")
    assert note["user_id"] == world.owner_uid and "from 5 Dec 2026 to 12 Dec 2026" in note["message"]


def test_the_actors_name_falls_back_to_something_readable(world):
    assert tn.actor_of(world.db, person("x", "krisha.suchak@value-score.co.in")) == ("krisha.suchak@value-score.co.in", "x", "Krisha Suchak")
    assert tn.actor_of(world.db, SimpleNamespace(id=None, email=None))[2] == "Someone"
    assert tn.actor_of(world.db, person("emp-uid", world.emp))[2] == "Eve Employee"
