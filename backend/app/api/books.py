"""Zoho Books for the owner's executive dashboard (read-only).

Everything here is owner / co-owner only: these are the company's financial figures. The OAuth callback is the one
unauthenticated route (the browser arrives from Zoho with no app session); it is protected by a signed, expiring
state token minted for the signed-in owner.
"""
import asyncio
import logging
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from ..core import books_sync
from ..core.config import settings
from ..core.database import get_database
from ..core.oauth_state import sign_state, verify_state
from ..core.zoho import books
from ..dependencies.auth import get_current_user
from ..dependencies.scope import is_org_owner
from .zoho_auth import _request_origin

logger = logging.getLogger("yesboss.api.books")

router = APIRouter()           # owner-only, tenant-guarded in main.py
callback_router = APIRouter()  # the browser coming back from Zoho

SYNC_COOLDOWN = timedelta(seconds=30)
_background: set[asyncio.Task] = set()


def _spawn(coro) -> None:
    """Run a refresh in the background and keep a reference so it is not garbage-collected mid-flight."""
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)


def _db():
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")
    return db


async def _owner_only(db, org_id: str | None, user) -> str:
    if not org_id:
        raise HTTPException(status_code=400, detail="organization_id is required")
    if not await is_org_owner(db, org_id, user):
        raise HTTPException(status_code=403, detail="Only the owner can see or connect the company's financial figures")
    return org_id


def _iso(value: Any) -> str | None:
    return value.isoformat() + "Z" if isinstance(value, datetime) else None


def view(db, org_id: str) -> dict[str, Any]:
    """What the dashboard needs to know about the connection and the latest figures. Never includes a token."""
    conn = books_sync.get_connection(db, org_id)
    snap = db.books_snapshots.find_one({"organization_id": org_id})
    status = (conn or {}).get("status")
    has_org = bool(conn and conn.get("books_org_id"))
    return {
        "configured": books.configured(),
        "connected": has_org,
        "needs_org_choice": bool(conn) and not has_org,
        "needs_reconnect": status == "needs_reconnect",
        "books_org": {
            "id": conn.get("books_org_id"), "name": conn.get("books_org_name"), "currency": conn.get("currency"),
        } if has_org else None,
        "connected_at": _iso((conn or {}).get("connected_at")),
        "fetched_at": _iso((snap or {}).get("fetched_at")),
        "last_attempt_at": _iso((snap or {}).get("last_attempt_at")),
        "last_error": (snap or {}).get("last_error") or (conn or {}).get("last_error"),
        "stale": books_sync.is_stale(snap) if has_org else False,
        "refreshing": books_sync.is_refreshing(org_id),
        "unavailable": (snap or {}).get("unavailable") or {},
        "snapshot": (snap or {}).get("data") if has_org else None,
    }


@router.get("/status")
async def status(organization_id: str | None = None, current_user=Depends(get_current_user)):
    db = _db()
    org_id = await _owner_only(db, organization_id, current_user)
    out = view(db, org_id)
    out.pop("snapshot", None)
    return out


@router.get("/auth-url")
async def auth_url(request: Request, organization_id: str | None = None, current_user=Depends(get_current_user)):
    db = _db()
    org_id = await _owner_only(db, organization_id, current_user)
    if not books.configured():
        raise HTTPException(status_code=503, detail="Zoho Books is not set up on this server yet. An administrator has to add the Zoho Books client credentials.")
    uid = getattr(current_user, "id", None) or getattr(current_user, "uid", "")
    redirect_uri = f"{_request_origin(request)}/api/v1/books/callback"
    return {"url": books.auth_url(sign_state(f"books~{org_id}~{uid}"), redirect_uri)}


@callback_router.get("/callback")
async def callback(
    request: Request,
    code: str | None = Query(None),
    state: str | None = Query(None),
    error: str | None = Query(None),
):
    origin = _request_origin(request)  # where Zoho sent the browser: used for the token exchange's redirect_uri
    # Where the landing page lives. Behind nginx (vsllp.live) it is the same origin; on a developer machine the
    # backend is on :8000 and the frontend on :3000, so use the frontend address there (same rule as Zoho connect).
    landing = origin if "localhost" not in origin else (getattr(settings, "FRONTEND_URL", "") or "http://localhost:3000").rstrip("/")

    def done(ok: bool, message: str = "") -> RedirectResponse:
        # /oauth/connected closes the popup; the message is short, fixed text from this file (no token, no user data)
        suffix = "" if ok else "&status=error&message=" + message.replace(" ", "+")
        return RedirectResponse(url=f"{landing}/oauth/connected?provider=books{suffix}", status_code=302)

    payload = verify_state(state)
    parts = (payload or "").split("~")
    if error or not code or len(parts) != 3 or parts[0] != "books":
        return done(False, "Zoho Books was not connected")
    _, org_id, uid = parts
    db = _db()
    user_doc = db.users.find_one({"uid": uid}) or {}
    user = SimpleNamespace(id=uid, uid=uid, email=user_doc.get("email", ""))
    if not await is_org_owner(db, org_id, user):
        return done(False, "Only the owner can connect Zoho Books")
    try:
        token_data = await books.exchange_code(code, f"{origin}/api/v1/books/callback")
        orgs = await books.BooksClient(token_data["access_token"]).organizations()
    except books.BooksError as e:
        logger.warning("books connect failed for org %s: %s", org_id, e)
        return done(False, "Zoho Books could not be connected")
    if not orgs:
        return done(False, "No Zoho Books organization was found for this Zoho account")
    chosen = orgs[0] if len(orgs) == 1 else None
    books_sync.store_connection(db, org_id, uid, user.email, token_data, chosen)
    if chosen:
        _spawn(books_sync.sync_org(db, org_id))
    return done(True)


