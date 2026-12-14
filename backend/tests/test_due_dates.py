"""Assigning a task always carries a deadline: the one the person said, else 3 working days, changeable before it is created."""
import asyncio
import json
from datetime import date
from types import SimpleNamespace

import pytest

import app.api.assistant as assistant
import app.api.request_split as split_api
from app.core.request_splitter import build_prompt, parse_response, settle
from app.utils.dates import add_working_days, default_due_date, stated_date

TODAY = date(2026, 12, 2)   # a Wednesday


# ============================================================================================ the date helpers
def test_working_days_skip_the_weekend():
    assert add_working_days(date(2026, 12, 2), 3) == date(2026, 12, 7)     # Wed + 3 working days = Mon
    assert add_working_days(date(2026, 12, 4), 3) == date(2026, 12, 9)     # Fri + 3 = Wed
    assert add_working_days(date(2026, 12, 5), 1) == date(2026, 12, 7)     # Saturday + 1 = Monday
    assert add_working_days(date(2026, 12, 2), 0) == date(2026, 12, 2)
    assert default_due_date(TODAY) == "2026-12-07"


@pytest.mark.parametrize("value,expected", [
    ("2026-12-09", "2026-12-09"), ("2026-12-09T00:00:00", "2026-12-09"), ("2026-12-02", "2026-12-02"),   # today still counts
    ("2026-12-01", None), ("2020-01-01", None),                                                           # the past is not a deadline
    ("2026-02-31", None), ("tomorrow", None), ("", None), (None, None), ("09/12/2026", None),
])
def test_only_a_real_date_that_is_not_in_the_past_is_a_stated_deadline(value, expected):
    assert stated_date(value, TODAY) == expected


# ============================================================================================ the several-requests card
def test_the_ai_is_told_todays_date_so_friday_can_be_worked_out():
    prompt = build_prompt("do x by Friday", ["Krisha Suchak"], TODAY)
    assert "Today is Wednesday 2026-12-02." in prompt and "Krisha Suchak" in prompt


def reply(*items):
    return json.dumps({"requests": list(items)})


def item(**over):
    return {"kind": "task", "title": "T", "description": "d", "assignee_name": "Jahira Ghanchi", **over}


def test_a_stated_deadline_is_kept_a_bad_one_is_dropped():
    parsed = parse_response(reply(item(due_date="2026-12-04"), item(due_date="2020-01-01"), item(due_date="soon"), item()), TODAY)
    assert [p["due_date"] for p in parsed] == ["2026-12-04", None, None, None]


def test_every_task_row_has_a_date_a_meeting_does_not():
    task = {"kind": "task", "text": "t", "title": "T", "description": "d", "priority": "medium", "assignee_name": "", "attendee_names": [],
            "meeting_title": "", "due_date": "2026-12-04"}
    stated = settle(task, 0, [], [], [], [], "2026-12-07")
    assert (stated["due_date"], stated["due_is_default"]) == ("2026-12-04", False)
    default = settle({**task, "due_date": None}, 1, [], [], [], [], "2026-12-07")
    assert (default["due_date"], default["due_is_default"]) == ("2026-12-07", True)
    meeting = settle({**task, "kind": "meeting", "due_date": None}, 2, [], [], ["Siddharth"], [], "2026-12-07")
    assert meeting["due_date"] is None


@pytest.fixture
def world(offline_db, monkeypatch):
    for name, email in (("Jahira Ghanchi", "jahira@x.in"), ("Siddharth Shah", "sid@x.in")):
        offline_db.db.employees.insert_one({"organization_id": offline_db.org, "full_name": name, "email": email, "role": "employee"})
    monkeypatch.setattr(split_api, "today_local", lambda: TODAY)
    offline_db.user = SimpleNamespace(id="u", uid="u", email="owner@x.in")
    return offline_db


async def test_the_endpoint_gives_each_task_its_deadline_or_the_default(world, monkeypatch):
    seen = {}

    async def fake_model(prompt, system):
        seen["prompt"] = prompt
        return reply(item(title="Sooner", due_date="2026-12-04"), item(title="Unstated"))

    monkeypatch.setattr(split_api, "_ask_model", fake_model)
    msg = "please add a task for Jahira to send the report by Friday. Add a task for Jahira to tidy the folders."
    out = await split_api.split_requests(split_api.SplitBody(message=msg, organization_id=world.org), current_user=world.user)
    sooner, unstated = out["items"]
    assert (sooner["due_date"], sooner["due_is_default"]) == ("2026-12-04", False)
    assert (unstated["due_date"], unstated["due_is_default"]) == ("2026-12-07", True)
    assert "Today is Wednesday 2026-12-02." in seen["prompt"]


# ============================================================================================ the single-task preview and the assign step
async def test_the_single_task_preview_always_has_a_date(world, monkeypatch):
    async def no_steps(**kw):
        return []

    monkeypatch.setattr("app.core.intelligence.generate_tasks_from_goal", no_steps)
    monkeypatch.setattr("app.utils.dates.today_local", lambda: TODAY)
    base = {"assignee_name": "Jahira Ghanchi", "title": "Send the report"}
    params, _, error = await assistant._build_delegate_preview({**base, "due_date": "2099-01-15"}, world.db, world.org)
    assert error is None and (params["due_date"], params["due_is_default"]) == ("2099-01-15", False)
    params, _, _ = await assistant._build_delegate_preview(base, world.db, world.org)
    assert (params["due_date"], params["due_is_default"]) == ("2026-12-07", True)


