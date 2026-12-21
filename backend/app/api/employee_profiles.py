"""Employee dashboard profiles (Phase 0): which dashboard pack each person gets.

Separate from the owner dashboard on purpose: nothing here touches ``api/dashboard.py``. See
``core/dashboard_profiles.py`` for how a profile is worked out from the org chart.

  GET  /options          the packs and role families that can be chosen (any team member)
  GET  /me               the signed-in person's own profile. Identity comes from the login, never from the URL
  GET  /org              owner only: every team member with the profile they would get
  PUT  /{member_id}      owner only: set departments, role family, or pick the pack by hand ("auto" removes the pick)
"""

from __future__ import annotations

import logging
import re
from datetime import datetime

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..core.dashboard_profiles import (
    PACKS,
    ROLE_FAMILIES,
    employee_dashboard_enabled,
    employee_landing_is_my_day,
    normalise_departments,
    resolve_profile,
)
from ..core.database import get_database
from ..core.pack_suggestion import suggest_for_member
from ..dependencies.auth import get_current_user
from ..dependencies.scope import is_org_owner, resolve_user_org_ids, user_email

router = APIRouter()
logger = logging.getLogger("yesboss.employee_profiles")


class ProfileUpdate(BaseModel):
    departments: list[str] | None = None     # primary first; [] clears
    role_family: str | None = None           # one of ROLE_FAMILIES; "" clears
    pack: str | None = None                  # one of PACKS; "auto" removes a manual pick


def _db():
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")
    return db


def _member_out(member: dict) -> dict:
    return {
        "member_id": str(member["_id"]),
        "organization_id": member.get("organization_id"),
        "email": member.get("email"),
        "full_name": member.get("full_name"),
        "role": member.get("role"),
        "profile": resolve_profile(member),
    }


@router.get("/options")
async def profile_options(current_user=Depends(get_current_user)):
    return {
        "packs": [{"id": k, "label": v} for k, v in PACKS.items()],
        "role_families": [{"id": k, "label": v} for k, v in ROLE_FAMILIES.items()],
    }


@router.get("/me")
async def my_profile(current_user=Depends(get_current_user)):
    """The caller's own profile. Looked up by the signed-in email, so one person can never read another's."""
    db = _db()
    email = user_email(current_user)
    member = None
    if email:
        pattern = {"$regex": f"^{re.escape(email)}$", "$options": "i"}
        orgs = [str(o) for o in await resolve_user_org_ids(db, current_user)]
        if orgs:
            member = db.org_chart_members.find_one({"organization_id": {"$in": orgs}, "email": pattern})
    if not member:
        # Not on a team list (an owner, or someone not added yet): the general dashboard, and say so.
        return {"is_member": False, "dashboard_enabled": False, "profile": resolve_profile(None)}
    out = _member_out(member)
    org_id = member.get("organization_id")
    return {"is_member": True, "dashboard_enabled": employee_dashboard_enabled(db, org_id),
            "landing_is_my_day": employee_landing_is_my_day(db, org_id), **out}


