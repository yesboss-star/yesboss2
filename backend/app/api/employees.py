import logging
import os
import re
from datetime import datetime

from bson import ObjectId
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..core.database import get_database
from ..core.org_domain import org_domain_verified
from ..dependencies.auth import get_current_user
from ..dependencies.scope import is_org_member, is_org_owner

router = APIRouter()
logger = logging.getLogger("yesboss.employees")

class EmployeeCreate(BaseModel):
    email: str
    full_name: str
    phone: str | None = None
    role: str
    department: str | None = None
    manager_id: str | None = None
    organization_id: str

class EmployeeUpdate(BaseModel):
    full_name: str | None = None
    phone: str | None = None
    department: str | None = None
    manager_id: str | None = None

@router.get("")
async def list_employees(
    org_id: str | None = None,
    search: str | None = None,
    current_user = Depends(get_current_user),
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from ..dependencies.scope import resolve_user_org_ids

    user_org_ids = await resolve_user_org_ids(db, current_user)
    if not user_org_ids:
        raise HTTPException(status_code=403, detail="Access denied")

    query = {}
    if org_id:
        if str(org_id) not in {str(o) for o in user_org_ids}:
            raise HTTPException(status_code=403, detail="Access denied")
        query["organization_id"] = org_id
    else:
        query["organization_id"] = {"$in": [str(o) for o in user_org_ids]}
    if search:
        query["$or"] = [
            {"full_name": {"$regex": search, "$options": "i"}},
            {"email": {"$regex": search, "$options": "i"}},
            {"role": {"$regex": search, "$options": "i"}},
            {"department": {"$regex": search, "$options": "i"}},
        ]

    employees = list(db.employees.find(query).limit(20))

    for emp in employees:
        emp["_id"] = str(emp["_id"])

    return {"employees": employees}

@router.get("/tasks")
async def get_employee_tasks(
    org_id: str,
    email: str | None = None,
    current_user = Depends(get_current_user),
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    # Non-owners may only view their own task list.
    if not await is_org_owner(db, org_id, current_user):
        own_email = getattr(current_user, "email", None)
        if not own_email or not email or email.lower().strip() != own_email.lower().strip():
            raise HTTPException(status_code=403, detail="Access denied")

    query = {"organization_id": org_id}
    # Looking at somebody else's list (the owner looking at an employee): never their "only for me" tasks.
    if not email or email.lower().strip() != (getattr(current_user, "email", "") or "").lower().strip():
        from ..core.personal import NOT_PERSONAL

        query.update(NOT_PERSONAL)
    if email:
        from ..core.identity import person_scope_query
        user_email = email.lower().strip()
        uid = getattr(current_user, "id", None) or getattr(current_user, "uid", None)
        scope = person_scope_query(uid, user_email).get("$or") or []
        query["$or"] = scope

    try:
        tasks = list(db.tasks.find(query).sort("due_date", 1).limit(20))

        for task in tasks:
            task["id"] = str(task.pop("_id"))

        pending_reviews = list(db.approval_requests.find(
            {"reviewer_email": email, "status": "pending"}
        ).limit(10))

        for review in pending_reviews:
            review["id"] = str(review.pop("_id"))

        team_updates = list(db.team_updates.find(
            {"organization_id": org_id}
        ).sort("created_at", -1).limit(10))

        for update in team_updates:
            update["id"] = str(update.pop("_id"))

        return {
            "tasks": tasks,
            "pending_reviews": pending_reviews,
            "team_updates": team_updates
        }
    except Exception:
        return {"tasks": [], "pending_reviews": [], "team_updates": []}

_SYSTEM_ROLES = {"owner", "employee", "co-owner", "admin", ""}


def _tidy_name_from_email(email: str) -> str:
    local = (email or "").split("@")[0]
    return " ".join(w.capitalize() for w in re.split(r"[._\-+]+", local) if w and not w.isdigit())


async def _guess_name_from_email(email: str) -> str:
    """Last resort for someone with no name saved anywhere: ask the AI what a person's name most likely is
    ("emp.asha" -> "Asha", "rahul.k" -> "Rahul K"). Only the part before the @ is sent. Falls back to a tidy guess."""
    tidy = _tidy_name_from_email(email)
    local = (email or "").split("@")[0]
    if not local:
        return ""
    try:
        from ..core.ai_client import get_ai_response

        raw = await get_ai_response(
            f"Email name part: {local}",
            system_prompt=(
                "You turn the part of a work email before the @ into the person's likely name, in Title Case. "
                "Drop prefixes or labels that are not a name (emp, staff, hr, sales, info, dev, test, numbers). "
                "Reply with only the name (1 to 3 words). If it is clearly not a person's name, reply with nothing."
            ),
            temperature=0,
            max_tokens=16,
        )
        guess = re.sub(r"[^A-Za-z .'\-]", "", (raw or "").strip().splitlines()[0] if (raw or "").strip() else "").strip()
        if guess and len(guess.split()) <= 3 and len(guess) <= 40:
            return " ".join(w[:1].upper() + w[1:] for w in guess.split())
    except Exception as exc:  # AI down or slow: the tidy guess is fine
        logger.info("Name guess skipped: %s", exc)
    return tidy


async def _resolve_display(db, email: str, employee: dict | None, org_member: dict | None, allow_guess: bool) -> dict:
    """Best real name and job title for one person. Name order: employee record, saved profile, org chart, then a guess."""
    local = (email or "").split("@")[0].lower()

    def real(n):
        n = (n or "").strip()
        return n if n and n.lower() != local else ""

    profile = db.users.find_one({"email": {"$regex": f"^{re.escape(email)}$", "$options": "i"}}, {"full_name": 1, "guessed_name": 1}) or {}
    name = real((employee or {}).get("full_name")) or real(profile.get("full_name")) or real((org_member or {}).get("full_name"))
    guessed = False
    if not name:
        name = profile.get("guessed_name") or ""
        guessed = bool(name)
        if not name and allow_guess:
            name = await _guess_name_from_email(email)
            guessed = bool(name)
            if name and profile:
                db.users.update_one({"_id": profile["_id"]}, {"$set": {"guessed_name": name}})
    title = ""
    for cand in ((employee or {}).get("role"), (org_member or {}).get("title"), (org_member or {}).get("role")):
        c = (cand or "").strip()
        if c and c.lower() not in _SYSTEM_ROLES:
            title = c if any(ch.isupper() for ch in c) else c.title()
            break
    return {"full_name": name, "name_is_guess": guessed, "title": title}


@router.get("/by-email/{email}")
async def find_employee_by_email(email: str, current_user = Depends(get_current_user)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    clean_email = email.lower().strip()

    # Anyone may look themselves up (an owner is often in neither list, which is not "access denied");
    # another person's record needs a shared organization.
    own_email = (getattr(current_user, "email", "") or "").lower().strip()
    if clean_email != own_email:
        from ..dependencies.scope import resolve_user_org_ids

        user_org_ids = {str(o).lower() for o in await resolve_user_org_ids(db, current_user)}
        emp_org_ids: set[str] = set()
        for org_id in db.employees.distinct("organization_id", {"email": clean_email}):
            emp_org_ids.add(str(org_id).lower())
        for org_id in db.org_chart_members.distinct("organization_id", {"email": clean_email}):
            emp_org_ids.add(str(org_id).lower())
        if not emp_org_ids & user_org_ids:
            raise HTTPException(status_code=403, detail="Access denied")

    employee = db.employees.find_one({"email": clean_email})
    org_member = db.org_chart_members.find_one({"email": clean_email})
    # Only the person themself triggers an AI name guess (and it is saved, so it runs once)
    shown = await _resolve_display(db, clean_email, employee, org_member, allow_guess=(clean_email == own_email))

    if employee:
        employee["_id"] = str(employee["_id"])
        employee.update(shown)
        return {"employee": employee}

    if org_member:
        return {"employee": {
            "email": org_member.get("email", ""),
            "department": org_member.get("department", ""),
            "role": org_member.get("role") or org_member.get("title") or "",
            **shown,
        }}

    # an owner is on neither list: still give back their name
    if clean_email == own_email and shown["full_name"]:
        return {"employee": None, "profile": shown}

    return {"employee": None}

@router.get("/by-domain/{domain}")
async def find_employee_by_domain(domain: str, current_user = Depends(get_current_user)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from ..dependencies.scope import resolve_user_org_ids

    user_org_ids = {str(o) for o in await resolve_user_org_ids(db, current_user)}
    if not user_org_ids:
        raise HTTPException(status_code=403, detail="Access denied")

    employees = list(db.employees.find({
        "email": {"$regex": f"@{domain}$"},
        "organization_id": {"$in": list(user_org_ids)},
    }))

    for emp in employees:
        emp["_id"] = str(emp["_id"])

    return {"employees": employees, "domain": domain}

@router.get("/{employee_id}")
async def get_employee(employee_id: str, current_user = Depends(get_current_user)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from bson import ObjectId
    employee = db.employees.find_one({"_id": ObjectId(employee_id)})

    if not employee:
        raise HTTPException(status_code=404, detail="Employee not found")

    if not await is_org_member(db, employee.get("organization_id"), current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    employee["_id"] = str(employee["_id"])
    return {"employee": employee}

@router.post("")
async def create_employee(request: EmployeeCreate, current_user = Depends(get_current_user)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    # Only owners can add employees to the org.
    if not await is_org_owner(db, request.organization_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    emp_doc = {
        "email": request.email,
        "full_name": request.full_name,
        "phone": request.phone,
        "role": request.role,
        "department": request.department,
        "manager_id": request.manager_id,
        "organization_id": request.organization_id,
        "created_at": datetime.utcnow(),
        "updated_at": datetime.utcnow()
    }

    result = db.employees.insert_one(emp_doc)
    emp_doc["_id"] = str(result.inserted_id)

    return {"employee": emp_doc}

@router.put("/{employee_id}")
async def update_employee(employee_id: str, request: EmployeeUpdate, current_user = Depends(get_current_user)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from bson import ObjectId
    employee = db.employees.find_one({"_id": ObjectId(employee_id)})
    if not employee:
        raise HTTPException(status_code=404, detail="Employee not found")

    # Only owners can edit employee records.
    if not await is_org_owner(db, employee.get("organization_id"), current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    update_data = {k: v for k, v in request.model_dump().items() if v is not None}
    update_data["updated_at"] = datetime.utcnow()

    db.employees.update_one(
        {"_id": ObjectId(employee_id)},
        {"$set": update_data}
    )

    employee = db.employees.find_one({"_id": ObjectId(employee_id)})
    employee["_id"] = str(employee["_id"])

    return {"employee": employee}

@router.delete("/{employee_id}")
async def delete_employee(employee_id: str, current_user = Depends(get_current_user)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from bson import ObjectId
    employee = db.employees.find_one({"_id": ObjectId(employee_id)})
    if not employee:
        raise HTTPException(status_code=404, detail="Employee not found")

    # Only owners can delete employee records.
    if not await is_org_owner(db, employee.get("organization_id"), current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    db.employees.delete_one({"_id": ObjectId(employee_id)})

    return {"success": True, "message": "Employee deleted"}


class EmployeePersonaRequest(BaseModel):
    email: str | None = None
    full_name: str | None = None
    organization_id: str | None = None
    department: str | None = None           # the main department (what the rest of the app reads)
    departments: list[str] | None = None    # everything the person works in, main one first
    role: str | None = None
    manager_id: str | None = None
    subordinate_ids: list[str] | None = None
    preferences: list[str] | None = None
    communication_style: str | None = None
    workflow_challenges: str | None = None
    tools_preferred: str | None = None
    avatar_style: str | None = None


def _resolve_manager_email(db, manager_id: str | None) -> str | None:
    """Resolve the reporting manager's email from org_chart_members or employees."""
    if not manager_id:
        return None
    try:
        if ObjectId.is_valid(manager_id):
            mgr = db.org_chart_members.find_one({"_id": ObjectId(manager_id)})
            if not mgr:
                mgr = db.employees.find_one({"_id": ObjectId(manager_id)})
            if mgr:
                return mgr.get("email")
        if "@" in manager_id:
            return manager_id
    except Exception:
        pass
    return None


def _sync_to_org_chart(db, request: EmployeePersonaRequest) -> None:
    """Keep org_chart_members in sync with the employee's onboarding data so the
    selected reporting manager shows up in the organization chart."""
    if not request.email or not request.organization_id:
        return
    try:
        manager_email = _resolve_manager_email(db, request.manager_id)
        if manager_email and manager_email.strip().lower() == request.email.strip().lower():
            manager_email = None            # nobody reports to themselves (it broke the org chart)
        now = datetime.utcnow()
        doc = {
            "organization_id": request.organization_id,
            "email": request.email,
            "role": (request.role or "employee").strip().lower(),
            "department": request.department or "",
            "manager_email": manager_email,
            "title": request.role or "",
            "updated_at": now,
        }
        if request.departments is not None:
            doc["departments"] = request.departments
        # The person's real name wins: what they typed at sign-up, then what the owner typed in the org chart. The
        # email prefix ("emp.asha") is only a last resort, and it never replaces a real name that is already saved.
        real_name = (request.full_name or "").strip()
        if not real_name:
            profile = db.users.find_one({"email": {"$regex": f"^{re.escape(request.email.strip())}$", "$options": "i"}}, {"full_name": 1})
            real_name = ((profile or {}).get("full_name") or "").strip()
        insert_only = {"created_at": now}
        if real_name:
            doc["full_name"] = real_name
        else:
            insert_only["full_name"] = request.email.split("@")[0]  # only when this person is new to the chart
        db.org_chart_members.update_one(
            {"organization_id": request.organization_id, "email": request.email},
            {"$set": doc, "$setOnInsert": insert_only},
            upsert=True,
        )
    except Exception as e:
        logger.warning("Failed to sync employee %s to org chart: %s", request.email, e)


async def _may_join_org(db, org_id: str, user) -> bool:
    """Already a member / listed by the owner, or a verified address on the company's domain."""
    if await is_org_member(db, org_id, user):
        return True
    email = (getattr(user, "email", "") or "").strip().lower()
    uid = getattr(user, "id", None) or getattr(user, "uid", None)
    org = (
        db.organizations.find_one({"_id": ObjectId(org_id)}, {"domain": 1, "domain_verified": 1, "owner_id": 1})
        if ObjectId.is_valid(str(org_id)) else None
    )
    domain = ((org or {}).get("domain") or "").strip().lower()
    # the company's domain only counts when the company proved it (someone who merely typed it in could otherwise pull
    # every real colleague into their company)
    if not (domain and email.endswith("@" + domain) and org_domain_verified(db, org)):
        return False
    profile = db.users.find_one({"uid": uid}, {"email_otp_verified": 1}) or {}
    return bool(profile.get("email_otp_verified"))


@router.post("/persona")
async def save_employee_persona(request: EmployeePersonaRequest, current_user = Depends(get_current_user)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    if not request.email:
        raise HTTPException(status_code=400, detail="Email is required")

    request.email = request.email.strip().lower()
    own_email = (getattr(current_user, "email", "") or "").strip().lower()
    is_self = bool(own_email) and request.email == own_email
    org_id = request.organization_id

    if request.departments is not None:
        # the list is clean (trimmed, no repeats, at most 5); the first one is the main department
        from ..core.dashboard_profiles import normalise_departments

        request.departments = normalise_departments(request.departments)
        if request.departments and not (request.department or "").strip():
            request.department = request.departments[0]

    if org_id:
        if not await is_org_owner(db, org_id, current_user):
            # Non-owners may only save their own persona, and only into an organization they
            # belong to or are entitled to join. Saving a persona also adds the person to the
            # org chart, which is what grants access - so this is the "join" gate.
            if not is_self:
                raise HTTPException(status_code=403, detail="Access denied")
            if not await _may_join_org(db, org_id, current_user):
                raise HTTPException(
                    status_code=403,
                    detail="You are not listed in this organization. Ask the owner to add you.",
                )
        # Never overwrite a record that belongs to a different organization.
        other = db.employees.find_one({"email": request.email}, {"organization_id": 1})
        if other and other.get("organization_id") and str(other["organization_id"]) != str(org_id) and not is_self:
            raise HTTPException(status_code=403, detail="Access denied")
    elif not is_self:
        raise HTTPException(status_code=403, detail="Access denied")

    existing = db.employees.find_one({"email": request.email})

    # The onboarding form does not send a name. Use the one saved at sign-up or on the org chart so the employee
    # record is not left nameless (a guess from the e-mail is never stored as if it were real).
    if not (request.full_name or "").strip():
        from ..core.identity import real_name_for, tidy_name_from_email

        found = real_name_for(db, request.email)
        if found and found != tidy_name_from_email(request.email):
            request.full_name = found

    if existing:
        update_doc = {
            "department": request.department,
            **({"departments": request.departments} if request.departments is not None else {}),
            "role": request.role,
            "manager_id": request.manager_id,
            "subordinate_ids": request.subordinate_ids,
            "persona": {
                "communication_style": request.communication_style,
                "workflow_challenges": request.workflow_challenges,
                "tools_preferred": request.tools_preferred,
                "preferences": request.preferences,
                "updated_at": datetime.utcnow(),
            },
            "onboarding_completed": True,
            "updated_at": datetime.utcnow(),
        }
        if request.full_name:
            update_doc["full_name"] = request.full_name
        if request.avatar_style:
            update_doc["avatar_style"] = request.avatar_style
        db.employees.update_one(
            {"email": request.email},
            {"$set": update_doc}
        )
        existing["_id"] = str(existing["_id"])
        _sync_to_org_chart(db, request)
        return {"employee": existing, "message": "Persona updated"}
    else:
        emp_doc = {
            "email": request.email,
            "full_name": request.full_name,
            "organization_id": request.organization_id,
            "department": request.department,
            **({"departments": request.departments} if request.departments is not None else {}),
            "role": request.role,
            "manager_id": request.manager_id,
            "subordinate_ids": request.subordinate_ids or [],
            "persona": {
                "communication_style": request.communication_style,
                "workflow_challenges": request.workflow_challenges,
                "tools_preferred": request.tools_preferred,
                "preferences": request.preferences,
            },
            "onboarding_completed": True,
            "created_at": datetime.utcnow(),
            "updated_at": datetime.utcnow(),
        }
        if request.avatar_style:
            emp_doc["avatar_style"] = request.avatar_style

        result = db.employees.insert_one(emp_doc)
        emp_doc["_id"] = str(result.inserted_id)

        _sync_to_org_chart(db, request)

        return {"employee": emp_doc, "message": "Persona saved"}


AVATAR_DIR = "uploads/avatars"
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
MAX_AVATAR_SIZE = 2 * 1024 * 1024  # 2MB


@router.post("/avatar")
async def upload_avatar(
    email: str = Form(...),
    file: UploadFile = File(...),
    current_user = Depends(get_current_user),
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    clean_email = email.lower().strip()
    own_email = getattr(current_user, "email", None)

    # Anyone may set their own avatar; owners/admins may set any avatar in their org.
    is_self = bool(own_email and clean_email == own_email.lower().strip())
    target_org = db.employees.find_one({"email": clean_email}, {"organization_id": 1})
    is_admin = bool(target_org and await is_org_owner(db, target_org.get("organization_id"), current_user))
    if not (is_self or is_admin):
        raise HTTPException(status_code=403, detail="Access denied")

    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"Invalid file type. Allowed: {', '.join(ALLOWED_EXTENSIONS)}")

    contents = await file.read()
    if len(contents) > MAX_AVATAR_SIZE:
        raise HTTPException(status_code=400, detail="File too large. Max 2MB")

    os.makedirs(AVATAR_DIR, exist_ok=True)

    for old_ext in ALLOWED_EXTENSIONS:
        old_path = os.path.join(AVATAR_DIR, f"{clean_email}{old_ext}")
        if os.path.exists(old_path):
            os.remove(old_path)

    file_path = os.path.join(AVATAR_DIR, f"{clean_email}{ext}").replace("\\", "/")

    with open(file_path, "wb") as f:
        f.write(contents)

    avatar_url = f"/employees/avatar/{clean_email}"

    db.employees.update_one(
        {"email": clean_email},
        {"$set": {"avatar_url": avatar_url, "avatar_path": file_path, "updated_at": datetime.utcnow()}},
        upsert=False,
    )
    db.org_chart_members.update_one(
        {"email": clean_email},
        {"$set": {"avatar_url": avatar_url, "updated_at": datetime.utcnow()}},
        upsert=False,
    )

    return {"avatar_url": avatar_url}


# HEAD too: the UI probes for an avatar with HEAD before showing it, and a GET-only route made
# that probe fail with 405, so uploaded avatars never appeared.
@router.api_route("/avatar/{email}", methods=["GET", "HEAD"])
async def get_avatar(email: str):
    clean_email = email.lower().strip()

    for ext in ALLOWED_EXTENSIONS:
        file_path = os.path.join(AVATAR_DIR, f"{clean_email}{ext}").replace("\\", "/")
        if os.path.exists(file_path):
            media_type = {
                ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".png": "image/png", ".gif": "image/gif",
                ".webp": "image/webp",
            }.get(ext, "application/octet-stream")
            return FileResponse(file_path, media_type=media_type, headers={"Cache-Control": "no-cache, private"})

    raise HTTPException(status_code=404, detail="Avatar not found")
