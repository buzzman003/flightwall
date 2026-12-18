"""Synthetic-only airport fixes through the real roster, deck and TV controls."""
from datetime import datetime, timedelta, timezone

import pytest

from flightwall.arrival import arrival_stage
from flightwall.display import entry_render_state, fresh_household_status
from flightwall.flight_alerts import normalize_operating_status
from flightwall.flight_scene_data import flight_scene
from flightwall.household_policy import build_rotation
from flightwall.operating_map import route_endpoints
from flightwall.render import render_frame
from flightwall.taxi_display import recent_fix
from flightwall.taxi_tracker import TaxiTracker
from test_display_transitions import gui, key
from test_ground_window import NOW, clock, fix, sample


def observation(state, side, seconds, offset=0., **changes):
    lon, lat = route_endpoints(state["operating_flight"])[side]
    return {"observed_at": clock(seconds), "longitude": lon + offset, "latitude": lat, "ground": True,
            "groundspeed": 14, "heading": None, "altitude_feet": None, "break_before": False, **changes}


def tracked(phase="gate_in"):
    times = {"taxi_out": dict(start=-600, actual_out=clock(-300)),
             "takeoff": dict(start=-600, actual_out=clock(-300), actual_off=clock(-90)),
             "approach": dict(start=-7200, actual_off=clock(-6900)),
             "rollout": dict(start=-7200, actual_on=clock(-35)),
             "taxi_in": dict(start=-7200, actual_on=clock(-200)),
             "gate_in": dict(start=-7800, actual_out=clock(-7500), actual_off=clock(-7000),
                             actual_on=clock(-130), actual_in=clock(-10))}
    state = sample(**times[phase])
    state["config"].update(nearby_enabled=True, taxi_tracking_enabled=True)
    track = state["operating_taxi"] = {
        "source": "ADSB.lol", "flight_id": "synthetic", "provider_flight_id": "exact", "phase": phase,
        "coverage": {"origin": {"samples": 4, "hits": 2}, "destination": {"samples": 12, "hits": 3}},
        "origin": [], "destination": [], "live": None}
    if phase == "gate_in":
        track["origin"] = [observation(state, "origin", -7450), observation(state, "origin", -7440, .001)]
        track["destination"] = [observation(state, "destination", -110),
                                observation(state, "destination", -100, .001),
                                observation(state, "destination", -30, .002, break_before=True)]
    elif phase in ("approach", "takeoff"):
        side = "origin" if phase == "takeoff" else "destination"
        track["live"] = observation(state, side, -3, .04, ground=False, altitude_feet=3000, groundspeed=180)
    else:
        side = "origin" if phase == "taxi_out" else "destination"
        track["live"] = observation(state, side, -2, .001, groundspeed=75 if phase == "rollout" else 16)
        track[side] = [observation(state, side, -10), track["live"]]
    return state


@pytest.mark.parametrize("phase", ["taxi_out", "rollout", "taxi_in", "takeoff", "approach"])
def test_fresh_match_drives_only_the_operating_scene(phase):
    state = tracked(phase)
    config = state["config"]
    scene = flight_scene(state, NOW)
    assert scene["position_source"] == "ADSB.lol"
    assert scene["phase"] == ("airborne" if phase in ("takeoff", "approach") else phase)
    deck = build_rotation(state, config, NOW)
    slot = next(slot for slot in deck if slot["view"] == "flight_scene")
    assert bool(slot.get("arrival_hold")) == (phase != "takeoff")
    assert flight_scene(entry_render_state(state, config, slot, NOW), NOW, config) == scene
    assert not entry_render_state(state, config, {"view": "home"}, NOW).get("operating_taxi")
    assert not any(s["view"] == "operating_map" for s in deck)
    if phase in ("takeoff", "approach"):
        assert scene["altitude_feet"] == 3000
        assert "taxi_points" not in scene
    else:
        assert scene["heading_degrees"] is None
        assert scene["taxi_bearing"] == pytest.approx(90.)
        assert len(scene["taxi_points"]) == 2


