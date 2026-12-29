"""The CRM box on the owner dashboard: the owner's own records, each marked with what it counts toward. Read-only, offline."""
import time
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import app.api.zoho_crm as crm_api
from app.core.zoho import crm_dashboard, crm_data
from app.core.zoho.base import SCOPE_CRM

TODAY = date(2026, 12, 15)


def deal(name, amount, stage, chance, closing, owner="me@x.test", changed="2026-12-14", account="Acme Traders"):
    return {"id": f"d-{name}", "Deal_Name": name, "Amount": amount, "Stage": stage, "Probability": chance, "Closing_Date": closing,
            "Owner": {"name": owner.split("@")[0], "email": owner}, "Account_Name": {"name": account},
            "Modified_Time": f"{changed}T10:00:00+05:30"}


def lead(name, status="Contacted", created="2026-12-01", last="2026-12-14", owner="me@x.test"):
    return {"id": f"l-{name}", "Full_Name": name, "Company": "Tara Foods", "Lead_Status": status, "Lead_Source": "Website",
            "Owner": {"name": owner.split("@")[0], "email": owner}, "Created_Time": f"{created}T09:00:00+05:30",
            "Last_Activity_Time": f"{last}T09:00:00+05:30" if last else None}


SAMPLE = {
    "Deals": [deal("A", 100, "Qualification", 10, "2026-12-20"),                       # open, closes this month
              deal("B", 50, "Proposal", 40, "2026-11-01", "you@x.test", "2026-10-01"),  # open, past due, stuck
              deal("C", 999, "Closed Won", 100, "2026-12-01"),
              deal("D", 7, "Dropped", 0, "2026-12-01"),
              deal("E", 5, "On Hold", 0, None)],                                         # open, no date
    "Leads": [lead("Asha", created="2026-12-14", last="2026-12-14"),                    # new, active
              lead("Bela", created="2026-11-01", last="2026-12-01", owner="you@x.test"),  # quiet
              lead("Chet", created="2026-11-02", last=None)],                            # quiet (never any activity)
    "Calls": [{"Subject": "Follow up", "Call_Start_Time": "2026-12-14T11:00:00+05:30", "What_Id": {"name": "Acme Traders"}, "Owner": {"name": "me"}}],
    "Events": [{"Event_Title": "Review", "Start_DateTime": "2026-12-15T15:00:00+05:30", "What_Id": None, "Owner": {"name": "you"}}],
    "partial": ["Leads"], "unreadable": [], "read_at": 1_800_000_000,
}


def by_name(rows):
    return {r["name"]: r for r in rows}


# ===================================================================================== what each record counts toward
def test_every_deal_is_marked_with_what_it_counts_toward():
    deals = by_name(crm_dashboard.build(SAMPLE, TODAY)["deals"])
    assert deals["A"]["status"] == "open" and deals["A"]["this_month"] and not deals["A"]["past_due"] and not deals["A"]["stuck"]
    assert deals["B"]["status"] == "open" and deals["B"]["past_due"] and deals["B"]["stuck"] and not deals["B"]["this_month"]
    assert deals["C"]["status"] == "won" and not (deals["C"]["this_month"] or deals["C"]["past_due"] or deals["C"]["stuck"])
    assert deals["D"]["status"] == "lost"
    # "On Hold" has a 0% chance but is still open; a deal with no closing date is never past due
    assert deals["E"]["status"] == "open" and not deals["E"]["past_due"] and deals["E"]["close"] is None


def test_every_lead_is_marked_new_or_quiet():
    leads = by_name(crm_dashboard.build(SAMPLE, TODAY)["leads"])
    assert leads["Asha"]["is_new"] and not leads["Asha"]["quiet"]
    assert not leads["Bela"]["is_new"] and leads["Bela"]["quiet"]
    assert leads["Chet"]["quiet"] and leads["Chet"]["last_activity"] is None


def test_the_box_agrees_with_what_lets_talk_says():
    """Same rules, same numbers: the dashboard and a chat answer must not disagree."""
    box = crm_dashboard.build(SAMPLE, TODAY)
    chat = crm_data.summarise(SAMPLE, "", "me@x.test", TODAY)
    open_deals = [d for d in box["deals"] if d["status"] == "open"]
    money = lambda rows: f"{len(rows)} deals worth {sum(d['amount'] for d in rows):,.0f}"  # noqa: E731
    assert f"Open deals: {money(open_deals)}." in chat
    assert f"Closing this month: {money([d for d in open_deals if d['this_month']])}." in chat
    assert f"Open but past the closing date: {money([d for d in open_deals if d['past_due']])}." in chat
    assert f"Open with no change for 14+ days: {money([d for d in open_deals if d['stuck']])}." in chat
    assert f"New in the last 7 days: {sum(1 for r in box['leads'] if r['is_new'])}." in chat
    assert f"No activity in the last 7 days: {sum(1 for r in box['leads'] if r['quiet'])}." in chat


def test_stages_come_earliest_first_and_only_open_deals_count():
    box = crm_dashboard.build(SAMPLE, TODAY)
    assert box["stage_order"] == ["On Hold", "Qualification", "Proposal"]  # by average win chance: 0, 10, 40
    assert "Closed Won" not in box["stage_order"] and "Dropped" not in box["stage_order"]


