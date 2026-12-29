"""'Send a Cliq message to Vinay: the report is ready' typed in Let's Talk is sent straight away, as that person.

There is no confirmation step, so this is deliberately strict:

* Only the person's own typed message is read, and only when it STARTS as an order to send. No AI decides to send,
  and nothing found in a document, a CRM record or an earlier answer can cause a message.
* The words sent are the person's own.
* Every recipient must be exactly one person in the same company. If any name is unknown or shared, nothing is sent.
* It goes from the sender's own chat account or not at all: never from the bot.
"""
from __future__ import annotations

import re
import time
from typing import Any

from bson import ObjectId

from .channel_router import send_personal_chat

MAX_CHARS = 4000
REPEAT_SECONDS = 30

_START = r"^\s*(?:(?:hey|hi|ok|okay)[,\s]+)?(?:(?:please|pls|kindly)\s+)?(?:(?:can|could|will)\s+you\s+(?:please\s+)?)?"
_CLIQ = r"(?:zoho\s+)?cliq"
_MSG = r"(?:message|msg|text|ping)"
_ON = rf"(?:on|in|via|through)\s+{_CLIQ}"
# Words that can only be meant as a chat message, so no "msg" or "cliq" is needed with them.
_GREET = r"(?:hi+|hello+|hey+|good\s+(?:morning|afternoon|evening|night)|thanks|thank\s+you)"


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(_START + pattern, re.IGNORECASE | re.DOTALL)


# Each gives "rest" (recipient then words), or "who" and "rest" separately.
_PATTERNS = [
    # send a (cliq) message (on cliq) to Vinay ...
    _rx(rf"send\s+(?:(?:a|an|the|one)\s+)?(?:(?:{_CLIQ}|chat)\s+)?{_MSG}\s+(?:{_ON}\s+)?to\s+(?P<rest>.+)$"),
    # send Vinay a cliq message ... / send Vinay a message on cliq ...
    _rx(rf"send\s+(?P<who>[^:]{{1,80}}?)\s+(?:a\s+)?(?:{_CLIQ}\s+{_MSG}|{_MSG}\s+{_ON})(?P<rest>\W.*|)$"),
    # message / tell Vinay on cliq ...
    _rx(rf"(?:message|msg|ping|dm|tell)\s+(?P<who>[^:]{{1,80}}?)\s+{_ON}(?P<rest>\W.*|)$"),
    # cliq Vinay: ...
    _rx(rf"{_CLIQ}\s+(?:{_MSG}\s+)?(?:to\s+)?(?P<rest>.+)$"),
    # Vinay ko cliq pe msg bhejo ki ...
    _rx(rf"(?P<who>[^:]{{1,80}}?)\s+ko\s+(?:{_CLIQ}\s+(?:pe\s+|par\s+)?)?{_MSG}\s+(?:bhejo|bhej\s*do|bhejdo|karo|kar\s*do)(?P<rest>\W.*|)$"),
]
_WORDS_FIRST = [
    # send <words> to Vinay on cliq / send <words> on cliq to Vinay
    _rx(rf"send\s+(?P<rest>.+?)\s+to\s+(?P<who>[^:]{{1,80}}?)\s+{_ON}\s*[.!]?\s*$"),
    _rx(rf"send\s+(?P<rest>.+?)\s+{_ON}\s+to\s+(?P<who>[^:]{{1,80}}?)\s*[.!]?\s*$"),
    # send hi to Vinay / Vinay ko hi bhej do
    _rx(rf"send\s+(?P<rest>{_GREET})\s+to\s+(?P<who>[^:]{{1,80}}?)\s*[.!]?\s*$"),
    _rx(rf"(?P<who>[^:]{{1,80}}?)\s+ko\s+(?P<rest>{_GREET})\s+(?:bhejo|bhej\s*do|bhejdo)\s*[.!]?\s*$"),
]
# msg Vinay hi / message Vinay: ... (recipient and words still together)
_SHORT = _rx(r"(?P<verb>message|msg|ping|dm)\s+(?:to\s+)?(?!(?:me|us)\b)(?P<rest>.+)$")
# Reads as an order to send a chat message, though none of the forms above fits. It must not reach the AI,
# which could answer as if it had sent it.
_UNCLEAR = [
    _rx(rf"send\b(?![^:]*\b(?:e-?mail|mail|whatsapp|sms)\b)[^:]*\b(?:{_MSG}|{_CLIQ})\b.*$"),
    _rx(rf"(?![^:]*\b(?:e-?mail|mail|whatsapp|sms)\b)[^:]*\bko\b[^:]*\b(?:{_MSG}|{_CLIQ})\b[^:]*\bbhej.*$"),
]
EXAMPLE = "Send a Cliq message to <name>: <your message>"
AI_RULE = f"""

## SENDING MESSAGES
You cannot send anything: no Cliq or chat message and no email. Never say or imply that you sent, are sending or
will send one, even if the person asks or says yes. To send a Cliq message they must type: {EXAMPLE}"""

