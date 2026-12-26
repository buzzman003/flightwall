"""Read-only Airframes Pro client. See https://docs.airframes.io/api/openapi.yaml.

The message query defaults to metadata only. Archive links stay in memory and are
never logged. Only request counters and retry times go to disk.
Credit Airframes.io and its community of feeders wherever results appear.
"""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from http.client import HTTPSConnection
import json
from math import isfinite
from pathlib import Path
import re
from threading import Lock
import time
from urllib.parse import urlencode

from .config import private_json
from .echo_timers import read_private_exchange, read_private_exchange_bytes
from .radio_provider import Clip
from .shopping import _file_lock


_UTC = timezone.utc
_AGE = timedelta(minutes=15)
_USAGE = "airframes-usage.json"
_RETRY_FILES = {"nearby": "airframes-nearby-retry.json",
                "transmissions": "airframes-transmissions-retry.json",
                "frequencies": "airframes-frequencies-retry.json",
                "atis": "airframes-atis-retry.json", "plans": "airframes-plans-retry.json"}
_LOCK = Lock()
_MAX_BYTES = 1_500_000
_HOURLY, _DAILY = 500, 5000
# At 20 s for captions and 60 s for messages, reserve an hour of priority
# requests in the hourly budget and four hours in the daily budget.
_RESERVE_DAY = 960
# Archive lookups also yield to the 90-second nearby feed (40 per hour).
_ROUTES = {"messages": "/v1/messages", "transcripts": "/v1/atc/transcripts",
           "frequencies": "/v1/atc/frequencies", "atis": "/v1/atis", "plans": "/v1/route-plans",
           "nearby": "/v1/flights/live", "transmissions": "/v1/atc/transmissions"}
_INTERVAL = {"messages": 60, "transcripts": 20, "nearby": 90, "transmissions": 3,
             "frequencies": 5, "atis": 120, "plans": 60}
_HEX = re.compile("[A-Fa-f0-9]{6}")
_FIELDS = ("sourceType", "linkDirection", "fromHex", "toHex", "timestamp",
           "tail", "flightNumber", "label")
_ROUTE_FIELDS = ("hex", "tail", "flightIcao", "departure", "arrival", "status", "phase", "lastSeenAt")
_POSITION_FIELDS = ("timestamp", "lat", "lon", "alt", "type")

# A whole, short, standard observation only. Do not carve "safe" substrings
# from arbitrary dispatch text, truncated messages or METAR remarks.
_ROUTINE_UPLINK = re.compile(
    r"(?:(?:K[A-Z]{3} )?(?:(?:ARRIVAL |DEPARTURE )?GATE(?: ASSIGNMENT)?(?:: ?| )[A-Z]?[0-9]{1,3}[A-Z]?"
    r"|ATIS(?: INFO(?:RMATION)?)? [A-Z])"
    r"|(?:METAR )?[A-Z]{4} (?:0[1-9]|[12][0-9]|3[01])(?:[01][0-9]|2[0-3])[0-5][0-9]Z"
    r"(?: AUTO)? (?:[0-9]{3}|VRB)[0-9]{2,3}(?:G[0-9]{2,3})?KT(?: [0-9]{3}V[0-9]{3})?"
    r" (?:CAVOK|[0-9]{4}|[MP]?(?:[0-9]{1,2} )?[0-9]{1,2}(?:/[0-9]{1,2})?SM)"
    r"(?: [-+]?(?:TS|SH|FZ)?(?:RA|SN|DZ|BR|FG|HZ|TS|GR|PL)){0,2}"
    r"(?: (?:CLR|SKC|NSC|(?:FEW|SCT|BKN|OVC|VV)[0-9]{3}(?:CB|TCU)?)){0,4}"
    r" M?[0-9]{2}/M?[0-9]{2} [AQ][0-9]{4})=?"
)


# Only whole, standard handoff instructions, never pieces of dispatch text.
# FAA ARTCC identifiers for the contiguous United States. Names here are
# not an indication of actual receiver coverage.
CENTERS = {"atlanta": "ZTL", "jacksonville": "ZJX", "memphis": "ZME",
           "indianapolis": "ZID", "miami": "ZMA", "washington": "ZDC",
           "chicago": "ZAU", "cleveland": "ZOB", "albuquerque": "ZAB",
           "boston": "ZBW", "denver": "ZDV", "fort worth": "ZFW",
           "houston": "ZHU", "kansas city": "ZKC", "los angeles": "ZLA",
           "salt lake": "ZLC", "minneapolis": "ZMP", "new york": "ZNY",
           "oakland": "ZOA", "seattle": "ZSE"}
