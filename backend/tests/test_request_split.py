"""Let's Talk: one message with several requests becomes separate rows (nothing is created, nothing is dropped)."""
import json
from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import HTTPException

import app.api.request_split as api
from app.core.request_splitter import clean_results, looks_like_several, parse_response, settle

OWNERS_MESSAGE = (
    "please add the following task to @Jahira Ghanchi Zoya to keep monthly MOM/task folders by category "
    "(Sales, Implementation, Internal follow-up) and update each task's status before the next meeting "
    "Schedule Janvi's performance review with Siddharth Handle Amit Sir's auto-forwarded emails"
)


# ============================================================================================ the guard
def test_the_owners_message_is_recognised_as_several_requests():
    assert looks_like_several(OWNERS_MESSAGE) is True


@pytest.mark.parametrize("text", [
    "", "hi", "assign the Q4 report to John",
    "Please add a task for John to update the vendor list before Friday",   # one request that happens to use two verbs
    "How do I handle, review and update customer complaints in a small team?",
    "What should we do to review, update and plan the hiring pipeline for this quarter in detail?",
])
def test_ordinary_messages_never_cost_an_extra_ai_call(text):
    assert looks_like_several(text) is False


@pytest.mark.parametrize("text", [
    # the same action word twice is still two requests (this exact message was missed by the live site)
    "TEST live check: please add a task for Valuescore to look at the live finance cards on the dashboard. Add a task for Valuescore to try the several-requests card in Let's Talk.",
    "Add a task for Ravi to fix the March invoice. Add a task for Meena to send the vendor statement today.",
    "Please book a call with the auditors on Monday. Send them the trial balance before then.",
])
def test_two_separate_requests_with_the_same_action_word_are_still_several(text):
    assert looks_like_several(text) is True


@pytest.mark.parametrize("text", [
    "assign prince redmi and prince oneplus to test the dummy login by 22 Dec 2026 and assign me to approve the dummy login test by 23 Dec 2026",
    "assign prince to prepare the price list by Monday and ask me to review it before the call on Tuesday",
])
def test_two_assign_clauses_joined_by_and_are_several(text):
    assert looks_like_several(text) is True


@pytest.mark.parametrize("text", [
    "assign prince redmi and prince oneplus to test the dummy login by 22 Dec 2026 and assign me to approve it",
])
def test_a_second_assign_after_and_is_several(text):
    assert looks_like_several(text) is True


@pytest.mark.parametrize("text", [
    # two people each handed their own job in ONE sentence (this exact message was missed by the live site)
    "ask krisha to prepare a report for yesboss issues and ask prince to test yesboss completely and the deadline for both the tasks will be tomorrow",
    "Tell Ravi to send the March invoice to the client and ask Meena to reconcile the vendor statement by Friday",
    "get Amit to book the venue and have Priya to collect the quotes before the review meeting",
])
def test_two_people_each_handed_a_job_in_one_sentence_is_several(text):
    assert looks_like_several(text) is True


@pytest.mark.parametrize("text", [
    "ask krisha to prepare the yesboss issues report and also include the open risks and the owners for each",
    "Please ask Prince to test the new login flow on staging by tomorrow evening and cover the password reset too",
    "I told the team to plan the launch, so let me know if anything else needs a decision from the owners soon",
])
def test_one_person_handed_one_job_with_several_parts_is_not_several(text):
    assert looks_like_several(text) is False


@pytest.mark.parametrize("text", [
    "I want to plan the product launch for next quarter. Can you check the budget please?",
    "Please add a task for John to update the vendor list before Friday on the shared drive.",
    "We should review the pricing sheet. It has been a long time and nobody has looked at the old numbers in detail.",
])
def test_questions_and_single_requests_still_pass_through(text):
    assert looks_like_several(text) is False


def test_a_list_of_lines_counts_even_with_two_action_words():
    assert looks_like_several("Schedule a review with Siddharth for Janvi on Friday\nPlease send Amit the March report today") is True


# ============================================================================================ reading the AI's answer
def reply(*items):
    return json.dumps({"requests": list(items)})


def test_parse_accepts_fenced_and_wrapped_json_and_rejects_junk():
    one = {"kind": "task", "title": "Folders", "description": "d", "text": "t"}
    assert len(parse_response("```json\n" + reply(one) + "\n```")) == 1
    assert len(parse_response("Here you go: " + reply(one, one) + " Hope that helps.")) == 2
    assert parse_response("not json at all") == []
    assert parse_response(None) == []
    assert parse_response(json.dumps({"requests": "nope"})) == []


