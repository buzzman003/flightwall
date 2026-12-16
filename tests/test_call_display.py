"""TV-only consent and overlays with fake calls. No camera, mic or network."""
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image
import pytest

from flightwall import display, render
from test_display_transitions import NOW, gui, key
from test_quick_share_display import sharing_status


def call_status(**fields):
    status = sharing_status("live")
    status["quick_share"].update({"call": True, "caller": "Lisa", "talkback": True, **fields})
    return status


@pytest.fixture
def call(monkeypatch):
    pg = pytest.importorskip("pygame")

    class Viewer:
        active = closed = dismissed = False
        picture = Image.new("RGB", (320, 180), (140, 105, 200))
        playback_ok = True
        return_state = "waiting"
        loading = False
        focused = True
        replies = []
        swaps = {}
        permissions = []

        def frame(self, status, config, tick, now, *, allowed):
            self.permissions.append(allowed)
            status["quick_share"].update(self.swaps.get(len(self.permissions), {}))
            if not allowed:
                self.dismiss()
            self.active = not self.dismissed
            return self.picture if self.active and not self.loading else None

        def answer(self, accept):
            self.replies.append((len(self.permissions), accept))
            self.return_state = "connected" if accept else "declined"

        def dismiss(self):
            self.active = False
            self.dismissed = True

        def close(self):
            self.closed = True

    viewer = Viewer()
    viewer.pg = pg
    monkeypatch.setitem(sys.modules, "flightwall.share_viewer", SimpleNamespace(ShareViewer=lambda _: viewer))
    monkeypatch.setitem(sys.modules, "flightwall.share_power", SimpleNamespace(LivePower=Mock))
    monkeypatch.setattr(pg.display, "get_active", lambda: True)
    monkeypatch.setattr(pg.key, "get_focused", lambda: viewer.focused)
    return viewer


@pytest.mark.parametrize("accept", [True, False])
def test_only_the_fresh_local_answer_changes_the_return_direction(monkeypatch, call, accept):
    pg = call.pg
    answer = key(pg, pg.K_y if accept else pg.K_n)
    result = gui(monkeypatch, [[], [answer], [answer], [key(pg, pg.K_ESCAPE)]], status=call_status())
    assert call.replies == [(2, accept)]
    first, second, third, board = result.frames
    for frame in (first, second, third):
        assert frame.info["quick_share"] is call.picture
        assert frame.info["timer_tiles"] and "shopping_scroll" not in frame.info
    assert first.info["call_badge"] == display._call_badge("Lisa", False, "waiting", True)
    assert second.info["call_badge"] == display._call_badge("Lisa", False, "connected" if accept else "declined", True)
    assert "call_badge" not in board.info and "quick_share" not in board.info
    assert call.dismissed and call.closed and not result.caches[-1][0]


def test_y_held_across_arrival_must_be_released_before_fresh_press(monkeypatch, call):
    pg = call.pg
    down = key(pg, pg.K_y)
    release = pg.event.Event(pg.KEYUP, key=pg.K_y)
    gui(monkeypatch, [[down], [down], [release], [down]], status=call_status())
    assert call.replies == [(4, True)]


def test_ambiguous_yes_and_no_are_not_consent(monkeypatch, call):
    pg = call.pg
    gui(monkeypatch, [[], [key(pg, pg.K_y), key(pg, pg.K_n)]], status=call_status())
    assert not call.replies


@pytest.mark.parametrize("reason", ["held", "queued", "repeat", "modified", "old", "new_id", "new_caller",
                                    "no_request", "loading", "controller", "unavailable", "remote"])
def test_no_implicit_opt_in(monkeypatch, call, reason):
    pg = call.pg
    status = call_status(talkback=reason != "no_request")
    times = [0, 1 if reason == "old" else .1]
    press = pg.event.Event(pg.KEYDOWN, key=pg.K_y, repeat=reason == "repeat",
                           mod=pg.KMOD_CTRL if reason == "modified" else 0)
    if reason == "held":
        monkeypatch.setattr(pg.key, "get_pressed", lambda: {pg.K_y: True, pg.K_n: False})
    elif reason == "queued":
        monkeypatch.setattr(pg.event, "peek", lambda *a, **kw: True)
    elif reason == "new_id":
        call.swaps[2] = {"id": "c" * 32}
    elif reason == "new_caller":
        call.swaps[2] = {"caller": "Chris"}
    elif reason == "loading":
        call.loading = True
    elif reason == "unavailable":
        call.return_state = "unavailable"
    elif reason == "controller":
        press = pg.event.Event(pg.JOYBUTTONDOWN, button=0)
    elif reason == "remote":
        status["quick_share"].update(accept=True, answer=True, key="Y", return_state="connected")
        press = pg.event.Event(pg.USEREVENT, key=pg.K_y)
    result = gui(monkeypatch, [[], [press]], times=times, status=status)
    assert call.replies == []
    if reason == "no_request":
        assert result.frames[0].info["call_badge"] == display._call_badge("Lisa", False, "off", True)
    if reason == "loading":
        assert result.frames[0].info["call_badge"] == display._call_badge("Lisa", True, "off", True)


