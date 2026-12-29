"""Which dashboard an employee gets: the department/role text on the org chart, turned into a dashboard "pack".

Phase 0 of the employee dashboard. Nothing here changes the owner's dashboard; it only decides, per person, which
employee dashboard pack they would see, and lets the owner override that choice.

Where the data lives: ``org_chart_members`` (the owner-managed team list). A person's profile is *resolved* from that
document every time it is read, so no bulk migration of the shared database is needed:

  * ``department``          the existing free-text field (kept as the person's PRIMARY department; the old edit form
                            and every other feature keep reading and writing it)
  * ``departments``         optional list, primary first, for people in more than one department
  * ``role_family``         optional: what kind of work this is (sales, finance, ...)
  * ``dashboard_profile``   optional owner override: ``{"pack": "sales", "source": "manual", "status": "active", ...}``

Without an override the pack is worked out from the department text ("Accounts & Payroll" -> finance), and anything
we do not recognise gets the generic pack. A document-based AI suggestion (a later phase) will be stored with
``status: "suggested"`` and is never used until the owner approves it.
"""

from __future__ import annotations

import re
from typing import Any

# The dashboards that will exist. Only these can be chosen; everything else falls back to "generic".
PACKS: dict[str, str] = {
    "generic": "General",
    "sales": "Sales",
    "finance": "Finance",
    "hr": "HR",
}

# What kind of work a person does. Wider than PACKS on purpose: a family without its own pack uses "generic" today,
# and gets its own pack later without anyone having to re-enter data.
ROLE_FAMILIES: dict[str, str] = {
    "sales": "Sales",
    "finance": "Finance",
    "hr": "HR",
    "engineering": "Engineering / IT",
    "marketing": "Marketing",
    "operations": "Operations",
    "support": "Support",
    "management": "Management",
    "other": "Other",
}

_FAMILY_TO_PACK = {"sales": "sales", "finance": "finance", "hr": "hr"}

# Checked in this order; the first family whose words appear wins. "Account manager" is sales (so sales is checked
# before finance), "Accounts" on its own is finance.
_FAMILY_WORDS: list[tuple[str, re.Pattern[str]]] = [
    ("hr", re.compile(r"\b(?:hr|human resources?|people (?:ops|operations|team|&)|talent|recruit\w*|payroll)\b", re.I)),
    ("sales", re.compile(r"\b(?:sales?|business development|biz ?dev|bd|account (?:manager|executive))\b", re.I)),
    ("finance", re.compile(r"\b(?:finance|financial|accounts?|accounting|accountant|audit\w*|tax|treasury|billing|bookkeep\w*|cfo)\b", re.I)),
    ("marketing", re.compile(r"\b(?:marketing|brand|content|seo|growth|social media|communications?|pr)\b", re.I)),
    ("engineering", re.compile(r"\b(?:engineering|engineer|developer|software|it|tech|technology|devops|qa|data|ai|ml|aiml|r&d)\b", re.I)),
    ("support", re.compile(r"\b(?:support|customer (?:care|service|success)|helpdesk|help desk)\b", re.I)),
    ("operations", re.compile(r"\b(?:operations?|ops|logistics|supply chain|procurement|purchase|production|admin\w*|facilit\w+)\b", re.I)),
    ("management", re.compile(r"\b(?:management|director|ceo|coo|founder|general manager|gm|head)\b", re.I)),
]

MAX_DEPARTMENTS = 5
_SPLIT = re.compile(r"\s*(?:,|;|\||\s/\s)\s*")


def _org_object_id(org_id: Any):
    from bson import ObjectId

    try:
        return ObjectId(str(org_id))
    except Exception:
        return str(org_id)


def employee_dashboard_enabled(db, org_id: Any) -> bool:
    """Is the employee dashboard switched on for this company? On by default. It is off only when the owner has switched
    it off (``features.employee_dashboard: false``, set with ``PUT /employee-dashboard/enabled``). A company that has
    never made that choice has no saved value and gets the dashboard. ``EMPLOYEE_DASHBOARD_ALL=true`` still forces it on
    for every company."""
    import os

    if os.getenv("EMPLOYEE_DASHBOARD_ALL", "").strip().lower() in ("1", "true", "yes"):
        return True
    if not org_id:
        return False
    try:
        org = db.organizations.find_one({"_id": _org_object_id(org_id)}, {"features": 1})
    except Exception:
        return False
    if not org:
        return False                                          # no such company: nothing to show
    saved = (org.get("features") or {}).get("employee_dashboard")
    return True if saved is None else bool(saved)             # never chosen -> on; the owner's explicit choice wins


