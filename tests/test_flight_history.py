"""Operating history must stay narrow, finite, and separate from live data."""
from datetime import timedelta
import json
import os
from unittest.mock import patch

import pytest

from flightwall.flight_history import FlightHistory, flight_key
from flightwall.flight_scene import _camera
from flightwall.taxi_display import _trace
from test_ground_window import NOW, clock, sample
from test_taxi_display import observation, tracked


def test_history_only_keeps_illustration_fields_and_reuses_samples(tmp_path):
    history = FlightHistory(tmp_path)
    state = tracked("approach")
    state["operating_status"]["aircraft_type"] = "B738"
    state["operating_status"]["provider_flight_id"] = "sensitive-provider"
    state["operating_taxi"]["provider_flight_id"] = "sensitive-provider"
    state["operating_flight"]["description"] = "sensitive-crew"
    state["snapshot"]["flights"][0]["description"] = "sensitive-crew"
    state["presence"] = {"private": "sensitive-gps"}
    with patch("flightwall.flight_scene_data.datalink_for_scene", return_value={"body":"sensitive-link"}):
        live = history.record(state, state["config"], NOW)
        assert live["datalink"]
        with patch("flightwall.flight_history.private_json") as write:
            history.record(state, state["config"], NOW+timedelta(seconds=1))
            write.assert_not_called()
    file = history.path.read_text(encoding="utf-8")
    for text in ("sensitive", "synthetic", "datalink", "description", "snapshot", "presence"):
        assert text not in file
    if os.name == "posix":
        assert history.path.stat().st_mode & 0o077 == 0
    recording, = FlightHistory(tmp_path).flights(NOW)
    assert recording.key == flight_key(state) and len(recording.key) == 32
    assert recording.start == recording.end == NOW and recording.duration == 0
    assert "DL123" in recording.label and "ATL-GRR" in recording.label
    replay = recording.scene_at(12)
    assert replay["history_replay"] and not replay["history_gap"]
    assert replay["aircraft_type"] == "B738" and replay["observed_at"] == live["observed_at"]
    assert replay["longitude"] == live["longitude"] and "datalink" not in replay
    replay["origin_lonlat"][0] = 0
    assert recording.scene_at(-5)["origin_lonlat"] == live["origin_lonlat"]


@pytest.mark.parametrize("flag", ["deadhead", "standby", "commute_role", "traveler", "cancelled",
                                   "guest_mode", "demo", "fake", "backend_available", "stale"])
def test_history_never_admits_ineligible_scenes(tmp_path,flag):
    history = FlightHistory(tmp_path)
    state = tracked("takeoff")
    if flag in ("guest_mode","demo"):
        state["config"][flag] = True
    elif flag == "fake":
        state["snapshot"]["demo"] = True
    elif flag == "backend_available":
        state[flag] = False
    elif flag == "stale":
        state["snapshot"]["last_sync"] = clock(-3600)
    else:
        state["operating_flight"][flag] = True
        state["snapshot"]["flights"][0][flag] = True
    assert history.record(state, state["config"], NOW) is None
    assert not history.flights(NOW) and not history.path.exists()


def test_terminal_batch_rebuilds_distinct_paths_and_preserves_gaps(tmp_path):
    state = tracked("gate_in")
    history = FlightHistory(tmp_path)
    history.record(state, state["config"], NOW)
    replay, = FlightHistory(tmp_path).flights(NOW)
    assert replay.duration == 7450
    depart = replay.scene_at(10)
    assert depart["phase"] == "taxi_out" and len(depart["taxi_points"]) == 2
    assert depart["position_source"] == "ADSB.lol"
    empty = replay.scene_at(3400)
    assert empty["history_gap"] and empty["groundspeed_knots"] is None
    arrive = replay.scene_at(7350)
    assert arrive["phase"] == "taxi_in" and len(arrive["taxi_points"]) == 2
    assert not arrive["history_gap"]
    gap = replay.scene_at(7351)
    assert gap["history_gap"] and gap["taxi_gap"] and gap["longitude"] == arrive["longitude"]
    assert gap["heading_degrees"] is None and gap["groundspeed_knots"] is None
    after = replay.scene_at(7420)
    assert not after["history_gap"] and after["taxi_points"][-1]["break_before"]
    gate = replay.scene_at(9999)
    assert gate["phase"] == "gate_in" and gate["illustrative_ground"] and gate["observed_at"] is None
    for frame in (depart, empty, arrive, gap, after, gate):
        _camera(frame, (1280,720), 3.5)


