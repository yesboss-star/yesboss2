"""A task assignment reaches the assignee in Zoho Cliq from the ASSIGNER's own account (not the YesBoss bot).

Falls back to the bot card when the assigner has not connected Zoho / has not granted messaging / Zoho refuses.
"""
import asyncio
from datetime import datetime, timedelta

import pytest
from test_cliq_interaction import FakeDB, _task

from app.agents import task_interaction_agent as tia
from app.core.zoho import cliq as cliq_mod

SCOPE = "ZohoMail.tasks.ALL,ZohoCliq.Webhooks.CREATE,ZohoCliq.Users.READ"


class _Resp:
    def __init__(self, status=200, data=None):
        self.status_code = status
        self._data = data or {}
        self.text = ""

    def json(self):
        return self._data


class _Client:
    posts: list = []
    status = 200

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, json=None, headers=None):
        _Client.posts.append({"url": url, "json": json, "headers": headers})
        return _Resp(_Client.status, {"message_id": "m1"} if _Client.status == 200 else {})


def _db(*, sender_connected=True, scope=SCOPE):
    db = FakeDB()
    db.users.insert_one({"email": "krisha@x.com", "full_name": "Krisha Shah", "uid": "uid-krisha"})
    db.users.insert_one({"email": "prince@x.com", "full_name": "Prince Rao", "uid": "uid-prince"})
    if sender_connected:
        db.zoho_tokens.insert_one({
            "user_id": "uid-krisha", "email": "krisha@x.com", "org_id": "org1", "access_token": "krisha-token",
            "scope": scope, "expires_at": (datetime.utcnow() + timedelta(hours=1)).isoformat(),
        })
    db.tasks.insert_one({**_task("Update pricing page"), "due_date": "2026-12-10", "created_by": "uid-krisha"})
    return db


@pytest.fixture(autouse=True)
def _cliq(monkeypatch):
    _Client.posts, _Client.status = [], 200
    monkeypatch.setattr(cliq_mod.httpx, "AsyncClient", _Client)
    monkeypatch.setattr(cliq_mod.settings, "ZOHO_CLIQ_ENABLED", True)
    monkeypatch.setattr(cliq_mod.settings, "ZOHO_CLIQ_TEST_EMAILS", "")
    monkeypatch.setattr(cliq_mod.settings, "ZOHO_CLIQ_BOT_ID", "yesboss")
    cliq_mod._ZUID_CACHE.clear()
    bot = []

    async def send_card(self, to_email, title, text, task_id="", org_id=""):
        bot.append({"to": to_email, "title": title, "text": text})
        return {"chat_id": "bot-chat"}

    monkeypatch.setattr(cliq_mod.ZohoCliq, "send_card", send_card)
    return bot


def test_assignment_is_sent_from_the_assigners_account_not_the_bot(_cliq):
    db = _db()
    asyncio.run(tia.on_task_assigned(db, db.tasks.docs[0], "prince@x.com"))
    assert _cliq == []  # no bot card on top
    [post] = _Client.posts
    assert post["url"].endswith("/buddies/prince@x.com/message")
    assert post["headers"]["Authorization"] == "Zoho-oauthtoken krisha-token"  # Krisha's own token
    text = post["json"]["text"]
    assert "Update pricing page" in text and "assigned to you by Krisha Shah" in text
    assert "Deadline: 10 Dec 2026" in text and "/dashboard/task?task=t1" in text
    assert text.startswith("Hi Prince,")


def test_falls_back_to_the_bot_when_the_assigner_has_not_connected_zoho(_cliq):
    db = _db(sender_connected=False)
    asyncio.run(tia.on_task_assigned(db, db.tasks.docs[0], "prince@x.com"))
    assert _Client.posts == []
    [card] = _cliq
    assert card["to"] == "prince@x.com" and "Assigned by: Krisha Shah" in card["text"]


def test_falls_back_when_messaging_permission_was_not_granted(_cliq):
    db = _db(scope="ZohoMail.tasks.ALL,ZohoCalendar.event.ALL")
    asyncio.run(tia.on_task_assigned(db, db.tasks.docs[0], "prince@x.com"))
    assert _Client.posts == [] and len(_cliq) == 1


def test_falls_back_when_zoho_refuses_the_message(_cliq):
    db = _db()
    _Client.status = 403
    asyncio.run(tia.on_task_assigned(db, db.tasks.docs[0], "prince@x.com"))
    assert len(_Client.posts) == 1 and len(_cliq) == 1
    assert "Assigned by: Krisha Shah" in _cliq[0]["text"]


def test_assigning_to_yourself_is_not_messaged_as_yourself(_cliq):
    db = _db()
    asyncio.run(tia.on_task_assigned(db, db.tasks.docs[0], "krisha@x.com"))
    assert _Client.posts == [] and len(_cliq) == 1


def test_reassigner_overrides_the_original_creator(_cliq):
    db = _db()
    db.users.insert_one({"email": "dev@x.com", "full_name": "Dev Mehta", "uid": "uid-dev"})
    db.zoho_tokens.insert_one({
        "user_id": "uid-dev", "email": "dev@x.com", "org_id": "org1", "access_token": "dev-token",
        "scope": SCOPE, "expires_at": (datetime.utcnow() + timedelta(hours=1)).isoformat(),
    })
    asyncio.run(tia.on_task_assigned(db, db.tasks.docs[0], "prince@x.com", "dev@x.com"))
    [post] = _Client.posts
    assert post["headers"]["Authorization"] == "Zoho-oauthtoken dev-token"
    assert "assigned to you by Dev Mehta" in post["json"]["text"]


def test_task_with_no_known_assigner_uses_the_bot(_cliq):
    db = _db()
    db.tasks.docs[0].pop("created_by")
    asyncio.run(tia.on_task_assigned(db, db.tasks.docs[0], "prince@x.com"))
    assert _Client.posts == [] and len(_cliq) == 1
    assert "Assigned by" not in _cliq[0]["text"]


def test_no_deadline_is_stated_plainly():
    assert "no deadline set" in tia.assigned_by_you_text({"_id": "t9", "title": "X"}, "Krisha", "Prince Rao")


def test_allowlist_still_applies_to_the_recipient(monkeypatch):
    monkeypatch.setattr(cliq_mod.settings, "ZOHO_CLIQ_TEST_EMAILS", "someone@else.com")
    db = _db()
    assert asyncio.run(cliq_mod.ZohoCliq(db).send_as_user("krisha@x.com", "prince@x.com", "hi")) is None
    assert _Client.posts == []


def test_message_carries_the_task_details():
    task = {"_id": "t1", "title": "Set up call", "description": "Set up a call with Zoya today at 5:00 PM about YesBoss.",
            "due_date": "2026-12-05T23:59:59"}
    text = tia.assigned_by_you_text(task, "Krisha", "Prince Rao")
    assert "Details: Set up a call with Zoya today at 5:00 PM about YesBoss." in text
    assert "Deadline: 5 Dec 2026" in text and "11:59" not in text  # the end-of-day placeholder is not shown as a time


def test_a_real_deadline_time_is_shown_and_a_repeat_of_the_title_is_not():
    task = {"_id": "t1", "title": "Ship it", "description": "ship it", "due_date": "2026-12-05T17:00:00"}
    text = tia.assigned_by_you_text(task, "Krisha", "")
    assert "Deadline: 5 Dec 2026, 5:00 PM" in text and "Details:" not in text
    assert text.startswith("Hi, the task")
