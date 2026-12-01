"""The cards on the owner's Financial Metrics section, built from the Zoho Books snapshot and the latest uploaded file.

Pure functions (no network, no database) so every number and every "which figure do you want?" decision can be
tested with made-up inputs.

Rules this module keeps:
* The insight cards (cash runway, bills due, days to get paid, biggest customers, month comparison, expense jumps)
  come from Zoho Books only. They are never mixed with a file.
* An uploaded file is compared with Zoho Books for the SAME period. When the two disagree, or when it is not clear
  they describe the same period or currency, the owner is asked which to show. Nothing is chosen silently, and a
  provisional figure is shown with a "needs your choice" badge until the owner answers.
* A card never invents a number: when there is not enough data, the card is left out.
"""
from __future__ import annotations

import calendar
from datetime import date
from typing import Any

from .books_snapshot import SNAPSHOT_SCHEMA, month_key, parse_date, shift_month

# The file figures that Zoho Books can also work out, and where they come from in the snapshot.
# "sections" are the Zoho Books lists a figure is built from: spending counts expenses AND supplier bills.
COMPARABLE = {
    "revenue": {"title": "Revenue", "sections": ("sales",)},
    "expenses": {"title": "Spending", "sections": ("expenses", "payables")},
    "net_profit": {"title": "Profit", "sections": ("sales", "expenses", "payables")},
}
COSTS = ("expenses", "payables")
CHOICES = {"books", "file", "both"}
SCOPES = {"always", "this_file"}

TONES = ("good", "warn", "bad", "neutral")


def _money_line(label: str, value: float, tone: str | None = None, **extra: Any) -> dict[str, Any]:
    line: dict[str, Any] = {"label": label, "kind": "money", "value": value}
    if tone:
        line["tone"] = tone
    line.update(extra)
    return line


def _pct_line(label: str, value: float | None, good_when_up: bool = True, fallback: str = "no figure to compare") -> dict[str, Any]:
    if value is None:
        return {"label": label, "kind": "text", "text": fallback}
    up = value >= 0
    return {"label": label, "kind": "percent", "value": round(value, 1), "signed": True, "tone": "good" if up == good_when_up else "bad"}


def _change(current: float, previous: float) -> float | None:
    return None if not previous else (current - previous) / abs(previous) * 100


def _month_label(key: str) -> str:
    year, month = int(key[:4]), int(key[5:7])
    return date(year, month, 1).strftime("%b %Y")


def _monthly(snap: dict[str, Any], key: str, field: str) -> float:
    return float(((snap.get("monthly") or {}).get(key) or {}).get(field) or 0.0)


def _covered(snap: dict[str, Any], sections: tuple[str, ...], first_day: date) -> bool:
    """True when every list in `sections` was read in full for the month that starts on `first_day`.

    A list that hit the page limit was read newest date first, so it is complete from a certain month on
    (snapshot "coverage"). If that month is not known, the list counts as not complete at all."""
    truncated = set(snap.get("truncated") or [])
    coverage = snap.get("coverage") or {}
    for section in sections:
        if section in truncated:
            since = parse_date(coverage.get(section))
            if since is None or first_day < since:
                return False
    return True


def _month_covered(snap: dict[str, Any], sections: tuple[str, ...], key: str) -> bool:
    return _covered(snap, sections, date(int(key[:4]), int(key[5:7]), 1))


def _card(card_id: str, title: str, tone: str, headline: dict[str, Any], lines: list[dict[str, Any]], foot: str,
          bar: dict[str, Any] | None = None, source: str = "books", badge: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"id": card_id, "title": title, "tone": tone, "headline": headline, "lines": lines,
                           "foot": foot, "source": source}
    if bar:
        out["bar"] = bar
    if badge:
        out["badge"] = badge
    return out


