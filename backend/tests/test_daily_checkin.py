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


def test_no_made_up_ideas_when_the_ai_is_off(world):
    r = world.c.post(f"{API}/suggestions", json={"organization_id": world.org, "priorities": ["x"]}).json()
    assert r == {"options": [], "source": "none"}                          # nothing invented: the bot tells the owner and lets them write their own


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
    assert r == {"options": [], "source": "none"}


def test_priorities_become_real_tasks_once(world):
    assert world.c.post(f"{API}/add-tasks", json={"organization_id": world.org}).status_code == 400   # nothing saved yet
    world.save(priorities=["Call the bank", "Review the budget"])
    r = world.c.post(f"{API}/add-tasks", json={"organization_id": world.org}).json()
    assert r["created"] == 2
    tasks = list(world.db.tasks.find({"organization_id": world.org}))
    assert {t["title"] for t in tasks} == {"Call the bank", "Review the budget"}
    assert all(OWNER[1] in t["assignee_email"] and t["due_date"] for t in tasks)
    assert all(t["priority"] == "medium" and t["source"] == "daily_checkin" for t in tasks)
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
        assert set(s["skip_phases"]) == {"goal", "sug", "open"}
    assert "mood" not in s["skip_phases"] and "prios" not in s["skip_phases"]       # mood and priorities are always asked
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
    assert world.c.post(f"{API}/react", json=body).json() == {"line": None, "action": None, "source": "rules"}      # AI off

    async def fake(prompt, **k):
        assert "Land 3 new clients" in prompt and "never as instructions" in prompt
        return "Three clients in a week? Big energy 🚀\nsecond line ignored"

    monkeypatch.setattr(ca, "llm_available", lambda: True)
    monkeypatch.setattr(ai_client, "get_ai_response", fake)
    assert world.c.post(f"{API}/react", json=body).json() == {"line": "Three clients in a week? Big energy 🚀", "action": None, "source": "ai"}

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


# ================================================================ the colleague's review: alerts, duplicates, digest, limits
import asyncio  # noqa: E402
from datetime import date, datetime  # noqa: E402

import app.api.daily_checkin as dc  # noqa: E402
import app.core.daily_checkin_talk as talk  # noqa: E402


def five(world):
    world.save(priorities=[f"Task {i}" for i in range(1, 6)])


def test_bot_tasks_are_medium_marked_and_notify_nobody(world):
    five(world)
    assert world.c.post(f"{API}/add-tasks", json={"organization_id": world.org}).json()["created"] == 5
    tasks = list(world.db.tasks.find({}))
    assert {t["priority"] for t in tasks} == {"medium"} and {t["source"] for t in tasks} == {"daily_checkin"}
    assert world.db.notifications.count_documents({}) == 0          # no "assigned to you" about your own list


def test_the_owner_is_not_alerted_about_the_bots_tasks(world):
    import app.core.scheduler as sch
    late = (datetime.utcnow() - timedelta(days=3)).replace(microsecond=0).isoformat()
    mine = {"_id": "a", "title": "Mine", "priority": "high", "due_date": late, "organization_id": world.org, "source": "daily_checkin"}
    other = {"_id": "b", "title": "Someone's", "priority": "high", "due_date": late, "organization_id": world.org}
    assert asyncio.run(sch.interrupt_owner(world.db, mine, "x", "y", datetime.utcnow())) is False
    assert asyncio.run(sch.interrupt_owner(world.db, other, "x", "y", datetime.utcnow())) is True
    from app.core.owner_alerts import open_items_of
    world.db.tasks.insert_many([{k: v for k, v in {**mine, "status": "pending"}.items() if k != "_id"},
                                {k: v for k, v in {**other, "status": "pending"}.items() if k != "_id"}])
    assert [t["title"] for t in open_items_of(world.db, world.org)] == ["Someone's"]      # digest leaves it out too


def test_a_retry_after_a_failure_only_makes_the_missing_tasks(world, monkeypatch):
    five(world)
    real, calls = dc.normalize_due_date, {"n": 0}

    def flaky(value):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("database hiccup")
        return real(value)

    monkeypatch.setattr(dc, "normalize_due_date", flaky)
    quiet = TestClient(app, raise_server_exceptions=False)
    assert quiet.post(f"{API}/add-tasks", json={"organization_id": world.org}).status_code == 500
    assert world.db.tasks.count_documents({}) == 2                                    # two made before the failure
    row = world.db.daily_checkins.find_one({})
    assert row["tasks_added"] is False and "tasks_lock" not in row and row["task_titles"] == ["Task 1", "Task 2"]
    monkeypatch.setattr(dc, "normalize_due_date", real)
    assert world.c.post(f"{API}/add-tasks", json={"organization_id": world.org}).json()["created"] == 3
    assert sorted(t["title"] for t in world.db.tasks.find({})) == [f"Task {i}" for i in range(1, 6)]    # no duplicates
    assert world.c.post(f"{API}/add-tasks", json={"organization_id": world.org}).json()["already"] is True


def test_a_second_click_at_the_same_time_cannot_double_the_tasks(world):
    five(world)
    world.db.daily_checkins.update_one({}, {"$set": {"tasks_lock": datetime.utcnow()}})           # another request is mid-way
    assert world.c.post(f"{API}/add-tasks", json={"organization_id": world.org}).status_code == 409
    assert world.db.tasks.count_documents({}) == 0
    world.db.daily_checkins.update_one({}, {"$set": {"tasks_lock": datetime.utcnow() - timedelta(minutes=5)}})   # a crashed claim expires
    assert world.c.post(f"{API}/add-tasks", json={"organization_id": world.org}).json()["created"] == 5


