"""Opt-in Enhanced Radar client for the private, attributed family display.

One worker calls poll with an active operating leg. No voice identification,
training, redistribution or operational use. Nothing from a response is saved
except budget counters, short-lived cursors and an optional single-test leg
hash. The TV separately
requires attribution and publisher approval before enabling this service.

Prices: https://enhancedradar.com/docs/api/concepts/billing
Endpoints: https://enhancedradar.com/docs/api/api-reference/transcripts/list
"""
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from hashlib import sha256
from http.client import HTTPSConnection
from io import BytesIO
from ipaddress import ip_address
import json
from pathlib import Path
import re
import socket
from threading import Lock
import time
from urllib.parse import urlencode, urlsplit
from uuid import UUID
import wave

from . import __version__
from .config import private_json
from .echo_timers import read_private_exchange, read_private_exchange_bytes
from .shopping import _file_lock
from .trip_weather import _references

_HOST = "api.enhancedradar.com"
_USAGE = "radio-usage.json"
_LOCK = Lock()
_UTC = timezone.utc
_TEXT, _AUDIO = 3, 2  # cents, checked against /pricing and the receipt
_MAX_LINKS = 500  # account lifetime on the provisional tier, not monthly
_MAX_SECONDS = 60   # 11,520,044 bytes max, including a sanitized PCM header
_TEST_BATCH = 12    # 4x normal, bounded in-memory batch even for stereo WAV


@dataclass(frozen=True)
class Clip:
    id: str
    callsign: str
    received_at: datetime
    channel_id: int
    controller: bool | None
    text: str = field(repr=False)
    wav: bytes = field(default=b"", repr=False)
    # Optional public channel from a transcript, never a receiver ID or URL.
    frequency: str = ""
    # Only a single, unambiguous tag can guide a different receiver.
    single_callsign: bool = False
    duration_ms: int = 0
    other_channels: tuple = ()


class _Unavailable(Exception):
    pass


class _Refused(_Unavailable):
    """The provider explicitly reported a zero charge on an API refusal."""
    def __init__(self, status=None, retry_after=None):
        super().__init__()
        self.status = status
        self.delay = 900
        if not retry_after:
            return
        try:
            retry_after = retry_after.strip()
            seconds = (int(retry_after) if retry_after.isdecimal()
                       else parsedate_to_datetime(retry_after).timestamp() - time.time())
            self.delay = max(self.delay, float(seconds))
        except (TypeError, ValueError, OverflowError, OSError):
            pass


def _get(host, path, *, key=None):
    """No redirects, proxies or cross-origin credentials. Pin CDN resolution."""
    # The audio CDN can reject anonymous HTTP clients even for valid signed links.
    headers = {"User-Agent": f"FlightWall/{__version__}",
               "Accept": "application/json" if key else "audio/wav, application/octet-stream"}
    conn = HTTPSConnection(host, timeout=4)
    if key:
        if host != _HOST or not path.startswith("/api/v0/"):
            raise _Unavailable
        headers["Authorization"] = "Bearer " + key
    else:
        addresses = [ip_address(a[4][0]) for a in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)]
        if not addresses or any(not a.is_global or a.is_multicast for a in addresses):
            raise _Unavailable
        # TLS hostname verification and SNI still use the original CDN host.
        conn._create_connection = lambda *a, **kw: socket.create_connection((str(addresses[0]), 443), timeout=4)
    limit = 512 * 1024 if key and path != "/api/v0/facilities" else 12_000_000
    deadline = time.monotonic() + 8
    try:
        conn.request("GET", path, headers=headers)
        with conn.getresponse() as response:
            if (key and response.status in (401, 402, 403, 429)
                    and response.getheader("X-Charged-Usd") == "0.000"):
                raise _Refused(response.status, response.getheader("Retry-After"))
            if (response.status != 200 or response.getheader("Content-Encoding", "identity") != "identity"
                    or int(response.getheader("Content-Length", "0")) > limit):
                raise _Unavailable
            buf = bytearray()
            while len(buf) <= limit and time.monotonic() < deadline:
                part = response.read1(65536)
                if not part:
                    return bytes(buf), response.getheader("X-Charged-Usd")
                buf.extend(part)
            raise _Unavailable
    finally:
        conn.close()


