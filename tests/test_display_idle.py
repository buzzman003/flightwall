"""The sleep window parks the TV presenter, not its phone or keyboard controls."""
from datetime import datetime, timezone
from unittest.mock import Mock, patch

import pytest

from flightwall import display
from test_call_display import call
from test_display_transitions import gui, key, status_for
from test_sleep_call_display import sleeping_call


def asleep():
    return status_for(sleep_enabled=True, sleep_start="12:00", sleep_end="14:00")


@pytest.mark.parametrize("gl", [False, True])
def test_idle_minute_draws_black_once_and_never_builds_a_deck(monkeypatch, gl):
    ticks = [n / 8 for n in range(481)]
    with patch.object(display, "fresh_household_status") as household, \
            patch.object(display, "build_rotation") as build, \
            patch.object(display, "compose_display_overlays") as compose, \
            patch.object(display.EchoShopping, "add_to_ticker") as ticker:
        result = gui(monkeypatch, [[] for _ in ticks], times=ticks, status=asleep(), slots=None, gl=gl)
    assert len(result.frames) == 1 and result.frames[0].getbbox() is None
    assert result.states == [] and result.rates == [8] * 480
    household.assert_not_called()
    build.assert_not_called()
    compose.assert_not_called()
    ticker.assert_called_once()
    assert ticker.call_args.kwargs == {"permitted": False}


@pytest.mark.parametrize("gl", [False, True])
def test_full_output_clear_forgets_images_without_led_upload(gl):
    screen = display.DisplayScreen.__new__(display.DisplayScreen)
    screen.pygame, screen.screen, screen.gl = Mock(), Mock(), Mock() if gl else None
    screen._last_motion = screen._uploaded = screen._shared_still = object()
    if gl:
        screen._share_texture = 19
    with patch.object(display, "_present_frame") as compose:
        screen.blank()
    compose.assert_not_called()
    assert screen._shared_still is screen._uploaded is screen._last_motion is screen._share_texture is None
    if gl:
        screen.gl.glClearColor.assert_called_once_with(0, 0, 0, 1)
        screen.gl.glClear.assert_called_once_with(screen.gl.GL_COLOR_BUFFER_BIT)
        screen.gl.glDeleteTextures.assert_called_once_with([19])
        screen.gl.glTexImage2D.assert_not_called()
    else:
        screen.screen.fill.assert_called_once_with((0, 0, 0))
    screen.pygame.display.flip.assert_called_once()


def test_controls_show_on_black_and_exposed_windows_repaint(monkeypatch):
    pg = pytest.importorskip("pygame")
    events = [[], [], [pg.event.Event(pg.WINDOWEXPOSED)], [], [key(pg, pg.K_h)],
              [key(pg, pg.K_ESCAPE)], [], [key(pg, pg.K_s)], [key(pg, pg.K_ESCAPE)], [],
              [key(pg, pg.K_w)], []]
    result = gui(monkeypatch, events, status=asleep())
    assert len(result.states) == 2 and not result.settings
    first, exposed, help_screen, after_help, settings, after_settings, awake, _ = result.frames
    for frame in (first, exposed, after_help, after_settings):
        assert frame.getbbox() is None and not frame.info
    for frame in (help_screen, settings):
        assert frame.getbbox() and frame.getpixel((0, 0)) == (0, 0, 0)
    assert awake.getpixel((0, 0)) != (0, 0, 0)


def test_sleep_entry_stops_media_and_clears_transition_cache_until_six(monkeypatch):
    status = status_for(sleep_enabled=True, sleep_start="23:00", sleep_end="06:00")
    before = datetime(2026, 12, 16, 4, 59, 59, tzinfo=timezone.utc)
    with patch.object(display.FamilyVideos, "slot", return_value=None) as movie, \
            patch.object(display.CameraHighlights, "update", return_value=False) as camera, \
            patch.object(display.LocalPhotoDeck, "refresh", return_value=False) as photos, \
            patch.object(display.NotePlayer, "slots", return_value=[]) as notes:
        result = gui(monkeypatch, [[], [], [], [], []], status=status, wall_start=before,
                     times=[0, 1, 10, 7 * 3600, 7 * 3600 + 1])
    assert [frame.getbbox() is not None for frame in result.frames] == [True, False, True]
    assert result.caches[1] == (False, True, True)
    assert len(result.states) == 2
    assert [c.args[1] for c in movie.call_args_list] == [True, False, True]
    assert [c.args[1] for c in photos.call_args_list] == [True, False, True]
    assert [c.kwargs["permitted"] for c in camera.call_args_list] == [True, False, True]
    assert notes.call_count == 3 and notes.call_args_list[1].args[2] is False


def test_call_arriving_during_idle_gets_its_own_clear_on_exit(monkeypatch, call):
    def incoming(status, config, tick, now, *, allowed):
        call.active = allowed and 2 <= tick < 4
        return call.picture if call.active else None

    call.frame = incoming
    result = gui(monkeypatch, [[], [], [], [], [], []], status=sleeping_call(),
                 times=[0, 1, 2, 3, 4, 5])
    before, first, second, after = result.frames
    assert before.getbbox() is None and after.getbbox() is None
    assert not result.states and not result.settings
    for frame in (first, second):
        assert frame.info["quick_share"] is call.picture and "call_badge" in frame.info
        assert "timer_tiles" not in frame.info
