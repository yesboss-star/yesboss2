"""A chat request only ever PROPOSES a meeting time; pressing a time (or typing one) books it.

Booking writes into other people's calendars and sends them invites, so a message such as
"book a meeting with Krisha tomorrow at 9" must never create anything by itself. Everything here is
offline: calendar writes are recorded instead of sent.
"""
import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import app.api.assistant as a

DAY = "2099-01-05"
_REAL_BOOK_PROVIDER_EVENT = a._book_provider_event  # the fixture below swaps the module attribute for a recorder
_REAL_COLLECT_BUSY = a._collect_busy_blocks


@pytest.fixture
def cal(offline_db, monkeypatch):
    """A connected organizer with an empty calendar. `cal.calls` lists every calendar write that happened."""
    import app.core.notification_service as ns
    import app.core.providers as providers

    calls: list = []
    busy: list = []

    async def provider_token(db, user_id):
        return ("zoho", "tok-organizer")

    async def no_token(db, email, org_id):
        return None

    async def busy_blocks(db, org_id, ref_tz, day, emails, tokens, unchecked=None):
        blocks = []
        for h, m in busy:
            start = datetime(day.year, day.month, day.day, h, m, tzinfo=ref_tz)
            blocks.append((start, start + timedelta(minutes=30)))
        return blocks

    async def book_event(db, org_id, organizer_email, organizer_token, is_google, ref_tz_name, slot, title, description, emails, tokens):
        calls.append({"slot": slot, "title": title, "attendees": list(emails)})
        return {"zoho": "evt-1"}

    async def deliver(*args, **kwargs):
        return None

    monkeypatch.setattr(providers, "get_provider_token", provider_token)
    monkeypatch.setattr(providers, "resolve_token_for_email", no_token)
    monkeypatch.setattr(a, "_collect_busy_blocks", busy_blocks)
    monkeypatch.setattr(a, "_book_provider_event", book_event)
    monkeypatch.setattr(ns, "create_and_deliver", deliver)
    offline_db.calls = calls
    offline_db.busy = busy
    return offline_db


def params(cal, **extra):
    return {"attendee_names": [cal.emp], "date": DAY, "title": "Sync", "duration_minutes": 30, **extra}


def run(cal, **extra):
    return asyncio.run(a.handle_meeting_booking(params(cal, **extra), cal.db, cal.org, cal.owner_email))


# ---------------------------------------------------------------- a request only proposes
def test_a_requested_time_is_proposed_not_booked(cal):
    result = run(cal, preferred_time="10:00")
    assert result["booked"] is False and result["needs_confirmation"] is True
    assert result["slot"]["start"] == "10:00" and result["available_slots"][0] == result["slot"]
    assert "Nothing is booked" in result["message"]
    assert cal.calls == [], "a calendar write happened before anyone confirmed"
    assert cal.db.meetings.count_documents({}) == 0


def test_let_me_pick_for_you_is_also_only_a_proposal(cal):
    result = run(cal, auto=True)
    assert result["needs_confirmation"] is True and result["slot"]["start"] == "09:00"
    assert cal.calls == [] and cal.db.meetings.count_documents({}) == 0


def test_a_named_free_time_is_the_only_thing_to_confirm(cal):
    """Asking for 5pm must not come back as a list of nine other times to pick from."""
    result = run(cal, preferred_time="10:00")
    assert [s["start"] for s in result["available_slots"]] == ["10:00"]


def test_other_times_are_offered_only_when_no_time_was_chosen(cal):
    result = run(cal, auto=True)
    starts = [s["start"] for s in result["available_slots"]]
    assert starts[0] == "09:00" and len(starts) > 1 and starts.count("09:00") == 1


def test_a_recurring_request_says_how_many_times_it_repeats(cal):
    result = run(cal, preferred_time="10:00", recurrence={"frequency": "weekly", "count": 4})
    assert result["count"] == 4 and "4 times" in result["message"]
    assert result["last_date"] == "2099-01-26" and result["frequency"] == "weekly"   # 5 Jan + 3 weeks
    assert [s["start"] for s in result["available_slots"]] == ["10:00"]
    assert cal.calls == []


# ---------------------------------------------------------------- how long a series lasts
def test_an_end_date_works_out_how_many_meetings():
    rec = {"frequency": "weekly", "until": "2099-02-02"}
    assert a._series_count(rec, "2099-01-05") == 5          # 5, 12, 19, 26 Jan and 2 Feb
    assert a._series_count({"frequency": "daily", "until": "2099-01-08"}, "2099-01-05") == 4
    assert a._series_count({"frequency": "weekly", "until": "2099-01-01"}, "2099-01-05") == 1   # already past: just the first


def test_a_count_wins_and_a_series_is_bounded():
    assert a._series_count({"frequency": "weekly", "count": 3, "until": "2099-12-31"}, "2099-01-05") == 3
    assert a._series_count({"frequency": "weekly", "count": 500}, "2099-01-05") == a.MAX_SERIES_OCCURRENCES
    assert a._series_count({"frequency": "weekly", "until": "2199-01-05"}, "2099-01-05") == a.MAX_SERIES_OCCURRENCES


