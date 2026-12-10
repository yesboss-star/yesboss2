"""A new sign-up must keep the role that was picked, whatever order the browser's calls land in (offline).

The browser calls /auth/set-session the moment the account exists and /auth/sync-user (which saves the profile and
the role) a little later. set-session used to save its "employee" guess as the role claim; if that landed after
sync-user, a new owner became an employee.
"""
import pytest
from fastapi.testclient import TestClient

import app.api.auth as auth_api
import app.core.firebase_admin as fb
from app.dependencies.auth import get_current_user
from app.main import app

SYNC = "/api/v1/auth/sync-user"
SESSION = "/api/v1/auth/set-session"


class FakeUser:
    def __init__(self, uid, email, claims):
        self.id = uid
        self.uid = uid
        self.email = email
        self.display_name = "New Person"
        self.phone_number = None
        self.custom_claims = dict(claims)


@pytest.fixture
def world(offline_db, monkeypatch):
    claims_store: dict[str, dict] = {}

    def set_claims(uid, claims):
        claims_store[uid] = dict(claims)

    def current_user(uid="new-uid", email="new@test.local"):
        # like the real verify_id_token: the claims are read fresh from Firebase on every call
        return FakeUser(uid, email, claims_store.get(uid, {}))

    monkeypatch.setattr(auth_api, "set_custom_user_claims", set_claims)
    monkeypatch.setattr(fb, "verify_id_token", lambda token: current_user())
    monkeypatch.setattr(auth_api, "is_invited", lambda email, db: True)
    app.dependency_overrides[get_current_user] = lambda: current_user()
    offline_db.db.signup_otps.insert_one({"email": "new@test.local", "verification_token": "tok", "verified": True})

    class W:
        db = offline_db.db
        claims = claims_store
        c = TestClient(app)

        @staticmethod
        def session():
            return W.c.post(SESSION, json={"id_token": "x"}).json()["user"]

        @staticmethod
        def sync(role):
            return W.c.post(SYNC, json={"uid": "new-uid", "email": "new@test.local", "full_name": "N", "role": role,
                                        "phone_verified": False, "verification_token": "tok"})

    yield W
    app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.parametrize("role", ["owner", "employee"])
def test_a_session_opened_before_the_profile_is_saved_does_not_fix_the_role(world, role):
    early = world.session()  # the browser's first call, before sync-user
    assert early["account_exists"] is False and early["role_known"] is False
    assert "new-uid" not in world.claims  # the guess was not saved
    assert world.sync(role).status_code == 200
    assert world.claims["new-uid"] == {"role": role}
    late = world.session()
    assert late["role"] == role and late["role_known"] is True


@pytest.mark.parametrize("role", ["owner", "employee"])
def test_the_picked_role_survives_a_late_session_call(world, role):
    assert world.sync(role).status_code == 200
    assert world.session()["role"] == role
    assert world.claims["new-uid"] == {"role": role}


def test_an_account_with_a_saved_role_but_no_claim_is_healed(world):
    world.db.users.insert_one({"uid": "new-uid", "email": "new@test.local", "role": "owner"})
    user = world.session()
    assert user["role"] == "owner" and user["role_known"] is True
    assert world.claims["new-uid"] == {"role": "owner"}


def test_a_team_member_who_creates_a_company_becomes_its_owner(world, monkeypatch):
    import app.api.organizations as orgs
    monkeypatch.setattr("app.core.firebase_admin.set_custom_user_claims", lambda uid, claims: world.claims.__setitem__(uid, dict(claims)))
    monkeypatch.setattr(orgs, "user_proves_domain", lambda db, user, domain: False)
    assert world.sync("employee").status_code == 200
    assert world.claims["new-uid"] == {"role": "employee"}
    # "No company is registered with this email" -> "I'm the owner, set up my company"
    r = world.c.post("/api/v1/organizations", json={"name": "Dummy Co", "domain": "dummy-co.test"})
    assert r.status_code == 200, r.text
    assert world.db.users.find_one({"uid": "new-uid"})["role"] == "owner"
    assert world.claims["new-uid"] == {"role": "owner"}
    session = world.session()
    assert session["role"] == "owner" and session["role_known"] is True


BECOME_OWNER = "/api/v1/auth/become-owner"


def test_choosing_im_the_owner_makes_the_account_an_owner_straight_away(world):
    assert world.sync("employee").status_code == 200
    assert world.claims["new-uid"] == {"role": "employee"}
    r = world.c.post(BECOME_OWNER)
    assert r.status_code == 200, r.text
    assert world.db.users.find_one({"uid": "new-uid"})["role"] == "owner"
    assert world.claims["new-uid"] == {"role": "owner"}
    assert world.session()["role"] == "owner"
    assert world.c.post(BECOME_OWNER).status_code == 200  # pressing it twice is harmless


def test_a_member_of_a_companys_team_cannot_make_themselves_an_owner(world):
    assert world.sync("employee").status_code == 200
    world.db.org_chart_members.insert_one({"organization_id": "someorg", "email": "NEW@test.local"})
    assert world.c.post(BECOME_OWNER).status_code == 403
    assert world.db.users.find_one({"uid": "new-uid"})["role"] == "employee"
    assert world.claims["new-uid"] == {"role": "employee"}


def test_become_owner_needs_a_login(world):
    app.dependency_overrides.pop(get_current_user, None)
    assert world.c.post(BECOME_OWNER).status_code == 401


def test_an_account_that_owns_a_company_but_is_marked_employee_is_corrected(world):
    assert world.sync("employee").status_code == 200
    world.db.organizations.insert_one({"name": "Made Earlier", "owner_id": "new-uid"})
    session = world.session()
    assert session["role"] == "owner" and session["role_known"] is True
    assert world.db.users.find_one({"uid": "new-uid"})["role"] == "owner"
    assert world.claims["new-uid"] == {"role": "owner"}