def test_parse_cleans_every_field_and_never_invents():
    items = parse_response(reply(
        {"kind": "NONSENSE", "title": "  Do it ", "priority": "urgent!!", "attendee_names": "not a list"},
        {"kind": "meeting", "title": "Review", "attendee_names": ["Siddharth", "", "  "]},
        {"title": "", "description": "", "text": ""},                       # empty: dropped
        "a string, not an object",
    ))
    assert [i["kind"] for i in items] == ["other", "meeting"]
    assert items[0]["priority"] == "medium" and items[0]["attendee_names"] == [] and items[0]["title"] == "Do it"
    assert items[1]["attendee_names"] == ["Siddharth"]


def test_parse_keeps_more_than_the_card_shows_so_the_extras_can_be_counted():
    many = [{"kind": "task", "title": f"T{i}", "description": "d"} for i in range(30)]
    assert len(parse_response(reply(*many))) == 20


def item(**over):
    base = {"kind": "task", "text": "t", "title": "T", "description": "d", "priority": "medium", "assignee_name": "", "attendee_names": [], "meeting_title": ""}
    base.update(over)
    return base


def test_each_kind_of_request_says_what_is_still_missing():
    jahira = [{"id": "1", "name": "Jahira Ghanchi", "email": "j@x.in"}]
    ready = settle(item(), 0, jahira, [], [], [])
    assert ready["id"] == "r1" and ready["status"] == "ready" and ready["assignees"] == jahira
    assert settle(item(), 1, [], [], [], [])["note"] == "Who should do this?"
    assert "couldn't find Bob" in settle(item(), 2, [], ["Bob"], [], [])["note"]
    meeting = settle(item(kind="meeting", title="Review"), 3, [], [], ["Siddharth Shah"], [])
    assert meeting["status"] == "ready" and meeting["attendees"] == ["Siddharth Shah"] and meeting["meeting_title"] == "Review"
    assert settle(item(kind="meeting"), 4, [], [], [], [])["note"] == "Who is this meeting with?"
    assert settle(item(kind="meeting"), 5, [], [], [], ["Zed"])["status"] == "needs_answer"
    assert settle(item(kind="other"), 6, [], [], [], [])["status"] == "needs_answer"
    # a partly found list of people is not "ready": the owner is told who is missing
    assert settle(item(), 7, jahira, ["Bob"], [], [])["status"] == "needs_answer"


# ============================================================================================ the endpoint
@pytest.fixture
def world(offline_db, monkeypatch):
    for name, email in (("Jahira Ghanchi", "jahira@x.in"), ("Siddharth Shah", "sid@x.in"), ("Janvi Mehta", "janvi@x.in")):
        offline_db.db.employees.insert_one({"organization_id": offline_db.org, "full_name": name, "email": email, "role": "employee"})
    calls = []

    async def fake_model(prompt, system):
        calls.append(prompt)
        return fake_model.answer

    fake_model.answer = ""
    monkeypatch.setattr(api, "_ask_model", fake_model)
    offline_db.calls = calls
    offline_db.model = fake_model
    offline_db.user = SimpleNamespace(id="u", uid="u", email="owner@x.in")
    return offline_db


def body(w, message=OWNERS_MESSAGE):
    return api.SplitBody(message=message, organization_id=w.org)


async def test_the_owners_message_becomes_three_rows_with_nothing_dropped(world):
    world.model.answer = reply(
        {"kind": "task", "text": "keep monthly MOM/task folders", "title": "Maintain monthly MOM and task folders",
         "description": "Keep monthly MOM/task folders by category (Sales, Implementation, Internal follow-up) and update each task's status before the next meeting",
         "assignee_name": "Jahira Ghanchi"},
        {"kind": "meeting", "text": "Schedule Janvi's performance review with Siddharth", "title": "Janvi's performance review",
         "attendee_names": ["Siddharth Shah"], "meeting_title": "Janvi's performance review"},
        {"kind": "task", "text": "Handle Amit Sir's auto-forwarded emails", "title": "Handle Amit Sir's forwarded emails",
         "description": "Handle Amit Sir's auto-forwarded emails"},
    )
    out = await api.split_requests(body(world), current_user=world.user)
    assert out["multi"] is True and [r["id"] for r in out["items"]] == ["r1", "r2", "r3"]
    task, meeting, emails = out["items"]
    assert task["status"] == "ready" and task["assignees"][0]["name"] == "Jahira Ghanchi"
    assert "update each task's status before the next meeting" in task["description"], "the second half of the request is kept"
    assert meeting["status"] == "ready" and meeting["attendees"] == ["Siddharth Shah"]
    assert emails["status"] == "needs_answer" and emails["note"] == "Who should do this?"
    assert "Jahira Ghanchi" in world.calls[0] and "Siddharth Shah" in world.calls[0], "the AI is given the real team to choose from"


