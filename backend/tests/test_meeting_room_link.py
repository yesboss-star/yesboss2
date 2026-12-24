"""A booked meeting carries a video room people can join (Zoho Meeting / Google Meet). Offline: no calendar is called.

Every address below is invented."""
import asyncio
import json
from types import SimpleNamespace

import pytest

import app.api.assistant as a
from app.core import meeting_links
from app.core.google import GoogleCalendar
from app.core.zoho import ZohoCalendar
from app.core.zoho import base as zoho_base

# what Zoho's documentation shows as the answer to "create an event with conference = zmeeting"
ZOHO_ANSWER = {"events": [{
    "uid": "evt-77", "conference": "zmeeting",
    "app_data": {"meetingdata": {"meetinglink": "https://meeting.zoho.com/meeting/meeting-start?key=1074329242"}},
    "conference_data": {"meetingdata": {"zoho_meeting_id": "1074329242", "meeting_id": "1074329242",
                                         "meeting_link": "https://meeting.zoho.com/meeting/meeting-start?key=1074329242"}},
}]}


# ---------------------------------------------------------------- reading the link
def test_zoho_answer_gives_a_join_link_for_guests_and_keeps_the_host_start_link():
    links = meeting_links.zoho_links(ZOHO_ANSWER["events"][0])
    assert links["join"] == "https://meeting.zoho.com/join?key=1074329242"
    assert links["start"] == "https://meeting.zoho.com/meeting/meeting-start?key=1074329242"


def test_a_short_zoho_link_is_already_a_join_link():
    ev = {"conference_data": {"meetingdata": {"meeting_link": "https://meet.zoho.com/prrk-eke-oup"}}}
    assert meeting_links.zoho_links(ev) == {"join": "https://meet.zoho.com/prrk-eke-oup", "start": ""}


def test_a_zoho_link_written_into_the_place_or_notes_is_found():
    ev = {"location": "Zoho Meeting - Video https://meet.zoho.in/abc-def-ghi.", "title": "x"}
    assert meeting_links.zoho_links(ev)["join"] == "https://meet.zoho.in/abc-def-ghi"


def test_an_event_without_a_room_gives_no_link_and_no_error():
    assert meeting_links.zoho_links({"uid": "1", "title": "x"}) == {"join": "", "start": ""}
    assert meeting_links.zoho_links(None) == {"join": "", "start": ""}
    assert meeting_links.google_meet_link({}) == ""


def test_google_meet_link_is_read_from_either_place():
    assert meeting_links.google_meet_link({"hangoutLink": "https://meet.google.com/aaa-bbbb-ccc"}) == "https://meet.google.com/aaa-bbbb-ccc"
    ev = {"conferenceData": {"entryPoints": [{"entryPointType": "phone", "uri": "tel:1"},
                                              {"entryPointType": "video", "uri": "https://meet.google.com/zzz"}]}}
    assert meeting_links.google_meet_link(ev) == "https://meet.google.com/zzz"


# ---------------------------------------------------------------- asking Zoho for the room
class _FakeResponse:
    def __init__(self, status, body):
        self.status_code, self._body, self.text = status, body, json.dumps(body)

    def json(self):
        return self._body


def _fake_http(monkeypatch, module, answers):
    """Replace httpx.AsyncClient in `module`; every POST takes the next answer and is recorded in `sent`."""
    sent: list = []

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, params=None, json=None, headers=None):
            sent.append({"url": url, "params": params or {}, "json": json})
            return answers[min(len(sent), len(answers)) - 1]

    monkeypatch.setattr(module.httpx, "AsyncClient", Client)
    return sent


def _make_zoho(**kw):
    return asyncio.run(ZohoCalendar.create_event_full(
        "tok", "cal-1", "Plan", "", "20990105T090000+0530", "20990105T093000+0530", "Asia/Kolkata",
        [{"email": "guest@x.test"}], **kw))


