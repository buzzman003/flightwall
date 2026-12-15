"""Simulated companion sharing on the TV. No personal media or network."""
from datetime import datetime, timedelta, timezone
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw
import pytest

from flightwall import display, render
from test_display_transitions import NOW, gui, key, status_for


@pytest.mark.parametrize("compact", (False, True))
@pytest.mark.parametrize("demo", (False, True))
def test_tv_date_uses_the_local_day_and_clears_pause_and_demo(compact, demo):
    # Thursday UTC is still Wednesday evening in the household's timezone.
    stamp = datetime(2026, 12, 17, 5, 50, tzinfo=timezone.utc)
    state = dict(display_timezone="America/Chicago", rotation_hold_seconds=45, demo=demo)
    image = Image.new("RGB", render.BASE_SIZE)
    with patch.object(render, "_text", wraps=render._text) as text:
        render._header(ImageDraw.Draw(image), state, stamp, "CURRENTLY STAYING", page_scale=2, compact=compact)
    labels = {call.args[2]: call.args[1] for call in text.call_args_list}
    assert {"Wednesday Dec 16", "11:50 PM CST", "DELAY 45S"} <= set(labels)
    assert labels["11:50 PM CST"][0] == 496
    assert labels["Wednesday Dec 16"][0] - render._width("Wednesday Dec 16") > (380 if demo else 280)
    if demo:
        assert image.getpixel((348, 9)) == render.AMBER


@pytest.mark.parametrize("still", (True, False))
@pytest.mark.parametrize("scale", ("integer", "fit", "fill"))
def test_share_preserves_portrait_aspect_brightness_and_source_pixels(still, scale):
    photo = Image.new("RGB", (180, 320), (200, 100, 50))
    board = Image.new("RGB", render.BASE_SIZE, (255, 0, 0))
    board.info.update(quick_share=photo, share_still=still, shopping_scroll=(370, "HIDDEN", 2))
    config = {"led_effect": True, "dot_gap": .5, "brightness": .5, "display_scale_mode": scale}
    size = (1024, 576)
    assert display._screen_viewport(size, board, config) == (0, 0, *size)
    image = display._present_frame(board, config, size)
    assert image.getbbox() == (350, 0, 674, 576)
    assert image.getcolors() and set(image.getcolors()) == {
        (324*576, (100, 50, 25)), ((1024 - 324)*576, (0, 0, 0))}
    assert photo.getpixel((0, 0)) == (200, 100, 50)


def test_share_uses_the_entire_native_screen_for_both_display_paths():
    pygame = pytest.importorskip("pygame")
    size = (1024, 576)
    media = Image.new("RGB", size, (180, 19, 197))
    media.putpixel((1023, 575), (100, 56, 200))
    frame = Image.new("RGB", render.BASE_SIZE)
    frame.info["quick_share"] = media
    screen = display.DisplayScreen.__new__(display.DisplayScreen)
    screen.pygame, screen.screen = pygame, pygame.Surface(size)
    config = {"brightness": 1, "led_effect": True, "display_scale_mode": "integer"}
    with patch.object(pygame.display, "flip"):
        screen.gl = None
        screen.draw(frame, config)
        assert pygame.image.tobytes(screen.screen, "RGB") == media.tobytes()
        screen.gl = Mock()
        with patch.object(screen, "_blit_gl") as blit:
            screen.draw(frame, config)
            output, left, bottom = blit.call_args.args
            assert (left, bottom, output.size) == (0, 0, size)
            assert output.tobytes() == media.tobytes()


