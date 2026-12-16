"""Read-only family data-link activity. No message bodies or aircraft history."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import re
import threading
import time

from .config import private_json
from .flight_alerts import MAX_STATUS_AGE, operating_ident, stamp, valid_us_registration
from .taxi_display import taxi_enabled
from .taxi_tracker import active_link_window

WINDOW = 15 * 60
MAX_STARTS = 8
MAX_BYTES = 64_000_000
MAX_SECONDS = 3 * 3600
PROTOCOLS = ("ACARS", "VDL2", "HFDL")
# Only plain, non-actionable categories. In particular H1 doesn't identify ATC.
# https://www.hoka.it/oldweb/tech_info/systems/acarslabel.htm
_TOPICS = {
    "H1": "Aircraft systems", "5U": "Weather request", "5D": "Airport info",
    "57": "Position report", "58": "Position report", "5R": "Position report",
    "B5": "Position report", "B9": "Airport info", "A9": "Airport info",
    "Q0": "Link test", "Q2": "Arrival estimate", "QA": "Gate out report",
    "QB": "Takeoff report", "QC": "Landing report", "QD": "Gate in report",
    "QK": "Landing report", "QL": "Arrival report", "QM": "Arrival info",
    "M1": "Departure report", "M2": "Arrival report",
}


def topic_for(protocol, label):
    if protocol == "ACARS" and isinstance(label, str) and label in _TOPICS:
        return _TOPICS[label]
    return "Digital message"


def _utcnow():
    return datetime.now(timezone.utc)


def _call(value):
    # Normalize only the carrier pair we can unambiguously associate here.
    if isinstance(value, str) and value.isascii() and len(value) <= 16:
        match = re.fullmatch(r"(?:DAL|DL) *0*([1-9][0-9]{0,3})", value.strip().upper())
        if match:
            return "DAL" + match[1]
    return ""


def _address(tail):
    """US civil N-number allocation, excluding I and O in letter suffixes."""
    letters = "ABCDEFGHJKLMNPQRSTUVWXYZ"
    offset = 0xA00001 + (int(tail[1]) - 1) * 101711
    for i, c in enumerate(tail[2:]):
        if c.isalpha():
            remaining = tail[i+2:]
            offset += 1 + letters.index(c) * (25 if i < 3 else 1)
            if len(remaining) == 2:
                offset += 1 + letters.index(remaining[1])
            break
        offset += (601 if i < 3 else 25) + int(c) * (10111, 951, 35, 1)[i]
    return f"{offset:06X}"


def _identity(config, flight, private, now):
    if config.get("datalink_enabled") is not True or not taxi_enabled(config) or not private:
        return None
    window = active_link_window(flight, private, now)
    if not window or not valid_us_registration(window.key.registration):
        return None
    try:
        number = _call(operating_ident(flight, config.get("airline")))
    except ValueError:
        return None
    if not number or number != _call(window.key.callsign):
        return None
    if private.get("ident_icao") and number != _call(private["ident_icao"]):
        return None
    return window


def _observation(frame, key, start, now):
    if not isinstance(frame, dict) or frame.get("type") != "message":
        return None
    aircraft = frame.get("aircraft")
    if not isinstance(aircraft, dict) or _call(aircraft.get("callsign")) != _call(key.callsign):
        return None
    tail, address = aircraft.get("reg"), aircraft.get("icao")
    if not tail and not address:
        return None
    if tail not in (None, "") and (not isinstance(tail, str) or not tail.isascii()
                                    or tail.strip().upper().lstrip(".") != key.registration):
        return None
    if address not in (None, "") and (not isinstance(address, str) or not address.isascii()
                                       or address.strip().upper() != _address(key.registration)):
        return None
    try:
        at = stamp(frame.get("ts"))
    except (ValueError, OverflowError):
        return None
    if not 0 <= (now - at).total_seconds() < WINDOW or at.timestamp() < start:
        return None
    protocol = frame.get("protocol")
    if protocol not in ("acars", "vdl2", "hfdl"):
        return None
    label = frame.get("label")
    # Even unfamiliar two-character codes aren't needed on the household TV.
    if protocol != "acars" or not isinstance(label, str) or label not in _TOPICS:
        label = ""
    return at, protocol.upper(), label


def _reserve(path, now, reserve):
    """Reserve the stream's worst case before connecting. Never persist content."""
    try:
        with path.open("rb") as handle:
            raw = handle.read(2049)
        starts = json.loads(raw) if len(raw) <= 2048 else None
        if not isinstance(starts, list) or len(starts) > MAX_STARTS:
            return False
        starts = [stamp(item) for item in starts]
        if starts != sorted(set(starts)) or (starts and now - starts[-1] < timedelta(minutes=2)):
            return False
        starts = [item for item in starts if now - item < timedelta(days=1)]
    except FileNotFoundError:
        starts = []
    if len(starts) >= MAX_STARTS or reserve(now, keyed=True, link=True, priority=True):
        return False
    private_json(path, [item.isoformat() for item in [*starts, now]])
    return True


