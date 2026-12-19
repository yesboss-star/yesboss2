"""Let's Talk must know which tasks are late: it once told the owner "nothing is late" while the Task page showed late tasks,
because the assistant was only given titles and statuses, never due dates."""
import asyncio
from datetime import date

import pytest

from app.api import assistant
from app.core import file_processor

TODAY = date(2026, 12, 19)


def _task(title, due, status="pending", who="ravi@x.com"):
    return {"organization_id": "org-1", "title": title, "status": status, "due_date": due, "assignee_id": [who] if who else [],
            "created_at": "2026-12-01", "priority": "medium"}


@pytest.mark.parametrize("task,expected", [
    (_task("a", "2026-12-17T23:59:59"), 2),
    (_task("b", "2026-12-18T23:59:59"), 1),
    (_task("c", "2026-12-19T23:59:59"), 0),
    (_task("d", "2026-12-22T23:59:59"), -3),
    (_task("e", "2026-12-17", status="completed"), None),      # finished work is never late
    (_task("f", "2026-12-17", status="done"), None),
    (_task("g", None), None),                                  # no due date
    (_task("h", "not a date"), None),
])
def test_days_late(task, expected):
    assert assistant._days_late(task, TODAY) == expected


def test_late_tasks_sort_first_most_late_first():
    docs = [_task("soon", "2026-12-22"), _task("none", None), _task("late1", "2026-12-18"), _task("late5", "2026-12-14"),
            _task("today", "2026-12-19"), _task("done", "2026-12-01", status="completed")]
    names = [d["title"] for d in sorted(docs, key=lambda d: assistant._due_sort_key(d, TODAY))]
    assert names[:2] == ["late5", "late1"]
    assert names.index("today") < names.index("soon")
    assert names[-2:] == ["none", "done"] or set(names[-2:]) == {"none", "done"}


def test_a_task_line_says_how_late_it_is():
    assert "LATE by 2 days (due 2026-12-17)" in assistant._task_line({"title": "A", "status": "pending", "due": "2026-12-17", "days_late": 2})
    assert "LATE by 1 day " in assistant._task_line({"title": "A", "status": "pending", "due": "2026-12-18", "days_late": 1})
    assert "due today" in assistant._task_line({"title": "A", "status": "pending", "due": "2026-12-19", "days_late": 0})
    assert "due 2026-12-22" in assistant._task_line({"title": "A", "status": "pending", "due": "2026-12-22", "days_late": -3})
    assert assistant._task_line({"title": "A", "status": "pending", "due": None, "days_late": None}) == "A (pending)"


def test_late_lines_are_empty_without_counts_and_list_the_late_tasks_with_them():
    assert assistant._late_lines({"total": 3}) == ""
    text = assistant._late_lines({"today": "2026-12-19", "overdue": 2, "due_today": 1,
                                  "overdue_items": [{"title": "Fix X", "who": ["Ravi"], "days_late": 2}]})
    assert "Today is 2026-12-19" in text and "Late (open and past due): 2" in text and "due today: 1" in text
    assert "- Fix X — Ravi, 2 day(s) late" in text


class _Q(list):
    def sort(self, key=None, direction=None, **kw):
        if isinstance(key, str):
            list.sort(self, key=lambda d: str(d.get(key)), reverse=(direction == -1))
        return self

    def limit(self, n):
        del self[n:]
        return self


class _Coll:
    def __init__(self, docs):
        self.docs = docs

    def find(self, query=None, *a, **k):
        q = query or {}
        return _Q(dict(d) for d in self.docs if all(d.get(f) == v for f, v in q.items() if not isinstance(v, dict)))


class _DB:
    def __init__(self, tasks):
        self.c = {n: _Coll([]) for n in ("goals", "employees", "org_chart_members", "users", "team_updates", "organizations", "session_insights")}
        self.c["tasks"] = _Coll(tasks)
        self.c["employees"] = _Coll([{"organization_id": "org-1", "email": "ravi@x.com", "full_name": "Ravi Kumar"}])

    def __getattr__(self, name):
        try:
            return self.c[name]
        except KeyError:
            raise AttributeError(name)

    def __getitem__(self, name):
        return self.c.setdefault(name, _Coll([]))


def test_the_snapshot_counts_late_tasks_and_keeps_them_in_the_per_person_list(monkeypatch):
    monkeypatch.setattr(file_processor, "get_org_document_context", lambda *a, **k: None)
    monkeypatch.setattr(file_processor, "search_documents", lambda *a, **k: None)
    monkeypatch.setattr(assistant, "today_local", lambda: TODAY)
    # ten newer tasks hide the one old late task under the old "first six" cap
    tasks = [_task(f"new {i}", "2026-12-30") for i in range(10)] + [_task("Old late job", "2026-12-15"), _task("Nobody's", "2026-12-16", who=None)]
    snap = asyncio.run(assistant._gather_org_snapshot(_DB(tasks), "org-1", user_id=None, user_email=None))
    assert snap["tasks"]["overdue"] == 2
    assert snap["tasks"]["today"] == "2026-12-19"
    late = {i["title"]: i for i in snap["tasks"]["overdue_items"]}
    assert late["Old late job"]["days_late"] == 4 and late["Old late job"]["who"] == ["Ravi Kumar"]
    assert late["Nobody's"]["who"] == ["nobody yet"]
    ravi = next(w for w in snap["team_workload"] if w["email"] == "ravi@x.com")
    assert ravi["tasks"][0]["title"] == "Old late job" and ravi["tasks"][0]["days_late"] == 4
