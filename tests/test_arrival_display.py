"""Automatic landing views through the real household deck and TV cursor."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flightwall import display
from flightwall.config import DEFAULTS
from flightwall.flight_alerts import normalize_operating_status
from flightwall.household_policy import build_rotation


NOW = datetime(2027, 7, 3, 22, tzinfo=timezone.utc)
CONFIG = DEFAULTS | {"demo": False, "airline": "DL", "flightaware_enabled": True,
                     "flightaware_household_gate_tracking_enabled": True}


def sample(*, landed=False, **fix):
    flight = {"id": "opaque", "origin": "ATL", "destination": "VPS", "number": "123",
              "start": "2027-07-03T21:00:00Z", "end": "2027-07-03T22:10:00Z"}
    report = {"fa_flight_id": "provider", "actual_off": "2027-07-03T21:15:00Z"}
    if landed:
        report["actual_on"] = "2027-07-03T21:59:59Z"
    live = {"observed_at": NOW.isoformat(), "source": "FlightAware",
            "flight_id": flight["id"], "provider_flight_id": "provider",
            "latitude": 30.515, "longitude": -86.51, "altitude_units": "feet",
            "altitude": 1200, "groundspeed": 148, "heading": 190}
    return {"snapshot": {"flights": [flight], "demo": False, "last_sync": NOW.isoformat()},
            "config": dict(CONFIG), "operating_flight": flight,
            "operating_status": normalize_operating_status(report, flight, NOW),
            "operating_live": live | fix, "backend_available": True}


def test_automatic_arrival_takes_priority_until_landing_view_ends():
    deck = build_rotation(sample(altitude=9000), CONFIG, NOW)
    cursor = display.RotationCursor(deck, 0)
    assert cursor.tick(deck, 1)["view"] == "details"
    final = build_rotation(sample(), CONFIG, NOW)
    scene = cursor.tick(final, 2)
    assert scene["view"] == "flight_scene" and scene["arrival_hold"]
    assert final[cursor.index - 1]["view"] == "buzz_board"
    assert cursor.tick(final, 43) == scene and cursor.remaining(scene, 43) == 1
    assert cursor.stopped_at is None and cursor.started_at == 2
    # A confirmed touchdown may arrive before the first ground fix.
    landed = sample(landed=True) | {"operating_live": None}
    bridge = build_rotation(landed, CONFIG, NOW)
    assert cursor.tick(bridge, 44)["view"] == "flight_scene"
    assert cursor.started_at == 2
    assert not any(s["view"] == "operating_map" for s in bridge)
    taxi = build_rotation(landed, CONFIG, NOW + timedelta(seconds=200))
    assert cursor.tick(taxi, 244)["arrival_hold"] and cursor.started_at == 2
    later = build_rotation(landed, CONFIG, NOW + timedelta(seconds=301))
    assert not any(s["view"] == "flight_scene" for s in later)
    board = cursor.tick(later, 345)
    assert board["view"] == "buzz_board" and cursor.remaining(board, 345) == 1
    assert cursor.tick(later, 345 + board["duration_seconds"]) != board


def test_runway_fix_keeps_focus_through_a_slow_exit_fix_and_gate_in():
    on_strip = sample(landed=True, latitude=30.481, longitude=-86.515, altitude=100, groundspeed=23)
    ground = build_rotation(on_strip, CONFIG, NOW)
    assert not any(slot["view"] == "operating_map" for slot in ground)
    cursor = display.RotationCursor(ground, 0)
    assert cursor.tick(ground, 0)["arrival_hold"]
    off_strip = sample(landed=True, latitude=30.49, longitude=-86.51, altitude=100, groundspeed=18)
    cleared = build_rotation(off_strip, CONFIG, NOW)
    assert cursor.tick(cleared, 5)["view"] == "flight_scene" and cursor.following_arrival
    assert not any(slot["view"] == "operating_map" for slot in cleared)
    off_strip["operating_status"].update(phase="at_gate")
    off_strip["operating_status"]["times"]["actual_in"] = NOW.isoformat()
    for age in (299, 300, 301, 899):
        at_gate = build_rotation(off_strip, CONFIG, NOW + timedelta(seconds=age))
        assert cursor.tick(at_gate, age)["arrival_hold"]
    expired = build_rotation(off_strip, CONFIG, NOW + timedelta(seconds=900))
    assert cursor.tick(expired, 900)["view"] == "buzz_board"
    assert not cursor.following_arrival
    assert not any(slot["view"] == "flight_scene" for slot in expired)


def test_landing_hold_respects_controls_and_featured_album():
    deck = build_rotation(sample(), CONFIG, NOW)
    cursor = display.RotationCursor(deck, 0)
    assert cursor.tick(deck, 1, automatic=False)["view"] == "details"
    cursor.hold_until = 45
    assert cursor.tick(deck, 44)["view"] == "details"
    assert cursor.tick(deck, 45)["view"] == "flight_scene"
    cursor.retreat(deck, 46)
    manual = cursor.tick(deck, 47)
    assert manual["view"] == "buzz_board"
    assert cursor.tick(deck, 46 + manual["duration_seconds"])["view"] == "flight_scene"
    album = {"view": display.COUPLE_PHOTOS, "key": "album", "duration_seconds": 10}
    only = display._featured_photos([*deck, album], {
        "mode": "only", "until": (NOW + timedelta(hours=1)).isoformat()}, NOW)
    assert cursor.tick(only, 70)["view"] == display.COUPLE_PHOTOS
    assert cursor.tick(deck, 71)["view"] == "flight_scene"


@pytest.mark.parametrize("changed", [{"flight_scene_visible": False}, {"flight_cards_visible": False},
                                     {"guest_mode": True}, {"buzz_board_visible": False}, {"demo": True}])
def test_paused_landing_view_cannot_outlive_eligibility(changed):
    status = sample()
    deck = build_rotation(status, CONFIG, NOW)
    cursor = display.RotationCursor(deck, 0)
    assert cursor.tick(deck, 1)["arrival_hold"]
    hidden = build_rotation(status, CONFIG | changed, NOW)
    assert cursor.tick(hidden, 2, automatic=False)["view"] != "flight_scene"
    assert not cursor.following_arrival


def test_gui_follows_descent_and_rollout_with_a_continuous_camera_clock(monkeypatch):
    pygame = pytest.importorskip("pygame")
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    conn = Mock(data_dir=None)
    conn.status.return_value = sample(altitude=9000)
    frames = []
    screen = SimpleNamespace(gl=True, draw=lambda frame, _: frames.append(frame.info.get("flight_scene")))
    tick = [0.]
    changes = iter([(1., sample(altitude=9000)), (3., sample()), (29., sample(altitude=800)),
                    (44., sample(landed=True) | {"operating_live": None}), (49., sample() | {"backend_available": False})])

    def events():
        tick[0], conn.status.return_value = next(changes)
        return []

    with patch.object(display, "datetime") as clock, patch.object(display, "DisplayScreen", return_value=screen), \
            patch.object(display.time, "monotonic", side_effect=lambda: tick[0]), \
            patch.object(pygame.event, "get", side_effect=events), patch.object(pygame.time, "Clock"):
        clock.now.return_value = NOW
        display.run_gui(conn, windowed=True, max_frames=5)
    assert frames[0] is None and frames[-1] is None
    assert [frame[1] for frame in frames[1:4]] == [0., 26., 41.]
    assert [frame[0]["arrival_stage"] for frame in frames[1:4]] == ["approach", "approach", "rollout"]
    assert all(not frame[0]["paused"] for frame in frames[1:4])