def test_zoho_event_asks_for_a_zoho_meeting_and_returns_the_links(monkeypatch):
    import app.core.zoho.calendar as zc
    sent = _fake_http(monkeypatch, zc, [_FakeResponse(200, ZOHO_ANSWER)])
    made = _make_zoho(conference=True)
    assert json.loads(sent[0]["params"]["eventdata"])["conference"] == "zmeeting"
    assert made == {"uid": "evt-77", "join_link": "https://meeting.zoho.com/join?key=1074329242",
                    "start_link": "https://meeting.zoho.com/meeting/meeting-start?key=1074329242"}


def test_zoho_event_without_the_room_option_sends_none(monkeypatch):
    import app.core.zoho.calendar as zc
    sent = _fake_http(monkeypatch, zc, [_FakeResponse(200, {"events": [{"uid": "e1"}]})])
    assert _make_zoho()["uid"] == "e1"
    assert "conference" not in json.loads(sent[0]["params"]["eventdata"])


def test_a_connection_without_zoho_meeting_permission_still_books_the_meeting(monkeypatch):
    """Zoho refuses the room (old connection): the event is made again without it, so nothing is lost."""
    import app.core.zoho.calendar as zc
    sent = _fake_http(monkeypatch, zc, [_FakeResponse(401, {"error": "invalid scope"}), _FakeResponse(200, {"events": [{"uid": "e2"}]})])
    made = _make_zoho(conference=True)
    assert made == {"uid": "e2", "join_link": "", "start_link": ""}
    assert len(sent) == 2
    assert "conference" in json.loads(sent[0]["params"]["eventdata"])
    assert "conference" not in json.loads(sent[1]["params"]["eventdata"])


def test_if_zoho_refuses_both_times_nothing_is_created(monkeypatch):
    import app.core.zoho.calendar as zc
    _fake_http(monkeypatch, zc, [_FakeResponse(500, {})])
    assert _make_zoho(conference=True) is None


def test_the_old_create_event_still_returns_just_the_id(monkeypatch):
    import app.core.zoho.calendar as zc
    _fake_http(monkeypatch, zc, [_FakeResponse(200, ZOHO_ANSWER)])
    got = asyncio.run(ZohoCalendar.create_event("tok", "cal-1", "Plan", "", "s", "e", "UTC", [{"email": "g@x.test"}]))
    assert got == "evt-77"


def test_google_event_asks_for_a_meet_room_and_returns_its_link(monkeypatch):
    import app.core.google.gcal as gc
    answer = {"id": "g-1", "hangoutLink": "https://meet.google.com/aaa-bbbb-ccc"}
    sent = _fake_http(monkeypatch, gc, [_FakeResponse(200, answer)])
    made = asyncio.run(GoogleCalendar.create_event_full(
        "tok", "primary", "Plan", "", "2099-01-05T09:00:00", "2099-01-05T09:30:00", "Asia/Kolkata",
        [{"email": "guest@x.test"}], conference=True))
    assert made == {"id": "g-1", "join_link": "https://meet.google.com/aaa-bbbb-ccc"}
    assert sent[0]["params"]["conferenceDataVersion"] == "1"
    assert sent[0]["json"]["conferenceData"]["createRequest"]["conferenceSolutionKey"]["type"] == "hangoutsMeet"


# ---------------------------------------------------------------- Zoho permission
def test_connecting_zoho_asks_for_zoho_meeting_permission():
    url = zoho_base.ZohoOAuth().get_auth_url(state="s")
    assert "ZohoMeeting.meeting.ALL" in url
    assert "ZohoCalendar.event.ALL" in url


def test_zoho_meeting_permission_can_be_left_out():
    assert "ZohoMeeting" not in zoho_base.ZohoOAuth().get_auth_url(state="s", with_meeting=False)


def test_the_switch_in_settings_turns_the_permission_off(monkeypatch):
    monkeypatch.setattr(zoho_base.settings, "ZOHO_MEETING_ENABLED", False)
    assert "ZohoMeeting" not in zoho_base.ZohoOAuth().get_auth_url(state="s")


