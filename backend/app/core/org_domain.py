"""Who may claim a company's e-mail domain, and when a domain can be trusted.

A company's domain used to be a free-for-all: the first company to type "acme.com" owned it, whoever they were, and every
verified acme.com address could then join that company by itself. A domain is now only trusted ("verified") when the person
who set it has a proven address on it. Anything else is just text on the company page.
"""
from __future__ import annotations

import re
from typing import Any

# Shared mail providers: nobody owns "gmail.com", so it can never be claimed.
FREE_MAIL_DOMAINS = frozenset({
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.in", "yahoo.co.in", "ymail.com", "outlook.com", "hotmail.com",
    "live.com", "msn.com", "icloud.com", "me.com", "aol.com", "proton.me", "protonmail.com", "mail.com", "gmx.com",
    "yandex.com", "zoho.com", "zohomail.com", "zohomail.in", "rediffmail.com",
})


def normalize_domain(value: Any) -> str:
    """'https://www.Acme.com/about' -> 'acme.com'"""
    text = str(value or "").strip().lower()
    text = re.sub(r"^[a-z]+://", "", text)
    text = text.split("/")[0].split("?")[0]
    return text[4:] if text.startswith("www.") else text


def _email_of(user: Any) -> str:
    return (getattr(user, "email", "") or "").strip().lower()


def user_proves_domain(db, user: Any, domain: str) -> bool:
    """Does this signed-in person hold a PROVEN address on `domain`? Proven = they entered the sign-up code for it, or
    Firebase has verified it (a Google account). An address someone merely typed in proves nothing."""
    domain = normalize_domain(domain)
    email = _email_of(user)
    if not domain or domain in FREE_MAIL_DOMAINS or "@" not in email or email.rsplit("@", 1)[1] != domain:
        return False
    if getattr(user, "email_verified", False):
        return True
    uid = getattr(user, "id", None) or getattr(user, "uid", None)
    profile = (db.users.find_one({"uid": uid}, {"email_otp_verified": 1}) if uid else None) or {}
    return bool(profile.get("email_otp_verified"))


def org_domain_verified(db, org: dict | None) -> bool:
    """Can this company's domain be trusted (to let its verified addresses join, or to block others from claiming it)?

    Companies made after the flag existed carry `domain_verified`. Older ones have none: they are trusted when their
    owner's own address is on the domain, which is the same proof worked out after the fact."""
    if not org:
        return False
    domain = normalize_domain(org.get("domain"))
    if not domain or domain in FREE_MAIL_DOMAINS:
        return False
    flag = org.get("domain_verified")
    if flag is not None:
        return bool(flag)
    owner = str(org.get("owner_id") or "").strip().lower()
    if not owner:
        return False
    if "@" in owner:
        owner_email = owner
    else:
        owner_email = ((db.users.find_one({"uid": org.get("owner_id")}, {"email": 1}) or {}).get("email") or "").strip().lower()
    return "@" in owner_email and owner_email.rsplit("@", 1)[1] == domain


def verified_claim_on(db, domain: str, *, exclude_id: Any = None) -> dict | None:
    """The company that already holds `domain` with proof, if there is one (other than `exclude_id`)."""
    domain = normalize_domain(domain)
    if not domain:
        return None
    query: dict = {"domain": {"$regex": f"^(https?://)?(www\\.)?{re.escape(domain)}/?$", "$options": "i"}}
    if exclude_id is not None:
        query["_id"] = {"$ne": exclude_id}
    for org in db.organizations.find(query):
        if org_domain_verified(db, org):
            return org
    return None
