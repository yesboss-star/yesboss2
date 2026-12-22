"""Employee home page, Phase 1: what each person sees is about them only, and "I'm stuck" reaches the right person."""

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import HTTPException

import app.api.employee_dashboard as ed
from app.utils.dates import today_local


def _user(uid, email, role="employee"):
    return SimpleNamespace(id=uid, uid=uid, email=email, custom_claims={"role": role})


def _emp(env):
    return _user("emp-uid", env.emp)


def _owner(env):
    return _user(env.owner_uid, env.owner_email, "owner")


def _task(env, title, due=None, status="pending", who=None, by=None, created=None, updated=None, **extra):
    doc = {
        "organization_id": env.org, "title": title, "status": status, "priority": "medium",
        "assignee_email": who or env.emp, "created_by": by or env.owner_uid,
        "created_at": created or datetime.utcnow(), "updated_at": updated or datetime.utcnow(),
    }
    if due is not None:
        doc["due_date"] = due.isoformat() if hasattr(due, "isoformat") else due
    doc.update(extra)
    return env.db.tasks.insert_one(doc).inserted_id


def _home(env, user=None, **kw):
    return asyncio.run(ed.home(current_user=user or _emp(env), **kw))


@pytest.fixture
def on(offline_db):
    """The company with the employee dashboard switched on."""
    offline_db.db.organizations.update_one({"_id": ObjectId(offline_db.org)}, {"$set": {"features": {"employee_dashboard": True}}})
    return offline_db


# ---------------------------------------------------------------- what goes where
def test_tasks_land_in_the_right_places(on):
    env, today = on, today_local()
    _task(env, "Late by three", today - timedelta(days=3))
    _task(env, "Due today", today)
    _task(env, "This week", today + timedelta(days=3))
    _task(env, "Far away", today + timedelta(days=20))
    _task(env, "No date")
    _task(env, "Finished", today - timedelta(days=1), status="completed")
    _task(env, "Dropped", today - timedelta(days=1), status="cancelled")
    out = _home(env)
    assert out["counts"] == {"open": 5, "late": 1, "due_today": 1, "done_this_week": 1}
    assert [t["title"] for t in out["late"]] == ["Late by three"] and out["late"][0]["days_late"] == 3
    assert [t["title"] for t in out["due_today"]] == ["Due today"]
    assert [t["title"] for t in out["coming_up"]] == ["This week"]
    assert {t["title"] for t in out["later"]} == {"Far away", "No date"}
    assert [t["title"] for t in out["done_recently"]] == ["Finished"]


def test_most_late_comes_first_and_an_approved_task_is_never_late(on):
    env, today = on, today_local()
    _task(env, "A little late", today - timedelta(days=1))
    _task(env, "Very late", today - timedelta(days=9))
    _task(env, "Signed off long ago", today - timedelta(days=30), status="approved")
    out = _home(env)
    assert [t["title"] for t in out["late"]] == ["Very late", "A little late"]
    assert out["counts"]["late"] == 2


def test_finished_long_ago_is_not_this_weeks_win(on):
    env = on
    _task(env, "Old win", status="completed", updated_at=datetime.utcnow() - timedelta(days=10))
    assert _home(env)["counts"]["done_this_week"] == 0


# ---------------------------------------------------------------- only mine
def test_only_my_own_tasks_show(on):
    env, today = on, today_local()
    _task(env, "Mine", today)
    _task(env, "Manager's", today, who=env.mgr)
    _task(env, "I gave it away", today, who=env.mgr, by="emp-uid")           # I created it, someone else does it
    _task(env, "Shared with me only", today, who=env.mgr, reviewers=[env.emp])
    _task(env, "Mine by user id", today, who="someone@else.test", assignee_id=["emp-uid"])
    titles = {t["title"] for t in _home(env)["due_today"]}
    assert titles == {"Mine", "Mine by user id"}


def test_another_company_tasks_never_show(on):
    env, today = on, today_local()
    _task(env, "Other company", today, organization_id=str(ObjectId()))
    assert _home(env)["counts"]["open"] == 0


def test_there_is_no_way_to_ask_for_someone_else(on):
    """`home` takes no email or user id: the person is always the one signed in."""
    import inspect

    assert set(inspect.signature(ed.home).parameters) == {"organization_id", "current_user"}
    _task(on, "Manager's", today_local(), who=on.mgr)
    assert _home(on, _user("mgr-uid", on.mgr))["counts"]["open"] == 1
    assert _home(on)["counts"]["open"] == 0


