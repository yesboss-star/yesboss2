"""A task given to several people: every person's own Zoho copy stays linked to it (offline)."""
import asyncio

import pytest
from bson import ObjectId

import app.api.tasks as tasks_api
import app.core.scheduler as scheduler
import app.core.zoho as zoho
import app.api.meetings as meetings


@pytest.fixture
def world(offline_db, monkeypatch):
    async def token_for(db, email, org_id=None):
        return f"tok-{email}"

    async def no_owner_token(self, user_id):
        return None

    async def create_copy(self, token, task_data):
        await asyncio.sleep(0.05)          # lets the two syncs overlap, as they do when run side by side
        return f"id-{token}"

    monkeypatch.setattr(meetings, "_resolve_token_for_email", token_for)
    monkeypatch.setattr(zoho.ZohoOAuth, "get_valid_token", no_owner_token)
    monkeypatch.setattr(zoho.ZohoMailTasks, "create_personal_task", create_copy)
    return offline_db


def add_task(w, emails, **extra):
    doc = {"organization_id": w.org, "title": "Shared work", "status": "pending", "assignee_id": list(emails),
           "assignee_email": emails[0], "due_date": "2026-12-03T23:59:59", **extra}
    return w.db.tasks.insert_one(doc).inserted_id


# ============================================================================================ saving each person's copy
async def test_two_syncs_of_one_task_at_the_same_time_keep_both_copies(world):
    w = world
    oid = add_task(w, [w.emp, w.mgr])
    base = w.db.tasks.find_one({"_id": oid})
    # one sync per person, started together: the way the Let's Talk assignment used to run them
    await asyncio.gather(
        tasks_api.sync_task_to_zoho(w.db, {**base, "assignee_id": [w.emp]}, w.org),
        tasks_api.sync_task_to_zoho(w.db, {**base, "assignee_id": [w.mgr]}, w.org),
    )
    saved = w.db.tasks.find_one({"_id": oid})
    assert saved["zoho_task_ids"] == {w.emp: f"id-tok-{w.emp}", w.mgr: f"id-tok-{w.mgr}"}, "one person's copy was forgotten"


async def test_one_sync_for_all_the_assignees_saves_every_copy(world):
    w = world
    oid = add_task(w, [w.emp, w.mgr])
    status = await tasks_api.sync_task_to_zoho(w.db, w.db.tasks.find_one({"_id": oid}), w.org)
    assert status == "synced"
    assert set(w.db.tasks.find_one({"_id": oid})["zoho_task_ids"]) == {w.emp, w.mgr}


def test_the_id_merge_keeps_what_is_saved_and_adds_the_new_ones(world):
    oid = add_task(world, [world.emp], zoho_task_ids={"a@x.test": "1"})
    doc = world.db.tasks.find_one({"_id": oid})
    assert tasks_api._merged_id_map(world.db, doc, "zoho_task_ids", {"b@x.test": "2"}) == {"a@x.test": "1", "b@x.test": "2"}
    # a task that is not in the database (or has no id yet) just gets the new ids
    assert tasks_api._merged_id_map(world.db, {"title": "x"}, "zoho_task_ids", {"b@x.test": "2"}) == {"b@x.test": "2"}


# ============================================================================================ the import from Zoho
@pytest.fixture
def pull(world, monkeypatch):
    seen = []

    async def get_valid_token(self, user_id):
        return "a-token"

    async def list_personal_tasks(self, token, since=None):
        return list(seen)

    async def no_notification(**kw):
        return None

    import app.core.notification_service as notifications

    monkeypatch.setattr(zoho.ZohoOAuth, "get_valid_token", get_valid_token)
    monkeypatch.setattr(zoho.ZohoMailTasks, "list_personal_tasks", list_personal_tasks)
    monkeypatch.setattr(notifications, "create_and_deliver", no_notification)
    world.db.zoho_tokens.insert_one({"user_id": "mgr-uid", "org_id": world.org, "scope": "ZohoMail.tasks.ALL"})
    world.seen = seen
    return world


async def test_the_other_assignees_copy_is_not_imported_as_a_new_task(pull):
    w = pull
    # two people, two Zoho copies: only the first copy's id is in zoho_personal_task_id
    add_task(w, [w.emp, w.mgr], zoho_personal_task_id="z1", zoho_task_ids={w.emp: "z1", w.mgr: "z2"})
    w.seen.append({"id": "z2", "title": "Shared work", "status": "Open", "dueDate": "03/12/2026"})
    await scheduler.sync_zoho_tasks()
    assert w.db.tasks.count_documents({}) == 1, "the second person's copy was imported as a duplicate task"


async def test_a_task_that_really_only_exists_in_zoho_is_still_imported(pull):
    w = pull
    add_task(w, [w.emp, w.mgr], zoho_personal_task_id="z1", zoho_task_ids={w.emp: "z1", w.mgr: "z2"})
    w.seen.append({"id": "z9", "title": "Made in Zoho", "status": "Open", "dueDate": ""})
    await scheduler.sync_zoho_tasks()
    assert [t["title"] for t in w.db.tasks.find({"source": "zoho_sync"})] == ["Made in Zoho"]


