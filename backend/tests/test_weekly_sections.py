"""The owner's weekly sections after the pulse: money, goals, and what is waiting on the owner."""
from datetime import date, datetime, timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core import weekly_sections as ws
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
        "bills": [
            {"vendor_name": "V1", "total": "50000", "balance": "50000", "date": "2026-01-05", "due_date": "2026-11-25", "status": "open"},
            {"vendor_name": "V3", "total": "30000", "balance": "30000", "date": "2026-01-05", "due_date": "2026-11-01", "status": "overdue"},
        ],
        "payments": [{"amount": 100000, "date": "2026-11-10"}, {"amount": 150000, "date": "2026-10-10"}],
        "expenses": [
            {"account_name": "Travel", "total": 60000, "date": "2026-11-09"}, {"account_name": "Rent", "total": 40000, "date": "2026-11-01"},
            {"account_name": "Travel", "total": 30000, "date": "2026-10-09"}, {"account_name": "Rent", "total": 40000, "date": "2026-10-01"},
            {"account_name": "Rent", "total": 100000, "date": "2026-09-01"}, {"account_name": "Rent", "total": 100000, "date": "2026-08-01"},
        ],
        "bank_accounts": [{"account_name": "HDFC", "account_type": "bank", "balance": 450000, "is_active": True}],
        "truncated": [],
    }
    data.update(over)
    return data


def books(today=TODAY, **over):
    return {"organization_id": "o", "data": build_snapshot(raw(**over), today, "INR", 4)}


def lines(section):
    return {ln["id"]: ln for ln in section["lines"]}


# ================================================================================================ money
def test_without_zoho_books_the_money_section_says_why():
    m = ws.money_section(None, NOW)
    assert m["available"] is False and "Zoho Books is not connected" in m["why"] and m["lines"] == []


def test_the_months_figures_compare_the_month_so_far_with_last_month_in_full():
    m = ws.money_section(books(), NOW)
    ln = lines(m)
    assert list(ln) == ["invoiced", "collected", "spent", "profit", "bills"]
    assert ln["invoiced"]["display"] == "₹4.0 lakh so far"
    assert "Last month in full: ₹2.0 lakh" in ln["invoiced"]["detail"] and "On pace for +" in ln["invoiced"]["detail"] and "(an estimate)" in ln["invoiced"]["detail"]
    assert ln["invoiced"]["tone"] == "good"
    assert ln["collected"]["display"] == "₹1.0 lakh so far"
    assert ln["spent"]["display"] == "₹1.0 lakh so far" and "Last month in full: ₹70,000" in ln["spent"]["detail"] and ln["spent"]["tone"] == "neutral"
    assert any("by month" in n for n in m["notes"])


def test_the_profit_is_labelled_an_estimate_and_goes_red_when_negative():
    ln = lines(ws.money_section(books(), NOW))
    assert "estimate" in ln["profit"]["label"] and ln["profit"]["tone"] == "good"
    loss = books(invoices_year=[{"customer_name": "A", "date": "2026-11-05", "total": "10000", "status": "paid", "currency_code": "INR"}])
    assert lines(ws.money_section(loss, NOW))["profit"]["tone"] == "bad"


def test_the_month_start_makes_no_pace_estimate_and_a_finished_month_gives_the_real_change():
    early = lines(ws.money_section(books(date(2026, 11, 3)), datetime(2026, 11, 3, 6)))
    assert "On pace" not in early["invoiced"]["detail"]
    done = lines(ws.money_section(books(date(2026, 11, 30)), datetime(2026, 11, 30, 6)))
    assert done["invoiced"]["display"] == "₹4.0 lakh" and "+100% vs last month's ₹2.0 lakh" in done["invoiced"]["detail"]


def test_a_last_month_that_was_not_fully_read_gets_no_comparison():
    ln = lines(ws.money_section(books(truncated=["sales"]), NOW))
    assert "not fully read" in ln["invoiced"]["detail"] and ln["invoiced"]["tone"] == "neutral"


