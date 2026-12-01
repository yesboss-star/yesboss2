"""Keeps one organization's Zoho Books snapshot fresh.

* The dashboard reads the stored snapshot, never Zoho directly, so opening the dashboard costs no Zoho calls
  (Zoho caps a Books organization at 100 requests a minute and 1,000-10,000 a day depending on the plan).
* One refresh at a time per organization; a second request while one is running just gets the stored figures.
* A failed refresh keeps the last good figures and records why, so the dashboard can say "showing data from 10:42".
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from .books_snapshot import SNAPSHOT_SCHEMA, build_snapshot, normalize_fy_month
from .zoho import books

logger = logging.getLogger("yesboss.books_sync")

STALE_AFTER = timedelta(minutes=30)
_locks: dict[str, asyncio.Lock] = {}


def _lock(org_id: str) -> asyncio.Lock:
    return _locks.setdefault(org_id, asyncio.Lock())


def is_refreshing(org_id: str) -> bool:
    return _lock(org_id).locked()


def get_connection(db, org_id: str) -> dict[str, Any] | None:
    return db.books_connections.find_one({"organization_id": org_id})


async def access_token(db, conn: dict[str, Any], force: bool = False) -> str:
    """A working access token for the connection, refreshed (and saved) when it is about to expire."""
    expires = conn.get("expires_at")
    fresh = isinstance(expires, datetime) and expires - datetime.utcnow() > timedelta(seconds=60)
    if fresh and not force and conn.get("access_token"):
        return conn["access_token"]
    if not conn.get("refresh_token"):
        raise books.BooksAuthError("This Zoho Books connection has no refresh permission. Please connect again.")
    data = await books.refresh_access_token(conn["refresh_token"])
    token = data["access_token"]
    update = {
        "access_token": token,
        "expires_at": datetime.utcnow() + timedelta(seconds=int(data.get("expires_in") or 3600)),
    }
    db.books_connections.update_one({"_id": conn["_id"]}, {"$set": update})
    conn.update(update)
    return token


async def make_client(db, conn: dict[str, Any]) -> books.BooksClient:
    token = await access_token(db, conn)

    async def refresher() -> str:
        return await access_token(db, conn, force=True)

    return books.BooksClient(token, conn.get("books_org_id", ""), refresher=refresher)


async def sync_org(db, org_id: str, today=None) -> dict[str, Any]:
    """Fetch the figures now and store them. Returns the stored snapshot document (never raises on Zoho problems)."""
    conn = get_connection(db, org_id)
    if not conn or not conn.get("books_org_id"):
        return {"ok": False, "error": "Zoho Books is not connected for this organization."}
    lock = _lock(org_id)
    if lock.locked():
        return {"ok": True, "refreshing": True}
    async with lock:
        now = datetime.utcnow()
        try:
            client = await make_client(db, conn)
            fy_month = conn.get("fiscal_year_start_month") or 1
            raw, unavailable = await books.fetch_raw(client, (today or now.date()), fy_month)
            data = build_snapshot(raw, today or now.date(), conn.get("currency"), fy_month)
            if unavailable:
                data["notes"].append("Zoho Books did not return: " + ", ".join(sorted(unavailable)) + ".")
            db.books_snapshots.update_one(
                {"organization_id": org_id},
                {"$set": {
                    "organization_id": org_id, "books_org_id": conn["books_org_id"], "fetched_at": now,
                    "last_attempt_at": now, "data": data, "unavailable": unavailable, "last_error": None,
                }},
                upsert=True,
            )
            db.books_connections.update_one({"_id": conn["_id"]}, {"$set": {"status": "connected", "last_error": None}})
            return {"ok": True, "fetched_at": now, "data": data}
        except books.BooksAuthError as e:
            db.books_connections.update_one({"_id": conn["_id"]}, {"$set": {"status": "needs_reconnect", "last_error": str(e)}})
            _record_failure(db, org_id, now, str(e))
            return {"ok": False, "error": str(e)}
        except books.BooksError as e:
            _record_failure(db, org_id, now, str(e))
            return {"ok": False, "error": str(e)}
        except Exception as e:  # never let a refresh crash the caller; log the type only (no payloads, no tokens)
            logger.warning("books sync failed for %s: %s", org_id, e.__class__.__name__)
            _record_failure(db, org_id, now, "Something went wrong while reading Zoho Books. Please try again.")
            return {"ok": False, "error": "Something went wrong while reading Zoho Books. Please try again."}


def _record_failure(db, org_id: str, when: datetime, message: str) -> None:
    db.books_snapshots.update_one(
        {"organization_id": org_id},
        {"$set": {"organization_id": org_id, "last_attempt_at": when, "last_error": message}},
        upsert=True,
    )


def store_connection(db, org_id: str, user_id: str, user_email: str, token_data: dict[str, Any], books_org: dict[str, Any] | None) -> None:
    """Save (replace) the organization's Books connection. `books_org` is None while the owner still has to choose."""
    now = datetime.utcnow()
    doc = {
        "organization_id": org_id,
        "access_token": token_data.get("access_token", ""),
        "refresh_token": token_data.get("refresh_token", ""),
        "expires_at": now + timedelta(seconds=int(token_data.get("expires_in") or 3600)),
        "scope": token_data.get("scope") or books.BOOKS_SCOPES,
        "connected_by": user_id,
        "connected_by_email": user_email,
        "connected_at": now,
        "status": "connected" if books_org else "needs_org_choice",
        "last_error": None,
    }
    if books_org:
        doc.update(describe_org(books_org))
    db.books_connections.update_one({"organization_id": org_id}, {"$set": doc}, upsert=True)


def describe_org(books_org: dict[str, Any]) -> dict[str, Any]:
    currency = books_org.get("currency_code")
    return {
        "books_org_id": str(books_org.get("organization_id") or ""),
        "books_org_name": books_org.get("name") or "",
        "currency": currency,
        "fiscal_year_start_month": normalize_fy_month(books_org.get("fiscal_year_start_month"), currency),
    }


def is_stale(snapshot: dict[str, Any] | None) -> bool:
    fetched = (snapshot or {}).get("fetched_at")
    if not isinstance(fetched, datetime) or datetime.utcnow() - fetched > STALE_AFTER:
        return True
    # a snapshot saved by older code lacks figures the cards need: refresh it now instead of waiting for it to age
    data = (snapshot or {}).get("data")
    return bool(data) and (data.get("schema") or 1) < SNAPSHOT_SCHEMA
