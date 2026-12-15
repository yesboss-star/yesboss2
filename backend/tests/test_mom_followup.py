"""Asking for a meeting's minutes: who is asked, when, how often, and when it stops (offline, in-memory DB)."""
import asyncio
from datetime import datetime, timedelta

import app.core.notification_service as ns
import app.core.scheduler as sched
from app.core import mom_followup as mf
from app.core.owner_alerts import send_owner_digests

# Tuesday 15 Dec 2026. 06:00 UTC is 11:30 in India: working hours.
TUE_NOON = datetime(2026, 12, 15, 6, 0)


def iso(dt):
    return dt.replace(microsecond=0).isoformat()


async def settle():
    await asyncio.sleep(0.3)


def add_meeting(o, end, minutes=60, **extra):
    doc = {"title": "Product sync", "organization_id": o.org, "attendees": [o.mgr], "created_by": o.emp,
           "status": "booked", "start_dt": iso(end - timedelta(minutes=minutes)), "end_dt": iso(end), "mom_uploaded": False}
    doc.update(extra)
    return o.db.meetings.insert_one(doc).inserted_id


def sent(o, **q):
    return list(o.db.notifications.find({"type": "mom_reminder", **q}))


# ------------------------------------------------------------------ the timing rules
def test_inside_working_hours_the_slot_is_now():
    assert mf.next_working_slot(TUE_NOON) == TUE_NOON


def test_evening_waits_for_the_next_morning():
    evening = datetime(2026, 12, 15, 14, 30)                 # 20:00 India
    assert mf.next_working_slot(evening) == datetime(2026, 12, 16, 4, 0)      # Wed 09:30 India


def test_before_opening_waits_for_half_past_nine_the_same_day():
    early = datetime(2026, 12, 16, 1, 0)                     # Wed 06:30 India
    assert mf.next_working_slot(early) == datetime(2026, 12, 16, 4, 0)


def test_friday_evening_and_weekends_wait_for_monday():
    friday_night = datetime(2026, 12, 18, 14, 30)            # Fri 20:00 India
    monday = datetime(2026, 12, 21, 4, 0)
    assert mf.next_working_slot(friday_night) == monday
    assert mf.next_working_slot(datetime(2026, 12, 19, 6, 0)) == monday     # Saturday midday
    assert mf.next_working_slot(datetime(2026, 12, 20, 6, 0)) == monday     # Sunday midday


def test_decide_walks_through_remind_follow_up_and_stop():
    end = TUE_NOON - timedelta(minutes=10)
    mt = {"end_dt": iso(end), "start_dt": iso(end - timedelta(hours=1)), "attendees": ["a@x.com"], "created_by": "b@x.com"}
    assert mf.decide(mt, TUE_NOON) == "remind"
    assert mf.decide({**mt, "end_dt": iso(TUE_NOON + timedelta(hours=1))}, TUE_NOON) == "wait"
    mt.update(mom_reminder_sent=True, mom_reminder_at=TUE_NOON)
    assert mf.decide(mt, TUE_NOON + timedelta(hours=2)) == "wait"
    assert mf.decide(mt, TUE_NOON + timedelta(hours=23)) == "follow_up"       # Wed 11:30 India
    assert mf.decide(mt, TUE_NOON + timedelta(days=6)) == "retire"


def test_a_reminder_from_the_older_version_gets_no_follow_up():
    end = TUE_NOON - timedelta(days=2)
    mt = {"end_dt": iso(end), "attendees": ["a@x.com"], "created_by": "b@x.com", "mom_reminder_sent": True}
    assert mf.decide(mt, TUE_NOON) == "retire"


def test_meetings_that_need_no_minutes():
    base = {"end_dt": "2026-12-15T05:00:00", "start_dt": "2026-12-15T04:00:00", "attendees": ["a@x.com"], "created_by": "b@x.com"}
    assert mf.needs_minutes(base)
    assert not mf.needs_minutes({**base, "attendees": []})                          # a calendar block
    assert not mf.needs_minutes({**base, "attendees": ["B@x.com"]})                 # only the organiser
    assert not mf.needs_minutes({**base, "start_dt": "2026-12-15T04:55:00"})        # five minutes
    assert not mf.needs_minutes({**base, "mom_not_needed": True})


