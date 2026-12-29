import logging
import secrets
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote

import httpx

from ..config import settings

logger = logging.getLogger("yesboss.zoho.oauth")

SCOPE_MAIL_TASKS = "ZohoMail.tasks.ALL"
SCOPE_CALENDAR_CALENDARS = "ZohoCalendar.calendar.ALL"
SCOPE_CALENDAR_EVENTS = "ZohoCalendar.event.ALL"
SCOPE_CALENDAR_FREEBUSY = "ZohoCalendar.freebusy.READ"

SCOPE_CLIQ_WEBHOOKS = "ZohoCliq.Webhooks.CREATE"
SCOPE_CLIQ_MESSAGES = "ZohoCliq.Messages.READ"
SCOPE_CLIQ_CHANNELS = "ZohoCliq.Channels.CREATE"
SCOPE_CLIQ_USERS = "ZohoCliq.Users.READ"

FULL_SCOPE = f"{SCOPE_MAIL_TASKS},{SCOPE_CALENDAR_CALENDARS},{SCOPE_CALENDAR_EVENTS},{SCOPE_CALENDAR_FREEBUSY},{SCOPE_CLIQ_WEBHOOKS},{SCOPE_CLIQ_MESSAGES},{SCOPE_CLIQ_CHANNELS},{SCOPE_CLIQ_USERS}"

# Reading the inbox is its own, opt-in permission: it is asked for only when a person chooses
# "Connect my inbox", never as part of the normal Zoho connection (tasks / calendar / Cliq).
SCOPE_MAIL_READ = "ZohoMail.messages.READ"
SCOPE_MAIL_ACCOUNTS = "ZohoMail.accounts.READ"
MAIL_SCOPE = f"{SCOPE_MAIL_READ},{SCOPE_MAIL_ACCOUNTS}"


# Zoho Meeting: lets YesBoss attach a video room to every meeting it books, so the invitation carries a link people can join.
SCOPE_MEETING = "ZohoMeeting.meeting.ALL"


def has_meeting_scope(scope: str | None) -> bool:
    """True when a stored/granted scope string includes permission to create Zoho Meeting rooms."""
    granted = {s.strip() for s in (scope or "").replace(" ", ",").split(",") if s.strip()}
    return SCOPE_MEETING in granted


# Zoho CRM, asked for with the rest so that one "Connect Zoho" covers it. Read permissions only: nothing here can
# create, change or delete anything in the CRM.
SCOPE_CRM = ",".join([
    "ZohoCRM.org.READ",              # which company's CRM this is
    "ZohoCRM.settings.fields.READ",  # the company's own field and stage names
    "ZohoCRM.coql.READ",
    "ZohoCRM.modules.leads.READ",
    "ZohoCRM.modules.accounts.READ",
    "ZohoCRM.modules.contacts.READ",
    "ZohoCRM.modules.deals.READ",
    "ZohoCRM.modules.calls.READ",
    "ZohoCRM.modules.events.READ",
])


def has_crm_scope(scope: str | None) -> bool:
    """True when a stored/granted scope string includes permission to read CRM records."""
    granted = {s.strip() for s in (scope or "").replace(" ", ",").split(",") if s.strip()}
    return "ZohoCRM.modules.deals.READ" in granted


def has_mail_scope(scope: str | None) -> bool:
    """True when a stored/granted scope string includes permission to read mail (Zoho separates by comma or space)."""
    granted = {s.strip() for s in (scope or "").replace(" ", ",").split(",") if s.strip()}
    return SCOPE_MAIL_READ in granted

# Use settings for accounts URL (defaults to India DC: accounts.zoho.in)
# so OAuth tokens match the API data center (mail.zoho.in, calendar.zoho.in)
print("*** ZOHO BASE LOADED ***")
_ZOHO_ACCOUNTS_URL = settings.ZOHO_ACCOUNTS_URL.rstrip("/")  # e.g. https://accounts.zoho.in
if not settings.ZOHO_CLIENT_ID:
    raise RuntimeError("ZOHO_CLIENT_ID is not set in environment variables")
if not settings.ZOHO_CLIENT_SECRET:
    raise RuntimeError("ZOHO_CLIENT_SECRET is not set in environment variables")
_ZOHO_CLIENT_ID = settings.ZOHO_CLIENT_ID
_ZOHO_CLIENT_SECRET = settings.ZOHO_CLIENT_SECRET
_ZOHO_REDIRECT_URI = settings.ZOHO_REDIRECT_URI or "http://localhost:8000/api/v1/zoho/callback"