_HANDOFF = re.compile(
    r"(?:ATC )?(?:CONTACT|MONITOR) "
    rf"(?:(?:{'|'.join(CENTERS.values())}) |(?:{'|'.join(CENTERS).upper()}) (?:CENTER|CTR) |"
    r"(?:(?:ATLANTA|ATL|KATL) )?(?:(?:TOWER|TWR|GROUND|GND|DEPARTURE|DEP|APPROACH|APP|CENTER|CTR) )?)"
    r"((?:11[89]|12[0-9]|13[0-6])\.[0-9]{1,3})")
_ROLE_SWITCH = re.compile(r"(?:ATC )?(?:CONTACT|MONITOR) (GROUND|GND|TOWER|TWR)")


def handoff_role(text):
    found = _ROLE_SWITCH.fullmatch(text) if isinstance(text, str) and len(text) <= 32 else None
    if found:
        return "GND" if found[1] in ("GROUND", "GND") else "TWR"


def handoff_khz(text):
    found = _HANDOFF.fullmatch(text) if isinstance(text, str) and len(text) <= 96 else None
    if found:
        khz = round(float(found[1]) * 1000)
        if khz <= 136975 and khz % 25 == 0:
            return khz


# Recognizable numeric H1 systems-report header only. Match from byte one.
# Never pass through the free-text section, even when the header is valid.
_SYSTEMS_HEADER = re.compile(r"(?:#DFB)?[0-9]{3}[A-Z][0-9]{3}[A-Z]{2}[0-9]{18,25}(?=[ \r\n-]|$)")


def systems_header(text):
    if isinstance(text, str) and (match := _SYSTEMS_HEADER.match(text[:40])):
        return match[0]


def routine_uplink(text):
    """Keep the exact approved line, with no additional fields or free text."""
    if (isinstance(text, str) and 1 <= len(text) <= 96
            and (_ROUTINE_UPLINK.fullmatch(text) or handoff_khz(text) or handoff_role(text))):
        return text


def _get(endpoint, params, key):
    """A single HTTPS GET to a fixed origin. Do not follow redirects."""
    connection = HTTPSConnection("api.airframes.io", timeout=4)
    deadline = time.monotonic() + 8
    try:
        connection.request("GET", _ROUTES[endpoint] + "?" + urlencode(params),
                           headers={"Authorization": "Bearer " + key, "Accept": "application/json"})
        with connection.getresponse() as response:
            headers = {name: response.getheader(name, "") for name in
                       ("Retry-After", "RateLimit", "X-RateLimit-Remaining", "X-RateLimit-Reset")}
            if response.status != 200:
                return response.status, headers, None
            if (response.getheader("Content-Encoding", "identity") != "identity"
                    or int(response.getheader("Content-Length", "0")) > _MAX_BYTES):
                raise ValueError
            raw = bytearray()
            while len(raw) <= _MAX_BYTES and time.monotonic() < deadline:
                chunk = response.read1(65536)
                if not chunk:
                    return response.status, headers, json.loads(raw.decode("utf-8"))
                raw.extend(chunk)
            raise ValueError
    finally:
        connection.close()


