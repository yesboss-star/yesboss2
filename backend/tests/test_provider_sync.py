"""Getting tasks into people's own To-Do lists: tasks that gave up are retried, and people who are not connected are told how."""
import httpx
import pytest
from bson import ObjectId

import app.core.provider_sync as ps
from app.core.zoho.mail_tasks import ZohoMailTasks

EMP = "emp@test.local"
MGR = "mgr@test.local"


@pytest.fixture
def world(offline_db):
    ps._last_sweep.clear()
    return offline_db


def add(w, email=EMP, status="pending", sync="error", attempts=5, **extra):
    doc = {"organization_id": w.org, "title": "T", "status": status, "assignee_id": [email], "assignee_email": email,
           "zoho_sync_status": sync, "zoho_sync_attempts": attempts, "zoho_sync_error": "Max retry attempts reached", **extra}
    return w.db.tasks.insert_one(doc).inserted_id


def state(w, oid):
    t = w.db.tasks.find_one({"_id": oid})
    return t["zoho_sync_status"], t["zoho_sync_attempts"], t["zoho_sync_error"]


# ============================================================================================ reopening
def test_connecting_gives_the_persons_open_tasks_a_fresh_start_and_nothing_else(world):
    mine_error, mine_pending = add(world), add(world, sync="pending", attempts=2, zoho_sync_error="no connected Zoho token")
    synced, done = add(world, sync="synced", attempts=0, zoho_sync_error=""), add(world, status="completed")
    other_person = add(world, email=MGR)
    assert ps.reopen_failed_syncs(world.db, "zoho", email="EMP@test.local") == 2          # the match ignores letter case
    assert state(world, mine_error) == ("pending", 0, "") and state(world, mine_pending) == ("pending", 0, "")
    assert state(world, synced)[0] == "synced"
    assert state(world, done) == ("error", 5, "Max retry attempts reached"), "finished work is not pushed into their To-Do"
    assert state(world, other_person)[1] == 5, "someone else's task is untouched"


def test_google_and_zoho_are_tracked_separately_and_an_unknown_provider_is_refused(world):
    oid = world.db.tasks.insert_one({"organization_id": world.org, "status": "pending", "assignee_id": [EMP], "google_sync_status": "error",
                                     "google_sync_attempts": 5, "zoho_sync_status": "error", "zoho_sync_attempts": 5}).inserted_id
    assert ps.reopen_failed_syncs(world.db, "google", email=EMP) == 1
    task = world.db.tasks.find_one({"_id": oid})
    assert (task["google_sync_status"], task["google_sync_attempts"]) == ("pending", 0)
    assert (task["zoho_sync_status"], task["zoho_sync_attempts"]) == ("error", 5)
    with pytest.raises(ValueError):
        ps.reopen_failed_syncs(world.db, "microsoft", email=EMP)


async def test_the_daily_sweep_reopens_only_open_capped_tasks_of_connected_people(world):
    capped_connected = add(world)
    capped_not_connected = add(world, email=MGR)
    completed = add(world, status="completed")
    still_trying = add(world, attempts=2, sync="pending")

    async def resolve(db, email, org_id):
        return "a-token" if email == EMP else None

    assert await ps.sweep_capped_tasks(world.db, "zoho", resolve) == 1
    assert state(world, capped_connected) == ("pending", 0, "")
    assert state(world, capped_not_connected)[1] == 5, "no connection yet: reopening would only fail again"
    assert state(world, completed)[1] == 5 and state(world, still_trying)[1] == 2
    # once a day: a second sweep right away does nothing, unless it is forced
    add(world)
    assert await ps.sweep_capped_tasks(world.db, "zoho", resolve) == 0
    assert await ps.sweep_capped_tasks(world.db, "zoho", resolve, force=True) == 1


async def test_a_failing_token_lookup_does_not_stop_the_sweep(world):
    broken, fine = add(world, email="broken@test.local"), add(world)

    async def resolve(db, email, org_id):
        if email.startswith("broken"):
            raise RuntimeError("lookup failed")
        return "a-token"

    assert await ps.sweep_capped_tasks(world.db, "zoho", resolve) == 1
    assert state(world, fine)[0] == "pending" and state(world, broken)[0] == "error"


# ============================================================================================ telling people how to connect
def test_a_person_with_no_connection_is_told_how_and_a_connected_person_is_not(world):
    world.db.users.insert_one({"uid": "uid-x", "email": "nobody@test.local"})
    assert ps.has_todo_connection(world.db, "nobody@test.local") is False
    hint = ps.connect_hint(world.db, "nobody@test.local")
    assert "connect your account" in hint and hint.endswith("/dashboard/profile?section=integrations")
    # connected through Zoho (token keyed by the person's user id), or through Google (matched by the token's email)
    world.db.zoho_tokens.insert_one({"user_id": "emp-uid", "email": "emp@test.local"})
    world.db.google_tokens.insert_one({"user_id": "g-1", "email": "Mgr@Test.Local"})
    assert ps.has_todo_connection(world.db, EMP) and ps.connect_hint(world.db, EMP) == ""
    assert ps.has_todo_connection(world.db, MGR) and ps.connect_hint(world.db, MGR) == ""
    assert ps.has_todo_connection(world.db, "") is False


async def test_the_cliq_assignment_message_carries_the_connect_hint_only_when_needed(world, monkeypatch):
    import app.core.zoho.cliq as cliq
    from app.agents.task_interaction_agent import on_task_assigned

    sent = []

    class FakeCliq:
        def __init__(self, db):
            pass

        async def send_card(self, email, title, prompt, task_id="", org_id=""):
            sent.append((email, prompt))
            return {"chat_id": "c"}

    monkeypatch.setattr(cliq, "ZohoCliq", FakeCliq)
    world.db.zoho_tokens.insert_one({"user_id": "emp-uid", "email": EMP})
    for email in (EMP, MGR):
        task = {"_id": ObjectId(), "organization_id": world.org, "title": "Write the plan", "due_date": "2026-12-09", "assignee_id": [email]}
        await on_task_assigned(world.db, task, email)
    prompts = dict(sent)
    assert "connect your account" not in prompts[EMP] and "Due: 2026-12-09" in prompts[EMP]
    assert "connect your account" in prompts[MGR] and "Due: 2026-12-09" in prompts[MGR]


# ============================================================================================ the Zoho group that could never be created
class FakeResponse:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


def fake_http(monkeypatch, groups):
    calls = []

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **kw):
            calls.append(("GET", url))
            return FakeResponse(200, {"data": {"groups": groups}})

        async def post(self, url, **kw):
            calls.append(("POST", url))
            return FakeResponse(404, {})

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    return calls


async def test_the_zoho_group_lookup_no_longer_tries_an_endpoint_that_answers_404(world, monkeypatch):
    calls = fake_http(monkeypatch, [])
    assert await ZohoMailTasks(world.db).ensure_group("Value Score", "tok") is None
    assert [method for method, _ in calls] == ["GET"], "nothing is posted: that endpoint adds a task to a group, it cannot create one"


async def test_an_existing_zoho_group_is_still_used(world, monkeypatch):
    fake_http(monkeypatch, [{"id": 77, "name": "YesBoss - Value Score"}])
    assert await ZohoMailTasks(world.db).ensure_group("Value Score", "tok") == 77