_recent: dict[tuple[str, str, str], float] = {}


def _norm(value: Any) -> str:
    return " ".join(str(value or "").lower().split())


def people(db: Any, org_id: str) -> dict[str, str]:
    """email -> name of everyone in the company now (org chart, accounts and owners)."""
    found: dict[str, str] = {}

    def add(email: Any, name: Any = "") -> None:
        email = str(email or "").strip().lower()
        if "@" in email and (name or email not in found):
            found[email] = str(name or "").strip() or found.get(email) or email.split("@")[0]

    for m in db.org_chart_members.find({"organization_id": org_id}):
        add(m.get("email"), m.get("full_name") or m.get("name"))
    for u in db.users.find({"organization_id": org_id}):
        add(u.get("email"), found.get(str(u.get("email") or "").lower()) or u.get("full_name") or u.get("name") or u.get("display_name"))
    org = db.organizations.find_one({"_id": ObjectId(org_id)}) if ObjectId.is_valid(str(org_id)) else None
    for owner in [(org or {}).get("owner_id"), (org or {}).get("owner_email"), *((org or {}).get("co_owners") or [])]:
        if isinstance(owner, str) and owner:
            u = db.users.find_one({"$or": [{"uid": owner}, {"email": owner}]}) or {}
            add(u.get("email") or owner, found.get(str(u.get("email") or owner).lower()) or u.get("full_name") or u.get("name"))
    return found


def _keys(directory: dict[str, str], me: str = "") -> dict[str, set[str]]:
    """What can be typed -> who it can mean. A full name beats someone else's first name, and the sender's own
    account never makes another person's name doubtful."""
    keys: dict[str, set[str]] = {}
    full: dict[str, set[str]] = {}
    for email, name in directory.items():
        full.setdefault(_norm(name), set()).add(email)
        for key in {_norm(name).split(" ")[0], email, email.split("@")[0]}:
            if key:
                keys.setdefault(key, set()).add(email)
    keys.update({k: v for k, v in full.items() if k})
    mine = _norm(directory.get(me))
    for key, hits in keys.items():
        if me in hits and len(hits) > 1 and key != mine:
            keys[key] = hits - {me}
    return keys


def _take_names(text: str, directory: dict[str, str], me: str = "") -> tuple[list[str], str, str]:
    """The people named at the start of `text`: (emails, what follows, problem)."""
    keys = _keys(directory, me)
    surnames = {w for n in directory.values() for w in _norm(n).split(" ")[1:]}
    found: list[str] = []
    rest = text.strip()
    while True:
        rest = rest.lstrip("@ ")
        match = None
        for key in sorted(keys, key=len, reverse=True):
            pattern = r"\s+".join(map(re.escape, key.split(" ")))
            match = re.match(rf"{pattern}(?![\w@]|\.\w)", rest, re.IGNORECASE)
            if match:
                break
        if not match:
            word = re.split(r"[\s,:]", rest, maxsplit=1)[0] if rest else ""
            return found, rest, "" if found else f"I couldn't find \"{word}\" in your company."
        hits = keys[key]
        if len(hits) > 1:
            choices = ", ".join(f"{directory[e]} ({e})" for e in sorted(hits))
            return found, rest, f"More than one person matches \"{match.group(0)}\": {choices}. Use the full name or email."
        email = next(iter(hits))
        after = rest[match.end():]
        following = re.match(r"\s+([^\W\d_]+)", after)
        if following and following.group(1).lower() in surnames and following.group(1).lower() not in _norm(directory[email]).split(" "):
            return found, rest, f"I'm not sure you mean {directory[email]}. Put a colon after the name, or use their full name."
        if email not in found:
            found.append(email)
        joined = re.match(r"\s*(?:,|&|\band\b|\baur\b)\s*@?", after, re.IGNORECASE)
        if joined and any(re.match(rf"{re.escape(k)}(?!\w)", after[joined.end():], re.IGNORECASE) for k in keys):
            rest = after[joined.end():]
            continue
        # "Vinay and Rahul: …" or "Vinay, Rahul: …" with Rahul unknown: never send to only some of those named
        verb_next = joined and re.match(r"(?:just\s+)?(?:say|tell|ask|remind)\b", after[joined.end():], re.IGNORECASE)
        if joined and not verb_next and (joined.group(0).strip(" @") != "," or re.match(r"[^:\n]{0,40}:", after[joined.end():])):
            return found, rest, "I couldn't tell who else you mean. Use full names, then a colon, then the message."
        return found, after, ""


