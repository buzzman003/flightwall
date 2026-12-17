"""Read-only replay menu and clock tests. No provider, TV or actual recording."""
from datetime import datetime, timedelta, timezone
from itertools import combinations
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw
import pytest

from flightwall import render
from flightwall.past_flights import PastFlights
from flightwall.tv_options import GROUPS, PAST_GROUP, draw_options

pygame = pytest.importorskip("pygame")
NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)
CONFIG = dict(demo=False, guest_mode=False)


def recording(key, seconds=1800):
    return SimpleNamespace(key=key, label=f"DL{key} ATL → VPS / DEC 14", duration=seconds,
                           start=NOW-timedelta(seconds=seconds), end=NOW,
                           scene_at=lambda elapsed: {"history_replay": True, "phase": "airborne"})


@pytest.fixture
def past():
    player = PastFlights(None)
    player._history = Mock()
    player._history.flights.return_value = [recording("10"), recording("11", 600), recording("12")]
    return player


def key(player, code, tick=0):
    return player.handle(pygame.event.Event(pygame.KEYDOWN, key=code), CONFIG, NOW, tick)


def test_select_and_keep_stable_flight_when_new_leg_arrives(past):
    assert key(past, pygame.K_DOWN)
    assert len(past.flights) == 2 and past.selected == 1
    assert key(past, pygame.K_UP)
    past._history.flights.return_value.insert(0, recording("9"))
    past.refresh(CONFIG, NOW, 5)
    assert past.selected == 1
    assert key(past, pygame.K_RETURN, 6)
    assert past._history.flights.call_count == 2
    scene = past.scene(CONFIG, NOW, 7)
    assert scene["history_label"].startswith("DL10 ")
    assert scene["history_speed"] == 8 and scene["history_elapsed"] == 8
    assert scene["history_replay"] and not scene["history_paused"]
    assert key(past, pygame.K_ESCAPE, 8) and not past.active
    assert not key(past, pygame.K_ESCAPE, 9)
    assert not key(past, pygame.K_TAB, 9)


def test_pause_hold_speed_seek_and_finish(past):
    key(past, pygame.K_RETURN)
    assert past.seek_serial == 1
    key(past, pygame.K_SPACE, 1)
    assert past.scene(CONFIG, NOW, 10)["history_elapsed"] == 8
    key(past, pygame.K_UP, 11)
    assert past.speed == 16 and past.paused
    key(past, pygame.K_RIGHT, 12)
    assert past.elapsed == 68 and past.seek_serial == 2
    key(past, pygame.K_LEFT, 13)
    assert past.elapsed == 8 and past.seek_serial == 3
    key(past, pygame.K_SPACE, 14)
    past.hold(20)
    assert past.scene(CONFIG, NOW, 21)["history_elapsed"] == 24
    key(past, pygame.K_HOME, 22)
    assert past.elapsed == 0 and past.seek_serial == 4
    for _ in range(10):
        key(past, pygame.K_UP, 22)
    assert past.speed == 128
    assert past.scene(CONFIG, NOW, 37)["history_elapsed"] == 1800
    past.hold(45)
    assert past.scene(CONFIG, NOW, 45)["history_elapsed"] == 1800
    assert past.scene(CONFIG, NOW, 46) is None and not past.active
    assert key(past, pygame.K_RETURN, 47) and past.speed == 8 and past.seek_serial == 5


def test_gamepad_can_select_pause_resume_seek_and_exit(past):
    def button(n):
        return past.handle(pygame.event.Event(pygame.JOYBUTTONDOWN, button=n), CONFIG, NOW, 2)

    def hat(x, y):
        return past.handle(pygame.event.Event(pygame.JOYHATMOTION, value=(x, y)), CONFIG, NOW, 2)

    assert not button(4) and not button(5)
    assert hat(0, -1) and button(0) and past.active and past.speed == 1
    assert button(0) and past.paused
    assert hat(0, 1) and past.speed == 2
    assert hat(1, 0) and past.elapsed == 60
    assert button(0) and not past.paused
    assert button(1) and not past.active and not button(1)


def page(past, config=CONFIG):
    frame = Image.new("RGB", render.BASE_SIZE)
    frame.info["rotation_legend"] = (1,)
    with patch.object(render, "_text", wraps=render._text) as text:
        draw_options(ImageDraw.Draw(frame), config, PAST_GROUP, 0, frame=frame, past=past)
    assert "rotation_legend" not in frame.info
    boxes = []
    for call in text.call_args_list:
        _, (x, y), value, _, *rest = call.args
        scale = rest[0] if rest else 1
        width = min(render._width(value, scale, call.kwargs.get("tracking", 0)),
                    call.kwargs.get("max_width", 500))
        x -= {"center": width//2, "right": width}.get(call.kwargs.get("align"), 0)
        boxes.append((x, y, x+width, y+7*scale))
    assert all(36 < x < r < 476 and 24 < y < b < 234 for x, y, r, b in boxes)
    for (x, y, r, b), (x2, y2, r2, b2) in combinations(boxes, 2):
        assert r <= x2 or r2 <= x or b <= y2 or b2 <= y
    return " ".join(call.args[2] for call in text.call_args_list)


def test_page_handles_empty_error_and_both_flights(past):
    assert GROUPS[-1] == ("ICON LEGEND", ())
    assert "NO RECORDINGS" in page(past)
    past._history.flights.side_effect = OSError()
    past.refresh(CONFIG, NOW, 0)
    assert "CANNOT READ" in page(past)
    past._history.flights.side_effect = None
    past.refresh(CONFIG, NOW, 6)
    text = page(past)
    assert "DL10 " in text and "DL11 " in text and "DL12 " not in text
    assert "8X" in text and "1X" in text


@pytest.mark.parametrize("override", [dict(guest_mode=True), dict(demo=True), dict(buzz_board_visible=False),
                                     dict(flight_scene_visible=False), dict(flight_cards_visible=False)])
def test_cached_list_and_paused_scene_are_hidden_immediately(past, override):
    assert key(past, pygame.K_RETURN)
    key(past, pygame.K_SPACE, 1)
    assert past.paused
    hidden = CONFIG | override
    assert "DL10" not in page(past, hidden)
    assert past.scene(hidden, NOW, 2) is None and not past.active and not past.flights
    past.refresh(hidden, NOW, 40)
    past._history.flights.assert_called_once()


def test_paused_replay_and_cached_list_expire_at_same_cutoff(past):
    from flightwall.flight_history import RETENTION

    assert key(past, pygame.K_RETURN)
    key(past, pygame.K_SPACE, 1)
    boundary = past.flights[0].start + RETENTION
    assert past.scene(CONFIG, boundary, 2)["history_paused"]
    after = boundary + timedelta(milliseconds=1)
    past.hold(3)
    assert past.scene(CONFIG, after, 3) is None and not past.active and not past.flights
    past.refresh(CONFIG, after, 3)
    assert len(past.flights) == 1 and past.flights[0].key == "11"
    past.refresh(CONFIG, NOW+RETENTION, 4)
    assert not past.flights
