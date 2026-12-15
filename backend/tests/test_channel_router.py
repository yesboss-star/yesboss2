"""Zoho people get Zoho's apps (Cliq), Google people get Google's (Chat); nobody is sent to the other one's."""
import asyncio
from datetime import datetime, timedelta

import httpx
import pytest

from app.agents import task_interaction_agent as tia
from app.core import channel_router as router
from app.core.config import settings
from app.core.google import gchat as gchat_mod
from app.core.google.base import FULL_SCOPE, SCOPE_CHAT_MESSAGES, SCOPE_CHAT_SPACES, GoogleOAuth, requested_scope
from app.core.google.gchat import GoogleChat
from app.core.notification_service import create_and_deliver
from app.core.zoho.cliq import ZohoCliq

_REAL_SEND = GoogleChat.send_as_user   # the shared fixture replaces it with a recorder; the HTTP tests need the real one
G_EMAIL, Z_EMAIL, N_EMAIL = "gee@gmail.com", "zed@zoho.test", "nobody@x.com"
CHAT_SCOPES = f"{FULL_SCOPE} {SCOPE_CHAT_MESSAGES} {SCOPE_CHAT_SPACES}"


def connect(db, org, email, uid, provider, scope=""):
    db.users.update_one({"uid": uid}, {"$set": {"uid": uid, "email": email, "role": "employee", "organization_id": org}}, upsert=True)
    db[f"{provider}_tokens"].insert_one({"user_id": uid, "email": email, "access_token": "t", "refresh_token": "r",
                                          "expires_at": (datetime.utcnow() + timedelta(hours=1)).isoformat(), "scope": scope})


@pytest.fixture
def world(offline_db, monkeypatch):
    o = offline_db
    db = o.db
    connect(db, o.org, G_EMAIL, "g-uid", "google")
    connect(db, o.org, Z_EMAIL, "z-uid", "zoho")
    db.users.insert_one({"uid": "n-uid", "email": N_EMAIL, "role": "employee", "organization_id": o.org})
    monkeypatch.setattr(settings, "ZOHO_CLIQ_ENABLED", True)
    sent = {"dm": [], "cliq_user": [], "gchat": []}

    async def dm(self, to, text, buttons=None, org_id=""):
        sent["dm"].append(to)
        return {"chat_id": "c", "message_id": "m"}

    async def cliq_as_user(self, sender, to, text):
        if not self._sender_token_doc(sender):   # like the real one: only a person who connected Zoho can send as themselves
            return None
        sent["cliq_user"].append((sender, to))
        return {"chat_id": "c", "message_id": "m"}

    async def gchat_as_user(self, sender, to, text):
        if not self.can_send_as(sender):   # like the real one: Chat on, and the sender granted the Chat permission
            return None
        sent["gchat"].append((sender, to, text))
        return {"chat_id": "spaces/S", "message_id": "spaces/S/messages/1"}

    monkeypatch.setattr(ZohoCliq, "send_dm", dm)
    monkeypatch.setattr(ZohoCliq, "send_as_user", cliq_as_user)
    monkeypatch.setattr(GoogleChat, "send_as_user", gchat_as_user)
    return o, sent


# ------------------------------------------------------------------ who uses which
def test_provider_follows_what_the_person_connected(world):
    o, _ = world
    assert router.provider_for(o.db, G_EMAIL) == "google"
    assert router.provider_for(o.db, "GEE@gmail.com") == "google"
    assert router.provider_for(o.db, "g-uid") == "google"
    assert router.provider_for(o.db, Z_EMAIL) == "zoho"
    assert router.provider_for(o.db, N_EMAIL) is None
    assert router.provider_for(o.db, "") is None and router.provider_for(None, G_EMAIL) is None


def test_someone_with_both_is_treated_as_zoho(world):
    o, _ = world
    connect(o.db, o.org, G_EMAIL, "g-uid", "zoho")
    assert router.provider_for(o.db, G_EMAIL) == "zoho"