def test_team_view_only_when_the_login_sees_more_than_one_person():
    assert crm_dashboard.build(SAMPLE, TODAY)["sees_team"] is True
    mine = {"Deals": [deal("A", 1, "Open", 10, "2026-12-20")], "Leads": [lead("Asha")]}
    assert crm_dashboard.build(mine, TODAY)["sees_team"] is False


def test_recent_calls_and_meetings_come_newest_first_and_notes_pass_through():
    box = crm_dashboard.build(SAMPLE, TODAY)
    assert [a["title"] for a in box["activity"]] == ["Review", "Follow up"]
    assert box["activity"][0]["kind"] == "meeting" and box["activity"][1]["kind"] == "call" and box["activity"][1]["about"] == "Acme Traders"
    assert box["partial"] == ["Leads"] and box["unreadable"] == [] and box["read_at"]


def test_odd_records_do_not_break_it():
    data = {"Deals": [{"id": "x"}, {"Deal_Name": "N", "Amount": "not a number", "Closing_Date": "soon", "Probability": "high"}],
            "Leads": [{"id": "y"}], "Calls": [{}], "Events": None}
    box = crm_dashboard.build(data, TODAY)
    assert len(box["deals"]) == 2 and box["deals"][1]["amount"] == 0 and box["deals"][1]["probability"] is None
    assert crm_dashboard.build({}, TODAY)["deals"] == []


# ===================================================================================== the endpoint
def person(uid, email, claims=None):
    return SimpleNamespace(id=uid, uid=uid, email=email, custom_claims=claims or {})


@pytest.fixture
def world(offline_db, monkeypatch):
    crm_data._cache.clear()
    offline_db.owner = person(offline_db.owner_uid, offline_db.owner_email, {"role": "owner"})
    offline_db.emp_user = person("emp-uid", offline_db.emp)
    offline_db.reads = []

    async def fake_get(token, module):
        offline_db.reads.append(module)
        return (SAMPLE.get(module) or []) if module in ("Deals", "Leads", "Calls", "Events") else [], False

    monkeypatch.setattr(crm_data, "_get", fake_get)
    return offline_db


def connect(w, scope=SCOPE_CRM):
    w.db.zoho_tokens.insert_one({"user_id": w.owner_uid, "access_token": "token-owner", "scope": scope})


async def test_only_the_owner_sees_it(world):
    connect(world)
    with pytest.raises(HTTPException) as e:
        await crm_api.dashboard(organization_id=world.org, current_user=world.emp_user)
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        await crm_api.dashboard(organization_id=None, current_user=world.owner)
    assert e.value.status_code == 400
    assert world.reads == []  # nothing was read for the person who may not see it


async def test_not_connected_says_so(world):
    assert await crm_api.dashboard(organization_id=world.org, current_user=world.owner) == {"state": "off"}


async def test_connected_before_crm_was_part_of_it_asks_to_reconnect(world):
    connect(world, scope="ZohoCalendar.event.ALL")
    out = await crm_api.dashboard(organization_id=world.org, current_user=world.owner)
    assert out["state"] == "reconnect" and "connect" in out["message"].lower() and world.reads == []


async def test_connected_shows_their_own_records_and_never_a_token(world):
    connect(world)
    out = await crm_api.dashboard(organization_id=world.org, current_user=world.owner)
    assert out["state"] == "live" and len(out["deals"]) == 5 and len(out["leads"]) == 3
    assert "token-owner" not in repr(out)


async def test_an_expired_sign_in_asks_to_reconnect(world, monkeypatch):
    connect(world)

    async def dead(self, user_id):
        return None

    monkeypatch.setattr("app.core.zoho.base.ZohoOAuth.get_valid_token", dead)
    out = await crm_api.dashboard(organization_id=world.org, current_user=world.owner)
    assert out["state"] == "reconnect" and "Reconnect Zoho" in out["message"]


async def test_zoho_refusing_everything_is_an_error_message_not_a_crash(world, monkeypatch):
    connect(world)

    async def refuse(token, module):
        raise crm_data.CrmReadError("Zoho CRM refused (INVALID_TOKEN)")

    monkeypatch.setattr(crm_data, "_get", refuse)
    out = await crm_api.dashboard(organization_id=world.org, current_user=world.owner)
    assert out["state"] == "error" and out["message"]


async def test_refresh_reads_again_but_not_over_and_over(world):
    connect(world)
    await crm_api.dashboard(organization_id=world.org, current_user=world.owner)
    first = len(world.reads)
    await crm_api.dashboard(organization_id=world.org, current_user=world.owner)
    assert len(world.reads) == first  # remembered for a few minutes
    await crm_api.dashboard(organization_id=world.org, refresh=True, current_user=world.owner)
    assert len(world.reads) == first  # just read: Refresh is ignored so Zoho is not hammered
    crm_data._cache[world.owner_uid] = (time.monotonic() - 120, crm_data._cache[world.owner_uid][1])
    await crm_api.dashboard(organization_id=world.org, refresh=True, current_user=world.owner)
    assert len(world.reads) == first * 2


async def test_only_get_requests_are_ever_made_to_zoho():
    import inspect

    source = inspect.getsource(crm_data) + inspect.getsource(crm_dashboard) + inspect.getsource(crm_api)
    assert not any(verb in source for verb in (".post(", ".put(", ".delete(", ".patch("))