# ============================================================================================ insight cards
def _runway_card(snap: dict[str, Any], today: date) -> tuple[dict[str, Any] | None, str | None]:
    accounts = (snap.get("cash") or {}).get("accounts") or []
    if not accounts:
        return None, None
    cash = float((snap.get("cash") or {}).get("total") or 0.0)
    # the last 3 full months, leaving out any month Zoho Books' lists were not read in full for (never a partial average)
    keys = [k for k in (month_key(shift_month(today, -i)) for i in (1, 2, 3)) if _month_covered(snap, COSTS, k)]
    if not keys:
        return None, None
    monthly_spend = sum(_monthly(snap, k, "costs") for k in keys) / len(keys)
    if monthly_spend <= 0:
        return None, None
    lines = [_money_line("Cash now", cash), _money_line("Spent a month, on average", monthly_spend)]
    foot = f"Zoho Books · average of the last {len(keys)} full month{'' if len(keys) == 1 else 's'}"
    if cash <= 0:
        return _card("runway", "Cash runway", "bad", {"kind": "text", "text": "No cash to measure"}, lines, foot), \
            ("Cash is below zero in Zoho Books." if cash < 0 else "There is no cash in Zoho Books.")
    months = cash / monthly_spend
    tone = "bad" if months < 3 else "warn" if months < 6 else "good"
    return _card(
        "runway", "Cash runway", tone, {"kind": "months", "value": round(months, 1)}, lines, foot,
        bar={"pct": round(min(months / 12, 1) * 100), "tone": tone},
    ), f"Cash covers about {months:.1f} months of spending."