def test_bills_show_what_is_overdue_and_due_against_the_cash():
    bills = lines(ws.money_section(books(), NOW))["bills"]
    assert bills["display"] == "₹80,000" and "₹30,000 overdue" in bills["detail"] and "₹50,000 due in 7 days" in bills["detail"]
    assert "Cash covers all of it" in bills["detail"] and bills["tone"] == "good"
    none = lines(ws.money_section(books(bills=[]), NOW))["bills"]
    assert none["detail"] == "No open bills." and none["display"] == "₹0"


def test_the_three_customers_who_owe_the_most_are_named():
    unpaid = [{"customer_name": n, "balance": str(a), "due_date": "2026-10-01", "status": "overdue", "currency_code": "INR"}
              for n, a in (("Acme", 400000), ("Beta", 300000), ("Gamma", 200000), ("Delta", 100000))]
    m = ws.money_section(books(invoices_unpaid=unpaid), NOW)
    assert [u["customer"] for u in m["unpaid"]] == ["Acme", "Beta", "Gamma"] and m["unpaid"][0]["display"] == "₹4.0 lakh"


def test_an_expense_that_jumped_is_named_with_what_it_was_before():
    m = ws.money_section(books(), NOW)
    assert m["jumps"] and m["jumps"][0]["label"] == "Travel" and "up 100% from ₹30,000" in m["jumps"][0]["display"]
    calm = ws.money_section(books(expenses=[{"account_name": "Rent", "total": 40000, "date": "2026-11-01"},
                                            {"account_name": "Rent", "total": 40000, "date": "2026-10-01"}]), NOW)
    assert calm["jumps"] == [] and "No category rose sharply" in calm["jumps_note"]


def test_old_figures_are_dated():
    m = ws.money_section(books(date(2026, 11, 16)), NOW)
    assert any("as of 16 Nov" in n for n in m["notes"])


# ================================================================================================ goals
def goal(gid="g1", title="Win Godrej", due_days=None, status="active", **extra):
    g = {"_id": gid, "title": title, "status": status}
    if due_days is not None:
        g["due_date"] = iso(NOW + timedelta(days=due_days))
    g.update(extra)
    return g


def gt(gid, status="pending", done_days_ago=None, due_days=None, **extra):
    t = {"goal_id": gid, "title": extra.pop("title", "A task"), "status": status, "assignee_email": extra.pop("who", "a@x.com")}
    if done_days_ago is not None:
        t["completed_at"] = iso(NOW - timedelta(days=done_days_ago))
    if due_days is not None:
        t["due_date"] = iso(NOW + timedelta(days=due_days))
    t.update(extra)
    return t


def test_a_goal_shows_progress_days_left_forecast_and_the_blocker():
    tasks = [gt("g1", "completed", 2), gt("g1", "completed", 5), gt("g1", "pending", title="Get sign-off", who="ravi@x.com", due_days=-4), gt("g1", "pending")]
    s = ws.goals_section([goal(due_days=5)], tasks, NOW)
    g = s["goals"][0]
    assert (g["percent"], g["done"], g["total"], g["days_left"]) == (50, 2, 4, 5)
    assert g["forecast"] == "At the last two weeks' pace it finishes about 9 days after its date (an estimate)."
    assert g["blocker"] == "“Get sign-off” is 4 days late, with ravi@x.com."
    # half done and not yet due is not "at risk", but the pace says it will miss its date, so it is amber and says so
    assert g["level"] == "pace" and g["tone"] == "warn" and "will miss its date" in g["status_line"] and s["at_risk"] == 0


