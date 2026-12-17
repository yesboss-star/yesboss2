"""Reads the minutes of a meeting (a MOM): who has to do what, by when.

An uploaded MOM is not an ordinary business document. Its action items are a table with an owner and a date on every
row, and that is what a person wants turned into tasks: one task per row, for the owner named in that row. The general
document reader keeps five loose sentences and loses both, so a MOM is read here with plain rules, no AI, and the
result is stored with the document (``insights["mom"]``).

Two row shapes are understood:
  * ``1 | Fix the invite | Prince | 21 Dec``       (table cells joined with " | ", what the Word reader writes now)
  * ``1 Fix the invite Prince 21 Dec*``            (cells joined with spaces, what it used to write)
so a MOM that was uploaded before this reader existed still works.
"""
import re
from datetime import date, timedelta

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}

_NAME = r"[A-Z][A-Za-z.'’-]*"
_OWNERS = rf"{_NAME}(?:\s*(?:\+|&|,|/|\band\b)\s*{_NAME})*"
_DATE = r"\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\.?(?:,?\s+\d{4})?"
_DUE = rf"(?:[Ss]tart(?:s|ing)?\s+)?{_DATE}\*?|[Oo]ngoing\*?|TBD\*?|TBC\*?|ASAP"
_FLAT_ROW = re.compile(rf"^\s*(?P<n>\d{{1,2}})[.)]?\s+(?P<title>.+?)\s+(?P<owner>{_OWNERS})\s+(?P<due>{_DUE})\s*$")
_FLAT_ROW_NO_OWNER = re.compile(rf"^\s*(?P<n>\d{{1,2}})[.)]?\s+(?P<title>.+?)\s+(?P<due>{_DUE})\s*$")
_HEADER_ROW = re.compile(r"^\W*(?:#|no\.?|sr\.?)?\W*action(?:\s+items?)?\b.*\bowner\b", re.I)
_DATE_IN_TEXT = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})\b")

_H_DECISIONS = re.compile(r"^(?:key\s+)?decisions?(?:\s+made)?\s*:?\s*$", re.I)
_H_ACTIONS = re.compile(r"^action\s+items?\s*:?\s*$|^actions?\s*:?\s*$|^next\s+steps?\s*:?\s*$", re.I)
_H_OPEN = re.compile(r"^open\s+(?:points?|items?|questions?|issues?)\s*:?\s*$", re.I)
_H_OTHER = re.compile(r"^(?:attendees?|agenda|summary|notes|discussion|apologies|absent)\b.*:?\s*$", re.I)


def looks_like_mom(text: str) -> bool:
    """Cheap check before the real parse: an action-items table with owners and dates."""
    t = text or ""
    return bool(re.search(r"\baction\s+items?\b", t, re.I) and re.search(r"\b(?:owner|assignee|responsible)\b", t, re.I)
                and re.search(r"\b(?:due|deadline)\b", t, re.I))


def _month(word: str) -> int | None:
    return _MONTHS.get(word.strip(".").lower()[:3]) if len(word.strip(".")) >= 3 else None


