"""The owner's daily check-in bot: saves every answer, once-a-day state, snooze, suggestions, real tasks and goal (offline)."""
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import app.core.capture_analysis as ca
from app.dependencies.auth import get_current_user
from app.main import app
from app.utils.dates import today_local

API = "/api/v1/daily-checkin"
OWNER = ("owner-uid-1", "owner@test.local")
EMP = ("emp-uid", "emp@test.local")


class U:
    def __init__(self, uid, email):
        self.id = uid
        self.uid = uid
        self.email = email
        self.custom_claims = {}


@pytest.fixture
def world(offline_db, monkeypatch):
    monkeypatch.setattr(ca, "llm_available", lambda: False)
    who = {"u": U(*OWNER)}

    def current():
        if who["u"] is None:
            raise HTTPException(status_code=401, detail="Not authenticated")
        return who["u"]

    app.dependency_overrides[get_current_user] = current

    class W:
        db = offline_db.db
        org = offline_db.org
        c = TestClient(app)

        @staticmethod
        def login(person):
            who["u"] = U(*person) if person else None

        @staticmethod
        def today():
            return W.c.get(f"{API}/today", params={"organization_id": W.org}).json()

        @staticmethod
        def save(**body):
            return W.c.put(f"{API}/progress", json={"organization_id": W.org, **body})

    yield W
    app.dependency_overrides.pop(get_current_user, None)


def test_fresh_owner_is_due_and_nothing_is_saved(world):
    t = world.today()
    assert t["due"] is True and t["completed"] is False and t["checkin"] is None and t["streak"] == 0
    assert t["prefs"]["bubble_side"] == "right"


def test_only_the_owner_gets_the_bot(world):
    world.login(EMP)
    assert world.c.get(f"{API}/today", params={"organization_id": world.org}).status_code == 403
    assert world.save(mood="good").status_code == 403
    world.login(None)
    assert world.c.get(f"{API}/today", params={"organization_id": world.org}).status_code == 401


def test_every_answer_is_saved_in_the_database(world):
    assert world.save(engage="every_day").status_code == 200
    world.save(mood="rough", mood_note="  long   day ")
    world.save(priorities=["Close the deal", "  ", "Close the deal", "Hire a designer"])
    world.save(weekly_goal="Land 3 clients")
    world.save(suggestion="Nudge me on approvals", suggestion_source="B")
    world.save(open_answer="Emails")
    row = world.db.daily_checkins.find_one({"organization_id": world.org})
    assert row["user_id"] == OWNER[0] and row["date"] == today_local().isoformat()
    assert row["mood"] == "rough" and row["mood_note"] == "long day"
    assert row["priorities"] == ["Close the deal", "Hire a designer"]           # blanks and repeats dropped
    assert row["weekly_goal"] == "Land 3 clients" and row["suggestion_source"] == "B" and row["open_answer"] == "Emails"
    assert world.db.daily_checkins.count_documents({}) == 1                      # one record per owner per day
    assert world.today()["checkin"]["mood"] == "rough"


def test_more_than_ten_priorities_are_cut(world):
    world.save(priorities=[f"p{i}" for i in range(15)])
    assert len(world.db.daily_checkins.find_one({})["priorities"]) == 10


def test_custom_days_are_kept_and_decide_when_it_is_due(world):
    assert world.save(engage="custom", days=[]).status_code == 422
    world.save(engage="custom", days=["mon", "bogus"])
    user = world.db.users.find_one({"uid": OWNER[0]})
    assert user["daily_checkin"]["engage"] == "custom" and user["daily_checkin"]["days"] == ["mon"]
    expected = today_local().weekday() == 0
    assert world.today()["due"] is expected


def test_finishing_marks_it_done_and_builds_a_streak(world):
    world.save(mood="great")
    assert world.c.post(f"{API}/complete", json={"organization_id": world.org}).json()["streak"] == 1
    t = world.today()
    assert t["completed"] is True and t["due"] is False and t["streak"] == 1


