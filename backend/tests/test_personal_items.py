"""Only for me / Share with owner.

An employee can keep a task or a goal to themselves. It is then seen by that person only: not by the owner, not by
colleagues of the department, and it is left out of team counts, reports, alerts and live updates. Shared with the
owner it works like any other task (the owner can approve it). All offline (mongomock).
"""
from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import HTTPException

import app.api.employees as employees_api
import app.api.goals as goals_api
import app.api.tasks as tasks_api
from app.api.websocket import manager as ws_manager
from app.core.personal import NOT_PERSONAL, can_see, is_personal, visible_to_query


def person(uid, email, role="employee"):
    return SimpleNamespace(id=uid, uid=uid, email=email, custom_claims={"role": role})


@pytest.fixture
def world(offline_db, monkeypatch):
    env = offline_db
    env.owner = person(env.owner_uid, env.owner_email, "owner")
    env.emp_user = person("emp-uid", env.emp)
    env.mgr_user = person("mgr-uid", env.mgr)
    for email, dept in ((env.emp, "Sales"), (env.mgr, "Sales")):
        env.db.org_chart_members.update_one({"email": email}, {"$set": {"department": dept}})

    async def nothing(**kw):
        return None
    import app.core.intelligence as intel
    monkeypatch.setattr(intel, "analyze_goal_department", nothing)
    return env


async def make_task(env, user, **fields):
    body = tasks_api.TaskCreate(title=fields.pop("title", "Call the supplier"), organization_id=env.org, **fields)
    return (await tasks_api.create_task(body, organization_id=None, current_user=user))["task"]


async def make_goal(env, user, **fields):
    body = goals_api.GoalCreate(title=fields.pop("title", "Learn the product"), organization_id=env.org, **fields)
    return (await goals_api.create_goal(body, current_user=user))["goal"]


async def tasks_seen_by(env, user):
    out = await tasks_api.list_tasks(organization_id=env.org, overdue=False, escalation_level=None, current_user=user)
    return {t["title"] for t in out["tasks"]}


async def goals_seen_by(env, user):
    return {g["title"] for g in (await goals_api.list_goals(organization_id=env.org, current_user=user))["goals"]}


async def code_of(awaitable):
    with pytest.raises(HTTPException) as e:
        await awaitable
    return e.value.status_code


# ------------------------------------------------------------------ tasks: making one
async def test_an_only_for_me_task_belongs_to_the_person_alone(world):
    t = await make_task(world, world.emp_user, personal=True, assignee_id=[world.mgr], reviewers=[world.mgr])   # a colleague is ignored
    assert t["personal"] is True and t["assignee_id"] == [world.emp] and t["reviewers"] == [] and t["created_by"] == "emp-uid"


async def test_without_the_choice_a_task_is_shared_as_before(world):
    t = await make_task(world, world.emp_user, assignee_id=[world.mgr])
    assert t["personal"] is False and t["assignee_id"] == [world.mgr]


async def test_the_owner_never_makes_a_personal_task(world):
    t = await make_task(world, world.owner, personal=True, assignee_id=[world.emp])
    assert t["personal"] is False and t["assignee_id"] == [world.emp]


async def test_a_stranger_cannot_make_a_personal_task_in_the_company(world):
    stranger = person("x-uid", "stranger@else.test")
    assert await code_of(make_task(world, stranger, personal=True)) == 403


# ------------------------------------------------------------------ tasks: who sees it
async def test_the_owner_and_colleagues_do_not_see_it_but_the_person_does(world):
    await make_task(world, world.emp_user, title="Mine", personal=True)
    await make_task(world, world.emp_user, title="Shared", personal=False)
    assert await tasks_seen_by(world, world.emp_user) == {"Mine", "Shared"}
    assert await tasks_seen_by(world, world.owner) == {"Shared"}
    assert await tasks_seen_by(world, world.mgr_user) == set()


