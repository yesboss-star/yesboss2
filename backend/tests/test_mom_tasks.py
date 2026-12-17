"""Let's Talk and a MOM: one task per action item, for the owner and on the date written in the MOM."""
import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest

import app.api.assistant as assistant
from app.core.file_processor import get_org_document_context

pytestmark = pytest.mark.usefixtures("bypass_guards")

HEAD = ["MOM: Weekly Update", "16 Dec 2026, 11:02 am", "Attendees: Mr Rao, Asha, Ravi & Meena", "Key decisions",
        "Goals come first.", "Action items", "Open points", "Who owns onboarding?"]
ROWS = [("Propose where the helper chats", "Asha", "17 Dec"), ("Finalise the setup questions with Mr Rao", "Asha + Ravi", "Start 21 Dec"),
        ("Update the flow diagram", "Ravi", "21 Dec*"), ("Fix the repeating invite", "Ravi", "21 Dec*"),
        ("Plan the launch with the vendor", "Meena", "23 Dec"), ("Keep bugs in the issue log", "Asha + Ravi", "Ongoing")]


def flat_mom(head=HEAD) -> str:
    """The text of a MOM uploaded before the MOM reader existed: paragraphs, then each table row with spaces between cells."""
    return "\n".join(head + ["# Action Owner Due"] + [f"{i} {t} {o} {d} " for i, (t, o, d) in enumerate(ROWS, 1)])


@pytest.fixture
def world(offline_db):
    for name, email in (("Asha Rao", "asha@x.in"), ("Ravi Shah", "ravi@x.in")):
        offline_db.db.employees.insert_one({"organization_id": offline_db.org, "full_name": name, "email": email, "role": "employee"})
    offline_db.db.documents.insert_one({"org_id": offline_db.org, "user_id": offline_db.owner_uid, "file_id": "f1", "filename": "MOM 16 Dec.docx",
                                        "file_type": "word", "text": flat_mom(), "created_at": datetime(2026, 12, 16), "insights_status": "pending"})
    return offline_db


async def cards(world, text="Pull open items from the MOM"):
    return await assistant._mom_task_cards(world.db, world.org, world.owner_uid, world.owner_email, text)


async def test_every_action_item_is_a_card_with_its_owner_and_date(world):
    out = await cards(world)
    got = out["action_items"]
    assert len(got) == 6, "no cap of five"
    assert [(c["assignee_name"], c["due_date"]) for c in got] == [
        ("Asha Rao", "2026-12-17"), ("Asha Rao, Ravi Shah", "2026-12-21"), ("Ravi Shah", "2026-12-21"), ("Ravi Shah", "2026-12-21"),
        ("Meena", "2026-12-23"), ("Asha Rao, Ravi Shah", None)]
    assert got[5]["no_due"] and not got[0]["no_due"]
    assert "Goals come first" not in str(got), "a decision is not a task"
    assert "6 action items" in out["answer"] and "Create 6 Tasks" in out["answer"]
    assert "**Asha Rao**: 3 tasks (2 shared)" in out["answer"] and "**Ravi Shah**: 4 tasks (2 shared)" in out["answer"]
    assert "**Meena** is not on your team" in out["answer"] and "type an email" in out["answer"]
    meena = got[4]["owners"][0]
    assert (meena["status"], meena["email"]) == ("missing", None)
    assert got[1]["owners"][0] == {"name": "Asha", "display": "Asha Rao", "email": "asha@x.in", "status": "ok"}
    assert "2 decisions and open points" in out["answer"]


async def test_nothing_is_created_by_asking(world):
    await cards(world)
    assert world.db.tasks.count_documents({}) == 0


async def test_naming_people_gives_all_the_items_to_them(world):
    out = await cards(world, "Assign all 5 open items from the 16 Dec MOM to Ravi Shah")
    assert {c["assignee_name"] for c in out["action_items"]} == {"Ravi Shah"}
    assert "Each one goes to the person you named" in out["answer"]