# ------------------------------------------------------------------ who is asked, and how often
async def test_only_the_person_who_booked_it_is_asked(offline_db):
    o = offline_db
    add_meeting(o, TUE_NOON - timedelta(minutes=10), attendees=[o.mgr, "third@test.local"])
    await sched.check_mom_reminders(o.db, TUE_NOON)
    await settle()
    rows = sent(o)
    assert len(rows) == 1
    assert rows[0]["user_id"] == ns.resolve_uid(o.emp)
    assert "Product sync" in rows[0]["title"]


async def test_with_nobody_recorded_the_owner_is_asked(offline_db):
    o = offline_db
    add_meeting(o, TUE_NOON - timedelta(minutes=10), created_by=None)
    await sched.check_mom_reminders(o.db, TUE_NOON)
    await settle()
    rows = sent(o)
    assert len(rows) == 1 and rows[0]["user_id"] == o.owner_uid


async def test_a_meeting_that_ends_in_the_evening_is_asked_about_next_morning(offline_db):
    o = offline_db
    end = datetime(2026, 12, 15, 14, 0)                       # 19:30 India
    mid = add_meeting(o, end)
    await sched.check_mom_reminders(o.db, end + timedelta(minutes=10))
    await settle()
    assert not sent(o) and not o.db.meetings.find_one({"_id": mid}).get("mom_reminder_sent")
    await sched.check_mom_reminders(o.db, datetime(2026, 12, 16, 4, 5))     # Wed 09:35 India
    await settle()
    assert len(sent(o)) == 1


async def test_one_follow_up_and_then_nothing_more(offline_db):
    o = offline_db
    add_meeting(o, TUE_NOON - timedelta(minutes=10))
    await sched.check_mom_reminders(o.db, TUE_NOON)
    await settle()
    assert len(sent(o)) == 1
    await sched.check_mom_reminders(o.db, TUE_NOON + timedelta(hours=5))      # same afternoon: too soon
    await settle()
    assert len(sent(o)) == 1
    morning = TUE_NOON + timedelta(hours=23)                                  # Wed 11:30 India
    await sched.check_mom_reminders(o.db, morning)
    await sched.check_mom_reminders(o.db, morning + timedelta(minutes=30))
    await settle()
    rows = sent(o)
    assert len(rows) == 2 and any("Still no minutes" in r["title"] for r in rows)
    await sched.check_mom_reminders(o.db, TUE_NOON + timedelta(days=2))
    await settle()
    assert len(sent(o)) == 2


async def test_nothing_is_sent_for_a_meeting_that_needs_no_minutes(offline_db):
    o = offline_db
    end = TUE_NOON - timedelta(minutes=10)
    add_meeting(o, end, attendees=[])                         # a block with nobody invited
    add_meeting(o, end, minutes=5, title="Quick word")
    add_meeting(o, end, mom_not_needed=True, title="Social")
    await sched.check_mom_reminders(o.db, TUE_NOON)
    await settle()
    assert not sent(o)


# ------------------------------------------------------------------ knowing the minutes were given
async def test_uploading_the_minutes_stops_the_reminders(offline_db):
    o = offline_db
    mid = add_meeting(o, TUE_NOON - timedelta(minutes=10))
    assert mf.mark_mom_uploaded(o.db, o.org, "product SYNC", now=TUE_NOON)
    assert o.db.meetings.find_one({"_id": mid})["mom_uploaded"] is True
    await sched.check_mom_reminders(o.db, TUE_NOON)
    await settle()
    assert not sent(o)


def test_a_longer_or_shorter_title_still_matches_but_another_meeting_does_not(offline_db):
    o = offline_db
    add_meeting(o, TUE_NOON - timedelta(hours=1), title="Weekly sales sync")
    assert not mf.mark_mom_uploaded(o.db, o.org, "Board prep", now=TUE_NOON)
    assert mf.mark_mom_uploaded(o.db, o.org, "Weekly sales sync meeting", now=TUE_NOON)


