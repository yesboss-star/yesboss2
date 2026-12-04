"""POST /auth/become-employee: an invited person who signed up with the Owner card selected becomes a team member (offline)."""
import pytest
from bson import ObjectId
from fastapi import HTTPException
from fastapi.testclient import TestClient

import app.api.auth as auth_api
from app.dependencies.auth import get_current_user
from app.main import app

URL = "/api/v1/auth/become-employee"
SECOND_ORG = "6a701c5f6183f425010e3aaa"


class U:
    def __init__(self, uid, email, email_verified=False):
        self.id = uid
        self.uid = uid
        self.email = email
        self.email_verified = email_verified
        self.custom_claims = {}


@pytest.fixture
def world(offline_db, monkeypatch):
    o = offline_db
    who = {"u": None}
    claims: list = []

    def current():
        if who["u"] is None:
            raise HTTPException(status_code=401, detail="Not authenticated")
        return who["u"]

    app.dependency_overrides[get_current_user] = current
    monkeypatch.setattr(auth_api, "set_custom_user_claims", lambda uid, c: claims.append((uid, c)))

    class W:
        db = o.db
        org = o.org
        c = TestClient(app)
        claim_calls = claims

        @staticmethod
        def login(uid, email, verified=False):
            who["u"] = U(uid, email, verified)

        @staticmethod
        def signed_up(uid, email, *, otp=True, organization_id=None):
            """a freshly signed-up account: Owner card selected, no company yet"""
            W.db.users.insert_one({"uid": uid, "email": email, "role": "owner", "organization_id": organization_id,
                                   "email_otp_verified": otp})

        @staticmethod
        def listed(org, email):
            W.db.org_chart_members.insert_one({"organization_id": org, "email": email, "role": "employee"})

        @staticmethod
        def user(uid):
            return W.db.users.find_one({"uid": uid})

        @staticmethod
        def switch():
            return W.c.post(URL)

    yield W
    app.dependency_overrides.pop(get_current_user, None)


def test_not_signed_in_is_refused(world):
    assert world.switch().status_code == 401


def test_an_invited_person_with_a_proven_email_becomes_a_team_member(world):
    world.signed_up("inv-uid", "invitee@gmail.test")
    world.listed(world.org, "invitee@gmail.test")
    world.login("inv-uid", "invitee@gmail.test")
    r = world.switch()
    assert r.status_code == 200, r.text
    u = world.user("inv-uid")
    assert u["role"] == "employee" and u["organization_id"] == world.org
    assert world.claim_calls == [("inv-uid", {"role": "employee"})]


def test_an_email_verified_by_firebase_is_enough_without_the_signup_code(world):
    """a Google account: Firebase has already verified the address, there is no signup code"""
    world.signed_up("g-uid", "googler@gmail.test", otp=False)
    world.listed(world.org, "googler@gmail.test")
    world.login("g-uid", "googler@gmail.test", verified=True)
    assert world.switch().status_code == 200
    assert world.user("g-uid")["role"] == "employee"


def test_an_unproven_email_is_refused_and_nothing_changes(world):
    """someone who registered with a colleague's address, without ever proving it is theirs"""
    world.signed_up("faker-uid", "ceo@gmail.test", otp=False)
    world.listed(world.org, "ceo@gmail.test")
    world.login("faker-uid", "ceo@gmail.test", verified=False)
    r = world.switch()
    assert r.status_code == 403 and "Verify your email" in r.text
    u = world.user("faker-uid")
    assert u["role"] == "owner" and u["organization_id"] is None
    assert world.claim_calls == []


def test_an_account_with_no_user_record_is_refused(world):
    world.listed(world.org, "ghost@gmail.test")
    world.login("ghost-uid", "ghost@gmail.test", verified=True)
    assert world.switch().status_code == 404


