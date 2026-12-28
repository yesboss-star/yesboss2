"""Each person's own Zoho CRM connection: one per person per YesBoss company, never shared between people."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from .zoho import crm


def get(db, org_id: str, user_id: str) -> dict[str, Any] | None:
    if not org_id or not user_id:
        return None
    return db.crm_connections.find_one({"organization_id": org_id, "user_id": user_id})


def save(db, org_id: str, user_id: str, user_email: str, token_data: dict[str, Any], company: dict[str, str]) -> None:
    now = datetime.utcnow()
    db.crm_connections.update_one(
        {"organization_id": org_id, "user_id": user_id},
        {"$set": {
            "organization_id": org_id,
            "user_id": user_id,
            "user_email": (user_email or "").strip().lower(),
            "access_token": token_data.get("access_token", ""),
            "refresh_token": token_data.get("refresh_token", ""),
            "expires_at": now + timedelta(seconds=int(token_data.get("expires_in") or 3600)),
            "api_domain": token_data.get("api_domain", ""),
            "scope": token_data.get("scope") or crm.CRM_SCOPES,
            "zgid": company["zgid"],
            "company_name": company["company_name"],
            "connected_at": now,
        }},
        upsert=True,
    )


async def _drop(db, query: dict[str, Any]) -> int:
    found = list(db.crm_connections.find(query))
    for conn in found:
        db.crm_connections.delete_one({"_id": conn["_id"]})  # gone here first: nothing below may keep it alive
        await crm.revoke(conn.get("refresh_token", ""))
    return len(found)


async def forget(db, org_id: str | None = None, user_id: str = "", email: str = "") -> int:
    """Remove a person's connection (they disconnected, were removed, or their account was deleted)."""
    who: list[dict[str, Any]] = []
    if user_id:
        who.append({"user_id": user_id})
    if email:
        who.append({"user_email": {"$regex": f"^{re.escape(email.strip())}$", "$options": "i"}})
    if not who:
        return 0
    return await _drop(db, {"$or": who, **({"organization_id": str(org_id)} if org_id else {})})