async def test_an_unknown_name_is_not_taken_as_the_people_to_give_it_to(world):
    out = await cards(world, "Assign all open items from the MOM to Nobody Atall")
    assert out["action_items"][0]["assignee_name"] == "Asha Rao"


async def test_the_mom_with_the_date_named_is_the_one_used(world):
    older = flat_mom(["MOM: Old", "2 Dec 2026, 10:00 am", "Key decisions", "x", "Action items"]).replace("Propose where", "Old thing where")
    world.db.documents.insert_one({"org_id": world.org, "user_id": world.owner_uid, "file_id": "f0", "filename": "MOM 2 Dec.docx", "file_type": "word",
                                   "text": older, "created_at": datetime(2026, 12, 20), "insights_status": "pending"})
    assert "Old thing" in (await cards(world, "make tasks from the 2 Dec MOM"))["action_items"][0]["title"]
    assert "Propose" in (await cards(world, "make tasks from the 16 Dec MOM"))["action_items"][0]["title"]


async def test_no_mom_means_no_cards(offline_db):
    assert await assistant._mom_task_cards(offline_db.db, offline_db.org, offline_db.owner_uid, offline_db.owner_email, "tasks from the MOM") is None


async def test_the_cards_become_one_task_each_with_both_people_on_a_shared_one(world, monkeypatch):
    got = (await cards(world))["action_items"]
    req = assistant.BulkCreateTasksRequest(
        organization_id=world.org, action_items=[assistant.ActionItem(**{k: c[k] for k in ("title", "description", "priority", "assignee_name", "due_date", "no_due")}) for c in got],
        context=assistant.ChatContext(user_email=world.owner_email, organization_id=world.org))
    out = await assistant.bulk_create_tasks(req)
    await asyncio.sleep(0.1)
    assert out["created_count"] == 6 and out["failed_count"] == 0
    by = {t["title"]: t for t in world.db.tasks.find({})}
    shared = by["Finalise the setup questions with Mr Rao"]
    assert sorted(shared["assignee_id"]) == ["asha@x.in", "ravi@x.in"] and shared["assignee_email"] == "asha@x.in"
    assert shared["due_date"] == "2026-12-21T23:59:59"
    assert by["Propose where the helper chats"]["assignee_id"] == ["asha@x.in"]
    assert by["Keep bugs in the issue log"]["due_date"] is None, "ongoing has no date, not the default one"
    assert by["Plan the launch with the vendor"]["assignee_id"] == [] and out["unassigned"] == ["Plan the launch with the vendor"]
    assert all(t["created_by"] == world.owner_email for t in by.values())
    # both people on a shared task are told, not only the first
    told = {n["user_id"] for n in world.db.notifications.find({"message": {"$regex": "Finalise"}})}
    assert told == {"asha@x.in", "ravi@x.in"}


async def test_a_shared_task_with_one_person_missing_keeps_the_other_and_says_so(world):
    req = assistant.BulkCreateTasksRequest(
        organization_id=world.org, action_items=[assistant.ActionItem(title="Joint job", assignee_name="Asha Rao, Zed Nobody", due_date="2099-01-05")],
        context=assistant.ChatContext(user_email=world.owner_email, organization_id=world.org))
    out = await assistant.bulk_create_tasks(req)
    task = world.db.tasks.find_one({"title": "Joint job"})
    assert task["assignee_id"] == ["asha@x.in"]
    assert out["not_found"] == ["Joint job: Zed Nobody"] and out["unassigned"] == []


async def test_a_task_with_no_date_flag_but_a_date_keeps_the_date(world):
    req = assistant.BulkCreateTasksRequest(
        organization_id=world.org, action_items=[assistant.ActionItem(title="Dated", assignee_name="Asha Rao", due_date="2099-01-05", no_due=True)],
        context=assistant.ChatContext(user_email=world.owner_email, organization_id=world.org))
    await assistant.bulk_create_tasks(req)
    assert world.db.tasks.find_one({"title": "Dated"})["due_date"] == "2099-01-05T23:59:59"


