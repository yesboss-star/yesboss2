"""Zoho Books: figures, client, sync and owner-only routes. All offline (fake Zoho answers, mongomock)."""
import asyncio
import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import HTTPException

import app.api.books as books_api
from app.core import books_sync
from app.core.books_snapshot import build_snapshot, fy_start, normalize_fy_month, shift_month
from app.core.config import settings
from app.core.oauth_state import sign_state
from app.core.zoho import books

TODAY = date(2026, 11, 23)


# ============================================================================================ figures
def sample_raw():
    return {
        "invoices_unpaid": [
            {"customer_name": "Acme", "balance": "1000", "due_date": "2026-11-30", "status": "sent", "currency_code": "INR"},
            {"customer_name": "Beta", "balance": "500", "due_date": "2026-11-13", "status": "overdue", "currency_code": "INR"},
            {"customer_name": "Beta", "balance": "200", "due_date": "2026-10-01", "status": "overdue", "currency_code": "INR"},
            {"customer_name": "Gamma", "balance": "300", "due_date": "2026-08-01", "status": "overdue", "currency_code": "INR"},
            {"customer_name": "Draft Co", "balance": "999", "due_date": "2026-11-01", "status": "draft", "currency_code": "INR"},
            {"customer_name": "Void Co", "balance": "999", "due_date": "2026-11-01", "status": "void", "currency_code": "INR"},
            {"customer_name": "Dollar Co", "balance": "50", "due_date": "2026-11-01", "status": "overdue", "currency_code": "USD"},
            {"customer_name": "Zero Co", "balance": "0", "due_date": "2026-11-01", "status": "paid", "currency_code": "INR"},
        ],
        "invoices_year": [
            {"date": "2026-11-02", "total": "800", "status": "sent", "currency_code": "INR"},
            {"date": "2026-11-15", "total": "700", "status": "paid", "currency_code": "INR"},
            {"date": "2026-11-20", "total": "5000", "status": "draft", "currency_code": "INR"},
            {"date": "2026-10-20", "total": "2000", "status": "paid", "currency_code": "INR"},
            {"date": "2026-09-05", "total": "500", "status": "paid", "currency_code": "INR"},
            {"date": "2026-04-10", "total": "1000", "status": "paid", "currency_code": "INR"},
            {"date": "2026-03-31", "total": "9999", "status": "paid", "currency_code": "INR"},  # before this financial year
        ],
        "bills": [
            {"vendor_name": "V1", "total": "400", "balance": "400", "date": "2026-10-20", "due_date": "2026-11-01", "status": "overdue"},
            {"vendor_name": "V2", "total": "150", "balance": "0", "date": "2026-11-05", "due_date": "2026-11-20", "status": "paid"},
            {"vendor_name": "V3", "total": "250", "balance": "250", "date": "2026-11-10", "due_date": "2026-12-15", "status": "open"},
        ],
        "payments": [
            {"amount": 300, "date": "2026-11-03"}, {"amount": 200, "date": "2026-11-18"}, {"amount": 1000, "date": "2026-10-09"},
        ],
        "expenses": [
            {"account_name": "Rent", "total": 400, "date": "2026-11-01"},
            {"account_name": "Travel", "total": 100, "date": "2026-11-09"},
            {"account_name": "Rent", "total": 400, "date": "2026-10-01"},
            {"account_name": "Old", "total": 77, "date": "2026-03-15"},
        ],
        "bank_accounts": [
            # no bank feed: the bank says 0 but the books say 10000 (this is what a real company without a feed looks like)
            {"account_name": "HDFC", "account_type": "bank", "balance": 10000, "bank_balance": 0, "is_active": True},
            {"account_name": "Cash in hand", "account_type": "cash", "balance": 500, "is_active": True},
            {"account_name": "Amex", "account_type": "credit_card", "balance": -200, "is_active": True},
            {"account_name": "Closed", "account_type": "bank", "bank_balance": 10000000, "is_active": False},
        ],
        "truncated": [],
    }


def snap(raw=None, fy=4):
    return build_snapshot(raw or sample_raw(), TODAY, "INR", fy)