def test_a_series_with_no_length_is_not_counted_at_all():
    assert a._series_count({"frequency": "weekly"}, "2099-01-05") is None
    assert a._series_count({"frequency": "weekly", "until": "soon"}, "2099-01-05") is None
    assert a._series_count({}, "2099-01-05") == 1 and a._series_count(None, "2099-01-05") == 1


def test_confirming_a_series_with_an_end_date_books_every_meeting(cal):
    result = run(cal, preferred_time="10:00", confirmed=True, recurrence={"frequency": "weekly", "until": "2099-02-02"})
    assert result["booked"] is True and result["count"] == 5
    assert [c["slot"]["date"] for c in cal.calls] == ["2099-01-05", "2099-01-12", "2099-01-19", "2099-01-26", "2099-02-02"]


def test_no_time_given_still_lists_slots_as_before(cal):
    result = run(cal)
    assert result["booked"] is False and "needs_confirmation" not in result
    assert len(result["available_slots"]) > 1 and cal.calls == []


# ---------------------------------------------------------------- confirming books
def test_a_confirmed_request_books_and_records_the_meeting(cal):
    result = run(cal, preferred_time="10:00", confirmed=True)
    assert result["booked"] is True and result["slot"]["start"] == "10:00"
    assert len(cal.calls) == 1 and cal.calls[0]["attendees"] == [cal.emp]
    assert cal.db.meetings.find_one({"title": "Sync"})["attendees"] == [cal.emp]


def test_typing_a_time_after_the_booking_question_books_it(cal):
    pending = json.dumps({"attendee_names": [cal.emp], "date": DAY, "title": "Sync", "duration_minutes": 30})
    det = asyncio.run(a._try_deterministic_booking("11am", {"pending_booking": pending}, cal.db, cal.org, cal.owner_email))
    assert det["type"] == "answer" and "booked" in det["answer"]
    assert len(cal.calls) == 1 and cal.calls[0]["slot"]["start"] == "11:00"
    assert "confirmed" not in det["booking_params"], "the confirmation must not stay on the card"


def test_moving_a_named_meeting_is_an_explicit_request(cal):
    result = run(cal, preferred_time="10:00", confirmed=True, title="Board sync")
    assert result["booked"] is True


# ---------------------------------------------------------------- the confirm endpoint
def request_for(cal, start="10:00", **extra):
    return a.ConfirmBookingRequest(
        organization_id=cal.org,
        booking_params=a.BookingParams(attendee_emails=[cal.emp], title="Sync", duration_minutes=30, **extra),
        slot=a.BookingSlot(date=DAY, start=start, end="10:30"),
    )


def owner(cal):
    return SimpleNamespace(id=cal.owner_uid, uid=cal.owner_uid, email=cal.owner_email, custom_claims={"role": "owner"})


def test_pressing_a_time_books_exactly_that_slot(cal):
    out = asyncio.run(a.confirm_booking(request_for(cal), current_user=owner(cal)))
    assert out["type"] == "answer" and "booked" in out["answer"] and out["booking_result"]["booked"] is True
    assert len(cal.calls) == 1 and cal.calls[0]["slot"]["date"] == DAY and cal.calls[0]["slot"]["start"] == "10:00"


def test_the_confirm_endpoint_refuses_someone_outside_the_organization(cal):
    stranger = SimpleNamespace(id="x", uid="x", email="stranger@elsewhere.test", custom_claims={})
    with pytest.raises(HTTPException) as err:
        asyncio.run(a.confirm_booking(request_for(cal), current_user=stranger))
    assert err.value.status_code == 403 and cal.calls == []


def test_a_time_taken_in_the_meantime_is_not_booked_and_alternatives_come_back(cal):
    cal.busy.append((10, 0))
    out = asyncio.run(a.confirm_booking(request_for(cal), current_user=owner(cal)))
    assert out["type"] == "meeting_booking" and cal.calls == []
    starts = [s["start"] for s in out["booking_params"]["available_slots"]]
    assert "10:00" not in starts and starts
    assert "confirmed" not in out["booking_params"] and "attendee_names" not in out["booking_params"]


# ---------------------------------------------------------------- chat wording before a task is assigned
def test_the_task_preview_never_claims_it_is_done():
    text = a._delegate_preview_text({"title": "Write release notes", "assignee_name": "Krisha Suchak", "item_type": "task"})
    assert "Write release notes" in text and "Krisha Suchak" in text
    assert "Nothing is created yet" in text and "Assign" in text
    for claim in ("Done", "I've created", "assigned to"):
        assert claim not in text