@pytest.mark.parametrize("text,yes", [
    ("Pull open items from 16 Dec Yes Boss MOM", True),
    ("Assign all 5 open items from the 16 Dec MOM to Prince and Krisha", True),
    ("make tasks from the meeting notes", True),
    ("create tasks from the minutes of the meeting", True),
    ("turn the action items from yesterday's call into tasks", True),
    ("what was decided in the MOM?", False),
    ("assign task", False),
    ("add an action item to my list", False),
    ("create a task to complete monthly revenue to prince this week", False),
])
def test_only_a_request_for_tasks_out_of_minutes_takes_this_path(text, yes):
    assert assistant._wants_mom_tasks(text) is yes


async def test_the_assistant_sees_the_whole_list_not_two_items(world):
    docs = await get_org_document_context(world.org, user_id=None)
    block = assistant._mom_prompt_blocks(docs)
    assert "has 6 action items" in block
    for number in range(1, 7):
        assert f"\n{number}. " in block
    assert "owner: Asha + Ravi; starts 21 Dec" in block and "ongoing" in block


async def test_asking_through_the_endpoint_returns_the_cards_without_the_model(world, monkeypatch):
    async def no_model(**kw):
        raise AssertionError("the model must not be needed to list a MOM's items")

    monkeypatch.setattr(assistant, "get_ai_response", no_model)
    user = SimpleNamespace(id=world.owner_uid, uid=world.owner_uid, email=world.owner_email)
    out = await assistant.smart_ask(assistant.AskRequest(message="Pull open items from the MOM",
                                                         context=assistant.ChatContext(organization_id=world.org, user_email=world.owner_email)), current_user=user)
    assert out.type == "answer" and len(out.action_items) == 6


# ================================================================ someone not on the team, or two people who fit
def pick(*people):
    return [dict(p) for p in people]


def make_req(world, *items):
    return assistant.BulkCreateTasksRequest(organization_id=world.org, action_items=list(items),
                                            context=assistant.ChatContext(user_email=world.owner_email, organization_id=world.org))


async def test_two_people_a_first_name_fits_are_offered_not_guessed(world):
    world.db.employees.insert_one({"organization_id": world.org, "full_name": "Asha Menon", "email": "asha.m@x.in", "role": "employee"})
    out = await cards(world)
    owner = out["action_items"][0]["owners"][0]
    assert owner["status"] == "choose" and owner["email"] is None
    assert {o["email"] for o in owner["options"]} == {"asha@x.in", "asha.m@x.in"}
    assert "**Asha** could be" in out["answer"] and "Pick the right one" in out["answer"]
    assert out["action_items"][0]["assignee_name"] == "Asha"


async def test_a_full_name_settles_which_of_two_it_is(world):
    world.db.employees.insert_one({"organization_id": world.org, "full_name": "Asha Menon", "email": "asha.m@x.in", "role": "employee"})
    world.db.documents.update_one({"file_id": "f1"}, {"$set": {"text": flat_mom().replace("Asha", "Asha Menon")}})
    owner = (await cards(world))["action_items"][0]["owners"][0]
    assert (owner["status"], owner["email"]) == ("ok", "asha.m@x.in")


async def test_an_outside_email_gets_the_task_and_is_told(world):
    out = await assistant.bulk_create_tasks(make_req(world, assistant.ActionItem(
        title="Plan the launch", due_date="2099-01-05", assignee_name="Meena",
        assignees=pick({"name": "Meena", "email": "Meena@Outside.com", "display": "Meena"}))))
    await asyncio.sleep(0.1)
    task = world.db.tasks.find_one({"title": "Plan the launch"})
    assert task["assignee_id"] == ["meena@outside.com"] and task["assignee_email"] == "meena@outside.com"
    assert task["assignee_name"] == ["Meena"]
    assert out["unassigned"] == [] and out["not_found"] == []
    assert world.db.notifications.find_one({"user_id": "meena@outside.com"})["message"].endswith("Plan the launch")
    assert world.db.employees.count_documents({"email": "meena@outside.com"}) == 0, "assigning does not add them to the team"


