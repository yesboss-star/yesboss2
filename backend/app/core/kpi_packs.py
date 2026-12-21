"""The numbers each employee dashboard pack tracks (Phase 2), and the targets that go with them (Phase 4).

Honest scope: YesBoss does not have a sales, accounts or hiring system behind it, so these numbers are *typed in* by the
employee (one tap, a few times a day) and checked against a target the owner sets. Nothing here is invented, and
nothing is read from a system we do not have. When a real source exists later (Zoho CRM, Books), it can write the
same ``kpi_entries`` rows and the dashboard will not change.

A KPI is one of two kinds:

  * ``sum``     entries add up over the period (calls made today + yesterday + ... = calls this week)
  * ``latest``  the newest entry is the value (open positions right now); older entries are history only
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

PERIODS = ("week", "month")

# key, label, unit, kind, default period. Units: "count" or "inr" (Indian rupees).
KPI_PACKS: dict[str, list[dict[str, Any]]] = {
    "generic": [],
    "sales": [
        {"key": "calls_made", "label": "Calls made", "unit": "count", "kind": "sum", "period": "week"},
        {"key": "leads_added", "label": "New leads", "unit": "count", "kind": "sum", "period": "week"},
        {"key": "deals_won", "label": "Deals won", "unit": "count", "kind": "sum", "period": "month"},
        {"key": "revenue_won", "label": "Revenue won", "unit": "inr", "kind": "sum", "period": "month"},
    ],
    "finance": [
        {"key": "invoices_processed", "label": "Invoices processed", "unit": "count", "kind": "sum", "period": "week"},
        {"key": "payments_cleared", "label": "Payments cleared", "unit": "count", "kind": "sum", "period": "week"},
        {"key": "reconciliations_done", "label": "Reconciliations done", "unit": "count", "kind": "sum", "period": "month"},
        {"key": "amount_collected", "label": "Amount collected", "unit": "inr", "kind": "sum", "period": "month"},
    ],
    "hr": [
        {"key": "candidates_screened", "label": "Candidates screened", "unit": "count", "kind": "sum", "period": "week"},
        {"key": "interviews_done", "label": "Interviews done", "unit": "count", "kind": "sum", "period": "week"},
        {"key": "offers_made", "label": "Offers made", "unit": "count", "kind": "sum", "period": "month"},
        {"key": "open_positions", "label": "Open positions", "unit": "count", "kind": "latest", "period": "month"},
    ],
}

MAX_VALUE = 1_000_000_000     # no one logs more than a hundred crore in one entry; stops typos from wrecking a dashboard
MAX_BACKDATE_DAYS = 31
MAX_ENTRIES_PER_DAY = 50


def kpis_for_pack(pack: str) -> list[dict[str, Any]]:
    return [dict(k) for k in KPI_PACKS.get(pack, [])]


def kpi_definition(pack: str, key: str) -> dict[str, Any] | None:
    for k in KPI_PACKS.get(pack, []):
        if k["key"] == key:
            return dict(k)
    return None


def find_kpi(packs: list[str], key: str) -> tuple[str, dict[str, Any]] | None:
    """The pack and definition of a KPI, looking only in the given packs (the person's own)."""
    for pack in packs:
        found = kpi_definition(pack, key)
        if found:
            return pack, found
    return None


def period_bounds(period: str, today: date) -> tuple[date, date]:
    """First and last day (inclusive) of the week (Monday to Sunday) or the month that contains `today`."""
    if period == "month":
        first = today.replace(day=1)
        nxt = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
        return first, nxt - timedelta(days=1)
    monday = today - timedelta(days=today.weekday())
    return monday, monday + timedelta(days=6)


def value_for_period(kind: str, entries: list[dict[str, Any]], start: date, end: date) -> float:
    """The KPI's number for the period. `entries` carry ``day`` (YYYY-MM-DD) and ``value``."""
    inside = [e for e in entries if start.isoformat() <= str(e.get("day") or "") <= end.isoformat()]
    if not inside:
        return 0.0
    if kind == "latest":
        # newest day wins; on the same day, the entry saved last
        newest = max(inside, key=lambda e: (str(e.get("day")), str(e.get("created_at") or "")))
        return float(newest.get("value") or 0)
    return float(sum(float(e.get("value") or 0) for e in inside))


def percent_of_target(value: float, target: float | None) -> int | None:
    if not target or target <= 0:
        return None
    return int(round(100 * value / target))
