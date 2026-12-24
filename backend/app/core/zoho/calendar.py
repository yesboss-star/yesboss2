import logging

import httpx

from ..config import settings

logger = logging.getLogger("yesboss.zoho.calendar")


class ZohoCalendar:
    @staticmethod
    async def list_calendars(user_token: str) -> list[dict]:
        url = f"{settings.ZOHO_CALENDAR_API_URL}/calendars"
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.get(
                    url,
                    headers={"Authorization": f"Zoho-oauthtoken {user_token}"},
                )
                logger.info("List calendars response: status=%s for url=%s", resp.status_code, url)
                if resp.status_code == 200:
                    data = resp.json()
                    logger.info("Calendar API response keys: %s", list(data.keys()) if isinstance(data, dict) else type(data).__name__)
                    if isinstance(data, list):
                        logger.info("Calendar API returned a list — using directly")
                        return data
                    calendars = data.get("calendars") or data.get("data") or []
                    if not calendars:
                        logger.warning("No calendars found in response: %s", str(data)[:500])
                    return calendars
                else:
                    logger.warning("List calendars failed: %s %s", resp.status_code, resp.text)
        except Exception as e:
            logger.warning("List calendars error: %s", e)
        return []

    @staticmethod
    async def get_default_calendar_uid(user_token: str) -> str | None:
        calendars = await ZohoCalendar.list_calendars(user_token)
        logger.info("get_default_calendar_uid: found %s calendars", len(calendars))
        for cal in calendars:
            if cal.get("isdefault") or cal.get("type") == 0:
                uid = cal.get("uid") or cal.get("calendar_id") or cal.get("id")
                logger.info("Found default calendar: uid=%s", uid)
                return uid
        if calendars:
            uid = calendars[0].get("uid") or calendars[0].get("calendar_id") or calendars[0].get("id")
            logger.info("Using first calendar: uid=%s", uid)
            return uid
        logger.warning("No calendars found at all")
        return None

    @staticmethod
    async def get_events(
        user_token: str, calendar_uid: str, range_start: str, range_end: str
    ) -> list[dict]:
        import json
        range_param = json.dumps({"start": range_start, "end": range_end})
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.get(
                    f"{settings.ZOHO_CALENDAR_API_URL}/calendars/{calendar_uid}/events",
                    params={"range": range_param},
                    headers={"Authorization": f"Zoho-oauthtoken {user_token}"},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    return data.get("events", []) if isinstance(data, dict) else data
        except Exception as e:
            logger.warning("Get events error: %s", e)
        return []

    @staticmethod
    async def get_event(user_token: str, calendar_uid: str, event_uid: str) -> dict | None:
        """One event with its full guest list. The events *list* only carries the signed-in person's own guest entry,
        so the full list of who is invited has to be asked for event by event."""
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.get(
                    f"{settings.ZOHO_CALENDAR_API_URL}/calendars/{calendar_uid}/events/{event_uid}",
                    headers={"Authorization": f"Zoho-oauthtoken {user_token}"},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    events = data.get("events") if isinstance(data, dict) else None
                    if isinstance(events, list) and events:
                        return events[0]
                    return data if isinstance(data, dict) else None
                logger.info("get_event: status=%s", resp.status_code)
        except Exception as e:
            logger.warning("Get event error: %s", e)
        return None

    @staticmethod
    async def check_freebusy(
        user_token: str, email: str, start: str, end: str, strict: bool = False
    ) -> list[dict] | None:
        """Busy blocks of one person. A failed lookup is an empty list, which looks the same as a free day;
        with strict=True it is None instead, so the caller can say the calendar could not be checked."""
        url = f"{settings.ZOHO_CALENDAR_API_URL}/calendars/freebusy"
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.get(
                    url,
                    params={"uemail": email, "sdate": start, "edate": end},
                    headers={"Authorization": f"Zoho-oauthtoken {user_token}"},
                )
                logger.info("freebusy: status=%s for email=%s", resp.status_code, email)
                if resp.status_code == 200:
                    data = resp.json()
                    logger.info("freebusy: response keys=%s", list(data.keys()) if isinstance(data, dict) else type(data).__name__)
                    # Try different response formats
                    fb = data.get("freebusy") if isinstance(data, dict) else None
                    if fb is None and isinstance(data, dict):
                        fb = data.get("data") or data.get("result")
                    if isinstance(fb, list):
                        return fb
                    if fb is None and isinstance(data, dict):
                        return []   # a day with nothing on it carries no list at all
                    logger.warning("freebusy: unexpected format: %s", str(data)[:500])
                else:
                    logger.warning("freebusy: non-200: %s %s", resp.status_code, resp.text)
        except Exception as e:
            logger.warning("Free/busy error: %s", e)
        return None if strict else []

    @staticmethod
    async def create_event(
        user_token: str,
        calendar_uid: str,
        title: str,
        description: str,
        start_dt: str,
        end_dt: str,
        timezone: str,
        attendees: list[dict[str, str]],
        conference: bool = False,
    ) -> str | None:
        made = await ZohoCalendar.create_event_full(
            user_token, calendar_uid, title, description, start_dt, end_dt, timezone, attendees, conference)
        return made["uid"] if made else None

    @staticmethod
    async def create_event_full(
        user_token: str,
        calendar_uid: str,
        title: str,
        description: str,
        start_dt: str,
        end_dt: str,
        timezone: str,
        attendees: list[dict[str, str]],
        conference: bool = False,
    ) -> dict | None:
        """Create the event. Returns {"uid", "join_link", "start_link"} or None when Zoho did not take it.

        conference=True asks Zoho to attach a Zoho Meeting (video room); Zoho then writes the join link into the invitation
        mail itself. A connection made before Zoho Meeting permission was asked for is refused that option, so the event is
        created again without it: the meeting is still booked, only without a room."""
        import json
        from ..meeting_links import zoho_links
        eventdata: dict = {
            "title": title,
            "dateandtime": {
                "timezone": timezone,
                "start": start_dt,
                "end": end_dt,
            },
            "reminders": [{"action": "popup", "minutes": -10}],
        }
        # Zoho refuses a null description and an empty attendee list (it wants 1 to 50), so send each only when it has something
        if description:
            eventdata["richtext_description"] = description
        if attendees:
            eventdata["attendees"] = [{"email": a["email"], "status": "NEEDS-ACTION"} for a in attendees]
        attempts = [True, False] if conference else [False]
        for with_room in attempts:
            payload = {**eventdata, "conference": "zmeeting"} if with_room else eventdata
            try:
                async with httpx.AsyncClient(timeout=30) as client:
                    resp = await client.post(
                        f"{settings.ZOHO_CALENDAR_API_URL}/calendars/{calendar_uid}/events",
                        params={"eventdata": json.dumps(payload)},
                        headers={"Authorization": f"Zoho-oauthtoken {user_token}"},
                    )
                    if resp.status_code in (200, 201):
                        data = resp.json()
                        ev = (data.get("events") or [{}])[0] if isinstance(data, dict) else {}
                        uid = ev.get("uid") if isinstance(ev, dict) else None
                        if not uid:
                            return None
                        links = zoho_links(ev) if with_room else {"join": "", "start": ""}
                        if with_room:
                            logger.info("Zoho Meeting asked for: join link %s", "found" if links["join"] else
                                        f"NOT in Zoho's answer (event keys: {sorted(ev)})")
                        return {"uid": uid, "join_link": links["join"], "start_link": links["start"]}
                    logger.warning("Create event failed%s: %s %s", " (with Zoho Meeting)" if with_room else "", resp.status_code, resp.text)
            except Exception as e:
                logger.warning("Create event error: %s", e)
        return None

    @staticmethod
    async def delete_event(user_token: str, calendar_uid: str, event_id: str) -> bool:
        headers = {"Authorization": f"Zoho-oauthtoken {user_token}"}
        url = f"{settings.ZOHO_CALENDAR_API_URL}/calendars/{calendar_uid}/events/{event_id}"
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                # Zoho answers a delete with 400 unless it carries the event's current etag, so read that first.
                # (Without it every cancel failed quietly and the event stayed on the calendar, invites included.)
                etag = None
                got = await client.get(url, headers=headers)
                if got.status_code == 200:
                    data = got.json()
                    events = data.get("events") if isinstance(data, dict) else None
                    etag = (events or [{}])[0].get("etag")
                resp = await client.delete(url, headers={**headers, **({"etag": str(etag)} if etag else {})})
                if resp.status_code in (200, 204):
                    return True
                logger.warning("Delete event failed: %s %s", resp.status_code, resp.text)
        except Exception as e:
            logger.warning("delete_event error: %s", e)
        return False



def parse_stamp(value: str, default_tz):
    """A Zoho calendar time such as 20261209T043000Z (UTC), 20261209T100000+0530 or 20261209T100000 (the person's own
    time zone) as an aware datetime. Zoho answers free/busy in UTC with a trailing Z; reading it as a plain local time
    failed on that Z, so every busy block was dropped and any time looked free."""
    import re
    from datetime import UTC, datetime, timedelta, timezone

    found = re.match(r"^(\d{8})T?(\d{6})(Z|[+-]\d{4})?$", (value or "").strip())
    if not found:
        return None
    naive = datetime.strptime(found.group(1) + found.group(2), "%Y%m%d%H%M%S")
    zone = found.group(3)
    if zone == "Z":
        return naive.replace(tzinfo=UTC)
    if zone:
        offset = timedelta(hours=int(zone[1:3]), minutes=int(zone[3:5]))
        return naive.replace(tzinfo=timezone(offset if zone[0] == "+" else -offset))
    return naive.replace(tzinfo=default_tz)
