"""Read the latest reviewed public participation notices from private local storage."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
from unicodedata import category
from urllib.parse import urlsplit

from .config import private_json
from .echo_timers import read_private_exchange_bytes


FILE = "civic-alerts.json"
MAX_BYTES = 64 * 1024
MAX_ALERTS = 12
MAX_AGE = timedelta(hours=36)
CLOCK_SKEW = timedelta(minutes=1)
OFFICIAL_HOSTS = {
    "Fort Walton Beach": frozenset({
        "fwb.org", "www.fwb.org", "fortwaltonbeachcityfl.iqm2.com",
    }),
    "Destin": frozenset({
        "cityofdestin.com", "www.cityofdestin.com",
        "destinfl.portal.civicclerk.com", "destinfl.api.civicclerk.com",
    }),
    "Okaloosa County": frozenset({
        "myokaloosa.gov", "www.myokaloosa.gov", "myokaloosa.com", "www.myokaloosa.com",
        "okaloosacountyfl.iqm2.com", "alertokaloosa.com", "www.alertokaloosa.com",
    }),
}
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,79}", re.ASCII)
_INSTANT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:\d{2})", re.ASCII)
_REQUIRED = {"id", "jurisdiction", "title", "summary", "source_url"}
_OPTIONAL = {"meeting_at", "venue", "comment_deadline", "comment_url"}


def _stamp(value):
    if not isinstance(value, str) or not _INSTANT.fullmatch(value):
        raise ValueError("Council notices require timestamps with a timezone offset")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError("Council notice timestamp is invalid") from None


def _plain(value, limit):
    if (not isinstance(value, str) or not 0 < len(value) <= limit
            or any(category(char).startswith("C") for char in value)
            or not (clean := " ".join(value.split()))):
        raise ValueError("Council notice text is invalid or too long")
    return clean


def _official_url(value, jurisdiction):
    if (not isinstance(value, str) or not 0 < len(value) <= 512
            or not value.isascii() or any(not 32 < ord(char) < 127 for char in value)
            or "\\" in value):
        raise ValueError("Council notice links must use an official HTTPS address")
    parts = urlsplit(value)
    if (parts.scheme != "https" or parts.hostname not in OFFICIAL_HOSTS[jurisdiction]
            or parts.netloc.lower() != parts.hostname):
        raise ValueError("Council notice links must use an official HTTPS address")
    return value


def _row(value):
    if not isinstance(value, dict) or not _REQUIRED <= value.keys() <= _REQUIRED | _OPTIONAL:
        raise ValueError("Council notice fields are invalid")
    event_id, jurisdiction = value["id"], value["jurisdiction"]
    if (not isinstance(event_id, str) or not _ID.fullmatch(event_id)
            or not isinstance(jurisdiction, str) or jurisdiction not in OFFICIAL_HOSTS):
        raise ValueError("Council notice ID or jurisdiction is invalid")
    row = {"id": event_id, "jurisdiction": jurisdiction, "title": _plain(value["title"], 100),
           "summary": _plain(value["summary"], 150), "source_url": _official_url(value["source_url"], jurisdiction)}
    meeting_at, venue = value.get("meeting_at"), value.get("venue")
    deadline, comment_url = value.get("comment_deadline"), value.get("comment_url")
    if (meeting_at is None) != (venue is None) or deadline is not None and comment_url is None:
        raise ValueError("A meeting needs a date and venue, and a comment deadline needs its official link")
    if meeting_at is None and deadline is None:
        raise ValueError("Provide an upcoming public meeting or a deadline for submitting public comment")
    if meeting_at is not None:
        row.update(meeting_at=_stamp(meeting_at).isoformat(), venue=_plain(venue, 130))
    if deadline is not None:
        row["comment_deadline"] = _stamp(deadline).isoformat()
    if comment_url is not None:
        row["comment_url"] = _official_url(comment_url, jurisdiction)
    return row


def _unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Council alert JSON has duplicate fields")
    return result


def parse_submission(raw):
    """Validate a bounded snapshot provided on the local command's stdin."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_BYTES:
        raise ValueError("Provide a council alert JSON snapshot under 64 KiB")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError):
        raise ValueError("Council alert snapshot must contain valid UTF-8 JSON") from None
    if (not isinstance(value, dict) or set(value) != {"schema", "verified_at", "alerts"}
            or type(value["schema"]) is not int or value["schema"] != 1
            or not isinstance(value["alerts"], list) or len(value["alerts"]) > MAX_ALERTS):
        raise ValueError("Use council alert snapshot schema 1 with at most 12 items")
    verified = _stamp(value["verified_at"])
    alerts = [_row(row) for row in value["alerts"]]
    if len({row["id"] for row in alerts}) != len(alerts):
        raise ValueError("Council notices must have distinct IDs")
    result = {"schema": 1, "verified_at": verified.isoformat(), "alerts": alerts}
    if len(json.dumps(result, indent=2).encode("ascii")) >= MAX_BYTES:
        raise ValueError("Council alert snapshot exceeds its storage bound")
    return result


