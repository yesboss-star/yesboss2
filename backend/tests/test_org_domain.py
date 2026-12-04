"""Claiming a company's e-mail domain needs proof, and only a proved domain is trusted (offline)."""
import asyncio

import pytest
from bson import ObjectId
from fastapi import HTTPException
from fastapi.testclient import TestClient

import app.api.employees as employees_api
from app.core.org_domain import FREE_MAIL_DOMAINS, normalize_domain, org_domain_verified, user_proves_domain
from app.dependencies.auth import get_current_user
from app.main import app

ORGS = "/api/v1/organizations"


class U:
    def __init__(self, uid, email, email_verified=False):
        self.id = uid
        self.uid = uid
        self.email = email
        self.email_verified = email_verified
        self.custom_claims = {}


@pytest.fixture
def world(offline_db):
    who = {"u": None}

    def current():
        if who["u"] is None:
            raise HTTPException(status_code=401, detail="Not authenticated")
        return who["u"]

    app.dependency_overrides[get_current_user] = current

    class W:
        db = offline_db.db
        seeded = offline_db
        c = TestClient(app)

        @staticmethod
        def person(uid, email, *, otp=False, firebase=False):
            W.db.users.insert_one({"uid": uid, "email": email, "role": "owner", "organization_id": None, "email_otp_verified": otp})
            who["u"] = U(uid, email, firebase)

        @staticmethod
        def create(name, domain):
            return W.c.post(ORGS, json={"name": name, "domain": domain})

        @staticmethod
        def org(org_id):
            return W.db.organizations.find_one({"_id": ObjectId(org_id)})

    yield W
    app.dependency_overrides.pop(get_current_user, None)


def _id(response):
    return response.json()["organization"]["_id"]


# ---------------------------------------------------------------- creating a company
def test_a_domain_is_verified_when_the_creator_proved_an_address_on_it(world):
    world.person("a-uid", "jo@newco.test", otp=True)
    r = world.create("NewCo", "newco.test")
    assert r.status_code == 200, r.text
    assert world.org(_id(r))["domain_verified"] is True


def test_an_address_verified_by_firebase_proves_the_domain_too(world):
    world.person("a-uid", "jo@newco.test", firebase=True)
    assert world.org(_id(world.create("NewCo", "newco.test")))["domain_verified"] is True


def test_an_unproven_address_does_not_verify_the_domain(world):
    world.person("a-uid", "jo@newco.test", otp=False, firebase=False)
    r = world.create("NewCo", "newco.test")
    assert r.status_code == 200  # the company is still created
    assert world.org(_id(r))["domain_verified"] is False


def test_an_address_on_another_domain_does_not_verify_it(world):
    world.person("a-uid", "jo@consultancy.test", otp=True)
    assert world.org(_id(world.create("Client Co", "clientco.test")))["domain_verified"] is False


def test_a_shared_mail_domain_can_never_be_claimed(world):
    world.person("a-uid", "jo@gmail.com", otp=True)
    assert world.org(_id(world.create("Jo Ltd", "gmail.com")))["domain_verified"] is False


def test_a_company_that_proved_its_domain_keeps_others_from_using_it(world):
    world.person("real-uid", "ceo@acme.test", otp=True)
    assert world.create("Acme", "acme.test").status_code == 200
    world.person("other-uid", "x@other.test", otp=True)
    r = world.create("Fake Acme", "acme.test")
    assert r.status_code == 409


def test_someone_who_only_typed_a_domain_cannot_lock_the_real_company_out(world):
    world.person("squatter-uid", "x@gmail.com", otp=True)
    squat = world.create("Squat", "acme.test")
    assert squat.status_code == 200 and world.org(_id(squat))["domain_verified"] is False
    world.person("real-uid", "ceo@acme.test", otp=True)
    real = world.create("Acme", "acme.test")
    assert real.status_code == 200 and world.org(_id(real))["domain_verified"] is True


def test_the_domain_lookup_returns_the_company_that_proved_it(world):
    world.person("squatter-uid", "x@gmail.com", otp=True)
    world.create("Squat", "acme.test")
    world.person("real-uid", "ceo@acme.test", otp=True)
    real_id = _id(world.create("Acme", "acme.test"))
    r = world.c.get(f"{ORGS}/by-domain/acme.test")
    assert r.status_code == 200 and r.json()["organization"]["_id"] == real_id


