"""The owner's check-in bot looks at the team: who is falling behind, why, and what to do about it.

Everything starts from real task data of the last 30 days (``people``). From the numbers the code writes the likely
reasons (RCA) and a short improvement plan (PIP) with plain rules, so it always works and never invents a fact. The AI
may then re-word the reasons and add ideas, but only from the same numbers (``ai_polish``); if it is down, the rule
text stays. These are suggestions for the owner. Nothing here creates or changes a task.

Also here: the tasks that were created lately with no goal (``ungoaled``), for the bot's "has your goal changed?" question.
"""
import asyncio
import json
import logging
import re
from datetime import datetime, timedelta
from statistics import median
from typing import Any

from .identity import email_list
from .owner_alerts import as_naive_utc

logger = logging.getLogger("yesboss.team_watch")

WINDOW_DAYS = 30
MIN_TASKS = 3            # fewer tasks than this is too little to judge anyone by
MAX_PEOPLE = 3
STUCK_DAYS = 7
GOAL_CHECK_DAYS = 7      # a task with no goal counts as "new" for a week
# "pending_review" means the employee finished and a reviewer is checking: not their delay. Archived or cancelled work is ignored.
DONE = {"completed", "approved", "done", "pending_review"}
IGNORED = {"archived", "cancelled", "canceled", "deleted"}
BLOCKED = {"blocked", "at_risk"}
BOT_SOURCE = "daily_checkin"


def _assignees(task: dict) -> list[str]:
    emails = email_list(task.get("assignee_email")) or email_list(task.get("assignee_id"))
    return [e for e in emails if "@" in e]


def _owner_emails(db, org: str) -> set[str]:
    from bson import ObjectId

    try:
        o = db.organizations.find_one({"_id": ObjectId(org)}, {"owner_id": 1, "co_owners": 1}) or {}
    except Exception:
        return set()
    out = {str(x).strip().lower() for x in [o.get("owner_id"), *(o.get("co_owners") or [])] if x}
    # owners are stored by user id or email; match their emails through the users collection too
    for u in db.users.find({"uid": {"$in": list(out)}}, {"email": 1}):
        if u.get("email"):
            out.add(str(u["email"]).strip().lower())
    return out


def _members(db, org: str) -> dict[str, dict]:
    return {str(m.get("email") or "").strip().lower(): m for m in db.org_chart_members.find({"organization_id": org}) if m.get("email")}


def _name(m: dict | None, email: str) -> str:
    return (m or {}).get("full_name") or email.split("@")[0].replace(".", " ").title()


# ---------------------------------------------------------------- the numbers
def people(db, org: str, now: datetime | None = None) -> list[dict]:
    """Every employee with tasks in the last 30 days, with their counts. Owners and the bot's own tasks are left out."""
    now = now or datetime.utcnow()
    since = now - timedelta(days=WINDOW_DAYS)
    members = _members(db, org)
    owners = _owner_emails(db, org)
    mine: dict[str, list[dict]] = {}
    for t in db.tasks.find({"organization_id": org, "source": {"$ne": BOT_SOURCE}, "personal": {"$ne": True}}):
        created = as_naive_utc(t.get("created_at"))
        due = as_naive_utc(t.get("due_date"))
        status = str(t.get("status") or "").lower()
        if status in IGNORED:
            continue
        recent = bool(created and created >= since) or bool(due and since <= due <= now)
        late_open = bool(due and due < now and status not in DONE)
        if not (recent or late_open):
            continue
        for e in _assignees(t):
            if e in members and e not in owners:
                mine.setdefault(e, []).append(t)

    out = []
    for email, tasks in mine.items():
        done = overdue = blocked = stuck = 0
        oldest = 0
        for t in tasks:
            status = str(t.get("status") or "").lower()
            if status in DONE:
                done += 1
                continue
            due = as_naive_utc(t.get("due_date"))
            if due and due < now:
                overdue += 1
                oldest = max(oldest, (now - due).days)
            if status in BLOCKED:
                blocked += 1
            upd = as_naive_utc(t.get("updated_at")) or as_naive_utc(t.get("created_at"))
            if upd and upd < now - timedelta(days=STUCK_DAYS) and status not in BLOCKED:
                stuck += 1
        total = len(tasks)
        m = members[email]
        mgr = str(m.get("manager_email") or "").strip().lower() or None
        out.append({
            "email": email, "name": _name(m, email), "department": m.get("department") or "",
            "manager_email": mgr if mgr in members else None,
            "manager_name": _name(members.get(mgr), mgr) if mgr in members else None,
            "assigned": total, "done": done, "open": total - done, "overdue": overdue, "blocked": blocked,
            "stuck": stuck, "oldest_overdue_days": oldest, "completion": round(done / total, 2) if total else 0.0,
        })
    return out


