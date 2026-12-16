"""Short-lived ADSB.lol observations for one matched operating flight.

Only FlightAware supplies the flight identity, phase and gate clocks. A V2
observation must independently match the registration AND ATC callsign before
we trust an ICAO address for recent readsb history. Only airport-level surface
reception counts survive the process.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from threading import Lock
from time import monotonic
from typing import NamedTuple

from .arrival import GATE_SECONDS, ILLUSTRATION_SECONDS, MAX_TAXI_SECONDS, arrival_stage
from .calendar_visibility import event_is_inactive
from .config import private_json
from .flight_alerts import provider_timeline, stamp, valid_us_registration, within_tracking_window
from .flight_surface import _elevations
from .operating_map import _airports, distance_miles, route_endpoints


MAX_FIX_AGE = 30
MAX_GAP = 20
MAX_POINTS = 100
COVERAGE_FILE = "taxi-coverage.json"
SIDES = ("origin", "destination")
GROUND = ("taxi_out", "taxi_in", "rollout")


def read_coverage(data_dir):
    """Read just anonymous counts. Do not re-emit unrecognized fields."""
    path = Path(data_dir) / COVERAGE_FILE
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 128_000:
            return {}
        records = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(records, dict):
            return {}
        return {code: {"samples": row["samples"], "hits": row["hits"]}
                for code, row in records.items() if code in _airports() and isinstance(row, dict)
                and type(row.get("hits")) is int and type(row.get("samples")) is int
                and 0 <= row["hits"] <= row["samples"] <= 1_000_000_000}
    except (OSError, ValueError, RecursionError):
        return {}


def _text(value):
    return value.strip().upper() if isinstance(value, str) and value.isascii() else ""


def _number(value, low, high):
    return type(value) in (float, int) and low <= value <= high


class _Identity(NamedTuple):
    flight_id: str
    provider_id: str
    number: str
    origin: str
    destination: str
    start: str
    end: str
    registration: str
    callsign: str


@dataclass(frozen=True)
class _Window:
    key: _Identity
    phase: str
    endpoints: dict
    clocks: dict

    @property
    def side(self):
        return "origin" if self.phase in ("gate_out", "taxi_out", "takeoff") else "destination"

    @property
    def airport(self):
        return self.key.origin if self.side == "origin" else self.key.destination

    def bounds(self, side, now):
        start, end = ("gate_out", "takeoff") if side == "origin" else ("landing", "gate_in")
        begin = self.clocks.get(start, float("inf"))
        return begin, min(now, self.clocks.get(end, now), begin + MAX_TAXI_SECONDS)


def _window(flight, status, live, now, *, include_cruise=False):
    """Recheck the independent roster, provider identity and OOOI on every read."""
    try:
        if (not isinstance(now, datetime) or now.utcoffset() is None
                or not isinstance(flight, dict) or not isinstance(status, dict)
                or any(flight.get(k) for k in ("deadhead", "standby", "commute_role", "traveler", "cancelled", "status"))
                or event_is_inactive(flight) or not within_tracking_window(flight, now, status)
                or not all(isinstance(s, str) and s.strip() for s in
                           (flight.get("id"), flight.get("number"), status.get("provider_flight_id")))
                or status.get("flight_id") != flight["id"]
                or any(status.get(k) != flight.get(k) for k in ("number", "origin", "destination"))):
            return None
        tail = _text(status.get("registration"))
        call = _text(status.get("atc_ident") or status.get("ident_icao"))
        if (not (valid_us_registration(tail) or re.fullmatch(r"[A-Z0-9]{1,3}-[A-Z0-9]{2,6}", tail))
                or not re.fullmatch(r"[A-Z]{3}[A-Z0-9]{1,5}", call)):
            return None
        endpoints = route_endpoints(flight)
        timeline = provider_timeline(status, now)
        if not endpoints or not timeline:
            return None
        phase = timeline["phase"]
        expected = {"scheduled": "scheduled", "taxi_out": "departed_gate", "airborne": "airborne",
                    "taxi_in": "landed", "at_gate": "at_gate"}
        if phase not in expected or expected[phase] != status.get("phase"):
            return None
        clocks = {k: stamp(t).timestamp() for k, t in timeline["events"].items()}
        times = status["times"]
        if (len(clocks) != sum(bool(times.get("actual_" + k)) for k in ("out", "off", "on", "in"))
                or any(t < stamp(flight["start"]).timestamp() - 4 * 3600 for t in clocks.values())):
            return None
        at = now.timestamp()
        if phase == "scheduled":
            gate = stamp(times.get("estimated_out") or times.get("scheduled_out"))
            if not (0 < gate.timestamp() - at <= GATE_SECONDS or stamp(timeline["fetched_at"]) < gate <= now):
                return None
            phase = "gate_out"
        elif phase == "at_gate":
            if at - clocks["gate_in"] >= GATE_SECONDS:
                return None
            phase = "gate_in"
        elif phase == "airborne" and not include_cruise:
            if arrival_stage(flight, status, live, now) == "approach":
                phase = "approach"
            elif at - clocks["takeoff"] < 120:
                phase = "takeoff"
            else:
                return None  # Leave cruise to the normal FlightAware schedule.
        elif phase != "airborne":
            age = at - clocks["gate_out" if phase == "taxi_out" else "landing"]
            if age >= MAX_TAXI_SECONDS:
                return None
            if phase == "taxi_in":
                stage = arrival_stage(flight, status, live, now)
                if stage == "rollout" or (not stage and age < ILLUSTRATION_SECONDS):
                    phase = "rollout"
        key = _Identity(flight["id"], status["provider_flight_id"], flight["number"], flight["origin"],
                        flight["destination"], flight["start"], flight["end"], tail, call)
        return _Window(key, phase, endpoints, clocks)
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
        return None


def active_link_window(flight, status, now):
    """Use the same validated leg throughout cruise without widening taxi polling."""
    window = _window(flight, status, None, now, include_cruise=True)
    if window and window.phase in {"taxi_out", "airborne", "rollout", "taxi_in"}:
        return window


def _point(window, when, lat, lon, altitude, speed, track, *, gap=False):
    ground = altitude == "ground"
    if (not _number(lat, -85, 85) or not _number(lon, -180, 180)
            or speed is not None and not _number(speed, 0, 230 if ground else 650)
            or track is not None and not _number(track, 0, 360)):
        return None
    side = window.side
    miles = distance_miles((lon, lat), window.endpoints[side])
    if (miles > (5 if ground else 35)
            or miles >= distance_miles((lon, lat), window.endpoints["destination" if side == "origin" else "origin"])):
        return None
    if not ground:
        elevation = _elevations().get(window.airport)
        if elevation is None or not _number(altitude, elevation - 300, elevation + 5000):
            return None
    return {"observed_at": datetime.fromtimestamp(when, timezone.utc).isoformat(),
            "latitude": lat, "longitude": lon, "groundspeed": speed, "heading": track,
            "ground": ground, "altitude_feet": None if ground else int(altitude), "break_before": gap}


def _observation(payload, window, at):
    """Return a radio identity and dated point, never the raw V2 row."""
    now_ms = payload.get("now")
    rows = payload.get("ac")
    if not isinstance(rows, list) or not _number(now_ms, (at - MAX_FIX_AGE) * 1000, (at + 2) * 1000):
        raise ValueError("Invalid or stale V2 snapshot")
    if len(rows) != 1 or not isinstance(rows[0], dict):
        return None
    row = rows[0]
    address = _text(row.get("hex")).lower()
    age = row.get("seen_pos")
    if (_text(row.get("r")) != window.key.registration or _text(row.get("flight")) != window.key.callsign
            or not re.fullmatch("[0-9a-f]{6}", address) or address in ("000000", "ffffff")
            or not _number(age, 0, MAX_FIX_AGE)):
        return None
    # V2 and readsb construct the same time by different floating point
    # arithmetic. Key both at ISO microsecond precision to avoid duplicates.
    when = round(now_ms / 1000 - age, 6)
    if not 0 <= at - when <= MAX_FIX_AGE:
        return None
    track = row.get("track")
    point = _point(window, when, row.get("lat"), row.get("lon"), row.get("alt_baro"), row.get("gs"),
                   track if track is not None else row.get("true_heading"))
    if point is None:
        return None
    if window.phase == "gate_out":
        return (address, when, point) if point["ground"] else None
    if point["ground"]:
        begin, end = window.bounds(window.side, at)
        if window.phase not in GROUND or not begin <= when <= end:
            return None
    elif window.phase not in ("approach", "takeoff") or when < window.clocks["takeoff"]:
        return None
    return address, when, point


def _history(payload, address, window, at):
    """Only explicitly ground-tagged rows within this airport's actual clock window."""
    base = payload.get("timestamp")
    rows = payload.get("trace")
    if (_text(payload.get("icao")).lower() != address
            or payload.get("r") and _text(payload["r"]) != window.key.registration
            or not _number(base, at - 2 * 86400, at)
            or not isinstance(rows, list) or len(rows) > 10_000):
        return {}
    begin, end = window.bounds(window.side, at)
    result = {}
    matching, gap, prev = True, False, -1
    for row in rows:
        if not isinstance(row, list) or len(row) < 7 or not _number(row[0], 0, 2 * 86400):
            gap = True
            continue
        when = round(base + row[0], 6)
        if when < prev:
            return {}
        prev = when
        meta = row[8] if len(row) > 8 and isinstance(row[8], dict) else {}
        if meta.get("flight"):
            matching = _text(meta["flight"]) == window.key.callsign
        if (not matching or not begin <= when <= end or row[3] != "ground"
                or type(row[6]) is not int or not 0 <= row[6] <= 255):
            gap = True
            continue
        point = _point(window, when, *row[1:6], gap=gap or bool(row[6] & 3))
        gap = point is None
        if point:
            result[when] = point
    return result


