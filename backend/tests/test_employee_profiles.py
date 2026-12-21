"""Employee dashboard profiles, Phase 0: which dashboard pack a person gets, and who may read or change it."""

import asyncio
from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import HTTPException

import app.api.employee_profiles as ep
from app.core.dashboard_profiles import normalise_departments, resolve_profile


# ---------------------------------------------------------------- working out the pack from the text
@pytest.mark.parametrize("department, pack, family", [
    ("Sales", "sales", "sales"),
    ("Business Development", "sales", "sales"),
    ("Accounts", "finance", "finance"),
    ("Finance & Accounts", "finance", "finance"),
    ("HR", "hr", "hr"),
    ("Human Resources", "hr", "hr"),
    ("Payroll", "hr", "hr"),
    ("Engineering", "generic", "engineering"),    # a family with no pack of its own yet
    ("Operations", "generic", "operations"),
    ("Basket weaving", "generic", None),          # nothing we recognise
    ("", "generic", None),
])
def test_department_text_picks_the_pack(department, pack, family):
    profile = resolve_profile({"department": department})
    assert profile["pack"] == pack and profile["role_family"] == family
    assert profile["source"] == "default"


def test_an_account_manager_is_sales_not_finance():
    assert resolve_profile({"department": "", "title": "Key Account Manager"})["pack"] == "sales"
    assert resolve_profile({"department": "Accounts"})["pack"] == "finance"


def test_missing_member_gets_the_general_dashboard():
    assert resolve_profile(None)["pack"] == "generic"
    assert resolve_profile({})["departments"] == []


def test_job_title_is_the_fallback_when_the_department_says_nothing():
    assert resolve_profile({"department": "", "title": "Senior Sales Executive", "role": "employee"})["pack"] == "sales"
    assert resolve_profile({"department": "", "role": "employee"})["pack"] == "generic"   # "employee" says nothing


# ---------------------------------------------------------------- more than one department
def test_two_departments_give_a_main_dashboard_and_a_tab():
    profile = resolve_profile({"department": "Sales, Finance"})
    assert profile["departments"] == ["Sales", "Finance"]
    assert profile["pack"] == "sales" and profile["extra_packs"] == ["finance"]


def test_the_same_department_twice_or_in_another_case_is_one():
    assert normalise_departments(["Sales", "sales", " SALES "]) == ["Sales"]
    assert normalise_departments("Sales; ; Finance | Sales") == ["Sales", "Finance"]


def test_an_ampersand_is_part_of_a_name_not_a_separator():
    assert normalise_departments("Sales & Marketing") == ["Sales & Marketing"]
    assert normalise_departments("R&D") == ["R&D"]


def test_at_most_five_departments():
    assert len(normalise_departments([f"Dept {i}" for i in range(9)])) == 5


def test_a_generic_second_department_adds_no_tab():
    profile = resolve_profile({"department": "Sales", "departments": ["Sales", "Basket weaving"]})
    assert profile["extra_packs"] == []


def test_editing_the_old_department_field_wins_over_the_stored_list():
    """The existing edit form only writes `department`. If the owner changes it there, that is the newest word."""
    profile = resolve_profile({"department": "Finance", "departments": ["Sales", "Finance"]})
    assert profile["primary_department"] == "Finance" and profile["pack"] == "finance"
    assert profile["extra_packs"] == ["sales"]


# ---------------------------------------------------------------- the owner's pick, and AI suggestions
def test_the_owners_pick_beats_the_default():
    member = {"department": "Sales", "dashboard_profile": {"pack": "hr", "source": "manual", "status": "active"}}
    profile = resolve_profile(member)
    assert profile["pack"] == "hr" and profile["source"] == "manual"


def test_a_suggestion_is_shown_but_never_applied():
    member = {"department": "Sales", "dashboard_profile": {"pack": "finance", "source": "ai", "status": "suggested",
                                                           "confidence": 0.8, "evidence": "offer letter says Accountant"}}
    profile = resolve_profile(member)
    assert profile["pack"] == "sales"                      # still the default
    assert profile["suggestion"]["pack"] == "finance" and profile["suggestion"]["confidence"] == 0.8


def test_a_pack_that_does_not_exist_is_ignored():
    member = {"department": "Sales", "dashboard_profile": {"pack": "wizardry", "status": "active"}}
    assert resolve_profile(member)["pack"] == "sales"


# ---------------------------------------------------------------- the endpoints
def _user(uid, email, role="employee"):
    return SimpleNamespace(id=uid, uid=uid, email=email, custom_claims={"role": role})


def _owner(env):
    return _user(env.owner_uid, env.owner_email, "owner")


def _member_id(env, email):
    return str(env.db.org_chart_members.find_one({"organization_id": env.org, "email": email})["_id"])