def test_someone_who_owns_a_company_is_not_switched(world):
    owner = world.db.users.find_one({"role": "owner"})
    world.db.users.update_one({"uid": owner["uid"]}, {"$set": {"email_otp_verified": True}})
    world.listed(world.org, "owner@test.local")  # even if another company lists them
    world.login(owner["uid"], "owner@test.local")
    r = world.switch()
    assert r.status_code == 403 and "already own" in r.text
    assert world.user(owner["uid"])["role"] == "owner"
    assert world.claim_calls == []


def test_someone_not_on_any_org_chart_is_refused(world):
    world.signed_up("out-uid", "outsider@gmail.test")
    world.login("out-uid", "outsider@gmail.test")
    r = world.switch()
    assert r.status_code == 403
    assert world.user("out-uid")["role"] == "owner"


def test_the_org_chart_match_ignores_letter_case(world):
    world.signed_up("case-uid", "case@gmail.test")
    world.listed(world.org, "Case@Gmail.Test")
    world.login("case-uid", "case@gmail.test")
    assert world.switch().status_code == 200


def test_an_organization_already_chosen_is_not_overwritten(world):
    world.signed_up("has-uid", "has@gmail.test", organization_id="keep-this-org")
    world.listed(world.org, "has@gmail.test")
    world.login("has-uid", "has@gmail.test")
    assert world.switch().status_code == 200
    assert world.user("has-uid")["organization_id"] == "keep-this-org"


def test_listed_by_two_companies_is_not_guessed(world):
    world.db.organizations.insert_one({"_id": ObjectId(SECOND_ORG), "name": "Second", "owner_id": "second-owner", "domain": "second.test"})
    world.signed_up("two-uid", "both@gmail.test")
    world.listed(world.org, "both@gmail.test")
    world.listed(SECOND_ORG, "both@gmail.test")
    world.login("two-uid", "both@gmail.test")
    r = world.switch()
    assert r.status_code == 409
    assert world.user("two-uid")["role"] == "owner"
    assert world.claim_calls == []


def test_listed_by_two_companies_the_one_on_their_own_domain_is_taken(world):
    world.db.organizations.update_one({"_id": ObjectId(world.org)}, {"$set": {"domain": "test.local"}})
    world.db.organizations.insert_one({"_id": ObjectId(SECOND_ORG), "name": "Second", "owner_id": "second-owner", "domain": "second.test"})
    world.signed_up("dom-uid", "pat@test.local")
    world.listed(SECOND_ORG, "pat@test.local")
    world.listed(world.org, "pat@test.local")
    world.login("dom-uid", "pat@test.local")
    assert world.switch().status_code == 200
    assert world.user("dom-uid")["organization_id"] == world.org


def test_a_domain_the_company_never_proved_does_not_win_the_tie(world):
    """a company that only typed the person's domain must not be picked over the other company"""
    world.db.organizations.update_one({"_id": ObjectId(world.org)}, {"$set": {"domain": "test.local", "domain_verified": False}})
    world.db.organizations.insert_one({"_id": ObjectId(SECOND_ORG), "name": "Second", "owner_id": "second-owner", "domain": "second.test"})
    world.signed_up("sq-uid", "pat@test.local")
    world.listed(SECOND_ORG, "pat@test.local")
    world.listed(world.org, "pat@test.local")
    world.login("sq-uid", "pat@test.local")
    assert world.switch().status_code == 409
    assert world.user("sq-uid")["role"] == "owner"


def test_when_the_sign_in_role_cannot_be_set_the_account_is_left_as_it_was(world, monkeypatch):
    def boom(uid, claims):
        raise RuntimeError("firebase down")

    monkeypatch.setattr(auth_api, "set_custom_user_claims", boom)
    world.signed_up("fail-uid", "fail@gmail.test")
    world.listed(world.org, "fail@gmail.test")
    world.login("fail-uid", "fail@gmail.test")
    r = world.switch()
    assert r.status_code == 500
    u = world.user("fail-uid")
    assert u["role"] == "owner" and u["organization_id"] is None
