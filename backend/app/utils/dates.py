"""Due-date normalisation shared by every writer of ``tasks.due_date`` / ``goals.due_date``.

Deadline jobs compare ``due_date`` as an ISO *string* against ``datetime.utcnow().isoformat()``,
so every writer must store the same shape. A calendar date with no time means "end of that
day": storing it as ``T00:00:00`` made tasks look overdue the moment their due day began.
"""
import re
from datetime import UTC, date, datetime, timedelta, timezone

_DMY = re.compile(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{4})$")
_DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Midnight with no real time of day (date pickers, Excel exports, "…T00:00:00.000Z").
_MIDNIGHT = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ]00:00:00(?:\.0+)?$")

END_OF_DAY = "T23:59:59"


def normalize_due_date(value):
    """Return ``YYYY-MM-DDTHH:MM:SS`` (naive) for a due date; falsy values pass through."""
    if not value:
        return value
    v = str(value).strip().replace("Z", "").replace("+00:00", "")
    m = _DMY.match(v)
    if m:  # bulk imports / Zoho: dd/mm/yyyy
        day, month, year = m.groups()
        v = f"{year}-{int(month):02d}-{int(day):02d}"
    m = _MIDNIGHT.match(v)
    if m:
        v = m.group(1)
    if _DATE_ONLY.match(v):
        v += END_OF_DAY
    return v


def google_due_change(current_due, google_due):
    """The new due date to store when someone moved a task's deadline in Google Tasks, else None.

    Google keeps a date only (midnight UTC), so only the calendar date is compared: a task due
    "2026-12-22T17:00:00" in YesBoss that Google shows as 2026-12-22 has not changed. A task with no
    due date in Google is left alone, since it may simply never have been pushed with one.
    """
    new_day = str(google_due or "").strip()[:10]
    if not _DATE_ONLY.match(new_day):
        return None
    if str(current_due or "").strip()[:10] == new_day:
        return None
    return normalize_due_date(new_day)


DEFAULT_DUE_WORKING_DAYS = 3


def today_local() -> date:
    """Today's date where the company works (India), so "by Friday" and the default deadline do not flip a day early."""
    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo("Asia/Kolkata")).date()
    except Exception:  # no timezone database on this machine
        return datetime.now(timezone(timedelta(hours=5, minutes=30))).date()


def add_working_days(start: date, days: int) -> date:
    """`days` working days after `start`, skipping Saturdays and Sundays."""
    day = start
    left = max(days, 0)
    while left > 0:
        day += timedelta(days=1)
        if day.weekday() < 5:
            left -= 1
    return day


def default_due_date(today: date | None = None, days: int = DEFAULT_DUE_WORKING_DAYS) -> str:
    """The deadline suggested when a task is assigned and nobody said one: 3 working days from today, as YYYY-MM-DD."""
    return add_working_days(today or today_local(), days).isoformat()


def stated_date(value, today: date | None = None) -> str | None:
    """A deadline a person (or the AI reading their words) gave, as YYYY-MM-DD, or None. A date in the past, or
    anything that is not a real calendar date, is not taken as a deadline."""
    text = str(value or "").strip()[:10]
    if not _DATE_ONLY.match(text):
        return None
    try:
        parsed = date.fromisoformat(text)
    except ValueError:
        return None
    return text if parsed >= (today or today_local()) else None


def parse_meeting_dt(raw, naive_tz=UTC) -> datetime | None:
    """Parse a stored meeting start/end into an aware UTC datetime.

    Meetings are stored as strings in several shapes: ISO (Google / assistant bookings,
    with or without an offset) and Zoho's compact ``20261031T100000+0530``. Values with
    no offset are interpreted in ``naive_tz``.
    """
    if isinstance(raw, datetime):
        dt = raw
    else:
        text = str(raw or "").strip()
        if not text:
            return None
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            dt = None
            for fmt in ("%Y%m%dT%H%M%S%z", "%Y%m%dT%H%M%S"):
                try:
                    dt = datetime.strptime(text, fmt)
                    break
                except ValueError:
                    continue
            if dt is None:
                return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=naive_tz)
    return dt.astimezone(UTC)
