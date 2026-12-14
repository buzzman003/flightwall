"""TV-only input for the illustrated flight scene. No polling or track log.

Live markers stay at the last eligible FlightAware fix. A reported touchdown
can briefly show unmarked airport artwork if ground coverage is absent.
Airport METARs describe nearby surface conditions only.
Distances are statute miles and airport coordinates are [longitude, latitude].
"""
from datetime import datetime, timezone
import math

from .arrival import ILLUSTRATION_SECONDS, arrival_stage, rollout_window
from .buzz_board import buzz_summary
from .card_preferences import card_enabled
from .flight_alerts import provider_gate, scene_aircraft, stamp
from .household_policy import _operating_map_available
from .operating_map import distance_miles, route_endpoints
from .trip_weather import CACHE_MAX_AGE, MAX_TRIP_AIRPORTS, METAR_MAX_AGE, _decode_token, _references


def _number(value, low, high):
    if type(value) in (int, float) and low <= value <= high and math.isfinite(value):
        return value
    return None


def _sky(report):
    """Accept only decoded AWC phenomena and explicit cloud observations."""
    codes = report.get("weather_codes")
    if report.get("unknown_weather") is not False or not isinstance(codes, list) or len(codes) > 12:
        return None
    if any(not isinstance(token, str) or not _decode_token(token) for token in codes):
        return None
    for sky, phenomena in (("storm", ("TS",)), ("snow", ("SN", "SG")),
                           ("rain", ("RA", "DZ")), ("fog", ("FG", "BR"))):
        if any(code in token for token in codes for code in phenomena):
            return sky
    clouds = report.get("clouds")
    if not isinstance(clouds, list) or not 1 <= len(clouds) <= 12:
        return None
    covers = {layer.get("cover") for layer in clouds if isinstance(layer, dict)}
    if covers & {"FEW", "SCT", "BKN", "OVC"}:
        return "clouds"
    if covers and covers <= {"CLR", "SKC", "NSC", "NCD"} and all(code == "NSW" for code in codes):
        return "clear"
    return None


def _weather(state, config, now, scene, from_origin):
    # No station substitution from the home forecast or the next scheduled leg.
    batch = state.get("trip_weather")
    altitude = scene["altitude_feet"]
    if (config.get("trip_weather_enabled") is not True or not card_enabled("trip_weather", config)
            or altitude is None or altitude > 5000 or min(from_origin, scene["remaining_miles"]) > 15
            or not isinstance(batch, dict) or batch.get("status") not in ("ready", "partial")
            or batch.get("source") != "AviationWeather.gov" or not isinstance(batch.get("airports"), list)):
        return
    iata = scene["origin"] if from_origin < scene["remaining_miles"] else scene["destination"]
    station = _references()[1].get(iata)
    if not station:
        return
    for row in batch["airports"][:MAX_TRIP_AIRPORTS]:
        if not isinstance(row, dict) or row.get("iata") != iata or row.get("icao") != station:
            continue
        report = row.get("metar")
        if (isinstance(report, dict) and report.get("icao") == station
                and report.get("source") == "AviationWeather.gov" and report.get("status") == "ready"
                and report.get("stale") is False
                and 0 <= (now - stamp(report.get("observed_at"))).total_seconds() < METAR_MAX_AGE
                and 0 <= (now - stamp(report.get("checked_at"))).total_seconds() < CACHE_MAX_AGE):
            condition = _sky(report)
            if condition:
                scene.update(weather=condition, weather_station=station)
        return


def flight_scene(state, now, config=None):
    """Revalidate a backend status or a flattened TV frame, even when paused."""
    if not isinstance(state, dict) or not isinstance(now, datetime) or now.utcoffset() is None:
        return None
    if config is None:
        config = state.get("config")
    if (not isinstance(config, dict) or not card_enabled("flight_scene", config)
            or state.get("backend_available", True) is not True or state.get("demo", False) is not False):
        return None
    live, flight, provider = (state.get(k) for k in ("operating_live", "operating_flight", "operating_status"))
    if not all(isinstance(row, dict) for row in (flight, provider)):
        return None
    if (provider.get("phase") not in ("departed_gate", "airborne", "landed")
            or not isinstance(flight.get("id"), str) or not flight["id"]
            or not isinstance(provider.get("provider_flight_id"), str) or not provider["provider_flight_id"]):
        return None
    landed = provider["phase"] == "landed"
    phase = {"departed_gate": "taxi_out", "airborne": "airborne", "landed": "rollout"}[provider["phase"]]
    try:
        now = now.astimezone(timezone.utc)
        status = state if "snapshot" in state else {**state, "snapshot": state}
        # Reuse map identity, freshness, source, range and consent checks
        # without building map images or computing a viewport for each frame.
        if not (landed and live is None) and not _operating_map_available(
                status, flight, config, now, allow_landed=landed):
            return None
        buzz = buzz_summary(state, config, now)
        if not buzz or buzz["phase"] != ("taxi_in" if landed else phase):
            return None
        event = stamp(buzz["event_at"])
        observed = stamp(live.get("observed_at")) if live else None
        endpoints = route_endpoints(flight)
        if endpoints is None:
            return None
        stage = arrival_stage(flight, provider, live, now)
        illustration = landed and (not observed or observed < event)
        if landed:
            if not rollout_window(provider, now):
                return None
            if illustration:
                if (now - event).total_seconds() >= ILLUSTRATION_SECONDS:
                    return None
                # Center only the camera on the field. No last airborne marker
                # or flight measurements may survive the transition.
                live, observed, stage = {}, None, "rollout"
            elif stage != "rollout":
                return None
        elif observed is None or observed < event:
            return None
        point = endpoints["destination"] if illustration else (live["longitude"], live["latitude"])
        from_origin = distance_miles(point, endpoints["origin"])
        if phase == "taxi_out" and from_origin > 5:
            return None  # A status poll may lag a new airborne fix.
        scene = {
            "number": buzz["number"], "origin": buzz["origin"], "destination": buzz["destination"],
            "phase": phase, "now": now.isoformat(), "observed_at": observed.isoformat() if observed else None,
            "position_age_seconds": (now - observed).total_seconds() if observed else None,
            "longitude": point[0], "latitude": point[1],
            "origin_lonlat": list(endpoints["origin"]), "destination_lonlat": list(endpoints["destination"]),
            "remaining_miles": distance_miles(point, endpoints["destination"]),
            "altitude_feet": (_number(live.get("altitude"), -2000, 100000)
                              if live.get("altitude_units") == "feet" else None),
            "heading_degrees": _number(live.get("heading"), 0, 360),
            "groundspeed_knots": _number(live.get("groundspeed"), 0, 2000),
            "weather": None, "weather_station": None,
        }
        if stage:
            scene["arrival_stage"] = stage
        if landed:
            scene.update(touchdown_at=event.isoformat(), illustrative_rollout=illustration)
        for key in ("gate_origin", "gate_destination"):
            gate = provider_gate(provider.get(key))
            if gate:
                scene[key] = gate
        if aircraft := scene_aircraft(provider.get("aircraft_type")):
            scene["aircraft_type"] = aircraft
    except (TypeError, KeyError, AttributeError, ValueError, OverflowError):
        return None
    try:
        _weather(state, config, now, scene, from_origin)
    except (TypeError, KeyError, AttributeError, ValueError, OSError, OverflowError):
        pass  # A bad weather record must not hide a valid flight fix.
    return scene
