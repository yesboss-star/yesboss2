import asyncio
import re
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..core.database import get_database
from ..core.org_domain import normalize_domain, org_domain_verified, user_proves_domain, verified_claim_on
from ..core.org_names import companies_named_like, is_owner_of, shares_verified_domain
from ..dependencies.auth import get_current_user, get_current_user_optional
from ..dependencies.scope import is_org_member, is_org_owner

router = APIRouter()

class OrganizationCreate(BaseModel):
    name: str
    domain: str | None = None
    website_url: str | None = None
    industry: str | None = None
    industries: list | None = None
    micro_vertical: str | None = ""
    micro_verticals: list | None = None
    size: str | None = None
    owner_id: str | None = None
    co_owners: list | None = []
    social_links: dict | None = None
    persona_answers: list | None = None
    check_in_frequency_days: int | None = 7
    # The person was told a company with this name already exists and said theirs is a different one.
    confirm_distinct: bool = False

class OrganizationUpdate(BaseModel):
    name: str | None = None
    domain: str | None = None
    website_url: str | None = None
    industry: str | None = None
    industries: list | None = None
    micro_vertical: str | None = None
    micro_verticals: list | None = None
    size: str | None = None
    social_links: dict | None = None
    persona_answers: list | None = None
    check_in_frequency_days: int | None = None

def _make_owner(db, uid: str) -> None:
    """Saves the owner role for someone who has just created a company (profile and sign-in claim). Never blocks creating the company."""
    log = __import__("logging").getLogger("yesboss.orgs")
    try:
        db.users.update_one({"uid": uid, "role": {"$ne": "owner"}}, {"$set": {"role": "owner", "updated_at": datetime.utcnow().isoformat()}})
    except Exception as e:  # noqa: BLE001
        log.warning("Could not save the owner role for %s: %s", uid, e)
    try:
        from ..core.firebase_admin import set_custom_user_claims
        set_custom_user_claims(uid, {"role": "owner"})
    except Exception as e:  # noqa: BLE001
        log.warning("Could not set the owner claim for %s: %s", uid, e)


def _name_clash(db, name: str, current_user, caller_uid: str) -> dict | None:
    """A company with this name already exists: what the sign-up page needs to ask the person what to do.

    A name is not an identity (real companies share names), so this is a question, not a refusal, with two exceptions:
    the person's own company (they are taken back into it instead of making a twin) and a colleague on that company's
    proven domain (`must_join`: they cannot say it is a different company). Nothing about who owns it is given away."""
    matches = companies_named_like(db, name)
    if not matches:
        return None
    email = (getattr(current_user, "email", "") or "").strip().lower()

    mine = next((o for o in matches if is_owner_of(o, caller_uid, email)), None)
    if mine:
        return {
            "code": "company_name_exists",
            "message": "You already have a company with this name.",
            "is_yours": True, "must_join": False, "count": len(matches),
            "organization": {
                **_public_org(mine), "owner_id": mine.get("owner_id"), "co_owners": mine.get("co_owners") or [],
                "created_at": mine["created_at"].isoformat() if hasattr(mine.get("created_at"), "isoformat") else mine.get("created_at"),
            },
        }

    colleague_of = next((o for o in matches if shares_verified_domain(db, o, email)), None)
    chosen = colleague_of or next((o for o in matches if org_domain_verified(db, o)), matches[0])
    return {
        "code": "company_name_exists",
        "message": "A company with this name is already on YesBoss.",
        "is_yours": False, "must_join": colleague_of is not None, "count": len(matches),
        "organization": _public_org(chosen),
    }