def test_who_gave_me_the_task(on):
    env, today = on, today_local()
    _task(env, "From the boss", today)
    _task(env, "My own", today, by="emp-uid")
    by = {t["title"]: t["assigned_by"] for t in _home(env)["due_today"]}
    assert by["My own"] == "You"
    assert by["From the boss"] and by["From the boss"] != "You"


def test_new_for_you_is_recent_and_from_someone_else(on):
    env, today = on, today_local()
    _task(env, "Fresh from boss", today + timedelta(days=5))
    _task(env, "Old from boss", today + timedelta(days=5), created=datetime.utcnow() - timedelta(days=10))
    _task(env, "Fresh but mine", today + timedelta(days=5), by="emp-uid")
    assert [t["title"] for t in _home(env)["new_for_you"]] == ["Fresh from boss"]


# ---------------------------------------------------------------- meetings, goals, manager
def _meeting(env, day, attendees, status="booked", hhmm="100000", **extra):
    doc = {"organization_id": env.org, "title": "Sync", "status": status, "attendees": attendees,
           "created_by": env.owner_email, "start_dt": f"{day:%Y%m%d}T{hhmm}+0530", "end_dt": f"{day:%Y%m%d}T{int(hhmm[:2]) + 1:02d}0000+0530"}
    doc.update(extra)
    return env.db.meetings.insert_one(doc)


def test_only_my_meetings_today(on):
    env, today = on, today_local()
    _meeting(env, today, [env.emp], title="Mine, today")
    _meeting(env, today + timedelta(days=1), [env.emp], title="Tomorrow")
    _meeting(env, today, [env.emp], status="cancelled", title="Cancelled")
    _meeting(env, today, [env.mgr], title="Not mine")
    out = _home(env)["meetings_today"]
    assert [m["title"] for m in out] == ["Mine, today"]
    assert out[0]["start"] == "10:00" and out[0]["end"] == "11:00"


def test_a_meeting_lists_who_is_in_it_and_who_booked_it(on):
    env, today = on, today_local()
    _meeting(env, today, [env.emp, "Guest@Outside.example", ""], title="With names")
    m = _home(env)["meetings_today"][0]
    assert m["attendees"] == [env.emp.lower(), "guest@outside.example"]
    assert m["organizer"] == env.owner_email.lower()
    assert m["people"] == 2


def test_goals_show_progress_and_only_mine(on):
    env = on
    env.db.goals.insert_many([
        {"organization_id": env.org, "title": "Mine", "status": "active", "assignee_email": [env.emp], "task_counts": {"total": 4, "completed": 1}},
        {"organization_id": env.org, "title": "Done already", "status": "completed", "assignee_email": [env.emp]},
        {"organization_id": env.org, "title": "Theirs", "status": "active", "assignee_email": [env.mgr]},
        {"organization_id": env.org, "title": "No tasks yet", "status": "active", "assignee_id": ["emp-uid"]},
    ])
    goals = {g["title"]: g for g in _home(env)["goals"]}
    assert set(goals) == {"Mine", "No tasks yet"}
    assert goals["Mine"]["percent"] == 25 and goals["No tasks yet"]["percent"] is None


def test_manager_and_dashboard_profile_come_with_it(on):
    env = on
    env.db.org_chart_members.update_one({"email": env.mgr}, {"$set": {"full_name": "Maya Manager"}})
    env.db.org_chart_members.update_one({"email": env.emp}, {"$set": {"department": "Sales", "full_name": "Emma"}})
    out = _home(env)
    assert out["manager"] == {"email": env.mgr, "name": "Maya Manager"}
    assert out["me"]["name"] == "Emma" and out["me"]["pack"] == "sales"


def test_a_brand_new_person_gets_an_empty_but_working_page(on):
    out = _home(on)
    assert out["counts"] == {"open": 0, "late": 0, "due_today": 0, "done_this_week": 0}
    assert out["late"] == [] and out["meetings_today"] == [] and out["goals"] == []


# ---------------------------------------------------------------- the switch
def test_on_by_default_until_the_owner_switches_it_off(offline_db):
    env = offline_db
    assert _home(env)["counts"]["open"] == 0                       # a company that never chose gets the dashboard
    asyncio.run(ed.set_enabled(ed.EnabledBody(organization_id=env.org, enabled=False), current_user=_owner(env)))
    with pytest.raises(HTTPException) as err:                      # the owner's explicit "off" wins
        _home(env)
    assert err.value.status_code == 403
    assert _home(env, _owner(env))["counts"]["open"] == 0          # and the owner can still preview it


