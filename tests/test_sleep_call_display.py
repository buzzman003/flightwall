"""Synthetic overnight calls. No network, camera, audio or user files."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flightwall import display
from test_call_display import call, call_status
from test_display_transitions import NOW, gui, key


def sleeping_call(**fields):
    status = call_status(**fields)
    status["config"].update(sleep_enabled=True, sleep_start="12:00", sleep_end="14:00")
    return status


def test_call_alone_temporarily_interrupts_sleep_and_escape_goes_straight_to_black(monkeypatch, call):
    pg = call.pg
    with patch.object(display.NotePlayer, "slots", return_value=[]) as notes, \
            patch.object(display.EchoAlerts, "visible", return_value=("id", "Alarm", "Test", 1, NOW)):
        result = gui(monkeypatch, [[], [key(pg, pg.K_y)], [key(pg, pg.K_ESCAPE)], []],
                     status=sleeping_call())
    assert call.replies == [(2, True)]
    assert call.dismissed and call.closed
    for frame in result.frames[:2]:
        assert frame.info["quick_share"] is call.picture
        assert "call_badge" in frame.info
        assert not {"shopping_scroll", "timer_tiles", "echo_alert"}.intersection(frame.info)
    assert not result.settings
    for frame in result.frames[2:]:
        assert frame.getbbox() is None and not frame.info
    assert notes.called and all(not c.args[2] for c in notes.call_args_list)


@pytest.mark.parametrize("overrides", [
    {"call": False}, {"call": "yes"}, {"kind": "photo"}, {"kind": "video"},
    {"caller": "Unknown"}, {"preview": True}, {"talkback": "true"},
])
def test_previews_and_non_calls_never_wake_sleeping_tv(monkeypatch, call, overrides):
    result = gui(monkeypatch, [[], []], status=sleeping_call(**overrides))
    assert call.permissions == [False, False]
    assert not call.replies
    assert all(frame.getbbox() is None and not frame.info for frame in result.frames)


@pytest.mark.parametrize("reason", ["guest", "demo", "offline", "focus", "focus_event"])
def test_sleeping_board_still_requires_private_foreground_session(monkeypatch, call, reason):
    status = sleeping_call()
    if reason == "guest":
        status["config"]["guest_mode"] = True
    elif reason == "demo":
        status["snapshot"]["demo"] = True
    elif reason == "offline":
        status["backend_available"] = False
    elif reason == "focus":
        call.focused = False
    events = [call.pg.event.Event(call.pg.WINDOWFOCUSLOST)] if reason == "focus_event" else []
    result = gui(monkeypatch, [events], status=status)
    assert call.permissions == [False] and result.frames[0].getbbox() is None


def test_overnight_call_can_continue_through_six_am_then_return_to_board(monkeypatch, call):
    pg = call.pg
    just_before_six = datetime(2026, 10, 31, 10, 59, 59, tzinfo=timezone.utc)
    status = call_status(talkback=False)
    status["config"].update(sleep_enabled=True, sleep_start="23:00", sleep_end="06:00")
    result = gui(monkeypatch, [[], [], [key(pg, pg.K_ESCAPE)]], times=[0, 1, 1.1],
                 status=status, wall_start=just_before_six)
    assert all("call_badge" in frame.info for frame in result.frames[:2])
    assert "timer_tiles" not in result.frames[0].info and "timer_tiles" in result.frames[1].info
    assert result.frames[2].getbbox() and "quick_share" not in result.frames[2].info
    assert not call.replies and not result.settings


def test_daytime_call_cannot_rewake_the_tv_from_a_lingering_status(monkeypatch, call):
    status = sleeping_call()
    status["config"]["sleep_start"] = "13:01"
    result = gui(monkeypatch, [[], [], []], times=[0, 60, 60.1], status=status)
    assert call.permissions == [True, False, False]
    assert all(frame.getbbox() is None for frame in result.frames[1:])


def test_board_header_only_on_display_get_after_a_frame(tmp_path):
    (tmp_path / "control-token.txt").write_text("synthetic-test-data")
    conn = display.BackendConnection(tmp_path, {"control_port": 8765})
    opener = Mock()
    opener.open.side_effect = lambda *a, **kw: BytesIO(b"{}")
    with patch.object(display.urllib.request, "build_opener", return_value=opener):
        conn.status()
        conn.board_sleeping = True
        conn.status()
        conn.board_sleeping = False
        conn.status()
        conn.settings({"brightness": .4})
        conn.request("display", {})
        conn.request("status")
    requests = [entry.args[0] for entry in opener.open.call_args_list]
    assert [req.get_header("X-flight-wall-board") for req in requests] == [
        None, "sleeping", "awake", None, None, None]
    assert all(req.get_header("Authorization") == "Bearer synthetic-test-data" for req in requests)


def test_heartbeat_tracks_the_board_behind_call_and_local_w_override(monkeypatch, tmp_path, call):
    pg = call.pg
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    conn = display.BackendConnection(tmp_path, {"control_port": 8765})
    status = sleeping_call()
    seen, frames = [], []
    clock = [0]
    steps = iter([[], [], [key(pg, pg.K_ESCAPE)], [key(pg, pg.K_w)], []])
    screen = SimpleNamespace(gl=False, draw=lambda frame, _: frames.append(frame.copy()))

    def events():
        clock[0] = len(frames) * 2.1
        return next(steps)

    def poll():
        seen.append(conn.board_sleeping)
        return deepcopy(status)

    with patch.object(conn, "status", side_effect=poll), patch.object(conn, "request") as post, \
            patch.object(display, "datetime") as date, patch.object(display, "DisplayScreen", return_value=screen), \
            patch.object(display.time, "monotonic", side_effect=lambda: clock[0]), \
            patch.object(pg.time, "Clock"), patch.object(pg.event, "get", side_effect=events), \
            patch.object(pg.joystick, "get_count", return_value=0):
        date.now.side_effect = lambda *_: NOW + timedelta(seconds=clock[0])
        display.run_gui(conn, windowed=True, max_frames=5, initial_status=status)
    assert seen == [True, True, True, False]
    assert "call_badge" in frames[0].info and frames[2].getbbox() is None and frames[3].getbbox()
    assert conn.board_sleeping is None
    post.assert_not_called()