@pytest.mark.parametrize("reason", ["lost_focus", "lost_event", "guest", "sleep", "offline", "help", "settings", "quit"])
def test_interruptions_end_call_and_cancel_pending_answer(monkeypatch, call, reason):
    pg = call.pg
    status = call_status()
    events = [key(pg, pg.K_y)]
    keys = {"guest": pg.K_g, "settings": pg.K_s, "help": pg.K_h}
    if reason in keys:
        events.append(key(pg, keys[reason]))
    elif reason == "lost_focus":
        monkeypatch.setattr(pg.key, "get_focused", lambda: len(call.permissions) < 1)
    elif reason == "lost_event":
        events.append(pg.event.Event(pg.WINDOWFOCUSLOST))
    elif reason == "sleep":
        status["config"].update(sleep_enabled=True, sleep_start="13:01", sleep_end="14:00")
    elif reason == "quit":
        events.append(pg.event.Event(pg.QUIT))
    result = gui(monkeypatch, [[], events], times=[0, 60 if reason in {"sleep", "offline"} else .1],
                 status=status, fail_fetch=reason == "offline")
    assert call.replies == [] and call.dismissed and call.closed
    assert "call_badge" in result.frames[0].info
    assert not {"call_badge", "quick_share"}.intersection(result.frames[-1].info)
    assert not result.caches[-1][0]


def test_regular_screen_share_has_no_call_label_or_talkback(monkeypatch, call):
    pg = call.pg
    result = gui(monkeypatch, [[], [key(pg, pg.K_y)]], status=sharing_status("live"))
    assert not call.replies and not any("call_badge" in frame.info for frame in result.frames)


@pytest.mark.parametrize("state", ["waiting", "connected", "off", "declined", "unavailable", "starting"])
def test_call_badge_has_accurate_local_status_and_bounded_copy(state):
    display._call_badge.cache_clear()
    with patch.object(display, "_text", wraps=display._text) as text:
        box, image = display._call_badge("Chris", False, state, False)
    labels = [entry.args[2] for entry in text.call_args_list]
    assert "CHRIS LIVE / NO AUDIO" in labels and "ESC END" in labels
    assert ("TV CAMERA + MIC LIVE" in labels) == (state == "connected")
    assert ("SHARE TV CAMERA + MIC WITH CHRIS?" in labels) == (state == "waiting")
    assert ("Y" in labels and "N" in labels) == (state == "waiting")
    assert box[0] > 0 and box[0] + image.width < 512 and box[1] + image.height < 256
    for entry in text.call_args_list:
        x, y = entry.args[1]
        w = render._width(entry.args[2])
        if entry.kwargs.get("align") == "right":
            x -= w
        assert 0 < x and x + w < image.width and 0 < y and y + 7 < image.height


def test_call_preserves_live_image_echo_and_timers_and_refreshes_gpu_on_answer(monkeypatch, call):
    pg = call.pg
    call.playback_ok = False
    alert = ("test", "Alarm", "Wake up", 1, NOW)
    with patch.object(display.EchoAlerts, "visible", return_value=alert):
        result = gui(monkeypatch, [[], [key(pg, pg.K_y)]], status=call_status())
    before, after = result.frames
    assert "echo_alert" in before.info and "timer_tiles" in before.info
    config = {"brightness": .5, "led_effect": True}
    software = display._present_frame(before, config, (1024, 576))
    assert software.getpixel((400, 300)) == (70, 52, 100)
    assert software.getpixel((1023, 575)) == (70, 52, 100)
    screen = display.DisplayScreen.__new__(display.DisplayScreen)
    screen.pygame, screen.gl, screen.texture, screen.screen = pg, Mock(), 42, pg.Surface(software.size)
    with patch.object(pg.display, "flip") as flip, patch.object(screen, "_blit_gl") as blit:
        screen.draw(before, config)
        screen.draw(after, config)
    assert flip.call_count == 2 and not screen._share_gl_failed
    screen.gl.glTexImage2D.assert_called_once()
    screen.gl.glTexSubImage2D.assert_not_called()
    assert blit.call_count == 6
    badge, x, bottom = blit.call_args_list[2].args
    y = software.height - bottom - badge.height
    assert y > software.height // 2
    assert badge.tobytes() == software.crop((x, y, x + badge.width, y + badge.height)).tobytes()