def test_a_model_that_says_done_does_not_get_to_say_it(monkeypatch):
    async def fake_ai(*args, **kwargs):
        return '{"type":"delegate","assignee_name":"Krisha","title":"Write notes","answer":"Done! I\'ve created it. 🎉"}'

    async def fake_preview(parsed, db, org_id):
        return (
            {"title": parsed["title"], "assignee_name": "Krisha Suchak", "assignee_id": ["1"], "assignees": [],
             "priority": "medium", "item_type": "task", "description": None, "department": None},
            [],
            None,
        )

    monkeypatch.setattr(a, "get_ai_response", fake_ai)
    monkeypatch.setattr(a, "_build_delegate_preview", fake_preview)
    monkeypatch.setattr(a, "get_database", lambda: None)
    request = a.AskRequest(message="assign a task to Krisha to write notes", context=a.ChatContext(organization_id="org1"))
    resp = asyncio.run(a.smart_ask(request, current_user=None))
    assert resp.type == "delegate_preview"
    assert "Done" not in resp.answer and "created it" not in resp.answer and "Nothing is created yet" in resp.answer


# ---------------------------------------------------------------- every slot list must carry its attendees
# (the card sends them back to /assistant/confirm-booking, so a list without them could never be booked)
def test_a_plain_slot_list_carries_the_attendees(cal):
    result = run(cal)
    assert result["attendees"] == [cal.emp]


def test_a_busy_time_list_carries_the_attendees(cal):
    cal.busy.append((10, 0))
    result = run(cal, preferred_time="10:00")
    assert result["booked"] is False and "busy" in result["message"] and result["attendees"] == [cal.emp]


def test_a_slot_from_a_plain_list_can_be_booked_from_the_card(cal):
    listed = run(cal)
    card = a.BookingParams(attendee_emails=listed["attendees"], title="Sync", duration_minutes=30)
    pressed = listed["available_slots"][2]
    req = a.ConfirmBookingRequest(organization_id=cal.org, booking_params=card, slot=a.BookingSlot(**pressed))
    out = asyncio.run(a.confirm_booking(req, current_user=owner(cal)))
    assert out["type"] == "answer" and len(cal.calls) == 1 and cal.calls[0]["slot"]["start"] == pressed["start"]


def test_a_day_with_no_free_time_also_names_its_attendees(cal):
    cal.busy.extend((h, m) for h in range(9, 18) for m in (0, 30))
    result = run(cal)
    assert result["available_slots"] == [] and result["attendees"] == [cal.emp]


# ---------------------------------------------------------------- the meeting remembers every calendar copy
def test_a_booking_remembers_each_attendees_own_calendar_copy(cal, monkeypatch):
    async def book_event(db, org_id, organizer, token, is_google, tz, slot, title, description, emails, tokens):
        return {"zoho": "evt-organizer", emails[0]: "evt-attendee"}

    monkeypatch.setattr(a, "_book_provider_event", book_event)
    run(cal, preferred_time="10:00", confirmed=True)
    meeting = cal.db.meetings.find_one({"title": "Sync"})
    assert meeting["zoho_event_id"] == "evt-organizer"
    assert meeting["event_ids"] == {cal.emp: "evt-attendee"}, "cancelling later could not reach the attendee's own copy"


# ---------------------------------------------------------------- found by booking for real: the calendar said no, and the app said yes
def test_a_calendar_that_refuses_the_event_means_nothing_is_booked_or_announced(cal, monkeypatch):
    import app.core.notification_service as ns

    announced = []

    async def deliver(*args, **kwargs):
        announced.append(kwargs)

    async def refuse(*args, **kwargs):
        return {}

    monkeypatch.setattr(ns, "create_and_deliver", deliver)
    monkeypatch.setattr(a, "_book_provider_event", refuse)
    result = run(cal, preferred_time="10:00", confirmed=True)
    assert "error" in result and "booked" not in result
    assert "nothing was booked" in result["error"] and "nobody was invited" in result["error"]
    assert cal.db.meetings.count_documents({}) == 0, "a meeting was recorded that is not on anyone's calendar"
    assert announced == [], "attendees were told about a meeting that does not exist"


def test_the_confirm_endpoint_reports_a_refusal_instead_of_claiming_success(cal, monkeypatch):
    async def refuse(*args, **kwargs):
        return {}

    monkeypatch.setattr(a, "_book_provider_event", refuse)
    out = asyncio.run(a.confirm_booking(request_for(cal), current_user=owner(cal)))
    assert out["type"] == "answer" and "couldn't book" in out["answer"] and "booking_result" not in out


def test_a_missing_description_or_title_is_not_passed_on_as_null(cal):
    asyncio.run(a.handle_meeting_booking(
        {"attendee_names": [cal.emp], "date": DAY, "preferred_time": "10:00", "duration_minutes": 30,
         "title": None, "description": None, "confirmed": True},
        cal.db, cal.org, cal.owner_email))
    booked = cal.calls[0]
    assert booked["title"] == "Meeting"
    assert cal.db.meetings.find_one({})["description"] == "", "Zoho answers a null description with a 500"


def test_one_refused_occurrence_of_a_series_is_reported_not_hidden(cal, monkeypatch):
    seen = []

    async def book_event(db, org_id, organizer, token, is_google, tz, slot, title, description, emails, tokens):
        seen.append(slot["date"])
        return {} if len(seen) == 2 else {"zoho": f"evt-{len(seen)}"}

    monkeypatch.setattr(a, "_book_provider_event", book_event)
    result = run(cal, preferred_time="10:00", confirmed=True, recurrence={"frequency": "weekly", "count": 3})
    assert result["booked"] is True and result["count"] == 2 and result["not_booked"] == 1
    assert "2 of 3" in result["message"] and cal.db.meetings.count_documents({}) == 2


