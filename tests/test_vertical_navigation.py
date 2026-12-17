"""The TV arrows navigate the same rows of eligible cards that viewers see."""
import pytest

from flightwall import display
from flightwall.rotation_tiles import deck_columns
from test_display_transitions import NOW, gui, key


def cards(count):
    return [{"key": f"card-{i}", "view": "home", "duration_seconds": 15} for i in range(count)]


def test_rows_wrap_with_a_reversible_short_last_row_and_reset_on_horizontal_steps():
    width = deck_columns(50)
    slots = cards(2 * width + 2)
    cursor = display.RotationCursor(slots, 0)
    cursor.select(slots, 5, 0)
    for tick, (direction, expected) in enumerate([
        (1, width + 5), (1, len(slots) - 1), (-1, width + 5),
        (-1, 5), (-1, len(slots) - 1), (1, 5),
    ], 1):
        cursor.jump_row(slots, direction, tick)
        assert cursor.index == expected
        assert cursor.key == slots[expected]["key"]
        assert cursor.remaining(slots[expected], tick) == 1
    cursor.retreat(slots, 8)
    cursor.jump_row(slots, 1, 9)
    assert cursor.index == width + 4


def test_single_row_advances_and_wraps_and_empty_and_singleton_are_no_ops():
    for count in (0, 1, 3):
        slots = cards(count)
        cursor = display.RotationCursor(slots, 0)
        cursor.jump_row(slots, -1, 1)
        assert cursor.index == max(count - 1, 0)
        cursor.jump_row(slots, 1, 2)
        assert cursor.index == 0
        assert cursor.started_at == (2 if count > 1 else 0)


def test_vertical_jump_matches_manual_only_visibility_and_pause():
    width = deck_columns(50)
    slots = cards(width + 3)
    slots[width]["manual_only"] = True
    cursor = display.RotationCursor(slots, 0)
    cursor.jump_row(slots, 1, 1)
    assert cursor.index == width + 1
    assert cursor.visible_deck(slots)[width] == slots[width + 1]
    cursor.jump_row(slots, -1, 2)
    cursor.tick(slots, 3, automatic=False)
    cursor.jump_row(slots, 1, 4)
    assert cursor.index == width
    assert cursor.visible_deck(slots) == slots
    assert cursor.tick(slots, 60, automatic=False) == slots[width]
    assert cursor.remaining(slots[width], 60) == 1


def test_keyboard_and_dpad_keep_settings_and_help_in_control(monkeypatch):
    pygame = pytest.importorskip("pygame")
    width = deck_columns(50)
    def hat(y):
        return pygame.event.Event(pygame.JOYHATMOTION, value=(0, y))
    result = gui(monkeypatch, [
        [], [key(pygame, pygame.K_DOWN)], [hat(1)], [hat(-1)], [key(pygame, pygame.K_UP)],
        [key(pygame, pygame.K_s)], [key(pygame, pygame.K_DOWN)], [hat(1)], [key(pygame, pygame.K_s)],
        [key(pygame, pygame.K_h)], [key(pygame, pygame.K_DOWN)], [hat(-1)], [key(pygame, pygame.K_h)],
    ], slots=cards(2 * width + 1))
    assert [state["deck_index"] for state in result.states] == [0, width, 0, width, 0] + [0] * 8


def test_camera_consumes_vertical_keys_and_dpad_for_clips(monkeypatch):
    pygame = pytest.importorskip("pygame")
    width = deck_columns(50)
    def update(self, *args, **kwargs):
        self.sample = NOW, [(NOW, "Test", name) for name in ("one", "two", "three")]
        return True
    monkeypatch.setattr(display.CameraHighlights, "update", update)
    monkeypatch.setattr(display.CameraHighlights, "thumbnail_frame", lambda *args, **kwargs: None)
    result = gui(monkeypatch, [
        [], [key(pygame, pygame.K_DOWN)], [key(pygame, pygame.K_DOWN)],
        [pygame.event.Event(pygame.JOYHATMOTION, value=(0, -1))],
        [key(pygame, pygame.K_UP)], [key(pygame, pygame.K_RIGHT)],
    ], slots=cards(width))
    assert [state["deck_index"] for state in result.states] == [0, width, width, width, width, 0]
    assert [state["camera_highlights"]["selected"] for state in result.states[1:-1]] == [0, 1, 2, 1]