def _api(key, endpoint):
    raw, charged = _get(_HOST, "/api/v0/" + endpoint, key=key)
    body = json.loads(raw.decode("utf-8"), parse_float=Decimal)
    if not isinstance(body, dict):
        raise _Unavailable
    return body, Decimal(charged) * 100


def _pricing_ok(prices):
    for name, rate, period in (("transcript", _TEXT, "none"), ("transcript_audio", _AUDIO, "month")):
        rows = [row for row in prices["current_prices"] if row["priced_item"] == name]
        if len(rows) != 1 or rows[0]["price_band_period"] != period:
            return False
        first = rows[0]["price_bands"][0]
        if (first["from_quantity"] != 1 or Decimal(str(first["usd_per_unit"])) * 100 != rate
                or first["to_quantity"] is not None and first["to_quantity"] < _MAX_LINKS):
            return False
    return not prices.get("scheduled_prices")


def _utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.utcoffset() is None:
        raise ValueError
    return value.astimezone(_UTC)


def _download(link, sample_id, now, duration):
    url = link["audio_link"]
    if (link["audio_sample_id"] != sample_id or _utc(link["audio_link_expires_at"]) <= now
            or not re.fullmatch(r"https://[!-~]{1,4096}", url) or "\\" in url):
        raise _Unavailable
    u = urlsplit(url)
    if (not u.hostname or u.netloc.lower() != u.hostname or not u.query or u.fragment
            or not re.fullmatch(r"(?:[a-z0-9-]{1,63}\.)+[a-z]{2,63}", u.hostname)
            or not u.path.startswith("/") or u.path.startswith("//")):
        raise _Unavailable
    raw, _ = _get(u.hostname, u.path + "?" + u.query)
    # Pass only a bounded PCM stream to the player, with no ancillary chunks.
    with wave.open(BytesIO(raw), "rb") as source:
        channels, width, hz, frames, encoding, _ = source.getparams()
        if (encoding != "NONE" or channels not in (1, 2) or width not in (1, 2)
                or not 8000 <= hz <= 48000 or not 0 < frames <= hz * _MAX_SECONDS
                or abs(frames / hz - duration) > 1):
            raise _Unavailable
        pcm = source.readframes(frames)
        if len(pcm) != frames * channels * width:
            raise _Unavailable
    buf = BytesIO()
    with wave.open(buf, "wb") as target:
        target.setparams((channels, width, hz, frames, "NONE", "not compressed"))
        target.writeframes(pcm)
    return buf.getvalue()


def channel_directory(data, stations=None):
    """Resolve a provider ID only in its own facility and voice category."""
    if data.get("next_cursor"):
        return {}
    roles = {"Ground": "GND", "Tower": "TWR", "Approach": "APP",
             "Approach Final": "APP", "Departure": "DEP", "Clearance Delivery": "CLD",
             "High": "CTR", "Low": "CTR", "High / Low": "CTR", "Center": "CTR"}
    result = {}
    for fac in data["facilities"]:
        name = fac["facility_code"]
        kind = fac["facility_type"]
        if not isinstance(name, str) or not isinstance(fac.get("facility_id"), str):
            continue
        for category in fac["channel_categories"]:
            role = roles.get(category["channel_category_name"])
            if kind == "center" and re.fullmatch("Z[A-Z]{2}", name) and role == "CTR":
                facility = "artcc:" + name
            elif kind == "tracon" and re.fullmatch("[A-Z][A-Z0-9]{2}", name) and role in ("APP", "DEP"):
                facility = "tracon:" + name
            elif kind == "airport" and name in ("ATL", "KATL") and role in ("APP", "DEP"):
                facility = "tracon:A80"
            elif kind == "airport" and role in ("GND", "TWR", "CLD"):
                if name == "ATL" or (re.fullmatch("[A-Z]{3}", name)
                                      and (stations or {}).get(name) == "K" + name):
                    facility = "airport:K" + name
                elif re.fullmatch("[A-Z]{4}", name):
                    facility = "airport:" + name
                else:
                    continue
            else:
                continue
            for ch in category["atc_channels"]:
                cid = ch["atc_channel_id"]
                if type(cid) is not int or cid <= 0 or ch.get("is_available") is not True:
                    continue
                khz = Decimal(str(ch["channel_frequency_mhz"])) * 1000
                if not khz.is_finite() or not 118000 <= khz < 137000 or khz != int(khz):
                    continue
                k = cid, fac["facility_id"]
                freq = f"{facility}:{role}:{int(khz)}"
                if result.setdefault(k, freq) != freq:
                    result[k] = ""
    return result