def test_receivables_total_overdue_aging_and_top_customers():
    r = snap()["receivables"]
    assert r["total"] == 2000 and r["open_count"] == 4          # drafts, voids, other currency and zero balances are not owed
    assert r["overdue_total"] == 1000 and r["overdue_count"] == 3
    assert r["aging"] == {"not_due": 1000, "d1_30": 500, "d31_60": 200, "d61_90": 0, "d90_plus": 300}
    assert r["top_overdue"] == [{"customer": "Beta", "amount": 700}, {"customer": "Gamma", "amount": 300}]


def test_other_currency_is_counted_not_added():
    s = snap()
    assert s["other_currency"] == {"receivables": 1}
    assert any("another currency" in n for n in s["notes"])


def test_payables_ignore_paid_bills():
    p = snap()["payables"]
    assert {k: p[k] for k in ("total", "open_count", "overdue_total", "overdue_count")} == {
        "total": 650, "open_count": 2, "overdue_total": 400, "overdue_count": 1,
    }


def test_sales_collections_costs_and_profit_by_month_and_financial_year():
    s = snap()
    assert {k: s["sales"][k] for k in ("this_month", "last_month", "this_fy")} == {"this_month": 1500, "last_month": 2000, "this_fy": 5000}   # draft 5000 and Mar 9999 are out
    assert {k: s["collections"][k] for k in ("this_month", "last_month")} == {"this_month": 500, "last_month": 1000}
    assert s["expenses"]["this_month"] == 900 and s["expenses"]["last_month"] == 800    # expenses + bills by bill date
    assert s["expenses"]["this_fy"] == 1700
    assert s["expenses"]["top_categories_this_month"] == [{"category": "Rent", "amount": 400}, {"category": "Travel", "amount": 100}]
    p = s["profit"]
    assert (p["this_month"], p["last_month"], p["this_fy"]) == (600, 1200, 3300)
    assert p["approximate"] is True and "invoiced" in p["basis"]
    assert s["fiscal_year_start"] == "2026-04-01"


def test_six_month_series_is_oldest_first_and_complete():
    series = snap()["series"]
    assert [x["month"] for x in series] == ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"]
    assert series[-1] == {"month": "2026-11", "invoiced": 1500, "collected": 500, "costs": 900, "profit": 600}
    assert series[0]["invoiced"] == 0                        # a month with nothing is a zero, not missing


def test_cash_counts_only_active_bank_and_cash_accounts():
    c = snap()["cash"]
    assert c["total"] == 10500
    assert {a["name"] for a in c["accounts"]} == {"HDFC", "Cash in hand", "Amex"}         # the closed account is not listed
    assert next(a for a in c["accounts"] if a["name"] == "Amex")["balance"] == -200       # shown, but not part of cash


def test_empty_books_say_so_instead_of_inventing_numbers():
    s = build_snapshot({"truncated": []}, TODAY, "INR", 4)
    assert s["receivables"]["total"] == 0 and s["cash"]["accounts"] == [] and s["sales"]["this_fy"] == 0
    assert any("no invoices, bills or expenses" in n for n in s["notes"])


def test_cut_lists_are_named_as_partial():
    raw = sample_raw()
    raw["truncated"] = ["payables", "sales", "sales"]
    s = build_snapshot(raw, TODAY, "INR", 4)
    assert s["truncated"] == ["payables", "sales"]
    assert any("partial" in n for n in s["notes"])


def test_month_and_year_helpers_cross_year_boundaries():
    assert shift_month(date(2026, 1, 15), -1) == date(2025, 12, 1)
    assert shift_month(date(2026, 11, 3), 2) == date(2027, 1, 1)
    assert fy_start(date(2026, 2, 10), 4) == date(2025, 4, 1)
    assert fy_start(date(2026, 4, 1), 4) == date(2026, 4, 1)
    january = build_snapshot({"invoices_year": [{"date": "2025-12-10", "total": "70", "status": "paid"}], "truncated": []},
                             date(2026, 1, 5), "INR", 4)
    assert january["sales"]["last_month"] == 70


def test_financial_year_month_reads_zoho_names_and_zero_based_numbers():
    assert normalize_fy_month("april") == 4 and normalize_fy_month("January") == 1
    assert normalize_fy_month(0) == 1 and normalize_fy_month(3) == 4 and normalize_fy_month("3") == 4
    assert normalize_fy_month(None, "INR") == 4 and normalize_fy_month(None, "USD") == 1
    assert normalize_fy_month(99, "INR") == 4 and normalize_fy_month(True, "USD") == 1


