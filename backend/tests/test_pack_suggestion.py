"""Phase 3: the AI suggests a dashboard from a person's own documents; the owner decides."""

import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import HTTPException

import app.api.employee_profiles as ep
import app.core.ai_client as ai
from app.core import pack_suggestion as ps
from app.core.dashboard_profiles import resolve_profile


def _user(uid, email, role="employee"):
    return SimpleNamespace(id=uid, uid=uid, email=email, custom_claims={"role": role})


def _run(coro):
    return asyncio.run(coro)


def _err(coro):
    with pytest.raises(HTTPException) as e:
        asyncio.run(coro)
    return e.value


SALES_TEXT = ("Weekly pipeline review. We added 14 new leads this week and sent 6 quotations. Two deals are in the closing stage. "
              "The CRM shows a conversion of 18 percent. Follow-up call list for prospects attached. Revenue target for the quarter is on track.")
QUOTE = "We added 14 new leads this week and sent 6 quotations"


def _doc(env, text=SALES_TEXT, uid="emp-uid", name="pipeline.docx", when=None):
    env.db.documents.insert_one({"org_id": env.org, "user_id": uid, "filename": name, "file_type": "word", "text": text,
                                 "insights": {"summary": text[:100], "document_category": "report"}, "created_at": when or datetime.utcnow()})


def _member(env, email=None):
    return env.db.org_chart_members.find_one({"email": email or env.emp})


def _ai(monkeypatch, reply):
    async def fake(*a, **k):
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, str) else json.dumps(reply)
    monkeypatch.setattr(ai, "get_ai_response", fake)


GOOD = {"pack": "sales", "confidence": 0.86, "reason": "Pipeline, leads and quotations.", "evidence": QUOTE, "document": 1}


# ------------------------------------------------------------------ checking the AI's answer
def _docs():
    return [{"filename": "pipeline.docx", "category": "report", "summary": "", "text": SALES_TEXT, "excerpt": SALES_TEXT}]


def test_a_real_quote_keeps_its_confidence():
    out = ps.verify_suggestion(dict(GOOD), _docs())
    assert out["pack"] == "sales" and out["confidence"] == 0.86 and out["evidence"] == QUOTE and out["file"] == "pipeline.docx"


def test_a_quote_that_is_not_in_the_document_is_dropped_and_confidence_capped():
    out = ps.verify_suggestion({**GOOD, "evidence": "We closed twenty enterprise deals in Mumbai last month"}, _docs())
    assert out["evidence"] is None and out["confidence"] == ps.UNVERIFIED_CAP


def test_quote_matching_ignores_case_and_spacing():
    out = ps.verify_suggestion({**GOOD, "evidence": "we  ADDED 14 new leads\nthis week and sent 6 quotations"}, _docs())
    assert out["evidence"] is not None and out["confidence"] == 0.86


@pytest.mark.parametrize("answer", [
    {"pack": "generic", "confidence": 0.9}, {"pack": "wizard", "confidence": 0.9}, {"pack": "sales", "confidence": "high"},
    {"pack": "sales", "confidence": 0.2, "evidence": "nothing real here to quote"}, {},
])
def test_unusable_answers_give_no_suggestion(answer):
    assert ps.verify_suggestion(answer, _docs()) is None


def test_confidence_is_kept_between_zero_and_one():
    assert ps.verify_suggestion({**GOOD, "confidence": 7}, _docs())["confidence"] == 1.0


def test_long_quotes_are_cut():
    long_text = "lead " * 100
    docs = [{"filename": "x", "category": "", "summary": "", "text": long_text, "excerpt": long_text}]
    assert len(ps.verify_suggestion({"pack": "sales", "confidence": 0.9, "evidence": long_text}, docs)["evidence"]) <= ps.MAX_EVIDENCE


# ------------------------------------------------------------------ the fallback without AI
def test_word_counts_pick_the_obvious_pack_and_decline_the_unclear():
    assert ps.keyword_suggestion(_docs())["pack"] == "sales"
    mixed = [{"filename": "x", "category": "", "summary": "", "text": "lead pipeline deal " * 3 + "invoice ledger reconciliation " * 3, "excerpt": ""}]
    assert ps.keyword_suggestion(mixed) is None
    assert ps.keyword_suggestion([{"filename": "menu.txt", "category": "", "summary": "", "text": "lunch is at one", "excerpt": ""}]) is None


