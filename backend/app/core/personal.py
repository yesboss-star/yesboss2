"""Personal ("only for me") tasks and goals.

An employee can keep a task or a goal to themselves. Such an item carries `personal: True` and is seen only by the person
who made it: not by the owner, not by colleagues, not in team counts, reports, alerts or the owner's assistant. When the
employee shares it with the owner the flag is False and the item works like any other (the owner can approve it).

Items made before this existed have no `personal` field, so they count as shared.
"""

from __future__ import annotations

from typing import Any

# Mongo fragment: leave personal items out. Put it in every query that reads the whole team's work.
NOT_PERSONAL: dict[str, Any] = {"personal": {"$ne": True}}


def visible_to_query(user_id: Any) -> dict[str, Any]:
    """Shared items plus this person's own personal ones (for views that are about the company but are shown to one person)."""
    if not user_id:
        return dict(NOT_PERSONAL)
    return {"$or": [NOT_PERSONAL, {"created_by": str(user_id)}]}


def is_personal(doc: dict[str, Any] | None) -> bool:
    return bool(doc and doc.get("personal") is True)


def only_shared(query: dict[str, Any]) -> dict[str, Any]:
    """The query with personal items left out (the query is not changed)."""
    return {**query, **NOT_PERSONAL}


def can_see(doc: dict[str, Any] | None, user_id: Any, user_email: Any) -> bool:
    """False only for a personal item that belongs to somebody else. Everything else is decided by the usual rules."""
    if not is_personal(doc):
        return True
    from .identity import is_person_involved

    return is_person_involved(doc, user_id, user_email)


def visible_to(docs: list[dict[str, Any]], user_id: Any, user_email: Any) -> list[dict[str, Any]]:
    return [d for d in docs if can_see(d, user_id, user_email)]
