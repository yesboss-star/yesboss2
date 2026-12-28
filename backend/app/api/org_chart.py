import asyncio
import csv
import io
import logging
import re
from datetime import datetime

from bson import ObjectId
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from ..core import crm_connections
from ..core.database import get_database
from ..core.config import settings
from ..core.email_service import is_email_configured, send_org_invite_email
from ..core.firebase_admin import set_custom_user_claims
from ..dependencies.auth import get_current_user
from ..dependencies.scope import user_email, user_id

router = APIRouter()
logger = logging.getLogger("yesboss.org_chart")

def get_user_org_id(user) -> str | None:
    if hasattr(user, 'user_metadata') and user.user_metadata:
        return user.user_metadata.get("organization_id")
    return None

# ---------------------------------------------------------------------------------------------------------------------
# Who is an owner. The primary owner and every co-owner can open the owner view. Only owners may change the org chart.
# The primary owner can make anyone a co-owner; a co-owner can make more co-owners. Taking owner access away again,
# or removing an owner, is the primary owner's call, and nobody can touch the primary owner.
# ---------------------------------------------------------------------------------------------------------------------
def _lower(value) -> str:
    return str(value or "").strip().lower()


def _owner_refs(org: dict) -> tuple[set[str], set[str]]:
    """(primary refs, co-owner refs) of a company, lower-cased. A ref is a uid or an email address."""
    primary = {_lower(org.get("owner_id"))} - {""}
    co = {_lower(x) for x in (org.get("co_owners") or [])} - {""}
    return primary, co


def _account_of(db, email: str) -> dict | None:
    """The sign-up account (users record) behind an org chart email, or None if they have not signed up yet."""
    email = _lower(email)
    if not email:
        return None
    return db.users.find_one({"email": {"$regex": f"^{re.escape(email)}$", "$options": "i"}, "uid": {"$exists": True}})


def _owner_kind(org: dict, email: str, uid: str | None) -> str | None:
    primary, co = _owner_refs(org)
    refs = {_lower(email), _lower(uid)} - {""}
    if refs & primary:
        return "primary"
    if refs & co:
        return "co"
    return None


def _is_primary_owner(org: dict, user) -> bool:
    return _owner_kind(org, user_email(user) or "", user_id(user)) == "primary"


def _audit(db, action: str, actor, org_id: str, detail: str) -> None:
    """Who changed the org chart, and what they did. Read it back from the audit_log collection."""
    who = user_email(actor) or user_id(actor) or "unknown"
    logger.info("org chart %s by %s in %s: %s", action, who, org_id, detail)
    try:
        db.audit_log.insert_one({
            "action": f"org_chart.{action}", "uid": user_id(actor), "actor_email": user_email(actor),
            "organization_id": org_id, "detail": detail, "timestamp": datetime.utcnow().isoformat(),
        })
    except Exception as e:  # the change itself must not fail because the log could not be written
        logger.warning("org chart audit write failed: %s", e)


def _set_role(db, account: dict, role: str) -> None:
    """The role lives in two places (the profile and the sign-in claim). Both move or neither does."""
    uid = account["uid"]
    before = {"role": account.get("role"), "updated_at": account.get("updated_at")}
    db.users.update_one({"uid": uid}, {"$set": {"role": role, "updated_at": datetime.utcnow().isoformat()}})
    try:
        set_custom_user_claims(uid, {"role": role})
    except Exception as e:
        db.users.update_one({"uid": uid}, {"$set": before})
        logger.warning("Could not set the %s role claim for %s: %s", role, uid, e)
        raise HTTPException(status_code=500, detail="Could not change that person's role. Nothing was changed.")


def _member_row(db, member_id: str) -> dict | None:
    """The org chart person behind an id. An owner with an account but no chart row is shown on the chart under the id
    "owner:<uid>"; that one has no row of its own, so it is built from the account (and marked virtual)."""
    if str(member_id).startswith("owner:"):
        uid = str(member_id).split(":", 1)[1]
        user = db.users.find_one({"uid": uid}, {"email": 1, "full_name": 1})
        org = db.organizations.find_one({"$or": [{"owner_id": uid}, {"co_owners": uid}]}, {"_id": 1})
        if not user or not org:
            return None
        return {"_id": member_id, "organization_id": str(org["_id"]), "email": user.get("email") or "",
                "full_name": user.get("full_name") or "", "virtual": True}
    if not ObjectId.is_valid(str(member_id)):
        return None
    return db.org_chart_members.find_one({"_id": ObjectId(member_id)})


def _drop_owner_refs(co_owners: list, uid: str, email: str) -> list:
    gone = {_lower(uid), _lower(email)} - {""}
    return [c for c in co_owners if _lower(c) not in gone]


class OrgMemberCreate(BaseModel):
    email: str
    full_name: str
    role: str
    department: str
    manager_email: str | None = None
    title: str | None = None
    timezone: str = "Asia/Kolkata"
    working_hours_start: str = "09:00"
    working_hours_end: str = "18:00"
    send_invite: bool = False  # also email them an invite to join YesBoss

class OrgMemberUpdate(BaseModel):
    full_name: str | None = None
    email: str | None = None
    role: str | None = None
    department: str | None = None
    manager_email: str | None = None
    title: str | None = None
    timezone: str | None = None
    working_hours_start: str | None = None
    working_hours_end: str | None = None

class BulkUploadResponse(BaseModel):
    inserted: int
    errors: list[str]

COLUMN_ALIASES = {
    "email": ["email", "email id", "email_id", "e-mail", "mail", "email address", "email_address"],
    "full_name": ["full_name", "full name", "name", "employee name", "fullname", "employee_name"],
    "role": ["role", "designation", "job title", "position", "job_title"],
    "department": ["department", "dept", "team", "business unit", "business_unit", "function"],
    "manager_email": ["manager_email", "manager email", "reports to", "reporting to", "manager", "manager_mail", "supervisor", "reporting_to"],
    "title": ["title", "sub department", "sub_department", "subdept", "team name", "team_name", "subdept"],
}

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_EMPTY_CELLS = {"", "nan", "nat", "none", "null", "n/a"}


def _cell(value) -> str:
    """A spreadsheet cell as clean text. Blank Excel cells arrive as NaN and used to be stored as
    the literal strings 'nan' (emails, roles, managers)."""
    text = "" if value is None else str(value).strip()
    return "" if text.lower() in _EMPTY_CELLS else text


def normalize_columns(row: dict) -> dict:
    """Map varied column names to standard field names."""
    row_lower = {str(k).strip().lower(): _cell(v) for k, v in row.items()}
    normalized = {}
    for standard, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in row_lower:
                normalized[standard] = row_lower[alias]
                break
    # Combine first name + last name if no full_name found
    if "full_name" not in normalized or not normalized["full_name"]:
        first = row_lower.get("first name", row_lower.get("first_name", ""))
        last = row_lower.get("last name", row_lower.get("last_name", ""))
        if first or last:
            normalized["full_name"] = f"{first} {last}".strip()
    return normalized