async def test_an_unknown_person_is_reported_not_guessed(world):
    world.model.answer = reply(
        {"kind": "task", "title": "A", "description": "a", "assignee_name": "Nobody Atall"},
        {"kind": "meeting", "title": "B", "attendee_names": ["Ghost Person"]},
    )
    first, second = (await api.split_requests(body(world), current_user=world.user))["items"]
    assert first["status"] == "needs_answer" and "Nobody Atall" in first["note"] and first["assignees"] == []
    assert second["status"] == "needs_answer" and "Ghost Person" in second["note"]


async def test_you_are_not_asked_about_yourself_in_your_own_meeting(world):
    world.user = SimpleNamespace(id="u", uid="u", email="krisha.test01@gmail.com")     # the owner has no team record
    world.model.answer = reply(
        {"kind": "meeting", "title": "Client meeting", "attendee_names": ["Janvi Mehta", "krisha"]},
        {"kind": "task", "title": "T", "description": "t", "assignee_name": "Jahira Ghanchi"},
    )
    meeting = (await api.split_requests(body(world), current_user=world.user))["items"][0]
    assert meeting["status"] == "ready" and meeting["attendees"] == ["Janvi Mehta"]
    # someone else with no team record is still reported
    world.model.answer = reply({"kind": "meeting", "title": "M", "attendee_names": ["Ghost Person"]}, {"kind": "task", "title": "T", "description": "t"})
    assert (await api.split_requests(body(world), current_user=world.user))["items"][0]["status"] == "needs_answer"


async def test_a_task_for_a_team_member_and_me_goes_to_both_of_us(world):
    world.user = SimpleNamespace(id="u", uid="u", email="krisha.test01@gmail.com")     # the owner has no team record
    world.model.answer = reply(
        {"kind": "task", "title": "Complete the client meeting by 5 pm", "assignee_name": "Jahira Ghanchi and me", "due_date": "2099-01-05"},
        {"kind": "task", "title": "Take the minutes and send them to me", "assignee_name": "Jahira Ghanchi", "due_date": "2099-01-05"},
        {"kind": "task", "title": "Only me", "assignee_name": "myself"},
    )
    shared, other, mine = (await api.split_requests(body(world), current_user=world.user))["items"]
    assert shared["status"] == "ready" and [a["email"] for a in shared["assignees"]] == ["jahira@x.in", "krisha.test01@gmail.com"]
    assert other["assignees"][0]["email"] == "jahira@x.in" and len(other["assignees"]) == 1
    assert mine["status"] == "ready" and [a["email"] for a in mine["assignees"]] == ["krisha.test01@gmail.com"]
    # the date the message gave is kept on both, and the owner can still see it before confirming
    assert shared["due_date"] == "2099-01-05" and other["due_date"] == "2099-01-05" and shared["due_is_default"] is False


def test_a_meeting_to_complete_is_a_task_but_a_meeting_to_arrange_stays_a_meeting():
    raw = reply(
        {"kind": "meeting", "text": "assign prince redmi and me to complete the client meeting by 5 pm tomorrow",
         "title": "Complete client meeting", "attendee_names": ["Jahira Ghanchi"]},
        {"kind": "meeting", "text": "set up a review with Siddharth", "title": "Review", "attendee_names": ["Siddharth Shah"]},
        {"kind": "meeting", "text": "attend the vendor meeting", "title": "Vendor meeting", "attendee_names": ["Janvi Mehta"]},
    )
    done, arranged, attend = parse_response(raw)
    assert done["kind"] == "task" and done["assignee_name"] == "Jahira Ghanchi and me" and done["attendee_names"] == []
    assert arranged["kind"] == "meeting" and arranged["attendee_names"] == ["Siddharth Shah"]
    assert attend["kind"] == "task" and attend["assignee_name"] == "Janvi Mehta"


def test_and_me_is_added_when_the_model_lists_only_the_team_members():
    raw = reply(
        {"kind": "task", "text": "assign Jahira and me to complete the client meeting", "title": "A", "assignee_name": "Jahira Ghanchi"},
        {"kind": "task", "text": "ask Jahira to send the minutes to me", "title": "B", "assignee_name": "Jahira Ghanchi"},
        {"kind": "task", "text": "assign Jahira and me to X", "title": "C", "assignee_name": "Jahira Ghanchi and me"},
    )
    a, b, c = parse_response(raw)
    assert a["assignee_name"] == "Jahira Ghanchi and me"
    assert b["assignee_name"] == "Jahira Ghanchi", "'to me' is where the minutes go, not a second owner"
    assert c["assignee_name"] == "Jahira Ghanchi and me"