async def test_the_owner_cannot_open_change_delete_comment_or_approve_it(world):
    tid = str((await make_task(world, world.emp_user, personal=True))["_id"])
    assert await code_of(tasks_api.get_task(tid, current_user=world.owner)) == 404
    assert await code_of(tasks_api.update_task(tid, tasks_api.TaskUpdate(title="x"), current_user=world.owner)) == 404
    assert await code_of(tasks_api.delete_task(tid, current_user=world.owner)) == 404
    assert await code_of(tasks_api.add_comment(tid, tasks_api.TaskComment(content="hi"), current_user=world.owner)) == 404
    assert await code_of(tasks_api.approve_task(tid, current_user=world.owner)) == 404
    assert await code_of(tasks_api.complete_task(tid, current_user=world.owner)) == 404
    assert await code_of(tasks_api.ask_task_ai(tid, tasks_api.TaskAsk(question="what?"), current_user=world.owner)) == 404
    assert world.db.tasks.find_one({"_id": ObjectId(tid)})["title"] == "Call the supplier"


async def test_a_colleague_cannot_open_it_either(world):
    tid = str((await make_task(world, world.emp_user, personal=True))["_id"])
    assert await code_of(tasks_api.get_task(tid, current_user=world.mgr_user)) == 404
    assert (await tasks_api.get_task(tid, current_user=world.emp_user))["task"]["title"] == "Call the supplier"


async def test_the_owner_looking_at_an_employees_list_does_not_see_it(world):
    await make_task(world, world.emp_user, title="Mine", personal=True)
    await make_task(world, world.emp_user, title="Shared", assignee_id=[world.emp])
    as_owner = await employees_api.get_employee_tasks(org_id=world.org, email=world.emp, current_user=world.owner)
    assert {t["title"] for t in as_owner["tasks"]} == {"Shared"}
    as_self = await employees_api.get_employee_tasks(org_id=world.org, email=world.emp, current_user=world.emp_user)
    assert {t["title"] for t in as_self["tasks"]} == {"Mine", "Shared"}


# ------------------------------------------------------------------ tasks: finishing one
async def test_finishing_a_personal_task_needs_no_approval_and_the_date_stays_free(world):
    tid = str((await make_task(world, world.emp_user, personal=True))["_id"])
    done = (await tasks_api.complete_task(tid, current_user=world.emp_user))["task"]
    assert done["status"] == "completed"
    # no approval step for it, and the finished task's date is not locked (that lock is for work the owner signs off)
    await tasks_api.update_task(tid, tasks_api.TaskUpdate(due_date="2031-01-05"), current_user=world.emp_user)
    assert world.db.tasks.find_one({"_id": ObjectId(tid)})["due_date"].startswith("2031-01-05")
    assert await code_of(tasks_api.approve_task(tid, current_user=world.emp_user)) == 400
    reopened = (await tasks_api.update_task(tid, tasks_api.TaskUpdate(status="in_progress"), current_user=world.emp_user))["task"]
    assert reopened["status"] == "in_progress"


async def test_a_shared_task_still_waits_for_the_owner(world):
    tid = str((await make_task(world, world.emp_user, personal=False))["_id"])
    await tasks_api.complete_task(tid, current_user=world.emp_user)
    assert (await tasks_api.approve_task(tid, current_user=world.owner))["task"]["status"] == "approved"


# ------------------------------------------------------------------ tasks: share with the owner, never back
async def test_sharing_shows_it_to_the_owner_and_it_cannot_be_hidden_again(world):
    tid = str((await make_task(world, world.emp_user, title="Mine", personal=True))["_id"])
    assert "Mine" not in await tasks_seen_by(world, world.owner)
    shared = (await tasks_api.update_task(tid, tasks_api.TaskUpdate(personal=False), current_user=world.emp_user))["task"]
    assert shared["personal"] is False
    assert "Mine" in await tasks_seen_by(world, world.owner)
    assert await code_of(tasks_api.update_task(tid, tasks_api.TaskUpdate(personal=True), current_user=world.emp_user)) == 400


async def test_a_personal_task_cannot_be_given_to_someone_while_it_stays_personal(world):
    tid = str((await make_task(world, world.emp_user, personal=True))["_id"])
    assert await code_of(tasks_api.update_task(tid, tasks_api.TaskUpdate(assignee_id=[world.mgr]), current_user=world.emp_user)) == 400
    assert await code_of(tasks_api.update_task(tid, tasks_api.TaskUpdate(reviewers=[world.mgr]), current_user=world.emp_user)) == 400


async def test_the_owner_cannot_make_a_task_personal(world):
    tid = str((await make_task(world, world.owner, assignee_id=[world.emp]))["_id"])
    assert await code_of(tasks_api.update_task(tid, tasks_api.TaskUpdate(personal=True), current_user=world.emp_user)) == 400