def test_a_refused_organizer_event_leaves_no_copies_on_other_calendars(cal):
    from app.core.zoho import ZohoCalendar

    made = []

    async def cal_uid(token):
        return "cal-1"

    async def create(**kw):
        made.append(kw["user_token"])
        return None if kw["user_token"] == "tok-organizer" else "evt-copy"

    async def create_full(**kw):             # the organizer's own event goes through this one
        made.append(kw["user_token"])
        return None

    ZohoCalendar_create, ZohoCalendar_uid = ZohoCalendar.create_event, ZohoCalendar.get_default_calendar_uid
    ZohoCalendar_full = ZohoCalendar.create_event_full
    ZohoCalendar.create_event, ZohoCalendar.get_default_calendar_uid = staticmethod(create), staticmethod(cal_uid)
    ZohoCalendar.create_event_full = staticmethod(create_full)
    try:
        ids = asyncio.run(_REAL_BOOK_PROVIDER_EVENT(
            cal.db, cal.org, cal.owner_email, "tok-organizer", False, "Asia/Kolkata",
            {"date": DAY, "start": "10:00", "end": "10:30"}, "Sync", "", [cal.emp], {cal.emp: ("zoho", "tok-attendee")}))
    finally:
        ZohoCalendar.create_event, ZohoCalendar.get_default_calendar_uid = ZohoCalendar_create, ZohoCalendar_uid
        ZohoCalendar.create_event_full = ZohoCalendar_full
    assert ids == {} and made == ["tok-organizer"], "a copy was made on an attendee's calendar for a meeting that was never created"


def test_zoho_event_data_leaves_out_an_empty_attendee_list_and_an_empty_description(monkeypatch):
    import app.core.zoho.calendar as zc

    sent = []

    class Response:
        status_code = 200

        def json(self):
            return {"events": [{"uid": "u1"}]}

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, params=None, headers=None):
            sent.append(json.loads(params["eventdata"]))
            return Response()

    monkeypatch.setattr(zc.httpx, "AsyncClient", Client)
    create = zc.ZohoCalendar.create_event
    asyncio.run(create("tok", "cal", "T", "", "20990105T100000+0530", "20990105T103000+0530", "Asia/Kolkata", []))
    asyncio.run(create("tok", "cal", "T", "Agenda", "20990105T100000+0530", "20990105T103000+0530", "Asia/Kolkata", [{"email": "x@test.local"}]))
    bare, full = sent
    assert "attendees" not in bare and "richtext_description" not in bare, "Zoho rejects an empty attendee list (400) and a null description (500)"
    assert full["attendees"] == [{"email": "x@test.local", "status": "NEEDS-ACTION"}] and full["richtext_description"] == "Agenda"


# ---------------------------------------------------------------- a database object is not a yes/no value
def test_no_code_uses_the_database_object_as_a_truth_value():
    """pymongo refuses `if db:` / `db or x` (NotImplementedError), which made the Zoho calendar events route answer 500."""
    import pathlib
    import re

    # `not db.users.find_one(...)` is fine: the truth value there is the document found, not the database object
    pattern = re.compile(r"\bif db else\b|\bif not db\b(?!\.)|\bif db:|\bdb or \w|\bnot db\b(?!\.)|\bif db and\b")
    offenders = []
    for path in pathlib.Path(a.__file__).resolve().parents[1].rglob("*.py"):
        for number, line in enumerate(path.read_text(encoding="utf8").splitlines(), 1):
            if pattern.search(line) and "is not None" not in line:
                offenders.append(f"{path.name}:{number}: {line.strip()}")
    assert offenders == [], offenders


# ---------------------------------------------------------------- found by cancelling for real: Zoho answers a delete with 400 unless it carries the etag
def _fake_zoho_client(monkeypatch, *, etag="E1", delete_status=200, get_status=200):
    import app.core.zoho.calendar as zc

    calls = []

    class Response:
        def __init__(self, status, body=None):
            self.status_code, self._body, self.text = status, body or {}, "x"

        def json(self):
            return self._body

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None, params=None):
            calls.append(("GET", url, dict(headers or {})))
            return Response(get_status, {"events": [{"etag": etag}]} if etag else {"events": [{}]})

        async def delete(self, url, headers=None):
            calls.append(("DELETE", url, dict(headers or {})))
            return Response(delete_status)

    monkeypatch.setattr(zc.httpx, "AsyncClient", Client)
    return zc.ZohoCalendar, calls


def test_deleting_a_zoho_event_sends_its_current_etag(monkeypatch):
    zoho, calls = _fake_zoho_client(monkeypatch, etag="E1")
    assert asyncio.run(zoho.delete_event("tok", "cal", "evt@zoho.com")) is True
    assert [c[0] for c in calls] == ["GET", "DELETE"]
    assert calls[1][2].get("etag") == "E1", "Zoho refuses a delete without the etag (400), so the event never went away"