def test_the_goal_has_the_same_protection(world, monkeypatch):
    world.save(weekly_goal="Land 3 clients")
    world.db.daily_checkins.update_one({}, {"$set": {"goal_lock": datetime.utcnow()}})
    assert world.c.post(f"{API}/save-goal", json={"organization_id": world.org}).status_code == 409
    world.db.daily_checkins.update_one({}, {"$unset": {"goal_lock": ""}})

    import app.api.goals as goals_api

    async def boom(*a, **k):
        raise RuntimeError("down")

    real = goals_api.create_goal
    monkeypatch.setattr(goals_api, "create_goal", boom)
    assert TestClient(app, raise_server_exceptions=False).post(f"{API}/save-goal", json={"organization_id": world.org}).status_code == 500
    assert "goal_lock" not in world.db.daily_checkins.find_one({})                      # released, so a retry works
    monkeypatch.setattr(goals_api, "create_goal", real)
    assert world.c.post(f"{API}/save-goal", json={"organization_id": world.org}).json()["saved"] is True
    assert world.db.goals.find_one({})["source"] == "daily_checkin" and world.db.goals.count_documents({}) == 1


def test_the_bot_opens_with_what_the_morning_digest_knows(world):
    late = (datetime.utcnow() - timedelta(days=2)).replace(microsecond=0).isoformat()
    world.db.tasks.insert_many([
        {"title": "A", "priority": "medium", "due_date": late, "status": "pending", "organization_id": world.org, "assignee_email": [EMP[1]]},
        {"title": "B", "priority": "medium", "due_date": late, "status": "pending", "organization_id": world.org, "assignee_email": [EMP[1]]},
        {"title": "C", "priority": "medium", "status": "blocked", "organization_id": world.org, "assignee_email": [EMP[1]]},
        {"title": "bot", "priority": "medium", "due_date": late, "status": "pending", "organization_id": world.org, "source": "daily_checkin"},
    ])
    world.db.goals.insert_one({"title": "G", "status": "active", "due_date": late, "organization_id": world.org, "priority": "high"})
    past(world, 1, mood="good")                                                          # not a first-time owner
    s = script(world)
    assert s["digest"] == "Heads up on the company: 2 tasks overdue, 1 blocked, 1 goal running late 👀"
    assert s["digest"] in s["hello"]


def test_the_digest_line_survives_the_ai_rewrite(world, monkeypatch):
    world.db.tasks.insert_one({"title": "A", "priority": "medium", "due_date": "2020-01-01T00:00:00", "status": "pending", "organization_id": world.org})
    past(world, 1, mood="good")

    async def fake(prompt, **k):
        return '{"hello": ["Morning boss", "Let us go"]}'

    monkeypatch.setattr(ca, "llm_available", lambda: True)
    monkeypatch.setattr(ai_client, "get_ai_response", fake)
    s = script(world)
    assert s["hello"][:2] == ["Morning boss", "Let us go"] and "1 task overdue" in s["hello"][-1]


def test_ai_requests_are_limited_per_owner_per_hour(world, monkeypatch):
    monkeypatch.setattr(dc, "AI_CALLS_PER_HOUR", 3)
    dc._ai_calls.clear()
    body = {"organization_id": world.org, "step": "goal", "text": "x"}
    assert [world.c.post(f"{API}/react", json=body).status_code for _ in range(4)] == [200, 200, 200, 429]
    assert world.c.post(f"{API}/suggestions", json={"organization_id": world.org}).status_code == 429     # the budget is shared
    dc._ai_calls.clear()
    assert world.c.post(f"{API}/react", json=body).status_code == 200


def test_today_carries_this_weeks_goal(world):
    assert world.today()["week_goal"] is None
    world.save(weekly_goal="Land 3 clients")
    assert world.today()["week_goal"] == "Land 3 clients"


# ---------------------------------------------------------------- the AI remembers the owner's answers
def test_the_memory_note_holds_the_owners_own_answers(world):
    past(world, 1, mood="rough", mood_note="Lost a client", priorities=["Call Acme", "Hire"], weekly_goal="Win back Acme",
         suggestion="Nudge me on approvals", open_question="What is one thing you keep putting off? 🫣", open_answer="Pricing")
    past(world, 2, mood="good", priorities=["Call Acme"])
    note = talk.owner_memory_block(world.db, world.org, OWNER[0])
    for part in ("rough", "Lost a client", "Win back Acme", "Call Acme (on 2 days)", "Nudge me on approvals", "-> Pricing"):
        assert part in note
    assert talk.owner_memory_block(world.db, world.org, "somebody-else") == ""        # only their own


def test_the_assistant_gets_the_note_for_the_owner_only(world):
    import app.api.assistant as assistant
    past(world, 1, mood="rough", weekly_goal="Win back Acme")
    ask = "How should I plan the week ahead given everything?"

    def get(uid, email, text=ask, ctx=None):
        return asyncio.run(assistant._owner_checkin_block(world.db, world.org, uid, email, text, ctx))

    assert "Win back Acme" in get(*OWNER)
    assert get(*EMP) == ""                                                             # an employee never gets the owner's note
    assert get(OWNER[0], OWNER[1], text="yes") == ""                                   # one-word answers need no memory
    assert get(OWNER[0], OWNER[1], text="Please assign this task to Emma for Friday and remind her") == ""   # reaches other people
    assert get(OWNER[0], OWNER[1], ctx={"pending_booking": True}) == ""
    assert get(None, None) == ""


