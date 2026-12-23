"""An employee's imported Zoho tasks must land in their organisation."""
from unittest.mock import MagicMock

from app.core.scheduler import assignee_of_user, organization_of_user


def make_db(user=None, org=None, member=None):
    db = MagicMock()
    db.users.find_one.return_value = user
    db.organizations.find_one.return_value = org
    db.org_chart_members.find_one.return_value = member
    return db


def test_owner_gets_own_organization():
    db = make_db(user={"email": "o@acme.test"}, org={"_id": "org1"})
    assert organization_of_user(db, "uid-owner") == "org1"


def test_employee_is_found_through_the_org_chart():
    db = make_db(user={"email": "e@acme.test"}, member={"organization_id": "org1"})
    assert organization_of_user(db, "uid-emp") == "org1"


def test_person_with_no_organization_gets_nothing():
    assert organization_of_user(make_db(user={"email": "x@acme.test"}), "uid-x") == ""


def test_unknown_user_is_not_matched_against_the_org_chart():
    db = make_db()
    assert organization_of_user(db, "uid-none") == ""
    db.org_chart_members.find_one.assert_not_called()


def test_assignee_is_the_email_so_the_task_list_finds_it():
    assert assignee_of_user(make_db(user={"email": " E@Acme.test "}), "UidAbC") == "e@acme.test"


def test_assignee_falls_back_to_the_account_id():
    assert assignee_of_user(make_db(), "UidAbC") == "UidAbC"
