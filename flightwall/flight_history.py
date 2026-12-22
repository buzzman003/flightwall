"""Local operating-leg playback. No calendar rows, identities, audio or data link.

Only the backend writes. The TV loads immutable snapshots on demand. Scene
samples are not a video: seek to an observation, never synthesize a position
between observations. The renderer may still animate illustrative artwork.
"""
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from threading import Lock
from typing import NamedTuple

from .config import private_json
from .flight_alerts import operating_ident, provider_gate, stamp
from .flight_scene_data import flight_scene
from .flight_surface import GATE_PHASES, TAXI_PHASES
from .operating_map import distance_miles, route_endpoints
from .taxi_display import _trace, matched_taxi
from .taxi_tracker import MAX_GAP, MAX_POINTS


RETENTION = timedelta(days=30)
_MAX_SAMPLES = 2048
_MAX_BYTES = 4_000_000
_SURFACE = (*TAXI_PHASES, "rollout")
_EVENTS = {"gate_out": ("scheduled_out", "estimated_out"), "taxi_out": ("actual_out",),
           "airborne": (None,), "rollout": ("actual_on",), "taxi_in": ("actual_on",),
           "gate_in": ("actual_in",)}


def flight_key(state):
    """Opaque key shared with the separate radio store, never an authorization."""
    provider = state.get("operating_status") if isinstance(state, dict) else None
    identity = provider.get("provider_flight_id") if isinstance(provider, dict) else None
    if isinstance(identity, str) and 0 < len(identity) <= 512:
        return sha256(("flight-wall-leg-v1:"+identity).encode()).hexdigest()[:32]
    return None


def _utc(ms):
    return datetime.fromtimestamp(ms/1000, timezone.utc)


def _ms(when):
    return round(when.timestamp()*1000)


def _clock(value):
    return _ms(stamp(value)) if value else None


def _number(value, low, high):
    return type(value) in (float, int) and low <= value <= high


class _Frame(NamedTuple):
    # Tuples serialize as arrays. A taxi point occupies one row even after
    # hundreds of later samples, never a copy of the entire preceding trail.
    at: int
    phase: str
    observed: int | None
    lon: float
    lat: float
    altitude: float | None
    speed: float | None
    heading: float | None
    adsb: bool
    broken: bool
    kind: str | None
    event: int | None
    aircraft: str | None
    gate_origin: str | None
    gate_destination: str | None
    stage: str | None

    def valid(self):
        if (type(self.at) is not int or not 0 < self.at < 4_102_444_800_000
                or self.phase not in _EVENTS or self.kind not in _EVENTS[self.phase]
                or self.aircraft not in (None, "B738", "B739")
                or self.stage not in (None, "approach", "rollout", "clear")
                or type(self.adsb) is not bool or type(self.broken) is not bool
                or not _number(self.lon, -180, 180) or not _number(self.lat, -85, 85)):
            return False
        for v, low, high in ((self.altitude,-2000,100000), (self.speed,0,2000), (self.heading,0,360)):
            if v is not None and not _number(v, low, high):
                return False
        if any(g != provider_gate(g) for g in (self.gate_origin, self.gate_destination)):
            return False
        if self.observed is None:
            if self.phase == "airborne" or self.adsb or any(
                    v is not None for v in (self.altitude, self.speed, self.heading)):
                return False
        elif (self.phase in GATE_PHASES or type(self.observed) is not int
              or not 0 <= self.at-self.observed <= 300_000):
            return False
        if self.phase == "airborne":
            return self.event is None
        return type(self.event) is int and abs(self.event-self.at) <= 3_600_000


def _frame(scene):
    return _Frame(_clock(scene["now"]), scene["phase"], _clock(scene["observed_at"]),
                  scene["longitude"], scene["latitude"], scene["altitude_feet"],
                  scene["groundspeed_knots"], scene["heading_degrees"],
                  scene.get("position_source") == "ADSB.lol", False,
                  "actual_on" if scene["phase"] == "rollout" else scene.get("ground_event_kind"),
                  _clock(scene.get("ground_event_at") or scene.get("touchdown_at")),
                  scene.get("aircraft_type"), scene.get("gate_origin"), scene.get("gate_destination"),
                  scene.get("arrival_stage"))


