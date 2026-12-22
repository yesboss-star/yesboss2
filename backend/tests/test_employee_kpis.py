"""Employee dashboard packs, Phases 2 and 4: numbers people log, targets owners set, the weekly summary."""

import asyncio
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import HTTPException

import app.api.employee_kpis as ek
from app.core.kpi_packs import KPI_PACKS, period_bounds, value_for_period
from app.utils.dates import today_local


def _user(uid, email, role="employee"):
    return SimpleNamespace(id=uid, uid=uid, email=email, custom_claims={"role": role})


def _emp(env):
    return _user("emp-uid", env.emp)


def _mgr(env):
    return _user("mgr-uid", env.mgr)


def _owner(env):
    return _user(env.owner_uid, env.owner_email, "owner")


def _run(coro):
    return asyncio.run(coro)


def _err(coro):
    with pytest.raises(HTTPException) as e:
        asyncio.run(coro)
    return e.value


@pytest.fixture
def sales(offline_db):
    """Company with the dashboard on, and the employee in Sales."""
    env = offline_db
    env.db.organizations.update_one({"_id": ObjectId(env.org)}, {"$set": {"features": {"employee_dashboard": True}}})
    env.db.org_chart_members.update_one({"email": env.emp}, {"$set": {"department": "Sales", "full_name": "Esha Employee"}})
    return env


def _log(env, kpi, value, user=None, day=None):
    return _run(ek.add_entry(ek.EntryIn(kpi=kpi, value=value, day=day), current_user=user or _emp(env)))


def _kpi(out, key):
    return next(k for p in out["packs"] for k in p["kpis"] if k["key"] == key)


# ------------------------------------------------------------------ the pure maths
def test_week_runs_monday_to_sunday_and_month_handles_december():
    assert period_bounds("week", date(2026, 12, 21)) == (date(2026, 12, 21), date(2026, 12, 27))   # a Monday
    assert period_bounds("week", date(2026, 12, 27)) == (date(2026, 12, 21), date(2026, 12, 27))   # the Sunday
    assert period_bounds("month", date(2026, 12, 21)) == (date(2026, 12, 1), date(2026, 12, 31))
    assert period_bounds("month", date(2028, 2, 10)) == (date(2028, 2, 1), date(2028, 2, 29))


def test_sum_adds_up_and_latest_takes_the_newest():
    rows = [{"day": "2026-12-01", "value": 3, "created_at": "a"}, {"day": "2026-12-05", "value": 4, "created_at": "b"},
            {"day": "2026-11-30", "value": 99, "created_at": "c"}]
    start, end = date(2026, 12, 1), date(2026, 12, 31)
    assert value_for_period("sum", rows, start, end) == 7           # November is outside the month
    assert value_for_period("latest", rows, start, end) == 4        # the 5th is the newest
    assert value_for_period("sum", [], start, end) == 0


def test_every_pack_number_has_a_key_label_and_valid_kind():
    for pack, items in KPI_PACKS.items():
        keys = [k["key"] for k in items]
        assert len(keys) == len(set(keys)), pack
        for k in items:
            assert k["kind"] in ("sum", "latest") and k["unit"] in ("count", "inr") and k["period"] in ("week", "month")


# ------------------------------------------------------------------ whose numbers, which numbers
def test_a_sales_person_gets_the_sales_numbers_and_a_generic_person_gets_none(sales):
    out = _run(ek.my_packs(current_user=_emp(sales)))
    assert [p["pack"] for p in out["packs"]] == ["sales"]
    assert {k["key"] for k in out["packs"][0]["kpis"]} == {k["key"] for k in KPI_PACKS["sales"]}
    assert _run(ek.my_packs(current_user=_mgr(sales)))["packs"] == []       # no department: the general dashboard has no numbers


def test_a_person_in_two_departments_gets_two_packs(sales):
    sales.db.org_chart_members.update_one({"email": sales.emp}, {"$set": {"department": "Sales, Accounts"}})
    assert [p["pack"] for p in _run(ek.my_packs(current_user=_emp(sales)))["packs"]] == ["sales", "finance"]


def test_logged_numbers_add_up_and_stay_with_the_person(sales):
    _log(sales, "calls_made", 10)
    out = _log(sales, "calls_made", 5)
    assert _kpi(out, "calls_made")["value"] == 15
    assert _kpi(out, "calls_made")["days"][-1]["value"] == 15
    sales.db.org_chart_members.update_one({"email": sales.mgr}, {"$set": {"department": "Sales"}})
    assert _kpi(_run(ek.my_packs(current_user=_mgr(sales))), "calls_made")["value"] == 0     # not the colleague's 15