def test_a_zoho_delete_that_is_refused_is_reported_as_not_deleted(monkeypatch):
    zoho, _ = _fake_zoho_client(monkeypatch, delete_status=400)
    assert asyncio.run(zoho.delete_event("tok", "cal", "evt@zoho.com")) is False


def test_an_event_that_cannot_even_be_read_is_not_claimed_as_deleted(monkeypatch):
    zoho, calls = _fake_zoho_client(monkeypatch, get_status=404, delete_status=404)
    assert asyncio.run(zoho.delete_event("tok", "cal", "evt@zoho.com")) is False
    assert "etag" not in calls[-1][2]


# ---------------------------------------------------------------- a complete request books straight away; an incomplete one asks
def _ask(cal, monkeypatch, model_params, history=None, message="book a meeting with emp at 10 today"):
    import json as _json

    async def fake_ai(*args, **kwargs):
        return _json.dumps({"type": "meeting_booking", "booking_params": model_params, "answer": "I'll check 10 for you."})

    monkeypatch.setattr(a, "get_ai_response", fake_ai)
    ctx = a.ChatContext(organization_id=cal.org, user_email=cal.owner_email)
    request = a.AskRequest(message=message, context=ctx, conversation_history=history)
    return asyncio.run(a.smart_ask(request, current_user=None))


def _full(cal, **extra):
    return {"attendee_names": [cal.emp], "date": DAY, "duration_minutes": 30, "preferred_time": "10:00", "title": "Sprint Review", **extra}


def test_people_time_and_project_given_books_directly(cal, monkeypatch):
    resp = _ask(cal, monkeypatch, _full(cal))
    assert resp.type == "answer" and "booked" in resp.answer and "I'll check" not in resp.answer
    assert len(cal.calls) == 1 and cal.calls[0]["title"] == "Sprint Review" and cal.calls[0]["slot"]["start"] == "10:00"
    assert resp.suggestions and resp.suggestions[0]["label"] == "Undo"
    assert "Sprint Review" in resp.suggestions[0]["action"]


def test_no_project_named_asks_which_project_and_books_nothing(cal, monkeypatch):
    cal.db.goals.insert_one({"organization_id": cal.org, "title": "Launch v2", "status": "active"})
    resp = _ask(cal, monkeypatch, _full(cal, title=""))
    assert resp.type == "question" and resp.question["text"] == a.PROJECT_QUESTION
    labels = [o["label"] for o in resp.question["options"]]
    assert "Launch v2" in labels and "No project, just a meeting" in labels
    assert cal.calls == [] and cal.db.meetings.count_documents({}) == 0


def test_a_generic_title_counts_as_no_project(cal, monkeypatch):
    assert _ask(cal, monkeypatch, _full(cal, title="Meeting")).type == "question"


def test_the_project_question_is_asked_only_once(cal, monkeypatch):
    history = [{"role": "assistant", "content": a.PROJECT_QUESTION}, {"role": "user", "content": "No project, just a meeting"}]
    resp = _ask(cal, monkeypatch, _full(cal, title="Meeting"), history=history)
    assert resp.type == "answer" and "booked" in resp.answer and len(cal.calls) == 1


def test_a_name_not_on_the_team_never_books_directly(cal, monkeypatch):
    resp = _ask(cal, monkeypatch, _full(cal, attendee_names=[cal.emp, "Krisa Nobody"]))
    assert resp.type == "meeting_booking" and cal.calls == []
    assert "Krisa Nobody" in resp.answer and "Nothing is booked" in resp.answer


def test_no_time_given_still_shows_the_card(cal, monkeypatch):
    resp = _ask(cal, monkeypatch, _full(cal, preferred_time=""))
    assert resp.type == "meeting_booking" and cal.calls == []


def test_a_repeating_meeting_still_asks_before_booking(cal, monkeypatch):
    resp = _ask(cal, monkeypatch, _full(cal, recurrence={"frequency": "weekly", "count": 4}))
    assert resp.type == "meeting_booking" and cal.calls == []
    assert [s.start for s in resp.booking_params.available_slots] == ["10:00"]   # one thing to confirm, not a time list


def test_a_repeating_meeting_with_no_length_always_asks_how_long(cal, monkeypatch):
    """"Every Friday at 5" says nothing about when it stops: the answer is asked for, never assumed."""
    resp = _ask(cal, monkeypatch, _full(cal, recurrence={"frequency": "weekly"}))
    assert resp.type == "question" and resp.question["text"] == a.RECURRENCE_QUESTION
    assert resp.question["allow_custom"] is True
    assert resp.booking_params.recurrence == {"frequency": "weekly"}   # carried, so the answer can resume the booking
    assert cal.calls == [] and cal.db.meetings.count_documents({}) == 0


def test_a_model_that_invents_no_count_cannot_get_a_default_series(cal, monkeypatch):
    resp = _ask(cal, monkeypatch, _full(cal, recurrence={"frequency": "daily", "count": None, "until": ""}))
    assert resp.type == "question" and resp.question["text"] == a.RECURRENCE_QUESTION