def test_the_flag_line_says_why_without_repeating_the_numbers_and_late_goals_count_days_the_same_way():
    late = ws.goals_section([goal(due_days=-4)], [gt("g1", "completed", 1), gt("g1")], NOW)["goals"][0]
    assert late["days_left"] == -4 and late["status_line"] == "Past its date and not finished."
    soon = ws.goals_section([goal(due_days=8)], [gt("g1", "completed", 1), gt("g1"), gt("g1"), gt("g1")], NOW)["goals"][0]
    assert soon["days_left"] == 8 and soon["status_line"] == "Due soon and under half done."
    tasks = [gt("g1", due_days=-3), gt("g1", due_days=-2), gt("g1", due_days=10), gt("g1", due_days=12)]
    assert ws.goals_section([goal()], tasks, NOW)["goals"][0]["status_line"] == "2 of 4 tasks are overdue."


def test_a_goal_with_no_recent_progress_says_there_is_no_forecast():
    g = ws.goals_section([goal(due_days=30)], [gt("g1", "completed", 20), gt("g1")], NOW)["goals"][0]
    assert "No task was finished in the last two weeks" in g["forecast"]


def test_a_goal_on_pace_and_one_with_no_date_are_forecast_differently():
    on_pace = ws.goals_section([goal(due_days=30)], [gt("g1", "completed", 1), gt("g1", "completed", 2), gt("g1")], NOW)["goals"][0]
    assert on_pace["forecast"] == "At the last two weeks' pace it finishes by its date (an estimate)." and on_pace["level"] == "on_track"
    undated = ws.goals_section([goal()], [gt("g1", "completed", 1), gt("g1"), gt("g1")], NOW)["goals"][0]
    assert undated["forecast"].startswith("At the last two weeks' pace, about 4 more weeks")


def test_a_finished_goal_waiting_for_review_and_a_goal_with_no_tasks_read_plainly():
    done = ws.goals_section([goal(due_days=3)], [gt("g1", "completed", 1)], NOW)["goals"][0]
    assert done["level"] == "all_done" and done["forecast"] == "Every task is done." and done["tone"] == "good"
    empty = ws.goals_section([goal()], [], NOW)["goals"][0]
    assert empty["percent"] is None and empty["status_line"] == "Nothing is planned for it yet." and empty["forecast"] == "" and empty["blocker"] is None


def test_the_blocker_prefers_blocked_work_then_late_work_then_unassigned_work():
    blocked = ws.goals_section([goal()], [gt("g1", "blocked", title="Waiting on legal", who="meera@x.com"), gt("g1", due_days=-9)], NOW)["goals"][0]
    assert blocked["blocker"] == "1 task blocked, starting with “Waiting on legal” (meera@x.com)."
    unassigned = ws.goals_section([goal()], [{"goal_id": "g1", "status": "pending", "title": "T"}], NOW)["goals"][0]
    assert unassigned["blocker"] == "1 open task has nobody assigned."
    assert ws.goals_section([goal()], [gt("g1", due_days=5)], NOW)["goals"][0]["blocker"] is None


def test_the_riskiest_goals_come_first_and_the_list_is_capped():
    goals = [goal(f"g{i}", f"Goal {i}", due_days=60 + i) for i in range(10)] + [goal("late", "Late one", due_days=-3)]
    s = ws.goals_section(goals, [gt(f"g{i}") for i in range(10)], NOW)
    assert s["goals"][0]["title"] == "Late one" and len(s["goals"]) == ws.MAX_GOALS and s["more"] == 3 and s["count"] == 11


def test_closed_and_check_in_goals_are_left_out():
    s = ws.goals_section([goal(status="completed"), goal("b", source="daily_checkin"), goal("c", status="pending_review")], [], NOW)
    assert s["goals"] == [] and s["count"] == 0


# ================================================================================================ what is waiting on the owner
OWNER = {"owner@x.com"}


def task(**kw):
    t = {"title": "T", "status": "pending", "assignee_email": "owner@x.com", "priority": "medium"}
    t.update(kw)
    return t


def groups(result):
    return {g["id"]: g for g in result["groups"]}


