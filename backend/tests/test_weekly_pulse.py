"""The weekly pulse (page 1 of the owner's weekly report): the five tiles, their tones, week-on-week change, and who may see it."""
from datetime import date, datetime, timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core import weekly_pulse as wp
from app.core.books_snapshot import build_snapshot
from app.core.report_generator import generate_weekly_dept_pdf
from app.dependencies.auth import get_current_user, get_current_user_optional
from app.main import app

NOW = datetime(2026, 11, 23, 6, 0)
TODAY = date(2026, 11, 23)


def iso(dt):
    return dt.replace(microsecond=0).isoformat()


def raw(**over):
    data = {
        "invoices_unpaid": [{"customer_name": "Acme", "balance": "150000", "due_date": "2026-11-30", "status": "sent", "currency_code": "INR"}],
        "invoices_year": [
            {"customer_name": "Acme", "date": "2026-11-05", "total": "300000", "status": "sent", "currency_code": "INR"},
            {"customer_name": "Beta", "date": "2026-11-12", "total": "100000", "status": "paid", "currency_code": "INR"},
            {"customer_name": "Acme", "date": "2026-10-20", "total": "200000", "status": "paid", "currency_code": "INR"},
        ],
        "bills": [],
        "payments": [{"amount": 100000, "date": "2026-11-10"}],
        "expenses": [
            {"account_name": "Rent", "total": 100000, "date": "2026-10-01"}, {"account_name": "Rent", "total": 100000, "date": "2026-09-01"},
            {"account_name": "Rent", "total": 100000, "date": "2026-08-01"},
        ],
        "bank_accounts": [{"account_name": "HDFC", "account_type": "bank", "balance": 450000, "is_active": True}],
        "truncated": [],
    }
    data.update(over)
    return data


def books(now_day=TODAY, **over):
    return {"organization_id": "o", "data": build_snapshot(raw(**over), now_day, "INR", 4)}


def goal(gid="g1", title="Win Godrej", due_days=None, status="active", **extra):
    g = {"_id": gid, "title": title, "status": status}
    if due_days is not None:
        g["due_date"] = iso(NOW + timedelta(days=due_days))
    g.update(extra)
    return g


def gtask(gid, status="pending", due_days=None, **extra):
    t = {"goal_id": gid, "status": status}
    if due_days is not None:
        t["due_date"] = iso(NOW + timedelta(days=due_days))
    t.update(extra)
    return t


def watch(*names):
    return {"needs_attention": [{"name": n, "email": f"{n.lower()}@x.com", "reasons": [f"{n} has 3 tasks overdue"], "actions": []} for n in names]}


def tiles(pulse):
    return {t["id"]: t for t in pulse["tiles"]}


# ---------------------------------------------------------------- money formatting
def test_rupees_are_written_in_lakh_and_crore_with_indian_grouping():
    assert wp.money(450000, "INR") == "₹4.5 lakh"
    assert wp.money(25000000, "INR") == "₹2.5 crore"
    assert wp.money(123456 / 10, "INR") == "₹12,346"
    assert wp.money(-150000, "INR") == "-₹1.5 lakh"
    assert wp.money(1234567.0, "USD") == "USD 1.2M"
    assert wp.money(950, None) == "950"


# ---------------------------------------------------------------- the money tiles
def test_without_zoho_books_the_money_tiles_say_why_and_show_no_numbers():
    p = wp.compute(None, [], [], watch(), NOW)
    t = tiles(p)
    for key in ("cash_runway", "owed_to_you", "sales"):
        assert t[key]["available"] is False and t[key]["display"] == "—" and "Zoho Books is not connected" in t[key]["detail"]
    assert p["books"]["connected"] is False


def test_a_snapshot_from_older_code_counts_as_not_connected():
    old = books()
    old["data"]["schema"] = 1
    assert wp.compute(old, [], [], watch(), NOW)["books"]["connected"] is False


def test_cash_runway_is_months_of_spending_with_a_tone():
    t = tiles(wp.compute(books(), [], [], watch(), NOW))["cash_runway"]
    assert t["display"] == "4.5 months" and t["tone"] == "warn"
    assert "₹4.5 lakh" in t["detail"] and "₹1.0 lakh a month" in t["detail"]
    healthy = tiles(wp.compute(books(bank_accounts=[{"account_name": "H", "account_type": "bank", "balance": 900000, "is_active": True}]),
                               [], [], watch(), NOW))["cash_runway"]
    assert healthy["tone"] == "good"