def test_the_owner_switches_it_on_and_off(offline_db):
    env = offline_db
    body = ed.EnabledBody(organization_id=env.org, enabled=True)
    assert asyncio.run(ed.set_enabled(body, current_user=_owner(env)))["enabled"] is True
    assert _home(env)["counts"]["open"] == 0
    asyncio.run(ed.set_enabled(ed.EnabledBody(organization_id=env.org, enabled=False), current_user=_owner(env)))
    with pytest.raises(HTTPException):
        _home(env)


def test_an_employee_cannot_switch_it_on(offline_db):
    env = offline_db
    with pytest.raises(HTTPException) as err:
        asyncio.run(ed.set_enabled(ed.EnabledBody(organization_id=env.org, enabled=True), current_user=_emp(env)))
    assert err.value.status_code == 403


def test_the_server_wide_switch(offline_db, monkeypatch):
    monkeypatch.setenv("EMPLOYEE_DASHBOARD_ALL", "true")
    assert _home(offline_db)["counts"]["open"] == 0


def test_asking_for_another_company_is_refused(on):
    with pytest.raises(HTTPException) as err:
        _home(on, organization_id=str(ObjectId()))
    assert err.value.status_code == 403


def test_someone_without_a_company_is_told_so(on):
    with pytest.raises(HTTPException) as err:
        _home(on, _user("ghost", "ghost@nowhere.test"))
    assert err.value.status_code == 404


# ---------------------------------------------------------------- "I'm stuck"
def _blocked(env, user=None, **body):
    return asyncio.run(ed.blocked(ed.BlockedReport(**body), current_user=user or _emp(env)))


def test_stuck_on_a_task_tells_the_manager(on):
    env = on
    tid = _task(env, "Prepare the deck", today_local())
    out = _blocked(env, task_id=str(tid), note="Waiting for the numbers")
    assert out == {"sent": True, "to": env.mgr}
    note = env.db.notifications.find_one({"type": "task_blocked"})
    assert note and note["user_id"] in ("mgr-uid", env.mgr)
    assert "Prepare the deck" in note["title"] and note["message"] == "Waiting for the numbers"
    assert env.db.employee_blockers.count_documents({}) == 1


def test_a_task_that_is_not_mine_is_not_found(on):
    env = on
    theirs = _task(env, "Manager's task", today_local(), who=env.mgr)
    with pytest.raises(HTTPException) as err:
        _blocked(env, task_id=str(theirs), note="help")
    assert err.value.status_code == 404
    assert env.db.notifications.count_documents({"type": "task_blocked"}) == 0


def test_stuck_needs_something_to_say(on):
    with pytest.raises(HTTPException) as err:
        _blocked(on)
    assert err.value.status_code == 422
    with pytest.raises(HTTPException) as err:
        _blocked(on, note="x" * 501)
    assert err.value.status_code == 422


def test_with_no_manager_the_owner_is_told(on):
    env = on
    env.db.org_chart_members.update_one({"email": env.emp}, {"$unset": {"manager_email": ""}})
    out = _blocked(env, note="I cannot log in to the CRM")
    assert out["to"] == env.owner_email


def test_the_person_who_would_be_told_cannot_tell_themselves(on):
    env = on
    with pytest.raises(HTTPException) as err:
        _blocked(env, _owner(env), note="stuck")      # the owner has no manager, so the owner would be told
    assert err.value.status_code == 422


def test_only_a_few_reports_a_day(on):
    env = on
    for i in range(ed.MAX_BLOCKED_PER_DAY):
        _blocked(env, note=f"stuck {i}")
    with pytest.raises(HTTPException) as err:
        _blocked(env, note="one more")
    assert err.value.status_code == 429


def test_a_failed_send_is_not_counted(on, monkeypatch):
    env = on

    async def boom(**_):
        raise RuntimeError("mail server down")

    import app.core.notification_service as ns

    monkeypatch.setattr(ns, "create_and_deliver", boom)
    with pytest.raises(HTTPException) as err:
        _blocked(env, note="stuck")
    assert err.value.status_code == 502
    assert env.db.employee_blockers.count_documents({}) == 0


