"""Each person's own Zoho CRM connection: one per person per YesBoss company, never shared between people."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

from ..dependencies.scope import is_org_owner
from .zoho import crm


def get(db, org_id: str, user_id: str) -> dict[str, Any] | None:
    if not org_id or not user_id:
        return None
    return db.crm_connections.find_one({"organization_id": org_id, "user_id": user_id})


async def owner_company(db, org_id: str, exclude_user: str = "") -> str:
    """The Zoho company id of the CRM an owner of this YesBoss company has connected ("" when none has)."""
    for conn in db.crm_connections.find({"organization_id": org_id}):
        if conn.get("user_id") == exclude_user:
            continue
        who = SimpleNamespace(id=conn.get("user_id"), uid=conn.get("user_id"), email=conn.get("user_email", ""))
        if await is_org_owner(db, org_id, who):
            return str(conn.get("zgid") or "")
    return ""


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


async def forget_other_companies(db, org_id: str, zgid: str) -> int:
    """An owner connected a different CRM company: connections to the old one no longer belong here."""
    return await _drop(db, {"organization_id": org_id, "zgid": {"$ne": zgid}})