class InvitePerson(BaseModel):
    email: str
    name: str | None = None

class InviteRequest(BaseModel):
    people: list[InvitePerson]
    message: str | None = None

MAX_INVITES_PER_REQUEST = 20


def _org_and_inviter(db, org_id: str, user) -> tuple[str, str]:
    """(company name, the inviting owner's name) for the invite mail."""
    org_name = ""
    try:
        org = db.organizations.find_one({"_id": ObjectId(org_id)}, {"name": 1})
        org_name = (org or {}).get("name", "") or ""
    except Exception:
        pass
    uid, email = user_id(user), user_email(user)
    profile = db.users.find_one({"uid": uid}, {"full_name": 1}) if uid else None
    inviter = (profile or {}).get("full_name") or (email or "").split("@")[0] or "Your colleague"
    return org_name or "your team", inviter


def _has_account(db, email: str) -> bool:
    return db.users.find_one({"email": {"$regex": f"^{re.escape(email)}$", "$options": "i"}}, {"_id": 1}) is not None


def _send_invites_sync(items: list[tuple[str, str]], org_name: str, inviter: str, note: str) -> list[dict]:
    """Send one mail per person (blocking SMTP, so call it from a thread)."""
    link = f"{settings.FRONTEND_URL.rstrip('/')}/signup"
    out = []
    for email, name in items:
        ok = send_org_invite_email(email, org_name, inviter, name, note, link)
        out.append({"email": email, "status": "sent" if ok else "failed"})
    return out


def _queue_invites(db, org_id: str, user, people: list[tuple[str, str]], note: str = "") -> int:
    """Send invites in the background so the owner's click is not slowed down. People who already have an
    account, and the owner themself, are skipped. Returns how many mails were queued."""
    if not people or not is_email_configured():
        return 0
    me = (user_email(user) or "").lower()
    todo = [(e, n) for e, n in people if e and e != me and not _has_account(db, e)][:50]
    if not todo:
        return 0
    org_name, inviter = _org_and_inviter(db, org_id, user)
    asyncio.create_task(asyncio.to_thread(_send_invites_sync, todo, org_name, inviter, note))
    return len(todo)


