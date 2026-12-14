"""Desserts complement the selected dinner without exposing saved recipes."""
from datetime import date, datetime, timedelta, timezone
import json
from unittest.mock import patch

import pytest

from flightwall import render
from flightwall.backend import Runtime
from flightwall.display import entry_render_state
from flightwall.household_policy import build_rotation, dinner_options_visible


# 18:10 in Chicago, already the following date in UTC.
NOW = datetime(2026, 12, 15, 0, 10, tzinfo=timezone.utc)
TODAY, TOMORROW = "2026-12-14", "2026-12-15"


@pytest.fixture
def board(tmp_path):
    runtime = Runtime(tmp_path / "store", tmp_path / "install")
    runtime.config.update({"demo": False, "timezone": "America/Chicago", "kids_filter_enabled": True,
                           "personal_enabled": True, "dinner_options_enabled": True, "guest_mode": False})
    runtime.snapshot = lambda: {"demo": False, "flights": []}
    kids = {"state": "home", "stale": False, "last_sync": NOW.isoformat(),
            "until": (NOW + timedelta(hours=1)).isoformat()}
    with patch.object(runtime.household, "status", return_value={"kids": kids}), \
            patch("flightwall.personal._now", return_value=NOW), \
            patch("flightwall.dinner_options.request_json", side_effect=AssertionError("No network for display")):
        yield runtime
    runtime.stop()


@pytest.fixture
def household(board):
    desserts = {TODAY: {"title": "Apple crisp", "sides": "PRIVATE recipe notes"},
                TOMORROW: {"title": "Cherry tarts", "sides": ""},
                "2026-12-16": {"title": "PRIVATE later meal"}}
    with patch.object(board.dinner_options, "selected_desserts", return_value=desserts) as saved:
        yield board, saved


def dinner_states(data):
    config = data["config"]
    return [entry_render_state(data, config, entry, NOW)
            for entry in build_rotation(data, config, NOW) if entry["view"] == "personal"]


def labels(state, config):
    with patch.object(render, "_text", wraps=render._text) as text:
        frame = render.render_frame(state, config)
    assert frame.size == (512, 256)
    return [call.args[2] for call in text.call_args_list]


def test_companion_dessert_reaches_tv_only_when_chosen_and_leaves_main_intact(board):
    feed, day = board.dinner_options, date.fromisoformat(TODAY)
    main = board.create_personal_item({"kind": "dinner", "date": TODAY, "title": "Tacos", "sides": "Rice"})["item"]
    menu = feed.companion_dinner_options(NOW, day)
    recipe = menu["options"][3]
    feed.planner.save(recipe, day, day=day)
    assert "selected_desserts" not in board.display_status(NOW)["dinner_options"]
    request = {"option": 4, "date": TODAY, "generation": menu["generation"], "request_id": "test-dessert"}
    assert feed.select(request, NOW, companion=True)["created"]
    assert not feed.select(request, NOW, companion=True)["created"]
    assert board.personal.list_items(NOW) == [main]
    data = board.display_status(NOW)
    assert data["dinner_options"]["selected_desserts"] == {TODAY: recipe["title"]}
    dinner, = dinner_states(data)
    text = labels(dinner, data["config"])
    assert {"TACOS", "SIDES / RICE", "DESSERT", recipe["title"].upper()} <= set(text)