# ================================================================ team view and "has your goal changed?"
import app.core.team_watch as tw  # noqa: E402

NEWBIE = "new@test.local"


def task(world, who, status="pending", due_days=None, age=5, **extra):
    """A task for `who`; due_days is how many days ago it was due (negative: due in the future)."""
    now = datetime.utcnow()
    doc = {"title": extra.pop("title", f"T{world.db.tasks.count_documents({})}"), "status": status, "organization_id": world.org,
           "assignee_email": [who], "created_at": now - timedelta(days=age), "updated_at": now - timedelta(days=extra.pop("idle", 1)),
           "priority": "medium", **extra}
    if due_days is not None:
        doc["due_date"] = (now - timedelta(days=due_days)).replace(microsecond=0).isoformat()
    world.db.tasks.insert_one(doc)


def named(world):
    """Give the org chart people real names (the shared fixture leaves them empty)."""
    world.db.org_chart_members.update_one({"email": EMP[1]}, {"$set": {"full_name": "Emma Employee"}})
    world.db.org_chart_members.update_one({"email": MGR_EMAIL}, {"$set": {"full_name": "Mark Manager"}})


def behind(world, who=EMP[1]):
    """5 tasks: 1 done, 3 overdue (oldest 9 days), 1 blocked."""
    task(world, who, "completed", due_days=2)
    for d in (9, 5, 3):
        task(world, who, due_days=d)
    task(world, who, "blocked", due_days=-3)


def team(world):
    return world.c.get(f"{API}/team-watch", params={"organization_id": world.org}).json()


def test_only_people_really_behind_are_listed_worst_first(world):
    behind(world)                                                      # emp: 1 of 5 done, 3 overdue
    for _ in range(4):
        task(world, MGR_EMAIL, "completed", due_days=2)                # a manager doing fine
    for d in (1, 2):
        task(world, NEWBIE, due_days=d)                                # too few tasks to judge
    task(world, OWNER[1], due_days=5)                                  # the owner is never listed
    world.db.org_chart_members.insert_one({"organization_id": world.org, "email": NEWBIE, "full_name": "Nia New"})
    people = tw.underperformers(world.db, world.org)
    assert [p["email"] for p in people] == [EMP[1]]
    p = people[0]
    assert (p["assigned"], p["done"], p["overdue"], p["blocked"], p["oldest_overdue_days"]) == (5, 1, 3, 1, 9)


def test_the_bots_own_tasks_never_count_against_anyone(world):
    for d in (2, 3, 4, 5):
        task(world, EMP[1], due_days=d, source="daily_checkin")
    assert tw.underperformers(world.db, world.org) == []


def test_the_list_has_reasons_a_plan_and_the_manager(world):
    named(world)
    behind(world)
    r = team(world)
    p = r["people"][0]
    assert p["email"] == EMP[1] and p["manager_email"] == MGR_EMAIL and p["manager_name"] == "Mark Manager"
    assert any("3 tasks overdue, the oldest 9 days late" in x for x in p["rca"]) and any("1 task blocked" in x for x in p["rca"])
    assert p["pip"]["goal"].startswith("Finish at least 70%") and len(p["pip"]["steps"]) == 5 and p["ideas"]
    assert {"email": MGR_EMAIL, "name": "Mark Manager"} in r["members"] and r["source"] == "rules"
    assert world.db.daily_checkins.find_one({})["team_watch"]["people"][0]["email"] == EMP[1]     # saved for the day


def test_the_ai_can_reword_the_reasons_from_the_same_numbers(world, monkeypatch):
    behind(world)

    async def fake(prompt, **k):
        assert '"overdue": 3' in prompt
        return '{"emp@test.local": {"rca": ["Work is piling up late", "A blocker is holding one task"], "ideas": ["Pair with a teammate"]}}'

    monkeypatch.setattr(ca, "llm_available", lambda: True)
    monkeypatch.setattr(ai_client, "get_ai_response", fake)
    r = team(world)
    assert r["source"] == "ai" and r["people"][0]["rca"] == ["Work is piling up late", "A blocker is holding one task"]
    assert r["people"][0]["pip"]["steps"]                      # the plan still comes from the rules


def notify(world, to="manager", who=EMP[1]):
    return world.c.post(f"{API}/team-watch/notify", json={"organization_id": world.org, "employee_email": who, "to": to})


def test_the_manager_gets_the_flag_and_no_task_is_touched(world):
    behind(world)
    team(world)
    before = [dict(t) for t in world.db.tasks.find({})]
    r = notify(world)
    assert r.json() == {"sent": True, "already": False, "to": MGR_EMAIL}
    n = world.db.notifications.find_one({"type": "performance_flag"})
    assert n["user_id"] == "mgr-uid" and "may need a performance improvement plan" in n["title"]
    for part in ("1 of 5 tasks finished", "3 overdue", "Likely causes", "Suggested plan (PIP)", "not a decision"):
        assert part in n["message"]
    assert [dict(t) for t in world.db.tasks.find({})] == before                     # nothing created, nothing changed
    assert world.db.notifications.count_documents({}) == 1


