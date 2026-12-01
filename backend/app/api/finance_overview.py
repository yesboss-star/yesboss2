"""The owner's Financial Metrics cards, and the owner's answers to "which figure should the dashboard show?".

Owner / co-owner only: these are the company's financial figures.
"""
import logging
from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..core.books_snapshot import parse_date
from ..core.database import get_database
from ..core.finance_cards import CHOICES, COMPARABLE, SCOPES, build_overview
from ..dependencies.auth import get_current_user
from ..dependencies.scope import is_org_owner

logger = logging.getLogger("yesboss.api.finance_overview")
router = APIRouter()


def _db():
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")
    return db


async def _owner_only(db, org_id: str | None, user) -> str:
    if not org_id:
        raise HTTPException(status_code=400, detail="organization_id is required")
    if not await is_org_owner(db, org_id, user):
        raise HTTPException(status_code=403, detail="Only the owner can see the company's financial figures")
    return org_id


def _latest_record(db, org_id: str) -> dict[str, Any] | None:
    return db.financial_metrics.find_one({"organization_id": org_id}, sort=[("extracted_at", -1)])


def _overview(db, org_id: str) -> dict[str, Any]:
    snap = db.books_snapshots.find_one({"organization_id": org_id})
    choices = {c["metric"]: c for c in db.finance_choices.find({"organization_id": org_id}) if c.get("metric")}
    as_of = parse_date(((snap or {}).get("data") or {}).get("as_of")) or date.today()
    return build_overview(snap, _latest_record(db, org_id), choices, as_of)


@router.get("/overview")
async def overview(organization_id: str | None = None, current_user=Depends(get_current_user)):
    db = _db()
    org_id = await _owner_only(db, organization_id, current_user)
    return _overview(db, org_id)


class Choice(BaseModel):
    metric: str
    choice: str
    scope: str
    file_key: str | None = None   # the file the owner was shown (the overview's file_key)


@router.post("/choices")
async def save_choice(body: Choice, organization_id: str | None = None, current_user=Depends(get_current_user)):
    db = _db()
    org_id = await _owner_only(db, organization_id, current_user)
    if body.metric not in COMPARABLE or body.choice not in CHOICES or body.scope not in SCOPES:
        raise HTTPException(status_code=400, detail="That is not a figure or choice the dashboard knows")
    record = _latest_record(db, org_id)
    if body.scope == "this_file" and not record:
        raise HTTPException(status_code=409, detail="There is no uploaded file to choose for")
    # The answer belongs to the file the owner was looking at. If a newer file has arrived since, it must not silently
    # apply to that one: the owner is asked about the new file instead.
    if body.file_key and record and body.file_key != str(record["_id"]):
        raise HTTPException(status_code=409, detail="A newer file was uploaded, so your answer was not saved. Please look at the new question.")
    uid = getattr(current_user, "id", None) or getattr(current_user, "uid", "")
    db.finance_choices.update_one(
        {"organization_id": org_id, "metric": body.metric},
        {"$set": {
            "choice": body.choice, "scope": body.scope,
            "file_key": str(record["_id"]) if record else None,
            "decided_by": uid, "decided_at": datetime.utcnow(),
        }},
        upsert=True,
    )
    return _overview(db, org_id)


@router.delete("/choices/{metric}")
async def clear_choice(metric: str, organization_id: str | None = None, current_user=Depends(get_current_user)):
    """Forget an earlier answer, so the dashboard asks again."""
    db = _db()
    org_id = await _owner_only(db, organization_id, current_user)
    db.finance_choices.delete_one({"organization_id": org_id, "metric": metric})
    return _overview(db, org_id)
