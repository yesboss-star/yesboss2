"""Meeting time suggestions never include a time that has already started."""
from datetime import datetime
from zoneinfo import ZoneInfo

from app.api.assistant import _free_slots

IST = ZoneInfo("Asia/Kolkata")


def _day(h, m=0):
    return datetime(2026, 12, 4, h, m, tzinfo=IST)


def test_times_before_now_are_not_offered():
    slots = _free_slots((_day(9), _day(18)), 60, [], now=_day(14, 40))
    starts = [s["start"] for s in slots]
    assert starts[0] == "15:00"
    assert all(s >= "15:00" for s in starts)
    assert "17:00" in starts


def test_a_time_that_has_just_started_is_not_offered():
    starts = [s["start"] for s in _free_slots((_day(9), _day(18)), 60, [], now=_day(14, 31))]
    assert "14:30" not in starts and starts[0] == "15:00"


def test_without_a_clock_every_slot_is_offered():
    assert _free_slots((_day(9), _day(11)), 60, [])[0]["start"] == "09:00"


def test_busy_blocks_still_remove_slots():
    busy = [(_day(16), _day(17))]
    starts = [s["start"] for s in _free_slots((_day(15), _day(18)), 60, busy, now=_day(14))]
    assert "16:00" not in starts and "15:30" not in starts and "17:00" in starts