def _bills_card(snap: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    pay = snap.get("payables") or {}
    if not pay.get("open_count"):
        return None, None
    cash = float((snap.get("cash") or {}).get("total") or 0.0)
    overdue = float(pay.get("overdue_total") or 0.0)
    d7 = float(pay.get("due_next_7") or 0.0)
    d30 = float(pay.get("due_next_30") or 0.0)
    need = overdue + d30
    lines = [
        _money_line(f"Overdue ({pay.get('overdue_count', 0)})", overdue, "bad" if overdue > 0 else None),
        _money_line("Due in the next 7 days", d7),
        _money_line("Due in the next 30 days", d30),
        _money_line("Cash now", cash),
    ]
    if need <= 0:
        tone, verdict = "good", "Nothing to pay in the next 30 days"
    elif cash >= need:
        tone, verdict = "good", "Cash covers all of it"
    else:
        tone, verdict = "bad", "Cash is short for these bills"
    bar = {"pct": round(min(need / cash, 1) * 100), "tone": tone} if cash > 0 and need > 0 else None
    return _card(
        "bills_due", "Bills due vs cash", tone, {"kind": "money", "value": need, "caption": "to pay by day 30, with overdue"},
        lines, f"{verdict} · Zoho Books", bar=bar,
    ), (f"Bills to pay now and within 30 days are more than your cash." if tone == "bad" and need > 0 else None)


def _days_to_get_paid_card(snap: dict[str, Any]) -> dict[str, Any] | None:
    sales_90 = float((snap.get("sales") or {}).get("last_90_days") or 0.0)
    if sales_90 <= 0:
        return None
    recv = snap.get("receivables") or {}
    open_total = float(recv.get("total") or 0.0)
    days = open_total / sales_90 * 90
    collected_90 = float((snap.get("collections") or {}).get("last_90_days") or 0.0)
    rate = collected_90 / sales_90 * 100
    tone = "good" if days <= 30 else "warn" if days <= 60 else "bad"
    return _card(
        "days_to_get_paid", "Days to get paid", tone, {"kind": "days", "value": round(days)},
        [
            {"label": "Collected of invoiced, 90 days", "kind": "percent", "value": round(rate, 1)},
            _money_line("Customers still owe", open_total),
            _money_line("Overdue", float(recv.get("overdue_total") or 0.0), "bad" if recv.get("overdue_total") else None),
        ],
        "Estimate: open invoices ÷ last 90 days of sales × 90 · Zoho Books",
        bar={"pct": round(min(days / 90, 1) * 100), "tone": tone},
    )


def _customers_card(snap: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    sales = snap.get("sales") or {}
    total = float(sales.get("last_12_months") or 0.0)
    top = sales.get("top_customers") or []
    if total <= 0 or not top:
        return None, None
    share = top[0]["amount"] / total * 100
    tone = "bad" if share >= 40 else "warn" if share >= 25 else "good"
    lines = [
        {"label": c["customer"], "kind": "percent", "value": round(c["amount"] / total * 100, 1)}
        for c in top[1:3]
    ]
    shown = sum(c["amount"] for c in top[:3])
    others = max(total - shown, 0.0) / total * 100
    if others >= 0.5:
        lines.append({"label": "All others", "kind": "percent", "value": round(others, 1)})
    partial = "sales" in (snap.get("truncated") or [])
    foot = ("Over 40% of the last 12 months' invoices come from one customer" if share >= 40
            else "Share of the last 12 months' invoices") + " · Zoho Books" + (" · partial list" if partial else "")
    return _card(
        "top_customers", "Biggest customers", tone, {"kind": "text", "text": f"{top[0]['customer']}, {share:.0f}%"}, lines, foot,
        bar={"pct": round(min(share, 100)), "tone": tone},
    ), (f"{top[0]['customer']} is {share:.0f}% of the last 12 months' invoices." if share >= 40 else None)


def _month_card(snap: dict[str, Any], today: date) -> dict[str, Any] | None:
    this_key = month_key(today)
    last_key = month_key(shift_month(today, -1))
    year_key = month_key(date(today.year - 1, today.month, 1))
    sales, last_sales, year_sales = (_monthly(snap, k, "invoiced") for k in (this_key, last_key, year_key))
    spent, last_spent = _monthly(snap, this_key, "costs"), _monthly(snap, last_key, "costs")
    if not any((sales, last_sales, year_sales, spent, last_spent)):
        return None
    so_far = today.day < calendar.monthrange(today.year, today.month)[1]
    # a comparison is only made with a month Zoho Books' lists were read in full for; otherwise the line says so
    unread = "not fully read from Zoho Books"
    sales_vs_last = _change(sales, last_sales) if _month_covered(snap, ("sales",), last_key) else None
    sales_vs_year = _change(sales, year_sales) if _month_covered(snap, ("sales",), year_key) else None
    spent_vs_last = _change(spent, last_spent) if _month_covered(snap, COSTS, last_key) and _month_covered(snap, COSTS, this_key) else None
    lines = [
        _pct_line(f"Sales vs {_month_label(last_key)}", sales_vs_last, True, "no sales then" if _month_covered(snap, ("sales",), last_key) else unread),
        _pct_line(f"Sales vs {_month_label(year_key)}", sales_vs_year, True, "no sales then" if _month_covered(snap, ("sales",), year_key) else unread),
        _money_line("Spent this month", spent),
        _pct_line(f"Spending vs {_month_label(last_key)}", spent_vs_last, False,
                  "no spending then" if _month_covered(snap, COSTS, last_key) and _month_covered(snap, COSTS, this_key) else unread),
    ]
    return _card(
        "month_compare", f"Sales, {today.strftime('%B')}" + (" so far" if so_far else ""), "neutral",
        {"kind": "money", "value": sales}, lines,
        "Zoho Books · invoiced sales" + (" · the month is not over yet" if so_far else ""),
    )


def _jumps_card(snap: dict[str, Any], today: date) -> tuple[dict[str, Any] | None, str | None]:
    # needs this month AND last month of expense categories read in full, or "this rose 60%" could be a half-read month
    if not (_month_covered(snap, ("expenses",), month_key(today)) and _month_covered(snap, ("expenses",), month_key(shift_month(today, -1)))):
        return None, None
    exp = snap.get("expenses") or {}
    this_cats = {c["category"]: float(c["amount"]) for c in exp.get("categories_this_month") or []}
    last_cats = {c["category"]: float(c["amount"]) for c in exp.get("categories_last_month") or []}
    if not this_cats and not last_cats:
        return None, None
    total_this = sum(this_cats.values())
    jumps = []
    for name, amount in this_cats.items():
        before = last_cats.get(name, 0.0)
        rise = amount - before
        pct = rise / before * 100 if before > 0 else None
        # a real jump: at least 30% more than last month (or new) and a meaningful share of this month's spending
        if rise >= max(total_this * 0.05, 1.0) and (pct is None or pct >= 30):
            jumps.append((name, amount, before, pct, rise))
    jumps.sort(key=lambda j: j[4], reverse=True)
    foot = "Expense categories, this month vs last month · Zoho Books"
    if not jumps:
        top = sorted(this_cats.items(), key=lambda kv: kv[1], reverse=True)[:3]
        return _card(
            "expense_jumps", "Expense jumps", "good", {"kind": "text", "text": "No sudden jumps"},
            [_money_line(n, a) for n, a in top], foot,
        ), None
    lines = [_money_line(n, a, "bad", prev=b, pct=None if p is None else round(p, 1)) for n, a, b, p, _ in jumps[:3]]
    name, _, _, pct, _ = jumps[0]
    headline = f"{name} " + (f"+{pct:.0f}%" if pct is not None else "(new)")
    return _card("expense_jumps", "Expense jumps", "bad" if pct is None or pct >= 50 else "warn",
                 {"kind": "text", "text": headline}, lines, foot), \
        f"{name} spending " + (f"is up {pct:.0f}%." if pct is not None else "is new this month.")


def build_insights(snap: dict[str, Any], today: date) -> tuple[list[dict[str, Any]], str | None]:
    """The Zoho Books cards in their fixed order, and the one-line summary at the top."""
    cards: list[dict[str, Any]] = []
    notes: list[tuple[int, str]] = []  # (priority, sentence); lower first

    runway, runway_note = _runway_card(snap, today)
    bills, bills_note = _bills_card(snap)
    customers, customers_note = _customers_card(snap)
    jumps, jumps_note = _jumps_card(snap, today)
    for priority, card, note in (
        (0, runway, runway_note), (1, bills, bills_note), (2, customers, customers_note), (3, jumps, jumps_note),
    ):
        if note:
            notes.append((priority, note))
    for card in (runway, bills, _days_to_get_paid_card(snap), customers, _month_card(snap, today), jumps):
        if card:
            cards.append(card)
    summary = " ".join(sentence for _, sentence in sorted(notes)[:3]) or None
    return cards, summary


# ============================================================================================ uploaded file
def _period(metrics: dict[str, Any]) -> tuple[date | None, date | None]:
    p = metrics.get("period") if isinstance(metrics.get("period"), dict) else {}
    return parse_date(p.get("start")), parse_date(p.get("end"))


def _months_between(start: date, end: date) -> list[str]:
    keys, cursor = [], date(start.year, start.month, 1)
    while cursor <= end:
        keys.append(month_key(cursor))
        cursor = shift_month(cursor, 1)
    return keys


def _period_label(start: date | None, end: date | None) -> str:
    if not start or not end:
        return "period not stated"
    if start.year == end.year and start.month == end.month:
        return start.strftime("%b %Y")
    return f"{start.strftime('%b %Y')} to {end.strftime('%b %Y')}"


def _books_value(snap: dict[str, Any], metric: str, keys: list[str]) -> float:
    invoiced = sum(_monthly(snap, k, "invoiced") for k in keys)
    costs = sum(_monthly(snap, k, "costs") for k in keys)
    return {"revenue": invoiced, "expenses": costs, "net_profit": invoiced - costs}[metric]


def compare(snap: dict[str, Any], metric: str, file_value: float, file_currency: str | None,
            start: date | None, end: date | None, today: date) -> dict[str, Any]:
    """How the file's figure relates to Zoho Books for the same period.

    state: "outside" (Zoho Books has nothing for that period: no clash), "same", "differs", or "unclear"
    (cannot be compared safely). `books` is Zoho Books' figure for the period, only when it can be trusted."""
    books_ccy = (snap.get("currency") or "").upper()
    if not start or not end or end < start:
        return {"state": "unclear", "books": None, "reason": "The file does not say which period it covers."}

    keys = _months_between(start, end)
    have = [k for k in keys if k in (snap.get("monthly") or {})]
    if not have:
        return {"state": "outside", "books": None, "reason": ""}
    whole_months = start.day == 1 and end.day == calendar.monthrange(end.year, end.month)[1]
    if len(have) < len(keys) or end > today:
        return {"state": "unclear", "books": None,
                "reason": "Zoho Books covers only part of the period this file is about."}
    if not whole_months:
        return {"state": "unclear", "books": None, "reason": "The file's period does not start and end on whole months."}
    # A list that hit the page limit is still complete from some month on (it is read newest first). Only a period that
    # starts before that is unreliable.
    first_month = date(start.year, start.month, 1)
    for section in COMPARABLE[metric]["sections"]:
        if section in set(snap.get("truncated") or []) and not _covered(snap, (section,), first_month):
            since = parse_date((snap.get("coverage") or {}).get(section))
            reason = "Zoho Books has more entries than could be read, so its total for this period is partial."
            if since is not None:
                reason += f" It was read in full only from {since.strftime('%b %Y')} on."
            return {"state": "unclear", "books": None, "reason": reason}

    books = _books_value(snap, metric, keys)
    if file_currency and books_ccy and file_currency.upper() != books_ccy:
        # amounts in two currencies are never compared; both are shown, each in its own currency
        return {"state": "unclear", "books": round(books, 2),
                "reason": f"The file is in {file_currency.upper()} and Zoho Books is in {books_ccy}."}
    tolerance = max(0.01 * max(abs(books), abs(file_value)), 1.0)
    return {"state": "same" if abs(books - file_value) <= tolerance else "differs", "books": round(books, 2), "reason": ""}


def decided_choice(choices: dict[str, dict[str, Any]], metric: str, file_key: str) -> str | None:
    """The owner's earlier answer for this figure, if it still applies. "Always" answers stay; the others only
    apply to the file they were given for, so a newly uploaded file that clashes is asked about again."""
    c = choices.get(metric)
    if not c or c.get("choice") not in CHOICES:
        return None
    if c.get("scope") == "always" or (c.get("scope") == "this_file" and c.get("file_key") == file_key):
        return c["choice"]
    return None


def _uploaded_label(record: dict[str, Any]) -> str:
    when = record.get("extracted_at")
    day = when.strftime("%d %b") if hasattr(when, "strftime") else ""
    return f"{record.get('filename') or 'uploaded file'}" + (f" ({day})" if day else "")


def build_file_section(snap: dict[str, Any], record: dict[str, Any] | None, choices: dict[str, dict[str, Any]],
                       today: date) -> dict[str, Any] | None:
    """Cards for the latest uploaded finance file, plus the questions the owner has to answer."""
    if not record or not isinstance(record.get("metrics"), dict):
        return None
    metrics = record["metrics"]
    file_key = str(record.get("_id"))
    filename = record.get("filename") or "uploaded file"
    start, end = _period(metrics)
    period = _period_label(start, end)
    cards: list[dict[str, Any]] = []
    questions: list[dict[str, Any]] = []
    books_ccy = snap.get("currency")

    for metric, spec in COMPARABLE.items():
        item = metrics.get(metric)
        value = item.get("value") if isinstance(item, dict) else None
        if value is None:
            continue
        cmp = compare(snap, metric, float(value), item.get("currency"), start, end, today)
        state, books = cmp["state"], cmp["books"]
        title = f"{spec['title']}, {period}"
        file_line = _money_line(f"{filename}", float(value), currency=item.get("currency") or books_ccy)
        from_file = f"From {filename} · {period}"

        if state == "outside":
            cards.append(_card(f"file_{metric}", title, "neutral", {"kind": "money", "value": float(value)}, [], from_file, source="file"))
            continue
        if state == "same":
            cards.append(_card(f"file_{metric}", title, "good", {"kind": "money", "value": books}, [],
                               f"Zoho Books and {filename} agree", source="both"))
            continue

        decision = decided_choice(choices, metric, file_key)
        answered = decision is not None
        if decision is None:
            shown = books if books is not None else float(value)
            who = "Zoho Books" if books is not None else filename
            cards.append(_card(f"file_{metric}", title, "warn", {"kind": "money", "value": shown}, [],
                               f"Showing {who} for now · waiting for your choice", source="books" if books is not None else "file",
                               badge="Needs your choice"))
            questions.append({
                "metric": metric,
                "title": f"{spec['title']} for {period}",
                "state": state,
                "reason": cmp["reason"] or "The two figures are different.",
                "books": {"label": "Zoho Books (live)", "value": books, "currency": books_ccy},
                "file": {"label": _uploaded_label(record), "value": float(value), "currency": item.get("currency") or books_ccy},
                "options": [
                    {"choice": "books", "scope": "always", "label": "Always use Zoho Books"},
                    {"choice": "file", "scope": "this_file", "label": "Use the file for this period"},
                    {"choice": "both", "scope": "this_file", "label": "Show both"},
                ],
            })
        elif decision == "books":
            if books is None:
                cards.append(_card(f"file_{metric}", title, "neutral", {"kind": "text", "text": "No Zoho Books figure"}, [],
                                   "You chose Zoho Books, which has no figure for this period", source="books"))
            else:
                cards.append(_card(f"file_{metric}", title, "neutral", {"kind": "money", "value": books}, [],
                                   f"Zoho Books · you chose it over {filename}", source="books"))
        elif decision == "file":
            cards.append(_card(f"file_{metric}", title, "neutral", {"kind": "money", "value": float(value)}, [],
                               f"{from_file} · you chose the file", source="file"))
        else:  # both
            lines = ([_money_line("Zoho Books", books, currency=books_ccy)] if books is not None else []) + [file_line]
            cards.append(_card(f"file_{metric}", title, "neutral", {"kind": "text", "text": "Showing both"}, lines,
                               f"You chose to see both · {period}", source="both"))
        if answered:
            cards[-1]["can_change"] = True   # only an answered card can be changed; an open question already has its buttons

    extras = []
    file_ccy = next((metrics[k].get("currency") for k in ("revenue", "expenses", "net_profit", "gross_profit", "cash_flow", "burn_rate")
                     if isinstance(metrics.get(k), dict) and metrics[k].get("currency")), None) or books_ccy
    for key, label in (("gross_profit", "Gross profit"), ("cash_flow", "Cash flow"), ("burn_rate", "Burn rate")):
        item = metrics.get(key)
        if isinstance(item, dict) and item.get("value") is not None:
            extras.append(_money_line(label, float(item["value"])))
    for key, label in (("revenue_growth_pct", "Revenue growth"), ("profit_margin_pct", "Profit margin")):
        if metrics.get(key) is not None:
            extras.append({"label": label, "kind": "percent", "value": round(float(metrics[key]), 1)})
    if extras:
        cards.append(_card("file_extras", "More from your file", "neutral", {"kind": "text", "text": filename}, extras,
                           f"{period} · figures read from the file", source="file"))
    if not cards:
        return None
    return {
        "filename": filename,
        "uploaded_at": record["extracted_at"].isoformat() + "Z" if hasattr(record.get("extracted_at"), "isoformat") else None,
        "period_label": period,
        "file_key": file_key,
        "currency": file_ccy,
        "cards": cards,
        "questions": questions,
    }


def build_overview(snap_doc: dict[str, Any] | None, record: dict[str, Any] | None, choices: dict[str, dict[str, Any]],
                   today: date) -> dict[str, Any]:
    """Everything the dashboard needs for the cards in one answer."""
    data = (snap_doc or {}).get("data")
    # A snapshot saved by older code lacks figures the cards read (bills due in 7/30 days, monthly history...): showing
    # cards from it would read those as zero. It is refreshed by the Books routes; until then there are no cards.
    if not data or (data.get("schema") or 1) < SNAPSHOT_SCHEMA:
        return {"available": False, "currency": None, "summary": None, "cards": [], "file": None}
    cards, summary = build_insights(data, today)
    return {
        "available": True,
        "currency": data.get("currency"),
        "as_of": data.get("as_of"),
        "summary": summary,
        "cards": cards,
        "file": build_file_section(data, record, choices, today),
    }
