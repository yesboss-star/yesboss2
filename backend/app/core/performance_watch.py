"""Who needs the owner's attention this week, why, and what to do about it (for the weekly report).

Worked out from the task list alone, no AI, so every line can be checked against the tasks. For each person
(the owner is left out) it looks at the open work and at the last seven days:

* overdue tasks and how late the worst one is (tasks marked blocked are not counted against the person),
* open tasks nobody has touched for five days or more,
* tasks that were escalated, and reminders sent about their tasks,
* of the tasks that fell due this week, how many were finished on time.

The score only ranks people against each other; it is never shown. The report shows the top few above a bar
(nobody is named just for being last), each with plain reasons and a suggested next step, plus who delivered
well and who has nothing assigned. It is facts about the work, not a verdict about the person: someone on leave, or
waiting on another team, will look bad here, so the report says to check before acting.

``compute`` holds all the rules and touches no database.
"""
import logging
from datetime import datetime, timedelta
from statistics import median
from typing import Any

from .owner_alerts import BLOCKED_STATUSES, DONE_STATUSES, as_naive_utc

logger = logging.getLogger("yesboss.performance_watch")

WINDOW = timedelta(days=7)
STALE_AFTER = timedelta(days=5)
TOP = 3
MIN_TASKS = 2              # fewer open-plus-finished tasks than this is too little to judge anyone on
THRESHOLD = 15             # the bar a score must clear to be named
HEAVY_LOAD_FACTOR = 1.5    # open tasks at least this many times the team median is a heavy load
HEAVY_LOAD_MIN = 6
NOTE = ("Based on the task list only. Check for leave, a task waiting on someone else, or a deadline that was "
        "unrealistic before acting.")


def _emails(value: Any) -> list[str]:
    items = value if isinstance(value, (list, tuple)) else [value]
    return [str(v).strip().lower() for v in items if v and "@" in str(v)]


def _assignees(task: dict[str, Any]) -> set[str]:
    return set(_emails(task.get("assignee_email"))) | set(_emails(task.get("assignee_id")))


def _done_at(task: dict[str, Any]) -> datetime | None:
    return as_naive_utc(task.get("completed_at")) or as_naive_utc(task.get("updated_at"))