def test_cliq_is_for_zoho_people_and_unconnected_people_only(world):
    o, _ = world
    assert router.use_cliq(o.db, G_EMAIL) is False
    assert router.use_cliq(o.db, Z_EMAIL) is True and router.use_cliq(o.db, N_EMAIL) is True


# ------------------------------------------------------------------ system notifications (daily follow-up etc.)
@pytest.mark.parametrize("who, expect_cliq", [(G_EMAIL, False), (Z_EMAIL, True), (N_EMAIL, True)])
def test_the_cliq_bot_is_not_used_for_a_google_person(world, who, expect_cliq):
    o, sent = world

    async def run():
        await create_and_deliver(user_id=who, org_id=o.org, type="task_deadline", title="T", message="m", email=who)
        await asyncio.sleep(0.2)

    asyncio.run(run())
    assert (who in sent["dm"]) is expect_cliq
    assert o.db.notifications.count_documents({}) == 1      # the in-app notification is there either way


# ------------------------------------------------------------------ task assigned
def new_task(o, assignee):
    tid = o.db.tasks.insert_one({"organization_id": o.org, "title": "Send the quote", "status": "pending", "assignee_email": assignee,
                                 "created_by": o.owner_uid, "due_date": (datetime.utcnow() + timedelta(days=3)).isoformat()}).inserted_id
    return o.db.tasks.find_one({"_id": tid})


def test_a_google_assignee_gets_the_message_in_google_chat_from_the_assigner(world, monkeypatch):
    o, sent = world
    monkeypatch.setattr(settings, "GOOGLE_CHAT_ENABLED", True)
    connect(o.db, o.org, o.owner_email, o.owner_uid, "google", CHAT_SCOPES)
    task = new_task(o, G_EMAIL)
    assert asyncio.run(tia.on_task_assigned(o.db, task, G_EMAIL, o.owner_uid)) == "assigner"
    assert [(s, t) for s, t, _ in sent["gchat"]] == [(o.owner_email, G_EMAIL)]
    assert "Send the quote" in sent["gchat"][0][2]
    assert sent["cliq_user"] == [] and sent["dm"] == []
    saved = o.db.tasks.find_one({"_id": task["_id"]})
    assert saved["chat_provider"] == "google" and saved["cliq_assigned_by"] == o.owner_email


def test_a_google_assignee_is_never_sent_a_cliq_bot_message_when_chat_is_not_possible(world):
    o, sent = world   # Google Chat is off, so nothing personal can go out
    task = new_task(o, G_EMAIL)
    assert asyncio.run(tia.on_task_assigned(o.db, task, G_EMAIL, o.owner_uid)) is None
    assert sent == {"dm": [], "cliq_user": [], "gchat": []}
    assert "cliq_assigned_by" not in o.db.tasks.find_one({"_id": task["_id"]})


def test_a_zoho_assignee_still_gets_cliq(world):
    o, sent = world
    connect(o.db, o.org, o.owner_email, o.owner_uid, "zoho", "ZohoCliq.webhooks.CREATE")
    task = new_task(o, Z_EMAIL)
    assert asyncio.run(tia.on_task_assigned(o.db, task, Z_EMAIL, o.owner_uid)) == "assigner"
    assert sent["cliq_user"] == [(o.owner_email, Z_EMAIL)] and sent["gchat"] == []
    assert o.db.tasks.find_one({"_id": task["_id"]})["chat_provider"] == "zoho"


def test_an_unconnected_assignee_keeps_the_cliq_bot(world):
    o, sent = world
    task = new_task(o, N_EMAIL)
    assert asyncio.run(tia.on_task_assigned(o.db, task, N_EMAIL, o.owner_uid)) == "bot"
    assert sent["dm"] == [N_EMAIL] and sent["gchat"] == []


def test_a_reminder_to_a_google_person_goes_out_in_google_chat(world, monkeypatch):
    o, sent = world
    monkeypatch.setattr(settings, "GOOGLE_CHAT_ENABLED", True)
    connect(o.db, o.org, o.owner_email, o.owner_uid, "google", CHAT_SCOPES)
    task = {"title": "Send the quote", "due_date": datetime.utcnow().isoformat(), "cliq_assigned_by": o.owner_email, "_id": "x"}
    assert asyncio.run(tia.send_reminder_as_assigner(o.db, task, G_EMAIL, "due_soon")) is True
    assert sent["gchat"][0][:2] == (o.owner_email, G_EMAIL) and sent["cliq_user"] == []


