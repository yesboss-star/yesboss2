"""Financial Metrics cards: the Zoho Books insight cards, the uploaded-file comparison, the owner's choices, owner-only routes."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import HTTPException

import app.api.finance_overview as api
from app.core.books_snapshot import build_snapshot
import app.api.strategy_chat as chat_api
from app.core import books_sync
from app.core.finance_auto import forget_file_figures
from app.core.finance_cards import build_file_section, build_insights, build_overview, compare, decided_choice

TODAY = date(2026, 11, 23)


def raw(**over):
    data = {
        "invoices_unpaid": [
            {"customer_name": "Acme", "balance": "150000", "due_date": "2026-11-30", "status": "sent", "currency_code": "INR"},
        ],
        "invoices_year": [
            {"customer_name": "Acme", "date": "2026-11-05", "total": "300000", "status": "sent", "currency_code": "INR"},
            {"customer_name": "Beta", "date": "2026-11-12", "total": "100000", "status": "paid", "currency_code": "INR"},
            {"customer_name": "Acme", "date": "2026-10-20", "total": "200000", "status": "paid", "currency_code": "INR"},
            {"customer_name": "Acme", "date": "2026-09-10", "total": "150000", "status": "paid", "currency_code": "INR"},
            {"customer_name": "Acme", "date": "2025-11-10", "total": "200000", "status": "paid", "currency_code": "INR"},
        ],
        "bills": [   # dated early in the year so they do not change this or the last three months' spending
            {"vendor_name": "V1", "total": "50000", "balance": "50000", "date": "2026-01-05", "due_date": "2026-11-25", "status": "open"},
            {"vendor_name": "V2", "total": "120000", "balance": "120000", "date": "2026-01-05", "due_date": "2026-12-15", "status": "open"},
            {"vendor_name": "V3", "total": "30000", "balance": "30000", "date": "2026-01-05", "due_date": "2026-11-01", "status": "overdue"},
            {"vendor_name": "V4", "total": "999", "balance": "999", "date": "2026-01-05", "due_date": "2027-03-01", "status": "open"},  # beyond 30 days
        ],
        "payments": [{"amount": 100000, "date": "2026-11-10"}, {"amount": 150000, "date": "2026-10-10"}, {"amount": 100000, "date": "2026-09-30"}],
        "expenses": [
            {"account_name": "Travel", "total": 60000, "date": "2026-11-09"}, {"account_name": "Rent", "total": 40000, "date": "2026-11-01"},
            {"account_name": "Travel", "total": 30000, "date": "2026-10-09"}, {"account_name": "Rent", "total": 40000, "date": "2026-10-01"},
            {"account_name": "Other", "total": 30000, "date": "2026-10-15"},
            {"account_name": "Rent", "total": 100000, "date": "2026-09-01"}, {"account_name": "Rent", "total": 100000, "date": "2026-08-01"},
        ],
        "bank_accounts": [{"account_name": "HDFC", "account_type": "bank", "balance": 450000, "is_active": True}],
        "truncated": [],
    }
    data.update(over)
    return data


def snap(**over):
    return build_snapshot(raw(**over), TODAY, "INR", 4)


def by_id(cards):
    return {c["id"]: c for c in cards}


# ============================================================================================ snapshot additions
def test_snapshot_carries_the_new_figures():
    s = snap()
    assert s["payables"]["overdue_total"] == 30000 and s["payables"]["due_next_7"] == 50000
    assert s["payables"]["due_next_30"] == 170000 and s["payables"]["due_next_30_count"] == 2   # the 2027 bill is not in it
    assert s["sales"]["last_90_days"] == 750000 and s["collections"]["last_90_days"] == 350000
    assert s["sales"]["last_12_months"] == 750000, "November 2025 is more than 12 months back"
    assert s["sales"]["top_customers"][0] == {"customer": "Acme", "amount": 650000}
    assert list(s["monthly"])[0] == "2025-11" and list(s["monthly"])[-1] == "2026-11" and len(s["monthly"]) == 13
    assert s["monthly"]["2025-11"]["invoiced"] == 200000
    cats = {c["category"]: c["amount"] for c in s["expenses"]["categories_this_month"]}
    assert cats == {"Travel": 60000, "Rent": 40000}
    assert {c["category"] for c in s["expenses"]["categories_last_month"]} == {"Travel", "Rent", "Other"}


# ============================================================================================ insight cards
def test_cash_runway_is_cash_over_average_spend_of_the_last_three_full_months():
    cards, _ = build_insights(snap(), TODAY)
    runway = by_id(cards)["runway"]
    assert runway["headline"] == {"kind": "months", "value": 4.5}, "450000 / (100000 average of Aug, Sep, Oct)"
    assert runway["tone"] == "warn"


def test_runway_with_no_cash_says_so_and_without_history_is_left_out():
    cards, summary = build_insights(snap(bank_accounts=[{"account_name": "HDFC", "account_type": "bank", "balance": -5000, "is_active": True}]), TODAY)
    assert by_id(cards)["runway"]["headline"]["text"] == "No cash to measure" and "below zero" in summary
    cards, _ = build_insights(snap(expenses=[]), TODAY)
    assert "runway" not in by_id(cards), "no spending history, so no runway is invented"


def test_bills_due_next_to_cash():
    card = by_id(build_insights(snap(), TODAY)[0])["bills_due"]
    assert card["headline"]["value"] == 200000                       # 30000 overdue + 170000 due within 30 days
    amounts = {line["label"]: line["value"] for line in card["lines"]}
    assert amounts["Due in the next 7 days"] == 50000 and amounts["Cash now"] == 450000
    assert card["tone"] == "good" and "covers" in card["foot"]
    poor = by_id(build_insights(snap(bank_accounts=[{"account_name": "HDFC", "account_type": "bank", "balance": 1000, "is_active": True}]), TODAY)[0])["bills_due"]
    assert poor["tone"] == "bad" and "short" in poor["foot"]


def test_days_to_get_paid_is_an_estimate_from_open_invoices_and_ninety_days_of_sales():
    card = by_id(build_insights(snap(), TODAY)[0])["days_to_get_paid"]
    assert card["headline"] == {"kind": "days", "value": 18}         # 150000 / 750000 * 90
    assert card["lines"][0]["value"] == 46.7 and card["tone"] == "good" and "Estimate" in card["foot"]
    assert "days_to_get_paid" not in by_id(build_insights(snap(invoices_year=[], invoices_unpaid=[]), TODAY)[0])


def test_one_big_customer_is_flagged():
    cards, summary = build_insights(snap(), TODAY)
    card = by_id(cards)["top_customers"]
    assert card["headline"]["text"] == "Acme, 87%" and card["tone"] == "bad" and "Over 40%" in card["foot"]
    assert "Acme is 87%" in summary
    spread = [{"customer_name": f"C{i}", "date": "2026-11-05", "total": "1000", "status": "paid", "currency_code": "INR"} for i in range(10)]
    assert by_id(build_insights(snap(invoices_year=spread), TODAY)[0])["top_customers"]["tone"] == "good"


def test_month_card_compares_with_last_month_and_the_same_month_last_year():
    card = by_id(build_insights(snap(), TODAY)[0])["month_compare"]
    assert card["title"] == "Sales, November so far" and card["headline"]["value"] == 400000
    lines = {line["label"]: line for line in card["lines"]}
    assert lines["Sales vs Oct 2026"]["value"] == 100.0 and lines["Sales vs Nov 2025"]["value"] == 100.0
    assert lines["Spending vs Oct 2026"]["value"] == 0.0
    no_past = by_id(build_insights(snap(invoices_year=raw()["invoices_year"][:2]), TODAY)[0])["month_compare"]
    assert {line["label"]: line for line in no_past["lines"]}["Sales vs Nov 2025"]["text"] == "no sales then"


def test_expense_jumps_names_the_category_that_rose_and_ignores_normal_months():
    cards, summary = build_insights(snap(), TODAY)
    jumps = by_id(cards)["expense_jumps"]
    assert jumps["headline"]["text"] == "Travel +100%" and jumps["lines"][0]["prev"] == 30000
    assert "Travel spending is up 100%" in summary
    calm = [{"account_name": "Rent", "total": 40000, "date": "2026-11-01"}, {"account_name": "Rent", "total": 40000, "date": "2026-10-01"}]
    card = by_id(build_insights(snap(expenses=calm), TODAY)[0])["expense_jumps"]
    assert card["headline"]["text"] == "No sudden jumps" and card["tone"] == "good"


def test_a_new_category_counts_as_a_jump():
    new = [{"account_name": "Rent", "total": 40000, "date": "2026-11-01"}, {"account_name": "Legal", "total": 50000, "date": "2026-11-04"},
           {"account_name": "Rent", "total": 40000, "date": "2026-10-01"}]
    assert by_id(build_insights(snap(expenses=new), TODAY)[0])["expense_jumps"]["headline"]["text"] == "Legal (new)"


def test_summary_has_at_most_three_sentences():
    _, summary = build_insights(snap(), TODAY)
    assert len(summary.split(". ")) <= 3 and summary.startswith("Cash covers about 4.5 months")


# ============================================================================================ file vs Zoho Books
def record(metrics=None, **over):
    base = {"_id": ObjectId(), "filename": "Q3.xlsx", "extracted_at": datetime(2026, 11, 12), "metrics": {
        "document_type": "pnl", "period": {"start": "2026-10-01", "end": "2026-10-31"},
        "revenue": {"value": 200000, "currency": "INR"}, "expenses": {"value": 100000, "currency": "INR"},
        "net_profit": {"value": 100000, "currency": "INR"},
    }}
    if metrics is not None:
        base["metrics"] = {**base["metrics"], **metrics}
    base.update(over)
    return base


def section(rec, choices=None, **over):
    return build_file_section(snap(**over), rec, choices or {}, TODAY)


def test_matching_figures_raise_no_question():
    out = section(record())
    assert out["questions"] == []
    cards = by_id(out["cards"])
    assert cards["file_revenue"]["source"] == "both" and "agree" in cards["file_revenue"]["foot"]
    assert cards["file_revenue"]["headline"]["value"] == 200000


def test_figures_that_differ_ask_the_owner_and_show_zoho_books_meanwhile():
    out = section(record({"revenue": {"value": 230000, "currency": "INR"}}))
    q = out["questions"][0]
    assert q["metric"] == "revenue" and q["state"] == "differs"
    assert q["books"]["value"] == 200000 and q["file"]["value"] == 230000 and q["file"]["label"] == "Q3.xlsx (12 Nov)"
    assert [o["choice"] for o in q["options"]] == ["books", "file", "both"]
    card = by_id(out["cards"])["file_revenue"]
    assert card["badge"] == "Needs your choice" and card["headline"]["value"] == 200000 and card["source"] == "books"


@pytest.mark.parametrize("period,why", [
    ({"start": None, "end": None}, "does not say which period"),
    ({"start": "2026-10-05", "end": "2026-10-31"}, "whole months"),
    ({"start": "2025-06-01", "end": "2025-12-31"}, "only part of the period"),     # starts before Books' 13 months, ends inside them
    ({"start": "2026-10-01", "end": "2026-12-31"}, "only part of the period"),     # runs into the future
])
def test_when_it_is_not_clear_the_figures_describe_the_same_period_it_asks(period, why):
    questions = section(record({"period": period}))["questions"]
    assert {q["metric"] for q in questions} == {"revenue", "expenses", "net_profit"}
    assert all(q["state"] == "unclear" and why in q["reason"] and q["books"]["value"] is None for q in questions)


def test_a_period_wholly_before_zoho_books_history_is_just_shown_not_asked_about():
    out = section(record({"period": {"start": "2023-04-01", "end": "2024-03-31"}}))
    assert out["questions"] == []
    card = by_id(out["cards"])["file_revenue"]
    assert card["source"] == "file" and "Apr 2023 to Mar 2024" in card["title"]


def test_a_different_currency_is_always_asked_about():
    out = section(record({"revenue": {"value": 200000, "currency": "USD"}}))
    q = out["questions"][0]
    assert q["state"] == "unclear" and "USD" in q["reason"]
    # equal-looking numbers in two currencies are not "the same": both are shown, each with its own currency
    assert q["books"] == {"label": "Zoho Books (live)", "value": 200000, "currency": "INR"}
    assert q["file"]["value"] == 200000 and q["file"]["currency"] == "USD"
    both = {"revenue": {"choice": "both", "scope": "always"}}
    lines = by_id(section(record({"revenue": {"value": 200000, "currency": "USD"}}), both)["cards"])["file_revenue"]["lines"]
    assert [line["currency"] for line in lines] == ["INR", "USD"]


def test_a_truncated_zoho_list_is_never_trusted_for_a_comparison():
    out = section(record(), truncated=["sales"])
    assert {q["metric"] for q in out["questions"]} == {"revenue", "net_profit"}, "expenses were read in full"


def test_the_owners_answers():
    rec = record({"revenue": {"value": 230000, "currency": "INR"}})
    key = str(rec["_id"])
    always_books = {"revenue": {"choice": "books", "scope": "always", "file_key": "older-file"}}
    out = section(rec, always_books)
    assert out["questions"] == [] and by_id(out["cards"])["file_revenue"]["headline"]["value"] == 200000
    assert "you chose it" in by_id(out["cards"])["file_revenue"]["foot"]

    file_choice = {"revenue": {"choice": "file", "scope": "this_file", "file_key": key}}
    card = by_id(section(rec, file_choice)["cards"])["file_revenue"]
    assert card["headline"]["value"] == 230000 and card["source"] == "file" and card["can_change"] is True

    both = {"revenue": {"choice": "both", "scope": "this_file", "file_key": key}}
    card = by_id(section(rec, both)["cards"])["file_revenue"]
    assert [line["value"] for line in card["lines"]] == [200000, 230000]

    # an answer given for an older file does not carry over to a new file that clashes
    stale = {"revenue": {"choice": "file", "scope": "this_file", "file_key": "an-older-file"}}
    assert section(rec, stale)["questions"][0]["metric"] == "revenue"
    assert decided_choice({"revenue": {"choice": "nonsense", "scope": "always"}}, "revenue", key) is None


def test_other_figures_in_the_file_are_listed_without_a_comparison():
    rec = record({"gross_profit": {"value": 90000, "currency": "INR"}, "burn_rate": {"value": 70000, "currency": "INR"}, "profit_margin_pct": 50.0})
    extras = by_id(section(rec)["cards"])["file_extras"]
    assert [line["label"] for line in extras["lines"]] == ["Gross profit", "Burn rate", "Profit margin"]


def test_no_file_or_no_books_gives_no_file_section():
    assert build_file_section(snap(), None, {}, TODAY) is None
    assert build_overview(None, record(), {}, TODAY) == {"available": False, "currency": None, "summary": None, "cards": [], "file": None}
    assert compare(snap(), "revenue", 1.0, None, None, None, TODAY)["state"] == "unclear"


# ============================================================================================ routes
def person(uid, email, claims=None):
    return SimpleNamespace(id=uid, uid=uid, email=email, custom_claims=claims or {})


@pytest.fixture
def world(offline_db):
    offline_db.owner = person(offline_db.owner_uid, offline_db.owner_email, {"role": "owner"})
    offline_db.emp_user = person("emp-uid", offline_db.emp)
    return offline_db


def store(w, rec=None, data=None):
    w.db.books_snapshots.insert_one({"organization_id": w.org, "data": data or snap(), "fetched_at": datetime.utcnow()})
    if rec is not None:
        w.db.financial_metrics.insert_one({**rec, "organization_id": w.org})


async def test_overview_is_owner_only(world):
    store(world)
    assert (await api.overview(organization_id=world.org, current_user=world.owner))["available"] is True
    with pytest.raises(HTTPException) as e:
        await api.overview(organization_id=world.org, current_user=world.emp_user)
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        await api.overview(organization_id=None, current_user=world.owner)
    assert e.value.status_code == 400


async def test_overview_without_books_says_not_available(world):
    assert (await api.overview(organization_id=world.org, current_user=world.owner))["available"] is False


async def test_saving_and_clearing_a_choice_changes_the_cards(world):
    store(world, record({"revenue": {"value": 230000, "currency": "INR"}}))
    out = await api.overview(organization_id=world.org, current_user=world.owner)
    assert [q["metric"] for q in out["file"]["questions"]] == ["revenue"]

    out = await api.save_choice(api.Choice(metric="revenue", choice="file", scope="this_file"), organization_id=world.org, current_user=world.owner)
    assert out["file"]["questions"] == []
    saved = world.db.finance_choices.find_one({"organization_id": world.org, "metric": "revenue"})
    assert saved["choice"] == "file" and saved["decided_by"] == world.owner_uid

    out = await api.clear_choice("revenue", organization_id=world.org, current_user=world.owner)
    assert [q["metric"] for q in out["file"]["questions"]] == ["revenue"], "after clearing, the owner is asked again"


async def test_choices_are_validated_and_owner_only(world):
    store(world, record())
    for bad in (api.Choice(metric="cash", choice="books", scope="always"), api.Choice(metric="revenue", choice="mix", scope="always"),
                api.Choice(metric="revenue", choice="books", scope="forever")):
        with pytest.raises(HTTPException) as e:
            await api.save_choice(bad, organization_id=world.org, current_user=world.owner)
        assert e.value.status_code == 400
    with pytest.raises(HTTPException) as e:
        await api.save_choice(api.Choice(metric="revenue", choice="books", scope="always"), organization_id=world.org, current_user=world.emp_user)
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        await api.clear_choice("revenue", organization_id=world.org, current_user=world.emp_user)
    assert e.value.status_code == 403


async def test_a_file_specific_choice_needs_a_file(world):
    store(world)
    with pytest.raises(HTTPException) as e:
        await api.save_choice(api.Choice(metric="revenue", choice="file", scope="this_file"), organization_id=world.org, current_user=world.owner)
    assert e.value.status_code == 409


# ============================================================================================ snapshots from older code
def test_a_snapshot_from_older_code_gets_no_cards_and_is_refreshed_at_once():
    old = snap()
    del old["schema"], old["monthly"]
    old["payables"].pop("due_next_30"), old["payables"].pop("due_next_7")   # what an old snapshot really looks like
    out = build_overview({"data": old}, None, {}, TODAY)
    assert out == {"available": False, "currency": None, "summary": None, "cards": [], "file": None},         "missing figures must not be read as zero (a bills card saying nothing is due)"
    two = snap()
    two["schema"] = 2        # the previous version, which did not record how far back cut-off lists reach
    assert build_overview({"data": two}, None, {}, TODAY)["available"] is False
    fresh = datetime.utcnow()
    assert books_sync.is_stale({"data": two, "fetched_at": fresh}) is True
    assert books_sync.is_stale({"data": old, "fetched_at": fresh}) is True, "an old-format snapshot is refreshed now, not after 30 minutes"
    assert books_sync.is_stale({"data": snap(), "fetched_at": fresh}) is False
    assert books_sync.is_stale({"data": snap(), "fetched_at": fresh - timedelta(hours=2)}) is True
    assert build_overview({"data": snap()}, None, {}, TODAY)["available"] is True


# ============================================================================================ small fixes
def test_only_an_answered_card_can_be_changed():
    rec = record({"revenue": {"value": 230000, "currency": "INR"}})
    key = str(rec["_id"])
    pending = by_id(build_file_section(snap(), rec, {}, TODAY)["cards"])
    assert "can_change" not in pending["file_revenue"], "an open question already has its buttons"
    assert "can_change" not in pending["file_expenses"] and "can_change" not in pending["file_net_profit"]
    answered = by_id(build_file_section(snap(), rec, {"revenue": {"choice": "file", "scope": "this_file", "file_key": key}}, TODAY)["cards"])
    assert answered["file_revenue"]["can_change"] is True


def test_exactly_zero_cash_is_not_called_below_zero():
    def summary(balance):
        accounts = [{"account_name": "HDFC", "account_type": "bank", "balance": balance, "is_active": True}]
        return build_insights(snap(bank_accounts=accounts), TODAY)[1]
    assert summary(-5000).startswith("Cash is below zero")
    assert summary(0).startswith("There is no cash")


async def test_an_answer_for_an_older_file_is_not_saved_against_a_newer_one(world):
    old = record({"revenue": {"value": 230000, "currency": "INR"}}, extracted_at=datetime(2026, 11, 1))
    new = record({"revenue": {"value": 250000, "currency": "INR"}}, extracted_at=datetime(2026, 11, 20))
    store(world, old)
    world.db.financial_metrics.insert_one({**new, "organization_id": world.org})
    shown = str(old["_id"])   # the owner was looking at the older file's question when the newer file arrived
    with pytest.raises(HTTPException) as e:
        await api.save_choice(api.Choice(metric="revenue", choice="file", scope="this_file", file_key=shown), organization_id=world.org, current_user=world.owner)
    assert e.value.status_code == 409 and "newer file" in e.value.detail
    assert world.db.finance_choices.count_documents({}) == 0

    out = await api.save_choice(api.Choice(metric="revenue", choice="file", scope="this_file", file_key=str(new["_id"])), organization_id=world.org, current_user=world.owner)
    assert out["file"]["questions"] == []
    assert world.db.finance_choices.find_one({})["file_key"] == str(new["_id"])


# ============================================================================================ deleting a file
def seed_two_files(w):
    gone = {**record(), "organization_id": w.org, "file_id": "file-gone"}
    kept = {**record(), "organization_id": w.org, "file_id": "file-kept"}
    other_org = {**record(), "organization_id": "someone-else", "file_id": "file-gone"}    # same id in another company: untouched
    for r in (gone, kept, other_org):
        r["_id"] = ObjectId()
        w.db.financial_metrics.insert_one(r)
    for choice in (
        {"metric": "revenue", "choice": "file", "scope": "this_file", "file_key": str(gone["_id"])},
        {"metric": "expenses", "choice": "books", "scope": "always", "file_key": str(gone["_id"])},
        {"metric": "net_profit", "choice": "file", "scope": "this_file", "file_key": str(kept["_id"])},
    ):
        w.db.finance_choices.insert_one({"organization_id": w.org, **choice})
    return gone, kept, other_org


def test_forgetting_a_file_removes_its_figures_and_only_the_answers_about_that_file(world):
    gone, kept, other_org = seed_two_files(world)
    assert forget_file_figures(world.db, world.org, "file-gone") == 1
    left = {r["file_id"] + "@" + r["organization_id"] for r in world.db.financial_metrics.find({})}
    assert left == {f"file-kept@{world.org}", "file-gone@someone-else"}
    assert {c["metric"] for c in world.db.finance_choices.find({})} == {"expenses", "net_profit"},         "an \"always\" answer is not about a file, and another file's answer stays"
    assert forget_file_figures(world.db, world.org, "file-gone") == 0 and forget_file_figures(world.db, world.org, None) == 0


async def test_deleting_a_file_in_the_app_removes_the_figures_read_from_it(world, monkeypatch):
    async def no_memory(file_id):
        return None

    monkeypatch.setattr("app.core.memory.aforget_document", no_memory)
    seed_two_files(world)
    world.db.documents.insert_one({"file_id": "file-gone", "org_id": world.org, "user_id": "u", "filename": "TEST.txt", "file_path": ""})
    out = await chat_api.delete_file("file-gone", organization_id=world.org, current_user=world.owner)
    assert out["success"] is True
    assert world.db.documents.count_documents({"file_id": "file-gone"}) == 0
    assert world.db.financial_metrics.count_documents({"file_id": "file-gone", "organization_id": world.org}) == 0
    assert world.db.financial_metrics.count_documents({"file_id": "file-kept"}) == 1

    # the dashboard no longer has a file section or a question for the deleted file
    store(world)   # a Zoho Books snapshot, so the overview is available
    overview = await api.overview(organization_id=world.org, current_user=world.owner)
    assert overview["available"] is True and overview["file"] is not None and overview["file"]["filename"] == "Q3.xlsx"
    world.db.financial_metrics.delete_many({"organization_id": world.org})
    assert (await api.overview(organization_id=world.org, current_user=world.owner))["file"] is None


# ============================================================================================ cut-off lists
CUT = dict(truncated=["expenses", "payables"], oldest_fetched={"expenses": "2026-09-12", "payables": "2026-09-20"})


def test_a_cut_off_list_records_the_first_month_it_is_complete_from():
    s = snap(**CUT)
    assert s["coverage"] == {"expenses": "2026-10-01", "payables": "2026-10-01"}, "the oldest row's own month may be missing days"
    assert snap()["coverage"] == {}, "a list read in full needs no coverage"
    assert snap(truncated=["expenses"])["coverage"] == {"expenses": None}, "no dated rows: unknown, so not trusted"


def test_a_recent_period_is_compared_even_when_the_list_was_cut_off_further_back():
    # October is complete (the lists reach back to September), so the file's October figures can be compared
    out = section(record({"expenses": {"value": 100000, "currency": "INR"}}), **CUT)
    assert "expenses" not in {q["metric"] for q in out["questions"]}
    assert by_id(out["cards"])["file_expenses"]["source"] == "both", "Zoho Books and the file agree: no question"


def test_a_period_older_than_the_list_reaches_is_still_asked_about_and_says_why():
    old = record({"period": {"start": "2026-08-01", "end": "2026-08-31"}, "expenses": {"value": 1, "currency": "INR"}})
    q = [q for q in section(old, **CUT)["questions"] if q["metric"] == "expenses"][0]
    assert q["state"] == "unclear" and "read in full only from Oct 2026" in q["reason"]


def test_cut_off_without_a_known_reach_stays_cautious():
    out = section(record(), truncated=["expenses", "payables"])      # old behaviour: no coverage recorded
    assert {q["metric"] for q in out["questions"]} >= {"expenses", "net_profit"}


def test_spending_also_depends_on_the_bills_list():
    # expenses were read in full, but the bills list was cut off before October: October spending is not trustworthy
    out = section(record(), truncated=["payables"], oldest_fetched={"payables": "2026-10-20"})
    assert "expenses" in {q["metric"] for q in out["questions"]}


def test_cards_that_compare_months_only_use_months_read_in_full():
    cards = by_id(build_insights(snap(**CUT), TODAY)[0])
    assert cards["runway"]["foot"] == "Zoho Books · average of the last 1 full month", "September and August are not fully read"
    assert cards["runway"]["headline"]["value"] == 4.5          # 450000 / October's 100000
    far = by_id(build_insights(snap(truncated=["expenses", "payables"], oldest_fetched={"expenses": "2026-11-10", "payables": "2026-11-10"}), TODAY)[0])
    assert "runway" not in far, "no complete month at all: no average is invented"
    assert "expense_jumps" not in far, "last month's categories are not complete, so no jump is claimed"
    lines = {line["label"]: line for line in far["month_compare"]["lines"]}
    assert lines["Spending vs Oct 2026"]["text"] == "not fully read from Zoho Books"
    assert lines["Sales vs Oct 2026"]["kind"] == "percent", "sales were read in full"
