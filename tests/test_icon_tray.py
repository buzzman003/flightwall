"""Overflow folds the inactive runs, never the cards in the rotation."""
from datetime import datetime, timezone

import pytest
from PIL import Image, ImageChops, ImageDraw

from flightwall import display, render
from flightwall.rotation_tiles import deck_groups, icon_tray


NOW = datetime(2026, 12, 16, 18, tzinfo=timezone.utc)
TOPICS = (("home",) + ("flight",)*6 + ("nearby",) + ("weather",)*3 + ("host",)*5 +
          ("news",)*5 + ("family",)*6 + ("note", "album", "album", "camera"))
VIEWS = dict(home="home", flight="trip_map", nearby="nearby", weather="weather", host="guest_ops",
             news="home_headlines", family="personal", note="family_note",
             album="couple_photos", camera="camera_highlights")


def slots(groups=TOPICS):
    return [dict(view=VIEWS[group], key=str(i), duration_seconds=10) for i, group in enumerate(groups)]


def frame(groups, index, image=None):
    state = dict(deck_count=len(groups), deck_index=index, deck_groups=groups,
                 card_remaining=.6, shopping_list={"items": [{"name": "Milk"}]})
    image = image or Image.new("RGB", (512, 256), render.BG)
    render._deck_progress(ImageDraw.Draw(image), state, image)
    return render.compose_display_overlays(image, state, NOW, presentation=True)


def test_threshold_and_separate_runs_and_refresh_without_cached_counts():
    image = frame(TOPICS[:28], 0)
    assert image.info["rotation_strip"][3] == TOPICS[:28]
    assert "rotation_counts" not in image.info
    groups = TOPICS[:27] + ("flight", "flight")
    image = frame(groups, 0, image)
    assert image.info["rotation_strip"][3] == ("home", "flight", "nearby", "weather", "host",
                                                "news", "family", "flight")
    assert image.info["rotation_counts"] == (1, 6, 1, 3, 5, 5, 6, 2)
    image = frame(TOPICS[:27], 2, image)
    assert "rotation_counts" not in image.info
    assert image.info["rotation_strip"][3] == TOPICS[:27]


def test_badges_expand_and_fold_without_moving_the_countdown_or_resizing_the_shopping_list():
    images = [frame(TOPICS, i) for i in range(len(TOPICS))]
    assert {img.info["shopping_scroll"][0] for img in images} == {497 - 80 - 27 - 2}
    for i, image in enumerate(images):
        x, _, width, icons, selected, _ = image.info["rotation_strip"]
        counts = image.info["rotation_counts"]
        assert (x, width) == (417, 8)
        assert counts[selected] == 1 and sum(counts[:selected]) == i
        assert tuple(g for g, size in zip(icons, counts) for _ in range(size)) == TOPICS
        assert icons.count("flight") == (6 if TOPICS[i] == "flight" else 1)
        assert icons.count("weather") == (3 if TOPICS[i] == "weather" else 1)
        assert render.CYAN in set(image.crop((396, 237, 411, 252)).getdata())


@pytest.mark.parametrize("groups", [TOPICS, ("flight",)*255 + ("camera",),
                                    ("news", "family")*128, ("news",)*35 + ("family", "home")*25])
def test_selected_card_always_visible_and_all_slots_are_accounted_for(groups):
    previous = 0
    for index in range(len(groups)):
        tray = icon_tray(len(groups), index, groups)
        assert sum(tray.counts) == len(groups)
        assert tray.starts[tray.selected] == index
        assert tray.counts[tray.selected] == 1
        previous = tray.top_row(previous)
        assert 0 <= tray.selected - previous*tray.columns < 2*tray.columns <= 28
        assert tuple(range(len(groups))) == tuple(
            j for i, n in zip(tray.starts, tray.counts) for j in range(i, i+n))


def test_jump_uses_the_visible_badges_and_horizontal_steps_still_visit_every_card():
    cards = slots()
    cursor = display.RotationCursor(cards, 0)
    # Home has an album badge below it. Open the first photo.
    cursor.jump_row(cards, 1, 1)
    assert cursor.index == 28
    cursor.jump_row(cards, -1, 2)
    assert cursor.index == 0
    # Once the six flight icons open, the weather badge is below Home.
    cursor.select(cards, 1, 3)
    cursor.jump_row(cards, 1, 4)
    assert cursor.index == 11  # Hosting under the first jet, just after weather.
    cursor.select(cards, 0, 5)
    for i in range(len(cards)):
        assert cursor.index == i
        cursor.advance(cards, 6+i)
    assert cursor.index == 0
    for i in reversed(range(len(cards))):
        cursor.retreat(cards, 80-i)
        assert cursor.index == i


def test_single_row_previous_enters_the_last_card_and_manual_only_never_inflates_a_badge():
    cards = slots(("flight",)*10 + ("weather",)*10 + ("news",)*10)
    cards[14]["manual_only"] = True
    cursor = display.RotationCursor(cards, 0)
    visible = cursor.visible_deck(cards)
    tray = icon_tray(len(visible), 0, deck_groups(visible))
    assert tray.counts[-2:] == (9, 10)
    cursor.jump_row(cards, -1, 1)
    assert cursor.index == 29
    cursor.jump_row(cards, 1, 2)
    assert cursor.index == 0


@pytest.mark.parametrize("size", [(1280, 720), (1920, 1080), (3840, 2160)])
def test_badges_are_inside_their_cells_and_3d_footer_matches(size):
    image = frame(TOPICS, 0)
    config = {"brightness": 1}
    width, height = size
    tv = display._present_frame(image, config, size)
    cut = round(231*height/256)
    assert display._scene_footer(image, config, size, cut).tobytes() == tv.crop((0, cut, width, height)).tobytes()
    cells = image.info.pop("rotation_counts")
    plain = display._present_frame(image, config, size)
    changes = ImageChops.difference(tv, plain)
    for i, n in enumerate(cells):
        row, col = divmod(i, 8)
        x, y = 417+col*10, 234+row*10
        rect = (int(x*width/512), int(y*height/256), int((x+10)*width/512), int((y+10)*height/256))
        assert bool(changes.crop(rect).getbbox()) == (n > 1)
    assert changes.crop((0, 0, int(417*width/512), height)).getbbox() is None