def test_one_upload_clears_only_the_latest_of_a_weekly_series(offline_db):
    o = offline_db
    old = add_meeting(o, TUE_NOON - timedelta(days=7), title="Standup")
    new = add_meeting(o, TUE_NOON - timedelta(hours=2), title="Standup")
    assert mf.mark_mom_uploaded(o.db, o.org, "Standup", now=TUE_NOON)
    assert o.db.meetings.find_one({"_id": new})["mom_uploaded"] is True
    assert o.db.meetings.find_one({"_id": old})["mom_uploaded"] is False


def test_notes_with_another_title_clear_the_only_meeting_that_person_booked_today(offline_db):
    o = offline_db
    mid = add_meeting(o, TUE_NOON - timedelta(hours=1))
    assert mf.mark_mom_uploaded(o.db, o.org, "Notes 15 Dec", by=["someone-else"], now=TUE_NOON) is False
    assert mf.mark_mom_uploaded(o.db, o.org, "Notes 15 Dec", by=[o.emp.upper()], now=TUE_NOON) is True
    assert o.db.meetings.find_one({"_id": mid})["mom_uploaded"] is True


def test_with_two_candidates_it_does_not_guess(offline_db):
    o = offline_db
    add_meeting(o, TUE_NOON - timedelta(hours=1), title="Alpha review")
    add_meeting(o, TUE_NOON - timedelta(hours=3), title="Beta review")
    assert mf.mark_mom_uploaded(o.db, o.org, "Notes 15 Dec", by=[o.emp], now=TUE_NOON) is False
    assert o.db.meetings.count_documents({"mom_uploaded": True}) == 0


def test_a_person_can_mark_minutes_not_needed_and_undo_it(offline_db):
    o = offline_db
    mid = add_meeting(o, TUE_NOON - timedelta(hours=1))
    assert mf.set_status(o.db, mid, o.org, "not_needed")
    assert mf.mom_state(o.db.meetings.find_one({"_id": mid})) == "not_needed"
    assert mf.set_status(o.db, mid, o.org, "pending")
    assert not o.db.meetings.find_one({"_id": mid})["mom_not_needed"]
    assert not mf.set_status(o.db, mid, "another-org", "uploaded")


def test_the_meeting_list_says_what_is_missing(offline_db):
    o = offline_db
    past = add_meeting(o, datetime.utcnow() - timedelta(hours=5))
    future = add_meeting(o, datetime.utcnow() + timedelta(hours=5))
    assert mf.mom_state(o.db.meetings.find_one({"_id": past})) == "missing"
    assert mf.mom_state(o.db.meetings.find_one({"_id": future})) is None
    mf.set_status(o.db, past, o.org, "uploaded")
    assert mf.mom_state(o.db.meetings.find_one({"_id": past})) == "uploaded"


# ------------------------------------------------------------------ the owner's morning digest
async def test_the_digest_lists_meetings_without_minutes(offline_db):
    o = offline_db
    now = datetime(2026, 12, 16, 2, 30)                       # Wed 08:00 India
    add_meeting(o, now - timedelta(hours=14), title="Vendor call")                   # yesterday evening
    add_meeting(o, now - timedelta(hours=14), title="Done one", mom_uploaded=True)
    add_meeting(o, now - timedelta(days=20), title="Ancient")
    add_meeting(o, now - timedelta(hours=1), title="Just ended")                     # too fresh to chase
    assert await send_owner_digests(o.db, now) == 1
    note = o.db.notifications.find_one({"type": "owner_digest"})
    assert "1 meeting without minutes" in note["title"]
    assert "Meetings without minutes (1)" in note["message"] and "Vendor call" in note["message"]
    assert "Done one" not in note["message"] and "Ancient" not in note["message"] and "Just ended" not in note["message"]


async def test_no_digest_when_every_meeting_has_minutes(offline_db):
    o = offline_db
    now = datetime(2026, 12, 16, 2, 30)
    add_meeting(o, now - timedelta(hours=14), mom_uploaded=True)
    assert await send_owner_digests(o.db, now) == 0