def test_a_goal_waiting_for_sign_off_is_listed_and_goes_red_after_a_week():
    waiting = {"title": "Launch Pune", "status": "pending_review", "updated_at": iso(NOW - timedelta(days=9))}
    g = groups(ws.owner_list([waiting], [], [], [], OWNER, NOW))["signoff"]
    assert g["items"] == ["“Launch Pune” is finished and waiting for your sign-off (9 days)"] and g["tone"] == "bad"
    recent = dict(waiting, updated_at=iso(NOW - timedelta(days=2)))
    assert groups(ws.owner_list([recent], [], [], [], OWNER, NOW))["signoff"]["tone"] == "warn"


def test_a_pending_co_owner_request_is_listed_and_a_decided_one_is_not():
    reqs = [{"requester_name": "Asha", "status": "pending", "created_at": iso(NOW - timedelta(days=3))},
            {"requester_name": "Old", "status": "approved", "created_at": iso(NOW - timedelta(days=30))}]
    g = groups(ws.owner_list([], [], reqs, [], OWNER, NOW))["access"]
    assert g["items"] == ["Asha asked to become a co-owner (3 days ago)"]


def test_escalated_tasks_and_the_owners_own_tasks_are_separated():
    tasks = [
        task(title="Big client call", assignee_email="ravi@x.com", owner_escalated=True, priority="high", due_date=iso(NOW - timedelta(days=2))),
        task(title="Sign the lease", due_date=iso(NOW - timedelta(days=3))),
        task(title="Review the budget", due_date=iso(NOW + timedelta(days=2))),
        task(title="Far away", due_date=iso(NOW + timedelta(days=30))),
        task(title="Someone else's", assignee_email="ravi@x.com", due_date=iso(NOW - timedelta(days=5))),
        task(title="Done already", status="completed", due_date=iso(NOW - timedelta(days=5))),
        task(title="Added by the bot", source="daily_checkin", due_date=iso(NOW - timedelta(days=5))),
    ]
    g = groups(ws.owner_list([], tasks, [], [], OWNER, NOW))
    assert g["escalated"]["items"] == ["“Big client call” with ravi@x.com (2 days late)"]
    assert g["yours_overdue"]["items"] == ["“Sign the lease” (3 days late)"]
    assert g["yours_soon"]["items"] == ["“Review the budget” (due Wed 25 Nov)"]
    assert "Someone else's" not in str(g) and "Far away" not in str(g) and "Added by the bot" not in str(g)


def test_meetings_without_minutes_are_listed_in_indian_time():
    g = groups(ws.owner_list([], [], [], [{"title": "Sales sync", "ended": datetime(2026, 11, 22, 20, 0)}], OWNER, NOW))["no_mom"]
    assert g["items"] == ["Sales sync (Mon 23 Nov)"]


def test_a_long_group_is_cut_and_a_quiet_week_says_nothing_is_waiting():
    many = [task(title=f"Late {i}", due_date=iso(NOW - timedelta(days=1 + i))) for i in range(8)]
    g = groups(ws.owner_list([], many, [], [], OWNER, NOW))["yours_overdue"]
    assert g["count"] == 8 and len(g["items"]) == 6 and g["items"][-1] == "and 3 more"
    quiet = ws.owner_list([], [], [], [], OWNER, NOW)
    assert quiet == {"total": 0, "groups": []}


# ================================================================================================ from the database, the PDF, the API
class U:
    def __init__(self, uid, email):
        self.id = self.uid = uid
        self.email = email
        self.role = "owner"
        self.organization_id = None