def _trail(points, begin, end):
    """Flag holes before thinning. Keep endpoints on each side of every gap."""
    result, keep = [], set()
    previous = None
    for when, point in sorted(points.items()):
        if not begin <= when <= end:
            continue
        gap = point["break_before"]
        if previous:
            elapsed = when - previous[0]
            distance = distance_miles(previous[1], (point["longitude"], point["latitude"]))
            # Allow radio jitter plus up to ~230 kt on the runway.
            gap |= elapsed > MAX_GAP or distance > .025 + .074 * elapsed
            if gap:
                keep.update((len(result) - 1, len(result)))
        result.append(dict(point, break_before=gap))
        previous = when, (point["longitude"], point["latitude"])
    if len(result) <= MAX_POINTS:
        return result
    keep.update((0, len(result) - 1))
    if len(keep) >= MAX_POINTS:
        return result[-MAX_POINTS:]
    rest = [i for i in range(len(result)) if i not in keep]
    slots = MAX_POINTS - len(keep)
    keep.update(rest[int((i + .5) * len(rest) / slots)] for i in range(slots))
    return [result[i] for i in sorted(keep)]


@dataclass
class _Leg:
    key: _Identity
    address: str = ""
    side: str = ""
    phase: str = ""
    live: tuple | None = None
    provider_fix: dict | None = None
    points: dict = field(default_factory=lambda: {s: {} for s in SIDES})
    live_due: float = 0
    trace_due: float = 0

    def add(self, side, incoming):
        points = self.points[side]
        for when, point in incoming.items():
            if when not in points or point["break_before"]:
                points[when] = point
        if len(points) > 2048:
            self.points[side] = dict(sorted(points.items())[-2048:])