def test_photo_is_fitted_once_and_forgotten_as_soon_as_the_board_resumes():
    pygame = pytest.importorskip("pygame")
    screen = display.DisplayScreen.__new__(display.DisplayScreen)
    screen.pygame, screen.screen, screen.gl = pygame, pygame.Surface((1024, 576)), None
    frame = Image.new("RGB", render.BASE_SIZE)
    frame.info.update(quick_share=Image.new("RGB", (640, 360), (200, 40, 20)), share_still=True)
    with patch.object(pygame.display, "flip"), patch.object(display, "_present_frame", wraps=display._present_frame) as present:
        screen.draw(frame, {"brightness": 1})
        screen.draw(frame.copy(), {"brightness": 1})
        assert present.call_count == 1
        screen.draw(frame, {"brightness": .5})
        assert tuple(screen.screen.get_at((0, 0)))[:3] == (100, 20, 10)
        screen.draw(Image.new("RGB", render.BASE_SIZE), {"brightness": .5})
        assert screen._shared_still is None and tuple(screen.screen.get_at((0, 0)))[:3] == (0, 0, 0)


def sharing_status(kind="photo", **settings):
    return status_for(**settings) | {
        "quick_share": {"id": "b"*32, "kind": kind, "until": None},
        "shopping_list": {"items": [{"name": "Milk"}]},
        "timers": [{"label": "Pie", "ends_at": (NOW + timedelta(minutes=10)).isoformat()}],
    }


def test_real_tv_status_and_viewer_expire_before_the_next_poll(monkeypatch, tmp_path):
    from flightwall.backend import Runtime
    from flightwall import share_viewer

    runtime = Runtime(tmp_path, tmp_path)
    runtime.config.update({"demo": False, "guest_mode": False})
    status = runtime.display_status(now=NOW)
    assert status["config"]["guest_mode"] is False and status["config"]["demo"] is False
    photo = Image.new("RGB", (64, 36), (50, 70, 190))
    status["quick_share"] = {"id": "b"*32, "kind": "photo", "until": (NOW + timedelta(seconds=1)).isoformat()}

    def receive(viewer, key):
        viewer._picture = photo

    def synchronous(*, target, args, **kwargs):
        return SimpleNamespace(start=lambda: target(*args))

    monkeypatch.setattr(share_viewer.ShareViewer, "_get", receive)
    monkeypatch.setattr(share_viewer, "threading", SimpleNamespace(RLock=share_viewer.threading.RLock, Thread=synchronous))
    result = gui(monkeypatch, [[], [], []], times=[0, .99, 1], status=status)
    assert [frame.info.get("quick_share") is photo for frame in result.frames] == [True, True, False]
    assert result.states[-1]["card_remaining"] == 1


@pytest.fixture()
def viewer(monkeypatch):
    class Viewer:
        active = closed = dismissed = False
        start, end = 0, 300
        picture = Image.new("RGB", (320, 180), (202, 12, 100))
        permissions = []

        def frame(self, status, config, tick, now, *, allowed):
            self.permissions.append(allowed)
            self.active = not self.dismissed and self.start <= tick < self.end
            return self.picture if self.active else None

        def dismiss(self):
            self.dismissed = True

        def close(self):
            self.closed = True

    fake = Viewer()
    monkeypatch.setitem(sys.modules, "flightwall.share_viewer", SimpleNamespace(ShareViewer=lambda _: fake))
    return fake


@pytest.mark.parametrize("kind", ("photo", "video", "live"))
def test_share_replaces_deck_without_counting_as_a_visit_and_esc_preserves_clock(monkeypatch, viewer, kind):
    pygame = pytest.importorskip("pygame")
    viewer.start = 4
    result = gui(monkeypatch, [[], [], [key(pygame, pygame.K_RIGHT)], [key(pygame, pygame.K_ESCAPE)], [], []],
                 times=[0, 4, 5, 60, 70.9, 71], status=sharing_status(kind))
    assert viewer.dismissed and viewer.closed
    assert [state["view"] for state in result.states] == ["home", "home", "home", "map"]
    assert result.states[1]["card_remaining"] == pytest.approx(11/15)
    assert {i for i, _ in result.patches} == {0, 3, 4}
    for index in (1, 2):
        info = result.frames[index].info
        assert info["quick_share"] is viewer.picture and info["share_still"] == (kind == "photo")
        assert "shopping_scroll" not in info and info["timer_tiles"]
        assert result.caches[index] == (False, True, True)
        if kind != "photo":
            assert result.rates[index] >= 8
    assert "shopping_scroll" in result.frames[3].info and "quick_share" not in result.frames[3].info
    assert not result.caches[3][0]


