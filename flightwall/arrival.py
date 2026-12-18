"""Shared TV and polling decisions for a single, identified operating arrival.

The runway test only ends a family animation. No clearance or assigned runway
is inferred, stored or transmitted. All coordinates here are provider fixes.
"""
from datetime import datetime
import math

from .calendar_visibility import event_is_inactive
from .flight_alerts import provider_timeline, stamp
from .flight_surface import _elevations
from .operating_map import _runways, distance_miles, route_endpoints


FIX_SECONDS = 120
ROLLOUT_SECONDS = 180
ILLUSTRATION_SECONDS = 90
GATE_SECONDS = 5 * 60  # Surface lookup and imminent departure priority.
GATE_IN_DISPLAY_SECONDS = 15 * 60
MAX_TAXI_SECONDS = 60 * 60  # Do not hold the TV indefinitely for a missing OFF or IN.


def rollout_window(provider, now):
    """Require an actual touchdown on the provider clock, ending at gate-in."""
    try:
        if not isinstance(provider, dict) or provider.get("phase") != "landed":
            return False
        timeline = provider_timeline(provider, now)
        return bool(timeline and timeline["phase"] == "taxi_in"
                    and 0 <= (now - stamp(timeline["events"]["landing"])).total_seconds() < ROLLOUT_SECONDS)
    except (AttributeError, TypeError, ValueError, OverflowError, KeyError):
        return False


def _away_from_strips(point, airport):
    """Conservatively test distance to every available finite centerline."""
    strips = _runways().get(airport)
    if not strips:
        return False
    lon, lat = point
    scale = 111195 * math.cos(math.radians(lat))

    def xy(p):
        return ((p[0] - lon + 180) % 360 - 180) * scale, (p[1] - lat) * 111195

    for start, end, width_ft in strips:
        x, y = xy(start)
        u, v = xy(end)
        dx, dy = u - x, v - y
        length_sq = dx * dx + dy * dy
        if length_sq < 1:
            return False
        fraction = min(1., max(0., -(x * dx + y * dy) / length_sq))
        if math.hypot(x + dx * fraction, y + dy * fraction) <= width_ft * .1524 + 70:
            return False
    return True


def _number(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def arrival_stage(flight, provider, live, now, *, display_adsb=False):
    """Classify fixes using the exact leg and destination field elevation.

    Only the TV may substitute a verified airport fix. Keep provider polling
    and any spending decisions tied to the provider's own telemetry.
    """
    if (not isinstance(now, datetime) or now.utcoffset() is None
            or not all(isinstance(row, dict) for row in (flight, provider, live))
            or not isinstance(flight.get("id"), str) or not flight["id"]
            or any(flight.get(k) for k in ("deadhead", "standby", "commute_role", "traveler", "cancelled", "status"))
            or not isinstance(provider.get("provider_flight_id"), str) or not provider["provider_flight_id"]
            or provider["provider_flight_id"] != live.get("provider_flight_id")
            or (live.get("source") not in ("FlightAware", "FlightAware AeroAPI")
                and not (display_adsb and live.get("source") == "ADSB.lol"))
            or flight["id"] != live.get("flight_id") or flight["id"] != provider.get("flight_id")
            or any(provider.get(k) != flight.get(k) for k in ("number", "origin", "destination"))
            or provider.get("phase") not in ("airborne", "landed")):
        return None
    try:
        if event_is_inactive(flight):
            return None
        observed = stamp(live.get("observed_at"))
        if not 0 <= (now - observed).total_seconds() <= FIX_SECONDS:
            return None
        timeline = provider_timeline(provider, now)
        endpoints = route_endpoints(flight)
        lon, lat = live.get("longitude"), live.get("latitude")
        if (not timeline or not endpoints or not _number(lon, -180, 180)
                or not _number(lat, -85, 85)):
            return None
        point = lon, lat
        miles = distance_miles(point, endpoints["destination"])
        if miles > 35 or miles >= distance_miles(point, endpoints["origin"]):
            return None
        airport = flight["destination"]
        elevation = _elevations().get(airport)
        altitude = live.get("altitude")
        if altitude is not None and (not _number(altitude, -2000, 100000) or live.get("altitude_units") != "feet"):
            return None
        height = altitude - elevation if elevation is not None and altitude is not None else None
        if provider["phase"] == "airborne":
            if (timeline["phase"] == "airborne" and observed >= stamp(timeline["events"]["takeoff"])
                    and height is not None and -300 <= height < 5000):
                return "approach"
        elif (timeline["phase"] == "taxi_in" and rollout_window(provider, now) and miles < 5
              and observed >= stamp(timeline["events"]["landing"])
              and (height is None or abs(height) <= 500)):
            # A slow fix well outside the runway footprint can end the
            # presentation. Speed alone cannot tell us that the plane exited.
            if _number(live.get("groundspeed"), 0, 35) and _away_from_strips(point, airport):
                return "clear"
            return "rollout"
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        pass
    return None
