"""Which apps to use for a person: Zoho's if they connected Zoho, Google's if they connected Google.

One place answers it, so a Zoho person is never sent to Google and a Google person is never sent to Cliq. Someone with
both is treated as Zoho (what they had before). Someone with neither keeps what the system did before: in-app, email and
push, plus the Cliq bot where the company uses it.
"""
import logging
import re
from typing import Any

logger = logging.getLogger("yesboss.channel_router")

ZOHO = "zoho"
GOOGLE = "google"


def _connected(db: Any, collection: str, email: str, uid: str) -> bool:
    ids = [i for i in (email, uid) if i]
    pattern = {"$regex": f"^{re.escape(email)}$", "$options": "i"}
    return bool(db[collection].find_one({"$or": [{"user_id": {"$in": ids}}, {"email": pattern}]}))


def provider_for(db: Any, who: str) -> str | None:
    """"zoho", "google" or None for a person given by email or user id. Never raises."""
    raw = (who or "").strip()   # a user id is case-sensitive, so it is matched as given
    who = raw.lower()
    if db is None or not who:
        return None
    try:
        email, uid = who, ""
        user = db.users.find_one({"$or": [{"uid": raw}, {"email": {"$regex": f"^{re.escape(who)}$", "$options": "i"}}]}) or {}
        if user:
            email = str(user.get("email") or who).strip().lower()
            uid = str(user.get("uid") or "")
        if _connected(db, "zoho_tokens", email, uid):
            return ZOHO
        if _connected(db, "google_tokens", email, uid):
            return GOOGLE
    except Exception as e:
        logger.debug("provider lookup failed for %s: %s", who, e.__class__.__name__)
    return None


def use_cliq(db: Any, who: str) -> bool:
    """Cliq is for Zoho people and for people who have connected nothing; a Google person does not get Cliq messages."""
    return provider_for(db, who) != GOOGLE


async def send_personal_chat(db: Any, sender: str, to_email: str, text: str) -> dict[str, Any] | None:
    """A chat message that shows up as written by `sender`, in the recipient's own chat app.

    The recipient's provider decides the app: Cliq for Zoho, Google Chat for Google. Returns {"provider", "chat_id",
    "message_id"} or None when it could not be sent that way (the caller then falls back, to the bot or to nothing).
    """
    provider = provider_for(db, to_email)
    try:
        if provider == GOOGLE:
            from .google.gchat import GoogleChat

            res = await GoogleChat(db).send_as_user(sender, to_email, text)
        else:
            from .zoho.cliq import ZohoCliq

            res = await ZohoCliq(db).send_as_user(sender, to_email, text)
    except Exception as e:
        logger.warning("personal chat send failed: %s", e)
        return None
    return None if res is None else {"provider": provider or ZOHO, **res}
