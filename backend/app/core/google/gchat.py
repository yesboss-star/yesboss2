"""Google Chat: a 1-1 message that shows up as written by a person, from their own Google connection.

The Google twin of ZohoCliq.send_as_user. There is no shared bot: Google only lets an app message people as the user who
connected, so this is used for what a person sends (a task they assign, a reminder from them), never for system digests.
Off unless GOOGLE_CHAT_ENABLED, and it needs the person to have granted the Chat permission. It never raises: it returns
None whenever it could not send, so the caller falls back to in-app, email and push.
"""

import logging
from typing import Any
from urllib.parse import quote

import httpx

from ..config import settings
from .base import SCOPE_CHAT_MESSAGES, SCOPE_CHAT_SPACES, GoogleOAuth

logger = logging.getLogger("yesboss.google.chat")

_API = "https://chat.googleapis.com/v1"


def chat_enabled() -> bool:
    return bool(getattr(settings, "GOOGLE_CHAT_ENABLED", False))


def _granted(doc: dict[str, Any]) -> set[str]:
    return {s.strip().lower() for s in str(doc.get("scope") or "").replace(",", " ").split() if s.strip()}


class GoogleChat:
    def __init__(self, db=None):
        self.db = db
        self.oauth = GoogleOAuth(db)

    def _sender_token_doc(self, sender: str) -> dict[str, Any] | None:
        """The stored Google connection of the person who should appear as the sender (by user id or email)."""
        s = (sender or "").strip()
        if self.db is None or not s:
            return None
        try:
            for query in ({"user_id": s}, {"email": s.lower()}, {"email": s}):
                doc = self.db.google_tokens.find_one(query)
                if doc:
                    return doc
        except Exception as e:
            logger.warning("gchat sender token lookup failed: %s", e)
        return None

    def can_send_as(self, sender: str) -> bool:
        """True when this person connected Google and granted Chat permission (so a message from them can go out)."""
        if not chat_enabled():
            return False
        doc = self._sender_token_doc(sender)
        return bool(doc) and {SCOPE_CHAT_MESSAGES.lower(), SCOPE_CHAT_SPACES.lower()} <= _granted(doc)

    async def send_as_user(self, sender: str, to_email: str, text: str) -> dict[str, Any] | None:
        to_email = (to_email or "").strip()
        if not chat_enabled() or not to_email or "@" not in to_email or not (text or "").strip():
            return None
        doc = self._sender_token_doc(sender)
        if not doc:
            logger.info("gchat as-user: %s has not connected Google — falling back", sender)
            return None
        if not {SCOPE_CHAT_MESSAGES.lower(), SCOPE_CHAT_SPACES.lower()} <= _granted(doc):
            logger.info("gchat as-user: %s has not granted Chat permission — falling back", sender)
            return None
        if (doc.get("email") or "").strip().lower() == to_email.lower():
            return None   # never message yourself as yourself
        token = await self.oauth.get_valid_token(doc.get("user_id", ""))
        if not token:
            return None

        headers = {"Authorization": f"Bearer {token}"}
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                found = await client.get(f"{_API}/spaces:findDirectMessage", params={"name": f"users/{to_email}"}, headers=headers)
                if found.status_code != 200:
                    # a 404 means the two have never chatted; the API cannot start a 1-1 chat from here
                    logger.warning("gchat: no direct chat with %s (%s): %s", to_email, found.status_code, found.text[:160])
                    return None
                space = (found.json() or {}).get("name", "")
                if not space.startswith("spaces/"):
                    return None
                resp = await client.post(f"{_API}/{quote(space, safe='/')}/messages", json={"text": text}, headers=headers)
            if resp.status_code in (200, 201):
                logger.info("gchat as-user message sent: %s -> %s", sender, to_email)
                data = resp.json() if resp.content else {}
                return {"chat_id": space, "message_id": str((data or {}).get("name", ""))}
            logger.warning("gchat send failed %s: %s", resp.status_code, resp.text[:200])
        except Exception as e:
            logger.warning("gchat send error: %s", e)
        return None