# ------------------------------------------------------------------ goals
async def test_a_personal_goal_is_seen_by_its_person_only(world):
    g = await make_goal(world, world.emp_user, title="Mine", personal=True, department="Sales", assignee_id=[world.mgr])
    assert g["personal"] is True and g["assignee_id"] == [world.emp] and g["reviewer_id"] == []
    await make_goal(world, world.emp_user, title="Team", personal=False, department="Sales")
    assert await goals_seen_by(world, world.emp_user) == {"Mine", "Team"}
    assert await goals_seen_by(world, world.owner) == {"Team"}
    assert await goals_seen_by(world, world.mgr_user) == {"Team"}        # same department, still not theirs to see


async def test_nobody_else_can_open_change_or_review_a_personal_goal(world):
    gid = str((await make_goal(world, world.emp_user, personal=True, department="Sales"))["_id"])
    for who in (world.owner, world.mgr_user):
        assert await code_of(goals_api.get_goal(gid, current_user=who)) == 404
        assert await code_of(goals_api.update_goal(gid, goals_api.GoalUpdate(title="x"), current_user=who)) == 404
        assert await code_of(goals_api.delete_goal(gid, current_user=who)) == 404
        assert await code_of(goals_api.review_goal(gid, goals_api.ReviewRequest(action="approve"), current_user=who)) == 404
    assert (await goals_api.get_goal(gid, current_user=world.emp_user))["goal"]["title"] == "Learn the product"


async def test_the_person_can_delete_their_own_personal_goal_and_its_tasks(world):
    gid = str((await make_goal(world, world.emp_user, personal=True))["_id"])
    t = await make_task(world, world.emp_user, goal_id=gid)
    assert t["personal"] is True                                        # under a personal goal, so personal too
    await goals_api.delete_goal(gid, current_user=world.emp_user)
    assert world.db.goals.find_one({"_id": ObjectId(gid)}) is None and world.db.tasks.count_documents({"goal_id": gid}) == 0


async def test_a_personal_task_cannot_sit_under_a_shared_goal(world):
    gid = str((await make_goal(world, world.owner, title="Company goal", department="Sales"))["_id"])
    assert await code_of(make_task(world, world.emp_user, personal=True, goal_id=gid)) == 400


async def test_a_task_under_somebody_elses_personal_goal_is_refused(world):
    gid = str((await make_goal(world, world.emp_user, personal=True))["_id"])
    assert await code_of(make_task(world, world.mgr_user, goal_id=gid)) == 404


async def test_a_personal_goal_cannot_sit_under_a_shared_one(world):
    parent = str((await make_goal(world, world.owner, title="Company goal", department="Sales"))["_id"])
    assert await code_of(make_goal(world, world.emp_user, personal=True, parent_goal_id=parent)) == 400
    mine = str((await make_goal(world, world.emp_user, title="Mine", personal=True))["_id"])
    sub = await make_goal(world, world.emp_user, title="Step", parent_goal_id=mine)         # a sub-goal of a personal goal is personal
    assert sub["personal"] is True


async def test_finishing_every_task_of_a_personal_goal_completes_it_without_a_review(world):
    gid = str((await make_goal(world, world.emp_user, personal=True))["_id"])
    tid = str((await make_task(world, world.emp_user, goal_id=gid))["_id"])
    await tasks_api.complete_task(tid, current_user=world.emp_user)
    assert world.db.goals.find_one({"_id": ObjectId(gid)})["status"] == "completed"
    shared = str((await make_goal(world, world.owner, title="Company goal", department="Sales"))["_id"])
    other = str((await make_task(world, world.owner, goal_id=shared, assignee_id=[world.emp]))["_id"])
    await tasks_api.complete_task(other, current_user=world.emp_user)
    assert world.db.goals.find_one({"_id": ObjectId(shared)})["status"] == "pending_review"    # a shared goal still waits for the owner


async def test_sharing_a_goal_shares_its_tasks_and_sub_goals(world):
    gid = str((await make_goal(world, world.emp_user, title="Mine", personal=True))["_id"])
    await make_goal(world, world.emp_user, title="Step", parent_goal_id=gid)
    await make_task(world, world.emp_user, title="Do it", goal_id=gid)
    assert await goals_seen_by(world, world.owner) == set() and await tasks_seen_by(world, world.owner) == set()
    await goals_api.update_goal(gid, goals_api.GoalUpdate(personal=False), current_user=world.emp_user)
    assert await goals_seen_by(world, world.owner) == {"Mine", "Step"}
    assert await tasks_seen_by(world, world.owner) == {"Do it"}
    assert await code_of(goals_api.update_goal(gid, goals_api.GoalUpdate(personal=True), current_user=world.emp_user)) == 400