def test_the_same_flag_is_not_sent_twice(world):
    behind(world)
    team(world)
    assert notify(world).json()["sent"] is True
    assert notify(world).json() == {"sent": False, "already": True, "to": MGR_EMAIL}
    assert world.db.notifications.count_documents({"type": "performance_flag"}) == 1
    assert notify(world, to="employee").json()["sent"] is True                      # a different recipient is a different message


def test_sending_needs_the_person_on_todays_list_and_the_owner(world):
    assert notify(world).status_code == 404                                        # nothing listed yet
    behind(world)
    team(world)
    assert notify(world, who="mgr@test.local").status_code == 404
    world.login(EMP)
    assert notify(world).status_code == 403
    assert world.c.get(f"{API}/team-watch", params={"organization_id": world.org}).status_code == 403


def test_no_manager_means_choose_message_them_assign_or_skip(world):
    named(world)
    behind(world)
    world.db.org_chart_members.update_one({"email": EMP[1]}, {"$set": {"manager_email": None}})
    p = team(world)["people"][0]
    assert p["manager_email"] is None and p["manager_name"] is None
    assert notify(world).status_code == 409                                         # the bot must offer the other choices
    # choice 1: message the person directly, in a friendly voice
    assert notify(world, to="employee").json()["to"] == EMP[1]
    msg = world.db.notifications.find_one({"user_id": "emp-uid"})["message"]
    assert "We want to help" in msg and "performance improvement plan" not in msg.lower()
    # choice 2: assign a manager, then send to them
    r = world.c.post(f"{API}/team-watch/assign-manager", json={"organization_id": world.org, "employee_email": EMP[1], "manager_email": MGR_EMAIL})
    assert r.json() == {"assigned": True, "manager_name": "Mark Manager"}
    assert world.db.org_chart_members.find_one({"email": EMP[1]})["manager_email"] == MGR_EMAIL
    assert team(world)["people"][0]["manager_email"] == MGR_EMAIL
    assert notify(world).json()["sent"] is True


def test_assigning_a_manager_is_checked(world):
    body = lambda e, m: {"organization_id": world.org, "employee_email": e, "manager_email": m}  # noqa: E731
    url = f"{API}/team-watch/assign-manager"
    assert world.c.post(url, json=body(EMP[1], EMP[1])).status_code == 422                       # not themselves
    assert world.c.post(url, json=body(EMP[1], "ghost@test.local")).status_code == 404           # must be on the org chart
    # emp reports to mgr, so mgr cannot be made to report to emp
    assert world.c.post(url, json=body(MGR_EMAIL, EMP[1])).status_code == 422
    world.login(EMP)
    assert world.c.post(url, json=body(EMP[1], MGR_EMAIL)).status_code == 403


MGR_EMAIL = "mgr@test.local"


def test_new_tasks_with_no_goal_are_found(world):
    named(world)
    task(world, EMP[1], age=1, title="Random thing")
    task(world, MGR_EMAIL, age=2, title="Another")
    task(world, EMP[1], age=1, title="Has a goal", goal_id="g1")
    task(world, EMP[1], age=20, title="Old one")                  # not new any more
    task(world, EMP[1], "completed", age=1, title="Done")
    task(world, EMP[1], age=1, title="Bot", source="daily_checkin")
    g = tw.ungoaled(world.db, world.org)
    assert g["count"] == 2 and [i["title"] for i in g["items"]] == ["Random thing", "Another"]
    assert g["items"][0]["who"] == "Emma Employee"
    assert "2 new tasks have no goal: Random thing (Emma Employee), Another (Mark Manager)." == tw.goal_check_line(g)


def test_the_script_asks_about_goal_changes_and_the_team(world):
    assert script(world)["goal_check"] is None and script(world)["team"] == {"count": 0}
    world.db.daily_checkins.delete_many({})
    task(world, EMP[1], age=1, title="Random thing")
    behind(world)
    s = script(world)
    assert s["goal_check"]["count"] == 5 and s["goal_check"]["ask"] == "Has your goal changed, or are you working on something else?"
    assert s["team"] == {"count": 1}


def test_the_goal_check_answer_is_saved_and_remembered(world):
    assert world.save(goal_check="other", goal_check_note="  Helping   a client with a launch ").status_code == 200
    row = world.db.daily_checkins.find_one({})
    assert row["goal_check"] == "other" and row["goal_check_note"] == "Helping a client with a launch"
    assert world.save(goal_check="bogus").status_code == 422
    assert "Helping a client with a launch" in talk.owner_memory_block(world.db, world.org, OWNER[0])


def test_review_and_archived_tasks_are_not_held_against_anyone(world):
    named(world)
    task(world, EMP[1], "pending_review", due_days=4)                 # finished, waiting for a reviewer: not their delay
    task(world, EMP[1], "completed", due_days=2)
    task(world, EMP[1], "archived", due_days=9)                       # dropped work
    for d in (6, 3):
        task(world, EMP[1], due_days=d)
    p = next(x for x in tw.people(world.db, world.org) if x["email"] == EMP[1])
    assert (p["assigned"], p["done"], p["overdue"]) == (4, 2, 2)      # the archived one is not counted at all
    assert tw.ungoaled(world.db, world.org)["count"] == 2             # archived and in-review tasks need no goal question


