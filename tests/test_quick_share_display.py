"""Simulated companion sharing on the TV. No personal media or network."""
from datetime import datetime, timedelta, timezone
import os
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
        screen.gl, screen.texture = Mock(), 42
        with patch.object(display, "_present_frame") as composite:
            screen.draw(frame, config)
            composite.assert_not_called()
            screen.gl.glViewport.assert_called_once_with(0, 0, *size)
            assert screen.gl.glTexImage2D.call_args.args[-1] == media.tobytes()
            assert screen._uploaded is media


def test_motion_uses_one_texture_skips_duplicates_and_repaints_overlays():
    pygame = pytest.importorskip("pygame")
    screen = display.DisplayScreen.__new__(display.DisplayScreen)
    gl = Mock()
    gl.glGenTextures.return_value = 7
    screen.gl, screen.texture, screen.pygame, screen.screen = gl, 42, pygame, pygame.Surface((1024, 577))
    config = {"brightness": .5, "led_effect": False}
    frame = Image.new("RGB", render.BASE_SIZE)
    original = Image.new("RGB", (320, 120), (180, 100, 50))
    frame.info["quick_share"] = original
    with patch.object(display.time, "monotonic", return_value=1), patch.object(pygame.display, "flip") as flip, \
            patch.object(screen, "_blit_gl") as blit, patch.object(display, "_present_frame") as composite:
        screen.draw(frame, config)
        screen.draw(frame.copy(), config)
        flip.assert_called_once()
        gl.glViewport.assert_called_once_with(0, 97, 1024, 384)
        gl.glBindTexture.assert_called_with(gl.GL_TEXTURE_2D, screen.texture)
        gl.glColor3f.assert_any_call(.5, .5, .5)
        gl.glColor3f.assert_called_with(1., 1., 1.)
        assert gl.glTexImage2D.call_args.args[3:5] == original.size
        screen.draw(frame, {"brightness": .8})
        frame.info["timer_tiles"] = [((10, 0, 64, 32), Image.new("RGB", (64, 32), "red"))]
        frame.info["echo_alert"] = ((15, 40, 96, 20), Image.new("RGB", (96, 20), "blue"))
        screen.draw(frame, config)
        gl.glTexImage2D.assert_called_once()
        gl.glTexSubImage2D.assert_not_called()
        assert [c.args[1:] for c in blit.call_args_list] == [(20, 505), (30, 442)]
        assert [c.args[0].getpixel((1, 1)) for c in blit.call_args_list] == [(127, 0, 0), (0, 0, 127)]
        frame.info.pop("timer_tiles")
        frame.info.pop("echo_alert")
        frame.info["quick_share"] = original.copy()
        screen.draw(frame, config)
        gl.glTexSubImage2D.assert_called_once()
        assert gl.glTexSubImage2D.call_args.args[4:6] == original.size
        frame.info["quick_share"] = Image.new("RGB", (120, 320))
        screen.draw(frame, config)
        gl.glViewport.assert_called_with(404, 0, 216, 577)
        gl.glGenTextures.assert_called_once()
        assert gl.glTexImage2D.call_count == 2
        composite.assert_not_called()
        frame.info.clear()
        screen.draw(frame, config)
        gl.glDeleteTextures.assert_called_once_with([7])
        assert screen._uploaded is screen._last_motion is screen._share_texture is None
        composite.assert_called_once()


def test_motion_driver_failure_falls_back_and_restores_led_state():
    pygame = pytest.importorskip("pygame")
    screen = display.DisplayScreen.__new__(display.DisplayScreen)
    screen.gl, screen.texture, screen.pygame, screen.screen = Mock(), 42, pygame, pygame.Surface((512, 256))
    screen.gl.glTexImage2D.side_effect = RuntimeError("unsupported")
    frame = Image.new("RGB", render.BASE_SIZE)
    frame.info["quick_share"] = Image.new("RGB", (90, 160), (150, 100, 50))
    with patch.object(pygame.display, "flip"), patch.object(screen, "_blit_gl") as blit:
        screen.draw(frame, {"brightness": .5})
        output = blit.call_args.args[0]
        assert output.getbbox() == (184, 0, 328, 256)
        assert output.getpixel((200, 100)) == (75, 50, 25)
        screen.gl.glDeleteTextures.assert_called_once()
        screen.gl.glColor3f.assert_called_with(1., 1., 1.)
        screen.gl.glBindTexture.assert_called_with(screen.gl.GL_TEXTURE_2D, screen.texture)
        assert screen._share_gl_failed and screen._uploaded is None
        screen.draw(frame, {"brightness": 1})
        assert blit.call_args.args[0].getpixel((200, 100)) == (150, 100, 50)
        screen.gl.glTexImage2D.assert_called_once()