class ZohoOAuth:
    def __init__(self, db=None):
        self.db = db

    # ── Public helpers ──────────────────────────────────────────────

    def get_auth_url(self, state: str | None = None, redirect_uri: str | None = None, with_mail: bool = False,
                     with_meeting: bool = True) -> str:
        state = state or secrets.token_urlsafe(32)
        rd = redirect_uri or _ZOHO_REDIRECT_URI
        scope = f"{FULL_SCOPE},{MAIL_SCOPE}" if with_mail else FULL_SCOPE
        if with_meeting and settings.ZOHO_MEETING_ENABLED:
            scope = f"{scope},{SCOPE_MEETING}"
        if settings.ZOHO_CRM_ENABLED:
            scope = f"{scope},{SCOPE_CRM}"
        params = (
            f"client_id={_ZOHO_CLIENT_ID}"
            f"&redirect_uri={quote(rd, safe='')}"
            f"&scope={scope}"
            f"&response_type=code"
            f"&access_type=offline"
            f"&state={state}"
            f"&prompt=consent"
        )
        url = f"{_ZOHO_ACCOUNTS_URL}/oauth/v2/auth?{params}"
        logger.info("Zoho auth URL: %s", url)
        return url

    async def _post_token(self, data: dict[str, str]) -> dict[str, Any] | None:
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.post(
                    f"{_ZOHO_ACCOUNTS_URL}/oauth/v2/token",
                    data=data,
                )
                if resp.status_code != 200:
                    logger.error("Zoho token request failed: status=%s body=%s", resp.status_code, resp.text)
                    # Return error detail so caller can propagate it
                    return {"error": True, "status_code": resp.status_code, "detail": resp.text}
                result = resp.json()
                if not isinstance(result, dict):
                    logger.error("Zoho token response was not a dict: type=%s, body=%s", type(result).__name__, resp.text)
                    return {"error": True, "detail": f"Response was {type(result).__name__}"}
                return result
        except Exception as e:
            logger.error("Zoho token request error: %s", e)
            return None

    async def exchange_code(self, code: str, redirect_uri: str | None = None) -> dict[str, Any] | None:
        return await self._post_token({
            "code": code,
            "client_id": _ZOHO_CLIENT_ID,
            "client_secret": _ZOHO_CLIENT_SECRET,
            "redirect_uri": redirect_uri or _ZOHO_REDIRECT_URI,
            "grant_type": "authorization_code",
        })

    async def refresh_access_token(self, refresh_token: str) -> dict[str, Any] | None:
        return await self._post_token({
            "refresh_token": refresh_token,
            "client_id": _ZOHO_CLIENT_ID,
            "client_secret": _ZOHO_CLIENT_SECRET,
            "grant_type": "refresh_token",
        })

    # ── Token storage helpers ───────────────────────────────────────

    async def save_token(self, user_id: str, org_id: str, token_data: dict[str, Any], zoho_mail_id: str = "", email: str = "") -> bool:
        if self.db is None:
            logger.warning("No database available for token storage")
            return False
        access_token = token_data.get("access_token", "")
        if not access_token:
            logger.warning("save_token: token_data has no access_token for user_id=%s — keys=%s",
                           user_id, list(token_data.keys()))
            return False
        expires_in = token_data.get("expires_in", 3600)
        doc = {
            "user_id": user_id,
            "org_id": org_id,
            "email": email,
            "access_token": access_token,
            "refresh_token": token_data.get("refresh_token", ""),
            "expires_at": (datetime.utcnow() + timedelta(seconds=expires_in)).isoformat(),
            "zoho_mail_id": zoho_mail_id,
            "scope": token_data.get("scope", FULL_SCOPE),
            "connected_at": datetime.utcnow().isoformat(),
        }
        # recomputed on every connect: a normal reconnect drops mail reading, "Connect my inbox" turns it on
        doc["mail_enabled"] = has_mail_scope(doc["scope"])
        doc["meeting_enabled"] = has_meeting_scope(doc["scope"])
        try:
            existing = self.db.zoho_tokens.find_one({"user_id": user_id})
            if existing:
                doc["connected_at"] = existing.get("connected_at", doc["connected_at"])
                self.db.zoho_tokens.update_one({"_id": existing["_id"]}, {"$set": doc})
            else:
                self.db.zoho_tokens.insert_one(doc)
            return True
        except Exception as e:
            logger.error("Failed to save Zoho token: %s", e)
            return False

    async def get_token(self, user_id: str) -> dict[str, Any] | None:
        if self.db is None:
            return None
        try:
            doc = self.db.zoho_tokens.find_one({"user_id": user_id})
            if not doc:
                return None
            return doc
        except Exception as e:
            logger.error("Failed to get Zoho token: %s", e)
            return None

    async def get_valid_token(self, user_id: str) -> str | None:
        doc = await self.get_token(user_id)
        if not doc:
            logger.warning("get_valid_token: no token doc found for user_id=%s", user_id)
            return None
        if not doc.get("access_token"):
            logger.warning("get_valid_token: token doc has no access_token for user_id=%s", user_id)
            return None

        logger.info("get_valid_token: token found for user_id=%s, expires_at=%s, has_refresh=%s",
                     user_id, doc.get("expires_at",""), bool(doc.get("refresh_token")))

        expires_at = doc.get("expires_at", "")
        if expires_at:
            try:
                expiry = datetime.fromisoformat(expires_at)
                now = datetime.utcnow()
                if now + timedelta(minutes=5) >= expiry:
                    logger.info("get_valid_token: token expired or expiring soon for user_id=%s (expiry=%s)", user_id, expires_at)
                    if doc.get("refresh_token"):
                        result = await self.refresh_access_token(doc["refresh_token"])
                        if result and result.get("access_token"):
                            new_expires_in = result.get("expires_in", 3600)
                            update = {
                                "access_token": result["access_token"],
                                "expires_at": (datetime.utcnow() + timedelta(seconds=new_expires_in)).isoformat(),
                            }
                            if result.get("refresh_token"):
                                update["refresh_token"] = result["refresh_token"]
                            self.db.zoho_tokens.update_one({"_id": doc["_id"]}, {"$set": update})
                            logger.info("get_valid_token: token refreshed successfully for user_id=%s", user_id)
                            return result["access_token"]
                        if result and result.get("error"):
                            logger.error("get_valid_token: token refresh failed for user %s — %s", user_id, result.get("detail", "unknown error"))
                        else:
                            logger.warning("get_valid_token: token refresh returned no access_token for user %s", user_id)
                        return None
                    logger.warning("get_valid_token: token expired but no refresh_token available for user_id=%s", user_id)
                    return None
            except Exception as e:
                logger.error("get_valid_token: expiry check/refresh error for user_id=%s: %s", user_id, e, exc_info=True)

        return doc["access_token"]

    async def disconnect(self, user_id: str) -> bool:
        if self.db is None:
            return False
        try:
            result = self.db.zoho_tokens.delete_one({"user_id": user_id})
            return result.deleted_count > 0
        except Exception as e:
            logger.error("Failed to disconnect Zoho: %s", e)
            return False

    async def get_connected_users(self, org_id: str | None = None) -> list:
        if self.db is None:
            return []
        query = {}
        if org_id:
            query["org_id"] = org_id
        try:
            return list(self.db.zoho_tokens.find(query))
        except Exception as e:
            logger.error("Failed to list connected users: %s", e)
            return []

    async def get_zoho_mail_id(self, access_token: str) -> str:
        url = f"{settings.ZOHO_MAIL_API_URL}/accounts"
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.get(
                    url,
                    headers={"Authorization": f"Zoho-oauthtoken {access_token}"},
                )
                logger.info("get_zoho_mail_id: status=%s for %s", resp.status_code, url)
                if resp.status_code == 200:
                    data = resp.json()
                    logger.info("get_zoho_mail_id: response keys=%s", list(data.keys()) if isinstance(data, dict) else "not dict")
                    # Try v1 format: data.accounts[].mailboxId
                    accounts = data.get("data", {}).get("accounts", []) if isinstance(data.get("data"), dict) else []
                    if accounts:
                        mailbox = accounts[0].get("mailboxId", "")
                        if mailbox:
                            logger.info("get_zoho_mail_id: found mailboxId=%s", mailbox)
                            return mailbox
                    # Try flat format: accounts[].mailboxId
                    accounts2 = data.get("accounts", [])
                    if accounts2:
                        mailbox = accounts2[0].get("mailboxId", "")
                        if mailbox:
                            logger.info("get_zoho_mail_id: found mailboxId from flat=%s", mailbox)
                            return mailbox
                    # Try top-level mailboxId
                    direct = data.get("mailboxId", "")
                    if direct:
                        logger.info("get_zoho_mail_id: found top-level mailboxId=%s", direct)
                        return direct
                    logger.warning("get_zoho_mail_id: no mailboxId found in response: %s", str(data)[:500])
                else:
                    logger.warning("get_zoho_mail_id: non-200 response: %s %s", resp.status_code, resp.text)
        except Exception as e:
            logger.warning("get_zoho_mail_id: error: %s", e)
        return ""