def _taxi_batch(state, config, now, frame, endpoints, key, previous):
    """Validate each changed ground trace once, including late gate-in repairs."""
    if frame.phase not in (*_SURFACE, "gate_in"):
        return (), None
    track = matched_taxi(state, config, "taxi_in" if frame.phase == "rollout" else frame.phase)
    if not track:
        return (), None
    times = state["operating_status"]["times"]
    complete = frame.phase == "gate_in"
    batches = []
    # Compare the allowed point fields, not just count or latest timestamp.
    # A repair can change one intermediate break flag without changing either.
    signature = [key, frame.phase, frame.aircraft]
    for phase, side, kind in (("taxi_out", "origin", "actual_out"), ("taxi_in", "destination", "actual_on")):
        if not complete and (phase == "taxi_out") != (frame.phase == "taxi_out"):
            continue
        points = track.get(side)
        if not isinstance(points, list) or not 1 <= len(points) <= MAX_POINTS:
            continue
        batches.append((phase, side, kind))
        signature.append((phase, times.get(kind), times.get("actual_off" if phase == "taxi_out" else "actual_in"),
                          [(p.get("observed_at"), p.get("longitude"), p.get("latitude"), p.get("ground"),
                            p.get("groundspeed"), p.get("heading"), p.get("altitude_feet"), p.get("break_before"))
                           for p in points if isinstance(p, dict)]))
    if not batches or signature == previous:
        return (), previous
    result = []
    for phase, side, kind in batches:
        trace = _trace(track, phase, times, now, endpoints[side], complete)
        if not trace:
            signature = None  # A future timestamp could be valid on the next check.
        for when, p in trace:
            at = _ms(when)
            result.append(_Frame(at, phase, at, p["longitude"], p["latitude"], None, p.get("groundspeed"),
                                 p.get("heading"), True, p["break_before"], kind, _clock(times[kind]),
                                 frame.aircraft, None, None, None))
    return result, signature


def _art_pose(a, b, at):
    """A visual tween only. The inset, history, timestamps and HUD stay observed."""
    if (not a.at < at < b.at or a.phase != b.phase or a.adsb != b.adsb or b.broken
            or a.observed is None or b.observed is None or a.observed >= b.observed
            or a.phase not in (*_SURFACE, "airborne")):
        return None
    surface = a.phase in _SURFACE
    limit = (MAX_GAP if a.adsb else 30) if surface else (30 if a.adsb else 120)
    seconds = (b.observed-a.observed)/1000
    if (max(b.at-a.at, b.at-b.observed, b.observed-a.observed) > limit*1000
            or distance_miles((a.lon, a.lat), (b.lon, b.lat))*1609.344 >
            30 + seconds*(110 if surface else 360)):
        return None
    f = (at-a.at)/(b.at-a.at)
    def linear(x, y):
        return x+f*(y-x) if x is not None and y is not None else x
    heading = a.heading
    if a.heading is not None and b.heading is not None:
        heading = (a.heading+f*((b.heading-a.heading+180)%360-180))%360
    return dict(longitude=(a.lon+f*((b.lon-a.lon+180)%360-180)+180)%360-180,
                latitude=linear(a.lat,b.lat), heading_degrees=heading,
                altitude_feet=linear(a.altitude,b.altitude), groundspeed_knots=linear(a.speed,b.speed))