def test_the_length_is_asked_again_if_the_answer_did_not_give_one(cal, monkeypatch):
    history = [{"role": "assistant", "content": a.RECURRENCE_QUESTION}, {"role": "user", "content": "hmm"}]
    resp = _ask(cal, monkeypatch, _full(cal, recurrence={"frequency": "weekly"}), history=history)
    assert resp.type == "question" and resp.question["text"] == a.RECURRENCE_QUESTION


def test_an_answered_length_goes_on_to_the_confirm_card(cal, monkeypatch):
    resp = _ask(cal, monkeypatch, _full(cal, recurrence={"frequency": "weekly", "until": "2099-02-02"}))
    assert resp.type == "meeting_booking" and cal.calls == []
    assert resp.booking_params.booking_result["count"] == 5
    assert "5 times" in resp.answer and "Nothing is booked" in resp.answer


def test_a_bare_time_does_not_skip_the_how_long_question(cal):
    pending = json.dumps({"attendee_names": [cal.emp], "date": DAY, "title": "Sync", "duration_minutes": 30,
                          "recurrence": {"frequency": "weekly"}})
    det = asyncio.run(a._try_deterministic_booking("11am", {"pending_booking": pending}, cal.db, cal.org, cal.owner_email))
    assert det is None and cal.calls == []


def test_the_go_ahead_is_not_left_on_the_card(cal, monkeypatch):
    resp = _ask(cal, monkeypatch, _full(cal))
    assert resp.booking_params is not None
    assert "confirmed" not in resp.booking_params.model_dump()


# ---------------------------------------------------------------- the calendars really are read, the organizer's included
def _zoho_busy(monkeypatch, by_token):
    """Zoho free/busy as the real service answers it: UTC times with a trailing Z. None = the lookup failed."""
    from app.core.zoho import ZohoCalendar

    async def fake(token, email, start, end, strict=False):
        return by_token.get(token)

    monkeypatch.setattr(ZohoCalendar, "check_freebusy", staticmethod(fake))


def test_zoho_busy_times_in_utc_with_a_z_are_read(cal, monkeypatch):
    from datetime import date
    from zoneinfo import ZoneInfo

    _zoho_busy(monkeypatch, {"tok-att": [{"startTime": "20990105T043000Z", "endTime": "20990105T050000Z", "fbtype": "busy"}]})
    unchecked: list = []
    ist = ZoneInfo("Asia/Kolkata")
    blocks = asyncio.run(_REAL_COLLECT_BUSY(cal.db, cal.org, ist, date(2099, 1, 5), [cal.emp], {cal.emp: ("zoho", "tok-att")}, unchecked))
    assert [(b[0].strftime("%H:%M"), b[1].strftime("%H:%M")) for b in blocks] == [("10:00", "10:30")]   # 04:30 UTC is 10:00 IST
    assert unchecked == []


def test_a_calendar_that_cannot_be_read_is_reported_not_taken_as_free(cal, monkeypatch):
    from datetime import date
    from zoneinfo import ZoneInfo

    _zoho_busy(monkeypatch, {"tok-att": None})
    unchecked: list = []
    asyncio.run(_REAL_COLLECT_BUSY(cal.db, cal.org, ZoneInfo("Asia/Kolkata"), date(2099, 1, 5),
                                   [cal.emp, "nobody@test.local"], {cal.emp: ("zoho", "tok-att")}, unchecked))
    assert unchecked == [cal.emp, "nobody@test.local"]   # a failed lookup, and a person with no calendar connected


def test_the_organizers_own_busy_time_blocks_the_booking(cal, monkeypatch):
    monkeypatch.setattr(a, "_collect_busy_blocks", _REAL_COLLECT_BUSY)
    _zoho_busy(monkeypatch, {"tok-organizer": [{"startTime": "20990105T043000Z", "endTime": "20990105T050000Z"}]})
    result = run(cal, preferred_time="10:00", confirmed=True)
    assert result["booked"] is False and "busy" in result["message"] and cal.calls == []
    assert "10:00" not in [s["start"] for s in result["available_slots"]]


def test_a_time_is_never_booked_straight_away_when_your_own_calendar_cannot_be_read(cal, monkeypatch):
    monkeypatch.setattr(a, "_collect_busy_blocks", _REAL_COLLECT_BUSY)
    _zoho_busy(monkeypatch, {"tok-organizer": None})   # the organizer's calendar lookup fails
    result = run(cal, preferred_time="10:00", confirmed=True)
    assert result["booked"] is False and result["needs_confirmation"] is True and cal.calls == []
    assert result["unchecked"] == [cal.owner_email] and "could not read your calendar" in result["message"]


def test_pressing_that_time_books_it_even_so(cal, monkeypatch):
    monkeypatch.setattr(a, "_collect_busy_blocks", _REAL_COLLECT_BUSY)
    _zoho_busy(monkeypatch, {"tok-organizer": None})
    out = asyncio.run(a.confirm_booking(request_for(cal), current_user=owner(cal)))
    assert out["type"] == "answer" and out["booking_result"]["booked"] is True and len(cal.calls) == 1


