"""Airport-level Airframes availability and family weather, for display only.

The directory counts frequencies, not pilots, individual receivers or calls
to one flight. D-ATIS prose and transmitter details never leave this module.
"""
from datetime import datetime, timedelta, timezone
import re

from .airframes import channel_label


_ICAO = re.compile(r"[A-Z][A-Z0-9]{3}")
_TYPES = ("arrival", "departure", "combined")
_MAX_AGE = timedelta(hours=2)
_MAX_CHANNELS = 100


def _airport(value):
    return isinstance(value, str) and _ICAO.fullmatch(value)


def _utc(value):
    try:
        if isinstance(value, str) and len(value) <= 48:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if isinstance(value, datetime) and value.utcoffset() is not None:
            return value.astimezone(timezone.utc)
    except (OverflowError, ValueError):
        pass
    return None


def _count(value, maximum):
    return type(value) is int and 0 <= value <= maximum


def _status(ground, tower):
    if ground and tower:
        return "live"
    if ground or tower:
        return "partial"
    return "none" if ground == tower == 0 else "unknown"


def clean_coverage(row):
    """Rebuild cached counters and derive the label from their values."""
    if not isinstance(row, dict) or not _airport(row.get("icao")):
        return None
    checked = _utc(row.get("checked_at"))
    if not checked:
        return None
    counts = {}
    for field, maximum in (("ground", _MAX_CHANNELS), ("tower", _MAX_CHANNELS),
                           ("calls_24h", 100_000_000), ("captions_24h", 100_000_000)):
        value = row.get(field)
        if value is not None and not _count(value, maximum):
            return None
        counts[field] = value
    return dict(icao=row["icao"], checked_at=checked.isoformat(),
                status=_status(counts["ground"], counts["tower"]), **counts)


def coverage(client, icao, now):
    """Count supported VHF channels with a live feed by primary service.

    Zero requires an explicit feed count on every matching channel. A
    directory gap, empty response or malformed data cannot prove silence.
    """
    if not _airport(icao) or not isinstance(now, datetime) or not _utc(now):
        return None
    unknown = clean_coverage(dict(icao=icao, checked_at=now))
    facility = "airport:" + icao
    rows = client._rows("frequencies", dict(facility_id=facility, status="active", limit=_MAX_CHANNELS), now)
    if not rows or len(rows) > _MAX_CHANNELS:
        return unknown
    seen = set()
    live = {"GND": None, "TWR": None}
    calls = captions = 0
    complete = True
    for row in rows:
        if not isinstance(row, dict) or row.get("facilityId") != facility or row.get("status") != "active":
            return unknown
        service = row.get("service")
        if service not in ("GND", "TWR"):
            continue
        ident = row.get("id")
        # Some directory records label even a 254.4 MHz tower as VHF.
        # Use the published kHz in the stable key, as playback does.
        if not isinstance(ident, str) or not ident.startswith(f"{facility}:{service}:"):
            return unknown
        khz = ident.rpartition(":")[2]
        if re.fullmatch(r"[0-9]{6}", khz) and not 118000 <= int(khz) < 137000:
            continue
        feeds = row.get("liveFeedCount")
        if not channel_label(ident) or ident in seen or not _count(feeds, 100_000):
            return unknown
        seen.add(ident)
        live[service] = (live[service] or 0) + int(feeds > 0)
        activity = row.get("activity")
        if (not isinstance(activity, dict) or not _count(activity.get("transmissions24h"), 1_000_000)
                or not _count(activity.get("transcribed24h"), activity["transmissions24h"])):
            complete = False
        else:
            calls += activity["transmissions24h"]
            captions += activity["transcribed24h"]
    if not seen:
        return unknown
    return clean_coverage(dict(icao=icao, checked_at=now, ground=live["GND"], tower=live["TWR"],
                               calls_24h=calls if complete else None,
                               captions_24h=captions if complete else None))