# ---------------------------------------------------------------- changing the domain later
def test_changing_to_a_domain_you_have_proved_verifies_it(world):
    world.person("a-uid", "jo@newco.test", otp=True)
    org_id = _id(world.create("NewCo", "something-else.test"))
    assert world.org(org_id)["domain_verified"] is False
    r = world.c.put(f"{ORGS}/{org_id}", json={"domain": "newco.test"})
    assert r.status_code == 200, r.text
    assert world.org(org_id)["domain_verified"] is True


def test_changing_to_a_domain_you_have_not_proved_is_unverified(world):
    world.person("a-uid", "jo@newco.test", otp=True)
    org_id = _id(world.create("NewCo", "newco.test"))
    assert world.c.put(f"{ORGS}/{org_id}", json={"domain": "someone-elses.test"}).status_code == 200
    assert world.org(org_id)["domain_verified"] is False


def test_a_verified_domain_cannot_be_taken_over_by_renaming(world):
    world.person("real-uid", "ceo@acme.test", otp=True)
    world.create("Acme", "acme.test")
    world.person("other-uid", "x@other.test", otp=True)
    mine = _id(world.create("Mine", "mine.test"))
    r = world.c.put(f"{ORGS}/{mine}", json={"domain": "acme.test"})
    assert r.status_code == 409
    assert world.org(mine)["domain"] == "mine.test"


def test_saving_other_details_leaves_the_domain_proof_alone(world):
    world.person("a-uid", "jo@newco.test", otp=True)
    org_id = _id(world.create("NewCo", "newco.test"))
    assert world.c.put(f"{ORGS}/{org_id}", json={"name": "NewCo Ltd", "domain": "newco.test"}).status_code == 200
    assert world.org(org_id)["domain_verified"] is True


# ---------------------------------------------------------------- what the domain is trusted for
def test_only_a_proved_domain_lets_verified_addresses_join(world):
    db, seeded = world.db, world.seeded
    db.organizations.update_one({"_id": ObjectId(seeded.org)}, {"$set": {"domain": "test.local", "domain_verified": False}})
    db.users.insert_one({"uid": "newbie-uid", "email": "newbie@test.local", "email_otp_verified": True})
    newbie = U("newbie-uid", "newbie@test.local")
    assert asyncio.run(employees_api._may_join_org(db, seeded.org, newbie)) is False
    db.organizations.update_one({"_id": ObjectId(seeded.org)}, {"$set": {"domain_verified": True}})
    assert asyncio.run(employees_api._may_join_org(db, seeded.org, newbie)) is True


# ---------------------------------------------------------------- companies made before the flag existed
def test_an_older_company_is_trusted_when_its_owner_is_on_the_domain(world):
    db, seeded = world.db, world.seeded  # owner is owner@test.local, the company has no flag
    db.organizations.update_one({"_id": ObjectId(seeded.org)}, {"$set": {"domain": "test.local"}})
    assert org_domain_verified(db, world.org(seeded.org)) is True


def test_an_older_company_is_not_trusted_when_its_owner_is_elsewhere(world):
    db, seeded = world.db, world.seeded
    db.organizations.update_one({"_id": ObjectId(seeded.org)}, {"$set": {"domain": "somebody-elses.test"}})
    assert org_domain_verified(db, world.org(seeded.org)) is False


def test_an_explicit_flag_wins_over_the_owner_check(world):
    db, seeded = world.db, world.seeded
    db.organizations.update_one({"_id": ObjectId(seeded.org)}, {"$set": {"domain": "test.local", "domain_verified": False}})
    assert org_domain_verified(db, world.org(seeded.org)) is False


# ---------------------------------------------------------------- the helpers
def test_domains_are_compared_without_scheme_www_or_case():
    assert normalize_domain("https://www.Acme.COM/about?x=1") == "acme.com"
    assert normalize_domain(None) == ""


def test_shared_mail_domains_are_never_verified_whatever_the_flag(world):
    assert org_domain_verified(world.db, {"domain": "gmail.com", "domain_verified": True}) is False
    assert "gmail.com" in FREE_MAIL_DOMAINS


def test_proving_a_domain_needs_an_address_exactly_on_it(world):
    world.db.users.insert_one({"uid": "u1", "email": "jo@sub.acme.test", "email_otp_verified": True})
    assert user_proves_domain(world.db, U("u1", "jo@sub.acme.test"), "acme.test") is False
    assert user_proves_domain(world.db, U("u1", "jo@sub.acme.test"), "sub.acme.test") is True