def test_the_newest_value_counts_for_a_gauge(sales):
    sales.db.org_chart_members.update_one({"email": sales.emp}, {"$set": {"department": "HR"}})
    _log(sales, "open_positions", 8, day=(today_local() - timedelta(days=1)).isoformat())
    out = _log(sales, "open_positions", 6)
    assert _kpi(out, "open_positions")["value"] == 6          # not 14


def test_a_number_from_someone_elses_pack_is_refused(sales):
    assert _err(ek.add_entry(ek.EntryIn(kpi="invoices_processed", value=1), current_user=_emp(sales))).status_code == 422
    assert _err(ek.add_entry(ek.EntryIn(kpi="made_up", value=1), current_user=_emp(sales))).status_code == 422


@pytest.mark.parametrize("value", [-1, float("nan"), float("inf"), 2_000_000_000])
def test_silly_values_are_refused(sales, value):
    assert _err(ek.add_entry(ek.EntryIn(kpi="calls_made", value=value), current_user=_emp(sales))).status_code == 422


def test_counts_are_whole_numbers_but_rupees_may_have_paise(sales):
    assert "whole number" in _err(ek.add_entry(ek.EntryIn(kpi="calls_made", value=2.5), current_user=_emp(sales))).detail
    out = _log(sales, "revenue_won", 1250.5)
    assert _kpi(out, "revenue_won")["value"] == 1250.5


def test_dates_cannot_be_in_the_future_or_too_old(sales):
    today = today_local()
    assert _err(ek.add_entry(ek.EntryIn(kpi="calls_made", value=1, day=(today + timedelta(days=1)).isoformat()), current_user=_emp(sales))).status_code == 422
    assert _err(ek.add_entry(ek.EntryIn(kpi="calls_made", value=1, day=(today - timedelta(days=40)).isoformat()), current_user=_emp(sales))).status_code == 422
    assert _err(ek.add_entry(ek.EntryIn(kpi="calls_made", value=1, day="yesterday"), current_user=_emp(sales))).status_code == 422
    _log(sales, "calls_made", 1, day=(today - timedelta(days=3)).isoformat())          # a few days back is fine


def test_there_is_a_daily_cap(sales):
    for _ in range(ek.MAX_ENTRIES_PER_DAY):
        _log(sales, "calls_made", 1)
    assert _err(ek.add_entry(ek.EntryIn(kpi="calls_made", value=1), current_user=_emp(sales))).status_code == 429


def test_the_dashboard_must_be_on(offline_db):
    offline_db.db.org_chart_members.update_one({"email": offline_db.emp}, {"$set": {"department": "Sales"}})
    offline_db.db.organizations.update_one({"_id": ObjectId(offline_db.org)}, {"$set": {"features": {"employee_dashboard": False}}})   # the owner switched it off
    assert _err(ek.my_packs(current_user=_emp(offline_db))).status_code == 403
    assert _err(ek.add_entry(ek.EntryIn(kpi="calls_made", value=1), current_user=_emp(offline_db))).status_code == 403


def test_an_entry_can_be_taken_back_only_by_its_owner(sales):
    entry_id = _log(sales, "calls_made", 4)["id"]
    sales.db.org_chart_members.update_one({"email": sales.mgr}, {"$set": {"department": "Sales"}})
    assert _err(ek.delete_entry(entry_id, current_user=_mgr(sales))).status_code == 404
    assert sales.db.kpi_entries.count_documents({}) == 1
    out = _run(ek.delete_entry(entry_id, current_user=_emp(sales)))
    assert _kpi(out, "calls_made")["value"] == 0
    assert _err(ek.delete_entry("not-an-id", current_user=_emp(sales))).status_code == 404


# ------------------------------------------------------------------ targets (Phase 4)
def _target(env, kpi="calls_made", target=100, user=None, **kw):
    return _run(ek.set_target(ek.TargetIn(organization_id=env.org, pack=kw.pop("pack", "sales"), kpi=kpi, target=target, **kw),
                              current_user=user or _owner(env)))


def test_progress_is_measured_against_the_pack_target(sales):
    _log(sales, "calls_made", 25)
    _target(sales, target=100)
    card = _kpi(_run(ek.my_packs(current_user=_emp(sales))), "calls_made")
    assert card["target"] == 100 and card["percent"] == 25 and card["target_for"] == "pack"


def test_a_persons_own_target_beats_the_pack_target(sales):
    _log(sales, "calls_made", 25)
    _target(sales, target=100)
    _target(sales, target=50, email=sales.emp.upper())
    card = _kpi(_run(ek.my_packs(current_user=_emp(sales))), "calls_made")
    assert card["target"] == 50 and card["percent"] == 50 and card["target_for"] == "person"