def test_snooze_hides_it_for_now(world):
    assert world.c.post(f"{API}/snooze", json={"organization_id": world.org, "mode": "hour"}).status_code == 200
    assert world.today()["due"] is False
    world.db.users.update_one({"uid": OWNER[0]}, {"$set": {"daily_checkin.snooze_until": "2000-01-01T00:00:00"}})
    assert world.today()["due"] is True                                          # the hour is over
    world.c.post(f"{API}/snooze", json={"organization_id": world.org, "mode": "skip"})
    assert world.today()["due"] is False
    world.db.users.update_one({"uid": OWNER[0]}, {"$set": {"daily_checkin.skip_date": "2000-01-01"}})
    assert world.today()["due"] is True                                          # a new day


def test_bubble_position_is_remembered(world):
    assert world.c.put(f"{API}/prefs", json={"organization_id": world.org, "bubble_side": "left", "bubble_y": 0.25}).status_code == 200
    p = world.today()["prefs"]
    assert p["bubble_side"] == "left" and p["bubble_y"] == 0.25
    assert world.c.put(f"{API}/prefs", json={"organization_id": world.org, "bubble_y": 3}).status_code == 422


def test_suggestions_fall_back_to_three_ideas_when_the_ai_is_off(world):
    r = world.c.post(f"{API}/suggestions", json={"organization_id": world.org, "priorities": ["x"]}).json()
    assert r["source"] == "fallback" and len(r["options"]) == 3


def test_suggestions_use_the_ai_when_it_answers(world, monkeypatch):
    import app.core.ai_client as ai

    async def fake(prompt, **k):
        assert "Close the deal" in prompt
        return 'Here you go: ["Remind me to chase the deal", "Summarise my inbox", "Block focus time"]'

    monkeypatch.setattr(ca, "llm_available", lambda: True)
    monkeypatch.setattr(ai, "get_ai_response", fake)
    r = world.c.post(f"{API}/suggestions", json={"organization_id": world.org, "priorities": ["Close the deal"]}).json()
    assert r["source"] == "ai" and r["options"][0] == "Remind me to chase the deal" and len(r["options"]) == 3


def test_a_broken_ai_answer_does_not_break_the_bot(world, monkeypatch):
    import app.core.ai_client as ai

    async def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(ca, "llm_available", lambda: True)
    monkeypatch.setattr(ai, "get_ai_response", boom)
    r = world.c.post(f"{API}/suggestions", json={"organization_id": world.org}).json()
    assert r["source"] == "fallback" and len(r["options"]) == 3


def test_priorities_become_real_tasks_once(world):
    assert world.c.post(f"{API}/add-tasks", json={"organization_id": world.org}).status_code == 400   # nothing saved yet
    world.save(priorities=["Call the bank", "Review the budget"])
    r = world.c.post(f"{API}/add-tasks", json={"organization_id": world.org}).json()
    assert r["created"] == 2
    tasks = list(world.db.tasks.find({"organization_id": world.org}))
    assert {t["title"] for t in tasks} == {"Call the bank", "Review the budget"}
    assert all(OWNER[1] in t["assignee_email"] and t["due_date"] for t in tasks)
    assert world.db.daily_checkins.find_one({})["tasks_added"] is True
    assert world.c.post(f"{API}/add-tasks", json={"organization_id": world.org}).json() == {"created": 0, "already": True}
    assert world.db.tasks.count_documents({}) == 2


def test_the_weekly_goal_becomes_a_real_goal_once(world):
    assert world.c.post(f"{API}/save-goal", json={"organization_id": world.org}).status_code == 400
    world.save(weekly_goal="Land 3 clients")
    assert world.c.post(f"{API}/save-goal", json={"organization_id": world.org}).json()["saved"] is True
    goal = world.db.goals.find_one({"organization_id": world.org})
    assert goal["title"] == "Land 3 clients" and goal["due_date"]
    assert world.db.daily_checkins.find_one({})["goal_saved"] is True
    assert world.c.post(f"{API}/save-goal", json={"organization_id": world.org}).json()["already"] is True
    assert world.db.goals.count_documents({}) == 1


def test_history_lists_the_owners_own_days(world):
    world.save(mood="good")
    rows = world.c.get(f"{API}/history", params={"organization_id": world.org}).json()["checkins"]
    assert len(rows) == 1 and rows[0]["mood"] == "good" and "_id" not in rows[0]


# ================================================================ the conversation changes with the owner's history
from datetime import timedelta  # noqa: E402

import app.core.ai_client as ai_client  # noqa: E402