def parse_due(raw: str, ref: date) -> dict | None:
    """What a Due cell says: a date, 'Start <date>', 'Ongoing', or nothing. None if it is none of these."""
    text = (raw or "").strip()
    tentative = text.endswith("*")
    text = text.rstrip("*").strip()
    low = text.lower()
    base = {"due": None, "start": False, "ongoing": False, "tentative": tentative, "text": text}
    if low in ("", "-", "—", "–", "tbd", "tbc", "asap", "n/a", "na"):
        return base
    if low.startswith(("ongoing", "continuous", "every", "weekly", "daily", "monthly")):
        return {**base, "ongoing": True}
    start = bool(re.match(r"start(?:s|ing)?\b", low))
    m = re.search(rf"({_DATE})", text)
    if not m:
        return None
    parts = re.match(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?(?:,?\s+(\d{4}))?", m.group(1))
    month = _month(parts.group(2)) if parts else None
    if not month:
        return None
    year = int(parts.group(3)) if parts.group(3) else ref.year
    try:
        when = date(year, month, int(parts.group(1)))
        if not parts.group(3) and when < ref - timedelta(days=60):
            when = date(year + 1, month, int(parts.group(1)))   # a MOM in December that says "10 Jan" means next January
    except ValueError:
        return None
    return {**base, "due": when.isoformat(), "start": start}


def split_owners(raw: str) -> list[str]:
    parts = re.split(r"\s*(?:\+|&|,|/|\band\b)\s*", raw or "")
    seen, out = set(), []
    for p in parts:
        name = p.strip().strip("*").strip()
        if name and name.lower() not in seen:
            seen.add(name.lower())
            out.append(name)
    return out


def _row(line: str, ref: date) -> dict | None:
    """One action-item row, or None if the line is not one."""
    if "|" in line:
        cells = [c.strip() for c in line.split("|")]
        while cells and not cells[0]:
            cells.pop(0)
        while cells and not cells[-1]:
            cells.pop()
        if len(cells) >= 4 and cells[0].rstrip(".)").isdigit():
            n, title, owner, due = cells[0].rstrip(".)"), cells[1], cells[2], cells[3]
        elif len(cells) == 3 and not cells[0].rstrip(".)").isdigit():
            n, title, owner, due = "", cells[0], cells[1], cells[2]
        else:
            return None
        if not title or re.fullmatch(r"action(?:\s+items?)?", title, re.I):
            return None
    else:
        m = _FLAT_ROW.match(line)
        if m:
            n, title, owner, due = m["n"], m["title"], m["owner"], m["due"]
        else:
            m = _FLAT_ROW_NO_OWNER.match(line)
            if not m:
                return None
            n, title, owner, due = m["n"], m["title"], "", m["due"]
    when = parse_due(due, ref)
    if when is None:
        return None
    return {"n": int(n) if str(n).isdigit() else 0, "title": re.sub(r"\s+", " ", title).strip(" -–—"),
            "owners": split_owners(owner), "due": when["due"], "due_text": when["text"],
            "start": when["start"], "ongoing": when["ongoing"], "tentative": when["tentative"]}


def _meeting_date(lines: list[str]) -> date | None:
    for line in lines[:12]:
        m = _DATE_IN_TEXT.search(line)
        if m and _month(m.group(2)):
            try:
                return date(int(m.group(3)), _month(m.group(2)), int(m.group(1)))
            except ValueError:
                continue
    return None


def parse_mom(text: str, today: date | None = None) -> dict | None:
    """{title, date, attendees, decisions, open_points, action_items[]} or None when this is not a MOM with a table."""
    if not looks_like_mom(text):
        return None
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in (text or "").splitlines()]
    lines = [ln for ln in lines if ln]
    held = _meeting_date(lines)
    ref = held or today or date.today()

    items, seen = [], set()
    for ln in lines:
        if _HEADER_ROW.match(ln):
            continue
        row = _row(ln, ref)
        if row and row["title"].lower() not in seen:
            seen.add(row["title"].lower())
            items.append(row)
    if not items:
        return None
    for i, it in enumerate(items, 1):
        it["n"] = it["n"] or i

    decisions, open_points, section = [], [], ""
    for ln in lines:
        if _H_DECISIONS.match(ln):
            section = "d"
        elif _H_OPEN.match(ln):
            section = "o"
        elif _H_ACTIONS.match(ln) or _H_OTHER.match(ln) or _row(ln, ref) or _HEADER_ROW.match(ln) or ln in ("#", "Action", "Owner", "Due"):
            section = ""
        elif section == "d" and len(decisions) < 20:
            decisions.append(ln)
        elif section == "o" and len(open_points) < 20:
            open_points.append(ln)

    attendees: list[str] = []
    for ln in lines[:15]:
        m = re.match(r"attendees?\s*:\s*(.+)", ln, re.I)
        if m:
            attendees = split_owners(m.group(1))
            break
    title = next((re.sub(r"^MOM\s*:?\s*", "", ln, flags=re.I).strip() or ln for ln in lines[:4] if re.match(r"MOM\b", ln, re.I)), "")
    return {"title": title or "Meeting minutes", "date": held.isoformat() if held else None, "attendees": attendees,
            "decisions": decisions, "open_points": open_points, "action_items": items}


def _when_text(it: dict) -> str:
    if it.get("ongoing"):
        return "ongoing"
    if it.get("due"):
        said = re.sub(r"^start(?:s|ing)?\s+", "", it.get("due_text") or it["due"], flags=re.I)
        return ("starts " if it.get("start") else "due ") + said
    return "no date"


def item_line(it: dict) -> str:
    owners = " + ".join(it.get("owners") or []) or "no owner named"
    return f"{it['n']}. {it['title']} (owner: {owners}; {_when_text(it)})"


def prompt_block(mom: dict, filename: str = "") -> str:
    """The whole list for the assistant's prompt, so it never has to guess or shorten it."""
    head = f"MOM \"{mom.get('title') or filename}\"" + (f" held {mom['date']}" if mom.get("date") else "")
    return head + f" has {len(mom['action_items'])} action items:\n" + "\n".join(item_line(i) for i in mom["action_items"])


def merge_into_insights(insights: dict, mom: dict) -> dict:
    """The general reader's result with the MOM's real action items, decisions and open points on top."""
    out = dict(insights or {})
    out["mom"] = mom
    out["action_items"] = [item_line(i) for i in mom["action_items"]]
    if mom.get("decisions"):
        out["decisions"] = mom["decisions"][:10]
    return out


def cards(mom: dict, label: str = "") -> list[dict]:
    """One card per action item, in the shape the Let's Talk checklist and ``/assistant/bulk-create-tasks`` use."""
    held = f" of {mom['date']}" if mom.get("date") else ""
    out = []
    for it in mom["action_items"]:
        note = [f"From the MOM{held}" + (f" ({label})" if label else "") + f", action item {it['n']}."]
        if it.get("start") and it.get("due"):
            note.append("Starts " + re.sub(r"^start(?:s|ing)?\s+", "", it.get("due_text") or it["due"], flags=re.I) + ".")
        if it.get("ongoing"):
            note.append("Ongoing, so it has no due date.")
        if it.get("tentative"):
            note.append("The date is marked with * in the MOM.")
        out.append({"title": it["title"], "description": " ".join(note), "priority": "medium",
                    "assignee_name": ", ".join(it.get("owners") or []) or None, "assignee_email": None,
                    "owner_names": list(it.get("owners") or []),
                    "due_date": it.get("due"), "no_due": not it.get("due"), "from_mom": True, "mom_n": it["n"]})
    return out
