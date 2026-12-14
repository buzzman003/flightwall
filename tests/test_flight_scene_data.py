"""Synthetic operating fixes only. No position service or phone is queried."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from flightwall.config import DEFAULTS
from flightwall.display import entry_render_state
from flightwall.feeds import FlightFeeds
from flightwall.flight_alerts import normalize_operating_status
from flightwall.flight_scene_data import flight_scene
from flightwall.trip_weather import parse_metar, _report_status


NOW = datetime(2027, 7, 3, 22, tzinfo=timezone.utc)
CONFIG = DEFAULTS | {"demo": False, "airline": "DL", "timezone": "America/Chicago",
                     "flightaware_enabled": True, "trip_weather_enabled": True}


def sample(*, taxi=False, wx="-TSRA"):
    flight = {"id": "private-operating", "origin": "ATL", "destination": "VPS", "number": "123",
              "start": "2027-07-03T21:00:00Z", "end": "2027-07-03T22:10:00Z"}
    response = {"fa_flight_id": "private-provider", "actual_out": "2027-07-03T21:02:00Z"}
    if not taxi:
        response["actual_off"] = "2027-07-03T21:15:00Z"
    provider = normalize_operating_status(response, flight, NOW)
    fix = {"timestamp": "2027-07-03T21:59:00Z", "latitude": 30.51, "longitude": -86.52,
           "heading": 172, "groundspeed": 147, "altitude": 12}
    if taxi:
        fix.update(latitude=33.637, longitude=-84.428, groundspeed=12, altitude=10)
    observation = FlightFeeds._watch_position({"last_position": fix}, {"id": response["fa_flight_id"]}, NOW)
    observation.update(flight_id=flight["id"], provider_flight_id=response["fa_flight_id"])
    report = parse_metar({"icaoId": "KVPS", "obsTime": NOW.isoformat(), "wxString": wx,
                          "clouds": [{"cover": "BKN", "base": 3000}]}, "KVPS", NOW)
    airport = {"iata": "VPS", "icao": "KVPS", "metar": _report_status("metar", report, "KVPS", NOW)}
    return {"snapshot": {"flights": [flight], "demo": False, "last_sync": NOW.isoformat()},
            "config": dict(CONFIG), "operating_flight": dict(flight), "operating_status": provider,
            "operating_live": observation, "backend_available": True,
            "trip_weather": {"airports": [airport], "source": "AviationWeather.gov", "status": "partial"}}


def test_gate_labels_are_short_provider_values_only():
    state = sample(taxi=True)
    state["operating_status"].update(gate_origin=" b18 ", gate_destination="not a gate!")
    scene = flight_scene(state, NOW)
    assert scene["gate_origin"] == "B18" and "gate_destination" not in scene
    assert "gate_origin" not in flight_scene(sample(taxi=True), NOW)


def test_model_only_comes_from_the_matching_operating_provider():
    state = sample()
    state["nearby"] = [{"aircraft_type": "B738"}]
    assert "aircraft_type" not in flight_scene(state, NOW)
    state["operating_status"]["aircraft_type"] = "B739"
    assert flight_scene(state, NOW)["aircraft_type"] == "B739"
    state["operating_status"]["aircraft_type"] = "private-data"
    assert "aircraft_type" not in flight_scene(state, NOW)


def test_scene_uses_exact_fix_and_no_private_records_or_extrapolation():
    state = sample()
    state.update(live={"latitude": 47}, presence={"chris": {"name": "private-phone"}})
    before = json.dumps(state)
    scene = flight_scene(state, NOW)
    assert scene == flight_scene(entry_render_state(state, CONFIG, {"view": "flight_scene"}, NOW), NOW, CONFIG)
    assert "private" not in json.dumps(scene, allow_nan=False)
    assert scene["number"] == "DL123" and scene["phase"] == "airborne"
    assert (scene["origin"], scene["destination"]) == ("ATL", "VPS")
    assert scene["origin_lonlat"] == pytest.approx([-84.4281, 33.6367], abs=.01)
    assert scene["destination_lonlat"] == pytest.approx([-86.51584, 30.48131], abs=.01)
    assert 1 < scene["remaining_miles"] < 3
    assert (scene["altitude_feet"], scene["heading_degrees"], scene["groundspeed_knots"]) == (1200, 172, 147)
    later = flight_scene(state, NOW + timedelta(seconds=240))
    assert later["position_age_seconds"] == 300 and later["observed_at"] == scene["observed_at"]
    assert (later["latitude"], later["longitude"]) == (30.51, -86.52)
    assert flight_scene(state, NOW + timedelta(seconds=241)) is None
    assert json.dumps(state) == before


@pytest.mark.parametrize("section,change", [
    ("config", {"flightaware_enabled": False}), ("config", {"flight_cards_visible": False}),
    ("config", {"buzz_board_visible": False}), ("config", {"flight_scene_visible": False}),
    ("config", {"demo": True}), ("config", {"guest_mode": True}),
    ("snapshot", {"last_sync": "2027-07-03T20:59:00Z"}), ("snapshot", {"demo": True}),
    ("snapshot", {"error": "offline"}), ("snapshot", {"flights": []}),
    ("operating_live", {"flight_id": "wrong"}), ("operating_live", {"provider_flight_id": "wrong"}),
    ("operating_live", {"observed_at": "2027-07-03T22:00:01Z"}), ("operating_live", {"latitude": True}),
    ("operating_live", {"longitude": float("nan")}), ("operating_live", {"source": "ADS-B"}),
    ("operating_status", {"number": "321"}), ("operating_status", {"origin": "NAS"}),
    ("operating_status", {"phase": "landed"}), ("operating_status", {"phase": "scheduled"}),
    ("operating_status", {"phase": []}), ("operating_status", {"status": "stale"}),
    ("operating_status", {"fetched_at": "2027-07-03T21:54:59Z"}),
    ("operating_status", {"cancelled": True}), ("operating_status", {"diverted": True}),
    ("operating_status", {"times": {"actual_off": "2027-07-03T21:59:30Z"}}),
    ("operating_status", {"times": {"actual_on": "2027-07-03T21:59:00Z"}}),
    ("operating_status", {"times": {}}),
])
def test_scene_rechecks_every_visibility_and_source_gate(section, change):
    state = sample()
    state[section].update(change)
    assert flight_scene(state, NOW) is None


def test_scene_hides_unrelated_flights_and_stops_on_backend_loss():
    state = sample()
    assert flight_scene(state | {"backend_available": False}, NOW) is None
    assert flight_scene(state | {"operating_live": None, "live": state["operating_live"]}, NOW) is None
    assert flight_scene(state, NOW.replace(tzinfo=None)) is None
    for flag in ("deadhead", "cancelled", "standby", "traveler", "commute_role"):
        flight = dict(state["operating_flight"], **{flag: True})
        assert flight_scene(state | {"snapshot": state["snapshot"] | {"flights": [flight]},
                                     "operating_flight": flight}, NOW) is None


def test_taxi_out_needs_ground_area_and_cannot_borrow_arrival_weather():
    state = sample(taxi=True)
    scene = flight_scene(state, NOW)
    assert scene["phase"] == "taxi_out" and scene["weather"] is None
    state["operating_live"]["latitude"] = 32.0
    assert flight_scene(state, NOW) is None


def test_partial_telemetry_never_invents_altitude_speed_heading_or_weather():
    state = sample()
    state["operating_live"].update(altitude_units="meters", groundspeed=True, heading=361)
    scene = flight_scene(state, NOW)
    assert all(scene[k] is None for k in ("altitude_feet", "heading_degrees", "groundspeed_knots", "weather"))


@pytest.mark.parametrize("wx,expected", [("-TSRA", "storm"), ("SHRA", "rain"), ("+SN", "snow"),
                                         ("FG", "fog"), ("", "clouds"), ("INVALID", None)])
def test_only_nearby_station_observations_can_inform_the_scene(wx, expected):
    scene = flight_scene(sample(wx=wx), NOW)
    assert scene["weather"] == expected
    assert scene["weather_station"] == ("KVPS" if expected else None)


def test_weather_expires_independently_and_never_replaces_a_fix():
    state = sample(wx="")
    report = state["trip_weather"]["airports"][0]["metar"]
    report["clouds"] = [{"cover": "CLR"}]
    assert flight_scene(state, NOW)["weather"] == "clear"
    for cfg in ({"trip_weather_enabled": False}, {"trip_weather_cards_visible": False}):
        assert flight_scene(state, NOW, CONFIG | cfg)["weather"] is None
    for fix in ({"altitude": 35000}, {"latitude": 32.0}):
        assert flight_scene(state | {"operating_live": state["operating_live"] | fix}, NOW)["weather"] is None
    for field, value in (("stale", True), ("observed_at", "2027-07-03T20:00:00Z"),
                         ("icao", "KATL"), ("checked_at", None), ("weather_codes", [None])):
        original = report[field]
        report[field] = value
        assert flight_scene(state, NOW)["weather_station"] is None
        report[field] = original
