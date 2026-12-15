"""Operating arrivals with fabricated observations and public airport geometry."""
from datetime import datetime, timedelta, timezone

import pytest

from flightwall import arrival
from flightwall.config import DEFAULTS
from flightwall.flight_alerts import normalize_operating_status
from flightwall.flight_scene_data import flight_scene
from flightwall.flight_surface import _elevations
from flightwall.operating_map import _airports, _runways


NOW = datetime(2027, 7, 3, 22, tzinfo=timezone.utc)


def _state(dest="ATL", seconds=None):
    leg = {"number": "123", "origin": "GRR", "destination": dest, "id": "demo-leg",
           "start": (NOW-timedelta(hours=2)).isoformat(), "end": (NOW+timedelta(minutes=3)).isoformat()}
    report = {"fa_flight_id": "demo-exact", "actual_off": (NOW-timedelta(hours=1)).isoformat()}
    if seconds is not None:
        report["actual_on"] = (NOW-timedelta(seconds=seconds)).isoformat()
    provider = normalize_operating_status(report, leg, NOW)
    a, b, _ = _runways()[dest][0]
    fix = {"flight_id": leg["id"], "provider_flight_id": provider["provider_flight_id"],
           "observed_at": NOW.isoformat(), "source": "FlightAware", "groundspeed": 105,
           "longitude": (a[0]+b[0])/2, "latitude": (a[1]+b[1])/2, "altitude_units": "feet",
           "altitude": _elevations()[dest]+(0 if seconds is not None else 3000)}
    return {"snapshot": {"flights": [dict(leg)], "demo": False, "last_sync": NOW.isoformat()},
            "operating_flight": leg, "operating_status": provider, "operating_live": fix,
            "config": DEFAULTS | {"demo": False, "airline": "DL", "flightaware_enabled": True}}


def _stage(s, now=NOW):
    return arrival.arrival_stage(s["operating_flight"], s["operating_status"], s["operating_live"], now)


@pytest.mark.parametrize("code", ["NAS", "ATL", "DEN"])
def test_arrival_threshold_uses_destination_field_not_sea_level(code):
    s = _state(code)
    fix = s["operating_live"]
    fix["altitude"] = _elevations()[code] + 5000
    assert _stage(s) is None and "arrival_stage" not in flight_scene(s, NOW)
    fix["altitude"] -= 1
    assert _stage(s) == "approach" == flight_scene(s, NOW)["arrival_stage"]
    fix["altitude"] += 100
    assert _stage(s) is None
    fix.update(altitude=1200, longitude=_airports()["GRR"][0], latitude=_airports()["GRR"][1])
    assert _stage(s) is None


@pytest.mark.parametrize("section,patch", [
    ("operating_live", {"altitude": None}), ("operating_live", {"altitude": float("nan")}),
    ("operating_live", {"altitude_units": "meters"}), ("operating_live", {"longitude": True}),
    ("operating_live", {"flight_id": "different"}), ("operating_live", {"provider_flight_id": "other"}),
    ("operating_live", {"observed_at": (NOW-timedelta(seconds=121)).isoformat()}),
    ("operating_live", {"observed_at": (NOW+timedelta(seconds=1)).isoformat()}),
    ("operating_status", {"phase": "departed_gate"}), ("operating_status", {"diverted": True}),
    ("operating_status", {"status": "stale"}), ("operating_status", {"cancelled": True}),
    ("operating_status", {"times": {}}), ("operating_status", {"number": "456"}),
    ("operating_flight", {"deadhead": True}), ("operating_flight", {"standby": True}),
    ("operating_flight", {"traveler": "another person"}), ("operating_flight", {"commute_role": "in"}),
])
def test_unsupported_or_stale_fixes_never_trigger_fast_polling(section, patch):
    s = _state()
    s[section].update(patch)
    assert _stage(s) is None


def test_missing_elevation_cannot_trigger_on_a_low_sea_level_altitude(monkeypatch):
    s = _state()
    monkeypatch.setattr(arrival, "_elevations", lambda: {})
    assert _stage(s) is None


def test_slow_fix_on_another_runway_is_not_an_exit_and_missing_geometry_does_not_prove_one(monkeypatch):
    s = _state(seconds=12)
    fix = s["operating_live"]
    assert _stage(s) == "rollout"
    scene = flight_scene(s, NOW)
    assert scene["phase"] == "rollout" and not scene["illustrative_rollout"]
    assert scene["observed_at"] == fix["observed_at"]
    fix["groundspeed"] = 15
    for a, b, _ in _runways()["ATL"]:
        fix.update(longitude=(a[0]+b[0])/2, latitude=(a[1]+b[1])/2)
        assert _stage(s) == "rollout"
    fix.update(longitude=-84.428, latitude=33.640, groundspeed=90)
    assert _stage(s) == "rollout"
    fix["groundspeed"] = 18
    assert _stage(s) == "clear"
    taxi = flight_scene(s, NOW)
    assert taxi["phase"] == "taxi_in" and "arrival_stage" not in taxi
    assert not taxi["illustrative_ground"] and taxi["observed_at"] == fix["observed_at"]
    monkeypatch.setattr(arrival, "_runways", lambda: {})
    assert _stage(s) == "rollout"
    fix["observed_at"] = (NOW+timedelta(seconds=168)).isoformat()
    assert _stage(s, NOW+timedelta(seconds=168)) is None


def test_missing_ground_fix_has_only_a_bounded_unmarked_touchdown_scene():
    for fix in (None, _state()["operating_live"] | {"observed_at": (NOW-timedelta(seconds=95)).isoformat()}):
        s = _state(seconds=89)
        s["operating_live"] = fix
        scene = flight_scene(s, NOW)
        assert scene["phase"] == scene["arrival_stage"] == "rollout"
        assert scene["illustrative_rollout"] and scene["touchdown_at"] == s["operating_status"]["times"]["actual_on"]
        assert all(scene[key] is None for key in ("observed_at", "position_age_seconds", "heading_degrees",
                                                   "groundspeed_knots", "altitude_feet"))
        taxi = flight_scene(s, NOW+timedelta(seconds=1))
        assert taxi["phase"] == "taxi_in" and "arrival_stage" not in taxi
        assert taxi["illustrative_ground"] and taxi["observed_at"] is None


@pytest.mark.parametrize("field,change", [
    ("operating_status", {"cancelled": True}), ("operating_status", {"diverted": True}),
    ("operating_status", {"status": "stale"}), ("operating_status", {"phase": "at_gate"}),
    ("operating_status", {"phase": "airborne"}), ("operating_status", {"number": "234"}),
    ("operating_status", {"times": {}}), ("operating_status", {"source": "calendar"}),
    ("snapshot", {"error": "offline"}), ("snapshot", {"flights": []}), ("snapshot", {"demo": True}),
    ("config", {"guest_mode": True}), ("config", {"flight_scene_visible": False}),
    ("config", {"flightaware_enabled": False}), ("config", {"buzz_board_visible": False}),
])
def test_no_fix_illustration_requires_actual_touchdown_and_fresh_matched_duty(field, change):
    s = _state(seconds=10)
    s["operating_live"] = None
    s[field].update(change)
    assert flight_scene(s, NOW) is None
