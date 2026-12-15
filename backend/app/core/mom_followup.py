"""Asking for the minutes of a meeting (MoM) after it ends, and knowing when they have been given.

One person is asked, not everyone in the room: the person who booked the meeting (the company owner if nobody is
recorded). The first ask goes out a few minutes after the meeting ends, but only in working hours (09:00 to 19:00
India time, Monday to Friday); a meeting that ends in the evening or on a weekend is asked about at 09:30 on the next
working day. If the minutes still are not in by the next working morning there is one follow-up, then nothing more.

Minutes count as uploaded when tasks are made from notes titled like the meeting (``mark_mom_uploaded``) or when a
person says so on the meeting (``set_status``). A meeting can also be marked "no minutes needed". Calendar blocks
with nobody else invited, and meetings shorter than ten minutes, are never asked about.

``decide`` holds every timing rule and touches no database, so the rules can be tested without one.
"""
import logging
import re
from datetime import UTC, datetime, time, timedelta
from typing import Any

from bson import ObjectId

from ..utils.dates import parse_meeting_dt

logger = logging.getLogger("yesboss.mom_followup")

IST_OFFSET = timedelta(hours=5, minutes=30)   # the company works in India
WORK_OPEN = time(9, 0)
WORK_CLOSE = time(19, 0)
SEND_AT = time(9, 30)                         # when a deferred message goes out
FIRST_DELAY = timedelta(minutes=5)            # after the meeting ends
FIRST_WINDOW = timedelta(hours=24)            # a first ask later than this after it was due is no longer useful
FOLLOWUP_AFTER = timedelta(hours=20)          # after the first ask, so it lands on the next working morning
FOLLOWUP_WINDOW = timedelta(days=4)
MIN_MINUTES = 10                              # shorter than this is not a meeting that needs minutes
MATCH_DAYS = 14                               # an upload is matched to a meeting that began at most this long ago
DIGEST_AFTER = timedelta(hours=3)             # the owner's morning list shows meetings that ended at least this long ago
DIGEST_DAYS = 7
CANCELLED = ("cancelled", "canceled")

STATUSES = ("uploaded", "not_needed", "pending")


def naive_utc(raw: Any) -> datetime | None:
    """A stored meeting time (or a datetime) as naive UTC; None if it cannot be read."""
    dt = parse_meeting_dt(raw)
    return dt.astimezone(UTC).replace(tzinfo=None) if dt else None


def in_working_hours(utc: datetime) -> bool:
    ist = utc + IST_OFFSET
    return ist.weekday() < 5 and WORK_OPEN <= ist.time() < WORK_CLOSE


def next_working_slot(utc: datetime) -> datetime:
    """`utc` itself when it falls in working hours, else 09:30 India time on the next working morning."""
    if in_working_hours(utc):
        return utc
    ist = utc + IST_OFFSET
    day = ist.date()
    if ist.time() >= WORK_OPEN:        # after closing time, or on a weekend: the next day
        day += timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return datetime.combine(day, SEND_AT) - IST_OFFSET


def reminder_due_at(end: datetime) -> datetime:
    return next_working_slot(end + FIRST_DELAY)


def followup_due_at(first_sent: datetime) -> datetime:
    return next_working_slot(first_sent + FOLLOWUP_AFTER)


def needs_minutes(meeting: dict[str, Any]) -> bool:
    """False for a meeting nobody needs minutes of: marked so, a calendar block with nobody else, or a very short one."""
    if meeting.get("mom_not_needed"):
        return False
    me = str(meeting.get("created_by") or "").strip().lower()
    others = [a for a in (meeting.get("attendees") or []) if a and str(a).strip().lower() != me]
    if not others:
        return False
    start, end = naive_utc(meeting.get("start_dt")), naive_utc(meeting.get("end_dt"))
    if start and end and timedelta(0) < end - start < timedelta(minutes=MIN_MINUTES):
        return False
    return True


def decide(meeting: dict[str, Any], now: datetime) -> str:
    """What to do about a meeting right now: "remind", "follow_up", "retire" (stop looking at it) or "wait"."""
    end = naive_utc(meeting.get("end_dt"))
    if end is None:
        return "retire"
    if end > now:
        return "wait"
    if not needs_minutes(meeting):
        return "retire"
    if not meeting.get("mom_reminder_sent"):
        due = reminder_due_at(end)
        if now < due:
            return "wait"
        return "retire" if now > due + FIRST_WINDOW else "remind"
    first = naive_utc(meeting.get("mom_reminder_at"))
    if first is None:
        return "retire"                 # asked by the older version, which had no follow-up
    if now < followup_due_at(first):
        return "wait"
    return "retire" if now > first + FOLLOWUP_WINDOW else "follow_up"


def when_text(end: datetime) -> str:
    return (end + IST_OFFSET).strftime("%a %d %b, %I:%M %p").replace(" 0", " ")


