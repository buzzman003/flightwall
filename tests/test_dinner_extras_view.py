"""The second dinner page follows the daily four and shares their expiry."""
from datetime import timedelta

import pytest

from flightwall import display, render
from flightwall.config import DEFAULTS
from flightwall.household_policy import build_rotation
from test_dinner_options_view import NOW, fixture, frame, picture
from test_display_transitions import gui, key


def menu():
    status, config = fixture()
    config["card_seconds"] = '{"dinner_options":21}'
    status["dinner_options"]["extras"] = [
        {"number": 6, "title": "Roast turkey soup", "sides": "Dinner rolls", "minutes": 25},
        {"number": 5, "title": "Berry pie", "minutes": 40, "dessert": True},
    ]
    return status, config


def second(status, config):
    deck = build_rotation(status, config, NOW)
    entry = next(row for row in deck if row["key"] == "dinner_options:extras")
    return display.entry_render_state(status, config, entry, NOW)


def test_gui_rotates_both_pages_and_manual_step_back_returns_to_daily_four(monkeypatch):
    pygame = pytest.importorskip("pygame")
    status, config = menu()
    status["config"] = config = DEFAULTS | config
    deck = build_rotation(status, config, NOW)
    first = next(i for i, row in enumerate(deck) if row["key"] == "dinner_options")
    events = [[key(pygame, pygame.K_RIGHT) for _ in range(first)], [], [], [key(pygame, pygame.K_LEFT)]]
    result = gui(monkeypatch, events, times=[0, 20.9, 21, 21.1], status=status, slots=None, wall_start=NOW)
    assert [(s["view"], s["dinner_page"]) for s in result.states] == [
        ("dinner_options", 0), ("dinner_options", 0), ("dinner_options", 1), ("dinner_options", 0)]
    assert not result.settings


def test_photo_boost_never_separates_the_two_dinner_cards():
    status, config = menu()
    pages = [e for e in build_rotation(status, config, NOW) if e["view"] == "dinner_options"]
    deck = [{"view": name, "key": name} for name in ("home", "weather", display.COUPLE_PHOTOS)] + pages
    focus = {"mode": "more", "until": (NOW + timedelta(minutes=10)).isoformat()}
    boosted = display._featured_photos(deck, focus, NOW)
    assert len(boosted) == len(deck) + 1 and boosted[-2:] == pages


def test_order_timing_and_numbered_choices_are_consistent_without_photos():
    status, config = menu()
    status["dinner_options"]["options"][3]["dessert"] = True
    deck = build_rotation(status, config, NOW)
    first = next(i for i, row in enumerate(deck) if row["key"] == "dinner_options")
    pages = deck[first:first + 2]
    assert [row["key"] for row in pages] == ["dinner_options", "dinner_options:extras"]
    assert [row["duration_seconds"] for row in pages] == [21, 21]
    _, main = frame(display.entry_render_state(status, config, pages[0], NOW), config)
    assert {"1", "2", "3", "4", "DESSERT"} <= set(main)
    assert "BERRY PIE" not in main and "ROAST TURKEY SOUP" not in main
    state = second(status, config)
    image, labels = frame(state, config)
    assert {"WHAT'S FOR DINNER?", "5", "FAMILY FAVORITE", "DESSERT", "BERRY PIE", "40 MIN",
            "6", "LEFTOVER IDEA", "ROAST TURKEY SOUP", "DINNER ROLLS", "25 MIN"} <= set(labels)
    assert labels.index("5") < labels.index("BERRY PIE") < labels.index("6") < labels.index("ROAST TURKEY SOUP")
    assert not any("FICTIONAL MEAL" in line for line in labels)
    assert image.size == (512, 256)
    for number, (x, y, w, h), _ in render._dinner_tiles(state):
        assert image.crop((x, y, x + w, y + h)).tobytes() == render._dinner_symbol(number).tobytes()


def test_only_available_choices_are_numbered_and_photo_placement_is_stable():
    for index, (number, missing) in enumerate(((6, 5), (5, 6))):
        status, config = menu()
        config.update(led_effect=True, brightness=.5, dot_gap=.5)
        option = status["dinner_options"]["extras"][index]
        option["image_data"] = picture((180, 50, 120))
        status["dinner_options"]["extras"] = [option]
        state = second(status, config)
        image, labels = frame(state, config)
        assert str(number) in labels and str(missing) not in labels
        assert any(("STAR A RECIPE" if number == 6 else "WE MADE THIS") in line for line in labels)
        display.attach_dinner_photos(image, state, config, (1536, 768), NOW)
        (box, _), = image.info["meal_patches"]
        x, y, w, h = box
        assert (y > 140) == (number == 6)
        assert image.getpixel((x, y)) == (180, 50, 120)
        shown = display._present_frame(image, config, (1536, 768))
        patch = shown.crop((3 * x, 3 * y, 3 * (x + w), 3 * (y + h)))
        assert patch.getcolors() == [(9 * w * h, (90, 25, 60))]


@pytest.mark.parametrize("change", [
    {"number": 7}, {"number": 5}, {"number": True}, {"minutes": 0}, {"image_path": "private"},
    {"image_data": "https://example.invalid/photo"}, {"title": "Bad\ntext"}, {"dessert": True},
])
def test_invalid_extras_cannot_hide_the_regular_menu_or_leak_to_a_paused_frame(change):
    status, config = menu()
    state = second(status, config)
    status["dinner_options"]["extras"][0].update(change)
    keys = [entry["key"] for entry in build_rotation(status, config, NOW)]
    assert "dinner_options" in keys and "dinner_options:extras" not in keys
    assert "BERRY PIE" not in frame(state, config)[1]


def test_missing_page_or_loss_of_allowed_display_hides_text_and_photo_layer():
    status, config = menu()
    status["dinner_options"]["extras"][1]["image_data"] = picture((40, 50, 60))
    state = second(status, config) | {"rotation_paused": True}
    for changes, flags, instant in (
            ({"backend_available": False}, {}, NOW), ({"dinner_today_selected": True}, {}, NOW),
            ({"kids": dict(status["kids"], state="away")}, {}, NOW), ({}, {}, NOW + timedelta(minutes=31)),
            ({}, {"dinner_options_card_visible": False}, NOW), ({}, {"guest_mode": True}, NOW),
            ({}, {"demo": True}, NOW),
            ({"dinner_options": dict(status["dinner_options"], extras=[])}, {}, NOW)):
        assert "dinner_options:extras" not in {
            row["key"] for row in build_rotation(status | changes, config | flags, instant)}
        blocked, labels = frame(state | changes, config | flags, instant)
        assert "BERRY PIE" not in labels and "ROAST TURKEY SOUP" not in labels
        display.attach_dinner_photos(blocked, state | changes, config | flags, (1536, 768), instant)
        assert "meal_patches" not in blocked.info