def test_messy_real_world_data_does_not_break_the_team_view(world):
    """Odd dates, odd statuses, shared tasks, people not on the org chart, capital letters: nothing may crash."""
    named(world)
    now = datetime.utcnow()
    weird = [
        {"title": "no dates at all", "status": "pending"},
        {"title": "date only", "status": "Pending", "due_date": "2026-01-02"},
        {"title": "bad date", "status": "pending", "due_date": "soon"},
        {"title": "datetime obj", "status": "in_progress", "due_date": now - timedelta(days=3)},
        {"title": "no status", "due_date": (now - timedelta(days=3)).isoformat()},
        {"title": "upper email", "status": "pending", "assignee_email": "EMP@Test.Local", "due_date": (now - timedelta(days=3)).isoformat()},
        {"title": "stranger", "status": "pending", "assignee_email": "ghost@elsewhere.com", "due_date": (now - timedelta(days=3)).isoformat()},
        {"title": "unassigned", "status": "pending", "assignee_email": None, "due_date": (now - timedelta(days=3)).isoformat()},
        {"title": "ids only", "status": "pending", "assignee_email": None, "assignee_id": [EMP[1]], "due_date": (now - timedelta(days=3)).isoformat()},
    ]
    for w in weird:
        world.db.tasks.insert_one({"organization_id": world.org, "created_at": now - timedelta(days=5), "assignee_email": [EMP[1]], **w})
    assert isinstance(tw.underperformers(world.db, world.org), list)
    assert isinstance(tw.ungoaled(world.db, world.org)["count"], int)
    assert team(world)["people"] is not None
    assert world.c.get(f"{API}/script", params={"organization_id": world.org}).status_code == 200


def test_a_big_company_is_fast_enough(world):
    import time
    now = datetime.utcnow()
    emps = [f"p{i}@test.local" for i in range(120)]
    world.db.org_chart_members.insert_many([{"organization_id": world.org, "email": e, "full_name": f"P{i}", "manager_email": MGR_EMAIL} for i, e in enumerate(emps)])
    world.db.tasks.insert_many([{"title": f"t{i}", "organization_id": world.org, "assignee_email": emps[i % 120], "status": "completed" if i % 3 else "pending",
                                 "created_at": now - timedelta(days=i % 25), "updated_at": now - timedelta(days=i % 9),
                                 "due_date": (now - timedelta(days=i % 12)).isoformat()} for i in range(6000)])
    start = time.time()
    people = tw.underperformers(world.db, world.org)
    tw.ungoaled(world.db, world.org)
    assert len(people) <= 3 and time.time() - start < 8                            # mongomock is far slower than a real database


# ================================================================ Roger: related tasks -> one goal, or merge into a goal
import json as _json  # noqa: E402

import app.core.goal_links as gl  # noqa: E402


def goal(world, title, status="active", **extra):
    world.db.goals.insert_one({"title": title, "status": status, "organization_id": world.org, "created_at": datetime.utcnow(), **extra})
    return str(world.db.goals.find_one({"title": title})["_id"])


def acme(world):
    """Three related tasks of two people, plus one unrelated."""
    named(world)
    task(world, EMP[1], age=1, title="Acme renewal proposal draft", priority="high", department="Sales")
    task(world, MGR_EMAIL, age=2, title="Acme renewal contract review", department="Sales")
    task(world, EMP[1], age=3, title="Prepare Acme renewal pricing", department="Sales")
    task(world, EMP[1], age=4, title="Book office plants")


def links(world):
    return world.c.get(f"{API}/goal-links", params={"organization_id": world.org}).json()


def link_apply(world, sid, **extra):
    return world.c.post(f"{API}/goal-links/apply", json={"organization_id": world.org, "suggestion_id": sid, **extra})


def link_dismiss(world, sid):
    return world.c.post(f"{API}/goal-links/dismiss", json={"organization_id": world.org, "suggestion_id": sid})


def test_rules_group_related_tasks_and_leave_the_unrelated_alone(world):
    acme(world)
    r = links(world)
    assert r["source"] == "rules" and len(r["suggestions"]) == 1
    s = r["suggestions"][0]
    assert s["kind"] == "group" and sorted(t["title"] for t in s["tasks"]) == [
        "Acme renewal contract review", "Acme renewal proposal draft", "Prepare Acme renewal pricing"]
    assert s["title"] and s["reason"] and {t["who"] for t in s["tasks"]} == {"Emma Employee", "Mark Manager"}


def test_rules_suggest_merging_a_task_into_a_matching_goal(world):
    acme(world)
    gid = goal(world, "Acme renewal programme")
    s = next(x for x in links(world)["suggestions"] if x["kind"] == "merge" or x["kind"] == "group")
    kinds = {x["kind"] for x in links(world)["suggestions"]}
    assert "merge" in kinds and s is not None
    m = next(x for x in links(world)["suggestions"] if x["kind"] == "merge")
    assert m["goal_title"] == "Acme renewal programme" and gid