def test_the_database_side_finds_the_owner_and_never_lets_one_section_break_the_rest(offline_db, monkeypatch):
    o = offline_db
    assert o.owner_email.lower() in ws.owner_identity(o.db, o.org)
    o.db.owner_requests.insert_one({"org_id": o.org, "status": "pending", "requester_name": "Asha", "requester_email": "a@x.com",
                                    "created_at": iso(datetime.utcnow()), "token": "secret"})
    now = datetime.utcnow()
    out = ws.build_sections(o.db, o.org, now, None, [], [])
    assert out["money"]["available"] is False and out["goals"]["count"] == 0
    assert groups(out["owner_list"])["access"]["items"][0].startswith("Asha asked")
    assert "secret" not in str(out)

    monkeypatch.setattr(ws, "goals_section", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    broken = ws.build_sections(o.db, o.org, now, None, [], [])
    assert broken["goals"] == {"error": True} and broken["money"]["available"] is False and "groups" in broken["owner_list"]


def test_the_pdf_has_the_three_sections_and_leaves_them_out_without_a_pulse():
    import fitz

    sections = {
        "money": ws.money_section(books(), NOW),
        "goals": ws.goals_section([goal(due_days=-3, title="Win Godrej")], [gt("g1")], NOW),
        "owner_list": ws.owner_list([], [task(title="Sign the lease", due_date=iso(NOW - timedelta(days=3)))], [], [], OWNER, NOW),
    }
    pulse = {"tiles": [{"id": "x", "label": "Cash runway", "display": "4.5 months", "tone": "warn", "detail": "d", "change": None, "available": True}],
             "needs_you": [], "notes": [], "sections": sections}
    report = [{"employee_name": "Asha", "employee_email": "a@x.com", "department": "Sales", "metrics": {}, "ai_feedback": ""}]
    text = "\n".join(p.get_text() for p in fitz.open(stream=generate_weekly_dept_pdf(report, "Acme", None, pulse), filetype="pdf"))
    for needle in ("Money", "Invoiced this month", "Rs 4.0 lakh so far", "Expenses that jumped", "Travel", "Goals", "Win Godrej",
                   "days past its date", "Forecast:", "Waiting on you", "Sign the lease"):
        assert needle in text, needle
    assert "₹" not in text
    plain = "\n".join(p.get_text() for p in fitz.open(stream=generate_weekly_dept_pdf(report, "Acme"), filetype="pdf"))
    assert "Waiting on you" not in plain and "Expenses that jumped" not in plain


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
    offline_db.db.goals.insert_one({"organization_id": offline_db.org, "title": "Ship it", "status": "pending_review", "priority": "high",
                                    "updated_at": now - timedelta(days=8)})
    offline_db.db.tasks.insert_one({"organization_id": offline_db.org, "title": "Late one", "status": "pending", "priority": "medium",
                                    "assignee_email": offline_db.emp, "created_at": now - timedelta(days=20),
                                    "updated_at": now - timedelta(days=9), "due_date": iso(now - timedelta(days=6))})
    yield offline_db, who, TestClient(app)
    app.dependency_overrides.pop(get_current_user, None)
    app.dependency_overrides.pop(get_current_user_optional, None)


def test_the_owner_gets_the_sections_in_the_pulse_and_a_member_never_does(api):
    o, who, c = api
    url = f"/api/v1/reports/pulse?organization_id={o.org}"
    who["u"] = U("emp-uid", o.emp)
    assert c.get(url).status_code == 403
    who["u"] = U(o.owner_uid, o.owner_email)
    body = c.get(url).json()["pulse"]
    assert set(body["sections"]) == {"money", "goals", "owner_list"}
    assert groups(body["sections"]["owner_list"])["signoff"]["count"] == 1

    made = c.post("/api/v1/reports/generate", json={"organization_id": o.org, "period": "weekly"})
    assert made.status_code == 200, made.text
    stored = o.db.reports.find_one({})
    assert "sections" not in str(stored["content"]) and stored["owner_only"]["pulse"]["sections"]["owner_list"]["total"] >= 1
    who["u"] = U("emp-uid", o.emp)
    other = c.post("/api/v1/reports/generate", json={"organization_id": o.org, "period": "weekly"})
    assert other.status_code == 200 and "pulse" not in other.json()["report"]
    assert c.get(f"/api/v1/reports/download/{made.json()['report']['id']}?format=pdf").status_code == 200
