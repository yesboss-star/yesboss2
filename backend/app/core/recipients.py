"""Who may still be reminded about work.

A task keeps the email of whoever it was given to, also after that person is removed. Reminders go only to someone
who has a YesBoss account or is on the organization's chart (invited, not signed up yet), or owns the organization.
An `employees` record alone does not count: it can be left over after an account is removed.
"""
import re
from typing import Any

from bson import ObjectId


def _exactly(value: str) -> dict[str, str]:
    return {"$regex": f"^{re.escape(value)}$", "$options": "i"}


def has_account(db: Any, who: str) -> bool:
    """True when `who` (an email or a user id) has signed up, so can see notices inside YesBoss."""
    who = str(who or "").strip()
    if not who or db is None:
        return False
    return bool(db.users.find_one({"$or": [{"uid": who}, {"email": _exactly(who)}]}, {"_id": 1}))


def is_current_member(db: Any, org_id: str, who: str) -> bool:
    """True when `who` (an email or a user id) should still hear about tasks in this organization."""
    who = str(who or "").strip()
    if not who or db is None:
        return False
    if has_account(db, who):
        return True
    if db.org_chart_members.find_one({"organization_id": org_id, "email": _exactly(who)}, {"_id": 1}):
        return True
    if not ObjectId.is_valid(str(org_id)):
        return False
    org = db.organizations.find_one({"_id": ObjectId(str(org_id))}) or {}
    owners = [org.get("owner_id"), org.get("owner_email"), *(org.get("co_owners") or [])]
    return who.lower() in {str(o).strip().lower() for o in owners if isinstance(o, str)}
