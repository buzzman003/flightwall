"""Native TV event loop, real synthetic recording, no device or network access."""
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from flightwall import display, render
from flightwall.flight_history import FlightHistory
from test_display_transitions import key, status_for
from test_ground_window import NOW
from test_taxi_display import tracked


pygame = pytest.importorskip("pygame")
OPEN = [(0, pygame.K_s), (.1, pygame.K_p), (.2, pygame.K_RETURN)]


def replay_loop(monkeypatch, tmp_path, inputs, *, changed=None):
    """Run real settings, rendering and overlays with a stand-in for the HDMI sink."""
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    leg = tracked("gate_in")
    history = FlightHistory(tmp_path)
    history.record(leg, leg["config"], NOW)
    assert len(history.flights(NOW)) == 1
    live = status_for(flightaware_enabled=True, sleep_enabled=False, timers_enabled=True)
    live["snapshot"]["last_sync"] = NOW.isoformat()
    live["timers"] = [{"label": "KITCHEN", "ends_at": (NOW + timedelta(minutes=2)).isoformat()}]
    frames, saved = [], []
    tick = 0

    def status():
        if changed == "outage":
            raise OSError("offline")
        if changed == "demo_snapshot":
            live["snapshot"]["demo"] = True
        elif changed:
            live["config"].update(changed)
        return deepcopy(live)

    def save(patch):
        saved.append(patch)
        live["config"].update(patch)

    def events():
        nonlocal tick
        tick, code = inputs[len(frames)]
        if isinstance(code, tuple):
            return [pygame.event.Event(pygame.JOYHATMOTION, value=code)]
        if isinstance(code, str):
            return [pygame.event.Event(pygame.JOYBUTTONDOWN, button={"A": 0, "B": 1, "LB": 4}[code])]
        return [] if code is None else [key(pygame, code)]

    class Screen:
        gl = True

        def __init__(self, *args):
            self.screen = pygame.Surface((1280, 720))

        def draw(self, frame, config):
            frames.append(frame.copy())

    date = Mock()
    date.now.side_effect = lambda *_: NOW + timedelta(seconds=tick)
    monkeypatch.setattr(display, "DisplayScreen", Screen)
    monkeypatch.setattr(display, "datetime", date)
    monkeypatch.setattr(display, "time", SimpleNamespace(monotonic=lambda: tick))
    monkeypatch.setattr(pygame.time, "Clock", lambda: SimpleNamespace(tick=lambda _rate: None))
    monkeypatch.setattr(pygame.event, "get", events)
    monkeypatch.setattr(pygame.joystick, "get_count", lambda: 0)
    monkeypatch.setattr(pygame.display, "get_active", lambda: True)
    monkeypatch.setattr(pygame.key, "get_focused", lambda: True)
    connection = SimpleNamespace(data_dir=tmp_path, settings=save, status=status)
    display.run_gui(connection, windowed=True, max_frames=len(inputs), initial_status=deepcopy(live))
    assert len(frames) == len(inputs)
    return frames, saved


def test_settings_replay_with_timer_speed_seek_pause_and_return(monkeypatch, tmp_path):
    frames, saved = replay_loop(monkeypatch, tmp_path, OPEN + [
        (.45, pygame.K_UP), (.7, pygame.K_RIGHT), (1., pygame.K_SPACE), (3., None),
        (3.25, pygame.K_SPACE), (3.5, pygame.K_LEFT), (3.75, pygame.K_ESCAPE),
        (4., pygame.K_ESCAPE), (4.1, None)])
    assert saved == []
    assert ["flight_scene" in f.info for f in frames] == [False]*2 + [True]*7 + [False]*3
    shots = [f.info["flight_scene"][0] for f in frames[2:9]]
    assert all(s["history_replay"] and s["origin"] == "ATL" and s["destination"] == "GRR" for s in shots)
    assert [s["history_speed"] for s in shots] == [8, 16, 16, 16, 16, 16, 16]
    assert [s["history_paused"] for s in shots] == [False, False, False, True, True, False, False]
    assert [s["history_elapsed"] for s in shots] == pytest.approx([0, 2, 66, 70.8, 70.8, 70.8, 14.8])
    # Even when paused, timers must keep advancing on wall time, not recorded time.
    for index, remaining in ((5, 119), (6, 117)):
        expected = render._timer_tiles([{"label": "KITCHEN", "remaining_seconds": remaining}], 1.)
        (box, tile), = frames[index].info["timer_tiles"]
        assert box == expected[0][0] and tile.tobytes() == expected[0][1].tobytes()


