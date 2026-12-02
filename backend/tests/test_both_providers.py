"""A person can connect Zoho AND Google: connecting one no longer removes the other (offline)."""
import pytest
from fastapi.testclient import TestClient

import app.api.google_auth as google_auth
import app.api.zoho_auth as zoho_auth
from app.core import providers
from app.core.google import GoogleOAuth
from app.core.oauth_state import sign_state
from app.core.zoho import ZohoOAuth
from app.main import app

UID = "emp-uid"


@pytest.fixture
def client(offline_db, monkeypatch):
    db = offline_db.db

    async def google_exchange(self, code, redirect_uri=None):
        return {"access_token": "g-token", "refresh_token": "g-refresh"}

    async def google_email(self, token):
        return "emp@test.local"

    async def google_save(self, user_id, org_id, token_data, email=""):
        db.google_tokens.replace_one({"user_id": user_id}, {"user_id": user_id, "org_id": org_id, "email": email}, upsert=True)
        return True

    async def zoho_exchange(self, code, redirect_uri=None):
        return {"access_token": "z-token", "refresh_token": "z-refresh"}

    async def zoho_mail_id(self, token):
        return "emp@test.local"

    async def zoho_save(self, user_id, org_id, token_data, zoho_mail_id, email=""):
        db.zoho_tokens.replace_one({"user_id": user_id}, {"user_id": user_id, "org_id": org_id, "email": email, "zoho_mail_id": zoho_mail_id}, upsert=True)
        return True

    monkeypatch.setattr(GoogleOAuth, "exchange_code", google_exchange)
    monkeypatch.setattr(GoogleOAuth, "get_user_email", google_email)
    monkeypatch.setattr(GoogleOAuth, "save_token", google_save)
    monkeypatch.setattr(ZohoOAuth, "exchange_code", zoho_exchange)
    monkeypatch.setattr(ZohoOAuth, "get_zoho_mail_id", zoho_mail_id)
    monkeypatch.setattr(ZohoOAuth, "save_token", zoho_save)
    return TestClient(app, follow_redirects=False)


def connect(client, provider):
    return client.get(f"/api/v1/{provider}/callback?code=abc&state={sign_state(UID)}")


def test_connecting_google_after_zoho_keeps_zoho(client, offline_db):
    assert connect(client, "zoho").status_code == 302
    assert connect(client, "google").status_code == 302
    assert offline_db.db.zoho_tokens.count_documents({"user_id": UID}) == 1
    assert offline_db.db.google_tokens.count_documents({"user_id": UID}) == 1


def test_connecting_zoho_after_google_keeps_google(client, offline_db):
    assert connect(client, "google").status_code == 302
    assert connect(client, "zoho").status_code == 302
    assert offline_db.db.zoho_tokens.count_documents({"user_id": UID}) == 1
    assert offline_db.db.google_tokens.count_documents({"user_id": UID}) == 1


def test_with_both_connected_the_calendar_provider_is_google_and_each_token_still_resolves(offline_db):
    db = offline_db.db
    db.zoho_tokens.insert_one({"user_id": UID, "email": "emp@test.local"})
    assert providers.get_connected_provider(db, UID) == "zoho"
    db.google_tokens.insert_one({"user_id": UID, "email": "emp@test.local"})
    assert providers.get_connected_provider(db, UID) == "google"
    assert db.zoho_tokens.find_one({"user_id": UID}) is not None, "the Zoho connection is still there for task sync"
