"""TV-only input for the illustrated flight scene. No polling or disk log.

Live markers stay at the last eligible FlightAware or airport fix. Matched gate events
and forecasts can frame unmarked airport artwork without ground coverage.
Airport METARs describe nearby surface conditions only.
Distances are statute miles and airport coordinates are [longitude, latitude].
"""
from datetime import datetime, timezone
import math

from .arrival import (FIX_SECONDS, GATE_IN_DISPLAY_SECONDS, GATE_SECONDS,
                      ILLUSTRATION_SECONDS, MAX_TAXI_SECONDS, arrival_stage)
from .buzz_board import operating_scene_leg
from .card_preferences import card_enabled
from .datalink import for_scene as datalink_for_scene
from .flight_alerts import (MAX_STATUS_AGE, confirmed_gate_arrival, provider_gate,
                            provider_timeline, scene_aircraft, stamp)
from .flight_surface import GATE_PHASES, TAXI_PHASES, _elevations
from .household_policy import _operating_map_available
from .operating_map import distance_miles, route_endpoints
from .taxi_display import attach_taxi, matched_taxi, recent_fix
from .trip_weather import CACHE_MAX_AGE, MAX_TRIP_AIRPORTS, METAR_MAX_AGE, _decode_token, _references

# The illustrated departure hold does not expand ADS-B surface polling.
TURNAROUND_SECONDS = 60 * 60


def _number(value, low, high):
    if type(value) in (int, float) and low <= value <= high and math.isfinite(value):
        return value
    return None


def _sky(report):
    """Pass just surface effects and measured bases to the illustration.

    AWC reports bases in feet above the station. Vertical visibility isn't
    a cloud base. Keep nearby showers out of the foreground and let mixed
    precipitation, mist and clouds coexist behind the short HUD label.
    https://aviationweather.gov/help/data/
    """
    codes = report.get("weather_codes")
    if report.get("unknown_weather") is not False or not isinstance(codes, list) or len(codes) > 12:
        return None
    if any(not isinstance(token, str) or not _decode_token(token) for token in codes):
        return None
    effects = {}
    nearby = set()
    for code in codes:
        token = code.lstrip("+-")
        if token.startswith("VC"):
            nearby.add(token[2:4])
            continue
        if token == "NSW":
            continue
        parts = {token[i:i+2] for i in range(0, len(token), 2)}
        strength = .45 if code.startswith("-") else 1. if code.startswith("+") else .75
        for key, matches, value in (("storm", {"TS"}, 1.), ("rain", {"RA", "DZ"}, strength),
                                    ("snow", {"SN", "SG"}, strength), ("fog", {"FG"}, 1.),
                                    ("mist", {"BR"}, .37)):
            if parts & matches:
                effects[key] = max(effects.get(key, 0.), value)
    label = next((k for k in ("storm", "snow", "rain", "fog", "mist") if k in effects), None)
    if "TS" in nearby:
        effects.setdefault("storm", .6)  # Distant illumination only
        label = label or "nearby storm"
    elif "SH" in nearby:
        label = label or "near showers"
    clouds = report.get("clouds")
    layers = []
    if isinstance(clouds, list) and 1 <= len(clouds) <= 12:
        covers = set()
        for row in clouds:
            cover = row.get("cover") if isinstance(row, dict) else None
            if not isinstance(cover, str):
                return None
            covers.add(cover)
            if cover in {"FEW", "SCT", "BKN", "OVC"}:
                label = label or "clouds"
                base = _number(row.get("base_ft"), 0, 100000)
                if base is not None:
                    layers.append((cover, base))
        if covers <= {"CLR", "SKC", "NSC", "NCD"} and all(code == "NSW" for code in codes):
            label = "clear"
    if not label:
        return None
    return {"weather": label, "surface_effects": effects, "cloud_layers": layers}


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
                scene.update(condition, weather_station=station)
        return