@router.get("/orgs")
async def list_books_orgs(organization_id: str | None = None, current_user=Depends(get_current_user)):
    """The Books organizations the connected Zoho account can see, so the owner can pick the right one."""
    db = _db()
    org_id = await _owner_only(db, organization_id, current_user)
    conn = books_sync.get_connection(db, org_id)
    if not conn:
        raise HTTPException(status_code=409, detail="Connect Zoho Books first")
    try:
        client = await books_sync.make_client(db, conn)
        orgs = await client.organizations()
    except books.BooksError as e:
        raise HTTPException(status_code=502, detail=str(e))
    return {"organizations": [
        {"id": str(o.get("organization_id")), "name": o.get("name"), "currency": o.get("currency_code")} for o in orgs
    ]}


class SelectOrg(BaseModel):
    books_org_id: str


@router.post("/select-org")
async def select_books_org(body: SelectOrg, organization_id: str | None = None, current_user=Depends(get_current_user)):
    db = _db()
    org_id = await _owner_only(db, organization_id, current_user)
    conn = books_sync.get_connection(db, org_id)
    if not conn:
        raise HTTPException(status_code=409, detail="Connect Zoho Books first")
    try:
        client = await books_sync.make_client(db, conn)
        orgs = await client.organizations()
    except books.BooksError as e:
        raise HTTPException(status_code=502, detail=str(e))
    chosen = next((o for o in orgs if str(o.get("organization_id")) == body.books_org_id), None)
    if chosen is None:
        raise HTTPException(status_code=400, detail="That Zoho Books organization is not available to the connected account")
    db.books_connections.update_one(
        {"_id": conn["_id"]},
        {"$set": {**books_sync.describe_org(chosen), "status": "connected", "last_error": None}},
    )
    db.books_snapshots.delete_many({"organization_id": org_id})  # figures of a previously chosen organization must not linger
    # answers to "which figure should the dashboard show?" were about the previous books, not these
    db.finance_choices.delete_many({"organization_id": org_id})
    _spawn(books_sync.sync_org(db, org_id))
    return {k: v for k, v in view(db, org_id).items() if k != "snapshot"}


@router.post("/sync")
async def sync_now(organization_id: str | None = None, current_user=Depends(get_current_user)):
    db = _db()
    org_id = await _owner_only(db, organization_id, current_user)
    conn = books_sync.get_connection(db, org_id)
    if not conn or not conn.get("books_org_id"):
        raise HTTPException(status_code=409, detail="Connect Zoho Books first")
    snap = db.books_snapshots.find_one({"organization_id": org_id}) or {}
    last = snap.get("last_attempt_at")
    if isinstance(last, datetime) and datetime.utcnow() - last < SYNC_COOLDOWN:
        raise HTTPException(status_code=429, detail="Just refreshed. Please wait a few seconds before refreshing again.")
    await books_sync.sync_org(db, org_id)
    return view(db, org_id)


@router.get("/snapshot")
async def snapshot(organization_id: str | None = None, current_user=Depends(get_current_user)):
    """The stored figures. Opening the dashboard never calls Zoho itself; an old snapshot just starts a refresh behind it."""
    db = _db()
    org_id = await _owner_only(db, organization_id, current_user)
    out = view(db, org_id)
    if out["connected"] and not out["needs_reconnect"] and out["stale"] and not out["refreshing"]:
        recently = out["last_attempt_at"] and datetime.utcnow() - datetime.fromisoformat(out["last_attempt_at"].rstrip("Z")) < SYNC_COOLDOWN
        if not recently:
            _spawn(books_sync.sync_org(db, org_id))
            out["refreshing"] = True
    return out


@router.post("/disconnect")
async def disconnect(organization_id: str | None = None, current_user=Depends(get_current_user)):
    db = _db()
    org_id = await _owner_only(db, organization_id, current_user)
    conn = books_sync.get_connection(db, org_id)
    if conn:
        await books.revoke(conn.get("refresh_token", ""))
    db.books_connections.delete_one({"organization_id": org_id})
    db.books_snapshots.delete_many({"organization_id": org_id})
    db.finance_choices.delete_many({"organization_id": org_id})   # the answers were about these books
    return {"disconnected": True}
