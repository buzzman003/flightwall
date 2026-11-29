"""Airbnb support notices reduced to generic, date-only rows on the host."""
from datetime import datetime, timedelta, timezone
from email.utils import getaddresses
import re
from zoneinfo import ZoneInfo

from .messages import GmailClient, MessageError, _address


# Support-specific addresses listed at https://www.airbnb.com/help/article/971.
SUPPORT_DOMAINS = frozenset({
    "support-email.airbnb.com", "supportmessaging.airbnb.com",
    "email-support.airbnb.com", "airbnb.zendesk.com",
})
SUPPORT_QUERY = "{" + " ".join(f"from:({domain})" for domain in sorted(SUPPORT_DOMAINS)) + "}"
MAX_NOTICES = 12


def _verified_support_sender(headers):
    if not isinstance(headers, list):
        return False
    sender_headers = []
    auth_results = []
    for header in headers:
        if not isinstance(header, dict) or not isinstance(header.get("name"), str):
            continue
        name = header["name"].casefold()
        if name == "from":
            sender_headers.append(header.get("value"))
        elif name == "authentication-results":
            auth_results.append(header.get("value"))
    if (len(sender_headers) != 1 or not isinstance(sender_headers[0], str)
            or len(sender_headers[0]) > 2048 or not auth_results):
        return False
    senders = getaddresses(sender_headers)
    if len(senders) != 1:
        return False
    try:
        domain = _address(senders[0][1]).rsplit("@", 1)[1]
    except MessageError:
        return False
    if domain not in SUPPORT_DOMAINS:
        return False
    # Trust only the first result Gmail adds, never a lower header from a
    # forwarded message or an arbitrary apparent pass elsewhere in the text.
    current = auth_results[0]
    if (not isinstance(current, str) or len(current) > 8192
            or not re.match(r"^\s*mx\.google\.com\s*;", current, re.I)):
        return False
    dmarc = [record for record in current.split(";") if re.match(r"\s*dmarc=", record, re.I)]
    return (len(dmarc) == 1 and re.match(r"\s*dmarc=pass\b", dmarc[0], re.I) is not None
            and re.search(r"\bheader\.from=" + re.escape(domain) + r"(?=\s|$)", dmarc[0], re.I) is not None)


def _notice_day(message, identifier, start, now, zone):
    labels = message.get("labelIds")
    if (message.get("id") != identifier or not isinstance(labels, list) or "UNREAD" not in labels
            or any(label in labels for label in ("SENT", "DRAFT", "SPAM", "TRASH"))):
        return None
    timestamp = message.get("internalDate")
    if not isinstance(timestamp, str) or not re.fullmatch(r"[0-9]{1,16}", timestamp):
        return None
    try:
        received = datetime.fromtimestamp(int(timestamp) / 1000, timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None
    payload = message.get("payload")
    if (start <= received <= now and isinstance(payload, dict)
            and _verified_support_sender(payload.get("headers"))):
        return received.astimezone(zone).date().isoformat()
    return None


def fetch_airbnb_support(account_dir, now, timezone_name):
    """Return recent unread support dates without retrieving mail text."""
    zone = ZoneInfo(timezone_name)
    start = now - timedelta(days=7)
    query = (f"after:{int(start.timestamp())} before:{int(now.timestamp()) + 1} "
             f"-in:sent -in:drafts -in:spam -in:trash {SUPPORT_QUERY}")
    client = GmailClient(account_dir)
    summaries = client.api("/messages", {"q": query, "labelIds": ["UNREAD"],
                                          "maxResults": MAX_NOTICES, "fields": "messages(id)"}).get("messages", [])
    if not isinstance(summaries, list):
        raise MessageError("Gmail returned an invalid support notice list.")
    dates, seen = set(), set()
    for summary in summaries[:MAX_NOTICES]:
        identifier = summary.get("id") if isinstance(summary, dict) else None
        if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", identifier) or identifier in seen:
            continue
        seen.add(identifier)
        message = client.api("/messages/" + identifier, {"format": "metadata",
                             "metadataHeaders": ["From", "Authentication-Results"],
                             "fields": "id,labelIds,internalDate,payload(headers)"})
        day = _notice_day(message, identifier, start, now, zone)
        if day:
            dates.add(day)
    return [{"date": day, "kind": "support", "platform": "Airbnb"} for day in sorted(dates, reverse=True)]