def test_the_ai_is_believed_when_it_says_generic(monkeypatch):
    _ai(monkeypatch, {"pack": "generic", "confidence": 0.9})
    assert asyncio.run(ps.classify(_docs())) is None          # even though the words look like sales


def test_when_the_ai_fails_word_counts_are_used_and_labelled(monkeypatch):
    for reply in (RuntimeError("down"), "I think it is sales!"):
        _ai(monkeypatch, reply)
        out = asyncio.run(ps.classify(_docs()))
        assert out["pack"] == "sales" and out["source"] == "keywords"


# ------------------------------------------------------------------ saving a suggestion for approval
@pytest.fixture
def env(offline_db):
    offline_db.db.org_chart_members.update_one({"email": offline_db.emp}, {"$set": {"full_name": "Esha Employee", "created_at": datetime.utcnow()}})
    return offline_db


def test_a_suggestion_is_saved_but_does_nothing_until_approved(env, monkeypatch):
    _ai(monkeypatch, GOOD)
    _doc(env)
    out = _run(ps.suggest_for_member(env.db, env.org, _member(env), "emp-uid"))
    assert out["status"] == "suggested" and out["suggestion"]["pack"] == "sales" and out["suggestion"]["evidence"] == QUOTE
    profile = resolve_profile(_member(env))
    assert profile["pack"] == "generic" and profile["suggestion"]["pack"] == "sales"      # shown, not applied


def test_only_the_persons_own_documents_are_read(env, monkeypatch):
    _ai(monkeypatch, GOOD)
    _doc(env, uid="mgr-uid")                      # a colleague's document
    assert _run(ps.suggest_for_member(env.db, env.org, _member(env), "emp-uid"))["status"] == "no_documents"
    assert _member(env).get("dashboard_suggestion") is None


def test_documents_of_another_company_are_not_read(env, monkeypatch):
    _ai(monkeypatch, GOOD)
    env.db.documents.insert_one({"org_id": "other-org", "user_id": "emp-uid", "filename": "x", "text": SALES_TEXT, "created_at": datetime.utcnow()})
    assert _run(ps.suggest_for_member(env.db, env.org, _member(env), "emp-uid"))["status"] == "no_documents"


def test_the_document_text_is_not_copied_into_the_suggestion(env, monkeypatch):
    _ai(monkeypatch, GOOD)
    _doc(env)
    _run(ps.suggest_for_member(env.db, env.org, _member(env), "emp-uid"))
    stored = json.dumps(_member(env)["dashboard_suggestion"], default=str)
    assert SALES_TEXT not in stored and len(stored) < 700


def test_a_manual_choice_is_never_overwritten(env, monkeypatch):
    _ai(monkeypatch, GOOD)
    _doc(env)
    env.db.org_chart_members.update_one({"email": env.emp}, {"$set": {"dashboard_profile": {"pack": "hr", "source": "manual", "status": "active"}}})
    assert _run(ps.suggest_for_member(env.db, env.org, _member(env), "emp-uid"))["status"] == "manual"
    assert _member(env)["dashboard_profile"]["pack"] == "hr" and _member(env).get("dashboard_suggestion") is None


def test_nothing_is_suggested_when_the_pack_already_fits(env, monkeypatch):
    _ai(monkeypatch, GOOD)
    _doc(env)
    env.db.org_chart_members.update_one({"email": env.emp}, {"$set": {"department": "Sales"}})
    assert _run(ps.suggest_for_member(env.db, env.org, _member(env), "emp-uid"))["status"] == "already_that"