def test_money_owed_is_red_when_most_of_it_is_overdue_and_names_the_customer():
    late = [{"customer_name": "Acme", "balance": "300000", "due_date": "2026-10-01", "status": "overdue", "currency_code": "INR"},
            {"customer_name": "Beta", "balance": "100000", "due_date": "2026-12-20", "status": "sent", "currency_code": "INR"}]
    p = wp.compute(books(invoices_unpaid=late), [], [], watch(), NOW)
    t = tiles(p)["owed_to_you"]
    assert t["display"] == "₹4.0 lakh" and t["tone"] == "bad"
    assert "₹3.0 lakh overdue" in t["detail"] and "most from Acme" in t["detail"]
    assert any("overdue from customers" in n and "Acme" in n for n in p["needs_you"])


def test_nothing_overdue_is_green_and_says_so():
    t = tiles(wp.compute(books(), [], [], watch(), NOW))["owed_to_you"]
    assert t["tone"] == "good" and t["detail"] == "Nothing is overdue."


def test_sales_midmonth_is_a_labelled_pace_estimate_against_last_month():
    t = tiles(wp.compute(books(), [], [], watch(), NOW))["sales"]
    assert t["display"] == "₹4.0 lakh so far" and t["tone"] == "good"
    assert "On pace for" in t["detail"] and "(an estimate)" in t["detail"] and "vs last month" in t["detail"]


def test_sales_in_the_first_days_of_a_month_make_no_estimate():
    day = date(2026, 11, 3)
    t = tiles(wp.compute(books(now_day=day), [], [], watch(), datetime(2026, 11, 3, 6)))["sales"]
    assert "just started" in t["detail"] and "pace" not in t["detail"]


def test_sales_with_a_last_month_that_was_not_fully_read_make_no_comparison():
    partial = books(truncated=["sales"])
    t = tiles(wp.compute(partial, [], [], watch(), NOW))["sales"]
    assert t["tone"] == "neutral" and "no comparison" in t["detail"]


def test_old_books_figures_are_labelled_with_their_date():
    p = wp.compute(books(now_day=date(2026, 11, 16)), [], [], watch(), NOW)
    assert any("as of 16 Nov" in n for n in p["notes"])


# ---------------------------------------------------------------- goals at risk
def test_a_goal_past_its_date_is_late_and_makes_the_tile_red():
    risky = wp.goals_at_risk([goal(due_days=-5)], [gtask("g1", "completed"), gtask("g1")], NOW)
    assert risky[0]["level"] == "late" and "5 days past its date" in risky[0]["reason"] and "1 of 2" in risky[0]["reason"]
    tile, note = wp._goals_tile(risky, True)
    assert tile["tone"] == "bad" and tile["display"] == "1 at risk" and "Win Godrej" in note


def test_a_goal_due_soon_and_under_half_done_is_at_risk_but_one_that_is_half_done_is_not():
    soon = wp.goals_at_risk([goal(due_days=7)], [gtask("g1", "completed"), gtask("g1"), gtask("g1")], NOW)
    assert soon and soon[0]["level"] == "soon" and "only 1 of 3" in soon[0]["reason"]
    assert wp.goals_at_risk([goal(due_days=7)], [gtask("g1", "completed"), gtask("g1")], NOW) == []
    assert wp.goals_at_risk([goal(due_days=40)], [gtask("g1")], NOW) == []            # not due soon


def test_a_goal_whose_tasks_are_slipping_is_flagged_even_without_a_date():
    tasks = [gtask("g1", due_days=-3), gtask("g1", due_days=-2), gtask("g1", due_days=10), gtask("g1", due_days=12)]
    out = wp.goals_at_risk([goal()], tasks, NOW)
    assert out and out[0]["level"] == "slipping" and out[0]["reason"] == "2 of 4 tasks are overdue"
    assert wp.goals_at_risk([goal()], tasks[:2], NOW) == []                           # two tasks are too few to call it


def test_finished_closed_and_check_in_goals_are_never_at_risk():
    assert wp.goals_at_risk([goal(due_days=-5)], [gtask("g1", "completed")], NOW) == []
    assert wp.goals_at_risk([goal(due_days=-5, status="completed")], [], NOW) == []
    assert wp.goals_at_risk([goal(due_days=-5, source="daily_checkin")], [], NOW) == []
    assert wp.goals_at_risk([goal(due_days=-5)], [gtask("g1", "archived")], NOW)      # a goal with only archived tasks has no work done


def test_late_goals_come_first_and_three_or_more_make_the_tile_red():
    goals = [goal("a", "Soon", due_days=5), goal("b", "Late", due_days=-2), goal("c", "Slipping")]
    tasks = [gtask("a"), gtask("c", due_days=-1), gtask("c", due_days=-1), gtask("c")]
    risky = wp.goals_at_risk(goals, tasks, NOW)
    assert [r["title"] for r in risky] == ["Late", "Soon", "Slipping"]
    assert wp._goals_tile(risky, True)[0]["tone"] == "bad"