async def test_the_one_picked_from_two_gets_it_and_a_shared_item_keeps_both(world):
    await assistant.bulk_create_tasks(make_req(world, assistant.ActionItem(
        title="Joint", due_date="2099-01-05", assignee_name="Asha, Meena",
        assignees=pick({"name": "Asha", "email": "asha@x.in", "display": "Asha Rao"}, {"name": "Meena", "email": "meena@outside.com"}))))
    task = world.db.tasks.find_one({"title": "Joint"})
    assert task["assignee_id"] == ["asha@x.in", "meena@outside.com"] and task["assignee_name"] == ["Asha Rao", "Meena"]


async def test_a_name_with_no_valid_email_is_reported_and_the_task_is_left_open(world):
    out = await assistant.bulk_create_tasks(make_req(world, assistant.ActionItem(
        title="Nobody yet", assignee_name="Meena", assignees=pick({"name": "Meena", "email": "not an email"}))))
    assert out["unassigned"] == ["Nobody yet"] and out["not_found"] == ["Nobody yet: Meena"]
    assert world.db.tasks.find_one({"title": "Nobody yet"})["assignee_id"] == []


async def test_a_pick_made_once_is_remembered_for_next_time(world):
    assert (await cards(world))["action_items"][4]["owners"][0]["status"] == "missing"
    await assistant.bulk_create_tasks(make_req(world, assistant.ActionItem(
        title="Plan the launch", assignee_name="Meena",
        assignees=pick({"name": "Meena", "email": "meena@outside.com", "display": "Meena Iyer", "remember": True}))))
    meena = (await cards(world))["action_items"][4]["owners"][0]
    assert (meena["status"], meena["email"], meena["display"]) == ("ok", "meena@outside.com", "Meena Iyer")
    other_org = await assistant._mom_task_cards(world.db, "someone-elses-org", world.owner_uid, world.owner_email, "tasks from the MOM")
    assert other_org is None


async def test_a_pick_not_marked_to_remember_is_not_stored(world):
    await assistant.bulk_create_tasks(make_req(world, assistant.ActionItem(
        title="One off", assignee_name="Meena", assignees=pick({"name": "Meena", "email": "meena@outside.com"}))))
    assert world.db.owner_aliases.count_documents({}) == 0


# ================================================================ the person asking is a name in the minutes too
async def test_the_signed_in_person_is_found_by_name_even_with_no_team_record(world):
    out = await assistant._mom_task_cards(world.db, world.org, world.owner_uid, "me@boss.in", "Pull open items from the MOM", "Meena Iyer")
    meena = out["action_items"][4]["owners"][0]
    assert (meena["status"], meena["email"], meena["display"]) == ("ok", "me@boss.in", "Meena Iyer")
    assert "**Meena** is not on your team" not in out["answer"]


async def test_only_a_name_that_is_all_part_of_theirs_is_them(world):
    out = await assistant._mom_task_cards(world.db, world.org, world.owner_uid, "me@boss.in", "Pull open items from the MOM", "Meena Iyer")
    assert out["action_items"][4]["owners"][0]["status"] == "ok"
    other = await assistant._mom_task_cards(world.db, world.org, world.owner_uid, "me@boss.in", "Pull open items from the MOM", "Kavya Menon")
    assert other["action_items"][4]["owners"][0]["status"] == "missing"


async def test_a_team_member_and_the_asker_with_the_same_first_name_are_two_choices(world):
    world.db.employees.insert_one({"organization_id": world.org, "full_name": "Asha Menon", "email": "asha.m@x.in", "role": "employee"})
    out = await assistant._mom_task_cards(world.db, world.org, world.owner_uid, "boss@x.in", "Pull open items from the MOM", "Asha Boss")
    owner = out["action_items"][0]["owners"][0]
    assert owner["status"] == "choose" and {o["email"] for o in owner["options"]} == {"asha@x.in", "asha.m@x.in", "boss@x.in"}


async def test_the_name_comes_with_the_ask(world):
    assert assistant.ChatContext(user_name="Meena Iyer").user_name == "Meena Iyer"