def test_echo_alert_overlays_share_and_clears_without_dismissing_it(monkeypatch, viewer):
    pygame = pytest.importorskip("pygame")
    alert = ("test", "Alarm", "Wake up", 1, NOW)
    with patch.object(display.EchoAlerts, "visible", side_effect=[alert, None]), \
            patch.object(display.EchoAlerts, "dismiss") as dismiss:
        result = gui(monkeypatch, [[], [key(pygame, pygame.K_RETURN)]], status=sharing_status())
    dismiss.assert_called_once_with(alert)
    first, second = result.frames
    assert first.info["echo_alert"][0][1] == 34 and first.info["timer_tiles"]
    assert "echo_alert" not in second.info and "quick_share" in second.info
    assert not viewer.dismissed
    shown = display._present_frame(first, {"led_effect": True, "brightness": 1}, (1280, 720))
    assert shown.getpixel((640, 360)) == viewer.picture.getpixel((0, 0))
    assert len(shown.crop((540, 4, 740, 76)).getcolors()) > 1
    assert len(shown.crop((150, 100, 1150, 165)).getcolors()) > 1


@pytest.mark.parametrize("block", ("guest", "offline", "settings", "help", "sleep", "demo"))
def test_share_is_hidden_immediately_when_privacy_or_tv_state_changes(monkeypatch, viewer, block):
    pygame = pytest.importorskip("pygame")
    status = sharing_status()
    if block == "sleep":
        status["config"].update(sleep_enabled=True, sleep_start="13:01", sleep_end="14:00")
    if block == "demo":
        status["snapshot"]["demo"] = True
    trigger = {"guest": pygame.K_g, "settings": pygame.K_s, "help": pygame.K_h}
    events = [key(pygame, trigger[block])] if block in trigger else []
    result = gui(monkeypatch, [[], events], times=[0, 60], status=status, fail_fetch=block == "offline")
    assert viewer.permissions == [block != "demo", False]
    assert ("quick_share" in result.frames[0].info) == (block != "demo")
    assert "quick_share" not in result.frames[1].info
    if block != "demo":
        assert not result.caches[1][0]


@pytest.mark.parametrize("hold", (False, True))
def test_share_ends_without_unpausing_or_spending_the_delay(monkeypatch, viewer, hold):
    pygame = pytest.importorskip("pygame")
    viewer.start, viewer.end = 5, 120
    result = gui(monkeypatch, [[key(pygame, pygame.K_p if hold else pygame.K_SPACE)], [], [], []],
                 times=[0, 5, 119, 120], status=sharing_status())
    assert [state["view"] for state in result.states] == ["home", "home"]
    assert result.states[-1]["rotation_paused"] == (not hold)
    assert result.states[-1]["rotation_hold_seconds"] == (40 if hold else 0)


def test_family_video_is_paused_once_and_resumed_at_its_previous_position(monkeypatch, viewer):
    viewer.start, viewer.end = 5, 120
    movies = Mock(active="video", job=None, start=0, end=20, position=5, picture=None)
    movies.slot.return_value = None
    movies.label.return_value = "FAMILY VIDEO"
    monkeypatch.setattr(display, "FamilyVideos", lambda _: movies)
    slot = {"view": display.COUPLE_PHOTOS, "key": "family-video", "family_video": True, "duration_seconds": 20}
    result = gui(monkeypatch, [[], [], [], []], times=[0, 5, 119, 120], slots=[slot], status=sharing_status())
    assert [call.args for call in movies.update.call_args_list] == [
        (0, True, False), (5, True, True), (120, True, False)]
    assert [state["card_remaining"] for state in result.states] == [.75, .75]
    movies.close.assert_called_once()