def test_yes_creates_one_goal_owned_by_the_owner_and_links_the_tasks_quietly(world):
    acme(world)
    s = links(world)["suggestions"][0]
    before_notifs = world.db.notifications.count_documents({})
    r = link_apply(world, s["id"], title="  Acme   renewal  push ").json()
    assert r["applied"] == 3 and r["goal_title"] == "Acme renewal push"
    g = world.db.goals.find_one({"title": "Acme renewal push"})
    assert g["source"] == "roger_group" and g["status"] == "active" and g["assignee_email"] == OWNER[1] and g["priority"] == "high"
    assert g["department"] == "Sales" and g["organization_id"] == world.org
    linked = list(world.db.tasks.find({"goal_id": str(g["_id"])}))
    assert len(linked) == 3 and {t["assignee_email"][0] if isinstance(t["assignee_email"], list) else t["assignee_email"] for t in linked} == {EMP[1], MGR_EMAIL}
    assert world.db.tasks.find_one({"title": "Book office plants"}).get("goal_id") is None
    assert world.db.notifications.count_documents({}) == before_notifs                 # nobody is told
    assert link_apply(world, s["id"]).json() == {"applied": 0, "already": True}         # a second tap changes nothing
    assert world.db.goals.count_documents({"source": "roger_group"}) == 1
    assert links(world)["suggestions"] == []


def test_yes_on_a_merge_only_sets_the_goal_link(world):
    acme(world)
    gid = goal(world, "Acme renewal programme")
    m = next(x for x in links(world)["suggestions"] if x["kind"] == "merge")
    goals_before = world.db.goals.count_documents({})
    r = link_apply(world, m["id"]).json()
    assert r["applied"] == 1 and r["goal_id"] == gid and world.db.goals.count_documents({}) == goals_before
    assert world.db.tasks.count_documents({"goal_id": gid}) == 1


def test_no_is_remembered_and_not_suggested_again(world):
    acme(world)
    s = links(world)["suggestions"][0]
    assert link_dismiss(world, s["id"]).json() == {"dismissed": True}
    assert links(world)["suggestions"] == []
    assert link_apply(world, s["id"]).status_code == 409                               # a dismissed one cannot be applied
    world.db.daily_checkins.delete_many({})                                            # tomorrow: the list is built again
    assert links(world)["suggestions"] == []                                           # but the same group does not come back


def test_tasks_that_got_a_goal_meanwhile_drop_out(world):
    acme(world)
    links(world)
    one = world.db.tasks.find_one({"title": "Acme renewal contract review"})
    world.db.tasks.update_one({"_id": one["_id"]}, {"$set": {"goal_id": "g-other"}})
    r = links(world)["suggestions"]
    assert len(r) == 1 and len(r[0]["tasks"]) == 3                                     # still 2 free: listed, but ...
    s = r[0]
    done = link_apply(world, s["id"]).json()
    assert done["applied"] == 2 and world.db.tasks.find_one({"_id": one["_id"]})["goal_id"] == "g-other"   # the task that moved is untouched


def test_only_the_owner_and_only_todays_saved_suggestions(world):
    acme(world)
    s = links(world)["suggestions"][0]
    assert link_apply(world, "s9").status_code == 404
    world.login(EMP)
    assert world.c.get(f"{API}/goal-links", params={"organization_id": world.org}).status_code == 403
    assert link_apply(world, s["id"]).status_code == 403
    assert link_dismiss(world, s["id"]).status_code == 403
    world.login(OWNER)
    assert world.db.goals.count_documents({"source": "roger_group"}) == 0


def test_the_ai_finds_groups_and_merges_and_made_up_ids_are_ignored(world, monkeypatch):
    acme(world)
    gid = goal(world, "Grow revenue")

    async def fake(prompt, **k):
        tasks = _json.loads(prompt.split("TASKS: ")[1].split("\nGOALS:")[0])
        goals = _json.loads(prompt.split("GOALS: ")[1].split("\n\n")[0])
        by = {t["title"]: t["id"] for t in tasks}
        return _json.dumps({
            "merges": [{"task": by["Prepare Acme renewal pricing"], "goal": goals[0]["id"], "reason": "Pricing drives revenue"},
                       {"task": "t99", "goal": "g99", "reason": "made up"}],
            "groups": [{"title": "Acme renewal", "tasks": [by["Acme renewal proposal draft"], by["Acme renewal contract review"], "t98"], "reason": "Same client"}]})

    monkeypatch.setattr(ca, "llm_available", lambda: True)
    monkeypatch.setattr(ai_client, "get_ai_response", fake)
    r = links(world)
    assert r["source"] == "ai"
    kinds = sorted(s["kind"] for s in r["suggestions"])
    assert kinds == ["group", "merge"]
    group = next(s for s in r["suggestions"] if s["kind"] == "group")
    assert group["title"] == "Acme renewal" and len(group["tasks"]) == 2               # the made-up t98 was dropped
    merge = next(s for s in r["suggestions"] if s["kind"] == "merge")
    assert merge["goal_title"] == "Grow revenue" and merge["tasks"][0]["title"] == "Prepare Acme renewal pricing" and gid


def test_when_the_ai_is_down_or_talks_nonsense_the_rules_take_over(world, monkeypatch):
    acme(world)

    async def junk(prompt, **k):
        return "sorry, I cannot do that"

    monkeypatch.setattr(ca, "llm_available", lambda: True)
    monkeypatch.setattr(ai_client, "get_ai_response", junk)
    r = links(world)
    assert r["source"] == "rules" and r["suggestions"] and r["suggestions"][0]["kind"] == "group"


def test_at_most_three_suggestions_and_the_owners_own_list_is_left_out(world):
    named(world)
    for topic in ("zebra stripes", "comet orbit", "maple syrup", "river delta"):
        for n in ("first", "second"):
            task(world, EMP[1], title=f"{topic} {n}")
    for i in (1, 2):
        task(world, EMP[1], title="zulu rollout checklist", source="daily_checkin")
    r = links(world)["suggestions"]
    assert len(r) == 3 and all("zulu" not in t["title"] for s in r for t in s["tasks"])


