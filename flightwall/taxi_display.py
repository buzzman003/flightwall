"""Display-only ADSB.lol observations and time-compressed gate replays.

The caller has already checked the operating roster leg, provider timeline
and card visibility. Neither the cursor nor the display persists a track.
"""
from __future__ import annotations

import math

from .flight_alerts import stamp
from .operating_map import distance_miles
from .taxi_tracker import MAX_FIX_AGE, MAX_POINTS


REPLAY_SECONDS = 20
GATE_INTRO_SECONDS = 5
_SIDES = {"taxi_in": "destination", "taxi_out": "origin"}
_EVENTS = {"taxi_in": ("actual_on", "actual_in"), "taxi_out": ("actual_out", "actual_off")}
_PHASES = {"taxi_out": ("taxi_out",), "taxi_in": ("rollout", "taxi_in"),
           "airborne": ("takeoff", "approach"), "gate_in": ("gate_in",)}
_POINT_KEYS = frozenset(("latitude", "longitude", "observed_at", "ground", "groundspeed", "heading",
                         "altitude_feet", "break_before"))


def taxi_enabled(config):
    return (all(config.get(key) is True for key in ("taxi_tracking_enabled", "flightaware_enabled", "nearby_enabled"))
            and config.get("guest_mode") is False and config.get("demo") is False)


def matched_taxi(state, config, phase):
    track = state.get("operating_taxi")
    provider = state["operating_status"]
    if (isinstance(track, dict) and taxi_enabled(config) and track.get("source") == "ADSB.lol"
            and track.get("phase") in _PHASES.get(phase, ())
            and track.get("flight_id") == provider["flight_id"]
            and track.get("provider_flight_id") == provider["provider_flight_id"]):
        return track
    return None