_WIND = re.compile(r"\b(VRB|[0-3]\d\d)/?(\d{2,3})(?:G(\d{2,3}))?\s*KTS?\b")
_VIS = re.compile(r"(?<![\w/])((?:[1-9] )?[1357]/[248]|P?\d{1,2})\s*SM\b")
_CLOUD = re.compile(r"\b(BKN|OVC|VV)(\d{3})(?:CB|TCU)?\b")
_WEATHER = re.compile(
    r"(?:calm|(?:VRB|[0-3]\d\d°) \d{1,3}(?:G\d{1,3})? kt|"
    r"(?:[1-9] )?[1357]/[248] SM|P?\d{1,2} SM|(?:BKN|OVC|VV) \d{1,5} ft|clear)"
)


def _weather(raw):
    # Translate a small subset of unambiguous observations. In particular,
    # never carry advisory text or a runway instruction into the display.
    text = " ".join(raw.upper().split()).split(" RMK ", 1)[0]
    parts = []
    wind = _WIND.search(text)
    if wind:
        heading, speed, gust = wind.groups()
        if heading == "000" and int(speed) == 0 and not gust:
            parts.append("calm")
        elif ((heading == "VRB" or 1 <= int(heading) <= 360) and 0 < int(speed) <= 200
              and (not gust or int(speed) < int(gust) <= 250)):
            direction = heading if heading == "VRB" else heading + "°"
            parts.append(f"{direction} {int(speed)}" + (f"G{int(gust)}" if gust else "") + " kt")
    vis = _VIS.search(text)
    if vis:
        parts.append(vis[1] + " SM")
    cloud = _CLOUD.search(text)
    if cloud:
        parts.append(f"{cloud[1]} {int(cloud[2])*100} ft")
    elif re.search(r"\b(?:CLR|SKC)\b", text):
        parts.append("clear")
    return " · ".join(parts)


def clean_atis(row, now):
    """Validate one reduced bulletin, including on reads after a refresh."""
    if not isinstance(row, dict) or row.get("type") not in _TYPES:
        return None
    issued, stamp = _utc(row.get("issued_at")), _utc(now)
    if not issued or not stamp or not timedelta(0) <= stamp - issued < _MAX_AGE:
        return None
    if row.get("unverified") is True:
        return dict(type=row["type"], issued_at=issued.isoformat(), letter="", weather="", unverified=True)
    if "unverified" in row and row["unverified"] is not False:
        return None
    letter, weather = row.get("letter"), row.get("weather")
    if not isinstance(letter, str) or not re.fullmatch("[A-Z]?", letter):
        return None
    if not isinstance(weather, str) or len(weather) > 72:
        return None
    if weather and not all(_WEATHER.fullmatch(part) for part in weather.split(" · ")):
        return None
    return dict(type=row["type"], issued_at=issued.isoformat(), letter=letter, weather=weather)


def _rank(entry, kind):
    # Prefer a verified bulletin even when a newer, truncated copy exists.
    # At equal times prefer a purpose-specific bulletin.
    return not entry.get("unverified"), _utc(entry["issued_at"]), entry["type"] == kind


def atis(client, icaos, now):
    """Return the latest reliable arrival and departure reports by airport."""
    if (not isinstance(icaos, (tuple, list, set, frozenset)) or not 1 <= len(icaos) <= 50
            or not all(_airport(code) for code in icaos) or not isinstance(now, datetime) or not _utc(now)):
        return {}
    requested = list(dict.fromkeys(icaos))
    rows = client._rows("atis", dict(airport=",".join(requested), hours=2, limit=20), now)
    result = {}
    for row in rows:
        if (not isinstance(row, dict) or row.get("airport") not in requested or row.get("type") not in _TYPES
                or row.get("available") is not True or type(row.get("crcOk")) is not bool):
            continue
        candidate = dict(type=row["type"], issued_at=row.get("issuedAt"))
        if not row["crcOk"]:
            candidate["unverified"] = True
        elif isinstance(row.get("text"), str) and 0 < len(row["text"]) <= 8192:
            candidate.update(letter="" if row.get("letter") is None else row["letter"],
                             weather=_weather(row["text"]))
        else:
            continue
        report = clean_atis(candidate, now)
        if not report:
            continue
        airport = result.setdefault(row["airport"], {})
        for kind in (("arrival", "departure") if row["type"] == "combined" else (row["type"],)):
            old = airport.get(kind)
            if not old or _rank(report, kind) > _rank(old, kind):
                airport[kind] = report
    return result