async def test_completing_the_other_assignees_copy_completes_the_task(pull):
    w = pull
    oid = add_task(w, [w.emp, w.mgr], zoho_personal_task_id="z1", zoho_task_ids={w.emp: "z1", w.mgr: "z2"})
    # the SECOND person ticks their Zoho To-Do: that used to be ignored because only the first copy was matched to the task
    w.seen.append({"id": "z2", "title": "Shared work", "status": "Completed", "dueDate": ""})
    await scheduler.sync_zoho_tasks()
    assert w.db.tasks.find_one({"_id": oid})["status"] == "completed"
    assert w.db.tasks.count_documents({}) == 1


async def test_an_open_copy_does_not_reopen_a_task_the_other_assignee_finished(pull):
    w = pull
    oid = add_task(w, [w.emp, w.mgr], status="completed", zoho_personal_task_id="z1", zoho_task_ids={w.emp: "z1", w.mgr: "z2"})
    # Zoho reports every open to-do as "In Progress"; the first person's copy is still open
    w.seen.append({"id": "z1", "title": "Shared work", "status": "In Progress", "dueDate": ""})
    await scheduler.sync_zoho_tasks()
    assert w.db.tasks.find_one({"_id": oid})["status"] == "completed"


async def test_a_finished_zoho_todo_that_yesboss_never_had_is_not_imported(pull):
    w = pull
    w.seen.append({"id": "z77", "title": "Old finished to-do", "status": "Completed", "dueDate": ""})
    await scheduler.sync_zoho_tasks()
    assert w.db.tasks.count_documents({}) == 0


async def test_zoho_completion_does_not_downgrade_an_approved_task(pull):
    w = pull
    oid = add_task(w, [w.emp], status="approved", zoho_personal_task_id="z1", zoho_task_ids={w.emp: "z1"})
    w.seen.append({"id": "z1", "title": "Shared work", "status": "Completed", "dueDate": ""})
    await scheduler.sync_zoho_tasks()
    assert w.db.tasks.find_one({"_id": oid})["status"] == "approved"


async def test_list_personal_tasks_asks_zoho_for_closed_tasks_too(monkeypatch):
    calls = []

    class Resp:
        status_code = 200

        def __init__(self, tasks):
            self._tasks = tasks

        def json(self):
            return {"data": {"tasks": self._tasks}}

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, headers=None):
            calls.append(url)
            if "status=closed" in url:
                return Resp([{"id": "c1", "status": "Completed", "modifiedTime": "2026-12-08T10:53:49+05:30"}])
            return Resp([{"id": "o1", "status": "In Progress", "modifiedTime": "2026-12-08T10:00:00+05:30"}])

    import app.core.zoho.mail_tasks as mail_tasks

    monkeypatch.setattr(mail_tasks.httpx, "AsyncClient", Client)
    got = await zoho.ZohoMailTasks(None).list_personal_tasks("tok", since="2000-01-01T00:00:00+05:30")
    assert [t["id"] for t in got] == ["o1", "c1"]
    assert any("status=closed" in u for u in calls) and any("status=closed" not in u for u in calls)


async def test_an_open_zoho_todo_leaves_a_pending_task_pending(pull):
    w = pull
    oid = add_task(w, [w.emp], status="pending", zoho_personal_task_id="z1", zoho_task_ids={w.emp: "z1"})
    # Zoho reports every open to-do, touched or not, as "In Progress"
    w.seen.append({"id": "z1", "title": "Shared work", "status": "In Progress", "dueDate": ""})
    await scheduler.sync_zoho_tasks()
    assert w.db.tasks.find_one({"_id": oid})["status"] == "pending"


async def test_an_open_zoho_todo_does_not_change_a_task_marked_blocked_in_yesboss(pull):
    w = pull
    oid = add_task(w, [w.emp], status="blocked", zoho_personal_task_id="z1", zoho_task_ids={w.emp: "z1"})
    w.seen.append({"id": "z1", "title": "Shared work", "status": "In Progress", "dueDate": ""})
    await scheduler.sync_zoho_tasks()
    assert w.db.tasks.find_one({"_id": oid})["status"] == "blocked"


async def test_a_title_changed_in_zoho_still_reaches_the_task(pull):
    w = pull
    oid = add_task(w, [w.emp], zoho_personal_task_id="z1", zoho_task_ids={w.emp: "z1"})
    w.seen.append({"id": "z1", "title": "Renamed in Zoho", "status": "In Progress", "dueDate": ""})
    await scheduler.sync_zoho_tasks()
    task = w.db.tasks.find_one({"_id": oid})
    assert task["title"] == "Renamed in Zoho" and task["status"] == "pending"