def _matched(row, callsign, start, end, directory=None):
    try:
        stamp = _utc(row["received_at"])
        sample = str(UUID(row["audio_sample_id"]))
        channel, speaker = row["atc_channel_id"], row["is_controller_speaking"]
        if (not start <= stamp < end or type(channel) is not int or channel <= 0
                or type(speaker) is not bool or not isinstance(row["callsigns"], list)
                or callsign not in row["callsigns"] or not isinstance(row["transcript"], str)):
            return None
        text = " ".join(row["transcript"].encode("ascii", "ignore").decode().split())
        text = "".join(c for c in text if c.isprintable())[:192]
        if text:
            duration = float(row["duration_seconds"])
            frequency = ""
            ids = row.get("facility_ids")
            if (directory and row["callsigns"] == [callsign] and len(row["transcript"]) <= 192
                    and row["transcript"].isascii() and 0 < duration <= 20
                    and isinstance(ids, list) and ids and all(isinstance(i, str) for i in ids)):
                options = {directory.get((channel, fid), "") for fid in ids}
                if len(options) == 1:
                    frequency = options.pop()
            return Clip(sample, callsign, stamp, channel, speaker, text,
                        frequency=frequency, single_callsign=bool(frequency),
                        duration_ms=round(duration*1000) if frequency else 0), duration
    except (AttributeError, KeyError, ValueError, TypeError, OverflowError):
        pass
    return None