def stats_for(tasks: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    """Facts about one person's tasks."""
    start = now - WINDOW
    open_, done_week, due_week, on_time = [], 0, 0, 0
    overdue, blocked, stale, escalated, reminders = [], 0, 0, 0, 0
    for t in tasks:
        status = str(t.get("status") or "").lower()
        due = as_naive_utc(t.get("due_date"))
        if status in DONE_STATUSES:
            done_at = _done_at(t)
            if done_at and done_at >= start:
                done_week += 1
            if due and start <= due <= now:
                due_week += 1
                on_time += bool(done_at and done_at <= due)
            continue
        open_.append(t)
        if status in BLOCKED_STATUSES:
            blocked += 1
            continue                      # waiting on someone else: not held against this person
        if due and start <= due <= now:
            due_week += 1
        if due and due < now:
            overdue.append((t, (now - due).days))
        touched = as_naive_utc(t.get("updated_at")) or as_naive_utc(t.get("created_at"))
        if touched and now - touched >= STALE_AFTER:
            stale += 1
        escalated += int(t.get("escalation_level") or 0) > 0
        reminders += int(t.get("followup_count") or 0)
    worst = max(overdue, key=lambda x: x[1]) if overdue else None
    return {
        "open": len(open_), "done_week": done_week, "overdue": len(overdue), "blocked": blocked,
        "max_days_late": worst[1] if worst else 0, "worst_title": (worst[0].get("title") if worst else None),
        "stale": stale, "escalated": escalated, "reminders": reminders,
        "due_week": due_week, "on_time": on_time,
        "on_time_pct": round(100 * on_time / due_week) if due_week else None,
    }


def score(s: dict[str, Any]) -> float:
    pts = 10 * min(s["overdue"], 5) + 1.5 * min(s["max_days_late"], 14) + 4 * min(s["stale"], 4) + 6 * min(s["escalated"], 3)
    pts += 1.5 * min(s["reminders"], 6)
    if s["due_week"] >= 2:
        pts += 20 * (1 - s["on_time"] / s["due_week"])
    return round(pts, 1)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def reasons_for(s: dict[str, Any]) -> list[str]:
    out = []
    if s["overdue"]:
        late = f", the worst {_plural(s['max_days_late'], 'day')} late" if s["max_days_late"] else ""
        out.append(f"{_plural(s['overdue'], 'task')} overdue{late}")
    if s["due_week"] >= 2 and s["on_time_pct"] is not None and s["on_time_pct"] < 60:
        out.append(f"none of the {s['due_week']} tasks due this week were finished on time" if not s["on_time"]
                   else f"only {s['on_time']} of {s['due_week']} tasks due this week were finished on time")
    if s["stale"]:
        out.append(f"{_plural(s['stale'], 'open task')} with no update for 5 days or more")
    if s["escalated"]:
        out.append(f"{_plural(s['escalated'], 'task')} escalated")
    if s["reminders"] >= 3:
        out.append(f"{s['reminders']} reminders sent about their tasks")
    return out


def actions_for(person: dict[str, Any], s: dict[str, Any], med_open: float, lightest: list[str]) -> list[str]:
    """Up to three concrete next steps, most useful first."""
    out = []
    manager = person.get("manager")
    who = f"their manager {manager}" if manager else "them"
    if s["overdue"] and s["worst_title"]:
        out.append(f"Talk to {who} about \"{s['worst_title']}\" ({_plural(s['max_days_late'], 'day')} late) and ask what is in the way.")
    elif s["overdue"]:
        out.append(f"Talk to {who} about the overdue tasks and ask what is in the way.")
    if s["open"] >= HEAVY_LOAD_MIN and s["open"] >= HEAVY_LOAD_FACTOR * med_open:
        extra = f", for example to {' or '.join(lightest)}" if lightest else ""
        out.append(f"{s['open']} open tasks against a team median of {med_open:g}: move 2 or 3 to someone with room{extra}.")
    if s["stale"] >= 2:
        out.append("Ask for a status on the untouched tasks this week, or reassign them.")
    if s["due_week"] >= 2 and s["on_time_pct"] is not None and s["on_time_pct"] < 60 and not s["overdue"]:
        out.append("Check whether the deadlines are realistic before blaming the work.")
    if s["reminders"] >= 3:
        out.append("The reminders are not landing: raise it directly instead of sending more.")
    if s["escalated"] and not s["overdue"]:
        out.append("Look at the escalated tasks together and clear what is blocking them.")
    return out[:3]


def compute(members: list[dict[str, Any]], tasks: list[dict[str, Any]], owner_emails: set[str],
            now: datetime | None = None, top: int = TOP) -> dict[str, Any]:
    now = now or datetime.utcnow()
    owners = {e.lower() for e in owner_emails if e}
    people = {}
    for m in members:
        email = str(m.get("email") or "").strip().lower()
        if email and email not in owners:
            people[email] = {"email": email, "name": m.get("full_name") or email.split("@")[0],
                             "department": m.get("department") or "", "manager_email": str(m.get("manager_email") or "").strip().lower()}
    by_email = {e: [] for e in people}
    for t in tasks:
        for e in _assignees(t) & people.keys():
            by_email[e].append(t)

    names = {e: p["name"] for e, p in people.items()}
    for p in people.values():
        p["manager"] = names.get(p["manager_email"]) or (p["manager_email"].split("@")[0] if p["manager_email"] else "")
    stats = {e: stats_for(ts, now) for e, ts in by_email.items()}

    loaded = [s["open"] for s in stats.values() if s["open"] or s["done_week"]]
    med_open = float(median(loaded)) if loaded else 0.0
    # people with room: below the median load, and known to be working (someone with no activity may be away)
    lightest = [names[e] for e, s in sorted(stats.items(), key=lambda kv: kv[1]["open"])
                if s["open"] <= med_open and (s["open"] or s["done_week"])][:2]

    ranked = []
    for e, s in stats.items():
        if s["open"] + s["done_week"] < MIN_TASKS:
            continue
        pts = score(s)
        if pts >= THRESHOLD and reasons_for(s):
            ranked.append((pts, e))
    ranked.sort(reverse=True)

    needs = []
    for pts, e in ranked[:top]:
        p, s = people[e], stats[e]
        needs.append({"name": p["name"], "email": e, "department": p["department"], "manager": p["manager"], "score": pts,
                      "reasons": reasons_for(s), "actions": actions_for(p, s, med_open, [n for n in lightest if n != p["name"]]), "stats": s})

    good = sorted(((s["done_week"], e) for e, s in stats.items()
                   if s["done_week"] >= 2 and s["overdue"] == 0 and s["escalated"] == 0 and (s["on_time_pct"] is None or s["on_time_pct"] >= 80)),
                  reverse=True)
    flagged = {n["email"] for n in needs}
    recognition = [{"name": names[e], "email": e, "note": f"finished {_plural(n, 'task')} this week with nothing overdue"}
                   for n, e in good if e not in flagged][:2]
    no_work = [names[e] for e, s in stats.items() if not s["open"] and not s["done_week"]]

    owner_actions = []
    by_dept: dict[str, int] = {}
    for n in needs:
        if n["department"]:
            by_dept[n["department"]] = by_dept.get(n["department"], 0) + 1
    for dept, count in by_dept.items():
        if count >= 2:
            owner_actions.append(f"{count} of the {len(needs)} people named are in {dept}: look at that team's workload and manager, not only at the individuals.")
    heavy = [(s["open"], e) for e, s in stats.items() if s["open"] >= HEAVY_LOAD_MIN and s["open"] >= HEAVY_LOAD_FACTOR * med_open]
    if heavy and not any("open tasks against" in a for n in needs for a in n["actions"]):
        count, e = max(heavy)
        owner_actions.append(f"{names[e]} has {count} open tasks against a team median of {med_open:g}: the load is uneven.")
    if no_work:
        shown = ", ".join(no_work[:3]) + (f" and {len(no_work) - 3} more" if len(no_work) > 3 else "")
        owner_actions.append(f"Nothing is assigned to {shown}: give them work or find out why.")

    return {
        "period": {"start": (now - WINDOW).isoformat(), "end": now.isoformat()},
        "needs_attention": needs, "recognition": recognition, "no_work": no_work[:8],
        "owner_actions": owner_actions[:4],
        "team": {"people": len(people), "median_open": med_open,
                 "overdue_total": sum(s["overdue"] for s in stats.values())},
        "note": NOTE,
    }


def performance_watch(db: Any, org_id: str, now: datetime | None = None, top: int = TOP) -> dict[str, Any]:
    """The report section for one company. Never raises: a problem here must not stop the weekly report."""
    from bson import ObjectId

    from .notification_service import get_user_email

    try:
        org = db.organizations.find_one({"_id": ObjectId(org_id)}, {"owner_id": 1, "co_owners": 1}) if ObjectId.is_valid(str(org_id)) else None
        owner_ids = {i for i in [(org or {}).get("owner_id"), *((org or {}).get("co_owners") or [])] if i}
        owner_emails = {str(i).lower() for i in owner_ids if "@" in str(i)}
        owner_emails |= {(get_user_email(i) or "").lower() for i in owner_ids if "@" not in str(i)}
        members = list(db.org_chart_members.find({"organization_id": org_id}))
        tasks = list(db.tasks.find({"organization_id": org_id, "personal": {"$ne": True}}))   # not what a person keeps to themselves
        return compute(members, tasks, owner_emails, now, top)
    except Exception as e:
        logger.warning("performance watch failed for %s: %s", org_id, e)
        return {"needs_attention": [], "recognition": [], "no_work": [], "owner_actions": [], "team": {}, "note": NOTE, "error": True}


def summary_line(watch: dict[str, Any]) -> str:
    """One line for the notification that carries the weekly report."""
    needs = watch.get("needs_attention") or []
    if not needs:
        return "Nobody needs attention this week."
    return "Needs attention: " + ", ".join(n["name"] for n in needs) + "."