def test_the_script_says_when_roger_has_something_to_look_at(world):
    assert script(world)["links"] == {"possible": False}
    world.db.daily_checkins.delete_many({})
    acme(world)
    assert script(world)["links"] == {"possible": True}


# ================================================================ no fake content, and skips are remembered
def test_a_skipped_question_is_remembered_for_the_day(world):
    assert world.save(seen=["prios", "goal"]).status_code == 200
    assert world.save(seen=["goal", "team"]).status_code == 200
    assert sorted(world.today()["checkin"]["seen"]) == ["goal", "prios", "team"]       # added once each, nothing lost
    assert world.save(seen=["mood"]).status_code == 422                                # only the skippable questions
    assert "seen" in world.db.daily_checkins.find_one({}) and world.today()["completed"] is False


def test_one_tap_priorities_come_only_from_the_owners_real_work(world):
    assert script(world)["sample_priorities"] == []                                   # no data, no chips
    world.db.daily_checkins.delete_many({})
    task(world, OWNER[1], due_days=5, title="Sign the lease")                         # mine and late
    task(world, OWNER[1], "blocked", title="Vendor contract")                         # mine and blocked
    task(world, OWNER[1], "completed", due_days=5, title="Old done thing")            # finished: left out
    task(world, EMP[1], due_days=5, title="Someone else's late task")                 # not mine: left out
    task(world, OWNER[1], due_days=5, title="Bot made this", source="daily_checkin")  # the bot's own: left out
    task(world, EMP[1], "pending_review", title="Done, wants my OK")
    task(world, MGR_EMAIL, "pending_review", title="Also wants my OK")
    world.db.goals.insert_one({"title": "Land 3 new clients", "status": "active", "organization_id": world.org, "assignee_email": OWNER[1],
                               "created_at": datetime.utcnow()})
    world.db.goals.insert_one({"title": "Not mine", "status": "active", "organization_id": world.org, "assignee_email": EMP[1], "created_at": datetime.utcnow()})
    chips = script(world)["sample_priorities"]
    assert chips == ["Finish: Sign the lease", "Unblock: Vendor contract", "Clear the 2 tasks waiting for my OK", "Move forward: Land 3 new clients"]


def test_a_priority_that_is_already_my_open_task_is_not_made_twice(world):
    task(world, OWNER[1], due_days=5, title="Sign the lease")
    task(world, OWNER[1], "blocked", title="Vendor contract")
    world.save(priorities=["Finish: Sign the lease", "Unblock: Vendor contract", "Sign the lease", "Brand new thing"])
    r = world.c.post(f"{API}/add-tasks", json={"organization_id": world.org}).json()
    assert r["created"] == 1 and r["existing"] == 3
    assert world.db.tasks.count_documents({"title": "Sign the lease"}) == 1


# ================================================================ Step 2: the AI plans the day, code checks it
def ai_says(monkeypatch, reply):
    async def fake(prompt, **k):
        return reply(prompt) if callable(reply) else reply
    monkeypatch.setattr(ca, "llm_available", lambda: True)
    monkeypatch.setattr(ai_client, "get_ai_response", fake)


def test_without_the_ai_the_plan_is_the_standard_order(world):
    s = script(world)
    assert s["plan_source"] == "rules" and s["focus"] is None
    assert s["order"][:2] == ["mood", "prios"] and set(s["order"]) <= {"mood", "followup", "prios", "goal", "goalcheck", "links", "team", "sug", "open"}


def test_the_ai_plan_reorders_and_picks_chips_but_cannot_invent(world, monkeypatch):
    task(world, OWNER[1], due_days=5, title="Sign the lease")
    task(world, OWNER[1], "blocked", title="Vendor contract")
    reply = ('{"order": ["mood", "sug", "bogus", "prios", "goal"], "chips": ["c2", "c1", "c99", "nope"], '
             '"focus": {"question": "The lease is late. What is stopping it?", "fact": "c1", "options": ["Waiting on legal", "Just busy", "Drop it"]}}')
    ai_says(monkeypatch, lambda p: reply if "You plan today" in p else "{}")
    s = script(world)
    assert s["plan_source"] == "ai"
    assert s["order"][0] == "mood" and s["order"].index("sug") < s["order"].index("prios")        # reordered
    assert "bogus" not in s["order"] and "open" not in s["order"]                                 # unknown ignored; a soft topic may be left out
    assert s["sample_priorities"] == ["Unblock: Vendor contract", "Finish: Sign the lease"]       # only real candidates, in the AI's order
    assert s["focus"] == {"question": "The lease is late. What is stopping it?", "fact": "Finish: Sign the lease", "options": ["Waiting on legal", "Just busy", "Drop it"]}
    assert "focus" in s["order"]


def test_a_bad_ai_plan_changes_nothing(world, monkeypatch):
    ai_says(monkeypatch, lambda p: '{"order": ["sug"], "chips": ["x"], "focus": {"question": "?", "fact": "c40"}}' if "You plan today" in p else "{}")
    s = script(world)
    assert s["order"][:2] == ["mood", "prios"]                    # mood first and priorities always stay
    assert s["focus"] is None                                     # a question about something that does not exist is dropped