def test_a_direct_chat_booking_with_an_unreadable_calendar_shows_the_card(cal, monkeypatch):
    monkeypatch.setattr(a, "_collect_busy_blocks", _REAL_COLLECT_BUSY)
    _zoho_busy(monkeypatch, {"tok-organizer": None})
    resp = _ask(cal, monkeypatch, _full(cal))
    assert resp.type == "meeting_booking" and cal.calls == []
    assert "could not read your calendar" in resp.answer


# ---------------------------------------------------------------- only YOUR calendar decides; the answer is smart, not "no slots"
def test_only_the_organizers_calendar_is_read_not_the_invitees(cal, monkeypatch):
    seen = []

    async def spy(db, org_id, ref_tz, day, emails, tokens, unchecked=None):
        seen.append(list(emails))
        return []

    monkeypatch.setattr(a, "_collect_busy_blocks", spy)
    result = run(cal, preferred_time="10:00")
    assert seen == [[cal.owner_email]] and result["needs_confirmation"] is True


def test_a_free_time_that_is_not_on_the_half_hour_is_still_honoured(cal):
    result = run(cal, preferred_time="10:15")
    assert result["needs_confirmation"] is True and result["slot"]["start"] == "10:15" and result["slot"]["end"] == "10:45"


def test_a_busy_time_says_why_and_offers_the_closest_free_times_in_order(cal):
    cal.busy.append((13, 0))   # a 30-minute event at 13:00
    result = run(cal, preferred_time="13:00")
    assert result["booked"] is False and "busy" in result["message"] and "13:00 to 13:30" in result["message"]
    starts = [sl["start"] for sl in result["available_slots"]]
    assert starts == sorted(starts) and len(starts) == 5 and "13:00" not in starts
    assert {"12:30", "13:30"} <= set(starts), "the nearest times either side of the one asked for must come first"


def test_a_time_outside_working_hours_says_so(cal):
    result = run(cal, preferred_time="21:00")
    assert result["booked"] is False and "outside your working hours" in result["message"]
    assert result["available_slots"], "free times inside working hours are still suggested"


def test_a_time_that_has_passed_says_so(cal):
    result = run(cal, preferred_time="10:00", date="2001-01-05")
    assert result["booked"] is False and "already passed" in result["message"]


def test_a_fully_booked_day_offers_the_next_days_instead_of_no_slots(cal, monkeypatch):
    async def busy_on_the_day(db, org_id, ref_tz, day, emails, tokens, unchecked=None):
        if day.strftime("%Y-%m-%d") != DAY:
            return []
        start = datetime(day.year, day.month, day.day, 9, 0, tzinfo=ref_tz)
        return [(start, start + timedelta(hours=9))]

    monkeypatch.setattr(a, "_collect_busy_blocks", busy_on_the_day)
    result = run(cal, preferred_time="17:00")
    assert result["booked"] is False and "nothing else fits" in result["message"]
    days = [sl["date"] for sl in result["available_slots"]]
    assert days and DAY not in days and days == sorted(days)
    assert all(sl["start"] == "17:00" for sl in result["available_slots"]), "the same time on other days comes first"


# ---------------------------------------------------------------- who is invited
def _team(cal):
    cal.db.org_chart_members.insert_many([
        {"organization_id": cal.org, "email": "krisha@test.local", "full_name": "Krisha Suchak"},
        {"organization_id": cal.org, "email": "mansi@test.local", "full_name": "Mansi Rao"},
        {"organization_id": cal.org, "email": "prince.p@test.local", "full_name": "Prince Pandey"},
        {"organization_id": cal.org, "email": "prince.r@test.local", "full_name": "Prince Redmi"},
    ])


def test_a_first_name_finds_the_one_person_who_has_it(cal):
    _team(cal)
    result = run(cal, preferred_time="10:00", attendee_names=["Mansi"])
    assert result["needs_confirmation"] is True and result["attendees"] == ["mansi@test.local"]
    assert result["attendee_details"][0]["display"] == "Mansi Rao"      # the card can show who is coming


def test_me_means_the_person_asking(cal):
    result = run(cal, preferred_time="10:00", attendee_names=["me", cal.owner_email])
    assert result["attendees"] == [cal.owner_email], "me and my own address are one invitee, not two"


def test_a_misspelt_name_is_asked_about_not_quietly_left_out(cal):
    _team(cal)
    result = run(cal, preferred_time="10:00", attendee_names=["Krishan", "Mansi"])
    assert result["booked"] is False and result["needs_who"] is True
    assert "Krishan" in result["message"] and "Did you mean **Krisha Suchak**" in result["message"]
    assert result["available_slots"] == [] and "needs_confirmation" not in result
    assert cal.calls == [] and cal.db.meetings.count_documents({}) == 0


def test_a_name_nobody_resembles_is_asked_about_without_a_guess(cal):
    _team(cal)
    result = run(cal, preferred_time="10:00", attendee_names=["Zed Quark"])
    assert result["needs_who"] is True and "Did you mean" not in result["message"] and "Zed Quark" in result["message"]


def test_two_people_with_the_same_first_name_are_asked_about(cal):
    _team(cal)
    result = run(cal, preferred_time="10:00", attendee_names=["Prince"])
    assert result["needs_who"] is True
    assert "Prince Pandey" in result["message"] and "Prince Redmi" in result["message"]