class Recording:
    def __init__(self, key, number, origin, destination, samples):
        self.key = key
        self.number = number
        self.origin = origin
        self.destination = destination
        self._samples = tuple(samples)
        self._times = tuple(p.at for p in self._samples)
        self.start = _utc(self._times[0])
        self.end = _utc(self._times[-1])
        self.duration = (self.end-self.start).total_seconds()
        self.label = f"{number}  {origin}-{destination}  {self.start:%b %d} UTC"
        self._ends = route_endpoints({"origin": origin, "destination": destination})
        self._traces = {}
        for phase in TAXI_PHASES:
            points = {}
            for p in self._samples:
                if p.adsb and p.phase in _SURFACE and (p.phase == "taxi_out") == (phase == "taxi_out"):
                    points.setdefault(p.observed, p)
            self._traces[phase] = tuple(points[i] for i in sorted(points))

    def scene_at(self, elapsed_seconds):
        elapsed = min(self.duration, max(0., elapsed_seconds))
        at = self._times[0]+round(elapsed*1000)
        i = bisect_right(self._times, at)-1
        p = self._samples[i]
        phase = p.phase
        age = (at-p.observed)/1000 if p.observed is not None else None
        gap = at-p.at > 300_000
        if phase in _SURFACE:
            limit = MAX_GAP if p.adsb else 120
            gap |= age is None or age > limit or (
                at > p.at and i+1 < len(self._samples) and self._samples[i+1].broken)
        elif phase == "airborne":
            gap |= age > (30 if p.adsb else 300)
        point = p.lon, p.lat
        scene = dict(number=self.number, origin=self.origin, destination=self.destination,
                     phase=phase, now=_utc(at).isoformat(), history_replay=True, history_key=self.key,
                     history_sample_at=_utc(p.at).isoformat(), history_gap=gap,
                     observed_at=_utc(p.observed).isoformat() if p.observed is not None else None,
                     position_age_seconds=age, longitude=p.lon, latitude=p.lat,
                     origin_lonlat=list(self._ends["origin"]), destination_lonlat=list(self._ends["destination"]),
                     remaining_miles=distance_miles(point, self._ends["destination"]),
                     altitude_feet=None if gap else p.altitude,
                     heading_degrees=None if gap else p.heading,
                     groundspeed_knots=None if gap else p.speed, weather=None, weather_station=None)
        for key, value in (("aircraft_type", p.aircraft), ("gate_origin", p.gate_origin),
                           ("gate_destination", p.gate_destination), ("arrival_stage", p.stage)):
            if value and not (key == "arrival_stage" and gap):
                scene[key] = value
        if not gap and i+1 < len(self._samples):
            pose = _art_pose(p, self._samples[i+1], at)
            if pose:
                scene["_render_pose"] = pose
        if p.adsb:
            scene["position_source"] = "ADSB.lol"
        if phase == "rollout":
            scene.update(touchdown_at=_utc(p.event).isoformat(), illustrative_rollout=p.observed is None)
        elif phase != "airborne":
            scene.update(ground_event_kind=p.kind, ground_event_at=_utc(p.event).isoformat(),
                         illustrative_ground=p.observed is None)
        if phase in _SURFACE:
            trace = self._traces["taxi_out" if phase == "taxi_out" else "taxi_in"]
            points = [q for q in trace if q.observed <= at][-MAX_POINTS:]
            scene["taxi_gap"] = gap
            scene["taxi_points"] = [
                dict(longitude=q.lon, latitude=q.lat, observed_at=_utc(q.observed).isoformat(),
                     ground=True, groundspeed=q.speed, heading=q.heading,
                     break_before=q.broken or (j > 0 and q.observed-points[j-1].observed > MAX_GAP*1000))
                for j, q in enumerate(points)]
        return scene


def _retain(rows, now):
    cutoff = now-int(RETENTION.total_seconds()*1000)
    keep = {}
    for key, (number, origin, destination, samples) in sorted(
            rows.items(), key=lambda pair: pair[1][-1][-1].at, reverse=True):
        if samples[-1].at > now or samples[0].at < cutoff:
            continue
        if len(keep) == 2 and (next(iter(keep.values()))[-1][-1].phase == "gate_in"
                              or samples[-1].phase != "gate_in"):
            continue
        keep[key] = (number, origin, destination, samples)
        if len(keep) == 3:
            break
    return keep