def test_adsb_lol_does_not_change_provider_polling_or_override_newer_provider_data():
    state = tracked("approach")
    flight = state["operating_flight"]
    point = recent_fix(state["operating_taxi"], "airborne", NOW - timedelta(hours=1), NOW, route_endpoints(flight))
    assert arrival_stage(flight, state["operating_status"], point, NOW) is None
    assert flight_scene(state, NOW)["arrival_stage"] == "approach"
    state["operating_live"] = fix(state, "destination", -1) | {"altitude": 1800, "altitude_units": "feet"}
    scene = flight_scene(state, NOW)
    assert scene.get("position_source") != "ADSB.lol" and scene["altitude_feet"] == 1800
    state["operating_live"]["observed_at"] = clock(-60)
    assert flight_scene(state, NOW)["position_source"] == "ADSB.lol"


@pytest.mark.parametrize("change", [
    {"observed_at": clock(-31)}, {"observed_at": clock(1)}, {"observed_at": "old"},
    {"longitude": 0.}, {"latitude": False}, {"heading": float("nan")}, {"altitude_feet": 9800},
    {"ground": False}, {"groundspeed": -1}])
def test_bad_airport_fix_does_not_prevent_an_illustration_or_provider_fallback(change):
    state = tracked("taxi_out")
    state["operating_taxi"]["live"].update(change)
    assert flight_scene(state, NOW)["illustrative_ground"]
    state["operating_live"] = fix(state, "origin")
    scene = flight_scene(state, NOW)
    assert scene["heading_degrees"] == 54 and scene.get("position_source") != "ADSB.lol"


def test_gate_replay_keeps_ends_separate_and_never_interpolates_across_gaps():
    state = tracked()
    gate = flight_scene(state, NOW)
    assert gate["phase"] == "gate_in" and gate["taxi_replays"] == ["taxi_in", "taxi_out"]
    assert gate["observed_at"] is None and "taxi_points" not in gate
    state.update(taxi_replay_phase="taxi_in", taxi_replay_progress=.5)
    scene = flight_scene(state, NOW)
    assert scene["phase"] == "taxi_in" and scene["taxi_replay"] and scene["taxi_gap"]
    assert scene["taxi_coverage"] == {"samples": 12, "hits": 3}
    assert len(scene["taxi_points"]) == 2 and scene["observed_at"] == clock(-100)
    assert scene["replay_seconds"] == 40 and scene["replay_duration"] == 80
    assert scene["groundspeed_knots"] is None and "taxi_bearing" not in scene
    assert scene["taxi_bounds"][2] == state["operating_taxi"]["destination"][-1]["longitude"]
    state.update(taxi_replay_phase="taxi_out", taxi_replay_progress=1)
    scene = flight_scene(state, NOW)
    assert scene["phase"] == "taxi_out" and scene["observed_at"] == clock(-7440)
    assert scene["taxi_coverage"] == {"samples": 4, "hits": 2}
    assert scene["taxi_bearing"] == pytest.approx(90.)
    assert flight_scene(state, NOW + timedelta(seconds=290))["phase"] == "taxi_out"
    assert flight_scene(state, NOW + timedelta(seconds=890)) is None


@pytest.mark.parametrize("section,change", [
    ("operating_taxi", {"flight_id": "other"}), ("operating_taxi", {"provider_flight_id": "other"}),
    ("operating_taxi", {"source": "unsupported"}), ("operating_taxi", {"phase": "taxi_in"}),
    ("config", {"nearby_enabled": False}), ("config", {"taxi_tracking_enabled": False}),
    ("config", {"motion_effects": False}),
    ("config", {"guest_mode": True}), ("config", {"demo": True}), ("config", {"flightaware_enabled": False}),
    ("config", {"flight_scene_visible": False}), ("snapshot", {"demo": True}),
    ("operating_status", {"diverted": True}), ("operating_status", {"cancelled": True}),
    ("operating_status", {"fetched_at": clock(-301)})])
def test_paused_replay_cannot_outlive_eligibility(section, change):
    state = tracked()
    state.update(rotation_paused=True, taxi_replay_phase="taxi_in", taxi_replay_progress=.7)
    state[section].update(change)
    scene = flight_scene(state, NOW)
    assert not scene or not (scene.get("taxi_replays") or scene.get("taxi_replay") or scene.get("taxi_points"))
    offline = fresh_household_status(state, state["config"], NOW, backend_available=False)
    assert "operating_taxi" not in offline and flight_scene(offline, NOW) is None


