"""Check the actual TV compositor, including the separate 3D footer."""
from datetime import datetime, timezone

import pytest
from PIL import Image, ImageChops, ImageDraw

from flightwall import display, render, rotation_icons, tv_options


GROUPS = tuple(group for group, *_ in tv_options._LEGEND)
NOW = datetime(2026, 12, 16, tzinfo=timezone.utc)


def board(phase=0, count=26, selected=25):
    frame = Image.new("RGB", render.BASE_SIZE, render.BG)
    state = dict(deck_count=count, deck_index=selected, deck_groups=(GROUPS * 3)[:count],
                 deck_phase=phase, card_remaining=.7,
                 shopping_list={"items": [{"name": "Tomatoes"}]}, shopping_ticker_offset=5)
    render._deck_progress(ImageDraw.Draw(frame), state, frame)
    return render.compose_display_overlays(frame, state, NOW, presentation=True)


@pytest.mark.parametrize("size", [(1280, 720), (1920, 1080), (1135, 641)])
def test_just_icons_escape_led_and_they_match_on_flight_scene_and_regular_board(size):
    frame = board()
    width, height = size
    config = dict(dot_gap=.42, brightness=1)
    tv = display._present_frame(frame, config, size)
    without = frame.copy()
    without.info.pop("rotation_strip")
    baseline = display._present_frame(without, config, size)
    area = (int(357*width/512), int(234*height/256), round(497*width/512), round(254*height/256))
    assert ImageChops.difference(tv, baseline).getbbox() == area
    flat = display._present_frame(frame, config | {"led_effect": False}, size)
    assert flat.crop(area).tobytes() == tv.crop(area).tobytes()
    # The shopping ticker and the ring still have their LED gap.
    assert ImageChops.difference(flat, tv).crop((0, area[1], area[0], height)).getbbox()
    cut = round(height*231/256)
    footer = display._scene_footer(frame, config, size, cut)
    assert tv.crop((0, cut, width, height)).tobytes() == footer.tobytes()
    dim = display._present_frame(frame, config | {"brightness": .5}, size)
    assert dim.crop(area).tobytes() == tv.crop(area).point(lambda v: int(v*.5)).tobytes()


def test_all_ten_sprites_loop_and_static_mode_freezes_stagger():
    rotation_icons._sprite.cache_clear()
    still = set()
    for group in GROUPS:
        frames = [rotation_icons._sprite(group, 37, False, phase).tobytes() for phase in range(24)]
        assert len(set(frames)) >= 5
        still.add(frames[0])
    assert len(still) == 10
    assert rotation_icons._sprite.cache_info().currsize == 240
    for phase in (None, 2, 26):
        image = board(phase, count=11, selected=1)
        output = display._present_frame(image, {"brightness": 1}, (2048, 1024))
        left = (497 - 11*10)*4
        def home(x):
            return output.crop((x, 956, x + 40, 996)).tobytes()
        assert (home(left) == home(left + 400)) == (phase is None)
        if phase == 2:
            initial = output
        elif phase == 26:
            assert initial.tobytes() == output.tobytes()


def test_legend_is_drawn_at_tv_resolution_and_shares_never_get_icons():
    frame = board()
    tv_options.draw_options(ImageDraw.Draw(frame), {}, len(tv_options.GROUPS)-1, 0, frame=frame)
    output = display._present_frame(frame, {"brightness": 1}, (2048, 1024))
    for group, x, y, size in frame.info["rotation_legend"]:
        tile = output.crop((x*4, y*4, (x+size)*4, (y+size)*4))
        assert len(tile.getcolors(10000)) > 50, group
    frame.info["quick_share"] = Image.new("RGB", (512, 256), "blue")
    shared = display._present_frame(frame, {"brightness": 1}, (1024, 512))
    assert shared.getcolors() == [(1024*512, (0, 0, 255))]


def test_unrecognized_category_never_reaches_art_cache():
    frame = Image.new("RGB", render.BASE_SIZE)
    render._deck_progress(ImageDraw.Draw(frame), dict(deck_count=2, deck_index=1,
                          deck_groups=({}, "private label"), deck_phase={}), frame)
    assert frame.info["rotation_strip"][3:] == (("other", "other"), 1, None)