def visible_alerts(rows, now):
    """Keep upcoming participation paths and sort by the first opportunity."""
    if not isinstance(rows, list):
        return []
    ordered = []
    for original in rows[:MAX_ALERTS]:
        if not isinstance(original, dict) or not all(
            isinstance(original.get(key), str) and original[key] for key in _REQUIRED
        ):
            continue
        row = dict(original)
        try:
            if "valid_until" in row and now >= _stamp(row["valid_until"]):
                continue
            meeting = _stamp(row["meeting_at"]) if row.get("meeting_at") else None
            deadline = _stamp(row["comment_deadline"]) if row.get("comment_deadline") else None
            if meeting and not (isinstance(row.get("venue"), str) and row["venue"]):
                continue
            if deadline and not (isinstance(row.get("comment_url"), str) and row["comment_url"]):
                continue
            if meeting is not None and meeting <= now:
                meeting = None
                row.pop("meeting_at")
                row.pop("venue", None)
            if deadline is not None and deadline <= now:
                deadline = None
                row.pop("comment_deadline")
                row.pop("comment_url", None)
            future = [stamp for stamp in (meeting, deadline) if stamp is not None]
            if future:
                ordered.append((min(future), row["id"], row))
        except (ValueError, TypeError, KeyError, OverflowError):
            continue
    ordered.sort(key=lambda entry: entry[:2])
    return [row for _, _, row in ordered]


class CivicAlerts:
    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)

    def _read(self):
        return parse_submission(read_private_exchange_bytes(self.data_dir, FILE, MAX_BYTES))

    @staticmethod
    def _active(document, now):
        verified = _stamp(document["verified_at"])
        if not -CLOCK_SKEW <= now - verified < MAX_AGE:
            return []
        expiry = (verified + MAX_AGE).isoformat()
        return visible_alerts([dict(row, valid_until=expiry) for row in document["alerts"]], now)

    def snapshot(self, now):
        try:
            return self._active(self._read(), now)
        except (OSError, ValueError, TypeError, OverflowError):
            return []

    def status(self, now):
        try:
            document = self._read()
            verified = _stamp(document["verified_at"])
        except (OSError, ValueError, TypeError, OverflowError):
            return {"state": "unavailable", "visible": 0}
        state = "fresh" if -CLOCK_SKEW <= now - verified < MAX_AGE else "stale"
        return {"state": state, "verified_at": document["verified_at"], "visible": len(self._active(document, now))}

    def replace(self, raw, now, *, private_lock):
        document = parse_submission(raw)
        verified = _stamp(document["verified_at"])
        if not -CLOCK_SKEW <= now - verified < MAX_AGE:
            raise ValueError("Council alert snapshot needs a recent verification time")
        with private_lock():
            try:
                previous = self._read()
            except FileNotFoundError:
                previous = None
            except (OSError, ValueError, TypeError, OverflowError):
                raise ValueError("The existing council alert snapshot could not be safely checked") from None
            if previous is not None and verified <= _stamp(previous["verified_at"]):
                if document != previous:
                    raise ValueError("Council alert snapshot is older than or conflicts with the saved snapshot")
            else:
                private_json(self.data_dir / FILE, document)
        return {"state": "fresh", "verified_at": document["verified_at"],
                "visible": len(self._active(document, now))}
