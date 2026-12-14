"""Two companies with the same name: the second owner is asked what to do, not refused (offline).

Every name, address and domain below is invented."""
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.org_names import name_key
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
        c = TestClient(app)

        @staticmethod
        def person(uid, email, *, otp=False):
            W.db.users.insert_one({"uid": uid, "email": email, "role": "owner", "organization_id": None, "email_otp_verified": otp})
            who["u"] = U(uid, email)

        @staticmethod
        def create(name, domain=None, **extra):
            body = {"name": name, **({"domain": domain} if domain else {}), **extra}
            return W.c.post(ORGS, json=body)

        @staticmethod
        def count(name_fragment):
            return W.db.organizations.count_documents({"name": {"$regex": name_fragment, "$options": "i"}})

    yield W
    app.dependency_overrides.pop(get_current_user, None)


# ---------------------------------------------------------------- what counts as the same name
@pytest.mark.parametrize("a, b", [
    ("Demo Test Industries", "DEMO TEST INDUSTRIES"),
    ("Demo Test Industries", "  demo-test   industries. "),
    ("Demo Test Industries", "Demo Test Industries Pvt. Ltd."),
    ("Demo Test Industries", "The Demo Test Industries Inc"),
    ("Smith & Sons", "Smith and Sons Co."),
    ("Café Nova", "Cafe Nova LLP"),
])
def test_names_that_differ_only_in_style_are_the_same(a, b):
    assert name_key(a) == name_key(b) != ""


@pytest.mark.parametrize("a, b", [
    ("Demo Test Industries", "Demo Test Industry"),
    ("Acme Works", "Acme Traders"),
])
def test_different_names_are_different(a, b):
    assert name_key(a) != name_key(b)


@pytest.mark.parametrize("name", ["", "  ", "A", "-"])
def test_a_name_with_nothing_to_compare_matches_nothing(name):
    assert name_key(name) == ""


def test_a_name_that_is_only_an_ending_keeps_its_words():
    assert name_key("Co Ltd") == "coltd"


# ---------------------------------------------------------------- creating a company with a taken name
def test_a_second_company_with_the_same_name_is_asked_about_not_created(world):
    world.person("a-uid", "ann@one.test")
    assert world.create("Demo Test Industries").status_code == 200

    world.person("b-uid", "bob@two.test")
    r = world.create("demo-test industries Pvt Ltd")
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["code"] == "company_name_exists"
    assert detail["is_yours"] is False and detail["must_join"] is False and detail["count"] == 1
    assert world.count("demo") == 1                              # nothing was created


def test_the_answer_gives_away_nothing_about_who_owns_the_company(world):
    world.person("a-uid", "ann@one.test")
    world.create("Demo Test Industries")
    world.person("b-uid", "bob@two.test")
    text = world.create("Demo Test Industries").text
    assert "ann@one.test" not in text and "a-uid" not in text and "owner_id" not in text


def test_saying_it_is_a_different_company_creates_it(world):
    world.person("a-uid", "ann@one.test")
    world.create("Demo Test Industries")
    world.person("b-uid", "bob@two.test")
    r = world.create("Demo Test Industries", confirm_distinct=True)
    assert r.status_code == 200, r.text
    assert world.count("demo") == 2


def test_someone_who_already_owns_a_company_of_that_name_is_taken_back_to_it(world):
    world.person("a-uid", "ann@one.test")
    first = world.create("Demo Test Industries").json()["organization"]["_id"]
    r = world.create("Demo Test Industries")
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["is_yours"] is True and detail["organization"]["_id"] == first
    assert detail["organization"]["owner_id"] == "a-uid"       # it is theirs, so the page can carry on with it
    assert world.count("demo") == 1


def test_a_colleague_on_the_proven_domain_must_join_not_make_a_twin(world):
    world.person("ceo-uid", "ceo@acme.test", otp=True)
    assert world.create("Acme Works", "acme.test").status_code == 200

    world.person("x-uid", "x@acme.test", otp=True)
    for extra in ({}, {"confirm_distinct": True}):                 # saying "different" does not help here
        r = world.create("ACME works Ltd", **extra)
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["must_join"] is True
    assert world.count("acme") == 1


def test_an_address_on_the_domain_that_was_never_proven_is_not_a_colleague(world):
    world.person("ceo-uid", "ceo@acme.test", otp=False)           # the company's own domain is not proven
    world.create("Acme Works", "acme.test")
    world.person("x-uid", "x@acme.test", otp=True)
    r = world.create("Acme Works")
    assert r.status_code == 409 and r.json()["detail"]["must_join"] is False


def test_a_name_too_short_to_compare_never_clashes(world):
    world.person("a-uid", "ann@one.test")
    assert world.create("X").status_code == 200
    world.person("b-uid", "bob@two.test")
    assert world.create("X").status_code == 200


def test_the_domain_rule_still_comes_first(world):
    world.person("real-uid", "ceo@acme.test", otp=True)
    world.create("Acme Works", "acme.test")
    world.person("other-uid", "x@other.test", otp=True)
    r = world.create("Acme Works", "acme.test")
    assert r.status_code == 409
    assert "domain" in str(r.json()["detail"]).lower()            # the domain message, not the name question
