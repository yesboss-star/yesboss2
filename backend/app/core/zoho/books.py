"""Zoho Books client: read-only OAuth + the handful of list calls the executive dashboard needs.

Its own OAuth client and addresses (see config.ZOHO_BOOKS_*): a Zoho OAuth client belongs to one data center and a
company's Books can sit in another one (India = zoho.in) than the Mail/Calendar/Cliq connection (zoho.com).

Never raises anything the caller cannot describe in one sentence, and never puts a token in a message or a log.
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Awaitable, Callable
from urllib.parse import quote

import httpx

from ..books_snapshot import fy_start, parse_date, shift_month
from ..config import settings

logger = logging.getLogger("yesboss.zoho.books")

# Read-only, one permission per area we read. Nothing here can create, change or delete anything in Books.
BOOKS_SCOPES = ",".join([
    "ZohoBooks.settings.READ",         # list the company's Books organizations
    "ZohoBooks.invoices.READ",
    "ZohoBooks.bills.READ",
    "ZohoBooks.expenses.READ",
    "ZohoBooks.customerpayments.READ",
    "ZohoBooks.banking.READ",
])

PER_PAGE = 200
TIMEOUT = 30


class BooksError(Exception):
    """A problem with one Zoho Books call. The message is safe to show the owner."""


class BooksAuthError(BooksError):
    """The connection no longer works (token revoked/expired for good). The owner has to reconnect."""


class BooksRateLimited(BooksError):
    """Zoho said too many requests (per minute, or the plan's daily cap)."""


def configured() -> bool:
    return bool(settings.ZOHO_BOOKS_CLIENT_ID and settings.ZOHO_BOOKS_CLIENT_SECRET)


def _accounts() -> str:
    return settings.ZOHO_BOOKS_ACCOUNTS_URL.rstrip("/")


def _api() -> str:
    return settings.ZOHO_BOOKS_API_URL.rstrip("/")


def auth_url(state: str, redirect_uri: str) -> str:
    return (
        f"{_accounts()}/oauth/v2/auth?client_id={settings.ZOHO_BOOKS_CLIENT_ID}"
        f"&redirect_uri={quote(redirect_uri, safe='')}&scope={BOOKS_SCOPES}"
        f"&response_type=code&access_type=offline&prompt=consent&state={quote(state, safe='')}"
    )


async def _token_call(data: dict[str, str]) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            resp = await client.post(f"{_accounts()}/oauth/v2/token", data=data)
        body = resp.json() if resp.content else {}
    except (httpx.HTTPError, ValueError) as e:
        raise BooksError("Could not reach Zoho to sign in. Please try again.") from e
    if resp.status_code != 200 or not isinstance(body, dict) or body.get("error") or not body.get("access_token"):
        # `error` is a short code such as invalid_code / invalid_client; it never contains a secret.
        code = body.get("error") if isinstance(body, dict) else None
        raise BooksAuthError(f"Zoho did not accept the sign-in ({code or resp.status_code}). Please connect again.")
    return body


async def exchange_code(code: str, redirect_uri: str) -> dict[str, Any]:
    return await _token_call({
        "code": code,
        "client_id": settings.ZOHO_BOOKS_CLIENT_ID,
        "client_secret": settings.ZOHO_BOOKS_CLIENT_SECRET,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    })


async def refresh_access_token(refresh_token: str) -> dict[str, Any]:
    return await _token_call({
        "refresh_token": refresh_token,
        "client_id": settings.ZOHO_BOOKS_CLIENT_ID,
        "client_secret": settings.ZOHO_BOOKS_CLIENT_SECRET,
        "grant_type": "refresh_token",
    })


async def revoke(refresh_token: str) -> None:
    """Ask Zoho to cancel the connection. Best effort: disconnecting in YesBoss must work even if Zoho is unreachable."""
    if not refresh_token:
        return
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            await client.post(f"{_accounts()}/oauth/v2/token/revoke", params={"token": refresh_token})
    except httpx.HTTPError:
        logger.info("books token revoke skipped (Zoho unreachable)")


class BooksClient:
    """Calls one Books organization. `refresher` returns a fresh access token when Zoho answers 401."""

    def __init__(
        self,
        access_token: str,
        books_org_id: str = "",
        refresher: Callable[[], Awaitable[str]] | None = None,
        api_url: str | None = None,
    ):
        self._token = access_token
        self.books_org_id = books_org_id
        self._refresher = refresher
        self._api = (api_url or _api()).rstrip("/")

    async def get(self, path: str, **params: Any) -> dict[str, Any]:
        query = {k: v for k, v in params.items() if v is not None}
        if self.books_org_id:
            query["organization_id"] = self.books_org_id
        for attempt in (1, 2):
            try:
                async with httpx.AsyncClient(timeout=TIMEOUT) as client:
                    resp = await client.get(
                        f"{self._api}{path}", params=query, headers={"Authorization": f"Zoho-oauthtoken {self._token}"}
                    )
            except httpx.HTTPError as e:
                raise BooksError("Could not reach Zoho Books. Please try again.") from e
            if resp.status_code == 401:
                if attempt == 1 and self._refresher is not None:
                    self._token = await self._refresher()
                    continue
                raise BooksAuthError("Zoho Books no longer accepts this connection. Please connect again.")
            break
        if resp.status_code == 429:
            raise BooksRateLimited("Zoho Books is limiting requests right now (per-minute or daily cap). Try again later.")
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if resp.status_code >= 400 or (isinstance(body, dict) and body.get("code") not in (0, None)):
            message = str(body.get("message") or "") if isinstance(body, dict) else ""
            if resp.status_code in (400, 403) and "scope" in message.lower():
                raise BooksError(f"Zoho Books has not allowed this data yet ({message}). Reconnect to grant the permission.")
            raise BooksError(f"Zoho Books answered {resp.status_code}{': ' + message if message else ''}.")
        return body if isinstance(body, dict) else {}

    async def list_all(self, path: str, key: str, max_pages: int = 5, **params: Any) -> tuple[list[dict[str, Any]], bool]:
        """Every row of a list call, up to `max_pages` pages. Second value: True when there were more rows than that."""
        items: list[dict[str, Any]] = []
        for page in range(1, max_pages + 1):
            body = await self.get(path, page=page, per_page=PER_PAGE, **params)
            rows = [r for r in (body.get(key) or []) if isinstance(r, dict)]
            items.extend(rows)
            more = (body.get("page_context") or {}).get("has_more_page")
            if more is None:
                more = len(rows) >= PER_PAGE
            if not more:
                return items, False
        return items, True

    async def organizations(self) -> list[dict[str, Any]]:
        body = await self.get("/organizations")
        return [o for o in (body.get("organizations") or []) if isinstance(o, dict)]


async def fetch_raw(client: BooksClient, today: date, fy_month: int) -> tuple[dict[str, Any], dict[str, str]]:
    """The lists the dashboard figures are built from, and {section: message} for any list Zoho refused.

    One refused list (for example a permission the owner did not grant) leaves that section empty instead of
    failing the whole refresh. A dead connection or a rate limit still stops everything."""
    # 13 whole months (this one and the 12 before it): the same month of last year is compared with this month
    window_start = min(fy_start(today, fy_month), shift_month(today, -12)).isoformat()
    window_end = today.isoformat()
    raw: dict[str, Any] = {"truncated": []}
    unavailable: dict[str, str] = {}

    async def load(name: str, section: str, path: str, key: str, max_pages: int, **params: Any) -> None:
        try:
            rows, cut = await client.list_all(path, key, max_pages=max_pages, **params)
        except (BooksAuthError, BooksRateLimited):
            raise
        except BooksError as e:
            raw[name] = []
            unavailable[section] = str(e)
            return
        raw[name] = rows
        if cut:
            raw["truncated"].append(section)
            # The lists are read newest date first, so a list that was cut off is still complete for recent months. Record
            # how far back it reaches (its oldest row), so a comparison for a recent period can still be trusted.
            dates = [d for d in (parse_date(r.get("date")) for r in rows) if d is not None]
            raw.setdefault("oldest_fetched", {})[section] = min(dates).isoformat() if dates else None

    # Newest date first: Zoho's default order is by when a row was entered, so on a long list (this company has
    # thousands of expenses) a page limit could cut off recent, back-dated rows. With the newest dates first, a
    # long list only ever loses the oldest months, never this month's figures.
    newest = {"sort_column": "date", "sort_order": "D"}
    await load("invoices_unpaid", "receivables", "/invoices", "invoices", 5, status="unpaid", **newest)
    await load("invoices_year", "sales", "/invoices", "invoices", 5, date_start=window_start, date_end=window_end, **newest)
    await load("bills", "payables", "/bills", "bills", 5, **newest)
    await load("payments", "collections", "/customerpayments", "customerpayments", 3, **newest)
    await load("expenses", "expenses", "/expenses", "expenses", 10, date_start=window_start, date_end=window_end, **newest)
    await load("bank_accounts", "cash", "/bankaccounts", "bankaccounts", 1, filter_by="Status.Active")
    return raw, unavailable
