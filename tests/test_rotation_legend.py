"""The TV legend explains all topics without reading household data or changing settings."""
from itertools import combinations
from unittest.mock import patch

from PIL import Image, ImageDraw
import pytest

from flightwall import render
from flightwall.tv_options import GROUPS, draw_options
from test_display_transitions import gui, key


def test_legend_reserves_space_for_ten_full_resolution_icons_and_all_labels():
    frame = Image.new('RGB', render.BASE_SIZE)
    draw = ImageDraw.Draw(frame)
    legend = len(GROUPS) - 1
    assert GROUPS[legend] == ('ICON LEGEND', ())
    with patch.object(render, '_text', wraps=render._text) as text:
        draw_options(draw, {}, legend, 0, frame=frame)
    icons = frame.info['rotation_legend']
    assert len(icons) == 10
    assert {topic for topic, *_ in icons} == {
        'home', 'flight', 'nearby', 'weather', 'news', 'family', 'album', 'note', 'camera', 'host'}
    boxes = [(x, y, x + size, y + size) for _, x, y, size in icons]
    for call in text.call_args_list:
        _, (x, y), value, *_ = call.args
        width = render._width(value, tracking=call.kwargs.get('tracking', 0))
        if call.kwargs.get('align') == 'right':
            x -= width
        boxes.append((x, y, x + width, y + 7))
    assert all(36 < x < right < 476 and 24 < y < bottom < 233 for x, y, right, bottom in boxes)
    for (x, y, right, bottom), (x2, y2, right2, bottom2) in combinations(boxes, 2):
        assert right <= x2 or right2 <= x or bottom <= y2 or bottom2 <= y
    draw_options(draw, {}, 0, 0, frame=frame)
    assert 'rotation_legend' not in frame.info


def test_keyboard_and_gamepad_reach_read_only_legend_and_return_to_display(monkeypatch):
    pygame = pytest.importorskip('pygame')
    shift_tab = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_TAB, mod=pygame.KMOD_SHIFT)
    arrows = [key(pygame, k) for k in (
        pygame.K_UP, pygame.K_DOWN, pygame.K_LEFT, pygame.K_RIGHT, pygame.K_RETURN)]
    result = gui(monkeypatch, [
        [key(pygame, pygame.K_s), shift_tab],
        arrows,
        [key(pygame, pygame.K_TAB)],
        [pygame.event.Event(pygame.JOYBUTTONDOWN, button=4)],
        [pygame.event.Event(pygame.JOYHATMOTION, value=(1, -1))],
        [pygame.event.Event(pygame.JOYBUTTONDOWN, button=1)],
    ])
    assert result.settings == []
    assert all(state['deck_index'] == 0 for state in result.states)
    assert ['rotation_legend' in frame.info for frame in result.frames] == [
        True, True, False, True, True, False]
