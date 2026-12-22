"""Offline ATL listening hints for matched flight scenes. Never an ATC assignment."""
from __future__ import annotations

from datetime import datetime
import math

from .flight_alerts import stamp
from .flight_surface import airfield
from .taxi_chart import likely_strip, segments
from .taxi_tracker import MAX_FIX_AGE


# https://www.airnav.com/airport/ATL — paired directions share a tower channel.
_TOWER = {"08L/26R": "119.100", "08R/26L": "125.325", "09L/27R": "123.850",
          "09R/27L": "119.300", "10/28": "119.500"}
# Deliberately limited to named parallel taxiways on the bundled ATL diagram.
# Leave the ramp, cross-field connectors and runway crossings unclassified.
_GROUND = {"A": "121.900", "B": "121.900", "E": "121.900",
           "M": "121.750", "N": "121.750", "SG": "121.650"}


def _distance(point, a, b):
    x, y = point[0]-a[0], point[1]-a[1]
    u, v = b[0]-a[0], b[1]-a[1]
    t = min(1, max(0, (x*u + y*v) / max(1, u*u + v*v)))
    return math.hypot(x-u*t, y-v*t)


def _ground(fix, field):
    if not 3 <= fix.knots <= 35:
        return None
    ways = field["ways"]
    if (min(_distance(fix.xy, line[0], line[-1]) for _, line in ways["runway"]) < 55
            or any(math.dist(fix.xy, (x, y)) < 100 for _, x, y in field["gates"])):
        return None
    hits = {_GROUND[name] for name, line in ways["taxiway"] if name in _GROUND
            if any(abs(a[1]-b[1]) <= abs(a[0]-b[0]) * .20 and _distance(fix.xy, a, b) <= 14
                   for a, b in zip(line, line[1:]))}
    return hits.pop() if len(hits) == 1 else None


def listening_hint(scene: dict, now: datetime | None = None, *, include_threshold=False) -> str | None:
    """Use flight_scene_data's matched ADSB.lol trace only. Pass now for cached scenes."""
    try:
        phase = scene["phase"]
        if (phase not in ("taxi_in", "taxi_out", "rollout")
                or scene["origin" if phase == "taxi_out" else "destination"] != "ATL"
                or scene.get("position_source") != "ADSB.lol"
                or any(scene.get(k) for k in ("taxi_replay", "taxi_gap", "preview", "gate_preview",
                                              "illustrative_ground", "illustrative_rollout"))):
            return None
        points = scene["taxi_points"]
        if not isinstance(points, list) or len(points) < 2:
            return None
        latest = points[-1]
        observed = stamp(scene["observed_at"])
        clock = stamp(scene["now"]) if now is None else now
        if (not 0 <= (clock-observed).total_seconds() <= MAX_FIX_AGE
                or stamp(latest["observed_at"]) != observed
                or any(latest[k] != scene[k] for k in ("latitude", "longitude"))):
            return None
        field = airfield("ATL")
        if not field:
            return None
        tail = points[-3:]
        if any(p.get("ground") is not True or type(p.get("groundspeed")) not in (int, float)
               or not 0 <= (clock-stamp(p["observed_at"])).total_seconds() <= MAX_FIX_AGE for p in tail[-2:]):
            return None
        paths = segments(tail, field["origin"])
        if not paths or len(paths[-1]) < 2 or sum(map(len, paths)) != len(tail):
            return None
        path = paths[-1]
        if (len(path) == 3 and clock.timestamp()-path[0].stamp <= MAX_FIX_AGE
                and all(b.stamp-a.stamp <= 20 for a, b in zip(path, path[1:]))):
            strip = likely_strip([path], field["ways"]["runway"])
            if strip and strip[0] in _TOWER:
                return "ATL TWR " + _TOWER[strip[0]]
        elapsed = path[-1].stamp - path[-2].stamp
        # Receiver preference only. A hold near a threshold is not a clearance.
        if (include_threshold and phase == "taxi_out" and elapsed <= 20
                and all(f.knots <= 35 for f in path[-2:])):
            close = {ref for ref, line in field["ways"]["runway"] if ref in _TOWER
                     for end in (line[0], line[-1])
                     if all(math.dist(f.xy, end) < 205 for f in path[-2:])}
            if len(close) == 1:
                return "ATL TWR " + _TOWER[close.pop()]
        if (phase != "rollout" and elapsed <= 20
                and 5 <= math.dist(path[-2].xy, path[-1].xy) <= 20*elapsed + 15):
            channel = _ground(path[-1], field)
            if channel and channel == _ground(path[-2], field):
                return "ATL GND " + channel
    except (AttributeError, IndexError, KeyError, OSError, OverflowError, TypeError, ValueError):
        pass
    return None
