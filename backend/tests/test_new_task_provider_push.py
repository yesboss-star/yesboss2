"""Every way of creating a task for someone puts it in their own Google Tasks (or Zoho To-Do) when they connected one."""
import asyncio
import gc
from datetime import datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from app.api import goals as goals_api
from app.api import strategy_chat
from app.api.tasks import push_new_task_to_providers
from app.core.google import gmail_tasks

G = "gee@gmail.com"


class FakeGoogle:
    """Stands in for Google's Tasks server and keeps what was asked of it."""
    posts: list = []

    def __init__(self, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def request(self, method, url, headers=None, **kw):
        path = url.replace(gmail_tasks.TASKS_API_URL, "")
        if method == "GET":
            return httpx.Response(200, json={"items": []})
        if path == "/users/@me/lists":
            return httpx.Response(200, json={"id": "LIST1"})
        FakeGoogle.posts.append(kw.get("json"))
        return httpx.Response(200, json={"id": f"GT{len(FakeGoogle.posts)}"})


@pytest.fixture
def world(offline_db, monkeypatch):
    o = offline_db
    FakeGoogle.posts = []
    monkeypatch.setattr(gmail_tasks.httpx, "AsyncClient", FakeGoogle)
    o.db.users.insert_one({"uid": "g-uid", "email": G, "role": "employee", "organization_id": o.org})
    o.db.google_tokens.insert_one({"user_id": "g-uid", "email": G, "access_token": "t", "refresh_token": "r",
                                   "expires_at": (datetime.utcnow() + timedelta(hours=1)).isoformat()})
    owner = SimpleNamespace(id=o.owner_uid, uid=o.owner_uid, email=o.owner_email, custom_claims={})

    async def allowed(*a, **k):
        return None

    monkeypatch.setattr(goals_api, "assert_goal_access", allowed)
    yield o, owner
    # The background work creates AI clients that are cleaned up lazily; collecting them here keeps that cleanup from
    # landing in the middle of the next test's fixture, which walks every loaded module.
    gc.collect()


def run(coro):
    async def wrapper():
        out = await coro
        await asyncio.sleep(0.4)   # the push runs in the background
        return out

    return asyncio.run(wrapper())


def titles():
    return [p["title"] for p in FakeGoogle.posts]


def test_tasks_generated_from_a_goal_reach_the_assignees_google_tasks(world, monkeypatch):
    o, owner = world
    gid = o.db.goals.insert_one({"title": "Grow sales", "organization_id": o.org, "assignee_id": [G], "reviewer_id": []}).inserted_id

    async def fake_ai(goal_title, goal_description, count):
        return [{"title": "Call 10 leads", "description": "", "priority": "medium"}]

    monkeypatch.setattr("app.core.intelligence.generate_tasks_from_goal", fake_ai)
    out = run(goals_api.generate_tasks_from_goal(SimpleNamespace(goal_id=str(gid), count=1), owner))
    assert len(out["tasks"]) == 1
    assert titles() == ["Call 10 leads"]
    saved = o.db.tasks.find_one({"title": "Call 10 leads"})
    assert saved["google_sync_status"] == "synced" and saved["google_task_ids"] == {G: "GT1"}


def test_tasks_made_from_suggestions_reach_google_tasks(world):
    o, owner = world
    gid = o.db.goals.insert_one({"title": "Grow sales", "organization_id": o.org, "assignee_id": [G], "reviewer_id": []}).inserted_id
    req = SimpleNamespace(goal_id=str(gid), tasks=[{"title": "Book the demo", "description": "x", "priority": "high"}])
    run(goals_api.create_tasks_from_suggestions(req, owner))
    assert titles() == ["Book the demo"]
    assert o.db.tasks.find_one({"title": "Book the demo"})["google_task_id"] == "GT1"


def test_a_delegated_task_reaches_google_tasks_with_its_due_date(world):
    o, owner = world
    due = (datetime.utcnow() + timedelta(days=4)).date().isoformat()
    req = strategy_chat.DelegateRequest(goal_title="Send the quote", assignee_email=G, due_date=due, organization_id=o.org)
    run(strategy_chat.delegate_task(req, owner))
    assert titles() == ["Execute: Send the quote"]
    assert FakeGoogle.posts[0]["due"] == f"{due}T00:00:00Z"
    assert o.db.tasks.find_one({"title": "Execute: Send the quote"})["google_sync_status"] == "synced"


def test_a_task_with_nobody_assigned_is_not_pushed(world):
    o, _ = world
    run(_push({"title": "Nobody's", "organization_id": o.org, "status": "pending"}, o))
    assert FakeGoogle.posts == []


def test_a_person_connected_to_nothing_gets_a_no_connection_record_and_no_google_call(world):
    o, _ = world
    o.db.google_tokens.delete_many({})
    tid = o.db.tasks.insert_one({"title": "Unconnected", "organization_id": o.org, "status": "pending", "assignee_id": [G]}).inserted_id
    run(_push({"_id": str(tid), "title": "Unconnected", "organization_id": o.org, "status": "pending", "assignee_id": [G]}, o))
    assert FakeGoogle.posts == []
    saved = o.db.tasks.find_one({"_id": tid})
    assert saved["google_sync_status"] == "no_connection" and "no connected Google token" in saved["google_sync_error"]


async def _push(doc, o):
    push_new_task_to_providers(o.db, doc, o.org)