class FlightHistory:
    def __init__(self, data_dir):
        self.path = Path(data_dir) / "operating-replay.json"
        self._lock = Lock()
        self._cache = None
        self._signature = None
        self._taxi_signature = None

    def _stat(self):
        if self.path.is_symlink():
            raise ValueError("Unsafe history path")
        try:
            info = self.path.stat()
        except FileNotFoundError:
            return None
        if info.st_size > _MAX_BYTES:
            raise ValueError("Oversized history")
        return info.st_ino, info.st_mtime_ns, info.st_size

    def _read(self):
        signature = self._stat()
        if self._cache is not None and self._signature == signature:
            return self._cache
        self._taxi_signature = None
        rows = {}
        if signature:
            data = json.loads(self.path.read_bytes())
            if not isinstance(data, dict) or len(data) > 3:
                raise ValueError("Invalid history")
            for key, (number, origin, destination, raw) in data.items():
                if (not re.fullmatch("[0-9a-f]{32}", key) or not isinstance(number, str)
                        or len(number) > 10 or operating_ident({"number":number}) != number
                        or not route_endpoints({"origin":origin, "destination":destination})
                        or not isinstance(raw, list) or not 1 <= len(raw) <= _MAX_SAMPLES):
                    continue
                samples = tuple(_Frame(*p) for p in raw)
                if (all(p.valid() for p in samples)
                        and all(a.at < b.at for a,b in zip(samples, samples[1:]))):
                    rows[key] = (number, origin, destination, samples)
        self._signature, self._cache = signature, rows
        return rows

    def _load(self):
        try:
            return self._read()
        except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
            return {}

    def flights(self, now):
        with self._lock:
            if now.utcoffset() is None:
                return []
            return [Recording(key, *leg) for key, leg in _retain(self._load(), _ms(now)).items()
                    if leg[-1][-1].phase != "gate_out"]

    def retained_keys(self, now):
        with self._lock:
            return set(_retain(self._load(), _ms(now))) if now.utcoffset() is not None else set()

    def record(self, state, config, now):
        """Best effort. An unavailable replay store cannot interrupt live TV."""
        if not isinstance(now, datetime) or now.utcoffset() is None:
            return None
        with self._lock:
            try:
                old = self._load()
                rows = _retain(old, _ms(now))
                # The TV's normal scene builder also validates and attaches
                # entire traces. Keep its live-fix checks, but handle the
                # batches separately here so idle polls do not reparse them.
                source = state
                if isinstance(state.get("operating_taxi"), dict) and not state.get("taxi_replay_phase"):
                    source = dict(state, operating_taxi=dict(state["operating_taxi"], origin=None, destination=None))
                scene = flight_scene(source, now, config)
                if scene and (scene.get("preview") or scene.get("taxi_replay")):
                    return None
                key = flight_key(state) if scene else None
                if key:
                    identity = (scene["number"], scene["origin"], scene["destination"])
                    current = _frame(scene)
                    previous = rows.get(key, (*identity, ()))
                    if previous[:3] != identity or not current.valid():
                        return None
                    samples = previous[-1]
                    if samples and samples[-1].at > current.at:
                        return scene
                    batch, signature = _taxi_batch(state, config, now, current, route_endpoints(scene),
                                                    key, self._taxi_signature)
                    # Breaks belong to the trace. A repeated live fix cannot
                    # erase one, nor should it add another timestamp to disk.
                    repeat = samples and samples[-1]._replace(at=current.at, broken=False) == current and (
                        current.observed is not None or current.at-samples[-1].at < 60_000)
                    if repeat and not batch and rows == old:
                        return scene
                    by_time = {p.at:p for p in samples}
                    if not repeat:
                        prior = by_time.get(current.at)
                        by_time[current.at] = current._replace(broken=True) if prior and prior.broken else current
                    for p in batch:
                        if p.valid():
                            existing = by_time.setdefault(p.at, p)
                            if p.broken and not existing.broken:
                                by_time[p.at] = existing._replace(broken=True)
                    ordered = sorted(by_time)
                    if len(ordered) > _MAX_SAMPLES:
                        # Thin older data evenly, preserving first and newest fixes.
                        ordered = ordered[:_MAX_SAMPLES:2] + ordered[_MAX_SAMPLES:]
                    rows[key] = (*identity, tuple(by_time[i] for i in ordered))
                    rows = _retain(rows, _ms(now))
                if rows != old and not self.path.is_symlink():
                    private_json(self.path, rows)
                    self._signature, self._cache = self._stat(), rows
                if key:
                    self._taxi_signature = signature
                return scene if key else None
            except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
                return None