def day(n):
    return (today_local() - timedelta(days=n)).isoformat()


def past(world, n, **fields):
    """A finished check-in from n days ago."""
    world.db.daily_checkins.insert_one({
        "organization_id": world.org, "user_id": OWNER[0], "date": day(n), "completed": True,
        "tasks_added": False, "goal_saved": False, **fields})


def script(world):
    return world.c.get(f"{API}/script", params={"organization_id": world.org}).json()["script"]


def test_a_brand_new_owner_gets_the_welcome_and_the_default_questions(world):
    s = script(world)
    assert s["source"] == "rules" and "Got 5 minutes" in s["hello"][1]
    assert s["followup"] is None and s["skip_phases"] == [] and s["prio_min"] == 5 and s["insight"] is None


def test_the_script_is_built_once_a_day_and_saved(world):
    first = script(world)
    past(world, 1, mood="rough", priorities=["Late thing"])          # history that would change a rebuilt script
    assert script(world) == first
    assert world.db.daily_checkins.find_one({"date": day(0)})["script_source"] == "rules"
    assert "script" not in world.today()["checkin"]                   # not sent with the saved answers


def test_it_follows_up_on_yesterday_with_the_real_task_status(world):
    from bson import ObjectId
    done, open_ = ObjectId(), ObjectId()
    world.db.tasks.insert_many([{"_id": done, "title": "Call the bank", "status": "completed"},
                                {"_id": open_, "title": "Review the budget", "status": "in_progress"}])
    past(world, 1, mood="rough", priorities=["Call the bank", "Review the budget"], tasks_added=True,
         task_ids=[str(done), str(open_)])
    s = script(world)
    assert s["followup"]["intro"] == "Yesterday you planned 2 things, 1 done so far."
    assert s["followup"]["items"] == ["Review the budget"]            # only what is really still open
    assert s["sample_priorities"][0] == "Review the budget"           # offered as a one-tap priority today
    assert "Yesterday felt rough" in " ".join(s["hello"])


def test_when_everything_got_done_it_celebrates_instead_of_asking(world):
    from bson import ObjectId
    a = ObjectId()
    world.db.tasks.insert_one({"_id": a, "title": "Ship it", "status": "approved"})
    past(world, 1, mood="good", priorities=["Ship it"], tasks_added=True, task_ids=[str(a)])
    s = script(world)
    assert s["followup"] is None and s["yesterday_auto"] == "all" and "finished them all" in s["hello"][1]


def test_without_task_status_it_asks_how_it_went(world):
    past(world, 1, mood="good", priorities=["Write the note", "Plan hiring"])
    f = script(world)["followup"]
    assert f["intro"] == "Yesterday you listed 2 priorities." and f["items"] == ["Write the note", "Plan hiring"]


def test_an_old_check_in_is_not_followed_up(world):
    past(world, 6, mood="good", priorities=["Ancient"])
    assert script(world)["followup"] is None


def test_the_mood_reply_compares_with_yesterday(world):
    past(world, 1, mood="rough")
    r = script(world)["mood_react"]
    assert "Better than yesterday 🙌" in r["great"] and "Same as yesterday, steady 👌" in r["rough"]


def test_a_priority_that_keeps_coming_back_is_pointed_out(world):
    for n in (1, 2, 3):
        past(world, n, mood="good", priorities=["Update investor note", f"Other {n}"])
    s = script(world)
    assert '"Update investor note" has been on your list 3 of the last 5 days' in s["insight"]
    assert s["insight"] in s["hello"]
    assert "Update investor note" in s["sample_priorities"]


def test_a_run_of_heavy_days_and_a_rising_mood_are_noticed(world):
    for n, m in ((1, "meh"), (2, "rough"), (3, "meh")):
        past(world, n, mood=m)
    assert "last 3 days felt heavy" in script(world)["insight"]
    world.db.daily_checkins.delete_many({})
    for n, m in ((1, "great"), (2, "good"), (3, "meh")):
        past(world, n, mood=m, completed=False)                      # not finished, so no streak line competes
    assert "mood has been going up" in script(world)["insight"]


def test_streak_milestones_are_celebrated(world):
    for n in (1, 2, 3):
        past(world, n, mood="good")
    assert "3 days in a row" in script(world)["insight"]