def _reset(headers, status, stamp):
    """Honor the API's per-account minute, hour and day windows."""
    until = 0
    if status == 429:
        retry = headers.get("Retry-After", "").strip()
        try:
            until = stamp + int(retry) if retry.isdecimal() else int(parsedate_to_datetime(retry).timestamp())
            if until <= stamp:
                until = stamp + 60
        except (TypeError, ValueError, OSError, OverflowError):
            until = stamp + 900
    for window in headers.get("RateLimit", "").split(","):
        parts = dict(part.strip().split("=", 1) for part in window.split(";") if "=" in part)
        if parts.get("a") == "0" and parts.get("w", "").isdigit():
            until = max(until, stamp + int(parts["w"]))
    if headers.get("X-RateLimit-Remaining") == "0":
        reset = headers.get("X-RateLimit-Reset", "")
        until = max(until, int(reset) if reset.isdecimal() else (stamp // 86400 + 1) * 86400)
    return until


def channel_label(frequency):
    """Show the channel that heard a caption. Never infer the tuned radio."""
    if not isinstance(frequency, str) or len(frequency) > 32:
        return ""
    match = re.fullmatch(r"(?:airport:([A-Z][A-Z0-9]{3})|tracon:([A-Z][A-Z0-9]{2})|artcc:(Z[A-Z]{2})):"
                         r"(GND|TWR|DEP|APP|RAMP|CLD|DEL|CTR):([0-9]{6})", frequency)
    if not match:
        return ""
    airport, tracon, center, service, khz = match.groups()
    if (not 118000 <= int(khz) < 137000 or (tracon and service not in ("APP", "DEP"))
            or (center and service != "CTR")):
        return ""
    return f"{airport or tracon or center}  {service}  {khz[:3]}.{khz[3:]} MHz"


def archive_binding(feed, frequency, heard, callsign, text):
    """Opaque cross-check for a single tagged caption. Never save a receiver ID.

    The transcript and recording APIs use unrelated IDs. Give the existing
    local caption a deterministic ID from fields that both endpoints provide,
    including the full text before the TV length limit.
    """
    if (not isinstance(feed, str) or not 0 < len(feed) <= 200 or not feed.isprintable()
            or not channel_label(frequency) or not isinstance(text, str) or not 0 < len(text) <= 8192):
        return None
    values = ["airframes-call-v1", feed, frequency, heard.astimezone(_UTC).isoformat(),
              callsign, " ".join(text.split())]
    return "airframes-" + sha256(json.dumps(values, ensure_ascii=True).encode()).hexdigest()[:32]


def _heard(value, now):
    try:
        if isinstance(value, str) and len(value) <= 48:
            at = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if at.utcoffset() is None:
                return None
            at = at.astimezone(_UTC)
        elif type(value) in (int, float):
            at = datetime.fromtimestamp(value / 1000 if value >= 10**12 else value, _UTC)
        else:
            return None
        return at if now - _AGE < at <= now else None
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _usage(directory, stamp):
    try:
        usage = read_private_exchange(directory, _USAGE, 2048)
    except FileNotFoundError:
        usage = dict(day=stamp // 86400, hour=stamp // 3600, daily=0, hourly=0,
                     blocked=0, transcripts=0, messages=0)
    if (set(usage) != {"day", "hour", "daily", "hourly", "blocked", "transcripts", "messages"}
            or any(type(n) is not int or n < 0 for n in usage.values())
            or usage["day"] > stamp // 86400 or usage["hour"] > stamp // 3600):
        raise ValueError
    if usage["day"] != stamp // 86400:
        usage.update(day=stamp // 86400, daily=0)
    if usage["hour"] != stamp // 3600:
        usage.update(hour=stamp // 3600, hourly=0)
    return usage


def _limits(endpoint, stamp):
    # The ledger already includes earlier polls. Only reserve the polls
    # still possible before the next UTC hour, rounding up per source.
    briefing = endpoint in ("frequencies", "atis", "plans")
    if endpoint not in ("nearby", "transmissions") and not briefing:
        return _HOURLY, _DAILY
    seconds = 3600 - stamp % 3600
    sources = ("messages", "transcripts")
    daily = _DAILY - _RESERVE_DAY
    if endpoint == "transmissions" or briefing:
        sources += ("nearby",)
        daily -= 40 * 24
    reserved = sum(1 + (seconds - 1) // _INTERVAL[source] for source in sources)
    if briefing:
        reserved += 60  # Keep room for archive lookups during this hour.
        daily -= 240
    return _HOURLY - reserved, daily


def _retry(directory, usage, endpoint):
    # 0.4.106 rejects any unknown key in the shared ledger on rollback.
    if endpoint not in _RETRY_FILES:
        return usage[endpoint]
    try:
        deadline = read_private_exchange(directory, _RETRY_FILES[endpoint], 64)
    except FileNotFoundError:
        return 0
    if type(deadline) not in (int, float) or not isfinite(deadline) or deadline < 0:
        raise ValueError
    return deadline


def _set_retry(directory, usage, endpoint, deadline):
    if endpoint in _RETRY_FILES:
        private_json(directory / _RETRY_FILES[endpoint], deadline)
    else:
        usage[endpoint] = int(deadline)


def _route_fields(row, fields):
    """Do not pass nested data or unbounded text to the local matcher."""
    result = {}
    for field in fields:
        value = row.get(field)
        if value is None:
            continue
        if isinstance(value, str):
            if len(value) > 48 or not value.isascii() or not value.isprintable():
                return None
        elif type(value) not in (int, float) or not -10**15 < value < 10**15:
            return None
        result[field] = value
    return result


class AirframesClient:
    """One background worker per consumer. All share a local request budget."""

    def __init__(self, root):
        self.root = Path(root)
        self.status = "disabled"

    def _key(self):
        try:
            raw = read_private_exchange_bytes(self.root, "airframes.key", 512)
            key = raw.decode("ascii").strip()
            if re.fullmatch(r"af_[a-zA-Z0-9_.~-]{8,500}={0,2}", key):
                return key
        except (OSError, ValueError):
            pass
        return None

    @property
    def enabled(self):
        return self._key() is not None

    def _rows(self, endpoint, params, now):
        key = self._key()
        if not key:
            self.status = "disabled"
            return []
        try:
            observed = now.timestamp()
            stamp = int(observed)
            path = self.root / _USAGE
            with _file_lock(self.root, ".airframes.lock", _LOCK):
                usage = _usage(self.root, stamp)
                hourly, daily = _limits(endpoint, stamp)
                if usage["daily"] >= daily or usage["hourly"] >= hourly:
                    self.status = "quota"
                    return []
                retry = _retry(self.root, usage, endpoint)
                if observed < max(usage["blocked"], retry):
                    self.status = "backoff"
                    return []
                if self._key() != key:
                    self.status = "disabled"
                    return []
                # Reserve the attempt before sending, even if interrupted.
                usage["daily"] += 1
                usage["hourly"] += 1
                _set_retry(self.root, usage, endpoint, observed + _INTERVAL[endpoint])
                private_json(path, usage)
                try:
                    status, headers, data = _get(endpoint, params, key)
                    usage["blocked"] = _reset(headers, status, stamp)
                    if status != 200:
                        self.status = {401: "key rejected", 403: "access denied",
                                       429: "backoff"}.get(status, "unavailable")
                        if status == 401:
                            usage["blocked"] = max(usage["blocked"], stamp + 3600)
                        elif status == 403:
                            _set_retry(self.root, usage, endpoint, stamp + 3600)
                        elif status != 429:
                            _set_retry(self.root, usage, endpoint, stamp + 120)
                        private_json(path, usage)
                        return []
                    if usage["blocked"]:
                        private_json(path, usage)
                    if endpoint == "plans":
                        rows = data["plans"]
                        if data.get("has_more") is not False:
                            raise ValueError  # Incomplete revision history.
                    elif endpoint in ("transcripts", "transmissions", "frequencies", "atis"):
                        rows = data["data"]
                    else:
                        rows = data
                    if not isinstance(rows, list) or len(rows) > params["limit"]:
                        raise ValueError
                    if endpoint == "frequencies" and data.get("total", len(rows)) != len(rows):
                        raise ValueError
                    if endpoint in ("frequencies", "atis", "plans") and not all(isinstance(r, dict) for r in rows):
                        raise ValueError
                except Exception:
                    _set_retry(self.root, usage, endpoint, stamp + 120)
                    private_json(path, usage)
                    raise
            if self._key() != key:
                self.status = "disabled"
                return []
            self.status = "ready"
            return [row for row in rows if isinstance(row, dict)]
        except Exception:
            # Never propagate remote errors, response bodies, headers or credentials.
            self.status = "unavailable"
            return []

    def nearby(self, lat, lon, radius_nm, now):
        """Transient route candidates only. The caller verifies each local target."""
        if (type(lat) is not int or not -89 <= lat <= 89
                or type(lon) is not int or not -180 <= lon <= 180
                or type(radius_nm) is not int or not 90 <= radius_nm <= 150
                or not isinstance(now, datetime) or now.utcoffset() is None):
            self.status = "invalid region"
            return []
        params = dict(lat=lat, lon=lon, radiusNm=radius_nm, withPosition="true", limit=500)
        results = []
        for row in self._rows("nearby", params, now.astimezone(_UTC)):
            position = row.get("position")
            if not isinstance(position, dict):
                continue
            candidate = _route_fields(row, _ROUTE_FIELDS)
            point = _route_fields(position, _POSITION_FIELDS)
            if candidate and point:
                results.append(dict(candidate, position=point))
        return results

    def poll(self, callsign, now):
        """ATC captions attributed to this exact ICAO callsign, oldest first."""
        if (not isinstance(callsign, str) or not re.fullmatch(r"DAL[0-9]{1,4}[A-Z]?", callsign)
                or not isinstance(now, datetime) or now.utcoffset() is None):
            self.status = "invalid flight"
            return []
        now = now.astimezone(_UTC)
        matches = {}
        for row in self._rows("transcripts", dict(callsign=callsign, hours=1, limit=100), now):
            heard = _heard(row.get("heardAt"), now)
            ident, tags, raw = row.get("id"), row.get("callsigns"), row.get("text")
            if (not heard or not isinstance(tags, list) or callsign not in tags
                    or type(ident) not in (int, str) or not 0 < len(str(ident).strip()) <= 200
                    or not isinstance(raw, str) or len(raw) > 8192):
                continue
            text = " ".join(raw.encode("ascii", "ignore").decode().split())
            text = "".join(ch for ch in text if ch.isprintable())[:192].strip()
            if text:
                uid = "airframes-" + sha256(str(ident).encode("utf-8", "replace")).hexdigest()[:32]
                frequency = row.get("frequencyId")
                if tags == [callsign]:
                    uid = archive_binding(row.get("feedId"), frequency, heard, callsign, raw) or uid
                matches[uid] = Clip(uid, callsign, heard, 0, None, text,
                                    frequency=frequency if channel_label(frequency) else "",
                                    single_callsign=tags == [callsign] and len(raw) <= 192)
        return sorted(matches.values(), key=lambda clip: clip.received_at)

    def transmissions(self, frequency, heard, now):
        """Transient archive candidates for one recent caption. Caller must
        verify the exact transmission before using any playback link.
        """
        try:
            if (not channel_label(frequency) or not isinstance(heard, datetime)
                    or not isinstance(now, datetime) or heard.utcoffset() is None or now.utcoffset() is None):
                raise ValueError
            heard, now = heard.astimezone(_UTC), now.astimezone(_UTC)
            if not timedelta(0) <= now - heard < _AGE:
                raise ValueError
            before = (heard + timedelta(seconds=6)).isoformat().replace("+00:00", "Z")
        except (ValueError, TypeError, OverflowError):
            self.status = "invalid transmission"
            return []
        return self._rows("transmissions", dict(frequency=frequency, before=before, limit=25), now)

    def messages(self, icao, now, *, routine=False):
        """Caller must verify the operating leg before displaying any result."""
        if (not isinstance(icao, str) or not _HEX.fullmatch(icao) or icao.upper() in ("000000", "FFFFFF")
                or not isinstance(now, datetime) or now.utcoffset() is None):
            self.status = "invalid aircraft"
            return []
        now = now.astimezone(_UTC)
        params = dict(icao=icao.lower(), icao_direction="either", since=(now - _AGE).isoformat(),
                      until=now.isoformat(), limit=50)
        results = []
        for row in self._rows("messages", params, now):
            # Archive time is not reception time. Exclude late arrivals with
            # missing or stale receiver timestamps and errored decodes.
            heard = _heard(row.get("timestamp"), now)
            error = row.get("error")
            if not heard or (error is not None and (type(error) not in (int, float) or error != 0)):
                continue
            if any(row.get(k) is not None and (not isinstance(row[k], str) or len(row[k]) > 48)
                   for k in _FIELDS if k != "timestamp"):
                continue
            message = {k: row[k] for k in _FIELDS if row.get(k) is not None}
            if icao.upper() not in (message.get("fromHex", "").upper(), message.get("toHex", "").upper()):
                continue
            message.update(timestamp=heard.isoformat(), error=error)
            flight = row.get("flight")
            if flight is not None:
                fields = ("flight", "flightIcao", "flightIata")
                if not isinstance(flight, dict) or any(
                        flight.get(k) is not None and (not isinstance(flight[k], str) or len(flight[k]) > 16)
                        for k in fields):
                    continue
                message["flight"] = {k: flight[k] for k in fields if flight.get(k) is not None}
            if (routine is True and message.get("linkDirection") == "uplink"
                    and message.get("toHex", "").upper() == icao.upper()
                    and message.get("fromHex", "").upper() != icao.upper()
                    and (line := routine_uplink(row.get("text")))):
                message["excerpt"] = line
            elif (routine is True and message.get("label") == "H1"
                    and message.get("linkDirection") == "downlink"
                    and message.get("fromHex", "").upper() == icao.upper()
                    and message.get("toHex", "").upper() != icao.upper()
                    and (header := systems_header(row.get("text")))):
                message["systems_header"] = header
            results.append(message)
        return results
