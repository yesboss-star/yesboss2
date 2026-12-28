"""Zoho CRM: every owner and employee connects their own CRM sign-in, read-only.

A person only ever sees and removes their own connection: who they are comes from the verified session, never from the
request. The OAuth callback is the one route with no session (the browser arrives from Zoho); it is protected by a
signed, expiring state token minted for the signed-in person.

An owner connects first. An employee's sign-in is accepted only if it belongs to the same Zoho CRM company.
"""
import logging
from types import SimpleNamespace
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse

from ..core import crm_connections
from ..core.config import settings
from ..core.database import get_database
from ..core.oauth_state import sign_state, verify_state
from ..core.zoho import crm
from ..dependencies.auth import get_current_user
from ..dependencies.scope import is_org_member, is_org_owner
from .zoho_auth import _request_origin

logger = logging.getLogger("yesboss.api.crm")

router = APIRouter()           # signed-in members, tenant-guarded in main.py
callback_router = APIRouter()  # the browser coming back from Zoho


def _db():
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")
    return db


def _uid(user) -> str:
    return getattr(user, "uid", None) or getattr(user, "id", None) or ""


async def _member(db, org_id: str | None, user) -> str:
    if not org_id:
        raise HTTPException(status_code=400, detail="organization_id is required")
    if not _uid(user) or not await is_org_member(db, org_id, user):
        raise HTTPException(status_code=403, detail="You are not part of this company")
    return org_id


@router.get("/status")
async def status(organization_id: str | None = None, current_user=Depends(get_current_user)):
    """The signed-in person's own connection. Never includes a token."""
    db = _db()
    org_id = await _member(db, organization_id, current_user)
    conn = crm_connections.get(db, org_id, _uid(current_user))
    owner = await is_org_owner(db, org_id, current_user)
    connected_at = (conn or {}).get("connected_at")
    return {
        "configured": crm.configured(),
        "connected": bool(conn),
        "company_name": (conn or {}).get("company_name"),
        "connected_at": connected_at.isoformat() + "Z" if connected_at else None,
        "is_owner": owner,
        "owner_connected": bool(await crm_connections.owner_company(db, org_id)),
    }


@router.get("/auth-url")
async def auth_url(request: Request, organization_id: str | None = None, current_user=Depends(get_current_user)):
    db = _db()
    org_id = await _member(db, organization_id, current_user)
    if not crm.configured():
        raise HTTPException(status_code=503, detail="Zoho is not set up on this server yet.")
    if not await is_org_owner(db, org_id, current_user) and not await crm_connections.owner_company(db, org_id):
        raise HTTPException(status_code=409, detail="Ask your company owner to connect Zoho CRM first.")
    redirect_uri = f"{_request_origin(request)}/api/v1/crm/callback"
    return {"url": crm.auth_url(sign_state(f"crm~{org_id}~{_uid(current_user)}"), redirect_uri)}


@callback_router.get("/callback")
async def callback(
    request: Request,
    code: str | None = Query(None),
    state: str | None = Query(None),
    error: str | None = Query(None),
):
    origin = _request_origin(request)
    landing = origin if "localhost" not in origin else (getattr(settings, "FRONTEND_URL", "") or "http://localhost:3000").rstrip("/")

    def done(ok: bool, message: str = "") -> RedirectResponse:
        suffix = "" if ok else "&status=error&message=" + message.replace(" ", "+")
        return RedirectResponse(url=f"{landing}/oauth/connected?provider=crm{suffix}", status_code=302)

    parts = (verify_state(state) or "").split("~")
    if error or not code or len(parts) != 3 or parts[0] != "crm":
        return done(False, "Zoho CRM was not connected")
    _, org_id, uid = parts
    db = _db()
    email = (db.users.find_one({"uid": uid}) or {}).get("email", "")
    user = SimpleNamespace(id=uid, uid=uid, email=email)
    if not await is_org_member(db, org_id, user):
        return done(False, "You are not part of this company")

    token_data: dict[str, Any] = {}
    try:
        token_data = await crm.exchange_code(code, f"{origin}/api/v1/crm/callback")
        company = await crm.org_details(token_data.get("api_domain", ""), token_data["access_token"])
    except crm.CrmError as e:
        logger.warning("crm connect failed for org %s: %s", org_id, e)
        await crm.revoke(token_data.get("refresh_token", ""))
        return done(False, str(e).rstrip("."))

    owner = await is_org_owner(db, org_id, user)
    anchor = await crm_connections.owner_company(db, org_id, exclude_user=uid)
    refusal = ""
    if not owner and not anchor:
        refusal = "Ask your company owner to connect Zoho CRM first"
    elif anchor and anchor != company["zgid"]:
        refusal = "This Zoho CRM belongs to a different company than the owner's"
    if refusal:
        await crm.revoke(token_data.get("refresh_token", ""))
        return done(False, refusal)

    crm_connections.save(db, org_id, uid, email, token_data, company)
    if owner:
        await crm_connections.forget_other_companies(db, org_id, company["zgid"])
    return done(True)


@router.post("/disconnect")
async def disconnect(organization_id: str | None = None, current_user=Depends(get_current_user)):
    db = _db()
    org_id = await _member(db, organization_id, current_user)
    await crm_connections.forget(db, org_id, user_id=_uid(current_user))
    return {"disconnected": True}