class _Lease(threading.Event):
    """A stalled backend must never leave a global stream open indefinitely."""

    def renew(self, fetched, now):
        left = MAX_STATUS_AGE - (now - stamp(fetched)).total_seconds()
        self.deadline = time.monotonic() + min(90, left)

    def is_set(self):
        return super().is_set() or time.monotonic() >= self.deadline


class Datalink:
    def __init__(self, data_dir):
        self._path = data_dir / "adsblol-link-starts.json"
        self._lock = threading.Lock()
        self._worker = self._lease = self._window = None
        self._closed = False
        self._seen = set()
        self._next = 0.

    def _reset(self):
        if self._lease:
            self._lease.set()
        self._window = None
        self._seen.clear()

    def close(self):
        with self._lock:
            self._closed = True
            self._reset()

    def _receive(self, lease, frame):
        now = _utcnow()
        with self._lock:
            if lease is not self._lease or lease.is_set() or not self._window:
                return False
            window = self._window
            item = _observation(frame, window.key, min(window.clocks.values()), now)
            if item:
                self._prune(now)
                self._seen.add(item)
                if len(self._seen) > 999:
                    self._seen.remove(min(self._seen))
        return True

    def _prune(self, now):
        self._seen = {item for item in self._seen if 0 <= (now - item[0]).total_seconds() < WINDOW}

    def _run(self, key, lease, backoff):
        try:
            from .datalink_transport import run_stream
            retry = run_stream(key, lease, lambda frame: self._receive(lease, frame),
                               max_bytes=MAX_BYTES, max_seconds=MAX_SECONDS)
            if retry:
                backoff(_utcnow(), retry)
        except Exception:
            pass  # Never surface transport diagnostics, credentials or payloads.
        finally:
            with self._lock:
                if not lease.is_set():
                    self._next = time.monotonic() + 120

    def poll(self, config, flight, private, now, key_reader, reserve, backoff):
        """One publisher in the normal polling loop. No network I/O on this thread."""
        try:
            window = _identity(config, flight, private, now)
            key = key_reader() if window else None
            with self._lock:
                if self._closed or not key or not window:
                    self._reset()
                    return
                if self._window and self._window.key != window.key:
                    self._reset()
                self._window = window
                self._prune(now)
                if self._worker and self._worker.is_alive():
                    if not self._lease.is_set():
                        self._lease.renew(private["fetched_at"], now)
                    return
                if time.monotonic() < self._next:
                    return
                if not _reserve(self._path, now, reserve):
                    self._next = time.monotonic() + 5
                    return
                self._lease = _Lease()
                self._lease.renew(private["fetched_at"], now)
                self._worker = threading.Thread(target=self._run, args=(key, self._lease, backoff),
                                                name="flightwall-datalink", daemon=True)
                self._worker.start()
        except Exception:
            with self._lock:
                self._reset()
                self._next = time.monotonic() + 120

    def snapshot(self, config, flight, private, now):
        window = _identity(config, flight, private, now)
        with self._lock:
            if not window or not self._window or window.key != self._window.key:
                return None
            fresh = [item for item in self._seen if 0 <= (now - item[0]).total_seconds() < WINDOW
                     and item[0].timestamp() >= min(window.clocks.values())]
            if not fresh:
                return None
            latest, protocol, label = max(fresh)
            return {"source": "ADSB.lol", "flight_id": window.key.flight_id,
                    "provider_flight_id": window.key.provider_id, "protocol": protocol, "label": label,
                    "count": len(fresh), "observed_at": latest.isoformat(),
                    "oldest_at": min(fresh)[0].isoformat()}


def for_scene(state, config, phase, now):
    """Project onto this frame only, including when the animation is paused."""
    row, status = state.get("operating_datalink"), state.get("operating_status")
    if (not row or not isinstance(row, dict) or not isinstance(status, dict)
            or config.get("datalink_enabled") is not True or not taxi_enabled(config)
            or phase not in {"taxi_out", "airborne", "rollout", "taxi_in"}
            or row.get("source") != "ADSB.lol" or row.get("flight_id") != status.get("flight_id")
            or row.get("provider_flight_id") != status.get("provider_flight_id")
            or row.get("protocol") not in PROTOCOLS or type(row.get("count")) is not int
            or not 1 <= row["count"] <= 999 or not isinstance(row.get("label"), str)
            or row["label"] and (row["protocol"] != "ACARS" or row["label"] not in _TOPICS)):
        return None
    try:
        latest, first = stamp(row["observed_at"]), stamp(row["oldest_at"])
        times = status["times"]
        begin = stamp(times.get("actual_out") or times.get("actual_off") or times.get("actual_on"))
        if (not begin <= first <= latest <= now or (now - latest).total_seconds() >= WINDOW
                or (latest - first).total_seconds() >= WINDOW or (row["count"] == 1 and first != latest)):
            return None
    except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
        return None
    result = dict(count=row["count"], age_minutes=int((now - latest).total_seconds() // 60),
                  protocol=row["protocol"], label=row["label"], direction="unknown")
    # During a pause the oldest member can expire before the next snapshot.
    # Only the newest is provably fresh. Do not present an outdated total or
    # expose a message history just to recompute it between backend polls.
    if (now - first).total_seconds() >= WINDOW:
        result["count"] = 1
        if row["count"] > 2:
            result["count_incomplete"] = True
    return result