# ============================================================================================ client
class FakeResponse:
    def __init__(self, status, body=None):
        self.status_code = status
        self._body = body
        self.content = b"x" if body is not None else b""

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


@pytest.fixture
def zoho(monkeypatch):
    """Scripted Zoho: `zoho.script` is a list of FakeResponse, used in order; `zoho.calls` records (method, url, params, headers)."""
    state = SimpleNamespace(script=[], calls=[])

    class FakeAsyncClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def _answer(self, method, url, params=None, headers=None, data=None):
            state.calls.append((method, url, params or {}, headers or {}, data or {}))
            return state.script.pop(0)

        async def get(self, url, params=None, headers=None):
            return await self._answer("GET", url, params, headers)

        async def post(self, url, params=None, headers=None, data=None):
            return await self._answer("POST", url, params, headers, data)

    monkeypatch.setattr(books.httpx, "AsyncClient", FakeAsyncClient)
    return state


async def test_list_all_follows_pages_and_stops_when_zoho_says_no_more(zoho):
    zoho.script = [
        FakeResponse(200, {"code": 0, "invoices": [{"n": 1}, {"n": 2}], "page_context": {"has_more_page": True}}),
        FakeResponse(200, {"code": 0, "invoices": [{"n": 3}], "page_context": {"has_more_page": False}}),
    ]
    rows, cut = await books.BooksClient("tok", "999").list_all("/invoices", "invoices", status="unpaid")
    assert [r["n"] for r in rows] == [1, 2, 3] and cut is False
    first = zoho.calls[0]
    assert first[2]["organization_id"] == "999" and first[2]["status"] == "unpaid" and first[2]["page"] == 1
    assert first[3]["Authorization"] == "Zoho-oauthtoken tok"
    assert zoho.calls[1][2]["page"] == 2


async def test_list_all_reports_when_the_page_limit_cut_the_list(zoho):
    zoho.script = [FakeResponse(200, {"code": 0, "bills": [{"n": i}], "page_context": {"has_more_page": True}}) for i in range(2)]
    rows, cut = await books.BooksClient("tok", "999").list_all("/bills", "bills", max_pages=2)
    assert len(rows) == 2 and cut is True


async def test_an_expired_token_is_refreshed_once_and_the_call_retried(zoho):
    zoho.script = [FakeResponse(401, {"code": 57, "message": "bad token"}), FakeResponse(200, {"code": 0, "organizations": []})]

    async def refresher():
        return "fresh"

    assert await books.BooksClient("old", "", refresher=refresher).organizations() == []
    assert zoho.calls[0][3]["Authorization"].endswith("old") and zoho.calls[1][3]["Authorization"].endswith("fresh")


async def test_a_token_that_stays_dead_asks_the_owner_to_reconnect(zoho):
    zoho.script = [FakeResponse(401, {"code": 57}), FakeResponse(401, {"code": 57})]

    async def refresher():
        return "still-bad"

    with pytest.raises(books.BooksAuthError):
        await books.BooksClient("old", "1", refresher=refresher).get("/invoices")
    zoho.script = [FakeResponse(401, {"code": 57})]
    with pytest.raises(books.BooksAuthError):
        await books.BooksClient("old", "1").get("/invoices")


async def test_rate_limit_and_scope_and_api_errors_have_plain_messages(zoho):
    zoho.script = [FakeResponse(429, {"code": 44})]
    with pytest.raises(books.BooksRateLimited):
        await books.BooksClient("t", "1").get("/invoices")
    zoho.script = [FakeResponse(400, {"code": 57, "message": "You are not authorized: scope missing"})]
    with pytest.raises(books.BooksError, match="Reconnect"):
        await books.BooksClient("t", "1").get("/bills")
    zoho.script = [FakeResponse(200, {"code": 1002, "message": "Invoice does not exist"})]
    with pytest.raises(books.BooksError, match="Invoice does not exist"):
        await books.BooksClient("t", "1").get("/invoices")
    zoho.script = [FakeResponse(500)]
    with pytest.raises(books.BooksError, match="500"):
        await books.BooksClient("t", "1").get("/invoices")