def test_an_employee_reads_only_their_own_profile(offline_db):
    env = offline_db
    env.db.org_chart_members.update_one({"email": env.emp}, {"$set": {"department": "Sales", "full_name": "Emma"}})
    env.db.org_chart_members.update_one({"email": env.mgr}, {"$set": {"department": "Finance"}})
    mine = asyncio.run(ep.my_profile(current_user=_user("emp-uid", env.emp)))
    assert mine["is_member"] is True and mine["email"] == env.emp
    assert mine["profile"]["pack"] == "sales"
    # the manager, asking, gets the manager's own - there is no way to ask for someone else's
    theirs = asyncio.run(ep.my_profile(current_user=_user("mgr-uid", env.mgr)))
    assert theirs["email"] == env.mgr and theirs["profile"]["pack"] == "finance"


def test_someone_not_on_the_team_list_gets_the_general_dashboard(offline_db):
    env = offline_db
    out = asyncio.run(ep.my_profile(current_user=_owner(env)))
    assert out["is_member"] is False and out["profile"]["pack"] == "generic"


def test_only_the_owner_sees_the_whole_team(offline_db):
    env = offline_db
    out = asyncio.run(ep.org_profiles(organization_id=env.org, current_user=_owner(env)))
    assert out["total"] == 2 and {m["email"] for m in out["members"]} == {env.emp, env.mgr}
    with pytest.raises(HTTPException) as err:
        asyncio.run(ep.org_profiles(organization_id=env.org, current_user=_user("emp-uid", env.emp)))
    assert err.value.status_code == 403


def test_the_owner_can_pick_a_dashboard_and_go_back_to_automatic(offline_db):
    env = offline_db
    mid = _member_id(env, env.emp)
    env.db.org_chart_members.update_one({"email": env.emp}, {"$set": {"department": "Sales"}})
    out = asyncio.run(ep.set_profile(mid, ep.ProfileUpdate(pack="hr"), current_user=_owner(env)))
    assert out["profile"]["pack"] == "hr" and out["profile"]["source"] == "manual"
    out = asyncio.run(ep.set_profile(mid, ep.ProfileUpdate(pack="auto"), current_user=_owner(env)))
    assert out["profile"]["pack"] == "sales" and out["profile"]["source"] == "default"
    assert "dashboard_profile" not in env.db.org_chart_members.find_one({"email": env.emp})


def test_setting_departments_keeps_the_old_department_field_in_step(offline_db):
    env = offline_db
    mid = _member_id(env, env.emp)
    out = asyncio.run(ep.set_profile(mid, ep.ProfileUpdate(departments=["Finance", "Sales"]), current_user=_owner(env)))
    stored = env.db.org_chart_members.find_one({"email": env.emp})
    assert stored["department"] == "Finance" and stored["departments"] == ["Finance", "Sales"]
    assert out["profile"]["pack"] == "finance" and out["profile"]["extra_packs"] == ["sales"]


def test_changing_one_person_changes_nobody_else(offline_db):
    env = offline_db
    before = env.db.org_chart_members.find_one({"email": env.mgr})
    asyncio.run(ep.set_profile(_member_id(env, env.emp), ep.ProfileUpdate(pack="sales", role_family="sales"),
                               current_user=_owner(env)))
    assert env.db.org_chart_members.find_one({"email": env.mgr}) == before


def test_an_employee_cannot_change_a_profile_not_even_their_own(offline_db):
    env = offline_db
    with pytest.raises(HTTPException) as err:
        asyncio.run(ep.set_profile(_member_id(env, env.emp), ep.ProfileUpdate(pack="finance"),
                                   current_user=_user("emp-uid", env.emp)))
    assert err.value.status_code == 403
    assert "dashboard_profile" not in env.db.org_chart_members.find_one({"email": env.emp})


def test_another_companys_owner_cannot_change_this_companys_people(offline_db):
    env = offline_db
    other_org = env.db.organizations.insert_one({"name": "Other Co", "owner_id": "other-owner"}).inserted_id
    assert str(other_org) != env.org
    with pytest.raises(HTTPException) as err:
        asyncio.run(ep.set_profile(_member_id(env, env.emp), ep.ProfileUpdate(pack="finance"),
                                   current_user=_user("other-owner", "boss@other.test", "owner")))
    assert err.value.status_code == 403


@pytest.mark.parametrize("body, status", [
    (ep.ProfileUpdate(pack="wizardry"), 422),
    (ep.ProfileUpdate(role_family="wizard"), 422),
])
def test_unknown_choices_are_refused(offline_db, body, status):
    env = offline_db
    with pytest.raises(HTTPException) as err:
        asyncio.run(ep.set_profile(_member_id(env, env.emp), body, current_user=_owner(env)))
    assert err.value.status_code == status


def test_a_bad_or_missing_member_id_is_not_found(offline_db):
    env = offline_db
    for bad in ("not-an-id", str(ObjectId())):
        with pytest.raises(HTTPException) as err:
            asyncio.run(ep.set_profile(bad, ep.ProfileUpdate(pack="hr"), current_user=_owner(env)))
        assert err.value.status_code == 404


def test_the_options_list_what_can_be_chosen(offline_db):
    out = asyncio.run(ep.profile_options(current_user=_owner(offline_db)))
    assert {p["id"] for p in out["packs"]} == {"generic", "sales", "finance", "hr"}
    assert "engineering" in {f["id"] for f in out["role_families"]}