@router.post("")
async def create_organization(request: OrganizationCreate, current_user=Depends(get_current_user)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    # The creator is the owner. Trusting a body `owner_id` / `co_owners` let anyone create an
    # organization owned by someone else (and squat a company's domain).
    caller_uid = getattr(current_user, "id", None) or getattr(current_user, "uid", None)
    if not caller_uid:
        raise HTTPException(status_code=401, detail="Not authenticated")

    domain = request.domain.lower().strip() if request.domain else ""
    domain_verified = False
    if domain:
        # Only a company that PROVED its domain keeps others from using it. An unproven claim is just text: it blocks no one
        # (otherwise the first person to type a company's domain would lock the real company out of its own name).
        if verified_claim_on(db, domain):
            raise HTTPException(
                status_code=409,
                detail=f"An organization with domain '{domain}' already exists. Please contact the existing owner to be added as a co-owner."
            )
        domain_verified = user_proves_domain(db, current_user, domain)

    clash = _name_clash(db, request.name, current_user, caller_uid)
    if clash and not (request.confirm_distinct and not clash["must_join"]):
        raise HTTPException(status_code=409, detail=clash)

    org_doc = {
        "name": request.name,
        "domain": domain,
        "domain_verified": domain_verified,
        "website_url": request.website_url,
        "industry": request.industry,
        "industries": request.industries or ([request.industry] if request.industry else []),
        "micro_vertical": request.micro_vertical,
        "micro_verticals": request.micro_verticals or ([request.micro_vertical] if request.micro_vertical else []),
        "size": request.size,
        "owner_id": caller_uid,
        "co_owners": [],
        "social_links": request.social_links or {},
        "persona_answers": request.persona_answers or [],
        "check_in_frequency_days": request.check_in_frequency_days or 7,
        "last_check_in": None,
        "created_at": datetime.utcnow(),
        "updated_at": datetime.utcnow()
    }

    result = db.organizations.insert_one(org_doc)
    org_doc["_id"] = str(result.inserted_id)

    # Whoever creates a company is its owner. Someone who signed up as a team member and then chose "I'm the owner" kept the
    # employee role (the role claim wins over company ownership), so the dashboard showed the employee view for their own company.
    _make_owner(db, caller_uid)

    # Fire-and-forget: generate default goals for the new org
    async def _gen_defaults():
        try:
            from ..agents.default_goals_agent import generate_default_goals as _gen
            industry = request.industry or "General"
            micro_vertical = request.micro_vertical or ""
            owner_id = request.owner_id
            goals = await _gen(industry, micro_vertical, count=5)
            for g in goals:
                goal_doc = {
                    "title": g["title"],
                    "description": g.get("description", ""),
                    "priority": g.get("priority", "medium"),
                    "timeline": g.get("suggested_timeline"),
                    "department": g.get("department") or "Operations",
                    "organization_id": org_doc["_id"],
                    "created_by": owner_id,
                    "status": "active",
                    "goal_type": g.get("goal_type", "short_term"),
                    "duration": g.get("duration", "one_time"),
                    "is_default": True,
                    "industry": industry,
                    "micro_vertical": micro_vertical,
                    "created_at": datetime.utcnow(),
                    "updated_at": datetime.utcnow(),
                }
                db.goals.insert_one(goal_doc)
        except Exception as e:
            logger = __import__("logging").getLogger("yesboss.orgs")
            logger.warning(f"Failed to generate default goals: {e}")

    asyncio.create_task(_gen_defaults())

    return {"organization": org_doc}

@router.get("/me")
async def get_my_organization(current_user = Depends(get_current_user_optional)):
    """Return the organization for the current user — as owner/co-owner, or as an
    org_chart_member (employee)."""
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    user_id = getattr(current_user, 'id', None) if current_user else None
    user_email = getattr(current_user, 'email', None) if current_user else None

    if not user_id and not user_email:
        raise HTTPException(status_code=401, detail="Authentication required")

    query = {"$or": []}
    if user_id:
        query["$or"].append({"owner_id": user_id})
        query["$or"].append({"co_owners": user_id})
    if user_email:
        query["$or"].append({"owner_id": user_email})
        query["$or"].append({"co_owners": user_email})

    if not query["$or"]:
        raise HTTPException(status_code=401, detail="Authentication required")

    org = db.organizations.find_one(query)
    if not org and user_email:
        # Employees are org_chart_members (not owners) — resolve their org by email.
        # org_chart_members.organization_id is stored as a STRING, while
        # organizations._id is an ObjectId — cast before lookup or we 404 every
        # employee (the "empty employee dashboard" bug).
        member = db.org_chart_members.find_one(
            {"email": {"$regex": f"^{re.escape(user_email)}$", "$options": "i"}}
        )
        if member and member.get("organization_id"):
            from bson import ObjectId as _OID
            mid = member.get("organization_id")
            org = db.organizations.find_one({"_id": _OID(mid) if _OID.is_valid(mid) else mid})

    if not org:
        raise HTTPException(status_code=404, detail="No organization found for this user")

    org["_id"] = str(org["_id"])
    return {"organization": org}

@router.get("/{org_id}")
async def get_organization(org_id: str, current_user = Depends(get_current_user)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from bson import ObjectId
    org = db.organizations.find_one({"_id": ObjectId(org_id)})

    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")

    if not await is_org_member(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    org["_id"] = str(org["_id"])
    return {"organization": org}

@router.put("/{org_id}")
async def update_organization(org_id: str, request: OrganizationUpdate, current_user = Depends(get_current_user)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from bson import ObjectId

    if not await is_org_owner(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    update_data = {k: v for k, v in request.model_dump().items() if v is not None}
    update_data["updated_at"] = datetime.utcnow()

    # Changing the domain is claiming a new one: the same proof applies, and a verified holder cannot be taken over.
    if "domain" in update_data:
        update_data["domain"] = str(update_data["domain"]).lower().strip()
        current = db.organizations.find_one({"_id": ObjectId(org_id)}, {"domain": 1}) or {}
        if normalize_domain(update_data["domain"]) != normalize_domain(current.get("domain")):
            if update_data["domain"] and verified_claim_on(db, update_data["domain"], exclude_id=ObjectId(org_id)):
                raise HTTPException(
                    status_code=409,
                    detail=f"An organization with domain '{update_data['domain']}' already exists. Please contact the existing owner to be added as a co-owner."
                )
            update_data["domain_verified"] = bool(update_data["domain"]) and user_proves_domain(db, current_user, update_data["domain"])

    db.organizations.update_one(
        {"_id": ObjectId(org_id)},
        {"$set": update_data}
    )

    org = db.organizations.find_one({"_id": ObjectId(org_id)})
    org["_id"] = str(org["_id"])

    return {"organization": org}


_PUBLIC_ORG_FIELDS = ("_id", "name", "domain", "website_url", "industry", "micro_vertical", "size")


def _public_org(org: dict) -> dict:
    """What a non-member may see about a company: enough to pick it, nothing about ownership."""
    return {k: (str(org[k]) if k == "_id" else org.get(k)) for k in _PUBLIC_ORG_FIELDS if k in org}


@router.get("")
async def list_organizations(search: str | None = None, limit: int = 20, current_user=Depends(get_current_user)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    query = {}
    if search:
        pattern = re.escape(search)
        query["$or"] = [
            {"name": {"$regex": pattern, "$options": "i"}},
            {"domain": {"$regex": pattern, "$options": "i"}},
            {"industry": {"$regex": pattern, "$options": "i"}},
        ]

    organizations = [_public_org(o) for o in db.organizations.find(query).limit(min(max(limit, 1), 200))]

    return {"organizations": organizations}


@router.get("/by-domain/{domain}")
async def get_organization_by_domain(domain: str, current_user=Depends(get_current_user)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    domain = domain.lower().strip()
    # Several companies can type the same domain; the one that proved it is the real one.
    candidates = list(db.organizations.find({"domain": {"$regex": f"^{re.escape(domain)}$", "$options": "i"}}))
    org = next((o for o in candidates if org_domain_verified(db, o)), candidates[0] if candidates else None)

    if not org:
        return {"organization": None, "domain": domain}

    # Owners / members get the full document (the onboarding flow reads owner_id/co_owners to
    # work out the caller's rank). Anyone else only gets the public subset.
    is_member = await is_org_member(db, str(org["_id"]), current_user)
    owner_id = org.get("owner_id")
    org["_id"] = str(org["_id"])
    if not is_member:
        org = _public_org(org)

    primary_owner = None
    if owner_id:
        user_doc = db.users.find_one({"uid": owner_id}, {"full_name": 1, "email": 1})
        if user_doc:
            primary_owner = {
                "full_name": user_doc.get("full_name", ""),
                "email": user_doc.get("email", ""),
            }

    # is_member tells the sign-up page the caller is already on this company's org chart (someone the owner invited),
    # so it can send them into the app instead of asking them to request co-owner access.
    return {"organization": org, "primary_owner": primary_owner, "is_member": is_member}

class AddOwnerRequest(BaseModel):
    uid: str

@router.post("/{org_id}/add-owner")
async def add_owner(org_id: str, request: AddOwnerRequest, current_user = Depends(get_current_user)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from bson import ObjectId

    if not await is_org_owner(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    org = db.organizations.find_one({"_id": ObjectId(org_id)})
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")

    existing_co_owners = org.get("co_owners", []) or []
    if request.uid not in existing_co_owners and request.uid != org.get("owner_id"):
        existing_co_owners.append(request.uid)
        db.organizations.update_one(
            {"_id": ObjectId(org_id)},
            {"$set": {"co_owners": existing_co_owners, "updated_at": datetime.utcnow()}}
        )

    org = db.organizations.find_one({"_id": ObjectId(org_id)})
    org["_id"] = str(org["_id"])
    return {"organization": org}

class GenerateDefaultGoalsRequest(BaseModel):
    industry: str | None = None
    micro_vertical: str | None = None
    count: int = 5
    owner_id: str | None = None
    provider: str | None = None


@router.post("/{org_id}/generate-default-goals")
async def generate_default_goals(
    org_id: str,
    request: GenerateDefaultGoalsRequest,
    current_user = Depends(get_current_user)
):
    from bson import ObjectId

    from ..agents.default_goals_agent import generate_default_goals as _gen_goals

    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    org = db.organizations.find_one({"_id": ObjectId(org_id)})
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")

    if not await is_org_owner(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    industry = request.industry or org.get("industry", "General")
    micro_vertical = request.micro_vertical or org.get("micro_vertical", "")
    owner_id = request.owner_id or org.get("owner_id")
    user_id = getattr(current_user, 'id', None) if current_user else owner_id

    goals = await _gen_goals(
        industry=industry,
        micro_vertical=micro_vertical,
        count=request.count,
        provider=request.provider,
    )

    inserted = []
    for g in goals:
        goal_doc = {
            "title": g["title"],
            "description": g.get("description", ""),
            "priority": g.get("priority", "medium"),
            "timeline": g.get("suggested_timeline"),
            "department": g.get("department"),
            "organization_id": org_id,
            "created_by": user_id,
            "status": "active",
            "goal_type": g.get("goal_type", "short_term"),
            "duration": g.get("duration", "one_time"),
            "is_default": True,
            "industry": industry,
            "micro_vertical": micro_vertical,
            "created_at": datetime.utcnow(),
            "updated_at": datetime.utcnow(),
        }
        result = db.goals.insert_one(goal_doc)
        goal_doc["_id"] = str(result.inserted_id)
        inserted.append(goal_doc)

    return {"goals": inserted, "count": len(inserted)}


@router.get("/{org_id}/owners")
async def get_organization_owners(org_id: str, current_user = Depends(get_current_user)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from bson import ObjectId

    if not await is_org_member(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    org = db.organizations.find_one({"_id": ObjectId(org_id)})
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")

    owner_ids = []
    primary_owner_id = org.get("owner_id")
    if primary_owner_id:
        owner_ids.append(primary_owner_id)

    co_owners = org.get("co_owners", []) or []
    for uid in co_owners:
        if uid not in owner_ids:
            owner_ids.append(uid)

    users = list(db.users.find({"uid": {"$in": owner_ids}}))
    users_map = {u["uid"]: u for u in users}

    owners_list = []
    for uid in owner_ids:
        user = users_map.get(uid, {})
        owners_list.append({
            "uid": uid,
            "email": user.get("email", ""),
            "full_name": user.get("full_name", ""),
            "role": "primary_owner" if uid == primary_owner_id else "co_owner",
        })

    return {"owners": owners_list}


@router.get("/{org_id}/employees")
async def get_organization_employees(org_id: str, current_user = Depends(get_current_user)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    if not await is_org_member(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    employees = list(db.employees.find({"organization_id": org_id}))

    for emp in employees:
        emp["_id"] = str(emp["_id"])

    return {"employees": employees}

@router.delete("/{org_id}")
async def delete_organization(org_id: str, current_user = Depends(get_current_user)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from bson import ObjectId

    if not await is_org_owner(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    db.organizations.delete_one({"_id": ObjectId(org_id)})

    return {"success": True, "message": "Organization deleted"}