async def test_fetch_raw_leaves_out_one_refused_list_but_never_hides_a_dead_connection(zoho, monkeypatch):
    async def fake_list_all(self, path, key, max_pages=5, **params):
        if path == "/bills":
            raise books.BooksError("Zoho Books has not allowed this data yet (scope)")
        return [{"path": path}], False

    monkeypatch.setattr(books.BooksClient, "list_all", fake_list_all)
    raw, unavailable = await books.fetch_raw(books.BooksClient("t", "1"), TODAY, 4)
    assert raw["bills"] == [] and list(unavailable) == ["payables"]
    assert raw["invoices_unpaid"] == [{"path": "/invoices"}] and raw["truncated"] == []

    async def dead(self, path, key, max_pages=5, **params):
        raise books.BooksAuthError("dead")

    monkeypatch.setattr(books.BooksClient, "list_all", dead)
    with pytest.raises(books.BooksAuthError):
        await books.fetch_raw(books.BooksClient("t", "1"), TODAY, 4)


async def test_fetch_raw_asks_for_the_whole_financial_year(zoho, monkeypatch):
    seen = []

    async def spy(self, path, key, max_pages=5, **params):
        seen.append((path, params))
        return [], False

    monkeypatch.setattr(books.BooksClient, "list_all", spy)
    await books.fetch_raw(books.BooksClient("t", "1"), date(2026, 11, 23), 4)
    window = {path: params for path, params in seen if "date_start" in params}
    # this month and the 12 before it: long enough for the 6-month trend, the same month of last year, and any financial-year start
    assert window["/expenses"]["date_start"] == "2025-11-01" and window["/invoices"]["date_start"] == "2025-11-01"
    assert window["/invoices"]["date_end"] == "2026-11-23" and window["/expenses"]["date_end"] == "2026-11-23"
    assert [p for p, params in seen if params.get("status") == "unpaid"] == ["/invoices"], "receivables are fetched of every age"


async def test_fetch_raw_asks_for_the_newest_rows_first(zoho, monkeypatch):
    """Zoho's default order is by entry time. On a long list a page limit must cut the oldest dates, not this month's."""
    seen = []

    async def spy(self, path, key, max_pages=5, **params):
        seen.append((path, params))
        return [], False

    monkeypatch.setattr(books.BooksClient, "list_all", spy)
    await books.fetch_raw(books.BooksClient("t", "1"), date(2026, 11, 23), 4)
    dated = [(p, params) for p, params in seen if p != "/bankaccounts"]
    assert len(dated) == 5
    assert all(params.get("sort_column") == "date" and params.get("sort_order") == "D" for _, params in dated)


def test_auth_url_asks_only_for_read_permissions(monkeypatch):
    monkeypatch.setattr(settings, "ZOHO_BOOKS_CLIENT_ID", "1000.TEST")
    monkeypatch.setattr(settings, "ZOHO_BOOKS_ACCOUNTS_URL", "https://accounts.zoho.in")
    url = books.auth_url("st~ate", "https://vsllp.live/api/v1/books/callback")
    assert url.startswith("https://accounts.zoho.in/oauth/v2/auth?client_id=1000.TEST")
    assert "access_type=offline" in url and "redirect_uri=https%3A%2F%2Fvsllp.live%2Fapi%2Fv1%2Fbooks%2Fcallback" in url
    scopes = books.BOOKS_SCOPES.split(",")
    assert scopes and all(s.startswith("ZohoBooks.") and s.endswith(".READ") for s in scopes)


# ============================================================================================ sync + routes
def person(uid, email, claims=None):
    return SimpleNamespace(id=uid, uid=uid, email=email, custom_claims=claims or {})


@pytest.fixture
def world(offline_db, monkeypatch):
    offline_db.owner = person(offline_db.owner_uid, offline_db.owner_email, {"role": "owner"})
    offline_db.emp_user = person("emp-uid", offline_db.emp)
    monkeypatch.setattr(settings, "ZOHO_BOOKS_CLIENT_ID", "1000.TEST")
    monkeypatch.setattr(settings, "ZOHO_BOOKS_CLIENT_SECRET", "secret-for-tests")
    # pinned, so the tests do not depend on which Zoho data centre a developer's own .env points at
    monkeypatch.setattr(settings, "ZOHO_BOOKS_ACCOUNTS_URL", "https://accounts.zoho.in")
    monkeypatch.setattr(settings, "ZOHO_BOOKS_API_URL", "https://www.zohoapis.in/books/v3")
    books_sync._locks.clear()
    return offline_db


