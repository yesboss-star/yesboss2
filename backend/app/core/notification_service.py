import asyncio
import json
import logging
import time
from datetime import UTC, datetime

from ..api.websocket import manager as ws_manager
from ..core.database import get_database
from ..core.email_service import is_email_configured, send_notification_email
from ..core.recipients import has_account
from ..core.ws_bridge import safe_ws

logger = logging.getLogger("yesboss.notification_service")

_email_rate_limit: dict[str, list[float]] = {}  # org_id -> list of timestamps

def _check_email_rate_limit(org_id: str, max_per_hour: int = 50) -> bool:
    now = time.time()
    window = 3600
    if org_id not in _email_rate_limit:
        _email_rate_limit[org_id] = []
    _email_rate_limit[org_id] = [ts for ts in _email_rate_limit[org_id] if now - ts < window]
    if len(_email_rate_limit[org_id]) >= max_per_hour:
        logger.warning(f"Email rate limit hit for org {org_id}: {len(_email_rate_limit[org_id])} in last hour")
        return False
    _email_rate_limit[org_id].append(now)
    return True


def _json_safe(doc):
    """Round-trip a Mongo-style document into plain JSON types (datetimes -> ISO strings)."""
    return json.loads(json.dumps(doc, default=lambda o: o.isoformat() if hasattr(o, "isoformat") else str(o)))


def _to_absolute_link(link: str | None) -> str | None:
    """Convert a relative /tasks/... or /goals/... link to an absolute FRONTEND_URL link for emails."""
    if not link:
        return link
    link = link.strip()
    if link.startswith("http://") or link.startswith("https://"):
        return link
    # Ensure leading slash
    if not link.startswith("/"):
        link = "/" + link
    try:
        from .config import settings as cfg
        base = (getattr(cfg, "FRONTEND_URL", "") or "").strip().rstrip("/")
        if base:
            return f"{base}{link}"
    except Exception:
        pass
    return link


def resolve_uid(user_id: str) -> str:
    db = get_database()
    if db is None:
        return user_id
    user = db["users"].find_one({"uid": user_id})
    if user:
        return user_id
    user = db["users"].find_one({"email": user_id.lower()})
    if user and user.get("uid"):
        return user["uid"]
    emp = db["employees"].find_one({"email": user_id.lower()})
    if emp and emp.get("uid"):
        return emp["uid"]
    return user_id


def get_user_email(user_id: str) -> str | None:
    db = get_database()
    if db is None:
        logger.warning("get_user_email: no database")
        return None

    # Fast path: direct uid lookup in users collection
    doc = db["users"].find_one({"uid": user_id}, {"email": 1})
    if doc and doc.get("email"):
        return doc["email"]

    # Fallback: search across collections with multiple query patterns
    for collection_name in ["users", "employees", "org_chart_members"]:
        for query in [
            {"uid": user_id},
            {"id": user_id},
            {"user_id": user_id},
            {"email": user_id.lower()},
        ]:
            try:
                doc = db[collection_name].find_one(query)
                if doc:
                    email = doc.get("email") or doc.get("user_email")
                    if email:
                        logger.info("get_user_email: found %s for %s in %s via %s", email, user_id, collection_name, query)
                        return email
            except Exception as e:
                logger.debug("get_user_email: query %s on %s failed: %s", query, collection_name, e)

    logger.warning("get_user_email: no email found for user_id=%s", user_id)
    return None


def get_preferences(user_id: str, org_id: str) -> dict:
    db = get_database()
    if db is None:
        return {}
    prefs = db["notification_preferences"].find_one({"user_id": user_id, "organization_id": org_id})
    if not prefs:
        return {}
    prefs.pop("_id", None)
    return prefs


def is_channel_enabled(prefs: dict, channel: str, notif_type: str) -> bool:
    if not prefs:
        return True
    channel_prefs = prefs.get(channel, {})
    if isinstance(channel_prefs, bool):
        return channel_prefs
    return channel_prefs.get(notif_type, True)


# Task notices that are not emailed to someone with an account, who sees them in YesBoss, Cliq and their to-do list.
# Someone invited but not signed up has no such place, so is still emailed.
NO_EMAIL_FOR_ACCOUNTS = ("task_assigned", "task_deadline")