# ---------------------------------------------------------------- several meetings in one request
SEVERAL = {"preferred_time": "10:00", "extra_slots": [{"preferred_time": "14:00", "duration_minutes": 30}]}


def test_several_meetings_are_proposed_together_and_nothing_is_booked(cal):
    result = run(cal, **SEVERAL)
    assert result["needs_confirmation"] is True and result["meetings"] == 2
    assert [s["start"] for s in result["slots"]] == ["10:00", "14:00"]
    assert result["available_slots"] == result["slots"] and "2 meetings" in result["message"]
    assert "Nothing is booked" in result["message"]
    assert cal.calls == [] and cal.db.meetings.count_documents({}) == 0


def test_if_one_of_several_meetings_cannot_happen_nothing_is_offered(cal):
    cal.busy.append((14, 0))
    result = run(cal, **SEVERAL)
    assert result["booked"] is False and not result.get("needs_confirmation")
    assert "14:00" in result["message"] and "nothing is booked" in result["message"].lower()
    assert result["available_slots"] == [] and cal.calls == []


def test_confirming_books_every_one_of_the_meetings(cal):
    result = run(cal, confirmed=True, picked=True, **SEVERAL)
    assert result["booked"] is True and result["meetings"] == 2
    assert [c["slot"]["start"] for c in cal.calls] == ["10:00", "14:00"]
    assert cal.db.meetings.count_documents({}) == 2


def test_the_confirm_endpoint_books_all_the_meetings_and_says_so(cal):
    request = request_for(cal, extra_slots=[{"preferred_time": "14:00", "duration_minutes": 30}])
    out = asyncio.run(a.confirm_booking(request, current_user=owner(cal)))
    assert out["type"] == "answer" and "Booked 2 meetings" in out["answer"]
    assert "10:00" in out["answer"] and "14:00" in out["answer"]
    assert len(cal.calls) == 2


def test_extra_times_ignore_repeats_and_junk():
    bp = {"preferred_time": "10:00", "duration_minutes": 45, "extra_slots": [
        {"preferred_time": "10:00"}, {"preferred_time": "noon"}, "x", {"preferred_time": "14:30"}, {"preferred_time": "14:30"},
    ]}
    assert a._extra_slots(bp) == [{"preferred_time": "14:30", "duration_minutes": 45}]


def test_several_meetings_are_never_booked_straight_from_the_request(cal):
    bp = {"preferred_time": "10:00", "title": "Sync project", "attendee_names": [cal.emp], **{"extra_slots": SEVERAL["extra_slots"]}}
    assert a._may_book_directly(bp, cal.db, cal.org, []) is False


# ---------------------------------------------------------------- the person asking, by their own name
def test_the_askers_own_name_counts_as_me_even_when_they_are_not_on_the_team_list(cal):
    """The assistant often writes "Krisha" instead of "me"; asking who Krisha is would be absurd."""
    cal.db.users.update_one({"email": cal.owner_email}, {"$set": {"full_name": "Olive Owner"}})
    result = run(cal, preferred_time="10:00", attendee_names=["Olive Owner", "Olive"])
    assert result["needs_confirmation"] is True and result["attendees"] == [cal.owner_email]
    assert result["attendee_details"][0]["display"] == "Olive Owner"


def test_a_first_name_the_team_shares_is_not_taken_for_the_asker(cal):
    cal.db.users.update_one({"email": cal.owner_email}, {"$set": {"full_name": "Prince Boss"}})
    _team(cal)           # two other Princes are on the team
    result = run(cal, preferred_time="10:00", attendee_names=["Prince"])
    assert result["needs_who"] is True


def test_asker_without_a_saved_name_is_known_by_the_name_part_of_their_email(cal):
    """The owner's profile may have no full name; "Krisha" must still mean krisha.test01@... (the greeting says so too)."""
    cal.db.users.update_one({"email": cal.owner_email}, {"$set": {"full_name": ""}})
    first = cal.owner_email.split("@")[0]
    result = run(cal, preferred_time="10:00", attendee_names=[first])
    assert result["needs_confirmation"] is True and result["attendees"] == [cal.owner_email]


def test_meeting_title_loses_copied_politeness():

    assert a._clean_meeting_title("LIVETEST VIP. Yes boss") == "LIVETEST VIP"
    assert a._clean_meeting_title("Budget review, please") == "Budget review"
    assert a._clean_meeting_title("Yes boss") == "Meeting"
    assert a._clean_meeting_title(None) == "Meeting"
    assert a._clean_meeting_title("Please review plan") == "Please review plan"   # only trailing filler goes


def test_same_person_listed_twice_is_suggested_once(cal):
    cal.db.employees.insert_one({"organization_id": cal.org, "full_name": "Pranav Oneplus Ji", "email": "pran@example.com"})
    cal.db.org_chart_members.insert_one({"organization_id": cal.org, "full_name": "Pranav Oneplus", "email": "pran@example.com"})

    found = a._name_suggestions(cal.db, cal.org, "Pranav")
    assert len(found) == 1