def connect(w, books_org="60021603750", **extra):
    doc = {
        "organization_id": w.org, "access_token": "acc-token-1", "refresh_token": "ref-token-1",
        "expires_at": datetime.utcnow() + timedelta(hours=1), "status": "connected", "connected_by": w.owner_uid,
        "books_org_id": books_org, "books_org_name": "SJS Website TEST", "currency": "INR", "fiscal_year_start_month": 4,
    }
    w.db.books_connections.insert_one({**doc, **extra})


@pytest.fixture
def fake_fetch(monkeypatch):
    calls = []

    async def fake(client, today, fy_month):
        calls.append((client.books_org_id, fy_month))
        return sample_raw(), {}

    monkeypatch.setattr(books_sync.books, "fetch_raw", fake)
    return calls


async def test_sync_stores_the_figures_and_marks_the_connection_healthy(world, fake_fetch):
    connect(world, status="needs_reconnect", last_error="old problem")
    out = await books_sync.sync_org(world.db, world.org, today=TODAY)
    assert out["ok"] is True and fake_fetch == [("60021603750", 4)]
    stored = world.db.books_snapshots.find_one({"organization_id": world.org})
    assert stored["data"]["receivables"]["total"] == 2000 and stored["last_error"] is None
    conn = world.db.books_connections.find_one({"organization_id": world.org})
    assert conn["status"] == "connected" and conn["last_error"] is None


async def test_a_failed_refresh_keeps_the_last_good_figures_and_says_why(world, fake_fetch, monkeypatch):
    connect(world)
    await books_sync.sync_org(world.db, world.org, today=TODAY)

    async def rate_limited(client, today, fy):
        raise books.BooksRateLimited("Zoho Books is limiting requests right now")

    monkeypatch.setattr(books_sync.books, "fetch_raw", rate_limited)
    out = await books_sync.sync_org(world.db, world.org, today=TODAY)
    assert out["ok"] is False
    stored = world.db.books_snapshots.find_one({"organization_id": world.org})
    assert stored["data"]["receivables"]["total"] == 2000, "the last good figures must stay"
    assert "limiting" in stored["last_error"]


async def test_a_dead_connection_is_flagged_for_reconnect(world, monkeypatch):
    connect(world)

    async def dead(client, today, fy):
        raise books.BooksAuthError("Zoho Books no longer accepts this connection. Please connect again.")

    monkeypatch.setattr(books_sync.books, "fetch_raw", dead)
    await books_sync.sync_org(world.db, world.org, today=TODAY)
    assert world.db.books_connections.find_one({"organization_id": world.org})["status"] == "needs_reconnect"
    assert books_api.view(world.db, world.org)["needs_reconnect"] is True


async def test_an_unexpected_crash_is_contained_and_leaks_nothing(world, monkeypatch):
    connect(world)

    async def boom(client, today, fy):
        raise RuntimeError("secret acc-token-1 in a stack trace")

    monkeypatch.setattr(books_sync.books, "fetch_raw", boom)
    out = await books_sync.sync_org(world.db, world.org, today=TODAY)
    assert out["ok"] is False and "acc-token-1" not in json.dumps(out, default=str)
    assert "acc-token-1" not in (world.db.books_snapshots.find_one({"organization_id": world.org}) or {}).get("last_error", "")


async def test_only_one_refresh_runs_at_a_time(world, monkeypatch):
    connect(world)
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow(client, today, fy):
        started.set()
        await release.wait()
        return sample_raw(), {}

    monkeypatch.setattr(books_sync.books, "fetch_raw", slow)
    first = asyncio.create_task(books_sync.sync_org(world.db, world.org, today=TODAY))
    await started.wait()
    second = await books_sync.sync_org(world.db, world.org, today=TODAY)
    assert second == {"ok": True, "refreshing": True}
    release.set()
    assert (await first)["ok"] is True