def test_the_splitting_prompt_treats_doing_a_meeting_as_a_task_and_points_a_deadline_at_the_other_request():
    from app.core.request_splitter import SPLIT_SYSTEM

    assert "complete the client meeting" in SPLIT_SYSTEM and "ONLY when the owner asks to schedule" in SPLIT_SYSTEM
    assert "date of that other request" in SPLIT_SYSTEM and '"me"' in SPLIT_SYSTEM


def _row(**over):
    base = {"kind": "task", "status": "ready", "due_date": "2026-12-19", "due_is_default": False,
            "assignees": [{"email": "a@x.in"}]}
    base.update(over)
    return base


def test_only_a_fully_clear_message_is_assigned_without_asking():
    from app.core.request_splitter import auto_assignable

    assert auto_assignable([_row(), _row(assignees=[{"email": "a@x.in"}, {"email": "me@x.in"}])])
    assert not auto_assignable([])
    assert not auto_assignable([_row()], omitted=1), "something was left off the card"
    assert not auto_assignable([_row(), _row(status="needs_answer")]), "one unclear row means ask"
    assert not auto_assignable([_row(), _row(kind="meeting")]), "a meeting needs a time picked"
    assert not auto_assignable([_row(due_is_default=True)]), "a guessed deadline is not a stated one"
    assert not auto_assignable([_row(due_date=None)])
    assert not auto_assignable([_row(assignees=[])])
    crowd = [{"email": f"p{i}@x.in"} for i in range(6)]
    assert not auto_assignable([_row(assignees=crowd)]), "more than five people is always confirmed"


async def test_the_endpoint_says_when_it_is_clear_enough_to_assign(world):
    world.model.answer = reply(
        {"kind": "task", "title": "A", "description": "a", "assignee_name": "Jahira Ghanchi", "due_date": "2099-01-05"},
        {"kind": "task", "title": "B", "description": "b", "assignee_name": "Siddharth Shah", "due_date": "2099-01-05"},
    )
    assert (await api.split_requests(body(world), current_user=world.user))["auto"] is True
    world.model.answer = reply(
        {"kind": "task", "title": "A", "description": "a", "assignee_name": "Jahira Ghanchi", "due_date": "2099-01-05"},
        {"kind": "task", "title": "B", "description": "b", "assignee_name": "Siddharth Shah"},        # no deadline given
    )
    assert (await api.split_requests(body(world), current_user=world.user))["auto"] is False


def test_a_name_is_me_only_when_every_word_of_it_is_mine():
    me = SimpleNamespace(email="krisha.test01@gmail.com", name="Krisha Shah")
    assert api._is_me(me, "Krisha") and api._is_me(me, "krisha shah")
    assert not api._is_me(me, "Krisha Suchak") and not api._is_me(me, "Prince") and not api._is_me(me, "")


async def test_one_request_or_a_failing_ai_leaves_the_normal_chat_alone(world):
    world.model.answer = reply({"kind": "task", "title": "Only one", "description": "x", "assignee_name": "Jahira Ghanchi"})
    assert (await api.split_requests(body(world), current_user=world.user)) == {"multi": False, "items": []}

    world.model.answer = "garbage"
    assert (await api.split_requests(body(world), current_user=world.user))["multi"] is False

    async def boom(prompt, system):
        raise RuntimeError("provider down")

    api._ask_model = boom
    assert (await api.split_requests(body(world), current_user=world.user))["multi"] is False


async def test_a_short_message_does_not_call_the_ai_at_all(world):
    out = await api.split_requests(body(world, "assign the Q4 report to John"), current_user=world.user)
    assert out["multi"] is False and world.calls == []


# ============================================================================================ remembering the results
def test_only_known_results_are_kept():
    cleaned = clean_results({
        "r1": {"state": "done", "message": "Assigned to Krisha."},
        "r2": {"state": "exploded", "message": "x"},                       # not a known state
        "bad": {"state": "done", "message": "x"},                          # not a row id
        "r3": {"state": "failed", "message": "y" * 900},
        "r4": "not a dict",
    })
    assert set(cleaned) == {"r1", "r3"} and len(cleaned["r3"]["message"]) == 300
    assert clean_results("nope") == {} and clean_results(None) == {}


