"""The link people click to join a booked meeting.

Zoho (Zoho Meeting) and Google (Google Meet) each put it in a different place in an event, so every read of it goes
through here. A calendar answer that carries no link gives back an empty string, never an error."""
import re
from typing import Any
from urllib.parse import parse_qs, urlparse

_ZOHO_URL = re.compile(r"https://(?:meet|meeting)\.zoho\.[a-z.]+/[^\s\"'<>]+", re.IGNORECASE)


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def zoho_join_link(link: str) -> str:
    """Zoho's answer to "add a meeting" names the HOST's start page (.../meeting/meeting-start?key=123). Guests join at
    /join?key=123 on the same site, so rebuild that; any other address is already a join address and stays as it is."""
    link = _text(link)
    if not link:
        return ""
    parts = urlparse(link)
    key = (parse_qs(parts.query).get("key") or [""])[0]
    if key and "meeting-start" in parts.path:
        return f"{parts.scheme}://{parts.netloc}/join?key={key}"
    return link


def zoho_links(event: dict) -> dict[str, str]:
    """{"join": ..., "start": ...} from one Zoho calendar event (a create answer or a read). Both are "" when it has none."""
    if not isinstance(event, dict):
        return {"join": "", "start": ""}
    found = ""
    for outer, inner in (("conference_data", "meeting_link"), ("app_data", "meetinglink")):
        block = event.get(outer)
        data = (block.get("meetingdata") if isinstance(block, dict) else None) or {}
        found = _text(data.get(inner)) if isinstance(data, dict) else ""
        if found:
            break
    if not found:                                    # a meeting added in Zoho's own page is also written into the place and notes
        for field in ("location", "url", "description", "richtext_description"):
            match = _ZOHO_URL.search(_text(event.get(field)))
            if match:
                found = match.group(0).rstrip(".,)")
                break
    if not found:
        return {"join": "", "start": ""}
    is_start = "meeting-start" in found
    return {"join": zoho_join_link(found), "start": found if is_start else ""}


def google_meet_link(event: dict) -> str:
    """The Google Meet address of one Google calendar event ("" when it has none)."""
    if not isinstance(event, dict):
        return ""
    link = _text(event.get("hangoutLink"))
    if link:
        return link
    conf = event.get("conferenceData")
    for entry in (conf.get("entryPoints") if isinstance(conf, dict) else None) or []:
        if isinstance(entry, dict) and entry.get("entryPointType") == "video" and _text(entry.get("uri")):
            return _text(entry["uri"])
    return ""