# ---------------------------------------------------------------- Phase 5: morning brief and getting-started list
def test_the_brief_says_what_matters_today(on):
    env, today = on, today_local()
    _task(env, "Send the quote", today)
    _task(env, "Chase payment", today - timedelta(days=2))
    out = _home(env)
    text = " ".join(out["brief"])
    assert "due today" in text and "Send the quote" in text
    assert "late" in text and "Chase payment" in text and "2 days late" in text
    assert len(out["brief"]) <= 3


def test_the_brief_for_an_empty_day_says_so(on):
    assert _home(on)["brief"] == ["Your day is clear. No meetings, nothing due, nothing late."]


def _new_joiner(env, days_ago=3):
    env.db.org_chart_members.update_one({"email": env.emp}, {"$set": {"created_at": datetime.utcnow() - timedelta(days=days_ago), "department": "Sales"}})


def test_a_new_joiner_sees_a_getting_started_list_that_ticks_itself(on):
    env = on
    _new_joiner(env)
    out = _home(env)["onboarding"]
    assert out["show"] and out["done"] == 0 and [i["id"] for i in out["items"]] == ["document", "task", "number"]
    env.db.documents.insert_one({"org_id": env.org, "user_id": "emp-uid", "filename": "w.pdf", "text": "x", "created_at": datetime.utcnow()})
    _task(env, "First one", status="completed")
    env.db.kpi_entries.insert_one({"organization_id": env.org, "user_email": env.emp, "kpi": "calls_made", "value": 1, "day": today_local().isoformat()})
    done = _home(env)["onboarding"]
    assert done["done"] == 3 and done["show"] is False            # finished: it goes away by itself


def test_someone_else_documents_do_not_tick_my_list(on):
    env = on
    _new_joiner(env)
    env.db.documents.insert_one({"org_id": env.org, "user_id": "mgr-uid", "filename": "w.pdf", "text": "x", "created_at": datetime.utcnow()})
    assert _home(env)["onboarding"]["items"][0]["done"] is False


def test_long_time_staff_and_people_without_a_join_date_do_not_see_it(on):
    env = on
    assert _home(env)["onboarding"]["show"] is False              # no join date on record
    _new_joiner(env, days_ago=ed.ONBOARDING_DAYS + 5)
    assert _home(env)["onboarding"]["show"] is False


def test_the_list_can_be_dismissed_and_only_for_yourself(on):
    env = on
    _new_joiner(env)
    asyncio.run(ed.dismiss_onboarding(current_user=_emp(env)))
    assert _home(env)["onboarding"]["show"] is False
    other = env.db.org_chart_members.find_one({"email": env.mgr})
    assert "onboarding_dismissed_at" not in other


# ---------------------------------------------------------------- Phase 4: employees open on My Day (owner's switch)
def _enabled(env, **body):
    return asyncio.run(ed.set_enabled(ed.EnabledBody(organization_id=env.org, **body), current_user=_owner(env)))


def test_landing_needs_the_dashboard_and_is_off_until_the_owner_turns_it_on(offline_db):
    env = offline_db
    assert asyncio.run(ed.get_settings(env.org, current_user=_owner(env))) == {"organization_id": env.org, "enabled": True, "landing": False}
    _enabled(env, enabled=False)                                   # the owner switches the dashboard off
    with pytest.raises(HTTPException) as e:
        _enabled(env, landing=True)                                # dashboard is off
    assert e.value.status_code == 422
    assert _enabled(env, enabled=True)["landing"] is False         # turning the dashboard on does not change the front door
    assert _enabled(env, landing=True) == {"organization_id": env.org, "enabled": True, "landing": True}
    assert _enabled(env, enabled=False) == {"organization_id": env.org, "enabled": False, "landing": False}   # off takes the front door with it


def test_the_employee_is_told_whether_my_day_is_their_front_door(offline_db):
    import app.api.employee_profiles as ep

    env = offline_db
    assert asyncio.run(ep.my_profile(current_user=_emp(env)))["landing_is_my_day"] is False
    _enabled(env, enabled=True, landing=True)
    out = asyncio.run(ep.my_profile(current_user=_emp(env)))
    assert out["dashboard_enabled"] is True and out["landing_is_my_day"] is True


def test_employees_cannot_change_the_front_door(on):
    with pytest.raises(HTTPException) as e:
        asyncio.run(ed.set_enabled(ed.EnabledBody(organization_id=on.org, landing=True), current_user=_emp(on)))
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        asyncio.run(ed.get_settings(on.org, current_user=_emp(on)))
    assert e.value.status_code == 403