def _scene_event(provider, now):
    """Use only the matched gate estimate/schedule, then observed OOOI clocks."""
    timeline = provider_timeline(provider, now)
    if not timeline:
        return None
    phase = timeline["phase"]
    if phase == "scheduled" and provider["phase"] == "scheduled":
        clocks = provider["times"]
        if any(clocks.get("actual_" + key) for key in ("out", "off", "on", "in")):
            return None  # Invalid or out-of-order reports are not a new departure.
        kind = "estimated_out" if clocks.get("estimated_out") else "scheduled_out"
        event = stamp(clocks.get(kind))
        # Hold across the poll that straddles the forecast time, without
        # asserting pushback. A fresh check past OUT must update or end it.
        if 0 < (event - now).total_seconds() <= TURNAROUND_SECONDS or stamp(timeline["fetched_at"]) < event <= now:
            return "gate_out", kind, event
        return None
    # Require both provider phase and its independently validated event clock.
    expected = {"taxi_out": ("departed_gate", "gate_out", "actual_out"),
                "airborne": ("airborne", "takeoff", "actual_off"),
                "taxi_in": ("landed", "landing", "actual_on"),
                "at_gate": ("at_gate", "gate_in", "actual_in")}.get(phase)
    if not expected or provider["phase"] != expected[0]:
        return None
    event = stamp(timeline["events"][expected[1]])
    age = (now - event).total_seconds()
    if phase == "at_gate":
        return ("gate_in", expected[2], event) if age < GATE_IN_DISPLAY_SECONDS else None
    if phase in TAXI_PHASES and age >= MAX_TAXI_SECONDS:
        return None
    return phase, expected[2], event


