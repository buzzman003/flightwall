"""Post-flight Companion projection using local synthetic history only."""
from datetime import timedelta
import json

import pytest

from flightwall import flight_recap
from flightwall.config import private_json
from flightwall.flight_history import FlightHistory, _Frame, flight_key
from flightwall.flight_radio import RadioCache
from test_airframes_replay import activate
from test_flight_radio import clip
from test_ground_window import NOW, clock
from test_taxi_display import tracked


def _record(root, phase="gate_in"):
    status = tracked(phase)
    history = FlightHistory(root)
    assert history.record(status, status["config"], NOW)
    return status["config"], history.path, flight_key(status)


def test_actual_clocks_and_caption_counts_only(tmp_path, monkeypatch):
    config, path, key = _record(tmp_path)
    activate(tmp_path)
    cache = RadioCache(tmp_path)
    cache.append(key, "DAL123", [clip(1), clip(2, NOW-timedelta(seconds=130)),
                                 clip(3, NOW-timedelta(hours=4))], NOW, airframes=True)
    cache.append(key, "DAL123", [clip(4)], NOW)
    cache.append("b"*32, "DAL123", [clip(5)], NOW, airframes=True)
    index = cache.path / (key+".json")
    rows = json.loads(index.read_text())
    private_json(index, rows + rows[:])
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    monkeypatch.setattr(RadioCache, "sound", lambda *a: pytest.fail("No audio access"))
    monkeypatch.setattr(flight_recap.AirframesClient, "_rows", lambda *a: pytest.fail("No API call"))
    report, = flight_recap.recaps(tmp_path, config, NOW)
    assert report == dict(number="DL123", origin="ATL", destination="GRR", out_at=clock(-7500),
                          landed_at=clock(-130), in_at=clock(-10), block_minutes=124,
                          radio_matches=2, tracking_gaps=True)
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert flight_recap.recaps(tmp_path, config, NOW+timedelta(days=29))[0]["radio_matches"] is None
    assert not flight_recap.recaps(tmp_path, config, NOW+timedelta(days=31))


@pytest.mark.parametrize("phase", ("takeoff", "approach", "taxi_out", "rollout", "taxi_in"))
def test_no_inferred_milestones(tmp_path, phase):
    config, _, _ = _record(tmp_path, phase)
    activate(tmp_path)
    rows = flight_recap.recaps(tmp_path, config, NOW)
    if phase in ("rollout", "taxi_in"):
        row, = rows
        assert row["landed_at"] == clock(-35 if phase == "rollout" else -200)
        assert row["out_at"] is row["in_at"] is row["block_minutes"] is None
        assert row["radio_matches"] == 0 and row["tracking_gaps"]
    else:
        assert not rows


def test_same_number_on_return_leg_keeps_separate_counts_and_times(tmp_path):
    config, path, key = _record(tmp_path)
    activate(tmp_path)
    data = json.loads(path.read_text())
    number, origin, destination, rows = data[key]
    for row in rows:
        for i in (0, 2, 11):
            if row[i] is not None:
                row[i] -= 3*3600*1000
    data[key] = (number, destination, origin, rows)
    private_json(path, data)
    status = tracked("gate_in")
    status["operating_status"]["provider_flight_id"] = "different"
    status["operating_taxi"]["provider_flight_id"] = "different"
    assert FlightHistory(tmp_path).record(status, config, NOW)
    RadioCache(tmp_path).append(key,"DAL123",[clip(1,NOW-timedelta(hours=3))],NOW,airframes=True)
    newest, previous = flight_recap.recaps(tmp_path, config, NOW)
    assert newest["in_at"] == clock(-10) and newest["radio_matches"] == 0
    assert previous["in_at"] == clock(-10810) and previous["radio_matches"] == 1


@pytest.mark.parametrize("changes", [dict(demo=True), dict(guest_mode=True), dict(flight_cards_visible=False),
                                      dict(buzz_board_visible=False), dict(flight_scene_visible=False),
                                      dict(flightaware_enabled=False)])
def test_disabled_before_any_history_access(tmp_path, monkeypatch, changes):
    config, _, _ = _record(tmp_path)
    monkeypatch.setattr(flight_recap, "FlightHistory", lambda *a: pytest.fail("Access blocked"))
    assert not flight_recap.recaps(tmp_path, config | changes, NOW)


def test_invalid_sequence_future_or_broken_files_omitted(tmp_path):
    config, path, key = _record(tmp_path)
    assert not flight_recap.recaps(tmp_path, config, NOW - timedelta(seconds=1))
    assert not flight_recap.recaps(tmp_path, config, NOW.replace(tzinfo=None))
    data = json.loads(path.read_text())
    data[key][-1][-1][11] -= 180_000
    private_json(path, data)
    assert not flight_recap.recaps(tmp_path, config, NOW)
    path.write_text("not a replay")
    assert not flight_recap.recaps(tmp_path, config, NOW)


def test_tracking_breaks_compare_actual_gate_time_and_position_intervals(tmp_path):
    config, path, key = _record(tmp_path)
    data = json.loads(path.read_text())
    frames = data[key][-1]
    out, *_, landed, gate = (_Frame(*row) for row in frames)
    # Synthetic observations every ten seconds. A two-minute hold on the
    # final static arrival should not indicate a gap in the moving track.
    takeoff = out.event + 20_000
    airborne = out._replace(phase="airborne", kind=None, event=None)
    frames.clear()
    for at in range(out.event, gate.event, 10_000):
        frame = out if at < takeoff else airborne if at < landed.event else landed
        frames.append(frame._replace(at=at, observed=at, broken=False))
    frames.append(gate._replace(at=gate.event+120_000))
    check = NOW + timedelta(minutes=3)
    private_json(path, data)
    assert not flight_recap.recaps(tmp_path, config, check)[0]["tracking_gaps"]
    frames[5] = frames[5]._replace(broken=True)
    private_json(path, data)
    assert flight_recap.recaps(tmp_path, config, check)[0]["tracking_gaps"]
    del frames[5:9]
    private_json(path, data)
    assert flight_recap.recaps(tmp_path, config, check)[0]["tracking_gaps"]


def test_broadcastify_count_separate_from_airframes(tmp_path, monkeypatch):
    config, _, _ = _record(tmp_path)
    activate(tmp_path)
    before, = flight_recap.recaps(tmp_path, config, NOW)
    monkeypatch.setattr(flight_recap, "markers", lambda *_: ("opaque",))
    after, = flight_recap.recaps(tmp_path, config, NOW)
    assert after == dict(before, broadcastify_bookmarks=1)
    assert after["radio_matches"] == 0
    assert not flight_recap.recaps(tmp_path, dict(config, guest_mode=True), NOW)
