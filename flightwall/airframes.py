"""Read-only Airframes Pro client. See https://docs.airframes.io/api/openapi.yaml.

No audio, station identities or ACARS contents are needed. Auth is separate
from all other providers. Only request counters and retry times go to disk.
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
_NEARBY_RETRY = "airframes-nearby-retry.json"
_LOCK = Lock()
_MAX_BYTES = 1_500_000
_HOURLY, _DAILY = 500, 5000
# At 20 s for captions and 60 s for messages, reserve an hour of priority
# requests in the hourly budget and four hours in the daily budget.
_RESERVE_HOUR, _RESERVE_DAY = 240, 960
_ROUTES = {"messages": "/v1/messages", "transcripts": "/v1/atc/transcripts",
           "nearby": "/v1/flights/live"}
_INTERVAL = {"messages": 60, "transcripts": 20, "nearby": 90}
_HEX = re.compile("[A-Fa-f0-9]{6}")
_FIELDS = ("sourceType", "linkDirection", "fromHex", "toHex", "timestamp",
           "tail", "flightNumber", "label")
_ROUTE_FIELDS = ("hex", "tail", "flightIcao", "departure", "arrival", "status", "phase", "lastSeenAt")
_POSITION_FIELDS = ("timestamp", "lat", "lon", "alt", "type")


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
    match = re.fullmatch(r"(?:airport:([A-Z][A-Z0-9]{3})|tracon:([A-Z][A-Z0-9]{2})):"
                         r"(GND|TWR|DEP|APP|RAMP|CLD|DEL|CTR):([0-9]{6})", frequency)
    if not match:
        return ""
    airport, tracon, service, khz = match.groups()
    if not 118000 <= int(khz) < 137000 or (tracon and service not in ("APP", "DEP")):
        return ""
    return f"{airport or tracon}  {service}  {khz[:3]}.{khz[3:]} MHz"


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


def _nearby_retry(directory):
    # 0.4.106 rejects any unknown key in the shared ledger on rollback.
    try:
        deadline = read_private_exchange(directory, _NEARBY_RETRY, 64)
    except FileNotFoundError:
        return 0
    if type(deadline) not in (int, float) or not isfinite(deadline) or deadline < 0:
        raise ValueError
    return deadline


def _set_retry(directory, usage, endpoint, deadline):
    if endpoint == "nearby":
        private_json(directory / _NEARBY_RETRY, deadline)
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
                nearby = endpoint == "nearby"
                daily = _DAILY - _RESERVE_DAY if nearby else _DAILY
                hourly = _HOURLY - _RESERVE_HOUR if nearby else _HOURLY
                if usage["daily"] >= daily or usage["hourly"] >= hourly:
                    self.status = "quota"
                    return []
                retry = _nearby_retry(self.root) if nearby else usage[endpoint]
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
                    rows = data["data"] if endpoint == "transcripts" else data
                    if not isinstance(rows, list) or len(rows) > params["limit"]:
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
                matches[uid] = Clip(uid, callsign, heard, 0, None, text,
                                    frequency=frequency if channel_label(frequency) else "")
        return sorted(matches.values(), key=lambda clip: clip.received_at)

    def messages(self, icao, now):
        """Transient attribution metadata only. Caller must verify the operating leg."""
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
            results.append(message)
        return results