def test_no_goals_and_a_clean_set_of_goals_read_differently():
    assert wp._goals_tile([], False)[0]["available"] is False
    clean, note = wp._goals_tile([], True)
    assert clean["tone"] == "good" and clean["display"] == "None" and note is None


# ---------------------------------------------------------------- people
def test_the_people_tile_names_up_to_three_and_goes_red_at_three():
    t, note = wp._people_tile(watch("Asha", "Ravi"))
    assert t["display"] == "2 people" and t["tone"] == "warn" and t["detail"] == "Asha, Ravi" and note.startswith("Asha:")
    assert wp._people_tile(watch("A", "B", "C"))[0]["tone"] == "bad"
    one = wp._people_tile(watch("Asha"))[0]
    assert one["display"] == "1 person"
    clear, none_note = wp._people_tile(watch())
    assert clear["tone"] == "good" and clear["display"] == "Nobody stands out" and none_note is None


def test_a_watch_that_failed_says_so_instead_of_claiming_all_is_well():
    assert wp._people_tile({"error": True, "needs_attention": []})[0]["available"] is False
    assert wp._people_tile(None)[0]["available"] is False


# ---------------------------------------------------------------- what needs the owner
def test_needs_you_lists_the_worst_first_and_at_most_three():
    late = [{"customer_name": "Acme", "balance": "300000", "due_date": "2026-10-01", "status": "overdue", "currency_code": "INR"}]
    p = wp.compute(books(invoices_unpaid=late), [goal(due_days=-5)], [], watch("Asha", "Ravi"), NOW)
    assert len(p["needs_you"]) == 3
    assert not p["needs_you"][0].startswith("Asha")          # a red money or goal problem outranks the amber people note


def test_a_quiet_week_has_nothing_that_needs_you():
    p = wp.compute(books(bank_accounts=[{"account_name": "H", "account_type": "bank", "balance": 900000, "is_active": True}]),
                   [], [], watch(), NOW)
    assert p["needs_you"] == []


# ---------------------------------------------------------------- week on week
def test_the_first_week_has_no_arrows_and_the_second_week_shows_how_each_number_moved():
    first = wp.compute(books(), [goal(due_days=-5)], [], watch("Asha"), NOW)
    assert first["compared"] is False and all(t["change"] is None for t in first["tiles"])
    assert first["values"]["people"] == 1.0 and first["values"]["goals_at_risk"] == 1.0

    prev = {"cash_runway": 6.0, "overdue": 0.0, "goals_at_risk": 0.0, "people": 3.0}
    second = wp.compute(books(), [goal(due_days=-5)], [], watch("Asha"), NOW, prev)
    t = tiles(second)
    assert second["compared"] is True
    assert t["cash_runway"]["change"] == {"text": "down 1.5 months from last week", "tone": "bad", "direction": -1}
    assert t["goals_at_risk"]["change"]["tone"] == "bad" and t["goals_at_risk"]["change"]["direction"] == 1
    assert t["people"]["change"] == {"text": "down 2 from last week", "tone": "good", "direction": -1}
    assert t["owed_to_you"]["change"]["text"] == "same as last week"