def card_session(w, user_id="u"):
    w.db.assistant_sessions.insert_one({
        "_id": ObjectId(), "user_id": user_id, "organization_id": w.org,
        "messages": [{"role": "assistant", "timestamp": 111, "multi_requests": [{"id": "r1"}]}, {"role": "assistant", "timestamp": 222, "content": "later"}],
    })
    return str(w.db.assistant_sessions.find_one({})["_id"])


async def test_results_are_saved_on_the_right_message_only(world):
    sid = card_session(world)
    done = {"r1": {"state": "done", "message": "Assigned to Krisha Suchak."}}
    out = await api.save_multi_results(sid, api.ResultsBody(timestamp=111, results=done), current_user=world.user)
    assert out == {"saved": True}
    messages = world.db.assistant_sessions.find_one({})["messages"]
    assert messages[0]["multi_results"] == done and "multi_results" not in messages[1]
    assert (await api.save_multi_results(sid, api.ResultsBody(timestamp=999, results=done), current_user=world.user)) == {"saved": False}


async def test_results_cannot_be_saved_on_someone_elses_chat_or_as_junk(world):
    sid = card_session(world, user_id="somebody-else")
    with pytest.raises(HTTPException) as e:
        await api.save_multi_results(sid, api.ResultsBody(timestamp=111, results={"r1": {"state": "done", "message": "x"}}), current_user=world.user)
    assert e.value.status_code == 404
    mine = card_session(world)
    mine_id = str(world.db.assistant_sessions.find_one({"user_id": "u"})["_id"])
    with pytest.raises(HTTPException) as e:
        await api.save_multi_results(mine_id, api.ResultsBody(timestamp=111, results={"r1": {"state": "nonsense"}}), current_user=world.user)
    assert e.value.status_code == 400


async def test_requests_beyond_the_cards_rows_are_counted_not_silently_dropped(world):
    world.model.answer = reply(*[
        {"kind": "task", "title": f"Task {i}", "description": "d", "assignee_name": "Jahira Ghanchi"} for i in range(11)
    ])
    out = await api.split_requests(body(world), current_user=world.user)
    assert out["multi"] is True and len(out["items"]) == 8 and out["omitted"] == 3
    world.model.answer = reply(*[{"kind": "task", "title": f"T{i}", "description": "d", "assignee_name": "Jahira Ghanchi"} for i in range(3)])
    assert (await api.split_requests(body(world), current_user=world.user))["omitted"] == 0


def test_a_started_confirm_and_the_meeting_attendees_can_be_stored():
    cleaned = clean_results({
        "r1": {"state": "working", "message": "Assigning…"},
        "r2": {"state": "pick_time", "message": "m", "attendees": ["Badal Talreja", "  ", "Krisha Suchak"]},
        "r3": {"state": "done", "message": "m", "attendees": "not a list"},
    })
    assert cleaned["r1"]["state"] == "working" and "attendees" not in cleaned["r1"]
    assert cleaned["r2"]["attendees"] == ["Badal Talreja", "Krisha Suchak"]
    assert "attendees" not in cleaned["r3"]


@pytest.mark.parametrize("title,assignee,expected", [
    ("Assign prince redmi and prince oneplus to test dummy login by 22 Dec 2026", "Prince redmi and prince oneplus ji", "Test dummy login by 22 Dec 2026"),
    ("Assign me to approve dummy login test by 23 Dec 2026", "me", "Approve dummy login test by 23 Dec 2026"),
    ("Ask Prince redmi to update the tracker", "Prince redmi", "Update the tracker"),
    ("Please assign me and Ravi to review the budget", "Ravi and me", "Review the budget"),
    # not a hand-off: the words before "to" are not the people, so the title is left alone
    ("Assign roles to the team", "Ravi", "Assign roles to the team"),
    ("Assign tasks to Ravi", "Ravi", "Assign tasks to Ravi"),
    ("Send the report to Ravi", "Ravi", "Send the report to Ravi"),
    ("Prepare the price list", "Ravi", "Prepare the price list"),
    ("Assign me to it", "me", "Assign me to it"),      # nothing useful would be left
])
def test_a_title_that_repeats_the_hand_off_is_cleaned(title, assignee, expected):
    from app.core.request_splitter import tidy_title
    assert tidy_title(title, assignee) == expected


def test_parse_response_cleans_a_hand_off_title_on_tasks_only():
    raw = ('{"requests":[{"kind":"task","text":"a","title":"Assign me to approve the login test","assignee_name":"me"},'
           '{"kind":"meeting","text":"b","title":"Assign me to approve the login test","attendee_names":["Ravi"]}]}')
    rows = parse_response(raw)
    assert rows[0]["title"] == "Approve the login test"
    assert rows[1]["title"] == "Assign me to approve the login test"