async def test_a_task_of_a_personal_goal_cannot_be_shared_on_its_own(world):
    gid = str((await make_goal(world, world.emp_user, personal=True))["_id"])
    tid = str((await make_task(world, world.emp_user, goal_id=gid))["_id"])
    assert await code_of(tasks_api.update_task(tid, tasks_api.TaskUpdate(personal=False), current_user=world.emp_user)) == 400


# ------------------------------------------------------------------ everything else that reads the team's work
async def test_company_reports_and_alerts_leave_personal_items_out(world):
    from app.api.reports import ReportRequest, build_report_content
    from app.core.owner_alerts import open_items_of

    await make_task(world, world.emp_user, title="Mine", personal=True)
    await make_task(world, world.emp_user, title="Shared", assignee_id=[world.emp])
    await make_goal(world, world.emp_user, title="My goal", personal=True)
    content = build_report_content(world.db, world.org, ReportRequest(organization_id=world.org))
    assert "Mine" not in str(content) and "My goal" not in str(content)
    assert {i["title"] for i in open_items_of(world.db, world.org)} == {"Shared"}


async def test_a_personal_task_is_never_copied_into_the_owners_zoho(world, monkeypatch):
    calls = []

    class FakeTasks:
        def __init__(self, db):
            pass

        async def ensure_group(self, *a, **k):
            calls.append("group")
            return "g1"

        async def create_group_task(self, *a, **k):
            calls.append("group task")
            return "gt1"

        async def create_personal_task(self, *a, **k):
            calls.append("personal task")
            return "pt1"

    class FakeOAuth:
        def __init__(self, db):
            pass

        async def get_valid_token(self, user_id):
            return "owner-token"

    async def token_for(db, email, org_id):
        return "person-token"

    import app.api.meetings as meetings
    monkeypatch.setattr(tasks_api, "ZohoMailTasks", FakeTasks)
    monkeypatch.setattr(tasks_api, "ZohoOAuth", FakeOAuth)
    monkeypatch.setattr(meetings, "_resolve_token_for_email", token_for)
    world.db.organizations.update_one({"_id": ObjectId(world.org)}, {"$set": {"name": "Acme"}})

    base = {"title": "x", "organization_id": world.org, "assignee_id": [world.emp], "_id": str(ObjectId())}
    await tasks_api.sync_task_to_zoho(world.db, {**base, "personal": True}, world.org)
    assert calls == ["personal task"]                                   # only the person's own To-Do
    calls.clear()
    await tasks_api.sync_task_to_zoho(world.db, {**base, "_id": str(ObjectId())}, world.org)
    assert "group" in calls and "group task" in calls                   # a shared task still goes to the owner's side too


async def test_live_updates_of_a_personal_item_reach_only_its_person(world):
    class Socket:
        def __init__(self):
            self.got = []

        async def send_json(self, message):
            self.got.append(message)

    owner_ws, emp_ws = Socket(), Socket()
    ws_manager.active_connections[world.org] = {owner_ws, emp_ws}
    ws_manager.user_connections["emp-uid"] = {emp_ws}
    await ws_manager.broadcast_to_organization({"type": "task_created", "data": {"personal": True, "created_by": "emp-uid"}}, world.org)
    assert emp_ws.got and not owner_ws.got
    await ws_manager.broadcast_to_organization({"type": "task_created", "data": {"personal": False, "created_by": "emp-uid"}}, world.org)
    assert owner_ws.got                                                 # a shared one goes to everybody


def test_the_helpers():
    assert NOT_PERSONAL == {"personal": {"$ne": True}}
    assert is_personal({"personal": True}) and not is_personal({"personal": False}) and not is_personal({}) and not is_personal(None)
    mine = {"personal": True, "created_by": "u1", "assignee_email": "me@x.test"}
    assert can_see(mine, "u1", "me@x.test") and not can_see(mine, "u2", "you@x.test") and can_see({}, "u2", "you@x.test")
    assert visible_to_query(None) == NOT_PERSONAL
    assert visible_to_query("u1") == {"$or": [NOT_PERSONAL, {"created_by": "u1"}]}
