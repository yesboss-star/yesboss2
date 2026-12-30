"""Roger finds tasks that belong together: related tasks with no goal become one new goal, and a task that fits an
existing goal can be merged into it. Only suggestions: nothing changes until the owner taps yes.

Two ways to find them, both from the same data:
  * the AI reads short lists of open tasks (no goal) and active goals and proposes groups and merges (``ai_find``);
  * plain word-overlap rules (``rule_find``) do the same job when the AI is down or finds nothing.
Whatever comes out is checked against the real task and goal ids, so a made-up id can never reach the owner.
"""
import asyncio
import json
import logging
import re
from collections import Counter
from datetime import datetime, timedelta

from .identity import email_list
from .owner_alerts import as_naive_utc

logger = logging.getLogger("yesboss.goal_links")

BOT_SOURCES = {"daily_checkin"}              # the owner's own list from the check-in is never grouped
LOOKBACK_DAYS = 60
MAX_TASKS = 80                               # the AI sees at most this many newest tasks and goals
MAX_GOALS = 40
MAX_GROUP = 8
MAX_SHOWN = 3                                # suggestions per day, so the bot does not nag
FINISHED = {"completed", "approved", "done", "pending_review", "archived", "cancelled", "canceled", "deleted"}
STOP = set("""this that with from have will your their about into over under after before then than them they were been being
more most some such only also just like make made need needs needed please task tasks work todo update follow call send prepare
review check weekly daily monthly report meeting item items new old get got take done doing""".split())


def _tokens(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-zA-Z][a-zA-Z0-9]{3,}", (text or "").lower()):
        if w in STOP:
            continue
        out.add(w[:-1] if w.endswith("s") and len(w) > 4 else w)
    return out


def _who(members: dict, task: dict) -> str:
    for e in email_list(task.get("assignee_email")) or email_list(task.get("assignee_id")):
        m = members.get(e)
        return (m or {}).get("full_name") or e.split("@")[0].replace(".", " ").title()
    return "nobody yet"


def free_tasks(db, org: str, now: datetime | None = None) -> list[dict]:
    """Open tasks that belong to no goal, newest first."""
    since = (now or datetime.utcnow()) - timedelta(days=LOOKBACK_DAYS)
    rows = []
    for t in db.tasks.find({"organization_id": org, "goal_id": {"$in": [None, ""]}, "personal": {"$ne": True}}):
        if str(t.get("status") or "").lower() in FINISHED or t.get("source") in BOT_SOURCES:
            continue
        created = as_naive_utc(t.get("created_at"))
        if created and created >= since:
            rows.append((created, t))
    rows.sort(key=lambda r: r[0], reverse=True)
    return [t for _, t in rows[:MAX_TASKS]]


def active_goals(db, org: str) -> list[dict]:
    rows = [g for g in db.goals.find({"organization_id": org, "personal": {"$ne": True}})
            if str(g.get("status") or "").lower() not in {"completed", "archived", "cancelled", "canceled"} and g.get("source") not in BOT_SOURCES]
    rows.sort(key=lambda g: as_naive_utc(g.get("created_at")) or datetime.min, reverse=True)
    return rows[:MAX_GOALS]


def possible(db, org: str) -> bool:
    """Cheap check for the script: is there anything worth looking at?"""
    n = len(free_tasks(db, org))
    return n >= 2 or (n == 1 and bool(active_goals(db, org)))


# ---------------------------------------------------------------- rules (always available)
def rule_find(tasks: list[dict], goals: list[dict]) -> dict:
    tt = {str(t["_id"]): _tokens(f"{t.get('title', '')} {t.get('description', '')}") for t in tasks}
    gtitle = {str(g["_id"]): _tokens(g.get("title", "")) for g in goals}

    def related(a: set, b: set) -> set:
        """Words a task and a goal title share: two or more, or one long word when the goal title is just one or two words."""
        common = a & b
        if len(common) >= 2 or (len(b) <= 2 and any(len(w) >= 6 for w in common)):
            return common
        return set()

    merges, used = [], set()
    for tid, toks in tt.items():
        best = max(((len(related(toks, gtitle[gid]) ), gid) for gid in gtitle), default=(0, None))
        if best[0]:
            common = related(toks, gtitle[best[1]])
            merges.append({"task_id": tid, "goal_id": best[1], "reason": f"Shares {', '.join(sorted(common)[:3])} with the goal."})
            used.add(tid)
    ids = [i for i in tt if i not in used]
    parent = {i: i for i in ids}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            if len(tt[a] & tt[b]) >= 2:                      # grouping needs two shared words: one word chains unrelated tasks
                parent[find(a)] = find(b)
    comps: dict[str, list[str]] = {}
    for i in ids:
        comps.setdefault(find(i), []).append(i)
    groups = []
    for members in comps.values():
        if 2 <= len(members) <= MAX_GROUP:
            counts = Counter(w for m in members for w in tt[m])
            first = str(next(t for t in tasks if str(t["_id"]) == members[0]).get("title") or "").lower()
            shared = sorted([w for w, c in counts.most_common() if c >= 2][:3], key=lambda w: (first.find(w[:4]) < 0, first.find(w[:4])))
            groups.append({"title": " ".join(w.title() for w in shared) or "Related tasks", "task_ids": members,
                           "reason": f"Same topic: {', '.join(shared)}." if shared else "Similar wording."})
    return {"groups": groups, "merges": merges}


