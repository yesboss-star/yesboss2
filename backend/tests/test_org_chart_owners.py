"""Who may change the org chart, and how owners are made (all offline).

* Only the primary owner and co-owners may add, edit, remove or make owners. A real employee is always refused.
* A co-owner can make more co-owners. Only the primary owner can take owner access away or remove another owner.
* Nobody can demote or remove the primary owner.
* A role change moves the profile and the sign-in claim together, or not at all.
* Removing someone also ends their access to the company. Every change is written to the audit log.
"""
import asyncio
import io
from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import HTTPException, UploadFile

import app.api.org_chart as org_chart


def person(uid, email):
    return SimpleNamespace(id=uid, uid=uid, email=email, custom_claims={})


@pytest.fixture
def world(offline_db, monkeypatch):
    db, org = offline_db.db, offline_db.org
    claims: list[tuple[str, dict]] = []
    monkeypatch.setattr(org_chart, "set_custom_user_claims", lambda uid, c: claims.append((uid, c)))

    db.users.insert_many([
        {"uid": "co-uid", "email": "co@test.local", "role": "owner", "organization_id": org},
        {"uid": "new-uid", "email": "new@test.local", "role": "employee", "organization_id": org},
        {"uid": "other-uid", "email": "other@test.local", "role": "employee", "organization_id": "6a701c5f6183f425010e0000"},
    ])
    db.organizations.update_one({"_id": ObjectId(org)}, {"$set": {"co_owners": ["co-uid"]}})

    # the shared fixture's two rows carry only an email; a real chart row always has a name, role and department
    db.org_chart_members.update_many({"full_name": {"$exists": False}}, {"$set": {"full_name": "Someone", "role": "team member", "department": "Sales"}})

    def row(email, manager=None, name=None):
        return str(db.org_chart_members.insert_one({
            "organization_id": org, "email": email, "full_name": name or email.split("@")[0], "role": "team member",
            "department": "Sales", "manager_email": manager,
        }).inserted_id)

    ids = SimpleNamespace(
        boss=row(offline_db.owner_email, name="Boss"),
        co=row("co@test.local", manager=offline_db.owner_email, name="Co"),
        new=row("new@test.local", manager=offline_db.owner_email, name="New"),
        ghost=row("ghost@test.local", manager=offline_db.owner_email, name="Ghost"),
        other=row("other@test.local", manager=offline_db.owner_email, name="Other"),
    )
    offline_db.ids = ids
    offline_db.claims = claims
    offline_db.primary = person(offline_db.owner_uid, offline_db.owner_email)
    offline_db.co_owner = person("co-uid", "co@test.local")
    offline_db.employee = person("emp-uid", offline_db.emp)
    return offline_db


def run(coro):
    return asyncio.run(coro)


def org_doc(w):
    return w.db.organizations.find_one({"_id": ObjectId(w.org)})


def refused(coro, code):
    with pytest.raises(HTTPException) as exc:
        run(coro)
    assert exc.value.status_code == code
    return exc.value.detail


# ---- employees can change nothing ------------------------------------------------------------------------------

def test_an_employee_is_refused_everywhere_on_the_org_chart(world):
    emp = world.employee
    people_before = world.db.org_chart_members.count_documents({"organization_id": world.org})
    refused(org_chart.add_org_member(org_chart.OrgMemberCreate(email="x@test.local", full_name="X", role="r", department="d"), organization_id=world.org, current_user=emp), 403)
    refused(org_chart.update_org_member(world.ids.new, org_chart.OrgMemberUpdate(full_name="Hacked"), current_user=emp), 403)
    refused(org_chart.delete_org_member(world.ids.new, current_user=emp), 403)
    refused(org_chart.make_member_owner(world.ids.new, current_user=emp), 403)
    refused(org_chart.make_member_employee(world.ids.co, current_user=emp), 403)
    upload = UploadFile(file=io.BytesIO(b"email\nx@test.local\n"), filename="people.csv")
    refused(org_chart.upload_org_chart(upload, organization_id=world.org, current_user=emp), 403)

    assert world.db.org_chart_members.count_documents({"organization_id": world.org}) == people_before   # nothing was added or removed
    assert world.db.org_chart_members.find_one({"_id": ObjectId(world.ids.new)})["full_name"] == "New"
    assert world.claims == []


# ---- making owners ---------------------------------------------------------------------------------------------

def test_the_primary_owner_can_make_someone_a_co_owner(world):
    out = run(org_chart.make_member_owner(world.ids.new, current_user=world.primary))
    assert out["changed"] is True
    assert "new-uid" in org_doc(world)["co_owners"]
    assert world.db.users.find_one({"uid": "new-uid"})["role"] == "owner"
    assert ("new-uid", {"role": "owner"}) in world.claims


