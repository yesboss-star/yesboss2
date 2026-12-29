"""The CRM on the dashboards (read-only).

* GET /dashboard  the owner's CRM box, above Financial Metrics. Owner only.
* GET /me         the Sales tab of an employee's My Day: their own calls, leads, deals and revenue. Sales people only.

Both show the signed-in person's own Zoho CRM: records are read with their own Zoho sign-in, so Zoho decides what is
visible. Nothing is written anywhere, here or in Zoho.
"""
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from ..core.dashboard_profiles import employee_dashboard_enabled, resolve_profile
from ..core.database import get_database
from ..core.zoho import ZohoOAuth, crm_dashboard, crm_data, crm_employee
from ..core.zoho.base import has_crm_scope
from ..dependencies.auth import get_current_user
from ..dependencies.scope import is_org_owner, user_email
from .employee_dashboard import _context

logger = logging.getLogger("yesboss.zoho_crm")
router = APIRouter()  # tenant-guarded in main.py


def _db():
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")
    return db


async def _read(db, current_user, refresh: bool) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any]]:
    """Read this person's CRM. Returns (what to answer if it cannot be shown, the records, their Zoho token record)."""
    user_id = getattr(current_user, "id", None) or getattr(current_user, "email", None)
    token = await ZohoOAuth(db).get_token(user_id) if user_id else None
    if not token or not token.get("access_token"):
        return {"state": "off"}, None, {}
    if not has_crm_scope(token.get("scope")):
        # connected before CRM was part of the connection: one reconnect adds it
        return {"state": "reconnect", "message": "Zoho CRM needs to be connected. Connect Zoho again and allow CRM access."}, None, token
    if refresh:
        crm_data.forget(user_id)
    try:
        data = await crm_data.read(db, user_id)
    except crm_data.CrmReconnect as e:
        return {"state": "reconnect", "message": str(e)}, None, token
    except crm_data.CrmReadError as e:
        return {"state": "error", "message": str(e)}, None, token
    except Exception as e:  # a CRM problem must never break the dashboard; no payloads in the log
        logger.warning("crm dashboard failed: %s", e.__class__.__name__)
        return {"state": "error", "message": "Zoho CRM could not be read just now. Please try again in a moment."}, None, token
    if data is None:
        return {"state": "off"}, None, token
    return None, data, token


@router.get("/dashboard")
async def dashboard(organization_id: str | None = None, refresh: bool = False, current_user=Depends(get_current_user)):
    db = _db()
    if not organization_id:
        raise HTTPException(status_code=400, detail="organization_id is required")
    if not await is_org_owner(db, organization_id, current_user):
        raise HTTPException(status_code=403, detail="Only the owner can see the CRM on the dashboard")
    early, data, _ = await _read(db, current_user, refresh)
    return early or crm_dashboard.build(data)


@router.get("/me")
async def my_crm(organization_id: str | None = None, refresh: bool = False, current_user=Depends(get_current_user)):
    db = _db()
    org_id, member = await _context(db, current_user, organization_id)
    profile = resolve_profile(member)
    if "sales" not in [profile["pack"], *profile["extra_packs"]] or not employee_dashboard_enabled(db, org_id):
        raise HTTPException(status_code=403, detail="The CRM view is for people in Sales")
    early, data, token = await _read(db, current_user, refresh)
    if early:
        return early
    # the person's own records: their sign-in email here and the one they use for Zoho
    return crm_employee.build(data, {user_email(current_user) or "", str(token.get("zoho_mail_id") or "")})