@router.get("/org")
async def org_profiles(organization_id: str, current_user=Depends(get_current_user)):
    db = _db()
    if not await is_org_owner(db, organization_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")
    members = list(db.org_chart_members.find({"organization_id": organization_id}).sort("full_name", 1))
    return {"members": [_member_out(m) for m in members], "total": len(members)}


class SuggestionDecision(BaseModel):
    action: str          # "approve" | "reject"


def _uid_for_email(db, email: str) -> str:
    doc = db.users.find_one({"email": {"$regex": f"^{re.escape(email)}$", "$options": "i"}}) if email else None
    return str((doc or {}).get("uid") or "")


async def _tell_owner(db, member: dict, suggestion: dict) -> None:
    """A new suggestion waits for the owner's approval, so the owner is told. Never blocks the suggestion if sending fails."""
    try:
        from ..core.notification_service import create_and_deliver
        from .employee_dashboard import _nice_name, _recipient_email

        org_id = str(member.get("organization_id"))
        owner = _recipient_email(db, org_id, None)
        if not owner:
            return
        who = _nice_name(member.get("full_name"), member.get("email"))
        await create_and_deliver(
            user_id=owner, org_id=org_id, type="dashboard_suggestion",
            title=f"Dashboard suggestion for {who}",
            message=f"Based on their documents, {who} may fit the {suggestion['pack_label']} dashboard. It stays as it is until you approve.",
            link="/dashboard/team-dashboards", actor_name="YesBoss", email=owner,
        )
    except Exception:
        logger.exception("could not tell the owner about a dashboard suggestion")


@router.post("/suggest/me")
async def suggest_for_me(current_user=Depends(get_current_user)):
    """"Suggest my dashboard from my documents." Reads only the caller's own uploads and only saves a suggestion for approval."""
    db = _db()
    email = user_email(current_user)
    orgs = [str(o) for o in await resolve_user_org_ids(db, current_user)]
    member = None
    if email and orgs:
        member = db.org_chart_members.find_one({"organization_id": {"$in": orgs}, "email": {"$regex": f"^{re.escape(email)}$", "$options": "i"}})
    if not member:
        raise HTTPException(status_code=404, detail="You are not on your company's team list yet")
    result = await suggest_for_member(db, str(member["organization_id"]), member, _uid_for_email(db, email) or str(getattr(current_user, "id", "") or ""))
    if result["status"] == "suggested":
        await _tell_owner(db, member, result["suggestion"])
    return result


@router.post("/suggest/{member_id}")
async def suggest_for_one(member_id: str, current_user=Depends(get_current_user)):
    """Owner only: ask for a suggestion for one team member, from that person's own uploads."""
    db = _db()
    try:
        member = db.org_chart_members.find_one({"_id": ObjectId(member_id)})
    except (InvalidId, TypeError):
        member = None
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")
    org_id = str(member.get("organization_id"))
    if not await is_org_owner(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")
    result = await suggest_for_member(db, org_id, member, _uid_for_email(db, str(member.get("email") or "")))
    return result


@router.post("/{member_id}/suggestion")
async def decide_suggestion(member_id: str, body: SuggestionDecision, current_user=Depends(get_current_user)):
    """Owner only: approve a suggestion (it becomes the person's dashboard) or reject it (it is not suggested again)."""
    db = _db()
    try:
        oid = ObjectId(member_id)
    except (InvalidId, TypeError):
        raise HTTPException(status_code=404, detail="Member not found")
    member = db.org_chart_members.find_one({"_id": oid})
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")
    if not await is_org_owner(db, member.get("organization_id"), current_user):
        raise HTTPException(status_code=403, detail="Access denied")
    pending = member.get("dashboard_suggestion") or {}
    if pending.get("status") != "suggested" or pending.get("pack") not in PACKS:
        raise HTTPException(status_code=409, detail="There is no suggestion waiting for this person")
    action = (body.action or "").strip().lower()
    now = datetime.utcnow()
    if action == "approve":
        db.org_chart_members.update_one({"_id": oid}, {
            "$set": {"dashboard_profile": {"pack": pending["pack"], "source": "ai-approved", "status": "active",
                                           "updated_by": user_email(current_user), "updated_at": now}, "updated_at": now},
            "$unset": {"dashboard_suggestion": ""},
        })
    elif action == "reject":
        db.org_chart_members.update_one({"_id": oid}, {
            "$set": {"dashboard_suggestion_rejected": {"pack": pending["pack"], "at": now, "by": user_email(current_user)}, "updated_at": now},
            "$unset": {"dashboard_suggestion": ""},
        })
    else:
        raise HTTPException(status_code=422, detail="Action must be approve or reject")
    return _member_out(db.org_chart_members.find_one({"_id": oid}))


@router.put("/{member_id}")
async def set_profile(member_id: str, body: ProfileUpdate, current_user=Depends(get_current_user)):
    db = _db()
    try:
        oid = ObjectId(member_id)
    except (InvalidId, TypeError):
        raise HTTPException(status_code=404, detail="Member not found")
    member = db.org_chart_members.find_one({"_id": oid})
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")
    org_id = member.get("organization_id")
    if not await is_org_owner(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    sent = body.model_fields_set
    patch: dict = {}
    unset: dict = {}

    if "departments" in sent:
        departments = normalise_departments(body.departments or [])
        patch["departments"] = departments
        patch["department"] = departments[0] if departments else ""   # the old field stays the primary department

    if "role_family" in sent:
        family = (body.role_family or "").strip().lower()
        if family and family not in ROLE_FAMILIES:
            raise HTTPException(status_code=422, detail=f"Unknown role family. Choose one of: {', '.join(ROLE_FAMILIES)}")
        if family:
            patch["role_family"] = family
        else:
            unset["role_family"] = ""

    if "pack" in sent:
        unset["dashboard_suggestion"] = ""      # the owner has now decided by hand; a waiting suggestion is moot
        pack = (body.pack or "").strip().lower()
        if pack in ("", "auto"):
            unset["dashboard_profile"] = ""
        elif pack in PACKS:
            patch["dashboard_profile"] = {
                "pack": pack, "source": "manual", "status": "active",
                "updated_by": user_email(current_user), "updated_at": datetime.utcnow(),
            }
        else:
            raise HTTPException(status_code=422, detail=f"Unknown dashboard. Choose one of: {', '.join(PACKS)} (or 'auto')")

    if not patch and not unset:
        return _member_out(member)

    patch["updated_at"] = datetime.utcnow()
    update: dict = {"$set": patch}
    if unset:
        update["$unset"] = unset
    db.org_chart_members.update_one({"_id": oid}, update)
    return _member_out(db.org_chart_members.find_one({"_id": oid}))