async def test_access_token_is_refreshed_only_when_it_is_about_to_expire(world, monkeypatch):
    connect(world, expires_at=datetime.utcnow() + timedelta(hours=1))
    conn = books_sync.get_connection(world.db, world.org)
    calls = []

    async def refresh(token):
        calls.append(token)
        return {"access_token": "acc-token-2", "expires_in": 3600}

    monkeypatch.setattr(books_sync.books, "refresh_access_token", refresh)
    assert await books_sync.access_token(world.db, conn) == "acc-token-1" and calls == []
    conn["expires_at"] = datetime.utcnow() + timedelta(seconds=10)
    assert await books_sync.access_token(world.db, conn) == "acc-token-2" and calls == ["ref-token-1"]
    assert world.db.books_connections.find_one({"organization_id": world.org})["access_token"] == "acc-token-2"


# ---- routes
async def test_only_owners_can_see_or_connect_the_figures(world):
    connect(world)
    for call in (
        books_api.status(organization_id=world.org, current_user=world.emp_user),
        books_api.snapshot(organization_id=world.org, current_user=world.emp_user),
        books_api.sync_now(organization_id=world.org, current_user=world.emp_user),
        books_api.disconnect(organization_id=world.org, current_user=world.emp_user),
        books_api.list_books_orgs(organization_id=world.org, current_user=world.emp_user),
    ):
        with pytest.raises(HTTPException) as e:
            await call
        assert e.value.status_code == 403
    assert world.db.books_connections.count_documents({}) == 1
    with pytest.raises(HTTPException) as e:
        await books_api.status(organization_id=None, current_user=world.owner)
    assert e.value.status_code == 400


async def test_the_status_never_contains_a_token(world, fake_fetch):
    connect(world)
    await books_sync.sync_org(world.db, world.org, today=TODAY)
    text = json.dumps(await books_api.snapshot(organization_id=world.org, current_user=world.owner), default=str)
    for secret in ("acc-token-1", "ref-token-1", "secret-for-tests"):
        assert secret not in text
    out = await books_api.status(organization_id=world.org, current_user=world.owner)
    assert "snapshot" not in out and out["books_org"]["name"] == "SJS Website TEST"


async def test_connect_link_needs_the_server_to_be_set_up(world, monkeypatch):
    request = SimpleNamespace(base_url="http://localhost:8000/", url=SimpleNamespace(hostname="localhost"))
    out = await books_api.auth_url(request, organization_id=world.org, current_user=world.owner)
    assert out["url"].startswith("https://accounts.zoho.in/oauth/v2/auth") and "ZohoBooks.invoices.READ" in out["url"]
    monkeypatch.setattr(settings, "ZOHO_BOOKS_CLIENT_ID", "")
    with pytest.raises(HTTPException) as e:
        await books_api.auth_url(request, organization_id=world.org, current_user=world.owner)
    assert e.value.status_code == 503


def callback_request(host="localhost"):
    base = "http://localhost:8000/" if host == "localhost" else f"http://{host}/"
    return SimpleNamespace(base_url=base, url=SimpleNamespace(hostname=host))


async def test_the_landing_page_is_the_frontend_locally_and_the_same_site_in_production(world, monkeypatch):
    monkeypatch.setattr(settings, "FRONTEND_URL", "http://localhost:3000", raising=False)
    local = await books_api.callback(callback_request(), code=None, state=None, error="access_denied")
    assert local.headers["location"].startswith("http://localhost:3000/oauth/connected?provider=books&status=error")
    live = await books_api.callback(callback_request("vsllp.live"), code=None, state=None, error="access_denied")
    assert live.headers["location"].startswith("https://vsllp.live/oauth/connected?provider=books&status=error")


def patch_zoho_signin(monkeypatch, orgs):
    async def exchange(code, redirect_uri):
        assert redirect_uri == "http://localhost:8000/api/v1/books/callback"
        return {"access_token": "acc-token-1", "refresh_token": "ref-token-1", "expires_in": 3600}

    async def list_orgs(self):
        return orgs

    monkeypatch.setattr(books_api.books, "exchange_code", exchange)
    monkeypatch.setattr(books_api.books.BooksClient, "organizations", list_orgs)