def employee_landing_is_my_day(db, org_id: Any) -> bool:
    """Do employees of this company open on "My Day" instead of Let's Talk? Needs the dashboard on AND the landing switch
    (``features.employee_landing: true``), so the owner can try the dashboard for a while before making it the front door."""
    if not employee_dashboard_enabled(db, org_id) or not org_id:
        return False
    try:
        org = db.organizations.find_one({"_id": _org_object_id(org_id)}, {"features": 1}) or {}
    except Exception:
        return False
    return bool((org.get("features") or {}).get("employee_landing"))


def family_for_text(text: Any) -> str | None:
    """The role family a piece of text (a department or a job title) points at, or None when it points at nothing."""
    value = str(text or "").strip()
    if not value:
        return None
    for family, pattern in _FAMILY_WORDS:
        if pattern.search(value):
            return family
    return None


def normalise_departments(raw: Any) -> list[str]:
    """A department field as a clean list: text or a list in, trimmed, no empty entries, no repeats (any case), at most 5.
    "Sales, Operations" is two departments. "Sales & Marketing" stays one, because '&' is part of many real names."""
    items: list[str] = []
    for part in ([raw] if isinstance(raw, str) else list(raw or [])):
        for piece in _SPLIT.split(str(part or "")):
            piece = piece.strip()
            if piece:
                items.append(piece)
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        key = item.lower()
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out[:MAX_DEPARTMENTS]


def pack_for_family(family: str | None) -> str:
    return _FAMILY_TO_PACK.get(family or "", "generic")


def _member_departments(member: dict[str, Any]) -> list[str]:
    """Primary department first. The plain ``department`` text wins as the primary, because the existing edit form
    writes it: if the owner changes it there, that is the newest word, and the extra list is kept behind it."""
    primary = normalise_departments(member.get("department"))
    extra = normalise_departments(member.get("departments"))
    if not primary:
        return extra
    first = primary[0]
    merged = [*primary, *[d for d in extra if d.lower() != first.lower() and d.lower() not in {p.lower() for p in primary}]]
    return merged[:MAX_DEPARTMENTS]


def member_departments(member: dict[str, Any] | None) -> list[str]:
    """Every department a person works in, main one first (for other features that need the list)."""
    return _member_departments(member or {})


def resolve_profile(member: dict[str, Any] | None) -> dict[str, Any]:
    """The dashboard profile for one org-chart member. Always returns a usable answer (generic at worst)."""
    member = member or {}
    departments = _member_departments(member)

    family = str(member.get("role_family") or "").strip().lower()
    if family not in ROLE_FAMILIES:
        family = (
            family_for_text(departments[0] if departments else "")
            or family_for_text(member.get("title"))
            or family_for_text(member.get("role"))
            or ""
        )
        # "role" is usually just "employee"/"owner" and means nothing; family_for_text returns None for those.

    stored = member.get("dashboard_profile") or {}
    chosen = str(stored.get("pack") or "").strip().lower()
    if chosen in PACKS and stored.get("status") == "active":
        pack, source = chosen, str(stored.get("source") or "manual")
    else:
        pack, source = pack_for_family(family or None), "default"

    # A second department can bring its own tab ("Sales | Finance"), never a repeat of the main one or of generic.
    extra: list[str] = []
    for dept in departments[1:]:
        extra_pack = pack_for_family(family_for_text(dept))
        if extra_pack != "generic" and extra_pack != pack and extra_pack not in extra:
            extra.append(extra_pack)

    # An AI suggestion lives in its own field so it can never replace an owner's choice. It is shown, never used, until approved.
    suggestion = None
    pending = member.get("dashboard_suggestion") or {}
    if str(pending.get("pack") or "") in PACKS and pending.get("status") == "suggested":
        suggestion = {"pack": pending["pack"], "pack_label": PACKS[pending["pack"]], "source": str(pending.get("source") or "ai"),
                      "confidence": pending.get("confidence"), "evidence": pending.get("evidence"), "reason": pending.get("reason"),
                      "file": pending.get("file"), "suggested_at": pending["suggested_at"].isoformat() if hasattr(pending.get("suggested_at"), "isoformat") else None}
    elif chosen in PACKS and stored.get("status") == "suggested":     # the Phase 0 shape, kept readable
        suggestion = {"pack": chosen, "pack_label": PACKS[chosen], "source": str(stored.get("source") or "ai"),
                      "confidence": stored.get("confidence"), "evidence": stored.get("evidence")}

    # Each department with the dashboard it brings. The main one uses the person's chosen pack (an owner may have
    # overridden it); the others are worked out from their name. "generic" means no department dashboard yet.
    department_packs = [
        {"name": name, "pack": pack if i == 0 else pack_for_family(family_for_text(name))}
        for i, name in enumerate(departments)
    ]
    return {
        "departments": departments,
        "department_packs": department_packs,
        "primary_department": departments[0] if departments else "",
        "role_family": family or None,
        "pack": pack,
        "pack_label": PACKS[pack],
        "extra_packs": extra,
        "source": source,
        "suggestion": suggestion,
    }
