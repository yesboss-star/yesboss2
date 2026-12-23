"""A first Zoho sync must not send one e-mail per imported task."""
import asyncio

from app.core import notification_service
from app.core.scheduler import announce_zoho_imports


def announce(monkeypatch, count):
    sent = []

    async def fake(**kwargs):
        sent.append(kwargs)

    monkeypatch.setattr(notification_service, "create_and_deliver", fake)
    tasks = [{"_id": f"id{i}", "title": f"task {i}"} for i in range(count)]
    asyncio.run(announce_zoho_imports("uid", "org1", tasks))
    return sent


def test_nothing_imported_sends_nothing(monkeypatch):
    assert announce(monkeypatch, 0) == []


def test_one_task_names_the_task(monkeypatch):
    (note,) = announce(monkeypatch, 1)
    assert "task 0" in note["message"] and note["link"] == "/tasks/id0"


def test_many_tasks_make_one_summary(monkeypatch):
    (note,) = announce(monkeypatch, 55)
    assert note["title"] == "55 Tasks from Zoho Sync" and note["message"].endswith("and 50 more")
