"""Synthetic positions through the real TV rotation and presentation paths."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from PIL import Image

from flightwall import display, render
from flightwall.config import DEFAULTS, validate
from flightwall.flight_alerts import normalize_operating_status
from flightwall.household_policy import build_rotation
from flightwall.tv_options import GROUPS


NOW = datetime(2027, 7, 3, 22, tzinfo=timezone.utc)
CONFIG = DEFAULTS | {"demo": False, "airline": "DL", "flightaware_enabled": True, "brightness": .6}


def airborne():
    flight = {"id": "opaque", "origin": "ATL", "destination": "VPS", "number": "123",
              "start": "2027-07-03T21:00:00Z", "end": "2027-07-03T22:30:00Z"}
    provider = normalize_operating_status(
        {"fa_flight_id": "provider", "actual_off": "2027-07-03T21:15:00Z"}, flight, NOW)
    live = {"observed_at": (NOW - timedelta(minutes=1)).isoformat(), "source": "FlightAware",
            "flight_id": flight["id"], "provider_flight_id": "provider",
            "latitude": 31.8, "longitude": -85., "altitude_units": "feet",
            "altitude": 31000, "groundspeed": 400, "heading": 192}
    return {"snapshot": {"flights": [flight], "demo": False, "last_sync": NOW.isoformat()},
            "config": dict(CONFIG), "operating_flight": flight, "operating_status": provider,
            "operating_live": live, "backend_available": True}


def tv_state():
    return display.entry_render_state(airborne(), CONFIG, {"view": "flight_scene"}, NOW) | {
        "defer_display_overlays": True, "scene_elapsed": 3.5, "rotation_hold_seconds": 12,
        "deck_count": 15, "deck_index": 5, "card_remaining": .62, "shopping_ticker_offset": 12.28,
        "timers": [{"label": "TEA", "ends_at": (NOW + timedelta(seconds=60)).isoformat()}],
        "shopping_list": {"items": [{"name": "Milk"}, {"name": "Bread"}]}}


def test_buzz_scene_follows_status_with_independent_controls_even_in_featured_album():
    status = airborne()
    config = CONFIG | {"flight_focus_only": True, "card_seconds": validate("card_seconds", {"flight_scene": 30})}
    assert "flight_scene_visible" in dict(GROUPS)["CARDS"]
    assert "timing:flight_scene" in dict(GROUPS)["TIMING"]
    deck = build_rotation(status, config, NOW)
    views = [slot["view"] for slot in deck]
    assert deck[views.index("buzz_board") + 1] == {
        "key": "flight_scene", "view": "flight_scene", "duration_seconds": 30}
    photo = {"view": display.COUPLE_PHOTOS, "key": "album", "duration_seconds": 15}
    focus = {"mode": "more", "until": (NOW + timedelta(hours=1)).isoformat()}
    focused = display._featured_photos([*deck, photo], focus, NOW)
    views = [slot["view"] for slot in focused]
    assert views[views.index("buzz_board") + 1] == "flight_scene"
    hidden = build_rotation(status, config | {"flight_scene_visible": False}, NOW)
    assert [slot for slot in deck if slot["view"] != "flight_scene"] == hidden
    for change in ({"operating_live": None}, {"backend_available": False}):
        assert not any(s["view"] == "flight_scene" for s in build_rotation(status | change, config, NOW))
    cursor = display.RotationCursor(deck, 0)
    cursor.select(deck, next(i for i, slot in enumerate(deck) if slot["view"] == "flight_scene"), 0)
    expired = build_rotation(status, config, NOW + timedelta(seconds=241))
    assert cursor.tick(expired, 241, automatic=False)["view"] != "flight_scene"


def test_scene_revalidates_at_paint_and_does_not_enter_led_transition_cache():
    state = tv_state()
    with patch.object(render, "_text", wraps=render._text) as text:
        frame = render.render_frame(state, CONFIG)
    labels = [call.args[2] for call in text.call_args_list]
    assert all(name in labels for name in ("DL123", "31,000 FT", "400 KT", "192 DEG"))
    scene, elapsed = frame.info["flight_scene"]
    assert elapsed == 3.5 and scene["hold_seconds"] == 12 and scene["paused"] is False
    assert "opaque" not in repr(scene) and "provider" not in repr(scene)
    assert "flight_scene" not in display.ANIMATED_VIEWS
    assert "flight_scene" not in render.render_frame(state | {"defer_display_overlays": False}, CONFIG).info
    for changed, flags in (({"backend_available": False}, {}), ({}, {"guest_mode": True}),
                           ({"now": (NOW + timedelta(seconds=241)).isoformat()}, {}),
                           ({}, {"flight_scene_visible": False}), ({}, {"flight_cards_visible": False})):
        assert "flight_scene" not in render.render_frame(state | changed, CONFIG | flags).info


@pytest.mark.parametrize("size,paged", [((1280, 720), True), ((1920, 1080), False),
                                        ((1120, 701), False), ((3840, 2160), True)])
def test_scene_and_led_board_have_identical_timers_footer_ticker_and_brightness(size, paged):
    state = tv_state() | {"shopping_ticker_paged": paged}
    frame = render.compose_display_overlays(render.render_frame(state, CONFIG), state, NOW, presentation=True)
    frame.info["echo_alert"] = display._echo_alert_tile(("event", "Alarm", "WAKE", 1, NOW), 34, timezone.utc)
    w, h = size
    split = round(231 * h / 256)
    screen = display.DisplayScreen.__new__(display.DisplayScreen)
    screen.gl, screen.scene_unavailable, screen.flight_renderer = Mock(), False, Mock()
    canvas = Image.new("RGB", size, "red")

    def blit(img, left, bottom):
        canvas.paste(img, (left - 16, h - (bottom - 9) - img.height))

    screen._blit_gl = blit
    assert screen._draw_scene(frame, CONFIG, (16, 9, w, h))
    expected_scene = frame.info["flight_scene"][0] | {
        "top_reserved_fraction": (34 + frame.info["echo_alert"][1].height) / 231}
    screen.flight_renderer.draw.assert_called_once_with(
        screen.gl, expected_scene, (16, 9 + h - split, w, split), 3.5, .6)
    expected = display._present_frame(frame, CONFIG, size)
    boxes = [(0, split, w, h)]
    for tile in [*frame.info["timer_tiles"], frame.info["echo_alert"]]:
        _, (x, y, width, height) = display._project_layer(frame, (0, 0, w, h), tile)
        boxes.append((x, y, x + width, y + height))
    for box in boxes:
        assert canvas.crop(box).tobytes() == expected.crop(box).tobytes()
    assert canvas.getpixel((w // 2, h // 2)) == (255, 0, 0)


def test_scene_reserves_a_stable_hud_margin_during_timer_reveal_then_releases_it():
    state = tv_state()
    original = render.render_frame(state, CONFIG)
    screen = display.DisplayScreen.__new__(display.DisplayScreen)
    screen.gl, screen.scene_unavailable, screen.flight_renderer = Mock(), False, Mock()
    screen._blit_gl = Mock()
    for progress, margin in ((.25, 32), (1., 32), (0., 0)):
        frame = render.compose_display_overlays(original, state, NOW, progress, presentation=True)
        assert screen._draw_scene(frame, CONFIG, (0, 0, 1280, 720))
        scene = screen.flight_renderer.draw.call_args.args[1]
        assert scene["top_reserved_fraction"] == margin / 231
    assert "top_reserved_fraction" not in original.info["flight_scene"][0]


def test_failed_scene_draw_reverts_to_current_led_frame_and_does_not_retry():
    state = tv_state()
    frame = render.render_frame(state, CONFIG)
    screen = display.DisplayScreen.__new__(display.DisplayScreen)
    screen.gl, screen.scene_unavailable, screen.flight_renderer = Mock(), False, Mock()
    screen.pygame, screen._blit_gl = Mock(), Mock()
    screen.screen = SimpleNamespace(get_size=lambda: (1024, 512))
    screen.flight_renderer.draw.side_effect = RuntimeError("Driver does not support effect")
    screen.draw(frame, CONFIG)
    screen.draw(frame, CONFIG)
    assert screen.scene_unavailable and screen.flight_renderer.draw.call_count == 1
    assert screen._blit_gl.call_count == screen.pygame.display.flip.call_count == 2
    fallback = display._present_frame(frame, CONFIG, screen.screen.get_size())
    assert screen._blit_gl.call_args.args[0].tobytes() == fallback.tobytes()


@pytest.mark.parametrize("motion", [True, False])
def test_scene_clock_survives_hold_but_never_covers_settings_or_guest_mode(monkeypatch, motion):
    pygame = pytest.importorskip("pygame")
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    status = airborne()
    status["config"]["motion_effects"] = motion
    conn = Mock(data_dir=None)
    conn.status.return_value = status
    frames = []
    screen = SimpleNamespace(gl=True, draw=lambda frame, _: frames.append(frame.info.get("flight_scene")))
    t = [0.]
    keys = iter([pygame.K_p, None, pygame.K_s, pygame.K_s, pygame.K_g])

    def events():
        key = next(keys)
        t[0] += .25
        return [pygame.event.Event(pygame.KEYDOWN, key=key)] if key else []

    deck = [{"view": "flight_scene", "key": "flight_scene", "duration_seconds": 15}]
    with patch.object(display, "datetime") as clock, patch.object(display, "DisplayScreen", return_value=screen), \
            patch.object(display.time, "monotonic", side_effect=lambda: t[0]), \
            patch.object(display, "build_rotation", return_value=deck), \
            patch.object(pygame.event, "get", side_effect=events), patch.object(pygame.time, "Clock"):
        clock.now.return_value = NOW
        display.run_gui(conn, windowed=True, max_frames=5)
    assert frames[0][0]["hold_seconds"] == 45 and frames[0][1] == 0
    assert frames[1][1] == (.25 if motion else 0.)
    assert frames[2] is None and frames[3][1] == 0 and frames[4] is None


def test_space_pauses_rotation_but_keeps_the_scene_live_through_touchdown(monkeypatch):
    from test_arrival_display import NOW as start, sample

    pygame = pytest.importorskip("pygame")
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    times = iter([0., .5, 2.5, 22., 29., 32.])
    tick = 0.
    frames = []
    screen = SimpleNamespace(gl=True, draw=lambda frame, _: frames.append(frame.info.get("flight_scene")))
    conn = Mock(data_dir=None)
    conn.status.side_effect = [sample(), sample(altitude=850), sample(altitude=490),
                               sample(landed=True) | {"operating_live": None}, OSError("offline")]

    def events():
        nonlocal tick
        tick = next(times)
        return [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_SPACE)] if tick == .5 else []

    with patch.object(display, "datetime") as clock, patch.object(display, "DisplayScreen", return_value=screen), \
            patch.object(display.time, "monotonic", side_effect=lambda: tick), \
            patch.object(pygame.event, "get", side_effect=events), patch.object(pygame.time, "Clock"):
        clock.now.side_effect = lambda *_: start + timedelta(seconds=tick)
        display.run_gui(conn, windowed=True, max_frames=6)

    assert conn.status.call_count == 5  # No extra poll when Space is pressed.
    assert not frames[0][0]["paused"]
    assert [elapsed for _, elapsed in frames[1:5]] == [.5, 2.5, 22., 29.]
    assert all(scene["paused"] for scene, _ in frames[1:5])
    assert [scene["altitude_feet"] for scene, _ in frames[1:4]] == [1200, 850, 490]
    assert frames[4][0]["phase"] == "rollout"
    assert frames[5] is None