def _words(text: str) -> str:
    text = re.sub(rf"^\s*{_ON}(?![\w])", "", text or "", flags=re.IGNORECASE)  # "... to Vinay on cliq: hello"
    words = text
    if not re.match(r"\s*[:\"“]", words):  # after a colon or a quote every word is the person's message
        words = re.sub(r"^\s*[,\-–—]*\s*(?:(?:just|and)\s+)*(?:(?:say|saying|tell\s+(?:him|her|them))\b\s*)?",
                       "", words, flags=re.IGNORECASE) if re.match(
            r"\s*[,\-–—]*\s*(?:(?:just|and)\s+)*(?:say|saying|tell\s+(?:him|her|them))\b", words, re.IGNORECASE) else words
    words = re.sub(r"^\s*(?:[:,\-–—]+\s*)?(?:(?:that|ki)\b\s*[:,]?\s*)?", "", words, flags=re.IGNORECASE).strip()
    if len(words) > 1 and words[0] in "\"'“‘" and words[-1] in "\"'”’":
        words = words[1:-1].strip()
    return words


def parse(text: str) -> tuple[str, str] | None:
    """(recipient part, words part) when the message is an order to send a chat message, else None.
    The recipient part is "" when both are still together in the second value."""
    for pattern in _WORDS_FIRST:
        match = pattern.match(text or "")
        if match and not re.match(rf"(?:a\s+|an\s+|the\s+)?(?:{_CLIQ}\s+)?{_MSG}\b", match.group("rest"), re.IGNORECASE):
            return match.group("who"), match.group("rest")
    for pattern in _PATTERNS:
        match = pattern.match(text or "")
        if match:
            return (match.groupdict().get("who") or ""), match.group("rest")
    match = _SHORT.match(text or "")
    return ("", match.group("rest")) if match else None


def is_order(text: str) -> bool:
    return parse(text) is not None or any(p.match(text or "") for p in _UNCLEAR)


async def reply_if_chat_send(db: Any, org_id: str, sender_uid: str, sender_email: str, text: str) -> str | None:
    """Send the message and say what happened. None when the text is not an order to send."""
    if not is_order(text):
        return None
    order = parse(text)
    if order is None:
        return f"Nothing was sent. I couldn't tell who to send it to or what to say. Write it like this: \"{EXAMPLE}\""
    who, rest = order
    me = (sender_email or "").strip().lower()
    directory = people(db, org_id)
    if who:
        emails, left, problem = _take_names(who, directory, me)
        if not problem and left.strip(" .,"):
            problem = f"I couldn't find \"{left.strip(' .,')}\" in your company."
        words = _words(rest)
    else:
        emails, left, problem = _take_names(rest, directory, me)
        words = _words(left)
        short = _SHORT.match(text)
        if short and short.group("verb").lower() == "message" and not emails:
            return None  # "Message from the client …" is about a message, not an order
    if problem:
        return f"Nothing was sent. {problem}"
    emails = [e for e in emails if e != me]
    if not emails:
        return "Nothing was sent. That is your own account: name someone else."
    example = f"Send a Cliq message to {directory[emails[0]]}: the report is ready"
    # "send that to …", "send the report to …" and "… and ask them to …" name the message instead of giving it
    if not words or re.match(r"(?:about|regarding|to\s+(?:remind|ask|tell)|and\s+(?:ask|remind|tell)|for)\b", words, re.IGNORECASE) \
            or re.fullmatch(r"(?:it|that|this|same|the same|(?:the|that|this|my)\s+\w+)[.!]?", words, re.IGNORECASE):
        return f"Nothing was sent. Write the exact words to send, for example: \"{example}\""
    if len(words) > MAX_CHARS:
        return "Nothing was sent. That message is too long for one chat message."

    sent, failed, repeated = [], [], []
    for email in emails:
        key = (sender_uid, email, words)
        if time.monotonic() - _recent.get(key, -REPEAT_SECONDS) < REPEAT_SECONDS:
            repeated.append(directory[email])
            continue
        result = await send_personal_chat(db, sender_uid, email, words)
        if result is None:
            failed.append(f"{directory[email]} ({email})")
            continue
        _recent[key] = time.monotonic()
        app = "Google Chat" if result.get("provider") == "google" else "Cliq"
        sent.append(f"{directory[email]} ({email}) on {app}")

    lines = []
    if sent:
        lines.append(f"Sent from your account to {', '.join(sent)}:\n\n“" + words + "”")
    if repeated:
        lines.append(f"Already sent to {', '.join(repeated)} a moment ago, so I did not send it twice.")
    if failed:
        lines.append(f"Could not send to {', '.join(failed)}. Check that your Zoho account is connected (Profile, "
                     "Integrations; reconnect once if it was connected long ago) and that they are on your Cliq.")
    return "\n\n".join(lines)