# ---------------------------------------------------------------- AI
async def ai_find(tasks: list[dict], goals: list[dict], members: dict) -> dict | None:
    """Ask the AI for groups and merges. None if it is unavailable or answered nonsense."""
    from .ai_client import get_ai_response
    from .capture_analysis import llm_available

    if not llm_available() or (len(tasks) < 2 and not (tasks and goals)):
        return None
    tmap = {f"t{i + 1}": str(t["_id"]) for i, t in enumerate(tasks)}
    gmap = {f"g{i + 1}": str(g["_id"]) for i, g in enumerate(goals)}
    tlist = [{"id": k, "title": re.sub(r"\s+", " ", str(t.get("title") or ""))[:100], "who": _who(members, t)}
             for (k, _), t in zip(tmap.items(), tasks)]
    glist = [{"id": k, "title": re.sub(r"\s+", " ", str(g.get("title") or ""))[:100],
              "about": re.sub(r"\s+", " ", str(g.get("description") or ""))[:100]} for (k, _), g in zip(gmap.items(), goals)]
    prompt = (
        "You help a company owner keep work organised. Below are open TASKS that belong to no goal and the company's active GOALS.\n"
        f"TASKS: {json.dumps(tlist)}\nGOALS: {json.dumps(glist)}\n\n"
        "1) If a task clearly belongs under an existing goal, propose a merge.\n"
        "2) Otherwise, if 2 to 8 tasks are clearly about the same piece of work, propose grouping them into one new goal with a short title (max 6 words).\n"
        "Only suggest when the link is clear. Each task appears in at most one suggestion. Give a one-line reason of at most 100 characters. "
        'Reply with only JSON: {"merges":[{"task":"t1","goal":"g2","reason":"..."}],"groups":[{"title":"...","tasks":["t3","t4"],"reason":"..."}]}'
    )
    try:
        raw = await asyncio.wait_for(get_ai_response(
            prompt, system_prompt="You are a careful operations assistant. Output JSON only.", temperature=0.2, max_tokens=900), timeout=15)
    except Exception as e:
        logger.warning("goal links: AI unavailable (%s)", e)
        return None
    match = re.search(r"\{.*\}", raw or "", re.S)
    try:
        data = json.loads(match.group(0)) if match else None
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    merges, groups, used = [], [], set()
    for m in data.get("merges") or []:
        if isinstance(m, dict) and tmap.get(m.get("task")) and gmap.get(m.get("goal")) and tmap[m["task"]] not in used:
            used.add(tmap[m["task"]])
            merges.append({"task_id": tmap[m["task"]], "goal_id": gmap[m["goal"]], "reason": re.sub(r"\s+", " ", str(m.get("reason") or ""))[:120]})
    for g in data.get("groups") or []:
        if not isinstance(g, dict):
            continue
        ids = []
        for k in g.get("tasks") or []:
            real = tmap.get(k) if isinstance(k, str) else None
            if real and real not in used and real not in ids:
                ids.append(real)
        title = re.sub(r"\s+", " ", str(g.get("title") or "")).strip()[:80]
        if 2 <= len(ids) <= MAX_GROUP and title:
            used.update(ids)
            groups.append({"title": title, "task_ids": ids, "reason": re.sub(r"\s+", " ", str(g.get("reason") or ""))[:120]})
    return {"groups": groups, "merges": merges}


# ---------------------------------------------------------------- the suggestions the owner sees
def _key(kind: str, task_ids: list[str], goal_id: str = "") -> str:
    return f"m:{task_ids[0]}:{goal_id}" if kind == "merge" else "g:" + "|".join(sorted(task_ids))


def build(found: dict, tasks: list[dict], goals: list[dict], members: dict, dismissed: set[str]) -> list[dict]:
    """Turn raw finds into at most MAX_SHOWN suggestions with names the owner can read; skip what was said no to."""
    tmap = {str(t["_id"]): t for t in tasks}
    gmap = {str(g["_id"]): g for g in goals}
    out = []
    for g in found.get("groups", []):
        ids = [i for i in g["task_ids"] if i in tmap]
        if len(ids) >= 2 and _key("group", ids) not in dismissed:
            out.append({"kind": "group", "key": _key("group", ids), "title": g["title"], "goal_id": None, "goal_title": None,
                        "task_ids": ids, "reason": g.get("reason", ""), "tasks": [{"id": i, "title": str(tmap[i].get("title") or "Untitled")[:80], "who": _who(members, tmap[i])} for i in ids]})
    for m in found.get("merges", []):
        if m["task_id"] in tmap and m["goal_id"] in gmap and _key("merge", [m["task_id"]], m["goal_id"]) not in dismissed:
            t = tmap[m["task_id"]]
            out.append({"kind": "merge", "key": _key("merge", [m["task_id"]], m["goal_id"]), "title": str(gmap[m["goal_id"]].get("title") or "")[:80],
                        "goal_id": m["goal_id"], "goal_title": str(gmap[m["goal_id"]].get("title") or "")[:80], "task_ids": [m["task_id"]],
                        "reason": m.get("reason", ""), "tasks": [{"id": m["task_id"], "title": str(t.get("title") or "Untitled")[:80], "who": _who(members, t)}]})
    out.sort(key=lambda s: (-len(s["task_ids"]), s["kind"] != "group"))
    out = out[:MAX_SHOWN]
    for n, s in enumerate(out, 1):
        s["id"] = f"s{n}"
        s["state"] = "open"
    return out