def test_one_tile_that_cannot_be_worked_out_does_not_break_the_others(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("bad data")

    monkeypatch.setattr(wp, "_owed_tile", boom)
    p = wp.compute(books(), [], [], watch(), NOW)
    t = tiles(p)
    assert t["owed_to_you"]["available"] is False and "Could not be worked out" in t["owed_to_you"]["detail"]
    assert t["cash_runway"]["available"] and t["people"]["available"]


def test_the_notification_line_lists_the_tiles_that_have_numbers():
    line = wp.summary_line(wp.compute(books(), [], [], watch(), NOW))
    assert line.startswith("This week: Cash runway: 4.5 months") and "People needing attention: Nobody stands out" in line
    assert wp.summary_line(None) == "" and wp.summary_line({"tiles": []}) == ""


# ---------------------------------------------------------------- history in the database
def test_history_keeps_one_row_a_week_and_only_earlier_weeks_are_compared(offline_db):
    o = offline_db
    mon = datetime(2026, 11, 23, 6)
    assert wp.week_key(mon) == "2026-11-23" and wp.week_key(datetime(2026, 11, 29, 20)) == "2026-11-23"
    assert wp.previous_values(o.db, o.org, mon) is None
    wp.save_values(o.db, o.org, mon, {"values": {"people": 3.0}})
    wp.save_values(o.db, o.org, mon + timedelta(days=2), {"values": {"people": 2.0}})      # same week: replaced, not added
    assert o.db.pulse_history.count_documents({}) == 1
    assert wp.previous_values(o.db, o.org, mon) is None                                    # this week is not "last week"
    assert wp.previous_values(o.db, o.org, mon + timedelta(days=7)) == {"people": 2.0}


def test_build_pulse_never_raises(offline_db, monkeypatch):
    monkeypatch.setattr(wp, "compute", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    p = wp.build_pulse(offline_db.db, offline_db.org)
    assert p["error"] is True and p["tiles"] == []


# ---------------------------------------------------------------- the PDF and who may see it
def test_the_weekly_pdf_carries_the_pulse_only_when_given_one():
    import fitz

    pulse = wp.compute(books(), [goal(due_days=-5)], [], watch("Asha"), NOW)
    report = [{"employee_name": "Asha", "employee_email": "a@x.com", "department": "Sales", "metrics": {}, "ai_feedback": ""}]
    with_pulse = fitz.open(stream=generate_weekly_dept_pdf(report, "Acme Ltd", None, pulse), filetype="pdf")[0].get_text()
    assert "This week at a glance" in with_pulse and "Cash runway" in with_pulse and "4.5 months" in with_pulse
    assert "Needs you this week" in with_pulse
    assert "Rs 4.5 lakh" in with_pulse and "₹" not in with_pulse     # the PDF font has no rupee sign: it is written "Rs "
    without = fitz.open(stream=generate_weekly_dept_pdf(report, "Acme Ltd"), filetype="pdf")[0].get_text()
    assert "at a glance" not in without


class U:
    def __init__(self, uid, email):
        self.id = self.uid = uid
        self.email = email
        self.role = "owner"
        self.organization_id = None


@pytest.fixture
def api(offline_db):
    who = {"u": None}

    def current():
        if who["u"] is None:
            raise HTTPException(status_code=401, detail="Not authenticated")
        return who["u"]

    app.dependency_overrides[get_current_user] = current
    app.dependency_overrides[get_current_user_optional] = lambda: who["u"]
    now = datetime.utcnow()
    offline_db.db.tasks.insert_one({"organization_id": offline_db.org, "title": "Late one", "status": "pending", "priority": "medium",
                                    "assignee_email": offline_db.emp, "created_at": now - timedelta(days=20),
                                    "updated_at": now - timedelta(days=9), "due_date": iso(now - timedelta(days=6))})
    yield offline_db, who, TestClient(app)
    app.dependency_overrides.pop(get_current_user, None)
    app.dependency_overrides.pop(get_current_user_optional, None)


def test_only_the_owner_can_read_the_pulse_and_reading_it_saves_nothing(api):
    o, who, c = api
    url = f"/api/v1/reports/pulse?organization_id={o.org}"
    who["u"] = U("emp-uid", o.emp)
    assert c.get(url).status_code == 403
    who["u"] = U(o.owner_uid, o.owner_email)
    r = c.get(url)
    assert r.status_code == 200
    ids = [t["id"] for t in r.json()["pulse"]["tiles"]]
    assert ids == ["cash_runway", "owed_to_you", "sales", "goals_at_risk", "people"]
    assert o.db.pulse_history.count_documents({}) == 0


def test_a_member_never_gets_the_pulse_in_a_report_or_its_download(api):
    o, who, c = api
    who["u"] = U(o.owner_uid, o.owner_email)
    made = c.post("/api/v1/reports/generate", json={"organization_id": o.org, "period": "weekly"})
    assert made.status_code == 200, made.text
    assert made.json()["report"]["pulse"]["tiles"]
    stored = o.db.reports.find_one({})
    assert "pulse" not in stored["content"] and stored["owner_only"]["pulse"]["tiles"]
    assert o.db.pulse_history.count_documents({"organization_id": o.org}) == 1          # the week's numbers are remembered
    rid = made.json()["report"]["id"]

    who["u"] = U("emp-uid", o.emp)
    other = c.post("/api/v1/reports/generate", json={"organization_id": o.org, "period": "weekly"})
    assert other.status_code == 200 and "pulse" not in other.json()["report"]
    assert "owner_only" not in o.db.reports.find_one({"created_by": "emp-uid"})
    assert c.get(f"/api/v1/reports/download/{rid}?format=pdf").status_code == 200


def test_a_report_with_goals_and_tasks_missing_a_department_or_priority_still_downloads(api):
    o, who, c = api
    o.db.goals.insert_one({"organization_id": o.org, "title": "No department goal", "status": "active"})
    who["u"] = U(o.owner_uid, o.owner_email)
    made = c.post("/api/v1/reports/generate", json={"organization_id": o.org, "period": "weekly"})
    assert made.status_code == 200, made.text
    assert c.get(f"/api/v1/reports/download/{made.json()['report']['id']}?format=pdf").status_code == 200
