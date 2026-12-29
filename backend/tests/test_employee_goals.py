"""An employee can make goals for themselves and for their own department(s), and sees their department's goals."""
import asyncio
from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import HTTPException

import app.api.goals as goals_api


def _user(uid, email, role="employee"):
    return SimpleNamespace(id=uid, uid=uid, email=email, custom_claims={"role": role})


def _emp(env):
    return _user("emp-uid", env.emp)


def _mgr(env):
    return _user("mgr-uid", env.mgr)


def _owner(env):
    return _user(env.owner_uid, env.owner_email, "owner")


@pytest.fixture
def world(offline_db, monkeypatch):
    env = offline_db
    # no AI in tests: it would pick nothing, so the person's main department is used
    async def nothing(**kw):
        return None
    import app.core.intelligence as intel
    monkeypatch.setattr(intel, "analyze_goal_department", nothing)
    env.db.org_chart_members.update_one({"email": env.emp}, {"$set": {"department": "Sales", "departments": ["Sales", "Operations"], "full_name": "Esha"}})
    env.db.org_chart_members.update_one({"email": env.mgr}, {"$set": {"department": "Sales", "full_name": "Manu"}})
    env.db.org_chart_members.insert_one({"organization_id": env.org, "email": "fin@x.test", "department": "Finance", "full_name": "Fin"})
    return env


def _make(env, user, **fields):
    body = goals_api.GoalCreate(title=fields.pop("title", "Win ten new customers"), organization_id=env.org, **fields)
    return asyncio.run(goals_api.create_goal(body, current_user=user))


def _err(env, user, **fields):
    with pytest.raises(HTTPException) as e:
        _make(env, user, **fields)
    return e.value


def _listed(env, user):
    return {g["title"] for g in asyncio.run(goals_api.list_goals(organization_id=env.org, current_user=user))["goals"]}


def _stored(env, title="Win ten new customers"):
    return env.db.goals.find_one({"title": title})


# ------------------------------------------------------------------ making goals
def test_an_employee_can_make_their_own_goal(world):
    _make(world, _emp(world))
    g = _stored(world)
    assert g["assignee_id"] == [world.emp] and g["department"] == "Sales" and g["created_by"] == "emp-uid" and g["is_default"] is False


def test_a_goal_for_a_second_department_is_allowed_but_only_for_people_in_it(world):
    _make(world, _emp(world), department="Operations")                                 # the employee is in Operations too
    assert _stored(world)["department"] == "Operations"
    assert _err(world, _emp(world), title="Other", department="Operations", assignee_id=[world.mgr]).status_code == 403   # the manager is not


def test_a_department_goal_can_go_to_people_in_that_department(world):
    _make(world, _emp(world), department="Sales", assignee_id=[world.emp, world.mgr])
    assert set(_stored(world)["assignee_id"]) == {world.emp, world.mgr}


def test_an_employee_cannot_make_a_goal_for_another_department(world):
    assert _err(world, _emp(world), department="Finance").status_code == 403
    assert _stored(world) is None


def test_the_department_check_ignores_case_and_spaces(world):
    _make(world, _emp(world), department=" sales ")
    assert _stored(world)


def test_an_employee_cannot_hand_a_goal_to_someone_outside_the_department(world):
    assert _err(world, _emp(world), department="Sales", assignee_id=["fin@x.test"]).status_code == 403
    assert _stored(world) is None


def test_with_no_department_a_goal_can_only_go_to_themselves(world):
    world.db.org_chart_members.update_one({"email": world.emp}, {"$unset": {"department": "", "departments": ""}})
    _make(world, _emp(world))
    g = _stored(world)
    assert g["department"] == "" and g["assignee_id"] == [world.emp]
    assert _err(world, _emp(world), title="Other", assignee_id=[world.mgr]).status_code == 403


def test_an_employee_cannot_set_a_reviewer_or_a_default_goal(world):
    _make(world, _emp(world), reviewer_id=[world.mgr], reviewer_name=["Manu"], is_default=True)
    g = _stored(world)
    assert g["reviewer_id"] == [] and g["is_default"] is False


def test_an_outsider_cannot_make_a_goal_in_the_company(world):
    assert _err(world, _user("x-uid", "stranger@else.test")).status_code == 403


def test_a_sub_goal_must_hang_under_a_goal_the_person_can_see(world):
    _make(world, _owner(world), title="Secret", department="Finance")
    secret = str(_stored(world, "Secret")["_id"])
    assert _err(world, _emp(world), title="Child", parent_goal_id=secret).status_code == 403
    _make(world, _owner(world), title="Sales plan", department="Sales")
    ok = str(_stored(world, "Sales plan")["_id"])
    _make(world, _emp(world), title="Child", parent_goal_id=ok)
    assert str(_stored(world, "Child")["_id"]) in _stored(world, "Sales plan")["sub_goal_ids"]


def test_the_owner_is_not_limited(world):
    _make(world, _owner(world), department="Finance", assignee_id=["fin@x.test"], reviewer_id=[world.mgr], is_default=True)
    g = _stored(world)
    assert g["department"] == "Finance" and g["reviewer_id"] == [world.mgr] and g["is_default"] is True


# ------------------------------------------------------------------ seeing goals
def test_an_employee_sees_their_departments_goals_and_not_others(world):
    _make(world, _owner(world), title="Sales target", department="Sales")
    _make(world, _owner(world), title="Ops uptime", department="operations")
    _make(world, _owner(world), title="Budget", department="Finance")
    assert _listed(world, _emp(world)) == {"Sales target", "Ops uptime"}
    assert _listed(world, _mgr(world)) == {"Sales target"}
    assert _listed(world, _owner(world)) == {"Sales target", "Ops uptime", "Budget"}


def test_a_goal_an_employee_made_is_seen_by_their_department(world):
    _make(world, _emp(world), title="Mine", department="Sales")
    assert "Mine" in _listed(world, _mgr(world))
    assert "Mine" not in _listed(world, _user("fin-uid", "fin@x.test"))


def test_opening_a_department_goal(world):
    _make(world, _owner(world), title="Sales target", department="Sales")
    _make(world, _owner(world), title="Budget", department="Finance")
    sales, budget = str(_stored(world, "Sales target")["_id"]), str(_stored(world, "Budget")["_id"])
    assert asyncio.run(goals_api.get_goal(sales, current_user=_mgr(world)))["goal"]["title"] == "Sales target"
    with pytest.raises(HTTPException) as e:
        asyncio.run(goals_api.get_goal(budget, current_user=_mgr(world)))
    assert e.value.status_code == 403


def test_a_department_goal_does_not_let_the_viewer_delete_or_approve_it(world):
    _make(world, _owner(world), title="Sales target", department="Sales")
    gid = str(_stored(world, "Sales target")["_id"])
    with pytest.raises(HTTPException) as e:
        asyncio.run(goals_api.delete_goal(gid, current_user=_mgr(world)))
    assert e.value.status_code == 403
