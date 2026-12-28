"""Zoho CRM connection: each person connects their own, read-only, and only within the owner's CRM company."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api import crm as crm_api
from app.core import crm_connections
from app.core.oauth_state import sign_state
from app.core.zoho import crm
from app.main import app


@pytest.fixture
def zoho(offline_db, monkeypatch):
    """Zoho replaced by a fake: the code names the CRM company the person signed in to."""
    revoked: list[str] = []

    async def exchange_code(code, redirect_uri):
        return {"access_token": f"at-{code}", "refresh_token": f"rt-{code}", "api_domain": "https://www.zohoapis.com"}

    async def org_details(api_domain, access_token):
        company = access_token.removeprefix("at-").split("-")[0]
        return {"zgid": company, "company_name": company.title()}

    async def revoke(refresh_token):
        revoked.append(refresh_token)

    monkeypatch.setattr(crm, "exchange_code", exchange_code)
    monkeypatch.setattr(crm, "org_details", org_details)
    monkeypatch.setattr(crm, "revoke", revoke)
    offline_db.revoked = revoked
    return offline_db


def connect(o, uid, code, org=None):
    client = TestClient(app, raise_server_exceptions=True)
    res = client.get("/api/v1/crm/callback", params={"code": code, "state": sign_state(f"crm~{org or o.org}~{uid}")},
                     follow_redirects=False)
    assert res.status_code == 302
    return res.headers["location"]


def companies(o):
    return {c["user_id"]: c["zgid"] for c in o.db.crm_connections.find()}


def person(uid, email):
    return SimpleNamespace(id=uid, uid=uid, email=email)


def test_only_read_permissions_are_asked_for():
    assert all(s.endswith(".READ") for s in crm.CRM_SCOPES.split(","))


def test_token_is_only_ever_sent_to_zoho():
    assert crm.safe_api_domain("https://www.zohoapis.in") == "https://www.zohoapis.in"
    for bad in ("https://evil.test", "https://www.zohoapis.com.evil.test", "http://www.zohoapis.com", ""):
        with pytest.raises(crm.CrmError):
            crm.safe_api_domain(bad)


async def test_owner_connects_first_then_employee_of_the_same_company(zoho):
    o = zoho
    assert "Ask+your+company+owner" in connect(o, "emp-uid", "acme-1")
    assert not companies(o) and o.revoked == ["rt-acme-1"]
    assert "status=error" not in connect(o, o.owner_uid, "acme-2")
    assert "status=error" not in connect(o, "emp-uid", "acme-3")
    assert companies(o) == {o.owner_uid: "acme", "emp-uid": "acme"}


async def test_employee_with_another_companys_crm_is_refused(zoho):
    o = zoho
    connect(o, o.owner_uid, "acme-1")
    assert "different+company" in connect(o, "emp-uid", "other-1")
    assert companies(o) == {o.owner_uid: "acme"} and "rt-other-1" in o.revoked


async def test_owner_switching_company_drops_connections_to_the_old_one(zoho):
    o = zoho
    connect(o, o.owner_uid, "acme-1")
    connect(o, "emp-uid", "acme-2")
    connect(o, o.owner_uid, "newco-1")
    assert companies(o) == {o.owner_uid: "newco"} and "rt-acme-2" in o.revoked


async def test_outsiders_and_forged_states_connect_nothing(zoho):
    o = zoho
    assert "status=error" in connect(o, "stranger-uid", "acme-1")
    res = TestClient(app).get("/api/v1/crm/callback", params={"code": "acme-1", "state": f"crm~{o.org}~{o.owner_uid}:1:bad"},
                              follow_redirects=False)
    assert "status=error" in res.headers["location"]
    assert not companies(o)


async def test_status_and_disconnect_touch_only_your_own_connection(zoho):
    o = zoho
    connect(o, o.owner_uid, "acme-1")
    connect(o, "emp-uid", "acme-2")
    mine = await crm_api.status(organization_id=o.org, current_user=person("emp-uid", o.emp))
    assert mine["connected"] and not mine["is_owner"] and "rt-" not in str(mine) and "at-" not in str(mine)
    other = await crm_api.status(organization_id=o.org, current_user=person("mgr-uid", o.mgr))
    assert not other["connected"] and other["owner_connected"]
    await crm_api.disconnect(organization_id=o.org, current_user=person("emp-uid", o.emp))
    assert companies(o) == {o.owner_uid: "acme"} and o.revoked == ["rt-acme-2"]
    with pytest.raises(HTTPException) as no:
        await crm_api.status(organization_id=o.org, current_user=person("stranger-uid", "x@else.test"))
    assert no.value.status_code == 403


async def test_removed_person_loses_the_connection(zoho):
    o = zoho
    connect(o, o.owner_uid, "acme-1")
    connect(o, "emp-uid", "acme-2")
    await crm_connections.forget(o.db, o.org, email=o.emp.upper())
    assert companies(o) == {o.owner_uid: "acme"}
    assert await crm_connections.forget(o.db, o.org) == 0  # naming nobody removes nobody
    assert companies(o) == {o.owner_uid: "acme"}