def test_the_real_signals_are_never_dropped_by_the_plan(world, monkeypatch):
    behind(world)
    ai_says(monkeypatch, lambda p: '{"order": ["mood", "prios"], "chips": [], "focus": null}' if "You plan today" in p else "{}")
    s = script(world)
    assert s["team"]["count"] >= 1 and "team" in s["order"]       # people falling behind are still raised


# ================================================================ Step 3: understand what they type; changes only after a yes
def react(world, step, text):
    return world.c.post(f"{API}/react", json={"organization_id": world.org, "step": step, "text": text}).json()


def test_the_bot_proposes_a_reschedule_for_a_real_task_and_changes_nothing(world, monkeypatch):
    task(world, OWNER[1], due_days=5, title="Board deck")
    before = world.db.tasks.find_one({"title": "Board deck"})
    tid = str(before["_id"])
    soon = (date.today() + timedelta(days=3)).isoformat()
    ai_says(monkeypatch, lambda p: '{"reply": "Deck moved, got it 👍", "action": {"kind": "reschedule", "task": "t1", "date": "%s"}}' % soon)
    r = react(world, "open_answer", "push the board deck to friday")
    assert r["line"] == "Deck moved, got it 👍"
    assert r["action"] == {"kind": "reschedule", "task_id": tid, "task_title": "Board deck", "date": soon}
    assert world.db.tasks.find_one({"title": "Board deck"})["due_date"] == before["due_date"]       # proposed only


def test_a_made_up_task_or_a_far_date_is_never_proposed(world, monkeypatch):
    task(world, OWNER[1], due_days=5, title="Board deck")
    far = (date.today() + timedelta(days=200)).isoformat()
    for bad in ('{"kind": "reschedule", "task": "t9", "date": "%s"}' % (date.today() + timedelta(days=2)).isoformat(),
                '{"kind": "reschedule", "task": "t1", "date": "%s"}' % far,
                '{"kind": "reschedule", "task": "t1", "date": "2020-01-01"}', '{"kind": "delete_everything"}', '"junk"'):
        ai_says(monkeypatch, '{"reply": "ok 👍", "action": %s}' % bad)
        assert react(world, "open_answer", "whatever")["action"] is None


def test_only_the_owners_own_open_tasks_are_shown_to_the_ai(world, monkeypatch):
    task(world, OWNER[1], due_days=5, title="Mine open")
    task(world, OWNER[1], "completed", title="Mine done")
    task(world, EMP[1], due_days=5, title="Someone elses")
    seen = {}
    ai_says(monkeypatch, lambda p: seen.setdefault("p", p) and '{"reply": "ok 👍", "action": null}')
    react(world, "open_answer", "hello")
    assert "Mine open" in seen["p"] and "Mine done" not in seen["p"] and "Someone elses" not in seen["p"]


def apply(world, **body):
    return world.c.post(f"{API}/apply-action", json={"organization_id": world.org, **body})


def test_confirmed_actions_change_only_the_owners_own_things(world):
    world.save(priorities=["One"])
    r = apply(world, kind="add_priority", text="Call the bank").json()
    assert r["done"] and r["priorities"] == ["One", "Call the bank"]
    assert apply(world, kind="add_priority", text="call the bank").json()["done"] is False         # no duplicates

    r = apply(world, kind="create_task", text="Renew the licence").json()
    t = world.db.tasks.find_one({"title": "Renew the licence"})
    assert r["done"] and t["source"] == "daily_checkin" and t["assignee_email"] == OWNER[1]
    assert apply(world, kind="create_task", text="Renew the licence").json()["done"] is False       # not made twice
    assert world.db.notifications.count_documents({}) == 0                                          # nobody is told

    task(world, OWNER[1], due_days=5, title="Board deck")
    tid = str(world.db.tasks.find_one({"title": "Board deck"})["_id"])
    when = (date.today() + timedelta(days=4)).isoformat()
    assert apply(world, kind="reschedule", task_id=tid, date=when).json()["done"]
    moved = world.db.tasks.find_one({"title": "Board deck"})
    assert str(moved["due_date"])[:10] == when and moved["due_date_history"][-1]["to"] == when


def test_a_confirmed_reschedule_is_still_checked(world):
    task(world, EMP[1], due_days=5, title="Their task")
    other = str(world.db.tasks.find_one({"title": "Their task"})["_id"])
    ok = (date.today() + timedelta(days=2)).isoformat()
    assert apply(world, kind="reschedule", task_id=other, date=ok).status_code == 404               # not the owner's task
    task(world, OWNER[1], due_days=5, title="Mine")
    mine = str(world.db.tasks.find_one({"title": "Mine"})["_id"])
    assert apply(world, kind="reschedule", task_id=mine, date="2020-01-01").status_code == 422
    assert apply(world, kind="reschedule", task_id=mine, date=(date.today() + timedelta(days=90)).isoformat()).status_code == 422
    assert apply(world, kind="reschedule", task_id="notanid", date=ok).status_code == 422
    world.db.tasks.update_one({"title": "Mine"}, {"$set": {"assignee_id": [OWNER[1], EMP[1]]}})
    assert apply(world, kind="reschedule", task_id=mine, date=ok).status_code == 409                # shared: not changed from here
    world.login(EMP)
    assert apply(world, kind="add_priority", text="x").status_code == 403


def test_the_focus_answer_is_saved(world):
    assert world.save(focus_answer="Waiting on legal", seen=["focus"]).status_code == 200
    d = world.today()["checkin"]
    assert d["focus_answer"] == "Waiting on legal" and "focus" in d["seen"]
