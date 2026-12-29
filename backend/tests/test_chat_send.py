"""A Cliq message ordered in Let's Talk is sent at once, so what counts as an order, and to whom, must be exact."""
import pytest

from app.core import chat_send


@pytest.fixture
def team(offline_db, monkeypatch):
    o = offline_db
    o.db.org_chart_members.delete_many({})
    for email, name in [(o.emp, "Asha Rao"), ("vinay@test.local", "Vinay Kumar"), ("janvi@test.local", "Janvi Shah"),
                        ("amit.s@test.local", "Amit Sharma"), ("amit.v@test.local", "Amit Verma")]:
        o.db.org_chart_members.insert_one({"organization_id": o.org, "email": email, "name": name})
    out: list[tuple[str, str, str]] = []

    async def send(db, sender, to, text):
        out.append((sender, to, text))
        return {"provider": "zoho"}

    monkeypatch.setattr(chat_send, "send_personal_chat", send)
    chat_send._recent.clear()
    o.out = out
    return o


async def say(o, text):
    return await chat_send.reply_if_chat_send(o.db, o.org, "emp-uid", o.emp, text)


@pytest.mark.parametrize("text", [
    "Send a Cliq message to Vinay: the report is ready",
    "please send a cliq msg to Vinay Kumar saying the report is ready",
    "send cliq message to @Vinay Kumar the report is ready",
    "Can you send Vinay a message on cliq that the report is ready",
    "message Vinay on Cliq: the report is ready",
    "tell vinay on zoho cliq that the report is ready",
    "cliq vinay@test.local - the report is ready",
    "send the report is ready to Vinay on cliq",
    "Vinay ko cliq pe msg bhejo ki the report is ready",
    "send a message to Vinay on cliq: the report is ready",
    "send a cliq message to Vinay, the report is ready",
])
async def test_ways_of_asking(team, text):
    reply = await say(team, text)
    assert team.out == [("emp-uid", "vinay@test.local", "the report is ready")], (text, reply)
    assert "Sent from your account to Vinay Kumar" in reply


@pytest.mark.parametrize("text", [
    "how do I send a cliq message to Vinay?",
    "don't send a cliq message to Vinay",
    "Meeting notes: send a cliq message to Vinay: hello",
    "what did Vinay say on cliq",
    "send an email to Vinay: hello",
    "assign Vinay a task to send the message",
])
async def test_not_an_order(team, text):
    assert await say(team, text) is None and not team.out


@pytest.mark.parametrize("text", [
    "send a cliq message to Rahul: hello",                    # nobody by that name
    "send a cliq message to Amit: hello",                     # two of them
    "send a cliq message to everyone: hello",
    "send a cliq message to Vinay and Rahul on cliq: hello",
    "send a cliq message to Vinay, Rahul: hello",
    "send a cliq message to Vinay Sharma hello",              # surname of someone else
    "send a cliq message to Vinay",                           # no words
    "send a cliq message to Vinay about the report",          # a topic, not the words
    "send a cliq message to Asha: note to self",
])
async def test_nothing_is_sent_when_unsure(team, text):
    reply = await say(team, text)
    assert reply and not team.out, (text, team.out)


async def test_several_people_and_no_double_send(team):
    await say(team, "send a cliq message to Vinay and Janvi: stand-up at 10")
    assert [to for _, to, _ in team.out] == ["vinay@test.local", "janvi@test.local"]
    assert "did not send it twice" in await say(team, "send a cliq message to Vinay: stand-up at 10")
    assert len(team.out) == 2


async def test_a_failed_send_is_said_and_can_be_tried_again(team, monkeypatch):
    async def refuse(*a):
        return None

    monkeypatch.setattr(chat_send, "send_personal_chat", refuse)
    reply = await say(team, "send a cliq message to Vinay: hello")
    assert "Could not send to Vinay Kumar" in reply and "Sent from" not in reply and not chat_send._recent


async def test_let_us_talk_sends_as_the_signed_in_person_only(team):
    from app.api.assistant import _chat_send_reply

    order = "send a cliq message to Vinay: hello"
    assert await _chat_send_reply(team.db, team.org, "stranger", "x@else.test", order, False) is None
    assert await _chat_send_reply(team.db, team.org, None, None, order, False) is None
    assert await _chat_send_reply(team.db, team.org, "emp-uid", team.emp, order, True) is None  # a journal note
    assert not team.out
    assert "Sent" in await _chat_send_reply(team.db, team.org, "emp-uid", team.emp, order, False)


@pytest.mark.parametrize("text,words", [
    ("send hii on cliq to vinay", "hii"),
    ("send hi to vinay", "hi"),
    ("msg vinay hi", "hi"),
    ("ping vinay that i am late", "i am late"),
    ("vinay ko hi bhej do", "hi"),
    ("send a msg to vinay just say hi", "hi"),
    ("message vinay and say hello", "hello"),
    ("send a msg to vinay: say yes if you agree", "say yes if you agree"),
    ("send a msg to vinay just checking in", "just checking in"),
])
async def test_the_ways_people_actually_typed_it(team, text, words):
    reply = await say(team, text)
    assert team.out == [("emp-uid", "vinay@test.local", words)], (text, reply)


@pytest.mark.parametrize("text", [
    "send a quick cliq to the guys",
    "send that on cliq to vinay",
    "send the report on cliq to vinay",
    "msg vinay and ask him to call",
    "msg rahul hi",
])
async def test_an_unclear_order_is_answered_here_not_by_the_ai(team, text):
    reply = await say(team, text)
    assert reply.startswith("Nothing was sent") and not team.out, (text, reply)


@pytest.mark.parametrize("text", [
    "Message from the client: payment is delayed",
    "ping me tomorrow about the report",
    "send an email message to Vinay",
    "send the report to Vinay",
])
async def test_other_requests_are_left_alone(team, text):
    assert await say(team, text) is None and not team.out


async def test_your_own_account_does_not_make_a_name_doubtful(team):
    team.db.org_chart_members.insert_one({"organization_id": team.org, "email": "prince@test.local", "name": "Prince"})
    team.db.org_chart_members.update_one({"organization_id": team.org, "email": team.emp}, {"$set": {"name": "Prince X Krisha"}})
    reply = await say(team, "send a msg to prince just say hi")
    assert team.out == [("emp-uid", "prince@test.local", "hi")], reply
    assert "your own account" in await say(team, "send a msg to Prince X Krisha: hello")
    assert len(team.out) == 1


def test_the_ai_is_told_it_cannot_send():
    from app.api.assistant import ASK_SYSTEM, JOURNAL_SYSTEM

    assert chat_send.AI_RULE in ASK_SYSTEM and chat_send.AI_RULE in JOURNAL_SYSTEM