@router.post("/upload")
async def upload_org_chart(
    file: UploadFile = File(...),
    organization_id: str | None = Form(None),
    send_invites: bool = Form(False),
    current_user = Depends(get_current_user)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from ..dependencies.scope import is_org_owner

    org_id = organization_id or get_user_org_id(current_user)
    if not org_id:
        raise HTTPException(status_code=400, detail="Organization ID required")

    if not await is_org_owner(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    filename = (file.filename or "").strip().lower()
    if not filename.endswith((".csv", ".xlsx", ".xls")):
        raise HTTPException(status_code=400, detail="Unsupported file format. Use CSV or Excel files.")

    content = await file.read()
    errors: list[str] = []
    inserted = 0
    uploaded_people: list[tuple[str, str]] = []

    try:
        if filename.endswith(".csv"):
            reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")))
            rows = [(reader.line_num, row) for row in reader]
        else:
            import pandas as pd

            # dtype=str + keep_default_na=False: blank cells stay "" instead of becoming NaN.
            df = pd.read_excel(io.BytesIO(content), dtype=str, keep_default_na=False)
            rows = [(idx + 2, row) for idx, row in df.iterrows()]

        seen: set[str] = set()
        now = datetime.utcnow()
        for line_no, row in rows:
            data = normalize_columns(row)
            email = _cell(data.get("email")).lower()
            if not email:
                errors.append(f"Row {line_no}: email is required")
                continue
            if not EMAIL_RE.match(email):
                errors.append(f"Row {line_no}: '{email}' is not a valid email")
                continue
            if email in seen:
                continue  # a repeated address in the same sheet: first row wins
            seen.add(email)
            doc = {
                "organization_id": org_id,
                "email": email,
                "full_name": _cell(data.get("full_name")) or email.split("@")[0],
                "role": _cell(data.get("role")).lower() or "employee",
                "department": _cell(data.get("department")),
                "manager_email": _cell(data.get("manager_email")).lower() or None,
                "title": _cell(data.get("title")),
                "updated_at": now,
            }
            # Upsert: re-uploading the same sheet updates people instead of duplicating them.
            db.org_chart_members.update_one(
                {"organization_id": org_id, "email": email},
                {"$set": doc, "$setOnInsert": {"created_at": now}},
                upsert=True,
            )
            inserted += 1
            uploaded_people.append((email, doc["full_name"]))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Org chart upload error: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to process file: {str(e)}")

    _audit(db, "upload", current_user, org_id, f"sheet {filename}: {inserted} people added or updated")
    invites_queued = _queue_invites(db, org_id, current_user, uploaded_people) if send_invites else 0
    return {"inserted": inserted, "errors": errors, "total": inserted + len(errors), "invites_queued": invites_queued}

@router.post("/members")
async def add_org_member(
    member: OrgMemberCreate,
    organization_id: str | None = None,
    current_user = Depends(get_current_user)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from ..dependencies.scope import is_org_owner

    org_id = organization_id or get_user_org_id(current_user)
    if not org_id:
        raise HTTPException(status_code=400, detail="Organization ID required")

    if not await is_org_owner(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    doc = {
        "organization_id": org_id,
        "email": member.email.strip().lower(),
        "full_name": member.full_name,
        "role": member.role,
        "department": member.department,
        "manager_email": (member.manager_email or "").strip().lower() or None,
        "title": member.title,
        "timezone": member.timezone or "Asia/Kolkata",
        "working_hours_start": member.working_hours_start or "09:00",
        "working_hours_end": member.working_hours_end or "18:00",
        "created_at": datetime.utcnow(),
        "updated_at": datetime.utcnow(),
    }

    result = db.org_chart_members.insert_one(doc)
    doc["_id"] = str(result.inserted_id)
    _audit(db, "add_member", current_user, org_id, f"added {doc['email']}")
    invites_queued = _queue_invites(db, org_id, current_user, [(doc["email"], doc["full_name"])]) if member.send_invite else 0
    return {"member": doc, "invites_queued": invites_queued}


@router.post("/invite")
async def invite_people(
    body: InviteRequest,
    organization_id: str | None = None,
    current_user = Depends(get_current_user),
):
    """The owner types a few email addresses (for example in Let's Talk): add each person to the org chart and
    email them an invite to sign up. Returns what happened to each address so the page can say so."""
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from ..dependencies.scope import is_org_owner

    org_id = organization_id or get_user_org_id(current_user)
    if not org_id:
        raise HTTPException(status_code=400, detail="Organization ID required")
    if not await is_org_owner(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    me = (user_email(current_user) or "").lower()
    seen: set[str] = set()
    results: list[dict] = []
    to_send: list[tuple[str, str]] = []
    now = datetime.utcnow()
    for person in body.people[:MAX_INVITES_PER_REQUEST]:
        email = (person.email or "").strip().lower()
        name = (person.name or "").strip()
        if not email or email in seen:
            continue
        seen.add(email)
        if not EMAIL_RE.match(email):
            results.append({"email": email, "status": "invalid"})
            continue
        if email == me:
            results.append({"email": email, "status": "is_you"})
            continue
        # Adding them to the org chart lets the owner assign them tasks right away, and lets them sign up even
        # while the beta is invite-only. A person who is already on the chart is never overwritten.
        db.org_chart_members.update_one(
            {"organization_id": org_id, "email": email},
            {"$setOnInsert": {
                "organization_id": org_id, "email": email, "full_name": name or email.split("@")[0],
                "role": "employee", "department": "", "manager_email": None, "title": "",
                "timezone": "Asia/Kolkata", "working_hours_start": "09:00", "working_hours_end": "18:00",
                "created_at": now, "updated_at": now,
            }},
            upsert=True,
        )
        if _has_account(db, email):
            results.append({"email": email, "status": "already_has_account"})
        else:
            to_send.append((email, name))

    if not to_send:
        return {"results": results, "email_configured": is_email_configured()}
    if not is_email_configured():
        results += [{"email": e, "status": "not_configured"} for e, _ in to_send]
        return {"results": results, "email_configured": False}

    org_name, inviter = _org_and_inviter(db, org_id, current_user)
    note = (body.message or "").strip()[:500]
    results += await asyncio.to_thread(_send_invites_sync, to_send, org_name, inviter, note)
    return {"results": results, "email_configured": True}

@router.get("/tree")
async def get_org_tree(organization_id: str | None = None, current_user = Depends(get_current_user)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from ..dependencies.scope import is_org_member

    org_id = organization_id or get_user_org_id(current_user)
    if not org_id:
        raise HTTPException(status_code=400, detail="Organization ID required")

    if not await is_org_member(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    members = list(db.org_chart_members.find({"organization_id": org_id}))
    for m in members:
        m["_id"] = str(m["_id"])

    # Who is an owner, and who has an account. The screen shows an "Owner" tag and decides which buttons to offer.
    org = db.organizations.find_one({"_id": ObjectId(org_id)}) if ObjectId.is_valid(str(org_id)) else None
    org = org or {}
    emails = [_lower(m.get("email")) for m in members if m.get("email")]
    accounts: dict[str, dict] = {}
    if emails:
        for u in db.users.find({"uid": {"$exists": True}, "$or": [{"email": {"$in": emails}}, {"organization_id": str(org_id)}]}, {"uid": 1, "email": 1}):
            accounts[_lower(u.get("email"))] = u
    me = user_email(current_user) or ""
    viewer_kind = _owner_kind(org, me, user_id(current_user))

    member_map = {}
    name_map = {}
    for m in members:
        email = m["email"].strip().lower()
        account = accounts.get(email)
        member_map[email] = {
            "owner": _owner_kind(org, email, (account or {}).get("uid")),
            "has_account": bool(account),
            "id": m["_id"],
            "email": m["email"],
            "full_name": m["full_name"],
            "role": m["role"],
            "department": m["department"],
            "title": m.get("title", ""),
            "manager_email": m.get("manager_email"),
            "children": []
        }
        name_key = m["full_name"].strip().lower()
        if name_key not in name_map:
            name_map[name_key] = email

    # An owner with an account but no row on the chart still belongs on it (otherwise the owner you are looking for is missing).
    for ref in [org.get("owner_id"), *(org.get("co_owners") or [])]:
        if not ref:
            continue
        who = db.users.find_one({"$or": [{"uid": ref}, {"email": _lower(ref)}]}, {"uid": 1, "email": 1, "full_name": 1})
        key = _lower((who or {}).get("email"))
        if not who or not key or key in member_map:
            continue
        member_map[key] = {
            "owner": _owner_kind(org, key, who.get("uid")),
            "has_account": True,
            "virtual": True,
            "id": f"owner:{who['uid']}",
            "email": who["email"],
            "full_name": (who.get("full_name") or "").strip() or who["email"].split("@")[0],
            "role": "owner",
            "department": "",
            "title": "",
            "manager_email": None,
            "children": [],
        }

    def find_manager(m_data: dict) -> str | None:
        """The key of this person's manager on the chart, or None when they have none (or it is not on the chart)."""
        mgr_raw = m_data["manager_email"]
        if not mgr_raw:
            return None
        mgr_clean = mgr_raw.strip().lower()
        if mgr_clean in member_map:
            return mgr_clean
        # Try matching by full_name
        for name_key, email_key in name_map.items():
            if mgr_clean in name_key or name_key in mgr_clean:
                return email_key
        # Try matching by extracting name before org suffix
        mgr_name_part = mgr_clean.split(" vsllp")[0].split(" -")[0].strip()
        if mgr_name_part != mgr_clean:
            for name_key, email_key in name_map.items():
                if mgr_name_part in name_key or name_key in mgr_name_part:
                    return email_key
        return None

    parents = {email: find_manager(data) for email, data in member_map.items()}
    for email, boss in list(parents.items()):
        if boss == email:
            parents[email] = None                     # "reports to themselves" is no manager: they sit at the top
        elif boss and member_map[email]["owner"] and member_map[boss]["owner"]:
            parents[email] = None                     # owners sit side by side at the top; they do not report to each other
    for email in parents:
        seen, cur = {email}, parents[email]
        while cur is not None:
            if cur in seen:                           # A reports to B who reports to A: break the loop here
                parents[email] = None
                break
            seen.add(cur)
            cur = parents.get(cur)

    # Someone with no manager (or one who is no longer on the chart) is shown under the primary owner, so nobody floats
    # loose at the top. Their own record is not changed, and they move back by themselves once a manager is set.
    primary_key = next((e for e, d in member_map.items() if d["owner"] == "primary"), None)
    if primary_key:
        for email in parents:
            if parents[email] is None and email != primary_key and not member_map[email]["owner"]:
                parents[email] = primary_key
                member_map[email]["unplaced"] = True

    roots = []
    for email, m_data in member_map.items():
        boss = parents[email]
        if boss:
            member_map[boss]["children"].append(m_data)
        else:
            roots.append(m_data)

    def sort_tree(nodes):
        nodes.sort(key=lambda n: n["full_name"])
        for n in nodes:
            sort_tree(n["children"])

    sort_tree(roots)

    return {
        "tree": roots,
        "members": list(member_map.values()),
        "total": len(member_map),
        # what this viewer may do: any owner can add, remove and make owners; only the primary owner can take owner access away
        "viewer": {"is_owner": viewer_kind is not None, "is_primary": viewer_kind == "primary"},
    }

@router.get("/members/search")
async def search_org_members(
    q: str = "",
    organization_id: str | None = None,
    current_user = Depends(get_current_user)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from ..dependencies.scope import is_joining_member, is_org_member

    org_id = organization_id or get_user_org_id(current_user)
    if not org_id:
        raise HTTPException(status_code=400, detail="Organization ID required")

    # a new employee picking their manager is not on the org chart yet, but is joining this company
    if not (await is_org_member(db, org_id, current_user) or await is_joining_member(db, org_id, current_user)):
        raise HTTPException(status_code=403, detail="Access denied")

    if not q:
        return {"members": []}

    import re
    regex = re.compile(re.escape(q), re.IGNORECASE)
    members = list(
        db.org_chart_members.find({
            "organization_id": org_id,
            "$or": [
                {"full_name": {"$regex": regex}},
                {"email": {"$regex": regex}},
            ]
        }).sort("full_name", 1).limit(20)
    )
    for m in members:
        m["_id"] = str(m["_id"])
    return {"members": members}

@router.get("/members")
async def list_org_members(organization_id: str | None = None, current_user = Depends(get_current_user)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from ..dependencies.scope import is_org_member

    org_id = organization_id or get_user_org_id(current_user)
    if not org_id:
        return {"members": [], "total": 0}

    if not await is_org_member(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    members = list(db.org_chart_members.find({"organization_id": org_id}).sort("full_name", 1))
    for m in members:
        m["_id"] = str(m["_id"])
    return {"members": members, "total": len(members)}

# Where a person's email is used as THEIR identity. Fixing a wrong email on the org chart must move all of these,
# or the person's tasks and notifications stay behind on an address that is not theirs.
_EMAIL_REFERENCES: list[tuple[str, str, list[str]]] = [
    ("tasks", "organization_id", ["assignee_email", "assignee_id"]),
    ("goals", "organization_id", ["assignee_email", "assignee_id"]),
    ("meetings", "organization_id", ["attendees", "participants", "created_by"]),
    ("notifications", "organization_id", ["user_id"]),
    ("task_followups", "org_id", ["assignee_email"]),
    ("commitments", "org_id", ["owner_email"]),
    ("org_chart_members", "organization_id", ["manager_email"]),
]


def _swap_email(value, old_lower: str, new: str):
    def one(item):
        return new if isinstance(item, str) and item.strip().lower() == old_lower else item

    if isinstance(value, list):
        out: list = []
        for item in map(one, value):
            if item not in out:
                out.append(item)
        return out
    return one(value)


def cascade_member_email(db, org_id: str, old: str, new: str) -> dict[str, int]:
    """Move every use of `old` to `new` inside one organization. Returns how many records changed per collection."""
    old_lower = old.strip().lower()
    pattern = {"$regex": f"^{re.escape(old_lower)}$", "$options": "i"}
    changed: dict[str, int] = {}
    for collection, org_field, fields in _EMAIL_REFERENCES:
        count = 0
        for doc in db[collection].find({org_field: org_id, "$or": [{f: pattern} for f in fields]}):
            patch = {}
            for field in fields:
                if field in doc:
                    swapped = _swap_email(doc[field], old_lower, new)
                    if swapped != doc[field]:
                        patch[field] = swapped
            if patch:
                db[collection].update_one({"_id": doc["_id"]}, {"$set": patch})
                count += 1
        if count:
            changed[collection] = count
    return changed


@router.put("/members/{member_id}")
async def update_org_member(
    member_id: str,
    update: OrgMemberUpdate,
    current_user = Depends(get_current_user)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from ..dependencies.scope import is_org_owner

    member = _member_row(db, member_id)
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")
    if not await is_org_owner(db, member.get("organization_id"), current_user):
        raise HTTPException(status_code=403, detail="Access denied")
    if member.get("virtual"):
        raise HTTPException(status_code=400, detail="This owner is not on the org chart list, so there is nothing to edit here.")

    update_data = {k: v for k, v in update.model_dump().items() if v is not None}
    update_data["updated_at"] = datetime.utcnow()

    org_id = member.get("organization_id")
    old_email = (member.get("email") or "").strip()
    new_email = ""
    if "email" in update_data:
        new_email = str(update_data.pop("email")).strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", new_email):
            raise HTTPException(status_code=422, detail="That is not a valid email address")
        if new_email == old_email.lower():
            new_email = ""  # unchanged
        else:
            taken = db.org_chart_members.find_one({
                "organization_id": org_id,
                "_id": {"$ne": ObjectId(member_id)},
                "email": {"$regex": f"^{re.escape(new_email)}$", "$options": "i"},
            })
            if taken:
                raise HTTPException(status_code=409, detail="Someone else on the org chart already has that email")
            update_data["email"] = new_email

    boss = str(update_data.get("manager_email") or "").strip().lower()
    if boss and boss in {old_email.lower(), new_email.lower()}:
        raise HTTPException(status_code=422, detail="A person cannot report to themselves")

    db.org_chart_members.update_one(
        {"_id": ObjectId(member_id)},
        {"$set": update_data}
    )

    _audit(db, "update_member", current_user, org_id, f"edited {old_email}: {', '.join(sorted(k for k in update_data if k != 'updated_at')) or 'nothing'}")
    moved: dict[str, int] = {}
    if new_email and old_email:
        moved = cascade_member_email(db, org_id, old_email, new_email)

    member = db.org_chart_members.find_one({"_id": ObjectId(member_id)})
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")
    member["_id"] = str(member["_id"])
    out: dict = {"member": member}
    if new_email:
        out["email_changed"] = {"from": old_email, "to": new_email, "moved": moved}
    return out

@router.delete("/members/{member_id}")
async def delete_org_member(member_id: str, current_user = Depends(get_current_user)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from ..dependencies.scope import is_org_owner

    member = _member_row(db, member_id)
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")
    org_id = member.get("organization_id")
    if not await is_org_owner(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    org = db.organizations.find_one({"_id": ObjectId(org_id)}) or {}
    email = member.get("email") or ""
    account = _account_of(db, email)
    kind = _owner_kind(org, email, (account or {}).get("uid"))
    if member.get("virtual"):
        raise HTTPException(status_code=400, detail="This owner is not on the org chart list. Use Make employee to take their owner access away.")
    if kind == "primary":
        raise HTTPException(status_code=400, detail="The primary owner cannot be removed.")
    if kind == "co" and not _is_primary_owner(org, current_user):
        raise HTTPException(status_code=403, detail="Only the primary owner can remove another owner.")

    db.org_chart_members.delete_one({"_id": ObjectId(member_id)})

    # Removing someone also ends their access to the company (unless they are still listed on the chart another time).
    # Their tasks and goals stay where they are. An owner is taken off the owner list and goes back to employee.
    still_listed = db.org_chart_members.find_one({"organization_id": org_id, "email": {"$regex": f"^{re.escape(_lower(email))}$", "$options": "i"}})
    if account and not still_listed:
        if kind == "co":
            db.organizations.update_one(
                {"_id": ObjectId(org_id)},
                {"$set": {"co_owners": _drop_owner_refs(org.get("co_owners") or [], account["uid"], email), "updated_at": datetime.utcnow()}},
            )
            _set_role(db, account, "employee")
        if str(account.get("organization_id") or "") == str(org_id):
            db.users.update_one({"uid": account["uid"]}, {"$set": {"organization_id": None, "updated_at": datetime.utcnow().isoformat()}})
    if not still_listed and email:
        await crm_connections.forget(db, org_id, user_id=(account or {}).get("uid") or "", email=email)
    _audit(db, "remove_member", current_user, org_id, f"removed {_lower(email)}" + (" (was an owner)" if kind == "co" else ""))
    return {"success": True}


@router.post("/members/{member_id}/make-owner")
async def make_member_owner(member_id: str, current_user = Depends(get_current_user)):
    """The primary owner or any co-owner can make someone else a co-owner. They get the owner view."""
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from ..dependencies.scope import is_org_owner

    member = _member_row(db, member_id)
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")
    org_id = member.get("organization_id")
    if not await is_org_owner(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    org = db.organizations.find_one({"_id": ObjectId(org_id)})
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")
    email = member.get("email") or ""
    account = _account_of(db, email)
    if not account:
        raise HTTPException(status_code=409, detail="This person has not signed up yet. They need an account first.")
    if account.get("organization_id") and str(account["organization_id"]) != str(org_id):
        raise HTTPException(status_code=409, detail="This person belongs to another company.")
    if _owner_kind(org, email, account["uid"]):
        return {"success": True, "owner": _owner_kind(org, email, account["uid"]), "changed": False}

    co_owners = list(org.get("co_owners") or [])
    co_owners.append(account["uid"])
    db.organizations.update_one({"_id": ObjectId(org_id)}, {"$set": {"co_owners": co_owners, "updated_at": datetime.utcnow()}})
    try:
        _set_role(db, account, "owner")
    except HTTPException:
        db.organizations.update_one({"_id": ObjectId(org_id)}, {"$set": {"co_owners": org.get("co_owners") or []}})
        raise
    if not account.get("organization_id"):
        db.users.update_one({"uid": account["uid"]}, {"$set": {"organization_id": org_id}})
    _audit(db, "make_owner", current_user, org_id, f"made {_lower(email)} a co-owner")
    return {"success": True, "owner": "co", "changed": True}


@router.post("/members/{member_id}/make-employee")
async def make_member_employee(member_id: str, current_user = Depends(get_current_user)):
    """Only the primary owner can take owner access away from a co-owner. The primary owner can never be changed."""
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    member = _member_row(db, member_id)
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")
    org_id = member.get("organization_id")
    org = db.organizations.find_one({"_id": ObjectId(org_id)})
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")
    if not _is_primary_owner(org, current_user):
        raise HTTPException(status_code=403, detail="Only the primary owner can take owner access away.")

    email = member.get("email") or ""
    account = _account_of(db, email)
    kind = _owner_kind(org, email, (account or {}).get("uid"))
    if kind == "primary":
        raise HTTPException(status_code=400, detail="The primary owner cannot be changed.")
    if kind != "co" or not account:
        return {"success": True, "owner": None, "changed": False}

    co_before = list(org.get("co_owners") or [])
    db.organizations.update_one(
        {"_id": ObjectId(org_id)},
        {"$set": {"co_owners": _drop_owner_refs(co_before, account["uid"], email), "updated_at": datetime.utcnow()}},
    )
    try:
        _set_role(db, account, "employee")
    except HTTPException:
        db.organizations.update_one({"_id": ObjectId(org_id)}, {"$set": {"co_owners": co_before}})
        raise
    _audit(db, "make_employee", current_user, org_id, f"made {_lower(email)} an employee")
    return {"success": True, "owner": None, "changed": True}


# Common role titles used as fallback suggestions
COMMON_ROLES = [
    # C-Suite / Executive
    "Chief Executive Officer", "Chief Technology Officer", "Chief Financial Officer",
    "Chief Operating Officer", "Chief Marketing Officer", "Chief Product Officer",
    "Chief Information Officer", "Chief Revenue Officer", "Chief Data Officer",
    "Chief People Officer", "Chief Legal Officer", "Chief Strategy Officer",
    "Chief Compliance Officer", "Chief Innovation Officer", "Chief Growth Officer",
    "Chief Risk Officer", "Chief Security Officer", "Chief Analytics Officer",
    "Chief Customer Officer", "Chief Design Officer", "Chief Sustainability Officer",
    "EVP Engineering", "EVP Sales", "EVP Marketing", "EVP Product",
    "SVP Engineering", "SVP Technology", "SVP Sales", "SVP Marketing",
    "SVP Product Management", "SVP People", "SVP Finance", "SVP Operations",

    # VP Level
    "VP of Engineering", "VP of Sales", "VP of Marketing", "VP of Operations",
    "VP of Product", "VP of Design", "VP of Finance", "VP of People",
    "VP of Data Science", "VP of Machine Learning", "VP of Infrastructure",
    "VP of Customer Success", "VP of Business Development", "VP of Strategy",
    "VP of Growth", "VP of Brand", "VP of Communications", "VP of Legal",

    # Director Level
    "Director of Engineering", "Director of Product", "Director of Sales",
    "Director of Marketing", "Director of Design", "Director of Operations",
    "Director of Finance", "Director of HR", "Director of Data Science",
    "Director of Analytics", "Director of Machine Learning", "Director of Infrastructure",
    "Director of Security", "Director of Customer Success", "Director of Partnerships",
    "Director of Brand", "Director of Communications", "Director of Talent Acquisition",
    "Director of Learning & Development", "Director of Business Development",
    "Director of Program Management", "Director of Quality Assurance",

    # Engineering
    "Principal Engineer", "Principal Software Engineer", "Principal Architect",
    "Staff Engineer", "Staff Software Engineer", "Senior Staff Engineer",
    "Engineering Manager", "Senior Engineering Manager",
    "Lead Software Engineer", "Lead Developer", "Tech Lead",
    "Senior Software Engineer", "Senior Developer", "Senior Backend Engineer",
    "Senior Frontend Engineer", "Senior Full Stack Engineer",
    "Senior Systems Engineer", "Senior Platform Engineer", "Senior SRE",
    "Software Engineer", "Full Stack Developer", "Frontend Developer",
    "Backend Developer", "Systems Engineer", "Platform Engineer",
    "Site Reliability Engineer", "DevOps Engineer", "Infrastructure Engineer",
    "Cloud Engineer", "Security Engineer", "QA Engineer", "Test Engineer",
    "Junior Developer", "Junior Software Engineer", "Associate Engineer",
    "Mobile Developer", "iOS Developer", "Android Developer",
    "Embedded Engineer", "Game Developer", "Blockchain Developer",

    # Data & AI
    "Principal Data Scientist", "Lead Data Scientist", "Machine Learning Engineer",
    "Senior Data Scientist", "Data Scientist", "Junior Data Scientist",
    "Data Engineer", "Senior Data Engineer", "Data Analyst", "Business Analyst",
    "Senior Data Analyst", "Analytics Engineer", "AI Research Scientist",
    "ML Ops Engineer", "Data Architect", "Business Intelligence Analyst",
    "Quantitative Analyst", "Data Product Manager",

    # Product
    "Group Product Manager", "Senior Product Manager", "Product Manager",
    "Associate Product Manager", "Principal Product Manager",
    "Product Operations Manager", "Product Analyst", "Technical Product Manager",
    "Product Owner", "Program Manager", "Technical Program Manager",
    "Senior Program Manager", "Scrum Master", "Agile Coach",

    # Design
    "Head of Design", "Senior Product Designer", "Product Designer",
    "UX Designer", "UI Designer", "UX Researcher", "Design Researcher",
    "Senior UX Designer", "Lead Designer", "Visual Designer",
    "Interaction Designer", "Motion Designer", "Brand Designer",
    "Design Operations Manager", "Design System Designer", "Creative Director",
    "Art Director", "Graphic Designer",

    # Sales
    "VP of Sales", "Regional Sales Director", "Sales Director",
    "Senior Account Executive", "Account Executive", "Enterprise Account Executive",
    "SDR Manager", "Sales Development Representative", "BDR Manager",
    "Business Development Representative", "Sales Operations Manager",
    "Sales Operations Analyst", "Sales Engineer", "Solutions Engineer",
    "Customer Success Manager", "Senior Customer Success Manager",
    "Account Manager", "Senior Account Manager", "Key Account Manager",
    "Partnerships Manager", "Business Development Manager",

    # Marketing
    "Head of Growth", "Growth Manager", "Senior Marketing Manager",
    "Marketing Manager", "Brand Manager", "Content Marketing Manager",
    "SEO Manager", "SEM Manager", "Digital Marketing Manager",
    "Social Media Manager", "Product Marketing Manager",
    "Marketing Operations Manager", "Communications Manager",
    "PR Manager", "Content Writer", "Content Strategist",
    "Copywriter", "Marketing Analyst", "Growth Analyst",
    "Demand Generation Manager", "Email Marketing Manager",
    "Performance Marketing Manager", "Brand Strategist",

    # Finance & Legal
    "Chief Financial Officer", "VP of Finance", "Finance Director",
    "Finance Manager", "Senior Financial Analyst", "Financial Analyst",
    "Controller", "Accountant", "Staff Accountant", "Accounts Payable",
    "Accounts Receivable", "FP&A Manager", "FP&A Analyst",
    "Internal Auditor", "Tax Manager", "Treasury Manager",
    "General Counsel", "Corporate Counsel", "Legal Counsel",
    "Paralegal", "Compliance Officer", "Compliance Analyst",
    "Contracts Manager", "Risk Analyst",

    # HR / People
    "Chief People Officer", "VP of People", "HR Director",
    "HR Manager", "Senior HR Generalist", "HR Generalist",
    "HR Coordinator", "HR Operations Manager", "People Operations Manager",
    "People Operations Associate", "Talent Acquisition Manager",
    "Senior Recruiter", "Recruiter", "Talent Acquisition Specialist",
    "HR Business Partner", "L&D Manager", "Learning & Development Specialist",
    "Training Manager", "DEI Manager", "DEI Specialist",
    "Compensation & Benefits Manager", "Payroll Manager",
    "Employee Relations Manager", "Culture & Engagement Manager",
    "Onboarding Specialist", "HR Analyst",

    # Operations
    "Chief Operating Officer", "VP of Operations", "Operations Director",
    "Operations Manager", "Senior Operations Analyst", "Operations Analyst",
    "Supply Chain Manager", "Logistics Manager", "Procurement Manager",
    "Facilities Manager", "Office Manager", "Administrative Assistant",
    "Executive Assistant", "Business Operations Manager", "Strategy & Operations Manager",
    "Project Manager", "Senior Project Manager", "Project Coordinator",

    # Customer Support
    "VP of Customer Experience", "Customer Support Director",
    "Customer Support Manager", "Senior Support Engineer", "Support Engineer",
    "Customer Support Specialist", "Technical Support Engineer",
    "Customer Success Manager", "Onboarding Manager", "Solutions Consultant",
    "Support Team Lead", "Escalation Manager",

    # Intern / Entry Level
    "Intern", "Software Engineering Intern", "Data Science Intern",
    "Product Management Intern", "Design Intern", "Marketing Intern",
    "Sales Intern", "Finance Intern", "Associate Consultant",
    "Graduate Trainee", "Management Trainee", "Associate",
    "Junior Associate", "Analyst", "Junior Analyst",

    # Standalone Common Titles
    "Executive", "Officer", "Specialist", "Coordinator", "Lead",
    "Head", "Supervisor", "Clerk", "Agent", "Planner",
    "Scheduler", "Technician", "Operator", "Advisor", "Liaison",
    "Auditor", "Strategist", "Representative", "Consultant",
]


GENERIC_TITLES = {
    "employee", "staff", "team member", "member",
    "temp", "temporary", "contractor", "freelancer",
    "worker", "personnel", "new hire",
}


@router.post("/role-register")
async def register_custom_role(
    role: str,
    organization_id: str | None = None,
    current_user = Depends(get_current_user)
):
    """Save a custom role that wasn't in the common list so it appears in future suggestions."""
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    if organization_id:
        from ..dependencies.scope import is_org_member
        if not await is_org_member(db, organization_id, current_user):
            raise HTTPException(status_code=403, detail="Access denied")

    role = role.strip().lower()
    if not role or len(role) < 2:
        return {"saved": False}

    if role in GENERIC_TITLES:
        return {"saved": False, "reason": "generic title"}

    # Check if already in common list
    if any(r.lower() == role for r in COMMON_ROLES):
        return {"saved": False, "reason": "already in common list"}

    # Upsert to role_registry
    existing = db.role_registry.find_one({"role": role})
    if existing:
        db.role_registry.update_one(
            {"_id": existing["_id"]},
            {"$inc": {"count": 1}, "$set": {"updated_at": datetime.utcnow()}}
        )
    else:
        db.role_registry.insert_one({
            "role": role,
            "display_role": role.title(),
            "count": 1,
            "created_at": datetime.utcnow(),
            "updated_at": datetime.utcnow(),
        })

    return {"saved": True}


class RemindRequest(BaseModel):
    organization_id: str | None = None
    emails: list[str] = []


@router.get("/members/status")
async def get_member_integration_status(
    organization_id: str | None = None,
    current_user = Depends(get_current_user)
):
    """Return per-member integration status (integrated vs not) for the org.

    Integrated = has a valid entry in the org's provider token collection
    (Google or Zoho, determined by the org's provider via providers.get_org_provider).
    No G/Z split — just boolean integrated, per clarification.
    """
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from ..core.providers import get_org_provider

    org_id = organization_id or get_user_org_id(current_user)
    if not org_id:
        raise HTTPException(status_code=400, detail="Organization ID required")

    from ..dependencies.scope import is_org_member
    if not await is_org_member(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    members = list(db.org_chart_members.find({"organization_id": org_id}, {"email": 1, "full_name": 1}))
    # Normalize emails
    email_to_name = {}
    emails_lower = []
    for m in members:
        e = (m.get("email") or "").strip().lower()
        if not e:
            continue
        email_to_name[e] = m.get("full_name") or e
        emails_lower.append(e)

    # Determine org provider
    provider = None
    try:
        provider = get_org_provider(db, org_id)
    except Exception:
        provider = None

    # Collect integrated emails — robust: handles UID vs email mismatch via users/employees lookup
    integrated_set: set[str] = set()
    connected_map: dict[str, str] = {}
    try:
        # Build maps: member email -> uid, uid -> member email
        email_to_uid: dict[str, str] = {}
        uid_to_email: dict[str, str] = {}
        for u in db.users.find({"email": {"$in": emails_lower}}, {"email": 1, "uid": 1}):
            el = (u.get("email") or "").strip().lower()
            uid = (u.get("uid") or "").strip()
            if el in email_to_name and uid:
                email_to_uid[el] = uid
                uid_to_email[uid.lower()] = el
        for e in db.employees.find({"email": {"$in": emails_lower}}, {"email": 1, "uid": 1}):
            el = (e.get("email") or "").strip().lower()
            uid = (e.get("uid") or "").strip()
            if el in email_to_name and uid and el not in email_to_uid:
                email_to_uid[el] = uid
                uid_to_email[uid.lower()] = el

        # Helper to mark a token as integrated for a member email
        def mark_integrated(member_email: str, doc: dict):
            ml = member_email.strip().lower()
            if ml in email_to_name and ml not in integrated_set and doc.get("access_token"):
                integrated_set.add(ml)
                # Prefer stored connected_at, fallback to updated_at
                connected_map[ml] = str(doc.get("connected_at") or doc.get("updated_at") or "")

        # Check google_tokens — try 3 strategies: direct email, uid->email via map, uid lookup in users
        for doc in db.google_tokens.find({}, {"user_id": 1, "email": 1, "connected_at": 1, "access_token": 1, "updated_at": 1}):
            if not doc.get("access_token"):
                continue
            token_email = (doc.get("email") or "").strip().lower()
            token_uid = (doc.get("user_id") or "").strip()
            token_uid_lower = token_uid.lower()
            # Direct email match
            if token_email and token_email in email_to_name:
                mark_integrated(token_email, doc)
                continue
            # UID mapped via our prebuilt map
            if token_uid_lower in uid_to_email:
                mark_integrated(uid_to_email[token_uid_lower], doc)
                continue
            # Fallback: lookup user by uid in DB to get email
            if token_uid:
                u = db.users.find_one({"uid": token_uid}, {"email": 1})
                if u and (u.get("email") or "").strip().lower() in email_to_name:
                    mark_integrated((u.get("email") or "").strip().lower(), doc)
                    continue
                # Also try employees
                e = db.employees.find_one({"uid": token_uid}, {"email": 1})
                if e and (e.get("email") or "").strip().lower() in email_to_name:
                    mark_integrated((e.get("email") or "").strip().lower(), doc)
                    continue
        # Check zoho_tokens — same + zoho_mail_id
        for doc in db.zoho_tokens.find({}, {"user_id": 1, "email": 1, "zoho_mail_id": 1, "connected_at": 1, "access_token": 1, "updated_at": 1}):
            if not doc.get("access_token"):
                continue
            token_email = (doc.get("email") or "").strip().lower()
            token_zoho = (doc.get("zoho_mail_id") or "").strip().lower()
            token_uid = (doc.get("user_id") or "").strip()
            token_uid_lower = token_uid.lower()
            if token_email and token_email in email_to_name:
                mark_integrated(token_email, doc)
                continue
            if token_zoho and token_zoho in email_to_name:
                mark_integrated(token_zoho, doc)
                continue
            if token_uid_lower in uid_to_email:
                mark_integrated(uid_to_email[token_uid_lower], doc)
                continue
            if token_uid:
                u = db.users.find_one({"uid": token_uid}, {"email": 1})
                if u and (u.get("email") or "").strip().lower() in email_to_name:
                    mark_integrated((u.get("email") or "").strip().lower(), doc)
                    continue
                e = db.employees.find_one({"uid": token_uid}, {"email": 1})
                if e and (e.get("email") or "").strip().lower() in email_to_name:
                    mark_integrated((e.get("email") or "").strip().lower(), doc)
                    continue
    except Exception as e:
        logger.warning(f"member status lookup failed: {e}", exc_info=True)

    result = []
    for e in emails_lower:
        is_int = e in integrated_set
        result.append({
            "email": e,
            "full_name": email_to_name.get(e) or e,
            "integrated": is_int,
            "provider": provider if is_int else None,
            "connected_at": connected_map.get(e) if is_int else None,
        })

    return {
        "organization_id": org_id,
        "provider": provider,
        "total": len(result),
        "integrated_count": len([r for r in result if r["integrated"]]),
        "members": result,
    }


@router.post("/members/remind")
async def remind_members(
    body: RemindRequest,
    current_user = Depends(get_current_user)
):
    """Send reminder email to not-integrated members to connect their account.

    Body: { organization_id, emails: [...] }
    Only sends to members of the organization. Checks scope via is_org_owner or is_org_member.
    """
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    org_id = body.organization_id or get_user_org_id(current_user)
    if not org_id:
        raise HTTPException(status_code=400, detail="Organization ID required")

    from ..dependencies.scope import assert_org_owner

    # Sending reminder emails in the company's name is an owner action.
    await assert_org_owner(db, org_id, current_user, "Only the owner can send reminders")

    # Normalize requested emails to those that are members and not integrated
    # Reuse status logic
    members = list(db.org_chart_members.find({"organization_id": org_id}, {"email": 1}))
    member_emails = set((m.get("email") or "").strip().lower() for m in members if m.get("email"))

    requested = [(e or "").strip().lower() for e in body.emails if e]
    if not requested:
        raise HTTPException(status_code=400, detail="No emails provided")
    # Filter to members only
    target_emails = [e for e in requested if e in member_emails]
    if not target_emails:
        raise HTTPException(status_code=400, detail="No valid member emails")

    # Determine which are not integrated
    from ..core.providers import get_org_provider

    provider = None
    try:
        provider = get_org_provider(db, org_id)
    except Exception:
        provider = None

    # Robust integrated check via users/employees mapping (handles UID vs email mismatch for earlier integrated users)
    integrated_set: set[str] = set()
    try:
        target_lower = [e.lower() for e in target_emails]
        email_to_uid: dict[str, str] = {}
        uid_to_email: dict[str, str] = {}
        for u in db.users.find({"email": {"$in": target_lower}}, {"email": 1, "uid": 1}):
            el = (u.get("email") or "").strip().lower()
            uid = (u.get("uid") or "").strip()
            if el in member_emails and uid:
                email_to_uid[el] = uid
                uid_to_email[uid.lower()] = el
        for e in db.employees.find({"email": {"$in": target_lower}}, {"email": 1, "uid": 1}):
            el = (e.get("email") or "").strip().lower()
            uid = (e.get("uid") or "").strip()
            if el in member_emails and uid and el not in email_to_uid:
                email_to_uid[el] = uid
                uid_to_email[uid.lower()] = el

        def mark_target(member_email: str):
            ml = member_email.strip().lower()
            if ml in member_emails:
                integrated_set.add(ml)

        for doc in db.google_tokens.find({}, {"user_id": 1, "email": 1, "access_token": 1}):
            if not doc.get("access_token"):
                continue
            te = (doc.get("email") or "").strip().lower()
            tu = (doc.get("user_id") or "").strip().lower()
            if te and te in member_emails:
                mark_target(te)
                continue
            if tu in uid_to_email:
                mark_target(uid_to_email[tu])
                continue
            if tu:
                u = db.users.find_one({"uid": doc.get("user_id")}, {"email": 1})
                if u and (u.get("email") or "").strip().lower() in member_emails:
                    mark_target((u.get("email") or "").strip().lower())
                    continue
                ee = db.employees.find_one({"uid": doc.get("user_id")}, {"email": 1})
                if ee and (ee.get("email") or "").strip().lower() in member_emails:
                    mark_target((ee.get("email") or "").strip().lower())
                    continue
        for doc in db.zoho_tokens.find({}, {"user_id": 1, "email": 1, "zoho_mail_id": 1, "access_token": 1}):
            if not doc.get("access_token"):
                continue
            te = (doc.get("email") or "").strip().lower()
            tz = (doc.get("zoho_mail_id") or "").strip().lower()
            tu = (doc.get("user_id") or "").strip().lower()
            if te and te in member_emails:
                mark_target(te)
                continue
            if tz and tz in member_emails:
                mark_target(tz)
                continue
            if tu in uid_to_email:
                mark_target(uid_to_email[tu])
                continue
            if tu:
                u = db.users.find_one({"uid": doc.get("user_id")}, {"email": 1})
                if u and (u.get("email") or "").strip().lower() in member_emails:
                    mark_target((u.get("email") or "").strip().lower())
                    continue
                ee = db.employees.find_one({"uid": doc.get("user_id")}, {"email": 1})
                if ee and (ee.get("email") or "").strip().lower() in member_emails:
                    mark_target((ee.get("email") or "").strip().lower())
                    continue
        # Keep only those that were requested
        integrated_set = set(e for e in integrated_set if e in [x.lower() for x in target_emails])
    except Exception as e:
        logger.warning(f"remind status lookup failed: {e}", exc_info=True)

    not_integrated = [e for e in target_emails if e not in integrated_set]
    if not not_integrated:
        return {"sent": 0, "message": "All selected members are already integrated"}

    # Send email via notification_service / email_service
    try:
        from ..core.config import settings as cfg
        frontend_url = (getattr(cfg, "FRONTEND_URL", "") or "").strip().rstrip("/") or "http://localhost:3000"
        link = f"{frontend_url}/dashboard/settings"
        sent = 0
        for email in not_integrated:
            try:
                from ..core.notification_service import create_and_deliver
                # Find member name for personalization
                m = db.org_chart_members.find_one({"organization_id": org_id, "email": email})
                name = m.get("full_name") if m else email
                title = "Connect your account to YesBoss"
                message = f"Hi {name}, please connect your account in YesBoss Settings → Integrations so tasks and goals can sync. Open Settings to connect."
                await create_and_deliver(
                    user_id=email,
                    org_id=org_id,
                    type="integration_reminder",
                    title=title,
                    message=message,
                    link=link,
                    actor_id=getattr(current_user, "id", None) or getattr(current_user, "uid", None),
                )
                sent += 1
            except Exception as e:
                logger.warning(f"remind failed for {email}: {e}")
        return {"sent": sent, "requested": len(target_emails), "not_integrated": len(not_integrated)}
    except Exception as e:
        logger.error(f"remind error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/role-suggestions")
async def get_role_suggestions(
    q: str = "",
    organization_id: str | None = None,
    current_user = Depends(get_current_user)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    from ..dependencies.scope import is_joining_member, is_org_member

    org_id = organization_id or get_user_org_id(current_user)
    if org_id and not (await is_org_member(db, org_id, current_user) or await is_joining_member(db, org_id, current_user)):
        raise HTTPException(status_code=403, detail="Access denied")
    suggestions = []

    if not q:
        return {"suggestions": COMMON_ROLES[:15]}

    query_lower = q.strip().lower()
    if len(query_lower) < 1:
        return {"suggestions": []}

    # Get existing roles from org chart members
    existing_roles = set()
    if org_id:
        try:
            import re
            regex = re.compile(re.escape(query_lower), re.IGNORECASE)
            members = db.org_chart_members.find(
                {"organization_id": org_id, "role": {"$regex": regex}},
                {"role": 1}
            ).limit(20)
            for m in members:
                role = m.get("role", "").strip()
                if role:
                    existing_roles.add(role)
        except Exception:
            pass

    # Get user-entered roles from role_registry
    registry_roles = set()
    try:
        import re
        regex = re.compile(re.escape(query_lower), re.IGNORECASE)
        registry = db.role_registry.find(
            {"role": {"$regex": regex}},
            {"display_role": 1}
        ).sort("count", -1).limit(20)
        for r in registry:
            display = r.get("display_role", "").strip()
            if display:
                registry_roles.add(display)
    except Exception:
        pass

    # Match common roles
    matched_common = [r for r in COMMON_ROLES if query_lower in r.lower()]

    suggestions = list(existing_roles) + list(registry_roles) + matched_common
    suggestions = list(dict.fromkeys(suggestions))[:15]

    return {"suggestions": suggestions}