def test_same_timestamp_preserves_trace_break_and_scalar_gate_labels(tmp_path):
    state = tracked("taxi_out")
    state["operating_taxi"]["live"].update(observed_at=clock(0), break_before=True)
    history = FlightHistory(tmp_path)
    history.record(state, state["config"], NOW)
    with patch("flightwall.flight_history.private_json") as write:
        history.record(state, state["config"], NOW+timedelta(seconds=2))
        write.assert_not_called()
    replay, = FlightHistory(tmp_path).flights(NOW)
    assert replay.scene_at(5)["history_gap"]
    scene = replay.scene_at(10)
    assert scene["taxi_points"][-1]["break_before"]
    assert scene["gate_origin"] == "B12" and not scene["history_gap"]


def test_same_live_fix_accepts_late_trace_repairs_without_reparsing_idle_polls(tmp_path):
    state = tracked("taxi_out")
    history = FlightHistory(tmp_path)
    history.record(state, state["config"], NOW)
    later = NOW+timedelta(seconds=2)
    with patch("flightwall.flight_history._trace", wraps=_trace) as parse:
        for _ in range(5):
            history.record(state, state["config"], later)
        parse.assert_not_called()
        points = state["operating_taxi"]["origin"]
        points.insert(1, observation(state, "origin", -5, .0005))
        history.record(state, state["config"], later)
        replay, = FlightHistory(tmp_path).flights(later)
        assert len(replay.scene_at(10)["taxi_points"]) == 3
        assert replay.duration == 10 and not replay.scene_at(3)["history_gap"]
        points[1]["break_before"] = True  # Same count and same newest point.
        history.record(state, state["config"], later)
        assert parse.call_count == 2
    replay, = FlightHistory(tmp_path).flights(later)
    assert replay.scene_at(3)["history_gap"]
    assert replay.scene_at(10)["taxi_points"][1]["break_before"]


def test_gate_in_accepts_delayed_departure_history_without_duplicating_gate_frame(tmp_path):
    state = tracked("gate_in")
    history = FlightHistory(tmp_path)
    departure = state["operating_taxi"].pop("origin")
    history.record(state, state["config"], NOW)
    state["operating_taxi"]["origin"] = departure
    later = NOW+timedelta(seconds=4)
    history.record(state, state["config"], later)
    recording, = FlightHistory(tmp_path).flights(later)
    assert recording.end == NOW and recording.duration == 7450
    assert len(recording.scene_at(10)["taxi_points"]) == 2


def test_gate_preview_does_not_displace_two_completed_legs_and_expiry_is_persisted(tmp_path):
    history = FlightHistory(tmp_path)
    keys = []
    for i in range(3):
        state = sample(start=-7600, actual_in=clock(-20))
        state["operating_status"]["provider_flight_id"] = "leg"+str(i)
        keys.append(flight_key(state))
        history.record(state, state["config"], NOW+timedelta(seconds=i))
    when = NOW+timedelta(seconds=5)
    assert [f.key for f in history.flights(when)] == keys[2:0:-1]
    state = sample(start=300)
    history.record(state, state["config"], when)
    assert history.retained_keys(when) == {keys[1], keys[2], flight_key(state)}
    assert [f.key for f in history.flights(when)] == keys[2:0:-1]
    later = when+timedelta(days=31)
    assert not history.retained_keys(later) and not history.flights(later)
    history.record({}, state["config"], later)
    assert json.loads(history.path.read_text()) == {}


def test_malformed_cache_and_io_failures_do_not_interrupt_tv(tmp_path):
    history = FlightHistory(tmp_path)
    history.path.write_text("{")
    assert not history.flights(NOW)
    state = tracked("taxi_out")
    with patch("flightwall.flight_history.private_json", side_effect=OSError):
        assert history.record(state, state["config"], NOW) is None
    assert not history.flights(NOW)
    history.record(state, state["config"], NOW)
    data = json.loads(history.path.read_text())
    data[flight_key(state)][3][0][3] = "untrusted"
    history.path.write_text(json.dumps(data))
    assert not history.flights(NOW)
