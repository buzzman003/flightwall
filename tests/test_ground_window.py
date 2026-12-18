"""Synthetic operating clocks and airport positions only. No network calls."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from flightwall.config import DEFAULTS
from flightwall.display import RotationCursor, entry_render_state
from flightwall.feeds import FlightFeeds
from flightwall.flight_alerts import normalize_operating_status
from flightwall.flight_scene_data import flight_scene
from flightwall.household_policy import build_rotation
from flightwall.operating_map import route_endpoints


NOW = datetime(2026, 11, 4, 18, tzinfo=timezone.utc)
CONFIG = DEFAULTS | {"flightaware_enabled": True, "demo": False, "airline": "DL",
                     "flightaware_household_gate_tracking_enabled": True, "nearby_enabled": False}


def clock(seconds):
    return (NOW + timedelta(seconds=seconds)).isoformat()


def sample(start=300, **times):
    flight = {"id": "synthetic", "number": "123", "origin": "ATL", "destination": "GRR",
              "start": clock(start), "end": clock(start + 7200)}
    item = {"fa_flight_id": "exact", "scheduled_out": flight["start"], "gate_origin": "B12",
            "gate_destination": "C2", **times}
    return {"snapshot": {"flights": [dict(flight)], "last_sync": clock(0), "demo": False},
            "operating_flight": flight, "operating_status": normalize_operating_status(item, flight, NOW),
            "config": dict(CONFIG)}


def fix(state, side, seconds=0):
    lon, lat = route_endpoints(state["operating_flight"])[side]
    return {"source": "FlightAware", "provider_flight_id": "exact", "observed_at": clock(seconds),
            "flight_id": "synthetic", "latitude": lat, "longitude": lon, "groundspeed": 17, "heading": 54}


@pytest.mark.parametrize("offset,expected", [(3601, False), (3600, True), (301, True), (300, True),
                                              (1, True), (0, False), (-1, False)])
def test_gate_holds_for_an_hour_and_never_presents_a_position(offset, expected):
    state = sample(start=offset)
    state["operating_live"] = fix(state, "origin")
    scene = flight_scene(state, NOW)
    assert bool(scene) == expected
    if expected:
        assert scene["phase"] == "gate_out" and scene["illustrative_ground"]
        assert scene["ground_event_kind"] == "scheduled_out" and scene["ground_event_at"] == clock(offset)
        assert scene["gate_origin"] == "B12" and scene["observed_at"] is None
        deck = build_rotation(state, CONFIG, NOW)
        slot, = [item for item in deck if item["view"] == "flight_scene"]
        assert slot["arrival_hold"]
        if offset > 300:
            assert slot["duration_seconds"] >= 23
        cursor = RotationCursor(deck, 0)
        assert cursor.tick(deck, 0) == slot
        assert cursor.tick(deck, 120) == slot
        assert flight_scene(entry_render_state(state, CONFIG, slot, NOW), NOW, CONFIG) == scene


@pytest.mark.parametrize("reason", ["household_away", "quiet_hours"])
def test_paid_pause_can_only_illustrate_the_current_roster_before_out(tmp_path, reason):
    (tmp_path / "flightaware.key").write_text("test-only")
    feed = FlightFeeds(tmp_path)
    state = sample(start=1800)
    flight, original = state["operating_flight"], state["operating_status"]
    state["operating_live"] = fix(state, "origin")
    with patch.object(feed, "_paid_pause_reason", return_value=reason):
        for record in (None, original):
            if record:
                feed._set_operating_status(CONFIG, flight, record)
            state["operating_status"] = feed.operating_status_for_config(CONFIG, flight, NOW)
            scene = flight_scene(state, NOW)
            assert scene["schedule_only"] and scene["ground_event_kind"] == "scheduled_out"
            assert scene["observed_at"] is None and "gate_origin" not in scene
            assert "provider_flight_id" not in state["operating_status"]
            slot, = [s for s in build_rotation(state, CONFIG, NOW) if s["view"] == "flight_scene"]
            assert slot["arrival_hold"]
            assert flight_scene(entry_render_state(state, CONFIG, slot, NOW), NOW, CONFIG) == scene
        assert flight_scene(state, NOW, CONFIG | {"guest_mode": True}) is None
        assert flight_scene(state, NOW + timedelta(seconds=1800)) is None
        assert flight_scene(state | {"snapshot": state["snapshot"] | {"last_sync": clock(-7200)}}, NOW) is None
        assert flight_scene(state | {"snapshot": state["snapshot"] | {"flights": [flight, flight]}}, NOW) is None
        for change in ({"cancelled": True}, {"phase": "departed_gate"}, {"diverted": True},
                       {"times": {"actual_out": clock(-20)}}):
            feed._set_operating_status(CONFIG, flight, original | change)
            state["operating_status"] = feed.operating_status_for_config(CONFIG, flight, NOW)
            assert flight_scene(state, NOW) is None


@pytest.mark.parametrize("reason", ["daily_limit", "monthly_limit"])
def test_budget_pause_before_out_uses_only_roster_even_after_restart(tmp_path, reason):
    (tmp_path / "flightaware.key").write_text("test-only")
    feed = FlightFeeds(tmp_path)
    state = sample(start=1200, estimated_out=clock(1500))
    flight = state["operating_flight"]
    prior = state["operating_status"] | {"status": "stale", "reason": reason}
    with patch("flightwall.feeds.request_json") as request:
        for record in (prior, {"status": "unavailable", "reason": reason}):
            feed._set_operating_status(CONFIG, flight, record)
            state["operating_status"] = feed.operating_status_for_config(CONFIG, flight, NOW)
            assert state["operating_status"]["reason"] == reason
            assert "provider_flight_id" not in state["operating_status"]
            scene = flight_scene(state, NOW)
            assert scene["schedule_only"] and scene["ground_event_at"] == flight["start"]
            assert any(row.get("arrival_hold") for row in build_rotation(state, CONFIG, NOW))
            assert flight_scene(state, NOW + timedelta(seconds=1200)) is None
        for change in ({"phase": "airborne"}, {"cancelled": True}, {"reason": "provider_unavailable"}):
            feed._set_operating_status(CONFIG, flight, prior | change)
            state["operating_status"] = feed.operating_status_for_config(CONFIG, flight, NOW)
            assert flight_scene(state, NOW) is None
        request.assert_not_called()


def test_estimate_takes_precedence_and_the_wheels_off_clock_is_never_pushback():
    assert flight_scene(sample(estimated_out=clock(600)), NOW)["gate_preview"]
    assert flight_scene(sample(estimated_out=clock(3601)), NOW) is None
    assert flight_scene(sample(scheduled_out=None, scheduled_off=clock(200)), NOW) is None
    scene = flight_scene(sample(start=-600, estimated_out=clock(179)), NOW)
    assert scene["ground_event_kind"] == "estimated_out" and scene["ground_event_at"] == clock(179)


def test_final_gate_illustration_never_extends_telemetry_or_overrides_privacy():
    state = sample(start=-7400, actual_on=clock(-180), actual_in=clock(-10))
    later = NOW + timedelta(seconds=600)
    state["operating_live"] = fix(state, "destination")
    state["operating_status"]["status"] = "stale"
    scene = flight_scene(state, later)
    assert scene["phase"] == "gate_in" and scene["observed_at"] is None
    for change in ({"cancelled": True}, {"diverted": True}, {"flight_id": "other"},
                   {"times": {"estimated_in": clock(-10)}}, {"status": "unavailable"},
                   {"times": {"actual_on": clock(-5), "actual_in": clock(-10)}}):
        assert flight_scene(state | {"operating_status": state["operating_status"] | change}, later) is None
    assert flight_scene(state | {"backend_available": False}, later) is None
    assert flight_scene(state, later, CONFIG | {"guest_mode": True}) is None


def test_gate_view_waits_for_the_next_normal_poll_without_guessing_pushback():
    state = sample(start=75)
    at_poll = NOW + timedelta(seconds=120)
    preview = flight_scene(state, at_poll)
    assert preview["phase"] == "gate_out" and preview["ground_event_kind"] == "scheduled_out"
    assert flight_scene(state, NOW + timedelta(seconds=301)) is None
    state["operating_status"]["fetched_at"] = clock(120)
    assert flight_scene(state, at_poll) is None
    state["operating_status"]["phase"] = "departed_gate"
    state["operating_status"]["times"]["actual_out"] = clock(90)
    scene = flight_scene(state, at_poll)
    assert scene["phase"] == "taxi_out" and scene["illustrative_ground"]


@pytest.mark.parametrize("section,fields", [
    ("config", {"guest_mode": True}), ("config", {"flightaware_enabled": False}),
    ("config", {"flight_scene_visible": False}), ("config", {"demo": True}),
    ("snapshot", {"flights": []}), ("snapshot", {"error": "offline"}),
    ("operating_status", {"flight_id": "other"}), ("operating_status", {"provider_flight_id": ""}),
    ("operating_status", {"status": "stale"}), ("operating_status", {"fetched_at": clock(-301)}),
    ("operating_status", {"cancelled": True}), ("operating_status", {"diverted": True}),
    ("operating_status", {"number": "222"}), ("operating_status", {"phase": "blocked"}),
    ("operating_status", {"times": {"actual_on": clock(10), "scheduled_out": clock(20)}}),
])
def test_gate_views_require_a_matched_fresh_duty(section, fields):
    for state in (sample(), sample(start=-7600, actual_in=clock(-60))):
        state[section].update(fields)
        assert flight_scene(state, NOW) is None


@pytest.mark.parametrize("phase,side,kind", [("taxi_out", "origin", "actual_out"),
                                             ("taxi_in", "destination", "actual_on")])
def test_taxi_uses_a_recent_same_field_position_or_an_unmarked_illustration(phase, side, kind):
    state = sample(start=-7800 if phase == "taxi_in" else -650, **{kind: clock(-160)})
    for live in (None, fix(state, side, -121), fix(state, side, -170)):
        scene = flight_scene(state | {"operating_live": live}, NOW)
        assert scene["phase"] == phase and scene["ground_event_kind"] == kind
        assert scene["illustrative_ground"] and scene["ground_event_at"] == clock(-160)
        assert all(scene[k] is None for k in ("heading_degrees", "groundspeed_knots", "altitude_feet",
                                              "observed_at", "position_age_seconds"))
    recent = fix(state, side)
    scene = flight_scene(state | {"operating_live": recent}, NOW)
    assert scene["phase"] == phase and not scene["illustrative_ground"]
    assert scene["observed_at"] == clock(0) and scene["heading_degrees"] == 54
    for change in ({"provider_flight_id": "other"}, {"flight_id": "other"}, {"source": "unverified"},
                   {"latitude": 0}, {"altitude": 9000, "altitude_units": "feet"}):
        assert flight_scene(state | {"operating_live": recent | change}, NOW) is None
    assert flight_scene(sample(start=-7200, **{kind: clock(-3600)}), NOW) is None


def test_actual_gate_clock_survives_an_upcoming_connection_and_stops_without_buying_positions(tmp_path):
    (tmp_path / "flightaware.key").write_text("test-only")
    feed = FlightFeeds(tmp_path)
    state = sample(start=-7500, actual_on=clock(-380), actual_in=clock(-45))
    flight, status, snapshot = state["operating_flight"], state["operating_status"], state["snapshot"]
    following = flight | {"id": "next", "number": "456", "origin": "GRR", "destination": "ATL",
                          "start": clock(1800), "end": clock(8000)}
    snapshot["flights"].append(following)
    feed._gate_checkpoints.save(flight, CONFIG["airline"], status, NOW)
    with (patch("flightwall.feeds.utcnow", return_value=NOW),
          patch("flightwall.feeds.request_json") as request):
        selected = feed.select_operating_flight(snapshot, CONFIG, NOW)
        assert selected == flight
        feed.poll(CONFIG, selected)
        request.assert_not_called()
    state["operating_status"] = feed.operating_status_for_config(CONFIG, selected, NOW)
    final = NOW + timedelta(seconds=854)
    state["operating_status"] = feed.operating_status_for_config(CONFIG, selected, final)
    assert state["operating_status"]["status"] == "stale"
    scene = flight_scene(state, final)
    assert scene["phase"] == "gate_in" and scene["illustrative_ground"] and scene["observed_at"] is None
    assert scene["ground_event_kind"] == "actual_in" and scene["ground_event_at"] == clock(-45)
    assert feed.select_operating_flight(snapshot, CONFIG, final) == flight
    changed = snapshot | {"flights": [flight | {"end": clock(-330)}, following]}
    assert feed.select_operating_flight(changed, CONFIG, final) == following
    expired = final + timedelta(seconds=1)
    assert flight_scene(state, expired) is None
    assert feed.select_operating_flight(snapshot, CONFIG, expired) == following
    following["start"] = clock(280)
    assert feed.select_operating_flight(snapshot, CONFIG, NOW) == following