def test_a_co_owner_can_make_more_co_owners(world):
    run(org_chart.make_member_owner(world.ids.new, current_user=world.co_owner))
    assert set(org_doc(world)["co_owners"]) == {"co-uid", "new-uid"}


def test_making_an_owner_twice_changes_nothing(world):
    run(org_chart.make_member_owner(world.ids.new, current_user=world.primary))
    claims_after_first = len(world.claims)
    out = run(org_chart.make_member_owner(world.ids.new, current_user=world.primary))
    assert out["changed"] is False
    assert org_doc(world)["co_owners"].count("new-uid") == 1
    assert len(world.claims) == claims_after_first


def test_someone_who_has_not_signed_up_cannot_be_made_an_owner(world):
    detail = refused(org_chart.make_member_owner(world.ids.ghost, current_user=world.primary), 409)
    assert "signed up" in detail
    assert org_doc(world)["co_owners"] == ["co-uid"]


def test_someone_from_another_company_cannot_be_made_an_owner(world):
    refused(org_chart.make_member_owner(world.ids.other, current_user=world.primary), 409)
    assert "other-uid" not in org_doc(world)["co_owners"]


def test_if_the_sign_in_claim_fails_nothing_changes(world, monkeypatch):
    def boom(uid, claims):
        raise RuntimeError("firebase down")

    monkeypatch.setattr(org_chart, "set_custom_user_claims", boom)
    refused(org_chart.make_member_owner(world.ids.new, current_user=world.primary), 500)
    assert org_doc(world)["co_owners"] == ["co-uid"]
    assert world.db.users.find_one({"uid": "new-uid"})["role"] == "employee"


# ---- taking owner access away ----------------------------------------------------------------------------------

def test_only_the_primary_owner_can_make_an_owner_an_employee(world):
    refused(org_chart.make_member_employee(world.ids.co, current_user=world.co_owner), 403)
    assert org_doc(world)["co_owners"] == ["co-uid"]

    out = run(org_chart.make_member_employee(world.ids.co, current_user=world.primary))
    assert out["changed"] is True
    assert org_doc(world)["co_owners"] == []
    assert world.db.users.find_one({"uid": "co-uid"})["role"] == "employee"
    assert ("co-uid", {"role": "employee"}) in world.claims


def test_nobody_can_demote_or_remove_the_primary_owner(world):
    refused(org_chart.make_member_employee(world.ids.boss, current_user=world.primary), 400)
    refused(org_chart.delete_org_member(world.ids.boss, current_user=world.primary), 400)
    refused(org_chart.delete_org_member(world.ids.boss, current_user=world.co_owner), 400)
    assert world.db.users.find_one({"uid": world.owner_uid})["role"] == "owner"
    assert world.db.org_chart_members.find_one({"_id": ObjectId(world.ids.boss)}) is not None


# ---- removing people -------------------------------------------------------------------------------------------

def test_removing_a_person_ends_their_access_but_keeps_their_work(world):
    world.db.tasks.insert_one({"organization_id": world.org, "title": "kept", "assignee_email": "new@test.local"})
    run(org_chart.delete_org_member(world.ids.new, current_user=world.primary))
    assert world.db.org_chart_members.find_one({"_id": ObjectId(world.ids.new)}) is None
    assert world.db.users.find_one({"uid": "new-uid"})["organization_id"] is None
    assert world.db.tasks.find_one({"title": "kept"}) is not None


def test_a_person_listed_twice_keeps_access_until_the_last_row_goes(world):
    again = world.db.org_chart_members.insert_one({"organization_id": world.org, "email": "new@test.local", "full_name": "New", "role": "x", "department": "d"}).inserted_id
    run(org_chart.delete_org_member(world.ids.new, current_user=world.primary))
    assert world.db.users.find_one({"uid": "new-uid"})["organization_id"] == world.org
    run(org_chart.delete_org_member(str(again), current_user=world.primary))
    assert world.db.users.find_one({"uid": "new-uid"})["organization_id"] is None


def test_removing_a_co_owner_needs_the_primary_owner_and_also_takes_their_owner_access(world):
    refused(org_chart.delete_org_member(world.ids.co, current_user=world.co_owner), 403)
    assert org_doc(world)["co_owners"] == ["co-uid"]

    run(org_chart.delete_org_member(world.ids.co, current_user=world.primary))
    assert org_doc(world)["co_owners"] == []
    assert world.db.users.find_one({"uid": "co-uid"})["role"] == "employee"
    assert world.db.users.find_one({"uid": "co-uid"})["organization_id"] is None


# ---- the chart itself ------------------------------------------------------------------------------------------