def test_a_target_can_change_the_period_and_can_be_cleared(sales):
    _target(sales, target=40, period="month")
    assert _kpi(_run(ek.my_packs(current_user=_emp(sales))), "calls_made")["period"] == "month"
    assert _target(sales, target=None)["cleared"] is True
    assert _kpi(_run(ek.my_packs(current_user=_emp(sales))), "calls_made")["target"] is None


def test_only_the_owner_sets_targets(sales):
    assert _err(ek.set_target(ek.TargetIn(organization_id=sales.org, pack="sales", kpi="calls_made", target=5), current_user=_emp(sales))).status_code == 403
    assert _err(ek.get_targets(sales.org, current_user=_emp(sales))).status_code == 403
    assert sales.db.kpi_targets.count_documents({}) == 0


def test_bad_targets_are_refused(sales):
    assert _err(ek.set_target(ek.TargetIn(organization_id=sales.org, pack="sales", kpi="nope", target=5), current_user=_owner(sales))).status_code == 422
    assert _err(ek.set_target(ek.TargetIn(organization_id=sales.org, pack="sales", kpi="calls_made", target=0), current_user=_owner(sales))).status_code == 422
    assert _err(ek.set_target(ek.TargetIn(organization_id=sales.org, pack="sales", kpi="calls_made", target=5, period="year"), current_user=_owner(sales))).status_code == 422
    assert _err(ek.set_target(ek.TargetIn(organization_id=sales.org, pack="sales", kpi="calls_made", target=5, email="stranger@x.com"), current_user=_owner(sales))).status_code == 404


def test_setting_a_target_twice_updates_one_row(sales):
    _target(sales, target=10)
    _target(sales, target=20)
    assert sales.db.kpi_targets.count_documents({}) == 1
    listing = _run(ek.get_targets(sales.org, current_user=_owner(sales)))
    calls = next(k for p in listing["packs"] if p["pack"] == "sales" for k in p["kpis"] if k["key"] == "calls_made")
    assert calls["target"] == 20


def test_another_companys_target_is_not_used(sales):
    sales.db.kpi_targets.insert_one({"organization_id": "someone-else", "pack": "sales", "kpi": "calls_made", "email": "", "target": 1, "period": "week"})
    assert _kpi(_run(ek.my_packs(current_user=_emp(sales))), "calls_made")["target"] is None


# ------------------------------------------------------------------ weekly summary and team summary
def _done_task(env, title, when, who=None):
    env.db.tasks.insert_one({"organization_id": env.org, "title": title, "status": "completed", "assignee_email": who or env.emp,
                             "created_by": env.owner_uid, "created_at": when, "updated_at": when, "completed_at": when})


def test_weekly_summary_compares_with_last_week(sales):
    today = today_local()
    monday = today - timedelta(days=today.weekday())
    noon = datetime.combine(monday, datetime.min.time()).replace(hour=12)
    _done_task(sales, "a", noon)
    _done_task(sales, "b", noon)
    _done_task(sales, "c", noon - timedelta(days=3))
    sales.db.tasks.insert_one({"organization_id": sales.org, "title": "Old one", "status": "pending", "assignee_email": sales.emp,
                               "due_date": (today - timedelta(days=2)).isoformat(), "created_by": sales.owner_uid, "created_at": datetime.utcnow()})
    _log(sales, "calls_made", 30)
    _target(sales, target=60)
    out = _run(ek.weekly_summary(current_user=_emp(sales)))
    assert out["done_this_week"] == 2 and out["done_last_week"] == 1 and out["late"] == 1 and out["open"] == 1
    text = " ".join(out["lines"])
    assert "finished 2 tasks this week, up from 1 last week" in text
    assert "Old one" in text and "Calls made: 50%" in text


def test_weekly_summary_never_mixes_people(sales):
    _done_task(sales, "someone else's", datetime.utcnow(), who=sales.mgr)
    assert _run(ek.weekly_summary(current_user=_emp(sales)))["done_this_week"] == 0


def test_team_summary_is_owner_only_and_lists_each_person(sales):
    _log(sales, "calls_made", 20)
    _target(sales, target=40)
    assert _err(ek.team_summary(sales.org, current_user=_emp(sales))).status_code == 403
    rows = {r["email"]: r for r in _run(ek.team_summary(sales.org, current_user=_owner(sales)))["members"]}
    assert rows[sales.emp]["kpi_percent"] == 50 and rows[sales.emp]["pack"] == "Sales"
    assert rows[sales.mgr]["kpi_percent"] is None