def test_a_saved_connection_says_whether_it_can_make_meeting_rooms():
    assert zoho_base.has_meeting_scope("ZohoCalendar.event.ALL,ZohoMeeting.meeting.ALL")
    assert not zoho_base.has_meeting_scope("ZohoCalendar.event.ALL,ZohoCliq.Users.READ")
    assert not zoho_base.has_meeting_scope(None)


# ---------------------------------------------------------------- booking through the assistant
def _book(monkeypatch, *, zoho_answer):
    """Run the real _book_provider_event against a fake Zoho calendar."""
    seen: dict = {}

    async def cal_uid(token):
        return "cal-1"

    async def create_full(**kw):
        seen["conference"] = kw.get("conference")
        return zoho_answer

    monkeypatch.setattr(ZohoCalendar, "get_default_calendar_uid", staticmethod(cal_uid))
    monkeypatch.setattr(ZohoCalendar, "create_event_full", staticmethod(create_full))
    ids = asyncio.run(a._book_provider_event(
        None, "org", "boss@x.test", "tok", False, "Asia/Kolkata",
        {"date": "2099-01-05", "start": "09:00", "end": "09:30"}, "Plan", "", ["boss@x.test", "guest@x.test"], {}))
    return ids, seen


def test_a_booking_asks_for_the_room_and_keeps_its_links(monkeypatch):
    ids, seen = _book(monkeypatch, zoho_answer={"uid": "evt-1", "join_link": "https://meet.zoho.com/aaa-bbb-ccc", "start_link": ""})
    assert seen["conference"] is True
    assert ids["zoho"] == "evt-1"
    assert ids["meeting_link"] == "https://meet.zoho.com/aaa-bbb-ccc"


def test_a_booking_with_no_room_still_counts_as_booked(monkeypatch):
    ids, _ = _book(monkeypatch, zoho_answer={"uid": "evt-2", "join_link": "", "start_link": ""})
    assert ids["zoho"] == "evt-2" and "meeting_link" not in ids


def test_the_saved_meeting_and_the_notification_carry_the_room_link(offline_db, monkeypatch):
    """The whole booking with a calendar that hands out a room: reply, saved meeting and notification all carry it."""
    from tests.test_booking_confirmation import DAY
    import app.core.notification_service as ns
    import app.core.providers as providers
    from datetime import datetime, timedelta
    sent: list = []
    room = "https://meet.zoho.com/room-123"

    async def provider_token(db, user_id):
        return ("zoho", "tok")

    async def no_token(db, email, org_id):
        return None

    async def no_busy(*args, **kwargs):
        return []

    async def book_event(*args, **kwargs):
        return {"zoho": "evt-9", "meeting_link": room}

    async def deliver(*args, **kwargs):
        sent.append(kwargs)

    monkeypatch.setattr(providers, "get_provider_token", provider_token)
    monkeypatch.setattr(providers, "resolve_token_for_email", no_token)
    monkeypatch.setattr(a, "_collect_busy_blocks", no_busy)
    monkeypatch.setattr(a, "_book_provider_event", book_event)
    monkeypatch.setattr(ns, "create_and_deliver", deliver)

    async def go():
        result = await a.handle_meeting_booking(
            {"attendee_names": [offline_db.emp], "date": DAY, "title": "Sync", "duration_minutes": 30,
             "preferred_time": "10:00", "confirmed": True}, offline_db.db, offline_db.org, offline_db.owner_email)
        await asyncio.sleep(0)      # let the notification tasks run
        return result

    result = asyncio.run(go())
    assert result["booked"] is True
    assert result["meeting_link"] == room and room in result["message"]
    assert offline_db.db.meetings.find_one({"title": "Sync"})["meeting_link"] == room
    assert sent and all(s.get("link") == room and room in s["message"] for s in sent)