def test_owners_who_report_to_each_other_both_sit_at_the_top(world):
    world.db.org_chart_members.update_one({"_id": ObjectId(world.ids.boss)}, {"$set": {"manager_email": "co@test.local"}})
    tree = run(org_chart.get_org_tree(organization_id=world.org, current_user=world.primary))
    top = {n["email"]: n for n in tree["tree"]}
    assert world.owner_email in top and "co@test.local" in top
    assert top[world.owner_email]["owner"] == "primary" and top["co@test.local"]["owner"] == "co"
    reports = {c["email"] for c in top[world.owner_email]["children"]}
    assert "co@test.local" not in reports
    assert tree["viewer"] == {"is_owner": True, "is_primary": True}


def test_the_tree_says_who_has_an_account_and_what_the_viewer_may_do(world):
    tree = run(org_chart.get_org_tree(organization_id=world.org, current_user=world.co_owner))
    by_email = {m["email"]: m for m in tree["members"]}
    assert by_email["new@test.local"]["has_account"] is True and by_email["new@test.local"]["owner"] is None
    assert by_email["ghost@test.local"]["has_account"] is False
    assert tree["viewer"] == {"is_owner": True, "is_primary": False}

    as_employee = run(org_chart.get_org_tree(organization_id=world.org, current_user=world.employee))
    assert as_employee["viewer"] == {"is_owner": False, "is_primary": False}


# ---- the log ---------------------------------------------------------------------------------------------------

def test_every_change_is_written_to_the_audit_log(world):
    run(org_chart.make_member_owner(world.ids.new, current_user=world.co_owner))
    run(org_chart.delete_org_member(world.ids.ghost, current_user=world.primary))
    entries = list(world.db.audit_log.find({"action": {"$regex": "^org_chart\\."}}))
    seen = {(e["action"], e["actor_email"]) for e in entries}
    assert ("org_chart.make_owner", "co@test.local") in seen
    assert ("org_chart.remove_member", world.owner_email) in seen
    assert any("new@test.local" in e["detail"] for e in entries)


# ---- the chart shows everyone ----------------------------------------------------------------------------------

def find_node(nodes, email):
    for n in nodes:
        if n["email"] == email:
            return n
        hit = find_node(n["children"], email)
        if hit:
            return hit
    return None


def test_an_owner_with_an_account_but_no_chart_row_is_still_on_the_chart(world):
    world.db.org_chart_members.delete_one({"_id": ObjectId(world.ids.co)})
    tree = run(org_chart.get_org_tree(organization_id=world.org, current_user=world.primary))
    node = find_node(tree["tree"], "co@test.local")
    assert node is not None and node["virtual"] is True and node["owner"] == "co"
    assert node["id"] == "owner:co-uid"
    assert any(n["email"] == "co@test.local" for n in tree["tree"])      # a top-row owner, beside the primary owner


def test_a_virtual_owner_can_be_made_an_employee_but_not_edited_or_removed(world):
    world.db.org_chart_members.delete_one({"_id": ObjectId(world.ids.co)})
    refused(org_chart.update_org_member("owner:co-uid", org_chart.OrgMemberUpdate(full_name="X"), current_user=world.primary), 400)
    refused(org_chart.delete_org_member("owner:co-uid", current_user=world.primary), 400)
    run(org_chart.make_member_employee("owner:co-uid", current_user=world.primary))
    assert org_doc(world)["co_owners"] == []
    assert world.db.users.find_one({"uid": "co-uid"})["role"] == "employee"


def test_people_without_a_valid_manager_sit_under_the_primary_owner(world):
    world.db.org_chart_members.update_one({"_id": ObjectId(world.ids.new)}, {"$set": {"manager_email": "gone@test.local"}})
    world.db.org_chart_members.update_one({"_id": ObjectId(world.ids.ghost)}, {"$set": {"manager_email": None}})
    tree = run(org_chart.get_org_tree(organization_id=world.org, current_user=world.primary))
    top = {n["email"] for n in tree["tree"]}
    assert "new@test.local" not in top and "ghost@test.local" not in top    # nobody floats loose at the top
    primary = find_node(tree["tree"], world.owner_email)
    under = {c["email"] for c in primary["children"]}
    assert {"new@test.local", "ghost@test.local"} <= under
    assert find_node(tree["tree"], "new@test.local")["unplaced"] is True


def test_a_person_with_a_real_manager_stays_with_that_manager(world):
    world.db.org_chart_members.update_one({"_id": ObjectId(world.ids.new)}, {"$set": {"manager_email": "ghost@test.local"}})
    tree = run(org_chart.get_org_tree(organization_id=world.org, current_user=world.primary))
    ghost = find_node(tree["tree"], "ghost@test.local")
    assert "new@test.local" in {c["email"] for c in ghost["children"]}
    assert not find_node(tree["tree"], "new@test.local").get("unplaced")