def _at_field(live, endpoints, flight, side):
    """A delayed status update must not put an airborne fix onto the tarmac."""
    point = live["longitude"], live["latitude"]
    if distance_miles(point, endpoints[side]) > 5:
        return False
    altitude = live.get("altitude")
    if altitude is None:
        return True
    elevation = _elevations().get(flight[side])
    return (live.get("altitude_units") == "feet" and _number(altitude, -2000, 100000) is not None
            and (elevation is None or abs(altitude - elevation) <= 500))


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
    schedule_only = provider.get("status") in ("paused_away", "paused_quiet_hours", "paused_budget")
    if not isinstance(flight.get("id"), str) or not flight["id"]:
        return None
    if not schedule_only and (not isinstance(provider.get("provider_flight_id"), str) or not provider["provider_flight_id"]):
        return None
    try:
        now = now.astimezone(timezone.utc)
        if schedule_only:
            event = stamp(flight["start"])
            if (not 0 < (event - now).total_seconds() <= TURNAROUND_SECONDS
                    or any(provider.get(k) for k in ("provider_flight_id", "phase", "times", "cancelled", "blocked", "diverted"))):
                return None
            target = ("gate_out", "scheduled_out", event)
        else:
            target = _scene_event(provider, now)
        # Polling stops at actual IN. A final, matched gate clock can outlive
        # live data freshness, but never carry forward a position or estimate.
        if not target and provider.get("phase") == "at_gate":
            gate = confirmed_gate_arrival(provider, flight, now)
            if (gate and (now - gate[1]).total_seconds() > MAX_STATUS_AGE
                    and (now - gate[0]).total_seconds() < GATE_IN_DISPLAY_SECONDS):
                # Recheck the order of the original gate/landing clocks at
                # capture time. Never mark the live status itself fresh.
                target = _scene_event(dict(provider, status="fresh"), gate[1])
        if not target:
            return None
        phase, kind, event = target
        leg = operating_scene_leg(state, config, now)
        if not leg or (leg.start - event).total_seconds() > 4 * 3600:
            return None
        status = state if "snapshot" in state else {**state, "snapshot": state}
        endpoints = route_endpoints(flight)
        if endpoints is None:
            return None
        if phase in GATE_PHASES:
            live = None  # Gate clocks never place an aircraft on the map.
        side = "origin" if phase in ("gate_out", "taxi_out") else "destination"
        track = None if schedule_only else matched_taxi(state, config, phase)
        airport_fix = recent_fix(track, phase, event, now, endpoints) if track else None
        if airport_fix and phase in TAXI_PHASES and not _at_field(airport_fix, endpoints, flight, side):
            airport_fix = None
        if airport_fix and track["phase"] == "approach" and arrival_stage(
                flight, provider, airport_fix, now, display_adsb=True) != "approach":
            airport_fix = None
        provider_ok = live is not None and _operating_map_available(
            status, flight, config, now, allow_landed=phase == "taxi_in")
        if airport_fix and (not provider_ok or stamp(airport_fix["observed_at"]) >= stamp(live["observed_at"])):
            live = airport_fix
        elif live is not None and not provider_ok:
            return None
        observed = stamp(live["observed_at"]) if live else None
        if phase == "airborne" and (not observed or observed < event):
            return None
        if phase in TAXI_PHASES:
            if not observed or observed < event or (now - observed).total_seconds() > FIX_SECONDS:
                live, observed = None, None
            elif not _at_field(live, endpoints, flight, side):
                return None
        stage = arrival_stage(flight, provider, live, now, display_adsb=live is not None and live is airport_fix)
        if phase == "taxi_in":
            if stage == "rollout" or (not observed and (now - event).total_seconds() < ILLUSTRATION_SECONDS):
                phase, stage = "rollout", "rollout"
            else:
                stage = None  # The display and FlightAware polling recheck their own positions.
        # The field center frames a camera only. No marker, flight telemetry
        # or weather from an older position may survive a change of phase.
        live = live or {}
        point = (live["longitude"], live["latitude"]) if observed else endpoints[side]
        from_origin = distance_miles(point, endpoints["origin"])
        scene = {
            "number": leg.number, "origin": flight["origin"], "destination": flight["destination"],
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
        if phase == "rollout":
            scene.update(touchdown_at=event.isoformat(), illustrative_rollout=observed is None)
        elif phase in GATE_PHASES + TAXI_PHASES:
            scene.update(ground_event_at=event.isoformat(), ground_event_kind=kind,
                         illustrative_ground=observed is None)
            if config.get("motion_effects", True) is not True:
                scene["motion_disabled"] = True
            if phase == "gate_out" and (event - now).total_seconds() > GATE_SECONDS:
                scene["gate_preview"] = True
        if schedule_only:
            scene["schedule_only"] = True
            return scene  # No telemetry, radio, gate assignment or flight history.
        for key in ("gate_origin", "gate_destination"):
            gate = provider_gate(provider.get(key))
            if gate:
                scene[key] = gate
        if aircraft := scene_aircraft(provider.get("aircraft_type")):
            scene["aircraft_type"] = aircraft
        if track:
            if live is airport_fix:
                scene["position_source"] = "ADSB.lol"
            if phase != "gate_in" or config.get("motion_effects", True) is True:
                attach_taxi(scene, track, state, now, endpoints)
    except (TypeError, KeyError, AttributeError, ValueError, OverflowError):
        return None
    if link := datalink_for_scene(state, config, phase, now):
        scene["datalink"] = link
    brief = state.get("operating_brief")
    if (isinstance(brief, dict) and config.get("guest_mode") is False
            and not scene.get("taxi_replay") and provider.get("status") == "fresh"):
        side = ("origin" if phase in ("gate_out", "taxi_out") or
                (phase == "airborne" and from_origin < scene["remaining_miles"]) else "destination")
        info = brief.get(side)
        if isinstance(info, dict):
            coverage = {"none": "NO GROUND OR TOWER FEED", "live": "GROUND + TOWER LIVE",
                        "partial": "PARTIAL ATC COVERAGE"}.get(info.get("status")) if isinstance(info.get("status"), str) else None
            letter = info.get("letter")
            labels = [scene[side], coverage] if coverage else [scene[side]]
            if isinstance(letter, str) and len(letter) == 1 and "A" <= letter <= "Z":
                labels.append("D-ATIS "+letter)
            if type(brief.get("revision")) is int and 1 < brief["revision"] < 10000:
                labels.append("PLAN REV "+str(brief["revision"]))
            if len(labels) > 1:
                scene["brief_label"] = "  /  ".join(labels)
    try:
        if not scene.get("taxi_replay"):
            _weather(state, config, now, scene, from_origin)
    except (TypeError, KeyError, AttributeError, ValueError, OSError, OverflowError):
        pass  # A bad weather record must not hide a valid flight fix.
    return scene
