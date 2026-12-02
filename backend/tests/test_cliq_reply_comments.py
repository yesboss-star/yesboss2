"""A reply in Cliq becomes a comment on the task; and a Zoho token is never found by guessing from a first name (offline)."""
from types import SimpleNamespace

import pytest
from bson import ObjectId

import app.agents.task_interaction_agent as tia
import app.core.task_notifications as tn
from app.api.meetings import _resolve_token_for_email
from app.core.zoho import ZohoOAuth


@pytest.fixture
def world(offline_db, monkeypatch):
    sent = []

    async def fake_dm(db, thread, text):
        sent.append(text)

    async def fake_escalate(db, thread):
        sent.append("escalated")

    monkeypatch.setattr(tia, "_send_dm", fake_dm)
    monkeypatch.setattr(tia, "escalate_risk_summary", fake_escalate)
    offline_db.dms = sent
    return offline_db


def add_task_and_thread(w, assignee=None):
    email = assignee or w.emp
    tid = str(w.db.tasks.insert_one({
        "organization_id": w.org, "title": "Write the plan", "status": "pending", "priority": "medium",
        "assignee_id": [email], "assignee_email": email, "created_by": w.owner_uid, "due_date": "2026-12-20",
    }).inserted_id)
    thread = {"task_id": tid, "organization_id": w.org, "assignee_email": email, "status": "assigned", "messages": [],
              "cliq_message_ids": [], "criticality": "low", "nudge_count": 0}
    thread["_id"] = w.db.task_followups.insert_one(dict(thread)).inserted_id
    return tid, thread


def comments(w, tid):
    return list(w.db.task_comments.find({"task_id": tid}))


# ============================================================================================ Cliq replies as comments
async def test_a_reply_in_cliq_is_saved_as_a_comment_marked_as_from_cliq(world):
    tid, thread = add_task_and_thread(world)
    result = await tia.on_reply(world.db, thread, "I have started on the first draft", cliq_msg_id="m1")
    assert result["deduped"] is False
    [c] = comments(world, tid)
    assert c["content"] == "I have started on the first draft"
    assert c["user_email"] == world.emp and c["source"] == "cliq" and c["cliq_msg_id"] == "m1"


async def test_the_same_cliq_message_is_never_saved_twice(world):
    tid, thread = add_task_and_thread(world)
    await tia.on_reply(world.db, thread, "started", cliq_msg_id="dup")
    await tia.on_reply(world.db, thread, "started", cliq_msg_id="dup")           # Cliq sent it again
    assert len(comments(world, tid)) == 1
    # even if the thread lost its record of the id, the comment itself is not duplicated
    assert await tn.save_cliq_reply_as_comment(world.db, thread, "started", "dup") is False
    assert len(comments(world, tid)) == 1


async def test_the_creator_is_told_in_yesboss_only_and_the_writer_is_not(world, monkeypatch):
    calls = []
    real = tn.create_and_deliver

    async def spy(**kw):
        calls.append(kw)
        return await real(**kw)

    monkeypatch.setattr(tn, "create_and_deliver", spy)
    tid, thread = add_task_and_thread(world)
    await tia.on_reply(world.db, thread, "waiting on the data from finance", cliq_msg_id="m2")
    assert [c["user_id"] for c in calls] == [world.owner_email], "only the creator is on this task besides the writer"
    assert all(c["user_id"] != world.emp for c in calls), "the person who wrote the reply is not told about it"
    assert all({"push", "cliq", "email"} <= set(c["skip_channels"]) for c in calls), "no second Cliq / push / mail for a Cliq reply"
    notes = list(world.db.notifications.find({"type": "task_comment"}))
    assert notes and notes[0]["message"].endswith("waiting on the data from finance")


async def test_an_empty_reply_or_an_unknown_task_saves_nothing_and_never_raises(world):
    tid, thread = add_task_and_thread(world)
    assert await tn.save_cliq_reply_as_comment(world.db, thread, "   ", "m3") is False
    assert await tn.save_cliq_reply_as_comment(world.db, {**thread, "task_id": str(ObjectId())}, "hello", "m4") is False
    assert await tn.save_cliq_reply_as_comment(world.db, {**thread, "task_id": "not-an-id"}, "hello", "m5") is False
    assert comments(world, tid) == []


async def test_a_very_long_reply_is_cut_to_the_comment_limit(world):
    tid, thread = add_task_and_thread(world)
    await tia.on_reply(world.db, thread, "x" * 5000, cliq_msg_id="m6")
    assert len(comments(world, tid)[0]["content"]) == tn.COMMENT_MAX_CHARS


async def test_the_reply_still_updates_the_follow_up_as_before(world):
    tid, thread = add_task_and_thread(world)
    result = await tia.on_reply(world.db, thread, "I'm blocked by missing API keys", cliq_msg_id="m7")
    assert result["status"] == "blocked"
    assert len(comments(world, tid)) == 1 and "escalated" in world.dms


# ============================================================================================ the Zoho token lookup
@pytest.fixture
def tokens(offline_db, monkeypatch):
    async def get_valid_token(self, user_id):
        return f"token-of-{user_id}" if self.db.zoho_tokens.find_one({"user_id": user_id}) else None

    monkeypatch.setattr(ZohoOAuth, "get_valid_token", get_valid_token)
    return offline_db


async def test_a_first_name_is_never_used_to_borrow_someone_elses_token(tokens):
    tokens.db.org_chart_members.update_one({"organization_id": tokens.org, "email": tokens.mgr}, {"$set": {"full_name": "Mark Manager"}})
    tokens.db.zoho_tokens.insert_one({"user_id": "someone-else", "zoho_mail_id": "mark.wilson@elsewhere.test", "email": "mark.wilson@elsewhere.test"})
    assert await _resolve_token_for_email(tokens.db, tokens.mgr, tokens.org) is None


async def test_a_partial_address_does_not_match_a_longer_one(tokens):
    tokens.db.zoho_tokens.insert_one({"user_id": "big-bob", "zoho_mail_id": "bigbob@x.test", "email": "bigbob@x.test"})
    assert await _resolve_token_for_email(tokens.db, "bob@x.test", tokens.org) is None
    assert await _resolve_token_for_email(tokens.db, "BigBob@X.test", tokens.org) == "token-of-big-bob"


async def test_the_person_is_still_found_by_their_own_account(tokens):
    # through the users collection (email -> user id), and through the address stored with the token
    tokens.db.zoho_tokens.insert_one({"user_id": "emp-uid", "zoho_mail_id": "someone@zoho-only.test"})
    assert await _resolve_token_for_email(tokens.db, tokens.emp, tokens.org) == "token-of-emp-uid"
    tokens.db.zoho_tokens.insert_one({"user_id": "other-uid", "zoho_mail_id": "Other@Zoho.test"})
    assert await _resolve_token_for_email(tokens.db, "other@zoho.test", tokens.org) == "token-of-other-uid"