def _numeric(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def _valid_point(point, ground):
    return (isinstance(point, dict) and point.get("ground") is ground
            and _numeric(point.get("latitude"), -85, 85)
            and _numeric(point.get("longitude"), -180, 180)
            and (point.get("heading") is None or _numeric(point["heading"], 0, 360))
            and (point.get("groundspeed") is None or _numeric(point["groundspeed"], 0, 230 if ground else 650))
            and (point.get("altitude_feet") is None if ground else _numeric(point.get("altitude_feet"), -2000, 100000)))


def _coords(point):
    return point["longitude"], point["latitude"]


def recent_fix(track, phase, event, now, endpoints):
    """Keep observed times and sources distinct from FlightAware positions."""
    point = track.get("live")
    if phase == "gate_in" or not _valid_point(point, phase != "airborne"):
        return None
    try:
        observed = stamp(point.get("observed_at"))
    except (ValueError, OverflowError):
        return None
    if observed < event or not 0 <= (now - observed).total_seconds() <= MAX_FIX_AGE:
        return None
    takeoff = track["phase"] == "takeoff"
    if takeoff and (now - event).total_seconds() >= 120:
        return None
    side = "origin" if takeoff or phase == "taxi_out" else "destination"
    if distance_miles(_coords(point), endpoints[side]) > (35 if phase == "airborne" else 5):
        return None
    return {"source": track["source"], "flight_id": track["flight_id"],
            "provider_flight_id": track["provider_flight_id"], "observed_at": observed.isoformat(),
            "latitude": point["latitude"], "longitude": point["longitude"],
            "altitude": point.get("altitude_feet"), "altitude_units": "feet",
            "groundspeed": point.get("groundspeed"), "heading": point.get("heading")}


def _trace(track, phase, times, now, endpoint, replay):
    """Recheck each end against its own actual clocks, never a scheduled time."""
    raw = track.get(_SIDES[phase])
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_POINTS:
        return []
    start, stop = _EVENTS[phase]
    try:
        first, last = stamp(times.get(start)), stamp(times.get(stop)) if replay else now
        trace = []
        for point in raw:
            if (not _valid_point(point, True) or type(point.get("break_before")) is not bool
                    or distance_miles(_coords(point), endpoint) > 5):
                return []
            when = stamp(point.get("observed_at"))
            if not first <= when <= last <= now or (trace and when <= trace[-1][0]):
                return []
            if not _POINT_KEYS.issuperset(point):
                point = {key: point[key] for key in _POINT_KEYS if key in point}
            trace.append((when, point))
        return trace
    except (ValueError, OverflowError):
        return []


def _coverage(track, phase):
    coverage = track.get("coverage")
    if isinstance(coverage, dict):
        counts = coverage.get(_SIDES[phase])
        if (isinstance(counts, dict) and all(type(counts.get(k)) is int for k in ("samples", "hits"))
                and 0 <= counts["hits"] <= counts["samples"]):
            return {"taxi_coverage": {"samples": counts["samples"], "hits": counts["hits"]}}
    return {}


def _artwork_bearing(scene):
    """Rotate artwork from adjacent observations only. Do not invent telemetry."""
    points = scene.get("taxi_points", [])
    if (scene.get("heading_degrees") is not None or scene.get("taxi_gap") or len(points) < 2
            or points[-1]["break_before"] or scene.get("position_source") != "ADSB.lol"
            or _coords(points[-1]) != (scene["longitude"], scene["latitude"])):
        return
    lon, lat = _coords(points[-1])
    prev_lon, prev_lat = _coords(points[-2])
    east = ((lon - prev_lon + 180) % 360 - 180) * math.cos(math.radians(lat))
    north = lat - prev_lat
    if math.hypot(east, north) * 111195 >= 5:
        scene["taxi_bearing"] = math.degrees(math.atan2(east, north)) % 360


def _play(scene, phase, trace, progress, times):
    first, last = trace[0][0], trace[-1][0]
    duration = (last - first).total_seconds()
    elapsed = duration * progress
    # Step only onto observed fixes. Do not interpolate a turn or bridge a
    # reception gap. Leave the last fix on screen briefly before gate view.
    index = max(i for i, (t, _) in enumerate(trace) if (t - first).total_seconds() <= elapsed)
    observed, point = trace[index]
    gap = index + 1 < len(trace) and trace[index + 1][1]["break_before"] and elapsed > (observed - first).total_seconds()
    lon, lat = zip(*(_coords(p) for _, p in trace))
    start = _EVENTS[phase][0]
    scene.update(phase=phase, taxi_replay=True, replay_progress=progress,
                 replay_duration=duration, replay_seconds=elapsed, taxi_gap=gap,
                 taxi_bounds=(min(lon), min(lat), max(lon), max(lat)),
                 taxi_points=[p for _, p in trace[:index + 1]],
                 position_source="ADSB.lol", observed_at=observed.isoformat(), position_age_seconds=0,
                 ground_event_kind=start, ground_event_at=times[start], illustrative_ground=False,
                 longitude=point["longitude"], latitude=point["latitude"], altitude_feet=point.get("altitude_feet"),
                 groundspeed_knots=None if gap else point.get("groundspeed"),
                 heading_degrees=None if gap else point.get("heading"),
                 remaining_miles=distance_miles(_coords(point), scene["destination_lonlat"]))


def attach_taxi(scene, track, state, now, endpoints):
    """Attach observed ground traces and, at gate-in only, replay controls."""
    phase = scene["phase"]
    times = state["operating_status"]["times"]
    if phase == "gate_in":
        choices = {}
        for name, side in _SIDES.items():
            trace = _trace(track, name, times, now, endpoints[side], True)
            if any(not point["break_before"] and _coords(prev) != _coords(point)
                   for (_, prev), (_, point) in zip(trace, trace[1:])):
                choices[name] = trace
        if choices:
            scene["taxi_replays"] = list(choices)
        wanted, progress = state.get("taxi_replay_phase"), state.get("taxi_replay_progress")
        if isinstance(wanted, str) and wanted in choices and _numeric(progress, 0, 1):
            _play(scene, wanted, choices[wanted], progress, times)
            scene.update(_coverage(track, wanted))
    elif phase in ("taxi_in", "rollout", "taxi_out"):
        name = "taxi_out" if phase == "taxi_out" else "taxi_in"
        scene.update(_coverage(track, name))
        trace = _trace(track, name, times, now, endpoints[_SIDES[name]], False)
        if trace:
            scene["taxi_points"] = [p for _, p in trace]
    _artwork_bearing(scene)


class TaxiReplay:
    """One automatic replay per arrival. T cycles through available ends."""
    def __init__(self):
        self.arrival = None
        self.phase = None
        self.started = None
        self.played = False

    def update(self, state, entry, now, *, requested, visible, automatic):
        options = entry.get("taxi_replays") if visible and entry["view"] == "flight_scene" else None
        if not options:
            self.phase = self.started = None
            return
        provider = state["operating_status"]
        arrival = provider["provider_flight_id"], provider["times"]["actual_in"]
        if arrival != self.arrival:
            self.arrival, self.played = arrival, False
            self.phase = self.started = None
        if self.phase not in options:
            self.phase = None
        if requested:
            index = options.index(self.phase) + 1 if self.phase else 0
            self.phase = options[index] if index < len(options) else None
            self.played, self.started = True, now
        elif not self.played:
            if not automatic:
                self.started = None
                return
            if self.started is None:
                self.started = now
            if now - self.started >= GATE_INTRO_SECONDS:
                self.phase, self.started, self.played = options[0], now, True
        if self.phase:
            elapsed = now - self.started
            if 0 <= elapsed < REPLAY_SECONDS:
                state["taxi_replay_phase"] = self.phase
                state["taxi_replay_progress"] = min(1., elapsed / (REPLAY_SECONDS - 1))
            else:
                self.phase = None
