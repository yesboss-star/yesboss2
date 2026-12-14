"""Telling whether two company names are the same company's name.

"Demo Test Industries", "DEMO TEST INDUSTRIES" and "Demo-Test Industries Pvt. Ltd." are one name. Company names are NOT
unique in the real world, so a match is a reason to ask, never a reason to refuse (see `create_organization`).
"""
import re
import unicodedata
from typing import Any

from .org_domain import FREE_MAIL_DOMAINS, normalize_domain, org_domain_verified

# endings that say what kind of company it is, not which one
_LEGAL_ENDINGS = {
    "pvt", "private", "ltd", "limited", "inc", "incorporated", "llc", "llp", "lp", "corp", "corporation",
    "co", "company", "plc", "gmbh", "sa", "ag", "bv", "pte", "sdn", "bhd",
}
MIN_KEY_LENGTH = 3   # "A" or "X" would "match" far too many companies


def name_key(name: Any) -> str:
    """A company name reduced to what identifies it: case, accents, punctuation, spacing, a leading "The" and
    legal endings ("Pvt Ltd", "Inc") are ignored. "" when nothing is left to compare."""
    text = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode().lower()
    text = text.replace("&", " and ")
    words = re.findall(r"[a-z0-9]+", text)
    if words and words[0] == "the":
        words = words[1:]
    kept = list(words)
    while kept and kept[-1] in _LEGAL_ENDINGS:
        kept.pop()
    key = "".join(kept or words)             # a name that is only an ending ("Co Ltd") keeps its words
    return key if len(key) >= MIN_KEY_LENGTH else ""


def companies_named_like(db, name: Any) -> list[dict]:
    """Every company whose name is the same as `name` (see `name_key`), oldest first."""
    key = name_key(name)
    if not key:
        return []
    found = [
        org for org in db.organizations.find({}, {"name": 1, "domain": 1, "domain_verified": 1, "owner_id": 1,
                                                  "co_owners": 1, "created_at": 1})
        if name_key(org.get("name")) == key
    ]
    return sorted(found, key=lambda o: str(o.get("created_at") or ""))


def is_owner_of(org: dict, uid: str | None, email: str | None = None) -> bool:
    owners = {str(x).lower() for x in [org.get("owner_id"), *(org.get("co_owners") or [])] if x}
    return bool(owners & {str(x).lower() for x in (uid, email) if x})


def shares_verified_domain(db, org: dict, email: str | None) -> bool:
    """Is this person's address on the company's PROVEN domain, i.e. a colleague of that company rather than a stranger
    who happens to use the same name?"""
    address = (email or "").strip().lower()
    domain = normalize_domain(org.get("domain"))
    if "@" not in address or not domain or domain in FREE_MAIL_DOMAINS:
        return False
    return address.rsplit("@", 1)[1] == domain and org_domain_verified(db, org)