class TaxiTracker:
    """One HTTP request at most per poll. Network I/O never blocks TV snapshots."""

    def __init__(self, data_dir):
        self._path = Path(data_dir) / COVERAGE_FILE
        self._coverage = read_coverage(data_dir)
        self._lock = Lock()
        self._leg = None
        self._busy = False
        self._due = 0
        self._failures = 0

    def reset(self):
        with self._lock:
            self._leg = None  # Also invalidates any in-flight response.

    def _record(self, airport, hit):
        record = self._coverage.setdefault(airport, {"samples": 0, "hits": 0})
        record["samples"] += 1
        record["hits"] += int(hit)

    def _retire(self, flight, status, now):
        """Hold through cruise and brief provider gaps, never across a reassignment."""
        if self._leg is None:
            return
        key = self._leg.key
        if not isinstance(flight, dict) or flight.get("id") != key.flight_id:
            self._leg = None
            return
        if not isinstance(status, dict):
            return
        if (status.get("cancelled") or status.get("diverted")
                or status.get("phase") in ("blocked", "tracking_ended")
                or status.get("provider_flight_id") and status["provider_flight_id"] != key.provider_id
                or status.get("registration") and _text(status["registration"]) != key.registration):
            self._leg = None
            return
        if status.get("phase") == "at_gate":
            try:
                if (now - stamp(status["times"]["actual_in"])).total_seconds() >= GATE_SECONDS:
                    self._leg = None
            except (KeyError, TypeError, ValueError, OverflowError):
                pass

    def poll(self, flight, status, live, now, fetch):
        window = _window(flight, status, live, now)
        with self._lock:
            if window is None:
                self._retire(flight, status, now)
                return
            if self._leg is None or self._leg.key != window.key:
                self._leg = _Leg(window.key)
            leg = self._leg
            leg.provider_fix = dict(live) if isinstance(live, dict) else None
            at = now.timestamp()
            if self._busy or at < self._due or window.phase == "gate_in":
                return
            if leg.side != window.side:
                leg.side, leg.live, leg.trace_due = window.side, None, 0
            if leg.phase != window.phase:
                leg.phase, leg.live_due = window.phase, 0
            # Interleave one history repair between live polls, only while
            # we've recently seen this tail + callsign at this airport.
            trace = (window.phase in GROUND and leg.live and leg.live[1]["ground"]
                     and 0 <= at - leg.live[0] <= MAX_FIX_AGE and at >= leg.trace_due
                     and (at < leg.live_due or (not leg.trace_due and at - leg.live[0] < 10)))
            if not trace and at < leg.live_due:
                return
            path = f"/1/trace/recent/{leg.address}" if trace else f"/v2/reg/{window.key.registration}"
            self._busy = True
            self._due = at + 5
        save = False
        try:
            started = monotonic()
            payload = fetch(path)
            # Snapshot clocks refer to the provider, occasionally a fraction
            # of a second after our request began. Do not re-date observations.
            received = at + (monotonic() - started)
            if not isinstance(payload, dict):
                raise ValueError("Invalid ADSB response")
            if trace:
                history = _history(payload, leg.address, window, received)
            else:
                result = _observation(payload, window, received)
            with self._lock:
                if self._leg is not leg:
                    return
                self._failures = 0
                if trace:
                    leg.add(window.side, history)
                    leg.trace_due = at + 60
                    return
                leg.live_due = at + (30 if window.phase == "gate_out" else 10)
                if result and leg.address and result[0] != leg.address:
                    # Never splice together two ICAO addresses, even if the
                    # transmitted callsign and registration stayed the same.
                    self._leg = None
                    return
                if window.phase in GROUND:
                    self._record(window.airport, bool(result))
                    save = True
                if not result:
                    if payload.get("ac"):
                        leg.live = None
                    return
                address, when, point = result
                leg.address = address
                if window.phase == "gate_out":
                    return
                if leg.live is None or when >= leg.live[0]:
                    leg.live = when, point
                if point["ground"]:
                    leg.add(window.side, {when: point})
                if window.phase in ("takeoff", "approach", "rollout") or (point["groundspeed"] or 0) >= 40:
                    leg.live_due = at + 5
        except (OSError, RuntimeError, ValueError, OverflowError, TypeError, RecursionError) as exc:
            with self._lock:
                code = getattr(exc, "code", None)
                if trace and code == 404:
                    leg.trace_due = at + 180
                else:
                    self._failures = min(self._failures + 1, 6)
                    pause = 300 if code in (401, 403, 429) or isinstance(exc, RuntimeError) else 15
                    self._due = at + min(1800, pause * 2 ** (self._failures - 1))
        finally:
            if save:
                # A slow fsync must not block the display. _busy continues
                # to serialize writers while the file is being replaced.
                try:
                    private_json(self._path, self._coverage)
                except OSError:
                    pass
            with self._lock:
                self._busy = False

    def snapshot(self, flight, status, now):
        with self._lock:
            leg = self._leg
            if not leg:
                return None
            window = _window(flight, status, leg.provider_fix, now)
            if not window or window.key != leg.key:
                return None
            at = now.timestamp()
            trails = {side: _trail(leg.points[side], *window.bounds(side, at)) for side in SIDES}
            live = None
            if leg.live and window.side == leg.side and 0 <= at - leg.live[0] <= MAX_FIX_AGE:
                when, point = leg.live
                if window.phase in GROUND and point["ground"]:
                    begin, end = window.bounds(leg.side, at)
                    if begin <= when <= end:
                        live = dict(point)
                elif (window.phase in ("approach", "takeoff") and not point["ground"]
                      and when >= window.clocks["takeoff"]):
                    live = dict(point)
            coverage = {s: dict(self._coverage.get(flight[s], {"samples": 0, "hits": 0})) for s in SIDES}
            return {"flight_id": flight["id"], "provider_flight_id": status["provider_flight_id"],
                    "source": "ADSB.lol", "phase": window.phase, "live": live, "coverage": coverage, **trails}
