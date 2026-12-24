"""Every Zoho page is read, and many late tasks make one reminder per person."""
from datetime import datetime, timedelta

import pytest

import app.core.scheduler as sched
import app.core.zoho.mail_tasks as mail_tasks
from tests.test_scheduler_reminders import add_task, iso, notifs, settle


def fake_zoho(monkeypatch, total, page=200, fail_from=None):
    """A Zoho that hands out at most `page` open tasks a call, whatever limit is asked for."""
    rows = [{"id": str(i), "modifiedTime": "2026-12-01T00:00:00+05:30"} for i in range(total)]

    class Resp:
        def __init__(self, status, batch):
            self.status_code = status
            self._batch = batch

        def json(self):
            return {"data": {"tasks": self._batch}}

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, headers=None):
            if "status=closed" in url:
                return Resp(200, [])
            start = int(url.split("from=")[1].split("&")[0])
            if fail_from is not None and start >= fail_from:
                return Resp(500, [])
            return Resp(200, rows[start:start + page])

    monkeypatch.setattr(mail_tasks.httpx, "AsyncClient", Client)


@pytest.mark.parametrize("page", [200, 50])
async def test_every_page_is_read(monkeypatch, page):
    fake_zoho(monkeypatch, total=453, page=page)
    got = await mail_tasks.ZohoMailTasks(None).list_personal_tasks("tok")
    assert [t["id"] for t in got] == [str(i) for i in range(453)]


async def test_a_failed_page_is_reported_with_what_was_read(monkeypatch):
    fake_zoho(monkeypatch, total=453, fail_from=200)
    with pytest.raises(mail_tasks.ZohoTasksIncomplete) as err:
        await mail_tasks.ZohoMailTasks(None).list_personal_tasks("tok")
    assert len(err.value.tasks) == 200


async def test_many_overdue_tasks_make_one_reminder(offline_db):
    o = offline_db
    for i in range(30):
        add_task(o, f"late {i}", iso(datetime.utcnow() - timedelta(days=3)))
    await sched.check_deadline_reminders()
    await sched.check_deadline_reminders()
    await settle()
    sent = notifs(o.db, type="task_deadline")
    assert [n["title"] for n in sent] == ["30 tasks are overdue"]
    assert "and 24 more" in sent[0]["message"]
    assert not o.mail  # account holders are not emailed task reminders
    assert o.db.tasks.count_documents({"overdue_notified": True}) == 30


async def test_many_tasks_due_soon_make_one_reminder(offline_db):
    o = offline_db
    for i in range(4):
        add_task(o, f"soon {i}", iso(datetime.utcnow() + timedelta(hours=12)))
    await sched.check_deadline_reminders()
    await settle()
    assert len(notifs(o.db, title="4 tasks are due tomorrow")) == 1
    assert not notifs(o.db, title="Task Due Tomorrow")