def test_dessert_only_menu_then_main_preserves_sides_clock_and_next_day(household):
    runtime, _ = household
    data = runtime.display_status(NOW)
    config = data["config"]
    assert "PRIVATE" not in json.dumps(data)
    assert "Apple crisp" not in json.dumps(runtime.status(NOW))
    assert not data["dinner_today_selected"] and not data["personal_items"]
    today, tomorrow = dinner_states(data)
    for state, heading, name in ((today, "TONIGHT'S DINNER", "APPLE CRISP"),
                                 (tomorrow, "TOMORROW'S DINNER", "CHERRY TARTS")):
        assert {heading, "MAIN TO BE DECIDED", "DESSERT", name, "NO MORE SNACKS"} <= set(labels(state, config))
    for day in (TODAY, TOMORROW):
        runtime.create_personal_item({"kind": "dinner", "date": day, "title": "Tacos",
                                      "sides": "Beans", "ready_time": "18:45"})
    data = runtime.display_status(NOW)
    assert data["dinner_today_selected"]
    assert all("dessert" not in item for item in runtime.personal.list_items(NOW))
    today, tomorrow = dinner_states(data)
    for state, name, other in ((today, "APPLE CRISP", "CHERRY TARTS"), (tomorrow, "CHERRY TARTS", "APPLE CRISP")):
        text = labels(state, config)
        assert {"TACOS", "SIDES / BEANS", "DESSERT", name, "NO MORE SNACKS"} <= set(text)
        assert other not in text and "MAIN TO BE DECIDED" not in text
        assert any(value.startswith("EXPECTED READY / ") for value in text)
        assert any(value.startswith("CLEARS AT ") for value in text)


def test_private_dessert_titles_cannot_survive_lost_visibility_or_offline_pause(household):
    runtime, saved = household
    runtime.create_personal_item({"kind": "dinner", "date": TODAY, "title": "Tacos"})
    data = runtime.display_status(NOW)
    config = data["config"]
    pending, main = dinner_states(data)
    for state in (pending, main):
        assert "DESSERT" in labels(state, config)
        for changes in ({"backend_available": False}, {"kids": dict(data["kids"], state="away")},
                        {"now": (NOW + timedelta(minutes=31)).isoformat()},
                        {"now": (NOW + timedelta(minutes=50)).isoformat(),
                         "kids": dict(data["kids"], last_sync=(NOW + timedelta(minutes=50)).isoformat())}):
            assert "DESSERT" not in labels(state | changes, config)
        for setting in ({"guest_mode": True}, {"demo": True}, {"personal_enabled": False},
                        {"dinner_cards_visible": False}, {"dinner_options_enabled": False}):
            assert "DESSERT" not in labels(state, config | setting)
    saved.reset_mock()
    runtime.config.update({"guest_mode": True})
    assert "Apple crisp" not in json.dumps(runtime.display_status(NOW))
    saved.assert_not_called()


def test_unreadable_dessert_does_not_hide_a_saved_dinner(household):
    runtime, saved = household
    runtime.create_personal_item({"kind": "dinner", "date": TODAY, "title": "Tacos"})
    saved.side_effect = [ValueError("PRIVATE"), {TODAY: {"title": "x" * 81}, TOMORROW: {"title": "Bad\ntext"}}]
    for _ in range(2):
        data = runtime.display_status(NOW)
        assert "selected_desserts" not in data["dinner_options"]
        dinner, = dinner_states(data)
        text = labels(dinner, data["config"])
        assert "TACOS" in text and "DESSERT" not in text


def test_fourth_option_label_requires_explicit_dessert_marker(household):
    runtime, _ = household
    data = runtime.display_status(NOW)
    rows = [{"number": number, "title": f"Dish {number}", "minutes": 25} for number in range(1, 5)]
    data["dinner_options"] = {"status": "ready", "date": TODAY, "generated_at": NOW.isoformat(),
                              "generation": "b" * 24, "options": rows}
    config = data["config"]
    state = entry_render_state(data, config, {"view": "dinner_options"}, NOW)
    assert dinner_options_visible(state, config, NOW)
    assert "DESSERT" not in labels(state, config)  # Legacy four-main menu.
    rows[-1]["dessert"] = True
    text = labels(state, config)
    assert text.count("DESSERT") == 1 and text.count("25 MIN") == 4 and "4" in text
    rows[-1]["dessert"] = 1
    assert not dinner_options_visible(state, config, NOW)
    del rows[-1]["dessert"]
    rows[0]["dessert"] = True
    assert not dinner_options_visible(state, config, NOW)
