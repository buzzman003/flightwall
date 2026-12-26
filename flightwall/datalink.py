"""Read-only family data-link activity. No saved message or aircraft history."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import re
import threading
import time

from .airframes import AirframesClient, routine_uplink, systems_header
from .config import private_json
from .flight_alerts import MAX_STATUS_AGE, operating_ident, stamp, valid_us_registration
from .rotation_grants import early_tracking, routine_text
from .taxi_display import taxi_enabled
from .taxi_tracker import active_link_window

WINDOW = 15 * 60
MAX_STARTS = 8
MAX_BYTES = 64_000_000
MAX_SECONDS = 3 * 3600
PROTOCOLS = ("ACARS", "VDL2", "HFDL")
AIRFRAMES_INTERVAL = 60
_SOURCES = ("ADSB.lol", "Airframes.io", "ADSB.lol + Airframes.io")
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
    if protocol in ("ACARS", "VDL2") and isinstance(label, str) and label in _TOPICS:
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
    if protocol not in ("acars", "vdl2") or not isinstance(label, str) or label not in _TOPICS:
        label = ""
    return at, protocol.upper(), label


def _airframes_observation(row, key, start, now):
    """Apply the same flight, tail, time and topic checks to a REST result."""
    if not isinstance(row, dict) or row.get("error") not in (None, 0):
        return None
    source = row.get("sourceType")
    if not isinstance(source, str):
        return None
    protocol = {"acars": "acars", "vdl": "vdl2", "vdl2": "vdl2", "hfdl": "hfdl"}.get(source.lower())
    if not protocol:
        return None
    flight = row.get("flight")
    if flight is not None and not isinstance(flight, dict):
        return None
    calls = [row.get("flightNumber")]
    if flight:
        calls.extend(flight.get(k) for k in ("flight", "flightIcao", "flightIata"))
    calls = [value for value in calls if value not in (None, "")]
    if not calls or any(_call(value) != _call(key.callsign) for value in calls):
        return None
    address = _address(key.registration)
    sides = [isinstance(row.get(k), str) and row[k].upper() == address for k in ("fromHex", "toHex")]
    direction = row.get("linkDirection")
    if sum(sides) != 1 or direction not in (None, "", "downlink" if sides[0] else "uplink"):
        return None
    return _observation({"type": "message", "protocol": protocol, "ts": row.get("timestamp"),
                         "label": row.get("label"),
                         "aircraft": {"callsign": calls[0], "reg": row.get("tail"), "icao": address}},
                        key, start, now)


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
        self._airframes = AirframesClient(data_dir)
        self._airframes_worker = self._airframes_lease = None
        self._airframes_seen = set()
        self._uplink = self._systems = None
        self._airframes_next = 0.

    def _stop_stream(self):
        if self._lease:
            self._lease.set()
        self._seen.clear()

    def _stop_airframes(self):
        if self._airframes_lease:
            self._airframes_lease.set()
        self._airframes_seen.clear()
        self._uplink = self._systems = None

    def _reset(self):
        self._stop_stream()
        self._stop_airframes()
        self._window = None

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
        self._airframes_seen = {item for item in self._airframes_seen
                                if 0 <= (now - item[0]).total_seconds() < WINDOW}
        if self._uplink and self._uplink[0] not in self._airframes_seen:
            self._uplink = None
        if self._systems and self._systems[0] not in self._airframes_seen:
            self._systems = None

    def _run_airframes(self, lease, window, now, routine):
        """One bounded request. Discard a response after any change of eligibility."""
        try:
            if lease.is_set():
                return
            address = _address(window.key.registration)
            rows = self._airframes.messages(address, now, **({"routine": True} if routine else {}))
            if lease.is_set() or not self._airframes.enabled:
                return
            items, uplink, systems = set(), None, None
            for row in rows:
                item = _airframes_observation(row, window.key, min(window.clocks.values()), now)
                if not item:
                    continue
                items.add(item)
                if (routine and item[1] in ("ACARS", "VDL2") and row.get("linkDirection") == "uplink"
                        and isinstance(row.get("toHex"), str) and row["toHex"].upper() == address
                        and (line := routine_uplink(row.get("excerpt")))
                        and (not uplink or item[0] > uplink[0][0])):
                    uplink = item, line
                if (routine and item[1] in ("ACARS", "VDL2") and item[2] == "H1"
                        and row.get("linkDirection") == "downlink"
                        and str(row.get("fromHex")).upper() == address
                        and (header := systems_header(row.get("systems_header")))
                        and (not systems or item[0] > systems[0][0])):
                    systems = item, header
            with self._lock:
                if (lease is not self._airframes_lease or lease.is_set() or not self._window
                        or self._window.key != window.key):
                    return
                self._airframes_seen.update(items)
                if len(self._airframes_seen) > 999:
                    self._airframes_seen = set(sorted(self._airframes_seen)[-999:])
                if uplink and (not self._uplink or uplink[0][0] > self._uplink[0][0]):
                    self._uplink = uplink
                if systems and (not self._systems or systems[0][0] > self._systems[0][0]):
                    self._systems = systems
        except Exception:
            pass  # No payloads, account diagnostics or identifiers in logs.

    def _poll_airframes(self, window, fetched, now, config, flight):
        if not self._airframes.enabled:
            self._stop_airframes()
            return
        if (time.monotonic() < self._airframes_next
                or self._airframes_worker and self._airframes_worker.is_alive()):
            return
        self._airframes_next = time.monotonic() + AIRFRAMES_INTERVAL
        self._airframes_lease = _Lease()
        self._airframes_lease.renew(fetched, now)
        routine = (early_tracking(self._path.parent, config, flight, now) or
                   routine_text(self._path.parent, config, flight, now))
        self._airframes_worker = threading.Thread(target=self._run_airframes,
            args=(self._airframes_lease, window, now, routine), name="flightwall-link-airframes", daemon=True)
        self._airframes_worker.start()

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
        except Exception:
            window = None
        try:
            key = key_reader() if window else None
        except Exception:
            key = None
        with self._lock:
            if self._closed or not window:
                self._reset()
                return
            if self._window and self._window.key != window.key:
                self._reset()
            self._window = window
            self._prune(now)
            try:
                self._poll_airframes(window, private["fetched_at"], now, config, flight)
            except Exception:
                self._stop_airframes()
            try:
                if not key:
                    self._stop_stream()
                    return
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
                self._stop_stream()
                self._next = time.monotonic() + 120

    def replay_seconds(self, config, flight, private, now):
        """Read confirmed Airframes activity before folding in the live stream."""
        window = _identity(config, flight, private, now)
        if not window or not self._airframes.enabled:
            return set()
        with self._lock:
            if not self._window or window.key != self._window.key:
                return set()
            start = min(window.clocks.values())
            return {int(at.timestamp()) for at, protocol, label in self._airframes_seen
                    if protocol == "VDL2" and label != "Q0"
                    and 0 <= (now - at).total_seconds() < WINDOW and at.timestamp() >= start}

    def snapshot(self, config, flight, private, now):
        window = _identity(config, flight, private, now)
        with self._lock:
            if not window or not self._window or window.key != self._window.key:
                return None
            start = min(window.clocks.values())

            def recent(items, preferred):
                # Receiver precision varies. Count each protocol and label once
                # per UTC second, without retaining message IDs or content.
                reports = {}
                for at, protocol, label in items:
                    if 0 <= (now - at).total_seconds() < WINDOW and at.timestamp() >= start:
                        token = (at.replace(microsecond=0), protocol, label)
                        report = (at, preferred, protocol, label)
                        reports[token] = max(report, reports.get(token, report))
                return reports

            airframes = recent(self._airframes_seen, preferred=True)
            stream = recent(self._seen, preferred=False)
            # Airframes owns matches even if the stream arrived later. Unique
            # stream reports still appear immediately between Airframes polls.
            fresh = sorted((stream | airframes).values())[-999:]
            if not fresh:
                return None
            latest, _, protocol, label = fresh[-1]
            source = _SOURCES[2] if airframes and stream else _SOURCES[1] if airframes else _SOURCES[0]
            result = {"source": source, "flight_id": window.key.flight_id,
                      "provider_flight_id": window.key.provider_id, "protocol": protocol, "label": label,
                      "count": len(fresh), "observed_at": latest.isoformat(),
                      "oldest_at": fresh[0][0].isoformat()}
            # A downlink or acknowledgment must not be mistaken for the last
            # received message. Keep its time and protocol separate in transit.
            if self._uplink:
                (at, protocol, label), line = self._uplink
                if (self._uplink[0] in self._airframes_seen and fresh[0][0] <= at <= latest
                        and self._airframes.enabled and (early_tracking(self._path.parent, config, flight, now)
                        or routine_text(self._path.parent, config, flight, now))):
                    result["uplink"] = dict(excerpt=line, observed_at=at.isoformat(), protocol=protocol, label=label)
                else:
                    self._uplink = None
            if self._systems:
                (at, protocol, label), header = self._systems
                if (self._systems[0] in self._airframes_seen and fresh[0][0] <= at <= latest
                        and self._airframes.enabled and routine_text(self._path.parent, config, flight, now)):
                    if "uplink" not in result:
                        result["systems"] = dict(header=header, observed_at=at.isoformat(),
                                                 protocol=protocol, label=label)
                else:
                    self._systems = None
            return result


def for_scene(state, config, phase, now):
    """Project onto this frame only, including when the animation is paused."""
    row, status = state.get("operating_datalink"), state.get("operating_status")
    if (not row or not isinstance(row, dict) or not isinstance(status, dict)
            or config.get("datalink_enabled") is not True or not taxi_enabled(config)
            or phase not in {"taxi_out", "airborne", "rollout", "taxi_in"}
            or row.get("source") not in _SOURCES or row.get("flight_id") != status.get("flight_id")
            or row.get("provider_flight_id") != status.get("provider_flight_id")
            or row.get("protocol") not in PROTOCOLS or type(row.get("count")) is not int
            or not 1 <= row["count"] <= 999 or not isinstance(row.get("label"), str)
            or row["label"] and (row["protocol"] not in ("ACARS", "VDL2") or row["label"] not in _TOPICS)):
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
    if row["source"] != "ADSB.lol":
        result["source"] = row["source"]
    # During a pause the oldest member can expire before the next snapshot.
    # Only the newest is provably fresh. Do not present an outdated total or
    # expose a message history just to recompute it between backend polls.
    if (now - first).total_seconds() >= WINDOW:
        result["count"] = 1
        if row["count"] > 2:
            result["count_incomplete"] = True
    systems = row.get("systems")
    if (row["source"] != "ADSB.lol" and isinstance(systems, dict)
            and config.get("flightaware_household_gate_tracking_enabled") is True
            and systems.get("protocol") in ("ACARS", "VDL2") and systems.get("label") == "H1"
            and (header := systems_header(systems.get("header"))) and header == systems["header"]):
        try:
            at = stamp(systems.get("observed_at"))
        except (ValueError, OverflowError):
            return result
        if first <= at <= latest and (now - at).total_seconds() < WINDOW:
            result.update(direction="downlink", excerpt=header, age_minutes=int((now-at).total_seconds() // 60),
                          protocol=systems["protocol"], label="H1")
    uplink = row.get("uplink")
    if (row["source"] != "ADSB.lol" and isinstance(uplink, dict)
            and config.get("flightaware_household_gate_tracking_enabled") is True
            and uplink.get("protocol") in ("ACARS", "VDL2") and isinstance(uplink.get("label"), str)
            and (not uplink["label"] or uplink["label"] in _TOPICS)
            and (line := routine_uplink(uplink.get("excerpt")))):
        try:
            at = stamp(uplink.get("observed_at"))
        except (ValueError, OverflowError):
            return result
        if first <= at <= latest and (now - at).total_seconds() < WINDOW:
            result.update(direction="uplink", excerpt=line, observed_at=at.isoformat(),
                          age_minutes=int((now-at).total_seconds() // 60),
                          protocol=uplink["protocol"], label=uplink["label"])
    return result