async def delegate(world, monkeypatch, **fields):
    async def department(**kw):
        return "General"

    async def no_steps(**kw):
        return []

    monkeypatch.setattr("app.core.intelligence.analyze_goal_department", department)
    monkeypatch.setattr("app.core.intelligence.generate_tasks_from_goal", no_steps)
    req = assistant.DelegateRequest(
        title="Send the report", assignee_name="Jahira Ghanchi", item_type="task", create_tasks=False,
        context=assistant.ChatContext(user_email="owner@x.in", organization_id=world.org), **fields,
    )
    out = await assistant.delegate_task(req)
    await asyncio.sleep(0.1)
    return out


async def test_the_assign_step_stores_the_date_so_it_can_reach_the_to_do(world, monkeypatch):
    out = await delegate(world, monkeypatch, due_date="2026-12-09")
    # stored as the end of that day (like every other writer), so it is not flagged overdue when the day begins
    assert out["task"]["due_date"] == "2026-12-09T23:59:59"
    assert world.db.tasks.find_one({"title": "Send the report"})["due_date"] == "2026-12-09T23:59:59"
    assert world.db.notifications.count_documents({"type": "deadline_needed"}) == 0


async def test_a_task_assigned_without_a_date_reminds_the_person_who_created_it(world, monkeypatch):
    await delegate(world, monkeypatch)
    nudges = list(world.db.notifications.find({"type": "deadline_needed"}))
    assert len(nudges) == 1 and nudges[0]["title"] == "Task needs a deadline"
    assert nudges[0]["link"].startswith("/dashboard/task?task=")


async def test_tasks_made_from_ai_action_items_get_a_date_and_a_creator(world, monkeypatch):
    monkeypatch.setattr("app.utils.dates.today_local", lambda: TODAY)
    req = assistant.BulkCreateTasksRequest(
        organization_id=world.org,
        action_items=[assistant.ActionItem(title="Check the vendor list", assignee_name="Jahira Ghanchi"),
                      assistant.ActionItem(title="Send the invoice", assignee_name="Jahira Ghanchi", due_date="2099-03-01")],
        context=assistant.ChatContext(user_email="owner@x.in", organization_id=world.org),
    )
    await assistant.bulk_create_tasks(req)
    await asyncio.sleep(0.1)
    plain = world.db.tasks.find_one({"title": "Check the vendor list"})
    given = world.db.tasks.find_one({"title": "Send the invoice"})
    assert plain["due_date"] == "2026-12-07T23:59:59", "no date given: 3 working days"
    assert given["due_date"] == "2099-03-01T23:59:59"
    assert plain["created_by"] == given["created_by"] == "owner@x.in"


async def test_a_task_made_on_the_tasks_page_without_a_date_reminds_its_creator(world):
    import app.api.tasks as tasks_api

    owner = SimpleNamespace(id=world.owner_uid, uid=world.owner_uid, email=world.owner_email, custom_claims={"role": "owner"})
    await tasks_api.create_task(tasks_api.TaskCreate(title="No date", assignee_email=world.emp), organization_id=world.org, current_user=owner)
    await tasks_api.create_task(tasks_api.TaskCreate(title="Has date", assignee_email=world.emp, due_date="2026-12-20"), organization_id=world.org, current_user=owner)
    await asyncio.sleep(0.1)
    nudges = list(world.db.notifications.find({"type": "deadline_needed"}))
    assert len(nudges) == 1 and "No date" in nudges[0]["message"]


async def test_action_items_for_someone_not_on_the_org_chart_still_get_that_person(world, monkeypatch):
    """A new owner assigning to themselves is not on the org chart: the task must still carry them (and be flagged otherwise)."""
    monkeypatch.setattr("app.utils.dates.today_local", lambda: TODAY)
    req = assistant.BulkCreateTasksRequest(
        organization_id=world.org,
        action_items=[
            assistant.ActionItem(title="Self by email in the name", assignee_name="newowner@x.in", due_date="2099-04-02"),
            assistant.ActionItem(title="Self by email field", assignee_email="newowner@x.in"),
            assistant.ActionItem(title="Nobody known", assignee_name="Somebody Unknown"),
        ],
        context=assistant.ChatContext(user_email="newowner@x.in", organization_id=world.org),
    )
    out = await assistant.bulk_create_tasks(req)
    await asyncio.sleep(0.1)
    by_email_in_name = world.db.tasks.find_one({"title": "Self by email in the name"})
    by_email_field = world.db.tasks.find_one({"title": "Self by email field"})
    assert by_email_in_name["assignee_email"] == "newowner@x.in" and by_email_in_name["assignee_id"] == ["newowner@x.in"]
    assert by_email_field["assignee_email"] == "newowner@x.in" and by_email_field["assignee_id"] == ["newowner@x.in"]
    assert by_email_in_name["due_date"] == "2099-04-02T23:59:59", "the date the card carried is kept"
    assert out["unassigned"] == ["Nobody known"], "a task nobody could be found for is reported, not silent"
