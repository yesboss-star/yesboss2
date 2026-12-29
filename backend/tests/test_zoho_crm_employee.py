"""The Sales tab of My Day: one salesperson's own CRM numbers. Read-only, offline."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import HTTPException

import app.api.zoho_crm as crm_api
from app.core.zoho import crm_data, crm_employee
from app.core.zoho.base import SCOPE_CRM

IST = timezone(timedelta(hours=5, minutes=30))
TODAY = date(2026, 12, 15)                                  # a Tuesday: the week is Dec 14 to 20
NOW = datetime(2026, 12, 15, 15, 0, tzinfo=IST)
ME = {"me@x.test"}


def owner(email):
    return {"name": email.split("@")[0], "email": email}


def deal(name, amount, stage, chance, closing, who="me@x.test", changed="2026-12-14"):
    return {"id": f"d-{name}", "Deal_Name": name, "Amount": amount, "Stage": stage, "Probability": chance, "Closing_Date": closing,
            "Owner": owner(who), "Account_Name": {"name": "Acme"}, "Modified_Time": f"{changed}T10:00:00+05:30"}


def lead(name, created, last="2026-12-14", who="me@x.test"):
    return {"id": f"l-{name}", "Full_Name": name, "Company": "Tara", "Lead_Status": "Contacted", "Lead_Source": "Web", "Owner": owner(who),
            "Created_Time": f"{created}T09:00:00+05:30", "Last_Activity_Time": f"{last}T09:00:00+05:30" if last else None}


def call(subject, start, kind="Outbound", who="me@x.test", status="Completed"):
    return {"Subject": subject, "Call_Type": kind, "Call_Status": status, "Call_Start_Time": start, "Owner": owner(who), "What_Id": {"name": "Acme"}}


def meeting(title, start, who="me@x.test"):
    return {"Event_Title": title, "Start_DateTime": start, "Owner": owner(who), "What_Id": None}


SAMPLE = {
    "Deals": [deal("A", 100, "Qualification", 10, "2026-12-20"),
              deal("B", 50, "Proposal", 40, "2026-11-01", changed="2026-10-01"),               # open, late, stuck
              deal("W1", 1000, "Closed Won", 100, "2026-12-15"),                                 # won today: week and month
              deal("W2", 400, "Closed Won", 100, "2026-12-02"),                                  # won this month, not this week
              deal("W3", 9999, "Closed Won", 100, "2026-11-20"),                                 # won last month
              deal("L", 7, "Dropped", 0, "2026-12-03"),
              deal("OTHER", 5000, "Closed Won", 100, "2026-12-15", who="you@x.test")],           # someone else's
    "Leads": [lead("New today", "2026-12-15"), lead("Mon", "2026-12-14"), lead("Earlier", "2026-12-02", last=None),
              lead("Last week", "2026-12-10"), lead("Theirs", "2026-12-15", who="you@x.test")],
    "Calls": [call("Today 10", "2026-12-15T10:00:00+05:30"), call("Mon", "2026-12-14T11:00:00+05:30"),
              call("Last week", "2026-12-09T11:00:00+05:30"),
              call("Inbound", "2026-12-15T09:00:00+05:30", "Inbound"), call("Missed", "2026-12-15T08:00:00+05:30", "Missed"),
              call("Later today", "2026-12-15T17:00:00+05:30", status="Scheduled"),               # planned, not made yet
              call("Missed plan", "2026-12-15T09:30:00+05:30", status="Overdue"),                  # planned for this morning, never made
              call("Not mine", "2026-12-15T10:30:00+05:30", who="you@x.test"),
              call("Ancient", "2026-09-01T10:00:00+05:30")],
    "Events": [meeting("Done today", "2026-12-15T12:30:00+05:30"), meeting("Evening", "2026-12-15T16:30:00+05:30"),
               meeting("Yesterday", "2026-12-14T15:00:00+05:30"), meeting("Not mine", "2026-12-15T13:00:00+05:30", "you@x.test")],
    "partial": [], "unreadable": [],
}


def by(rows, key="name"):
    return {r[key] if key in r else r["title"]: r for r in rows}


def figures(data=SAMPLE, emails=ME):
    return crm_employee.build(data, emails, TODAY, NOW)


# ===================================================================================== the numbers
def test_only_their_own_records_are_used():
    out = figures()
    assert "OTHER" not in by(out["deals"]) and "Theirs" not in by(out["leads"])
    assert "Not mine" not in by(out["calls"], "title") and "Not mine" not in by(out["meetings"], "title")
    assert "Not mine" not in [p["title"] for p in out["plan"]]


def test_calls_made_are_outbound_calls_that_really_happened():
    out = figures()
    assert [c["title"] for c in out["calls"]] == ["Today 10", "Mon", "Last week"]  # no inbound, missed, scheduled or ancient call
    assert out["kpis"]["calls"]["week"] == 2 and out["kpis"]["calls"]["month"] == 3
    assert all(c["week"] for c in out["calls"][:2]) and not out["calls"][2]["week"] and out["calls"][2]["month"]


def test_new_leads_are_counted_by_the_week_and_the_month():
    out = figures()
    assert out["kpis"]["leads"] == {**out["kpis"]["leads"], "week": 2, "month": 4}   # today and Monday; plus Dec 2 and Dec 10 for the month
    assert by(out["leads"])["Earlier"]["quiet"] and not by(out["leads"])["New today"]["quiet"]


def test_deals_won_and_revenue_follow_the_closing_date():
    out = figures()
    assert out["kpis"]["won"]["week"] == 1 and out["kpis"]["won"]["month"] == 2
    assert out["kpis"]["revenue"]["week"] == 1000 and out["kpis"]["revenue"]["month"] == 1400   # last month's deal and the other person's are out
    won = by(out["deals"])
    assert won["W1"]["closed_week"] and won["W1"]["closed_month"] and not won["W2"]["closed_week"] and won["W2"]["closed_month"]
    assert not won["W3"]["closed_month"] and not won["A"]["closed_month"]   # an open deal never counts as won


def test_the_last_seven_days_end_today():
    days = figures()["kpis"]["calls"]["days"]
    assert [d["day"] for d in days] == [f"2026-12-{n:02d}" for n in range(9, 16)]
    assert days[-1]["value"] == 1 and days[-2]["value"] == 1 and days[0]["value"] == 1 and sum(d["value"] for d in days) == 3
    assert figures()["kpis"]["revenue"]["days"][-1]["value"] == 1000


def test_today_lists_what_is_done_and_what_is_still_to_come():
    plan = figures()["plan"]
    assert [(p["title"], p["future"]) for p in plan] == [("Missed plan", True), ("Today 10", False), ("Done today", False), ("Evening", True), ("Later today", True)]
    assert [p["kind"] for p in plan] == ["call", "call", "meeting", "meeting", "call"]


def test_late_and_stuck_deals_use_the_owner_dashboards_rules():
    deals = by(figures()["deals"])
    assert deals["B"]["past_due"] and deals["B"]["stuck"] and not deals["A"]["past_due"] and not deals["A"]["stuck"]


def test_stages_come_earliest_first():
    assert figures()["stage_order"] == ["Qualification", "Proposal"]


def test_without_owner_emails_what_zoho_showed_is_used():
    data = {"Deals": [{"Deal_Name": "X", "Amount": 5, "Stage": "Open", "Probability": 10, "Owner": {"name": "someone"}}], "Leads": []}
    assert len(crm_employee.build(data, ME, TODAY, NOW)["deals"]) == 1


def test_the_zoho_email_counts_too():
    data = {"Deals": [deal("Z", 5, "Open", 10, "2026-12-20", who="zoho@x.test"), deal("Y", 5, "Open", 10, "2026-12-20", who="you@x.test")]}
    assert [d["name"] for d in crm_employee.build(data, ME | {"zoho@x.test"}, TODAY, NOW)["deals"]] == ["Z"]
    assert crm_employee.build(data, ME, TODAY, NOW)["deals"] == []


def test_odd_records_do_not_break_it():
    data = {"Deals": [{"id": "x"}], "Leads": [{}], "Calls": [{"Call_Start_Time": "soon"}, {}], "Events": [{"Start_DateTime": None}]}
    out = crm_employee.build(data, ME, TODAY, NOW)
    assert out["calls"] == [] and out["meetings"] == [] and out["plan"] == []
    assert crm_employee.build({}, ME, TODAY, NOW)["kpis"]["calls"]["week"] == 0


# ===================================================================================== the endpoint
def person(uid, email):
    return SimpleNamespace(id=uid, uid=uid, email=email, custom_claims={})


@pytest.fixture
def world(offline_db, monkeypatch):
    crm_data._cache.clear()
    env = offline_db
    env.db.organizations.update_one({"_id": ObjectId(env.org)}, {"$set": {"features": {"employee_dashboard": True}}})
    env.db.org_chart_members.update_one({"email": env.emp}, {"$set": {"department": "Sales"}})
    env.sales = person("emp-uid", env.emp)
    env.other = person("mgr-uid", env.mgr)            # not in Sales
    env.reads, env.tokens = [], []

    async def fake_get(token, module):
        env.tokens.append(token)
        env.reads.append(module)
        return [r for r in (SAMPLE.get(module) or [])], False

    monkeypatch.setattr(crm_data, "_get", fake_get)
    return env


def connect(w, uid="emp-uid", token="token-emp", scope=SCOPE_CRM):
    w.db.zoho_tokens.insert_one({"user_id": uid, "access_token": token, "scope": scope, "zoho_mail_id": "emp@zoho.test"})


async def test_a_salesperson_sees_their_own_crm(world):
    connect(world)
    out = await crm_api.my_crm(organization_id=world.org, current_user=world.sales)
    assert out["state"] == "live" and out["kpis"]["calls"]["month"] >= 0 and "deals" in out
    assert set(world.tokens) == {"token-emp"} and "token-emp" not in repr(out)


async def test_only_people_in_sales_get_it(world):
    connect(world)
    for who in (world.other, person(world.owner_uid, world.owner_email)):
        with pytest.raises(HTTPException) as e:
            await crm_api.my_crm(organization_id=world.org, current_user=who)
        assert e.value.status_code == 403
    assert world.reads == []                         # nothing was read for the person who may not see it


async def test_a_second_department_can_still_have_the_sales_tab(world):
    world.db.org_chart_members.update_one({"email": world.mgr}, {"$set": {"department": "Finance", "departments": ["Finance", "Sales"]}})
    connect(world, uid="mgr-uid", token="token-mgr")
    out = await crm_api.my_crm(organization_id=world.org, current_user=world.other)
    assert out["state"] == "live" and set(world.tokens) == {"token-mgr"}


async def test_company_with_the_employee_dashboard_off_gets_nothing(world):
    world.db.organizations.update_one({"_id": ObjectId(world.org)}, {"$set": {"features": {"employee_dashboard": False}}})
    connect(world)
    with pytest.raises(HTTPException) as e:
        await crm_api.my_crm(organization_id=world.org, current_user=world.sales)
    assert e.value.status_code == 403


async def test_not_connected_and_old_connection_say_so(world):
    assert await crm_api.my_crm(organization_id=world.org, current_user=world.sales) == {"state": "off"}
    connect(world, scope="ZohoCalendar.event.ALL")
    out = await crm_api.my_crm(organization_id=world.org, current_user=world.sales)
    assert out["state"] == "reconnect" and world.reads == []


async def test_two_people_each_read_with_their_own_sign_in(world):
    world.db.org_chart_members.update_one({"email": world.mgr}, {"$set": {"department": "Sales"}})
    connect(world)
    connect(world, uid="mgr-uid", token="token-mgr")
    await crm_api.my_crm(organization_id=world.org, current_user=world.sales)
    first = set(world.tokens)
    await crm_api.my_crm(organization_id=world.org, current_user=world.other)
    assert first == {"token-emp"} and set(world.tokens) == {"token-emp", "token-mgr"}


# ===================================================================================== the Calls read
async def test_a_company_without_a_call_status_field_still_gets_its_calls(monkeypatch):
    asked = []

    class Resp:
        def __init__(self, code, body=None):
            self.status_code, self._body, self.content = code, body or {}, b"{}"

        def json(self):
            return self._body

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, params):
            asked.append(params["fields"])
            if "Call_Status" in params["fields"]:
                return Resp(400, {"code": "INVALID_DATA"})
            return Resp(200, {"data": [{"Subject": "x"}], "info": {"more_records": False}})

    monkeypatch.setattr(crm_data.httpx, "AsyncClient", Client)
    rows, more = await crm_data._get("t", "Calls")
    assert rows == [{"Subject": "x"}] and not more
    assert "Call_Status" in asked[0] and "Call_Status" not in asked[1]