@pytest.mark.parametrize("changed", ["outage", "demo_snapshot", {"guest_mode": True},
                                    {"flight_cards_visible": False}, {"flight_scene_visible": False},
                                    {"buzz_board_visible": False}])
def test_paused_replay_disappears_at_first_ineligible_frame(monkeypatch, tmp_path, changed):
    frames, saved = replay_loop(monkeypatch, tmp_path, OPEN + [
        (.5, pygame.K_SPACE), (2.1, None), (2.2, None)], changed=changed)
    assert not saved
    assert frames[3].info["flight_scene"][0]["history_paused"]
    assert all("flight_scene" not in f.info for f in frames[4:])


def test_physical_guest_key_stops_replay_without_waiting_for_poll(monkeypatch, tmp_path):
    frames, saved = replay_loop(monkeypatch, tmp_path, OPEN + [(.4, pygame.K_g), (.5, None)])
    assert frames[2].info["flight_scene"][0]["history_replay"]
    assert saved == [{"guest_mode": True}]
    assert all("flight_scene" not in f.info for f in frames[3:])


def test_gamepad_keeps_legend_on_first_lb_and_can_replay_on_second(monkeypatch, tmp_path):
    frames, saved = replay_loop(monkeypatch, tmp_path, [
        (0, "B"), (.1, "LB"), (.2, "LB"), (.3, "A"), (.4, (0, 1)),
        (.5, "A"), (.6, "B"), (.7, "B"), (.8, None)])
    assert not saved
    assert "rotation_legend" in frames[1].info and "rotation_legend" not in frames[2].info
    assert frames[3].info["flight_scene"][0]["history_speed"] == 8
    assert frames[4].info["flight_scene"][0]["history_speed"] == 16
    assert frames[5].info["flight_scene"][0]["history_paused"]
    assert all("flight_scene" not in f.info for f in frames[6:])


def test_last_transmission_holds_final_frame_even_after_fast_forward(monkeypatch, tmp_path):
    from flightwall import radio_playback

    # A fake local clip ends just before gate-in. Cross its timestamp in one
    # frame, then let the actual playback queue decide when the leg can close.
    row = {"id": "test", "at": (NOW-timedelta(seconds=1)).isoformat(), "audio": True}
    channel = Mock()
    channel.get_busy.side_effect = [True, False]
    play = Mock(return_value=channel)

    def enabled(player, tick):
        player.enabled = True
        return "ATC / TEST"

    monkeypatch.setattr(radio_playback.RadioPlayback, "status", enabled)
    monkeypatch.setattr(radio_playback.RadioCache, "rows", lambda self, key, now: [row])
    monkeypatch.setattr(radio_playback.RadioCache, "sound", lambda self, key, entry: b"audio")
    monkeypatch.setattr(radio_playback, "_play", play)
    frames, saved = replay_loop(monkeypatch, tmp_path, OPEN + [
        (.3, pygame.K_UP), (.4, pygame.K_UP), (.5, pygame.K_UP), (.6, pygame.K_UP),
        (60., None), (63., None), (64., None), (65., None)])
    assert not saved
    play.assert_called_once_with(b"audio")
    for frame in frames[7:10]:
        scene = frame.info["flight_scene"][0]
        assert scene["history_elapsed"] == scene["history_duration"]
    assert frames[8].info["flight_scene"][0]["radio"]["playing"]
    assert "flight_scene" not in frames[10].info
