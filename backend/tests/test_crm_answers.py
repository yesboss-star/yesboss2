"""CRM questions in Let's Talk: each person's own records, read-only, with totals worked out in code."""
from datetime import date

import pytest

from app.core.zoho import crm_data
from app.core.zoho.base import SCOPE_CRM

TODAY = date(2026, 12, 15)


def deal(name, amount, stage, chance, closing, owner="me@x.test", changed="2026-12-14", account="Acme Traders"):
    return {"Deal_Name": name, "Amount": amount, "Stage": stage, "Probability": chance, "Closing_Date": closing,
            "Owner": {"name": owner.split("@")[0], "email": owner}, "Account_Name": {"name": account},
            "Modified_Time": f"{changed}T10:00:00+05:30"}


@pytest.fixture(autouse=True)
def clean():
    crm_data._cache.clear()


def test_figures_are_worked_out_here():
    data = {"Deals": [deal("A", 100, "Suspect", 1, "2026-12-20"), deal("B", 50, "Proposal", 40, "2026-11-01", "you@x.test", "2026-10-01"),
                      deal("C", 999, "Closed Won", 100, "2026-12-01"), deal("D", 7, "Dropped", 0, "2026-12-01")],
            "Leads": [], "partial": ["Deals"], "unreadable": ["Calls"]}
    out = crm_data.summarise(data, "how is acme traders doing", "ME@x.test", TODAY)
    assert "Open deals: 2 deals worth 150." in out and "1 deals worth 999 won, 1 deals worth 7 lost" in out
    assert "Closing this month: 1 deals worth 100. Open but past the closing date: 1 deals worth 50." in out
    assert "Open with no change for 14+ days: 1 deals worth 50." in out
    assert "This person's own: open 1 deals worth 100" in out
    assert "Records named in the question:" in out
    assert "Only the newest records were read for: Deals (4)" in out and "Could not be read: Calls" in out


def test_on_hold_is_still_open():
    assert crm_data._closed({"Stage": "On Hold", "Probability": 0}) == ""
    assert crm_data._closed({"Stage": "Dropped", "Probability": 0}) == "lost"


def test_only_crm_questions_bring_in_the_crm():
    for yes in ("which deals close this month?", "how many leads came in", "show my pipeline", "CRM update"):
        assert crm_data.about_crm(yes), yes
    for no in ("who will lead the meeting", "what are my tasks today", "book a meeting at 4"):
        assert not crm_data.about_crm(no), no


async def test_each_person_reads_with_their_own_sign_in(offline_db, monkeypatch):
    o = offline_db
    used = []

    async def fake_get(token, module):
        used.append(token)
        return ([deal(token, 1, "Open", 10, "2026-12-20")] if module == "Deals" else []), False

    monkeypatch.setattr(crm_data, "_get", fake_get)
    for who in ("a", "b"):
        o.db.zoho_tokens.insert_one({"user_id": who, "access_token": f"token-{who}", "scope": SCOPE_CRM})
    a, b = await crm_data.prompt_block(o.db, "a", "", "deals"), await crm_data.prompt_block(o.db, "b", "", "deals")
    assert "token-a" in a and "token-b" not in a and "token-b" in b and "token-a" not in b
    calls = len(used)
    await crm_data.prompt_block(o.db, "a", "", "deals")
    assert len(used) == calls  # kept for a few minutes

    o.db.zoho_tokens.delete_one({"user_id": "a"})  # disconnected: nothing kept, nothing shown
    assert "not connected" in await crm_data.prompt_block(o.db, "a", "", "deals") and "a" not in crm_data._cache
    assert await crm_data.prompt_block(o.db, None, "", "deals") == ""


async def test_a_crm_failure_is_said_not_guessed(offline_db, monkeypatch):
    async def fail(token, module):
        raise crm_data.CrmReadError("no")

    monkeypatch.setattr(crm_data, "_get", fail)
    offline_db.db.zoho_tokens.insert_one({"user_id": "a", "access_token": "t", "scope": SCOPE_CRM})
    assert "do not guess" in await crm_data.prompt_block(offline_db.db, "a", "", "deals")


def test_the_crm_is_only_ever_read():
    source = open(crm_data.__file__, encoding="utf-8").read()
    assert not [w for w in (".post(", ".put(", ".patch(", ".delete(", ".request(") if w in source]