# ------------------------------------------------------------------ the Google Chat call itself
class FakeClient:
    def __init__(self, routes, log):
        self.routes, self.log = routes, log

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, **k):
        self.log.append(("GET", url, k))
        return self.routes["get"]

    async def post(self, url, **k):
        self.log.append(("POST", url, k))
        return self.routes["post"]


def resp(status, body=None):
    return httpx.Response(status, json=body if body is not None else {})


@pytest.fixture
def chat(world, monkeypatch):
    o, _ = world
    monkeypatch.setattr(settings, "GOOGLE_CHAT_ENABLED", True)
    connect(o.db, o.org, o.owner_email, o.owner_uid, "google", CHAT_SCOPES)
    log = []
    routes = {"get": resp(200, {"name": "spaces/AAA"}), "post": resp(200, {"name": "spaces/AAA/messages/9"})}
    monkeypatch.setattr(gchat_mod.httpx, "AsyncClient", lambda **k: FakeClient(routes, log))
    # the shared fixture replaced send_as_user with a recorder; this group tests the real one
    monkeypatch.setattr(GoogleChat, "send_as_user", _REAL_SEND)
    return o, routes, log



def test_finds_the_direct_chat_then_posts_the_message(chat):
    o, routes, log = chat
    res = asyncio.run(GoogleChat(o.db).send_as_user(o.owner_email, G_EMAIL, "hello"))
    assert res == {"chat_id": "spaces/AAA", "message_id": "spaces/AAA/messages/9"}
    assert log[0][1].endswith("/spaces:findDirectMessage") and log[0][2]["params"] == {"name": f"users/{G_EMAIL}"}
    assert log[1][1].endswith("/spaces/AAA/messages") and log[1][2]["json"] == {"text": "hello"}
    assert log[1][2]["headers"]["Authorization"] == "Bearer t"


def test_no_existing_direct_chat_means_nothing_is_sent(chat):
    o, routes, log = chat
    routes["get"] = resp(404, {"error": {"message": "not found"}})
    assert asyncio.run(GoogleChat(o.db).send_as_user(o.owner_email, G_EMAIL, "hello")) is None
    assert [m for m, *_ in log] == ["GET"]


def test_no_chat_permission_or_chat_switched_off_sends_nothing(chat, monkeypatch):
    o, routes, log = chat
    o.db.google_tokens.update_one({"user_id": o.owner_uid}, {"$set": {"scope": FULL_SCOPE}})
    assert asyncio.run(GoogleChat(o.db).send_as_user(o.owner_email, G_EMAIL, "hello")) is None
    o.db.google_tokens.update_one({"user_id": o.owner_uid}, {"$set": {"scope": CHAT_SCOPES}})
    monkeypatch.setattr(settings, "GOOGLE_CHAT_ENABLED", False)
    assert asyncio.run(GoogleChat(o.db).send_as_user(o.owner_email, G_EMAIL, "hello")) is None
    assert log == []


def test_a_person_is_never_messaged_as_themselves(chat):
    o, routes, log = chat
    assert asyncio.run(GoogleChat(o.db).send_as_user(o.owner_email, o.owner_email, "hello")) is None and log == []


# ------------------------------------------------------------------ the connect screen
def test_the_chat_permission_is_only_asked_when_chat_is_on(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_CHAT_ENABLED", False)
    assert requested_scope() == FULL_SCOPE and "chat." not in requested_scope()
    monkeypatch.setattr(settings, "GOOGLE_CHAT_ENABLED", True)
    assert SCOPE_CHAT_MESSAGES in requested_scope() and SCOPE_CHAT_SPACES in requested_scope()
    monkeypatch.setattr("app.core.google.base._GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setattr("app.core.google.base._GOOGLE_CLIENT_SECRET", "sec")
    assert "chat.messages.create" in GoogleOAuth(None).get_auth_url(state="s")