class RadioProvider:
    """Read owner-only settings afresh on every request, fail closed on errors."""

    def __init__(self, data_dir):
        self.directory = Path(data_dir)
        self.status = "disabled"
        self._retry_at = self._audio_retry_at = self._prices_until = 0.
        self._directory, self._directory_until = {}, 0.

    def _settings(self):
        try:
            config = read_private_exchange(self.directory, "radio-provider.json", 2048)
            if config.get("enabled") is not True or config.get("family_use_approved") is not True:
                return None
            cap = config.get("monthly_limit_cents", 100)
            count = config.get("audio_per_flight", 4)
            test = config.get("one_flight_test", False)
            key = read_private_exchange_bytes(self.directory, "enhanced-radar.key", 512).decode("ascii").strip()
            if (type(cap) is int and 1 <= cap <= 2500 and type(test) is bool
                    and type(count) is int and 0 <= count <= (_MAX_LINKS if test else 50)
                    and re.fullmatch(r"sk_[A-Za-z0-9_-]{8,500}", key)):
                return key, cap, _MAX_LINKS if test else count, test
        except (OSError, ValueError, AttributeError, RecursionError):
            pass
        return None

    @property
    def primary(self):
        try:
            cfg = read_private_exchange(self.directory, "radio-provider.json", 2048)
            return cfg.get("primary") == "enhanced" and self.enabled
        except (OSError, ValueError, AttributeError, RecursionError):
            return False

    @property
    def enabled(self):
        return self._settings() is not None

    @property
    def audio_per_flight(self):
        settings = self._settings()
        return settings[2] if settings else 0

    def _ledger(self, now):
        month = now.strftime("%Y-%m")
        try:
            record = read_private_exchange(self.directory, _USAGE, 32768)
        except FileNotFoundError:
            return dict(month=month, cents=0, links=0, legs={})
        if (not re.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])", record["month"]) or record["month"] > month
                or any(type(record[k]) is not int or record[k] < 0 for k in ("cents", "links"))
                or record.get("blocked") or not isinstance(record["legs"], dict)):
            raise _Unavailable
        if record["month"] != month:
            record.update(month=month, cents=0)
        if ("test_leg" in record or "test_cents" in record) and not (
                re.fullmatch(r"[a-f0-9]{32}", record["test_leg"])
                and type(record["test_cents"]) is int and 0 <= record["test_cents"] <= 2500):
            raise _Unavailable
        for name, leg in list(record["legs"].items()):
            if (not re.fullmatch(r"[a-f0-9]{32}", name) or type(leg["links"]) is not int
                    or not 0 <= leg["links"] <= _MAX_LINKS):
                raise _Unavailable
            if now - _utc(leg["until"]) > timedelta(days=2):
                del record["legs"][name]
        return record

    def poll(self, callsign, now, *, since=None, flight_key=None, audio_ceiling=None):
        """Exact ICAO match across all channels. Results oldest first, no paging.

        audio_ceiling can further reduce the cumulative per-leg audio allowance,
        e.g. to hold some for arrival. Zero is text-only for an ordinary poll.
        The owner-only one-flight test ignores these phase limits. It binds
        permanently to the first eligible leg, even across UTC month changes.
        """
        settings = self._settings()
        if not settings:
            self.status = "disabled"
            return []
        if not isinstance(callsign, str) or not re.fullmatch(r"[A-Z]{3}[0-9]{1,4}[A-Z]?", callsign):
            self.status = "invalid callsign"
            return []
        if audio_ceiling is not None and (type(audio_ceiling) is not int or audio_ceiling < 0):
            self.status = "invalid ceiling"
            return []
        if time.monotonic() < self._retry_at:
            self.status = "backoff"
            return []
        try:
            with _file_lock(self.directory, ".radio.lock", _LOCK):
                clips = self._poll(settings, callsign, _utc(now), since, flight_key, audio_ceiling)
            if self._settings() == settings:
                return clips
            self.status = "disabled"
        except Exception as exc:
            # URLs can contain a signed token. Never propagate provider errors.
            self._backoff(exc)
        return []

    def _backoff(self, error):
        self.status = "unavailable"
        self._retry_at = time.monotonic() + (error.delay if isinstance(error, _Refused) else 900)
        self._prices_until = 0.

    def _poll(self, settings, callsign, now, since, flight_key, audio_ceiling):
        key, cap, per_leg, test = settings
        if test and (not isinstance(flight_key, str) or not 0 < len(flight_key.strip()) <= 512):
            self.status = "awaiting flight"
            return []
        if not test and audio_ceiling is not None:
            per_leg = min(per_leg, audio_ceiling)
        ledger = self._ledger(now)
        path = self.directory / _USAGE
        identity = callsign + "|" + str(flight_key or now.date())
        name = sha256(identity.encode()).hexdigest()[:32]
        if test and ledger.get("test_leg", name) != name:
            self.status = "test complete"
            return []
        # The paid query is scoped to a callsign, not a flight ID. Replacing
        # a leg after a schedule correction must not re-buy the last minute.
        scope = sha256(("radio-query:" + callsign).encode()).hexdigest()[:32]
        leg = ledger["legs"].setdefault(name, {"links": 0})
        leg["scope"] = scope
        end = now - timedelta(seconds=10)
        start = now - timedelta(seconds=100)
        if since is not None:
            start = max(start, _utc(since))
        previous = None
        for cursor in ledger["legs"].values():
            if cursor.get("scope") == scope and "until" in cursor:
                stamp = _utc(cursor["until"])
                previous = max(previous, stamp) if previous else stamp
                start = max(start, stamp)
        remaining = cap - ledger["cents"]
        if test:
            # Reserve room to buy each returned clip. Do not keep buying
            # captions in a recording test after audio is exhausted.
            remaining = min(remaining, cap - ledger.get("test_cents", 0))
            limit = min(_TEST_BATCH, remaining // (_TEXT + _AUDIO), _MAX_LINKS - ledger["links"])
            if time.monotonic() < self._audio_retry_at or ledger["links"] >= _MAX_LINKS:
                self.status = "audio limit"
                return []
        else:
            limit = min(8 if self.primary else 3, remaining // _TEXT)
        if limit <= 0:
            self.status = "budget"
            return []
        self.status = "ready"
        # The recorder normally runs every 30 s. Ignore rapid refreshes and
        # retain that interval for the next query, even for empty responses.
        if end <= start or (previous and end - previous < timedelta(seconds=10)):
            return []
        if test and "test_leg" not in ledger:
            # Save under the same interprocess lock as reservations, before
            # even the free pricing check. A failure cannot arm the next leg.
            if self._settings() != settings:
                return []
            ledger.update(test_leg=name, test_cents=0)
            leg.setdefault("until", start.isoformat())
            private_json(path, ledger)
        if time.monotonic() >= self._prices_until:
            prices, cost = _api(key, "pricing")
            if cost != 0 or not _pricing_ok(prices):
                raise _Unavailable
            self._prices_until = time.monotonic() + 3600

        def adjust_cents(change):
            ledger["cents"] += change
            if test:
                ledger["test_cents"] += change

        def request(endpoint, maximum):
            # Reserve the worst case before each call. A lost receipt, timeout
            # or restart cannot release the reservation or replay that window.
            if (self._settings() != settings or ledger["cents"] + maximum > cap
                    or test and ledger["test_cents"] + maximum > cap):
                raise _Unavailable
            adjust_cents(maximum)
            private_json(path, ledger)
            try:
                payload, cost = _api(key, endpoint)
            except _Refused:
                adjust_cents(-maximum)
                if maximum == _AUDIO:
                    ledger["links"] -= 1
                    leg["links"] -= 1
                private_json(path, ledger)
                raise
            expected = _AUDIO if maximum == _AUDIO else len(payload["transcripts"]) * _TEXT
            if cost != expected or expected > maximum:
                ledger["blocked"] = True
                private_json(path, ledger)
                raise _Unavailable
            if maximum != expected:
                adjust_cents(expected - maximum)
                private_json(path, ledger)
            return payload

        leg["until"] = end.isoformat()
        query = urlencode(dict(since=start.isoformat(), until=end.isoformat(), callsign=callsign, limit=limit))
        rows = request("transcripts?" + query, limit * _TEXT)["transcripts"]
        if not isinstance(rows, list):
            raise _Unavailable
        primary = self.primary
        guide = primary and settings[2] == 0 and not test
        if rows and guide and time.monotonic() >= self._directory_until:
            self._directory, self._directory_until = {}, time.monotonic() + 300
            try:
                if self._settings() == settings:
                    data, cost = _api(key, "facilities")
                    if cost == 0:
                        self._directory = channel_directory(data, _references()[1])
                        self._directory_until = time.monotonic() + 3600
            except Exception:
                pass  # A failed free directory lookup must not lose captions.
        matches = {}
        for row in rows:
            match = _matched(row, callsign, start, end, self._directory if guide else None)
            if match:
                matches[match[0].id] = match
        clips = []
        for clip, duration in sorted(matches.values(), key=lambda item: item[0].received_at):
            if primary:
                # Simulcast tower calls can have multiple channel IDs. Keep
                # the opposite side's readback even when it comes immediately.
                spoken = re.findall(r"\bDelta\s+(\d{3,4})\b", clip.text, re.I)
                if callsign.startswith("DAL") and spoken and callsign[3:] not in spoken:
                    continue
                duplicate = next((i for i,c in enumerate(clips) if c.controller == clip.controller
                                  and (clip.received_at-c.received_at).total_seconds() <= .5), None)
                if duplicate is not None:
                    old = clips[duplicate]
                    if clip.frequency and not old.wav:
                        if not old.frequency:
                            clips[duplicate] = clip
                        elif (clip.frequency != old.frequency and clip.frequency not in old.other_channels
                              and clip.frequency.rsplit(":",1)[0] == old.frequency.rsplit(":",1)[0]
                              and old.text == clip.text and len(old.other_channels) < 3):
                            clips[duplicate] = replace(old, other_channels=old.other_channels+(clip.frequency,))
                    continue
            if (self.status == "ready" and 0 < duration <= (_MAX_SECONDS if test else 20)
                    and time.monotonic() >= self._audio_retry_at
                    and ledger["links"] < _MAX_LINKS and leg["links"] < per_leg
                    and ledger["cents"] + _AUDIO <= cap):
                try:
                    ledger["links"] += 1
                    leg["links"] += 1
                    link = request("transcripts/" + clip.id + "/audio", _AUDIO)
                    if self._settings() != settings:
                        return []
                    audio = _download(link, clip.id, now, duration)
                    clip = replace(clip, wav=audio)
                except Exception as exc:
                    if isinstance(exc, _Refused) and exc.status in (402, 403):
                        # The provisional audio quota may already be spent
                        # elsewhere in this organization. Text is independent.
                        self._audio_retry_at = time.monotonic() + max(86400, exc.delay)
                        self.status = "text only"
                    else:
                        self._backoff(exc)
            clips.append(clip)
        if self.status == "ready" and (ledger["links"] >= _MAX_LINKS or time.monotonic() < self._audio_retry_at):
            self.status = "text only"
        return clips
