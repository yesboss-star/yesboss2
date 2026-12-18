"""A task assignment, and the deadline reminders after it, reach the assignee in Zoho Cliq from the ASSIGNER's own account.

The assignment falls back to a plain YesBoss bot message when the assigner has not connected Zoho / has not granted
messaging / Zoho refuses. Reminders are only sent from the assigner's account, at working hours, once each.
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

    async def send_dm(self, to_email, text, buttons=None, org_id=""):
        bot.append({"to": to_email, "text": text, "buttons": buttons})
        return {"chat_id": "bot-chat"}

    monkeypatch.setattr(cliq_mod.ZohoCliq, "send_dm", send_dm)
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
    task = db.tasks.docs[0]
    assert task["cliq_assigned_by"] == "krisha@x.com" and task["cliq_assigned_at"]   # reminders go out from the same account


def test_falls_back_to_the_bot_when_the_assigner_has_not_connected_zoho(_cliq):
    db = _db(sender_connected=False)
    asyncio.run(tia.on_task_assigned(db, db.tasks.docs[0], "prince@x.com"))
    assert _Client.posts == []
    [card] = _cliq
    assert card["to"] == "prince@x.com" and "Assigned by: Krisha Shah" in card["text"]
    assert card["buttons"] is None and "Deadline" not in card["text"] and "Due: 10 Dec 2026" in card["text"]
    assert "cliq_assigned_by" not in db.tasks.docs[0]   # nothing was sent from the assigner, so no reminders from them either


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


# ── reminders from the assigner's account ───────────────────────────────────

NOW = datetime(2026, 12, 8, 6, 0, 0)   # 11:30 IST: inside working hours


def _assigned_db(due_in_hours, *, status="pending", assigned_hours_ago=48, **task_extra):
    db = _db()
    db.tasks.docs[0].update({
        "assignee_id": ["prince@x.com"], "status": status, "cliq_assigned_by": "krisha@x.com",
        "cliq_assigned_at": NOW - timedelta(hours=assigned_hours_ago),
        "due_date": (NOW + timedelta(hours=due_in_hours)).isoformat(), **task_extra,
    })
    return db


def _remind(db, now=NOW):
    from app.core import scheduler

    asyncio.run(scheduler.check_personal_reminders(db, now_utc=now))


def test_a_reminder_comes_from_the_assigner_once_when_the_deadline_is_near(_cliq):
    db = _assigned_db(20)
    _remind(db)
    [post] = _Client.posts
    assert post["url"].endswith("/buddies/prince@x.com/message")
    assert post["headers"]["Authorization"] == "Zoho-oauthtoken krisha-token"
    assert "reminder" in post["json"]["text"] and "is due soon" in post["json"]["text"]
    assert "/dashboard/task?task=t1" in post["json"]["text"]
    assert _cliq == []   # never the bot
    _remind(db, NOW + timedelta(hours=1))
    assert len(_Client.posts) == 1   # once per milestone


def test_an_overdue_task_gets_one_overdue_reminder_and_old_ones_are_left_alone(_cliq):
    db = _assigned_db(-30)
    _remind(db)
    [post] = _Client.posts
    assert "is overdue" in post["json"]["text"]
    stale = _assigned_db(-24 * 8)
    _Client.posts.clear()
    _remind(stale)
    assert _Client.posts == []   # a week past the deadline is the owner's escalation, not a nudge from the assigner


def test_no_reminders_outside_working_hours(_cliq):
    db = _assigned_db(20)
    _remind(db, datetime(2026, 12, 8, 20, 0, 0))   # 01:30 IST
    assert _Client.posts == []
    _remind(db)   # the next morning's pass still sends it, because nothing was marked as sent
    assert len(_Client.posts) == 1


def test_no_reminder_for_a_task_that_is_done_far_off_or_was_just_assigned(_cliq):
    _remind(_assigned_db(20, status="completed"))
    _remind(_assigned_db(24 * 5))
    _remind(_assigned_db(20, assigned_hours_ago=2))
    assert _Client.posts == []


def test_no_reminder_unless_the_assignment_came_from_the_assigners_account(_cliq):
    db = _assigned_db(20)
    db.tasks.docs[0].pop("cliq_assigned_by")
    _remind(db)
    assert _Client.posts == []


def test_an_assigner_can_switch_reminders_off(_cliq):
    db = _assigned_db(20)
    db.notification_preferences.insert_one(
        {"user_id": "uid-krisha", "organization_id": "org1", "cliq": {"reminders_as_me": False}}
    )
    _remind(db)
    assert _Client.posts == []
    assert tia.personal_reminders_cover(db, db.tasks.docs[0]) is False   # so the bot keeps sending its own reminder instead


def test_when_reminders_come_from_a_person_the_bot_does_not_repeat_them():
    db = _assigned_db(20)
    assert tia.personal_reminders_cover(db, db.tasks.docs[0]) is True
    db.tasks.docs[0].pop("cliq_assigned_by")
    assert tia.personal_reminders_cover(db, db.tasks.docs[0]) is False


# ── a short, tidy message: a hint of the details, and a labelled link instead of a bare address ──────
LONG = ("Work through the 5 open items from the 16 Dec Yes Boss MOM: (1) Align Roger and Let's Talk so they don't feel like "
        "two separate chatbots; (2) Make the dashboard actionable with a Let's Talk button plus suggested actions; (3) Goals first.")


def test_the_details_are_a_hint_on_one_line_not_the_whole_description():
    task = {"_id": "t1", "title": "Close 5 open items", "description": LONG, "due_date": "2026-12-22T23:59:59"}
    text = tia.assigned_by_you_text(task, "Jahira", "Krisha")
    details = [line for line in text.splitlines() if line.startswith("Details: ")]
    assert len(details) == 1 and len(details[0]) <= len("Details: ") + tia.DETAIL_LIMIT and details[0].endswith("…")
    assert text.count("\n") == 3                      # greeting, details, deadline, link: four short lines


def test_a_cliq_person_gets_a_labelled_link_and_no_bare_address():
    text = tia.assigned_by_you_text({"_id": "t1", "title": "X"}, "Krisha", "Prince")
    last = text.splitlines()[-1]
    assert last.startswith("[Open task in YesBoss](") and last.endswith("/dashboard/task?task=t1)")
    assert "Open it in YesBoss" not in text


def test_a_google_person_gets_the_link_in_google_chat_form():
    text = tia.assigned_by_you_text({"_id": "t1", "title": "X"}, "Krisha", "Prince", "google")
    last = text.splitlines()[-1]
    assert last.startswith("<") and last.endswith("|Open task in YesBoss>") and "/dashboard/task?task=t1|" in last


def test_reminders_and_the_bot_message_use_the_same_labelled_link():
    task = {"_id": "t1", "title": "X", "due_date": "2026-12-05T23:59:59"}
    assert tia.reminder_text(task, "Prince Rao", "overdue").splitlines()[-1].startswith("[Update its status in YesBoss](")
    assert tia.reminder_text(task, "Prince Rao", "due_soon", "google").splitlines()[-1].endswith("|Update its status in YesBoss>")
    assert tia._bot_assignment_text(task, "Krisha").splitlines()[-1].startswith("[Open task in YesBoss](")


def test_the_assignment_is_written_for_the_chat_app_it_goes_to(monkeypatch):
    seen = {}

    async def fake_send(db, sender, to_email, text):
        seen["text"] = text
        return {"provider": "google", "chat_id": "c", "message_id": "m"}

    import app.core.channel_router as router
    monkeypatch.setattr(router, "send_personal_chat", fake_send)
    monkeypatch.setattr(router, "provider_for", lambda db, who: "google")
    db = _db()
    sent, *_ = asyncio.run(tia._send_as_assigner(db, {"_id": "t1", "title": "X"}, "prince@x.com", "krisha@x.com"))
    assert sent and seen["text"].splitlines()[-1].endswith("|Open task in YesBoss>")