def underperformers(db, org: str, now: datetime | None = None) -> list[dict]:
    """The (at most 3) people most behind: enough tasks to judge, low completion and something already late."""
    ppl = people(db, org, now)
    typical_open = median([p["open"] for p in ppl]) if ppl else 0
    flagged = []
    for p in ppl:
        p["team_median_open"] = typical_open
        if p["assigned"] >= MIN_TASKS and p["completion"] < 0.6 and p["overdue"] >= 1:
            p["score"] = p["overdue"] * 3 + p["blocked"] * 2 + p["stuck"] + round((1 - p["completion"]) * 10)
            flagged.append(p)
    flagged.sort(key=lambda p: (-p["score"], p["name"]))
    return flagged[:MAX_PEOPLE]


# ---------------------------------------------------------------- the reasons and the plan (rules, always available)
def _n(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def rca(p: dict) -> list[str]:
    out = []
    if p["overdue"]:
        out.append(f"{_n(p['overdue'], 'task')} overdue, the oldest {_n(p['oldest_overdue_days'], 'day')} late.")
    if p["done"] == 0:
        out.append(f"Nothing finished out of {p['assigned']} tasks in the last {WINDOW_DAYS} days.")
    else:
        out.append(f"Finished {p['done']} of {p['assigned']} tasks ({round(p['completion'] * 100)}%) in the last {WINDOW_DAYS} days.")
    if p["open"] >= 8 or (p["open"] >= 5 and p["open"] > 1.5 * (p.get("team_median_open") or 0)):
        out.append(f"Carrying {p['open']} open tasks, more than the team's usual {int(p.get('team_median_open') or 0)}. Could be overload.")
    if p["blocked"]:
        out.append(f"{_n(p['blocked'], 'task')} blocked. They may be waiting on someone, or the ask is unclear.")
    if p["stuck"]:
        out.append(f"{_n(p['stuck'], 'task')} with no update for {STUCK_DAYS}+ days. Could be unclear priorities or low engagement.")
    return out


def ideas(p: dict) -> list[str]:
    out = ["Have a 1:1 first: hear their side before judging, the numbers do not show reasons."]
    if p["open"] >= 5:
        out.append("Look at the workload: move or drop some tasks if it is too much.")
    if p["blocked"]:
        out.append("Remove the blockers: find who or what they are waiting for.")
    if p["stuck"]:
        out.append("Check the tasks are clear and the priorities agreed.")
    out.append("If skills are the gap, pair them with a teammate or arrange training.")
    return out


def pip(p: dict, today: datetime | None = None) -> dict:
    review = ((today or datetime.utcnow()) + timedelta(days=30)).date().isoformat()
    steps = [
        "Within 3 days: a 1:1 to share the numbers and hear their side.",
        "Agree a short list of at most 5 priorities, each with a clear due date.",
        f"Week 1: clear or re-plan the {_n(p['overdue'], 'overdue task')}.",
        "Weekly 15-minute check-in on progress and blockers.",
        f"Review on {review}: decide whether to continue, extend or close the plan.",
    ]
    return {"goal": f"Finish at least 70% of assigned tasks on time and clear all overdue work by {review}.", "steps": steps, "review_date": review}


def entry(p: dict) -> dict:
    """What the bot shows for one person."""
    return {**{k: p[k] for k in ("email", "name", "department", "manager_email", "manager_name", "assigned", "done", "open",
                                  "overdue", "blocked", "stuck", "oldest_overdue_days", "completion")},
            "rca": rca(p), "ideas": ideas(p), "pip": pip(p)}


async def ai_polish(items: list[dict]) -> str:
    """Let the AI re-word the reasons and add ideas from the same numbers. Returns "ai" if it changed anything, else "rules"."""
    from .ai_client import get_ai_response
    from .capture_analysis import llm_available

    if not items or not llm_available():
        return "rules"
    facts = [{k: i[k] for k in ("email", "assigned", "done", "overdue", "oldest_overdue_days", "blocked", "stuck", "open")} for i in items]
    prompt = (
        "You help a company owner understand why some employees are falling behind. Task numbers for the last 30 days:\n"
        + json.dumps(facts) + "\n\nFor each person write the 2 to 4 most likely root causes (RCA) and up to 3 practical ideas "
        "(besides a performance improvement plan). Use only these numbers; do not guess personal reasons, and keep each line "
        "under 120 characters. Be fair and constructive. Reply with only JSON like "
        '{"person@email": {"rca": ["..."], "ideas": ["..."]}}'
    )
    try:
        raw = await asyncio.wait_for(get_ai_response(
            prompt, system_prompt="You are a careful, fair HR-minded assistant. Output JSON only.", temperature=0.4, max_tokens=900),
            timeout=15)
    except Exception as e:
        logger.warning("team watch: AI unavailable, keeping the rule text (%s)", e)
        return "rules"
    match = re.search(r"\{.*\}", raw or "", re.S)
    try:
        data = json.loads(match.group(0)) if match else {}
    except ValueError:
        return "rules"
    changed = False
    for i in items:
        d = data.get(i["email"]) if isinstance(data, dict) else None
        if not isinstance(d, dict):
            continue
        for key in ("rca", "ideas"):
            lines = [re.sub(r"\s+", " ", str(x)).strip()[:160] for x in (d.get(key) or []) if isinstance(x, str) and x.strip()][:4]
            if lines:
                i[key] = lines
                changed = True
    return "ai" if changed else "rules"


# ---------------------------------------------------------------- the messages
def manager_message(item: dict, owner_name: str) -> tuple[str, str]:
    p = item["pip"]
    title = f"{item['name']} may need a performance improvement plan"
    body = (
        f"Hi {item['manager_name'] or 'there'}, {owner_name} asked me to flag that {item['name']} (your report) is falling behind.\n\n"
        f"Last {WINDOW_DAYS} days: {item['done']} of {item['assigned']} tasks finished, {item['overdue']} overdue.\n\n"
        "Likely causes:\n" + "\n".join(f"- {x}" for x in item["rca"]) + "\n\n"
        f"Suggested plan (PIP): {p['goal']}\n" + "\n".join(f"{n}. {s}" for n, s in enumerate(p["steps"], 1)) + "\n\n"
        "This is a suggestion from task data, not a decision. Please talk to them first."
    )
    return title, body


def employee_message(item: dict, owner_name: str) -> tuple[str, str]:
    p = item["pip"]
    title = "Let's talk about your tasks"
    body = (
        f"Hi {item['name']}, a quick heads-up from {owner_name}. Some of your tasks are running behind: "
        f"{item['done']} of {item['assigned']} finished in the last {WINDOW_DAYS} days and {item['overdue']} overdue.\n\n"
        "Things that may be getting in the way:\n" + "\n".join(f"- {x}" for x in item["rca"]) + "\n\n"
        "Suggested next steps:\n" + "\n".join(f"{n}. {s}" for n, s in enumerate(p["steps"][:4], 1)) + "\n\n"
        "If something is blocking you, please say so. We want to help."
    )
    return title, body


# ---------------------------------------------------------------- tasks with no goal (for "has your goal changed?")
def ungoaled(db, org: str, now: datetime | None = None, limit: int = 3) -> dict:
    """Open tasks created in the last week that belong to no goal, newest first."""
    now = now or datetime.utcnow()
    since = now - timedelta(days=GOAL_CHECK_DAYS)
    members = _members(db, org)
    rows = []
    for t in db.tasks.find({"organization_id": org, "goal_id": {"$in": [None, ""]}, "source": {"$ne": BOT_SOURCE}, "personal": {"$ne": True},
                            "status": {"$nin": list(DONE | IGNORED)}}):
        created = as_naive_utc(t.get("created_at"))
        if created and created >= since:
            rows.append((created, t))
    rows.sort(key=lambda r: r[0], reverse=True)
    items = []
    for _, t in rows[:limit]:
        who = _assignees(t)
        items.append({"title": str(t.get("title") or "Untitled task")[:80],
                      "who": _name(members.get(who[0]), who[0]) if who else "nobody yet", "id": str(t.get("_id", ""))})
    return {"count": len(rows), "items": items}


def goal_check_line(g: dict[str, Any]) -> str | None:
    if not g or not g.get("count"):
        return None
    shown = ", ".join(f"{i['title']} ({i['who']})" for i in g["items"])
    more = g["count"] - len(g["items"])
    return f"{_n(g['count'], 'new task')} {'has' if g['count'] == 1 else 'have'} no goal: {shown}{f' and {more} more' if more > 0 else ''}."