def test_asking_again_straight_away_does_not_ask_the_ai_again(env, monkeypatch):
    calls = []

    async def counting(*a, **k):
        calls.append(1)
        return json.dumps(GOOD)

    monkeypatch.setattr(ai, "get_ai_response", counting)
    _doc(env)
    _run(ps.suggest_for_member(env.db, env.org, _member(env), "emp-uid"))
    assert _run(ps.suggest_for_member(env.db, env.org, _member(env), "emp-uid"))["status"] == "too_soon"
    assert len(calls) == 1
    env.db.org_chart_members.update_one({"email": env.emp}, {"$set": {"dashboard_suggestion.suggested_at": datetime.utcnow() - timedelta(hours=1)}})
    assert _run(ps.suggest_for_member(env.db, env.org, _member(env), "emp-uid"))["status"] == "suggested"
    assert len(calls) == 2


# ------------------------------------------------------------------ the endpoints
def _owner(env):
    return _user(env.owner_uid, env.owner_email, "owner")


def _emp(env):
    return _user("emp-uid", env.emp)


def _pending(env, monkeypatch):
    _ai(monkeypatch, GOOD)
    _doc(env)
    return _run(ep.suggest_for_me(current_user=_emp(env)))


def test_asking_for_my_suggestion_tells_the_owner(env, monkeypatch):
    out = _pending(env, monkeypatch)
    assert out["status"] == "suggested"
    note = env.db.notifications.find_one({"type": "dashboard_suggestion"})
    assert note and note["link"] == "/dashboard/team-dashboards" and "Esha Employee" in note["title"]


def test_someone_not_on_the_team_list_cannot_ask(env):
    stranger = _user("zed-uid", "zed@nowhere.test")
    assert _err(ep.suggest_for_me(current_user=stranger)).status_code == 404


def test_approving_makes_it_the_dashboard(env, monkeypatch):
    _pending(env, monkeypatch)
    out = _run(ep.decide_suggestion(str(_member(env)["_id"]), ep.SuggestionDecision(action="approve"), current_user=_owner(env)))
    assert out["profile"]["pack"] == "sales" and out["profile"]["source"] == "ai-approved" and out["profile"]["suggestion"] is None
    assert _member(env).get("dashboard_suggestion") is None


def test_rejecting_keeps_the_old_dashboard_and_is_not_suggested_again(env, monkeypatch):
    _pending(env, monkeypatch)
    mid = str(_member(env)["_id"])
    out = _run(ep.decide_suggestion(mid, ep.SuggestionDecision(action="reject"), current_user=_owner(env)))
    assert out["profile"]["pack"] == "generic" and out["profile"]["suggestion"] is None
    assert _run(ps.suggest_for_member(env.db, env.org, _member(env), "emp-uid"))["status"] == "rejected_before"


def test_only_the_owner_decides(env, monkeypatch):
    _pending(env, monkeypatch)
    mid = str(_member(env)["_id"])
    assert _err(ep.decide_suggestion(mid, ep.SuggestionDecision(action="approve"), current_user=_emp(env))).status_code == 403
    assert resolve_profile(_member(env))["pack"] == "generic"
    assert _err(ep.suggest_for_one(mid, current_user=_emp(env))).status_code == 403


def test_deciding_needs_a_waiting_suggestion_and_a_known_action(env, monkeypatch):
    mid = str(_member(env)["_id"])
    assert _err(ep.decide_suggestion(mid, ep.SuggestionDecision(action="approve"), current_user=_owner(env))).status_code == 409
    _pending(env, monkeypatch)
    assert _err(ep.decide_suggestion(mid, ep.SuggestionDecision(action="maybe"), current_user=_owner(env))).status_code == 422
    assert _err(ep.decide_suggestion(str(ObjectId()), ep.SuggestionDecision(action="approve"), current_user=_owner(env))).status_code == 404


def test_the_owner_can_ask_for_one_person_and_picking_by_hand_clears_a_waiting_suggestion(env, monkeypatch):
    _ai(monkeypatch, GOOD)
    _doc(env)
    mid = str(_member(env)["_id"])
    assert _run(ep.suggest_for_one(mid, current_user=_owner(env)))["status"] == "suggested"
    out = _run(ep.set_profile(mid, ep.ProfileUpdate(pack="finance"), current_user=_owner(env)))
    assert out["profile"]["pack"] == "finance" and out["profile"]["suggestion"] is None