async def test_callback_with_one_organization_connects_and_starts_a_refresh(world, monkeypatch, fake_fetch):
    patch_zoho_signin(monkeypatch, [{"organization_id": 60021603750, "name": "SJS Website TEST", "currency_code": "INR", "fiscal_year_start_month": "april"}])
    state = sign_state(f"books~{world.org}~{world.owner_uid}")
    resp = await books_api.callback(callback_request(), code="abc", state=state, error=None)
    assert resp.headers["location"].endswith("/oauth/connected?provider=books")
    conn = world.db.books_connections.find_one({"organization_id": world.org})
    assert conn["books_org_id"] == "60021603750" and conn["currency"] == "INR" and conn["fiscal_year_start_month"] == 4
    assert conn["status"] == "connected" and conn["connected_by"] == world.owner_uid
    await asyncio.gather(*list(books_api._background))
    assert fake_fetch and world.db.books_snapshots.count_documents({}) == 1


async def test_callback_with_several_organizations_waits_for_the_owner_to_choose(world, monkeypatch, fake_fetch):
    patch_zoho_signin(monkeypatch, [
        {"organization_id": 60021603750, "name": "SJS Website TEST", "currency_code": "INR"},
        {"organization_id": 60031174985, "name": "TEST FREE", "currency_code": "INR"},
    ])
    await books_api.callback(callback_request(), code="abc", state=sign_state(f"books~{world.org}~{world.owner_uid}"), error=None)
    out = await books_api.status(organization_id=world.org, current_user=world.owner)
    assert out["needs_org_choice"] is True and out["connected"] is False and fake_fetch == []

    listing = await books_api.list_books_orgs(organization_id=world.org, current_user=world.owner)
    assert [o["name"] for o in listing["organizations"]] == ["SJS Website TEST", "TEST FREE"]
    chosen = await books_api.select_books_org(books_api.SelectOrg(books_org_id="60021603750"), organization_id=world.org, current_user=world.owner)
    assert chosen["connected"] is True and chosen["books_org"]["name"] == "SJS Website TEST"
    await asyncio.gather(*list(books_api._background))
    assert fake_fetch == [("60021603750", 4)]
    with pytest.raises(HTTPException) as e:
        await books_api.select_books_org(books_api.SelectOrg(books_org_id="123"), organization_id=world.org, current_user=world.owner)
    assert e.value.status_code == 400


async def test_callback_rejects_forged_state_and_non_owners(world, monkeypatch):
    patch_zoho_signin(monkeypatch, [{"organization_id": 1, "name": "X", "currency_code": "INR"}])
    for state in (None, "garbage", sign_state("plain-user-id"), sign_state(f"zoho~{world.org}~{world.owner_uid}")):
        resp = await books_api.callback(callback_request(), code="abc", state=state, error=None)
        assert "status=error" in resp.headers["location"]
    employee = sign_state(f"books~{world.org}~emp-uid")
    resp = await books_api.callback(callback_request(), code="abc", state=employee, error=None)
    assert "status=error" in resp.headers["location"]
    resp = await books_api.callback(callback_request(), code=None, state=sign_state(f"books~{world.org}~{world.owner_uid}"), error="access_denied")
    assert "status=error" in resp.headers["location"]
    assert world.db.books_connections.count_documents({}) == 0


async def test_callback_when_zoho_refuses_the_code_connects_nothing(world, monkeypatch):
    async def refuse(code, redirect_uri):
        raise books.BooksAuthError("Zoho did not accept the sign-in (invalid_code)")

    monkeypatch.setattr(books_api.books, "exchange_code", refuse)
    resp = await books_api.callback(callback_request(), code="abc", state=sign_state(f"books~{world.org}~{world.owner_uid}"), error=None)
    assert "status=error" in resp.headers["location"] and world.db.books_connections.count_documents({}) == 0


async def test_refresh_button_has_a_cooldown(world, fake_fetch):
    connect(world)
    assert (await books_api.sync_now(organization_id=world.org, current_user=world.owner))["fetched_at"]
    with pytest.raises(HTTPException) as e:
        await books_api.sync_now(organization_id=world.org, current_user=world.owner)
    assert e.value.status_code == 429 and len(fake_fetch) == 1