async def create_and_deliver(
    user_id: str,
    org_id: str,
    type: str,
    title: str,
    message: str,
    link: str = None,
    actor_id: str = None,
    actor_name: str = None,
    metadata: dict = None,
    email: str = None,
    attachments: list = None,
    skip_channels: frozenset | set | tuple = (),
    cliq_link: bool = False,
):
    """Create the in-app notification and send it on the other channels the person has switched on.

    `skip_channels` leaves out channels for this one message ("email", "push", "cliq"), for example when a burst of
    comments should stay in-app only. `cliq_link` adds the absolute link to the Cliq message, which has no button."""
    db = get_database()
    if db is None:
        return None

    skip = set(skip_channels or ())
    prefs = get_preferences(user_id, org_id)
    resolved_uid = resolve_uid(user_id)

    notif_doc = None

    if is_channel_enabled(prefs, "in_app", type):
        notif_doc = {
            "type": type,
            "title": title,
            "message": message,
            "user_id": resolved_uid,
            "organization_id": org_id,
            "link": link,
            "actor_id": actor_id,
            "actor_name": actor_name,
            "metadata": metadata or {},
            "read": False,
            "created_at": datetime.now(UTC),
        }
        result = db.notifications.insert_one(notif_doc)
        notif_doc["_id"] = str(result.inserted_id)

        # notif_doc holds a datetime; websockets serialise with plain json.dumps, which
        # raised TypeError and silently dropped every live notification.
        ws_payload = {"type": "notification", "data": _json_safe(notif_doc)}
        safe_ws(lambda: ws_manager.send_personal_message(ws_payload, resolved_uid))

    if "email" not in skip and is_channel_enabled(prefs, "email", type) and is_email_configured():
        user_email = email or get_user_email(user_id)
        if type in NO_EMAIL_FOR_ACCOUNTS and (has_account(db, user_id) or has_account(db, user_email)):
            user_email = None
        if user_email and _check_email_rate_limit(org_id):
            absolute_link = _to_absolute_link(link)
            asyncio.create_task(asyncio.to_thread(
                send_notification_email, user_email, title, message, absolute_link, None, "default", None, attachments
            ))

    if "push" not in skip and is_channel_enabled(prefs, "push", type):
        asyncio.create_task(_send_push(resolved_uid, title, message, link, str(notif_doc.get("_id")) if notif_doc else None))

    from .config import settings as _settings
    if (
        "cliq" not in skip
        and getattr(_settings, "ZOHO_CLIQ_ENABLED", False)
        and is_channel_enabled(prefs, "cliq", type)
        and type not in ("task_assigned", "cliq_followup")
    ):
        from .channel_router import use_cliq  # a person who connected Google, not Zoho, is not sent Cliq messages
        from .zoho.cliq import ZohoCliq

        cliq_email = email or get_user_email(user_id)
        if cliq_email and use_cliq(db, cliq_email):
            try:
                text = f"*{title}*\n{message}"
                if cliq_link and _to_absolute_link(link):
                    text += f"\nOpen: {_to_absolute_link(link)}"
                asyncio.create_task(
                    ZohoCliq(db).send_dm(cliq_email, text, org_id=org_id)
                )
            except Exception as e:
                logger.warning("cliq fan-out failed: %s", e)

    return notif_doc


async def _send_push(user_id: str, title: str, message: str, link: str = None, notification_id: str = None):
    db = get_database()
    if db is None:
        return
    subs = list(db["push_subscriptions"].find({"user_id": user_id}))
    if not subs:
        return

    payload = json.dumps({
        "title": title,
        "message": message,
        "link": link or "",
        "notification_id": notification_id or "",
    })

    from ..core.config import settings as cfg
    if not cfg.VAPID_PUBLIC_KEY or not cfg.VAPID_PRIVATE_KEY:
        return

    try:
        from pywebpush import WebPushException, webpush
    except ImportError:
        logger.warning("pywebpush not installed — skipping push")
        return

    vapid_private_key = cfg.VAPID_PRIVATE_KEY
    vapid_claims = {"sub": f"mailto:{cfg.VAPID_CLAIMS_EMAIL}"}

    expired_ids = []
    for sub in subs:
        try:
            webpush(
                subscription_info={"endpoint": sub["endpoint"], "keys": sub["keys"]},
                data=payload,
                vapid_private_key=vapid_private_key,
                vapid_claims=vapid_claims,
            )
        except WebPushException as e:
            status = e.response.status_code if e.response else None
            if status in (410, 404):
                expired_ids.append(sub["_id"])
            elif "410" in str(e) or "Gone" in str(e) or "404" in str(e):
                expired_ids.append(sub["_id"])
            else:
                logger.warning(f"Push send failed: {e}")
        except Exception as e:
            logger.warning(f"Push connection failed for endpoint {sub.get('endpoint','')[-40:]}: {e}")
            expired_ids.append(sub["_id"])

    if expired_ids:
        db["push_subscriptions"].delete_many({"_id": {"$in": expired_ids}})
        logger.info(f"Cleaned up {len(expired_ids)} expired push subscriptions")


async def send_digest(user_id: str, org_id: str, frequency: str = "daily"):
    db = get_database()
    if db is None:
        return

    prefs = get_preferences(user_id, org_id)
    if not prefs.get("digest", {}).get("enabled", False):
        return
    if prefs.get("digest", {}).get("frequency") != frequency:
        return

    from datetime import timedelta
    cutoff = datetime.utcnow() - timedelta(days=1 if frequency == "daily" else 7)

    notifications = list(
        db.notifications.find({
            "user_id": user_id,
            "organization_id": org_id,
            "created_at": {"$gte": cutoff},
        }).sort("created_at", -1).limit(50)
    )

    if not notifications:
        return

    email = get_user_email(user_id)
    if email and is_email_configured():
        items = [
            {"title": n.get("title", ""), "message": n.get("message", ""),
             "created_at": str(n.get("created_at", ""))}
            for n in notifications
        ]
        from ..core.email_service import send_digest_email
        asyncio.create_task(asyncio.to_thread(
            send_digest_email, email, items, frequency
        ))
