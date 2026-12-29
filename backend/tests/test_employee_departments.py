"""A person in several departments: saved at sign-up, and reported to the My Day page with the dashboard each one brings."""
import asyncio
from types import SimpleNamespace

import pytest
from bson import ObjectId

import app.api.employee_dashboard as ed
import app.api.employees as emps
from app.core.dashboard_profiles import resolve_profile


def _emp(env):
    return SimpleNamespace(id="emp-uid", uid="emp-uid", email=env.emp, custom_claims={"role": "employee"})


def _save(env, **fields):
    req = emps.EmployeePersonaRequest(email=env.emp, organization_id=env.org, role="Executive", **fields)
    return asyncio.run(emps.save_employee_persona(req, current_user=_emp(env)))


# ------------------------------------------------------------------ what each department brings
def test_each_department_comes_with_its_dashboard():
    out = resolve_profile({"department": "Sales", "departments": ["Sales", "Operations", "Finance"]})
    assert out["department_packs"] == [
        {"name": "Sales", "pack": "sales"}, {"name": "Operations", "pack": "generic"}, {"name": "Finance", "pack": "finance"},
    ]


def test_one_department_is_one_entry():
    assert resolve_profile({"department": "Sales"})["department_packs"] == [{"name": "Sales", "pack": "sales"}]
    assert resolve_profile({})["department_packs"] == []


def test_the_main_department_uses_the_owners_pick():
    member = {"department": "Operations", "dashboard_profile": {"pack": "sales", "status": "active", "source": "manual"}}
    assert resolve_profile(member)["department_packs"][0] == {"name": "Operations", "pack": "sales"}


# ------------------------------------------------------------------ sign-up saves the list
def test_signup_saves_the_main_department_and_the_whole_list(offline_db):
    env = offline_db
    _save(env, department="Sales", departments=["Sales", " operations ", "Sales", "Finance"])
    member = env.db.org_chart_members.find_one({"email": env.emp})
    assert member["department"] == "Sales" and member["departments"] == ["Sales", "operations", "Finance"]
    assert env.db.employees.find_one({"email": env.emp})["departments"] == ["Sales", "operations", "Finance"]


def test_the_first_in_the_list_is_the_main_one_when_none_is_given(offline_db):
    env = offline_db
    _save(env, departments=["Finance", "Sales"])
    assert env.db.org_chart_members.find_one({"email": env.emp})["department"] == "Finance"


def test_an_old_client_that_sends_only_one_department_changes_nothing_else(offline_db):
    env = offline_db
    _save(env, department="Sales", departments=["Sales", "Finance"])
    _save(env, department="Sales")                      # no list sent: what was saved stays
    assert env.db.org_chart_members.find_one({"email": env.emp})["departments"] == ["Sales", "Finance"]


def test_picking_one_department_again_replaces_the_list(offline_db):
    env = offline_db
    _save(env, department="Sales", departments=["Sales", "Finance"])
    _save(env, department="Sales", departments=["Sales"])
    assert env.db.org_chart_members.find_one({"email": env.emp})["departments"] == ["Sales"]


# ------------------------------------------------------------------ the My Day page is told
def test_my_day_reports_every_department(offline_db):
    env = offline_db
    env.db.organizations.update_one({"_id": ObjectId(env.org)}, {"$set": {"features": {"employee_dashboard": True}}})
    _save(env, department="Operations", departments=["Operations", "Sales"])
    me = asyncio.run(ed.home(organization_id=env.org, current_user=_emp(env)))["me"]
    assert me["departments"] == [{"name": "Operations", "pack": "generic"}, {"name": "Sales", "pack": "sales"}]
    assert me["pack"] == "generic" and me["extra_packs"] == ["sales"]


@pytest.mark.parametrize("fields, count", [({"department": "Sales"}, 1), ({"department": "Sales", "departments": ["Sales", "Finance"]}, 2)])
def test_the_number_of_departments_is_what_was_saved(offline_db, fields, count):
    env = offline_db
    env.db.organizations.update_one({"_id": ObjectId(env.org)}, {"$set": {"features": {"employee_dashboard": True}}})
    _save(env, **fields)
    assert len(asyncio.run(ed.home(organization_id=env.org, current_user=_emp(env)))["me"]["departments"]) == count