def organiser_of(db: Any, meeting: dict[str, Any]) -> str | None:
    """Who is asked: whoever booked it, else the company owner."""
    who = str(meeting.get("created_by") or "").strip()
    if who:
        return who
    org_id = meeting.get("organization_id")
    try:
        org = db.organizations.find_one({"_id": ObjectId(str(org_id))}, {"owner_id": 1}) if org_id else None
    except Exception:
        org = None
    return (org or {}).get("owner_id") or None


def _key(title: Any) -> str:
    return re.sub(r"\s+", " ", str(title or "").strip().lower())


def _same_title(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    short, long = sorted((a, b), key=len)
    return len(short) >= 6 and short in long      # "weekly sync" and "weekly sync meeting"


def mark_mom_uploaded(db: Any, org_id: str, title: Any = "", event_id: Any = None, by: Any = None,
                      now: datetime | None = None) -> bool:
    """Minutes were given for a meeting called `title` (or tied to calendar event `event_id`): mark the most recent
    booked meeting of that name that has started. Only one, so a weekly series is not all marked by one upload.

    Notes are often saved under some other title. If nothing matches by name and `by` (the person's id and email) is
    given, the one meeting that person booked in the last day and has no minutes yet is taken, but only when it is
    the only one: guessing between two would clear the wrong meeting."""
    key = _key(title)
    event_id = str(event_id or "").strip()
    people = {str(p).strip().lower() for p in (by or []) if p}
    if not org_id or not (key or event_id or people):
        return False
    now = now or datetime.utcnow()
    best, best_start = None, None
    recent: list[dict[str, Any]] = []
    for mt in db.meetings.find({
        "organization_id": org_id,
        "end_dt": {"$exists": True, "$ne": None},
        "mom_uploaded": {"$ne": True},
        "status": {"$nin": list(CANCELLED)},
    }):
        begin = naive_utc(mt.get("start_dt")) or naive_utc(mt.get("end_dt"))
        if begin is None or begin > now or now - begin > timedelta(days=MATCH_DAYS):
            continue
        ids = {str(mt.get("zoho_event_id") or ""), str(mt.get("google_event_id") or "")} - {""}
        if (event_id and event_id in ids) or _same_title(key, _key(mt.get("title"))):
            if best is None or begin > best_start:
                best, best_start = mt, begin
        elif people and now - begin <= timedelta(days=1) and str(mt.get("created_by") or "").strip().lower() in people \
                and not mt.get("mom_not_needed"):
            recent.append(mt)
    if best is None and len(recent) == 1:
        best = recent[0]
    if best is None:
        return False
    db.meetings.update_one({"_id": best["_id"]}, {"$set": {"mom_uploaded": True, "mom_uploaded_at": now, "updated_at": now}})
    return True


def set_status(db: Any, meeting_id: Any, org_id: str, status: str, now: datetime | None = None) -> bool:
    """A person says what became of the minutes: "uploaded", "not_needed" or "pending" (undo)."""
    if status not in STATUSES:
        raise ValueError(status)
    now = now or datetime.utcnow()
    sets: dict[str, Any] = {"updated_at": now}
    if status == "uploaded":
        sets.update(mom_uploaded=True, mom_uploaded_at=now, mom_not_needed=False)
    elif status == "not_needed":
        sets.update(mom_not_needed=True)
    else:
        sets.update(mom_uploaded=False, mom_not_needed=False)
    res = db.meetings.update_one({"_id": meeting_id, "organization_id": org_id}, {"$set": sets})
    return bool(res.matched_count)


def mom_state(meeting: dict[str, Any]) -> str | None:
    """For the meeting list: "uploaded", "not_needed" or "missing" for a booked meeting that has ended; None otherwise."""
    if not meeting.get("end_dt") or str(meeting.get("status") or "").lower() in CANCELLED:
        return None
    if meeting.get("mom_uploaded"):
        return "uploaded"
    if meeting.get("mom_not_needed"):
        return "not_needed"
    end = naive_utc(meeting.get("end_dt"))
    return "missing" if end and end <= datetime.utcnow() and needs_minutes(meeting) else None


def meetings_without_minutes(db: Any, org_id: str, now: datetime | None = None) -> list[dict[str, Any]]:
    """Meetings of the last week that ended a while ago and still have no minutes (for the owner's morning digest)."""
    now = now or datetime.utcnow()
    rows = []
    for mt in db.meetings.find({
        "organization_id": org_id,
        "end_dt": {"$exists": True, "$ne": None},
        "mom_uploaded": {"$ne": True},
        "mom_not_needed": {"$ne": True},
        "status": {"$nin": list(CANCELLED)},
    }):
        end = naive_utc(mt.get("end_dt"))
        if end is None or end > now - DIGEST_AFTER or now - end > timedelta(days=DIGEST_DAYS) or not needs_minutes(mt):
            continue
        rows.append({"title": mt.get("title") or "Untitled meeting", "ended": end})
    rows.sort(key=lambda r: r["ended"], reverse=True)
    return rows