def test_real_gl_motion_orientation_reuse_and_following_led_card(monkeypatch):
    if os.environ.get("SDL_VIDEODRIVER") == "dummy":
        pytest.skip("Dummy SDL driver has no GL context")
    if not os.environ.get("SDL_VIDEODRIVER") and os.name != "nt":
        monkeypatch.setenv("SDL_VIDEODRIVER", "offscreen")
    pygame = pytest.importorskip("pygame")
    pytest.importorskip("OpenGL")
    pygame.display.quit()
    try:
        pygame.display.init()
        set_mode = pygame.display.set_mode
        with patch.object(pygame.display, "set_mode", lambda size, flags: set_mode(size, flags | pygame.HIDDEN)):
            screen = display.DisplayScreen(pygame, (512, 288), False)
        if not screen.gl:
            if os.environ.get("FLIGHTWALL_REQUIRE_OPENGL") == "1":
                pytest.fail("OpenGL required")
            pytest.skip("No OpenGL on this host")
        gl = screen.gl
        source = Image.new("RGB", (121, 144))
        source.paste((200, 120, 60), (0, 0, 61, 72))
        source.paste((10, 20, 240), (61, 72, 121, 144))
        frame = Image.new("RGB", render.BASE_SIZE)
        frame.info["quick_share"] = source
        def pixel(x, y):
            return tuple(gl.glReadPixels(x, 287 - y, 1, 1, gl.GL_RGB, gl.GL_UNSIGNED_BYTE))
        # Read the completed back buffer before swap, also on a hidden window.
        with patch.object(pygame.display, "flip"):
            screen.draw(frame, {"brightness": .5})
            assert not screen._share_gl_failed
            assert pixel(134, 0) == pixel(377, 287) == (0, 0, 0)
            assert pixel(135, 0) == (100, 60, 30)
            assert pixel(376, 287) == (5, 10, 120)
            frame.info["quick_share"] = Image.new("RGB", source.size, (180, 220, 10))
            screen.draw(frame, {"brightness": 1})
            assert pixel(250, 100) == (180, 220, 10)
            assert not screen._share_gl_failed
            texture = screen._share_texture
            screen.draw(Image.new("RGB", render.BASE_SIZE, (115, 165, 200)), {"brightness": 1})
            assert not gl.glIsTexture(texture)
            assert pixel(0, 16) == (115, 165, 200) and pixel(0, 15) == (0, 0, 0)
            assert gl.glGetTexParameteriv(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MAG_FILTER) == gl.GL_NEAREST
            assert gl.glGetError() == gl.GL_NO_ERROR
    finally:
        pygame.quit()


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


@pytest.fixture(autouse=True)
def power(monkeypatch):
    power = Mock()
    monkeypatch.setitem(sys.modules, "flightwall.share_power", SimpleNamespace(LivePower=lambda: power))
    return power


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
    monkeypatch.setattr(share_viewer, "threading", SimpleNamespace(Condition=share_viewer.threading.Condition, Thread=synchronous))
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


def test_live_waits_for_new_frame_instead_of_sleeping_after_vsync(monkeypatch, viewer):
    viewer.wait_for_frame = Mock()
    result = gui(monkeypatch, [[], [], []], times=[0, .033, .066], status=sharing_status("live"))
    assert result.rates == []  # Never throttle with an additional clock.tick after the frame wait.
    assert viewer.wait_for_frame.call_count == 2
    for call in viewer.wait_for_frame.call_args_list:
        image, seconds = call.args
        assert image is viewer.picture and seconds == pytest.approx(1/30)


def test_live_power_tracks_visible_picture_focus_and_exit(monkeypatch, viewer, power):
    pygame = pytest.importorskip("pygame")
    viewer.frame = Mock(side_effect=[None, viewer.picture, viewer.picture, viewer.picture, None, viewer.picture, None])
    viewer.active = True
    with patch.object(pygame.display, "get_active", return_value=True), \
            patch.object(pygame.key, "get_focused", side_effect=[True, True, False, True, True]):
        gui(monkeypatch, [[], [], [], [], [], [], [key(pygame, pygame.K_g)]], status=sharing_status("live"))
    assert [call.args[0] for call in power.update.call_args_list] == [False, True, True, False, False, True, False]
    power.close.assert_called_once_with()


def test_live_power_released_on_viewer_failure(monkeypatch, viewer, power):
    viewer.frame = Mock(side_effect=RuntimeError("Share failed"))
    with pytest.raises(RuntimeError, match="Share failed"):
        gui(monkeypatch, [[]], status=sharing_status("live"))
    power.close.assert_called_once_with()


@pytest.mark.parametrize("kind", ["photo", "video"])
def test_photos_and_video_loops_never_request_live_power(monkeypatch, viewer, power, kind):
    pygame = pytest.importorskip("pygame")
    with patch.object(pygame.display, "get_active", return_value=True), patch.object(pygame.key, "get_focused", return_value=True):
        gui(monkeypatch, [[], [key(pygame, pygame.K_ESCAPE)]], status=sharing_status(kind))
    assert not any(call.args[0] for call in power.update.call_args_list)
    power.close.assert_called_once_with()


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
