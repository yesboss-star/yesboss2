"""The weekly report's "needs attention" section: who is named, why, what is suggested, and who may see it."""
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core import performance_watch as pw
from app.core.report_generator import generate_weekly_dept_pdf
from app.dependencies.auth import get_current_user, get_current_user_optional
from app.main import app

NOW = datetime(2026, 12, 15, 6, 0)


def iso(dt):
    return dt.replace(microsecond=0).isoformat()


def member(email, name=None, dept="Sales", manager=""):
    return {"email": email, "full_name": name or email.split("@")[0].title(), "department": dept, "manager_email": manager}


def task(email, title="Task", status="pending", due_days=None, touched_days=1, **extra):
    t = {"title": title, "status": status, "assignee_email": email,
         "created_at": NOW - timedelta(days=20), "updated_at": NOW - timedelta(days=touched_days)}
    if due_days is not None:
        t["due_date"] = iso(NOW - timedelta(days=due_days))
    t.update(extra)
    return t


def done(email, title="Done", due_days=2, finished_days=3):
    return task(email, title, status="completed", due_days=due_days, completed_at=NOW - timedelta(days=finished_days))


# ------------------------------------------------------------------ who is named
def test_a_person_with_late_untouched_work_is_named_with_reasons_and_a_next_step():
    members = [member("a@x.com", "Asha", manager="boss@x.com"), member("boss@x.com", "Bina"), member("c@x.com", "Chen")]
    tasks = [task("a@x.com", "Pricing deck", due_days=6, touched_days=9), task("a@x.com", "Client call", due_days=2, touched_days=7),
             done("c@x.com", "One"), done("c@x.com", "Two")]
    watch = pw.compute(members, tasks, set(), NOW)
    named = watch["needs_attention"]
    assert [n["name"] for n in named] == ["Asha"]
    assert "2 tasks overdue, the worst 6 days late" in named[0]["reasons"]
    assert any("no update for 5 days" in r for r in named[0]["reasons"])
    assert any("their manager Bina" in a and "Pricing deck" in a for a in named[0]["actions"])
    assert len(named[0]["actions"]) <= 3


def test_only_the_top_three_are_named_worst_first():
    members = [member(f"p{i}@x.com", f"P{i}") for i in range(5)]
    tasks = []
    for i in range(5):
        for k in range(i + 1):
            tasks.append(task(f"p{i}@x.com", f"T{i}{k}", due_days=3 + i, touched_days=1))
        tasks.append(task(f"p{i}@x.com", "Extra", due_days=1))
    named = pw.compute(members, tasks, set(), NOW)["needs_attention"]
    assert [n["name"] for n in named] == ["P4", "P3", "P2"]


def test_nobody_is_named_just_for_being_last():
    members = [member("a@x.com"), member("b@x.com")]
    tasks = [done("a@x.com", "A1"), done("a@x.com", "A2"), done("b@x.com", "B1"), task("b@x.com", "B2", due_days=-5)]   # all fine
    watch = pw.compute(members, tasks, set(), NOW)
    assert watch["needs_attention"] == []
    assert watch["owner_actions"] == []        # the report already says "Nobody stands out", no second line saying it again
    assert pw.summary_line(watch) == "Nobody needs attention this week."


def test_the_owner_is_never_named_and_too_little_work_is_not_judged():
    members = [member("owner@x.com", "Boss"), member("a@x.com", "Asha")]
    tasks = [task("owner@x.com", "Mine", due_days=9), task("owner@x.com", "Mine too", due_days=8), task("a@x.com", "Only one", due_days=9)]
    assert pw.compute(members, tasks, {"owner@x.com"}, NOW)["needs_attention"] == []     # owner skipped; one task is too few


def test_work_blocked_on_someone_else_is_not_held_against_the_person():
    members = [member("a@x.com", "Asha")]
    tasks = [task("a@x.com", "Waiting 1", status="blocked", due_days=9, touched_days=9),
             task("a@x.com", "Waiting 2", status="blocked", due_days=8, touched_days=9)]
    assert pw.compute(members, tasks, set(), NOW)["needs_attention"] == []


def test_a_task_listed_under_several_assignees_counts_for_each():
    members = [member("a@x.com", "Asha"), member("b@x.com", "Bo")]
    shared = task(["a@x.com", "b@x.com"], "Shared", due_days=5)
    other_a, other_b = task("a@x.com", "A2", due_days=4), task("b@x.com", "B2", due_days=4)
    names = {n["name"] for n in pw.compute(members, [shared, other_a, other_b], set(), NOW)["needs_attention"]}
    assert names == {"Asha", "Bo"}


