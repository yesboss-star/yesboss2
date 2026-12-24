"""The org chart must draw whatever managers people were saved with (offline).

A person saved as their own manager used to make the tree reference itself: the page got an error and showed an empty
chart. Every name and address below is invented."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder

from app.api import employees as employees_api
from app.api import org_chart


def _member(org, email, manager=None, name=None):
    return {"organization_id": org, "email": email, "full_name": name or email.split("@")[0], "role": "staff",
            "department": "Ops", "title": "", "manager_email": manager}


@pytest.fixture
def chart(offline_db):
    db = offline_db.db
    db.org_chart_members.delete_many({})            # the shared fixture's two bare rows have no names

    owner = SimpleNamespace(id=offline_db.owner_uid, uid=offline_db.owner_uid, email=offline_db.owner_email,
                            user_metadata={}, custom_claims={"role": "owner"})

    class C:
        org = offline_db.org

        @staticmethod
        def add(*rows):
            db.org_chart_members.insert_many([_member(offline_db.org, *r) for r in rows])

        @staticmethod
        def raw_tree():
            result = asyncio.run(org_chart.get_org_tree(organization_id=offline_db.org, current_user=owner))
            json.dumps(jsonable_encoder(result))       # what FastAPI does with it: must not blow up
            return result

        @classmethod
        def tree(cls):
            """The chart without the primary owner's own box. The owner has no row in these tests, so the chart draws them
            as a virtual top node and puts everyone without a valid manager under them; the checks below are about how the
            people they added are arranged, so that one box is lifted away and its people become the top row."""
            result = cls.raw_tree()
            top = []
            for node in result["tree"]:
                top += node["children"] if node.get("virtual") and node.get("owner") == "primary" else [node]
            return {**result, "tree": top}

    return C


def _emails(nodes):
    out = []
    for n in nodes:
        out.append(n["email"])
        out += _emails(n["children"])
    return out


def test_a_normal_hierarchy_is_unchanged(chart):
    chart.add(("boss@x.test",), ("a@x.test", "boss@x.test"), ("b@x.test", "boss@x.test"), ("c@x.test", "a@x.test"))
    tree = chart.tree()["tree"]
    assert [n["email"] for n in tree] == ["boss@x.test"]
    assert [c["email"] for c in tree[0]["children"]] == ["a@x.test", "b@x.test"]
    assert [c["email"] for c in tree[0]["children"][0]["children"]] == ["c@x.test"]


def test_someone_who_reports_to_themselves_sits_at_the_top_and_the_chart_still_loads(chart):
    chart.add(("lone@x.test", "lone@x.test"), ("other@x.test",))
    tree = chart.tree()["tree"]
    assert sorted(_emails(tree)) == ["lone@x.test", "other@x.test"]
    assert {n["email"] for n in tree} == {"lone@x.test", "other@x.test"}


def test_a_self_manager_with_reports_keeps_them(chart):
    chart.add(("lead@x.test", "lead@x.test"), ("dev@x.test", "lead@x.test"))
    tree = chart.tree()["tree"]
    assert [n["email"] for n in tree] == ["lead@x.test"]
    assert [c["email"] for c in tree[0]["children"]] == ["dev@x.test"]


def test_two_people_who_report_to_each_other_each_appear_once(chart):
    chart.add(("a@x.test", "b@x.test"), ("b@x.test", "a@x.test"), ("c@x.test", "b@x.test"))
    tree = chart.tree()["tree"]
    seen = _emails(tree)
    assert sorted(seen) == ["a@x.test", "b@x.test", "c@x.test"]      # nobody lost, nobody twice


def test_a_longer_loop_is_broken_too(chart):
    chart.add(("a@x.test", "c@x.test"), ("b@x.test", "a@x.test"), ("c@x.test", "b@x.test"))
    assert sorted(_emails(chart.tree()["tree"])) == ["a@x.test", "b@x.test", "c@x.test"]


def test_a_manager_who_is_not_on_the_chart_puts_the_person_under_the_primary_owner(chart):
    chart.add(("a@x.test", "ghost@elsewhere.test"),)
    top = chart.raw_tree()["tree"]
    assert len(top) == 1 and top[0]["owner"] == "primary"                  # the owner is the top of the chart
    assert [c["email"] for c in top[0]["children"]] == ["a@x.test"]        # nobody floats loose beside them
    assert top[0]["children"][0]["unplaced"] is True


# ---------------------------------------------------------------- not saving it in the first place
def test_onboarding_ignores_a_manager_that_is_the_person_themselves(offline_db):
    db = offline_db.db
    me = db.org_chart_members.insert_one(_member(offline_db.org, "me@x.test")).inserted_id
    employees_api._sync_to_org_chart(db, employees_api.EmployeePersonaRequest(
        email="me@x.test", full_name="Me", organization_id=offline_db.org, role="Analyst", manager_id=str(me)))
    assert db.org_chart_members.find_one({"email": "me@x.test"})["manager_email"] is None


def test_onboarding_still_saves_a_real_manager(offline_db):
    db = offline_db.db
    boss = db.org_chart_members.insert_one(_member(offline_db.org, "boss@x.test")).inserted_id
    employees_api._sync_to_org_chart(db, employees_api.EmployeePersonaRequest(
        email="me@x.test", full_name="Me", organization_id=offline_db.org, role="Analyst", manager_id=str(boss)))
    assert db.org_chart_members.find_one({"email": "me@x.test"})["manager_email"] == "boss@x.test"


def test_an_owner_cannot_make_someone_their_own_manager(offline_db):
    db = offline_db.db
    owner = SimpleNamespace(id=offline_db.owner_uid, uid=offline_db.owner_uid, email=offline_db.owner_email,
                            user_metadata={}, custom_claims={"role": "owner"})
    mid = str(db.org_chart_members.insert_one(_member(offline_db.org, "me@x.test")).inserted_id)
    with pytest.raises(HTTPException) as e:
        asyncio.run(org_chart.update_org_member(mid, org_chart.OrgMemberUpdate(manager_email="ME@x.test"), owner))
    assert e.value.status_code == 422
    assert db.org_chart_members.find_one({"email": "me@x.test"}).get("manager_email") is None