async def test_opening_the_dashboard_with_old_figures_refreshes_behind_it(world, fake_fetch):
    connect(world)
    world.db.books_snapshots.insert_one({
        "organization_id": world.org, "fetched_at": datetime.utcnow() - timedelta(hours=3),
        "last_attempt_at": datetime.utcnow() - timedelta(hours=3), "data": {"receivables": {"total": 1}},
    })
    out = await books_api.snapshot(organization_id=world.org, current_user=world.owner)
    assert out["stale"] is True and out["refreshing"] is True
    assert out["snapshot"]["receivables"]["total"] == 1, "old figures are shown while the refresh runs"
    await asyncio.gather(*list(books_api._background))
    fresh = await books_api.snapshot(organization_id=world.org, current_user=world.owner)
    assert fresh["stale"] is False and fresh["snapshot"]["receivables"]["total"] == 2000
    assert len(fake_fetch) == 1, "a fresh snapshot must not trigger another refresh"


async def test_choosing_another_organization_drops_the_old_figures(world, monkeypatch, fake_fetch):
    connect(world)
    world.db.books_snapshots.insert_one({"organization_id": world.org, "fetched_at": datetime.utcnow(), "data": {"receivables": {"total": 777}}})
    # an answer given about the previous books ("always use Zoho Books") must not carry over to the new ones
    world.db.finance_choices.insert_one({"organization_id": world.org, "metric": "revenue", "choice": "books", "scope": "always"})
    world.db.finance_choices.insert_one({"organization_id": "another-org", "metric": "revenue", "choice": "books", "scope": "always"})

    async def list_orgs(self):
        return [{"organization_id": 60031174985, "name": "TEST FREE", "currency_code": "INR"}]

    monkeypatch.setattr(books_api.books.BooksClient, "organizations", list_orgs)
    await books_api.select_books_org(books_api.SelectOrg(books_org_id="60031174985"), organization_id=world.org, current_user=world.owner)
    await asyncio.gather(*list(books_api._background))
    assert world.db.books_snapshots.find_one({"organization_id": world.org})["data"]["receivables"]["total"] == 2000
    assert world.db.finance_choices.count_documents({"organization_id": world.org}) == 0
    assert world.db.finance_choices.count_documents({"organization_id": "another-org"}) == 1, "other companies' answers are untouched"


async def test_disconnect_removes_the_connection_the_figures_and_asks_zoho_to_revoke(world, fake_fetch, monkeypatch):
    connect(world)
    await books_sync.sync_org(world.db, world.org, today=TODAY)
    world.db.finance_choices.insert_one({"organization_id": world.org, "metric": "revenue", "choice": "books", "scope": "always"})
    revoked = []

    async def revoke(token):
        revoked.append(token)

    monkeypatch.setattr(books_api.books, "revoke", revoke)
    assert await books_api.disconnect(organization_id=world.org, current_user=world.owner) == {"disconnected": True}
    assert revoked == ["ref-token-1"]
    assert world.db.books_connections.count_documents({}) == 0 and world.db.books_snapshots.count_documents({}) == 0
    assert world.db.finance_choices.count_documents({"organization_id": world.org}) == 0
    out = await books_api.status(organization_id=world.org, current_user=world.owner)
    assert out["connected"] is False and out["configured"] is True


async def test_another_organizations_connection_is_never_shown(world):
    other = str(ObjectId())
    world.db.books_connections.insert_one({"organization_id": other, "books_org_id": "9", "books_org_name": "Other Co", "status": "connected"})
    out = await books_api.status(organization_id=world.org, current_user=world.owner)
    assert out["connected"] is False and out["books_org"] is None



async def test_fetch_raw_records_how_far_back_a_cut_off_list_reaches(zoho, monkeypatch):
    async def fake_list_all(self, path, key, max_pages=5, **params):
        if path == "/expenses":
            return [{"date": "2026-11-20"}, {"date": "2026-09-12"}, {"date": "not a date"}, {"date": "2026-10-03"}], True   # cut off
        if path == "/bills":
            return [{"date": "2026-11-01"}], False                                                                    # read in full
        if path == "/customerpayments":
            return [{"amount": 1}], True                                                                              # cut off, no dates
        return [], False

    monkeypatch.setattr(books.BooksClient, "list_all", fake_list_all)
    raw, _ = await books.fetch_raw(books.BooksClient("t", "1"), TODAY, 4)
    assert set(raw["truncated"]) == {"expenses", "collections"}
    assert raw["oldest_fetched"] == {"expenses": "2026-09-12", "collections": None}
    s = build_snapshot(raw, TODAY, "INR", 4)
    assert s["coverage"] == {"collections": None, "expenses": "2026-10-01"}
