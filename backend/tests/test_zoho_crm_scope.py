"""Zoho CRM is part of the one "Connect Zoho" button, and only ever with read permissions."""
from urllib.parse import parse_qs, urlparse

from app.core.config import settings
from app.core.zoho.base import SCOPE_CRM, ZohoOAuth, has_crm_scope


def asked_for(**kwargs):
    url = ZohoOAuth().get_auth_url(state="s", **kwargs)
    return parse_qs(urlparse(url).query)["scope"][0].split(",")


def test_connecting_zoho_asks_for_crm_too_read_only(monkeypatch):
    monkeypatch.setattr(settings, "ZOHO_CRM_ENABLED", True)
    for scopes in (asked_for(), asked_for(with_mail=True)):
        crm = [s for s in scopes if s.startswith("ZohoCRM.")]
        assert crm == SCOPE_CRM.split(",") and all(s.endswith(".READ") for s in crm)
        assert "ZohoMail.tasks.ALL" in scopes


def test_crm_can_be_switched_off_for_the_server(monkeypatch):
    monkeypatch.setattr(settings, "ZOHO_CRM_ENABLED", False)
    assert not [s for s in asked_for() if s.startswith("ZohoCRM.")]


def test_only_a_granted_crm_permission_counts():
    assert has_crm_scope(f"ZohoMail.tasks.ALL {SCOPE_CRM.replace(',', ' ')}")
    assert not has_crm_scope("ZohoMail.tasks.ALL,ZohoCalendar.event.ALL")
    assert not has_crm_scope(None)