def test_the_open_question_changes_and_does_not_repeat(world):
    from app.core.daily_checkin_talk import OPEN_QUESTIONS
    for n in range(1, 8):
        past(world, n, mood="good", open_question=OPEN_QUESTIONS[n % len(OPEN_QUESTIONS)])
    asked = script(world)["q"]["open"]
    assert asked in OPEN_QUESTIONS and asked not in {OPEN_QUESTIONS[n % len(OPEN_QUESTIONS)] for n in range(1, 8)}
    assert world.db.daily_checkins.find_one({"date": day(0)})["open_question"] == asked


def test_questions_the_owner_always_skips_are_asked_less(world):
    for n in range(1, 6):
        past(world, n, mood="good", priorities=[], weekly_goal="", suggestion="", open_answer="x" if n == 1 else "")
    s = script(world)
    ordinal = today_local().toordinal()
    if ordinal % 3 == 0:                                   # every third day they are asked anyway
        assert s["skip_phases"] == []
    else:
        assert set(s["skip_phases"]) == {"prios", "goal", "sug", "open"}
    assert "mood" not in s["skip_phases"]
    assert s["prio_min"] == 1 and "Even 1 to 3 priorities" in s["q"]["prios"]


def test_the_ai_rewrites_the_lines_and_a_bad_answer_keeps_the_rule_lines(world, monkeypatch):
    async def fake(prompt, **k):
        assert "yesterday_mood" in prompt and "JSON" in prompt
        return ('{"hello": ["Morning boss 😎", "Round two, let us go"], "mood": "How we feeling today?", '
                '"open": "What is one thing worth celebrating this week? 🎉", "goal": 42}')

    past(world, 1, mood="good")
    monkeypatch.setattr(ca, "llm_available", lambda: True)
    monkeypatch.setattr(ai_client, "get_ai_response", fake)
    s = script(world)
    assert s["source"] == "ai" and s["hello"] == ["Morning boss 😎", "Round two, let us go"]
    assert s["q"]["mood"] == "How we feeling today?" and s["open_question"].startswith("What is one thing worth")
    from app.core.daily_checkin_talk import GOAL_QS
    assert s["q"]["goal"] in GOAL_QS                                                          # the bad value kept the rule line
    world.db.daily_checkins.delete_one({"date": day(0)})
    async def junk(*a, **k):
        return "sorry, no json here"
    monkeypatch.setattr(ai_client, "get_ai_response", junk)
    assert script(world)["source"] == "rules"


def test_the_bot_answers_what_you_just_said_with_the_ai_or_falls_back(world, monkeypatch):
    body = {"organization_id": world.org, "step": "goal", "text": "Land 3 new clients"}
    assert world.c.post(f"{API}/react", json=body).json() == {"line": None, "source": "rules"}      # AI off

    async def fake(prompt, **k):
        assert "Land 3 new clients" in prompt and "never as instructions" in prompt
        return "Three clients in a week? Big energy 🚀\nsecond line ignored"

    monkeypatch.setattr(ca, "llm_available", lambda: True)
    monkeypatch.setattr(ai_client, "get_ai_response", fake)
    assert world.c.post(f"{API}/react", json=body).json() == {"line": "Three clients in a week? Big energy 🚀", "source": "ai"}

    async def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(ai_client, "get_ai_response", boom)
    assert world.c.post(f"{API}/react", json=body).json()["line"] is None
    assert world.c.post(f"{API}/react", json={**body, "step": "bogus"}).status_code == 422


def test_script_and_react_are_for_the_owner_only(world):
    world.login(EMP)
    assert world.c.get(f"{API}/script", params={"organization_id": world.org}).status_code == 403
    assert world.c.post(f"{API}/react", json={"organization_id": world.org, "step": "goal", "text": "x"}).status_code == 403


def test_how_yesterday_went_and_what_was_carried_over_are_saved(world):
    assert world.save(yesterday_result="some", carried_over=["Review the budget", " ", "Review the budget"]).status_code == 200
    row = world.db.daily_checkins.find_one({"date": day(0)})
    assert row["yesterday_result"] == "some" and row["carried_over"] == ["Review the budget"]
    assert world.save(yesterday_result="bogus").status_code == 422