# ------------------------------------------------------------------ the extras
def test_heavy_load_gets_a_rebalancing_step_naming_someone_with_room():
    members = [member("h@x.com", "Hana")] + [member(f"p{i}@x.com", f"P{i}") for i in range(3)]
    tasks = [task("h@x.com", f"H{k}", due_days=1 if k < 2 else None) for k in range(9)]
    tasks += [task(f"p{i}@x.com", f"Q{i}") for i in range(3)] + [done(f"p{i}@x.com", f"D{i}") for i in range(3)]
    named = pw.compute(members, tasks, set(), NOW)["needs_attention"]
    assert named and named[0]["name"] == "Hana"
    assert any("9 open tasks against a team median" in a and "move 2 or 3" in a for a in named[0]["actions"])


def test_good_weeks_are_recognised_and_people_with_nothing_assigned_are_listed():
    members = [member("g@x.com", "Gita"), member("idle@x.com", "Ira")]
    tasks = [done("g@x.com", "G1"), done("g@x.com", "G2"), done("g@x.com", "G3")]
    watch = pw.compute(members, tasks, set(), NOW)
    assert [r["name"] for r in watch["recognition"]] == ["Gita"]
    assert watch["no_work"] == ["Ira"]
    assert any("Nothing is assigned to Ira" in a for a in watch["owner_actions"])


def test_two_flagged_in_one_department_points_at_the_team_not_the_people():
    members = [member("a@x.com", "A", dept="Ops"), member("b@x.com", "B", dept="Ops"), member("c@x.com", "C", dept="Sales")]
    tasks = [task(e, f"{e}{k}", due_days=5 + k) for e in ("a@x.com", "b@x.com") for k in range(2)] + [done("c@x.com"), done("c@x.com", "Two")]
    watch = pw.compute(members, tasks, set(), NOW)
    assert any("2 of the 2 people named are in Ops" in a for a in watch["owner_actions"])


# ------------------------------------------------------------------ in the PDF, and who may see it
def test_the_weekly_pdf_carries_the_section_only_when_given_one():
    members = [member("a@x.com", "Asha")]
    watch = pw.compute(members, [task("a@x.com", "Late one", due_days=6), task("a@x.com", "Late two", due_days=5)], set(), NOW)
    reports = [{"employee_name": "Asha", "employee_email": "a@x.com", "department": "Sales", "metrics": {}, "ai_feedback": ""}]
    with_section = generate_weekly_dept_pdf(reports, "Acme", watch)
    without = generate_weekly_dept_pdf(reports, "Acme")
    assert with_section.startswith(b"%PDF") and without.startswith(b"%PDF") and len(with_section) > len(without)


def test_a_failure_while_working_it_out_never_breaks_the_report(offline_db, monkeypatch):
    monkeypatch.setattr(pw, "compute", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    watch = pw.performance_watch(offline_db.db, offline_db.org)
    assert watch["needs_attention"] == [] and watch["error"] is True


class U:
    def __init__(self, uid, email):
        self.id = uid
        self.uid = uid
        self.email = email
        self.custom_claims = {}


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
    for k in range(2):
        offline_db.db.tasks.insert_one({"organization_id": offline_db.org, "title": f"Late {k}", "status": "pending", "priority": "medium",
                                        "assignee_email": offline_db.emp, "created_at": now - timedelta(days=20),
                                        "updated_at": now - timedelta(days=9), "due_date": iso(now - timedelta(days=6 + k))})
    yield offline_db, who, TestClient(app)
    app.dependency_overrides.pop(get_current_user, None)
    app.dependency_overrides.pop(get_current_user_optional, None)


def test_only_the_owner_can_read_the_watch(api):
    o, who, c = api
    url = f"/api/v1/reports/performance-watch?organization_id={o.org}"
    who["u"] = U("emp-uid", o.emp)
    assert c.get(url).status_code == 403
    who["u"] = U(o.owner_uid, o.owner_email)
    r = c.get(url)
    assert r.status_code == 200
    names = [n["email"] for n in r.json()["watch"]["needs_attention"]]
    assert names == [o.emp]


def test_a_member_never_gets_the_names_in_a_report_or_its_download(api):
    o, who, c = api
    who["u"] = U(o.owner_uid, o.owner_email)
    made = c.post("/api/v1/reports/generate", json={"organization_id": o.org, "period": "weekly"})
    assert made.status_code == 200, made.text
    assert made.json()["report"]["performance_watch"]["needs_attention"]
    rid = made.json()["report"]["id"]
    stored = o.db.reports.find_one({})
    assert "performance_watch" not in stored["content"] and stored["owner_only"]["performance_watch"]

    who["u"] = U("emp-uid", o.emp)
    other = c.post("/api/v1/reports/generate", json={"organization_id": o.org, "period": "weekly"})
    assert other.status_code == 200 and "performance_watch" not in other.json()["report"]
    assert "owner_only" not in o.db.reports.find_one({"created_by": "emp-uid"})
    assert c.get(f"/api/v1/reports/download/{rid}?format=pdf").status_code == 200     # still downloads, without the section
