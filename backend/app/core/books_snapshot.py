"""Turns raw Zoho Books lists into the figures shown on the owner's executive dashboard.

Pure functions only (no network, no database), so every number can be tested with made-up Zoho responses.

Rules this module keeps:
* Nothing is invented. A section with no data comes out empty/zero and says so in `notes`; a list that was cut
  at the page limit is named in `truncated` so the dashboard can say "partial".
* Only amounts in the organization's own currency are added up. Anything in another currency is counted in
  `other_currency` per section and left out of the totals, never converted with a guessed rate.
* Profit here is "invoiced sales minus expenses and bills". That is an approximation of the accountant's P&L (which
  also has opening balances, journals, tax, depreciation...), and it is labelled that way in the output.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

# Bumped whenever the stored snapshot gains figures the dashboard cards rely on. A snapshot saved by older code
# (no "schema", or a smaller number) is refreshed at once and is not used for the cards, so a missing figure is never read as zero.
SNAPSHOT_SCHEMA = 3   # 3: records how far back each cut-off list was read ("coverage")

IGNORED_STATUSES = {"draft", "void"}
CASH_ACCOUNT_TYPES = {"bank", "cash"}

_MONTH_NAMES = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}


def num(value: Any) -> float:
    """Zoho sends many amounts as strings ("1250.00"). Anything unreadable counts as 0."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def parse_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def shift_month(d: date, months: int) -> date:
    """The first day of the month `months` away from d's month."""
    index = d.year * 12 + (d.month - 1) + months
    return date(index // 12, index % 12 + 1, 1)


def normalize_fy_month(value: Any, currency: str | None = None) -> int:
    """The month (1-12) the financial year starts in.

    Zoho sends it as a month name ("april") or a number counted from 0 (0 = January). When it sends nothing usable
    the Indian default (April) is used for INR and January otherwise."""
    if isinstance(value, str):
        text = value.strip().lower()
        if text in _MONTH_NAMES:
            return _MONTH_NAMES[text]
        if text.isdigit():
            value = int(text)
    if isinstance(value, bool):
        value = None
    if isinstance(value, int) and 0 <= value <= 11:
        return value + 1
    return 4 if (currency or "").upper() == "INR" else 1


def fy_start(today: date, start_month: int) -> date:
    year = today.year if today.month >= start_month else today.year - 1
    return date(year, start_month, 1)


def _usable(item: dict[str, Any], currency: str | None, counters: dict[str, int], section: str) -> bool:
    """False for drafts/voids and for other currencies (which are counted, not added)."""
    if str(item.get("status") or "").lower() in IGNORED_STATUSES:
        return False
    code = str(item.get("currency_code") or "").upper()
    if currency and code and code != currency.upper():
        counters[section] = counters.get(section, 0) + 1
        return False
    return True


def _months_back(today: date, count: int) -> list[str]:
    first = shift_month(today, -(count - 1))
    return [month_key(shift_month(first, i)) for i in range(count)]


def _sum_by_month(rows: list[tuple[date | None, float]]) -> dict[str, float]:
    out: dict[str, float] = defaultdict(float)
    for d, amount in rows:
        if d is not None:
            out[month_key(d)] += amount
    return out


def _r(value: float) -> float:
    return round(value + 0.0, 2)


def build_snapshot(raw: dict[str, Any], today: date, currency: str | None, fy_month: int) -> dict[str, Any]:
    """`raw` holds the Zoho lists: invoices_unpaid, invoices_year, bills, payments, expenses, bank_accounts
    (each a list of dicts) and `truncated` (names of lists that hit the page limit)."""
    other_currency: dict[str, int] = {}
    notes: list[str] = []
    this_month = month_key(today)
    last_month = month_key(shift_month(today, -1))
    fy_first = fy_start(today, fy_month)

    # ---- money owed to the company --------------------------------------------------------------
    aging = {"not_due": 0.0, "d1_30": 0.0, "d31_60": 0.0, "d61_90": 0.0, "d90_plus": 0.0}
    by_customer: dict[str, float] = defaultdict(float)
    recv_total = overdue_total = 0.0
    recv_count = overdue_count = 0
    for inv in raw.get("invoices_unpaid") or []:
        if not _usable(inv, currency, other_currency, "receivables"):
            continue
        balance = num(inv.get("balance"))
        if balance <= 0:
            continue
        recv_total += balance
        recv_count += 1
        due = parse_date(inv.get("due_date"))
        late = (today - due).days if due else 0
        if due is None or late <= 0:
            aging["not_due"] += balance
            continue
        overdue_total += balance
        overdue_count += 1
        by_customer[str(inv.get("customer_name") or "Unknown customer")] += balance
        key = "d1_30" if late <= 30 else "d31_60" if late <= 60 else "d61_90" if late <= 90 else "d90_plus"
        aging[key] += balance
    top_overdue = sorted(by_customer.items(), key=lambda kv: kv[1], reverse=True)[:5]

    # ---- money the company owes -----------------------------------------------------------------
    pay_total = pay_overdue = 0.0
    pay_count = pay_overdue_count = 0
    due_7 = due_30 = 0.0                 # still to fall due: today up to 7 / 30 days ahead (30 includes the 7)
    due_7_count = due_30_count = 0
    for bill in raw.get("bills") or []:
        if not _usable(bill, currency, other_currency, "payables"):
            continue
        balance = num(bill.get("balance"))
        if balance <= 0 or str(bill.get("status") or "").lower() == "paid":
            continue
        pay_total += balance
        pay_count += 1
        due = parse_date(bill.get("due_date"))
        if due is not None and due < today:
            pay_overdue += balance
            pay_overdue_count += 1
        elif due is not None:
            ahead = (due - today).days
            if ahead <= 30:
                due_30 += balance
                due_30_count += 1
            if ahead <= 7:
                due_7 += balance
                due_7_count += 1

    # ---- sales, collections, costs, by month ----------------------------------------------------
    invoiced_rows = [
        (parse_date(i.get("date")), num(i.get("total")))
        for i in raw.get("invoices_year") or []
        if _usable(i, currency, other_currency, "sales")
    ]
    invoiced = _sum_by_month(invoiced_rows)
    sales_fy = sum(a for d, a in invoiced_rows if d is not None and fy_first <= d <= today)
    since_90 = today - timedelta(days=90)
    sales_90 = sum(a for d, a in invoiced_rows if d is not None and since_90 <= d <= today)

    # who the last 12 months of invoices were made out to (for the "biggest customers" card)
    year_first = shift_month(today, -11)
    customer_totals: dict[str, float] = defaultdict(float)
    for inv in raw.get("invoices_year") or []:
        d = parse_date(inv.get("date"))
        if d is None or d < year_first or d > today or not _usable(inv, currency, {}, "sales"):
            continue
        customer_totals[str(inv.get("customer_name") or "Unknown customer")] += num(inv.get("total"))
    sales_12m_total = sum(customer_totals.values())
    top_customers = sorted(customer_totals.items(), key=lambda kv: kv[1], reverse=True)[:5]

    collection_rows = [
        (parse_date(p.get("date")), num(p.get("amount")))
        for p in raw.get("payments") or []
        if _usable(p, currency, other_currency, "collections")
    ]
    collected = _sum_by_month(collection_rows)
    collected_90 = sum(a for d, a in collection_rows if d is not None and since_90 <= d <= today)

    expense_rows = [
        (parse_date(e.get("date")), num(e.get("total")), str(e.get("account_name") or "Other"))
        for e in raw.get("expenses") or []
        if _usable(e, currency, other_currency, "expenses")
    ]
    expenses = _sum_by_month([(d, a) for d, a, _ in expense_rows])
    bill_rows = [
        (parse_date(b.get("date")), num(b.get("total")))
        for b in raw.get("bills") or []
        if _usable(b, currency, other_currency, "payables")
    ]
    bills = _sum_by_month(bill_rows)
    costs = {m: expenses.get(m, 0.0) + bills.get(m, 0.0) for m in set(expenses) | set(bills)}
    costs_fy = sum(a for d, a, _ in expense_rows if d is not None and fy_first <= d <= today) + sum(
        a for d, a in bill_rows if d is not None and fy_first <= d <= today
    )

    by_category: dict[str, float] = defaultdict(float)
    by_category_last: dict[str, float] = defaultdict(float)
    for d, amount, name in expense_rows:
        if d is None:
            continue
        if month_key(d) == this_month:
            by_category[name] += amount
        elif month_key(d) == last_month:
            by_category_last[name] += amount
    top_categories = sorted(by_category.items(), key=lambda kv: kv[1], reverse=True)[:6]
    categories_this = sorted(by_category.items(), key=lambda kv: kv[1], reverse=True)[:15]
    categories_last = sorted(by_category_last.items(), key=lambda kv: kv[1], reverse=True)[:15]

    series = [
        {
            "month": m,
            "invoiced": _r(invoiced.get(m, 0.0)),
            "collected": _r(collected.get(m, 0.0)),
            "costs": _r(costs.get(m, 0.0)),
            "profit": _r(invoiced.get(m, 0.0) - costs.get(m, 0.0)),
        }
        for m in _months_back(today, 6)
    ]
    # the last 13 months (this one and the same month a year ago): the cards compare months and check uploaded files
    monthly = {
        m: {
            "invoiced": _r(invoiced.get(m, 0.0)),
            "collected": _r(collected.get(m, 0.0)),
            "costs": _r(costs.get(m, 0.0)),
        }
        for m in _months_back(today, 13)
    }

    # ---- cash -----------------------------------------------------------------------------------
    accounts = []
    cash_total = 0.0
    for acc in raw.get("bank_accounts") or []:
        if acc.get("is_active") is False:
            continue
        if not _usable(acc, currency, other_currency, "cash"):
            continue
        # `balance` is the balance in Zoho Books (what the Banking page calls "Amount in Zoho Books"). `bank_balance`
        # is what the bank feed reports and is 0 for accounts without a feed, so it is only a fallback.
        balance = num(acc.get("balance") if acc.get("balance") not in (None, "") else acc.get("bank_balance"))
        kind = str(acc.get("account_type") or "").lower()
        accounts.append({"name": str(acc.get("account_name") or "Account"), "type": kind or "account", "balance": _r(balance)})
        if kind in CASH_ACCOUNT_TYPES:
            cash_total += balance

    truncated = sorted(set(raw.get("truncated") or []))
    # For each list that was cut off: the first month it is complete from. Rows come newest first, so everything
    # dated after the oldest row read is there; the oldest row's own month may be missing earlier days, so the
    # first complete month is the next one. None means "unknown", which is treated as not complete at all.
    coverage: dict[str, str | None] = {}
    for section in truncated:
        oldest = parse_date((raw.get("oldest_fetched") or {}).get(section))
        coverage[section] = shift_month(oldest, 1).isoformat() if oldest else None
    if truncated:
        notes.append("Some lists were longer than the page limit, so figures for: " + ", ".join(truncated) + " are partial.")
    if other_currency:
        notes.append("Amounts in another currency were left out of the totals and are not converted.")
    if not (raw.get("invoices_year") or raw.get("invoices_unpaid") or raw.get("bills") or raw.get("expenses")):
        notes.append("Zoho Books returned no invoices, bills or expenses for this organization yet.")

    return {
        "schema": SNAPSHOT_SCHEMA,
        "currency": currency,
        "as_of": today.isoformat(),
        "fiscal_year_start": fy_first.isoformat(),
        "receivables": {
            "total": _r(recv_total), "open_count": recv_count,
            "overdue_total": _r(overdue_total), "overdue_count": overdue_count,
            "aging": {k: _r(v) for k, v in aging.items()},
            "top_overdue": [{"customer": c, "amount": _r(a)} for c, a in top_overdue],
        },
        "payables": {
            "total": _r(pay_total), "open_count": pay_count,
            "overdue_total": _r(pay_overdue), "overdue_count": pay_overdue_count,
            "due_next_7": _r(due_7), "due_next_7_count": due_7_count,
            "due_next_30": _r(due_30), "due_next_30_count": due_30_count,
        },
        "sales": {
            "this_month": _r(invoiced.get(this_month, 0.0)),
            "last_month": _r(invoiced.get(last_month, 0.0)),
            "this_fy": _r(sales_fy),
            "last_90_days": _r(sales_90),
            "last_12_months": _r(sales_12m_total),
            "top_customers": [{"customer": c, "amount": _r(a)} for c, a in top_customers],
        },
        "collections": {
            "this_month": _r(collected.get(this_month, 0.0)),
            "last_month": _r(collected.get(last_month, 0.0)),
            "last_90_days": _r(collected_90),
        },
        "expenses": {
            "this_month": _r(costs.get(this_month, 0.0)),
            "last_month": _r(costs.get(last_month, 0.0)),
            "this_fy": _r(costs_fy),
            "top_categories_this_month": [{"category": c, "amount": _r(a)} for c, a in top_categories],
            "categories_this_month": [{"category": c, "amount": _r(a)} for c, a in categories_this],
            "categories_last_month": [{"category": c, "amount": _r(a)} for c, a in categories_last],
        },
        "profit": {
            "basis": "invoiced sales minus expenses and bills",
            "approximate": True,
            "this_month": _r(invoiced.get(this_month, 0.0) - costs.get(this_month, 0.0)),
            "last_month": _r(invoiced.get(last_month, 0.0) - costs.get(last_month, 0.0)),
            "this_fy": _r(sales_fy - costs_fy),
        },
        "cash": {"total": _r(cash_total), "accounts": accounts},
        "series": series,
        "monthly": monthly,
        "truncated": truncated,
        "coverage": coverage,
        "other_currency": other_currency,
        "notes": notes,
    }