@pytest.mark.parametrize("change", [{"longitude": 0.}, {"observed_at": clock(-131)}, {"observed_at": clock(-9)},
                                    {"observed_at": clock(-110)}, {"ground": False}, {"break_before": True}])
def test_invalid_or_isolated_fixes_cannot_produce_a_route(change):
    state = tracked()
    state["operating_taxi"]["destination"][1].update(change)
    assert flight_scene(state, NOW)["taxi_replays"] == ["taxi_out"]


def test_real_tv_starts_once_then_t_cycles_arrival_departure_and_gate(monkeypatch):
    pygame = pytest.importorskip("pygame")
    state = tracked()
    t = key(pygame, pygame.K_t)
    result = gui(monkeypatch, [[], [], [], [], [], [], [t], [t], [t], []],
                 times=[0., 4., 5., 24., 25., 70., 71., 73., 75., 90.],
                 status=state, slots=None, wall_start=NOW, gl=True)
    assert [s.get("taxi_replay_phase") for s in result.states] == [
        None, None, "taxi_in", "taxi_in", None, None, "taxi_in", "taxi_out", None, None]
    assert result.states[3]["taxi_replay_progress"] == 1.
    assert not result.settings


def test_pause_defers_auto_but_allows_explicit_t_and_guest_immediately_hides_it(monkeypatch):
    pygame = pytest.importorskip("pygame")
    result = gui(monkeypatch, [[], [key(pygame, pygame.K_SPACE)], [], [key(pygame, pygame.K_t)],
                               [key(pygame, pygame.K_g)]], times=[0., 1., 10., 12., 12.5],
                 status=tracked(), slots=None, wall_start=NOW)
    assert "taxi_replay_phase" not in result.states[2]
    assert result.states[3]["taxi_replay_phase"] == "taxi_in"
    assert not result.states[4]["operating_taxi"] and result.states[4]["view"] != "flight_scene"


def test_midnight_rollover_from_radio_observations_through_both_renderers(tmp_path):
    """Cross midnight in Central time while taxiing. No HTTP or real credentials."""
    midnight = datetime(2026, 11, 5, 6, tzinfo=timezone.utc)
    def at(delta):
        return midnight + timedelta(seconds=delta)

    state = tracked()
    state["config"]["timezone"] = "America/Chicago"
    flight = state["operating_flight"]
    flight.update(start=at(-7500).isoformat(), end=at(30).isoformat())
    state["snapshot"].update(flights=[dict(flight)], last_sync=at(-60).isoformat())
    item = {"fa_flight_id": "exact", "scheduled_out": flight["start"], "actual_on": at(-220).isoformat()}

    def provider(ds, **changes):
        return normalize_operating_status(item | changes, flight, at(ds)) | {
            "registration": "N123AB", "atc_ident": "DAL123"}

    lon, lat = route_endpoints(flight)["destination"]
    tracker = TaxiTracker(tmp_path)
    for ds in (-10, -5, 5):
        def fetch(path):
            if "trace" in path:
                return {"icao": "abc123", "timestamp": at(-230).timestamp(), "trace": []}
            return {"now": at(ds).timestamp()*1000,
                    "ac": [{"r": "N123AB", "flight": "DAL123", "hex": "abc123", "seen_pos": 1,
                            "lat": lat, "lon": lon + ds/10000, "alt_baro": "ground", "gs": 15}]}
        tracker.poll(flight, provider(ds), None, at(ds), fetch)
    status = state["operating_status"] = provider(20, actual_in=at(18).isoformat())
    state["operating_taxi"] = tracker.snapshot(flight, status, at(20))
    deck = build_rotation(state, state["config"], at(20))
    slot = next(s for s in deck if s["view"] == "flight_scene")
    assert slot["taxi_replays"] == ["taxi_in"]
    tv = entry_render_state(state, state["config"], slot, at(20))
    tv.update(taxi_replay_phase="taxi_in", taxi_replay_progress=1)
    software = render_frame(tv, state["config"])
    assert software.size == (512, 256) and "flight_scene" not in software.info
    gl = render_frame(tv | {"scene_elapsed": 3, "defer_display_overlays": True}, state["config"])
    replay, _ = gl.info["flight_scene"]
    assert replay["taxi_replay"] and len(replay["taxi_points"]) == 2
    assert replay["observed_at"] == at(4).isoformat()
    assert "N123AB" not in str(replay) and "abc123" not in str(replay)
