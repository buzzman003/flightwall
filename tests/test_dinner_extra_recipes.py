"""Second-card recipe integrity across the pantry, planner and voice menu."""
from datetime import date, timedelta

import pytest

from flightwall.dinner_options import _cookbook_image
from flightwall.family_cookbook import _REUSE, family_recipes, leftover_recipe
from flightwall.family_pantry import Pantry, _IDEAS
from flightwall.family_planner import recipe_key
from flightwall.personal import PersonalError
from test_dinner_options import NOW, kids, setup


DAY = date(2026, 12, 16)


def test_all_leftover_variations_rotate_with_complete_recipes_and_pictures():
    assert {kind for kind, *_ in _REUSE} == set(_IDEAS)
    seen = set()
    for offset in range(len(_REUSE)):
        day = DAY + timedelta(days=offset)
        option = leftover_recipe(day, None, set())
        assert option["number"] == 6 and option["sides"].startswith("If you have ")
        assert recipe_key(option) and _cookbook_image(option["title"])
        assert "165°F" in option["steps"][0]
        assert option["title"] not in seen
        seen.add(option["title"])
        assert leftover_recipe(day, None, {option["title"].casefold()})["title"] != option["title"]
    for kind, title, _, slot, amount in _REUSE:
        recipe = leftover_recipe(DAY, kind, {other.casefold() for food, other, *_ in _REUSE
                                              if kind == food and other != title})
        assert recipe["title"] == title
        assert recipe["ingredients"][slot] == amount


def test_only_recent_confirmed_leftovers_guide_the_option(tmp_path):
    pantry = Pantry(tmp_path)
    tomorrow = DAY + timedelta(days=1)
    pantry.made("a" * 24, ["2 lb turkey"], DAY, False)
    assert pantry.leftover_kind(DAY, DAY) is None
    pantry.made("b" * 24, ["2 lb turkey"], DAY, True)
    assert pantry.leftover_kind(DAY, tomorrow) == pantry.leftover_kind(tomorrow, tomorrow) == "turkey"
    assert pantry.leftover_kind(DAY, tomorrow + timedelta(days=1)) is None
    assert pantry.leftover_kind(DAY - timedelta(days=1), DAY) is None


def test_pantry_prefers_supporting_ingredients_without_inventing_leftovers():
    base = leftover_recipe(DAY, None, set())
    assert leftover_recipe(DAY, None, set(), ("salmon", "shrimp", "steak", "rice")) == base
    pantry = ("brie", "country bread", "apples")
    pick = leftover_recipe(DAY, None, set(), pantry)
    assert pick["title"] == "Turkey apple and brie panini"
    assert pick["sides"].startswith("If you have roast turkey")
    assert leftover_recipe(DAY, None, {pick["title"].casefold()}, pantry)["title"] != pick["title"]
    assert "shrimp" in leftover_recipe(DAY, "shrimp", set(), pantry)["title"].lower()
    assert leftover_recipe(DAY, "chicken", set(), ("parmesan", "basil pesto"))["title"] == (
        "Pesto chicken tortellini")


def test_purchase_based_pick_survives_review_and_changes_for_declared_leftovers(setup):
    feed, _, calls, _ = setup
    day = NOW.date()
    pantry = Pantry(feed.data_dir)
    pantry.observe([], day, purchases=[{"name": "brie", "id": "1" * 32},
                                       {"name": "apples", "id": "2" * 32}])
    pick = feed._extras(day, day, [])[-1]
    assert pick["title"] == "Turkey apple and brie panini"
    assert pantry.leftover_kind(day, day) is None
    assert feed._extras(day, day + timedelta(days=3), [])[-1]["title"] == (
        leftover_recipe(day + timedelta(days=3), None, set())["title"])
    pantry.observe(["brie", "apples"], day)
    assert feed._extras(day, day, [])[-1] == pick
    pantry.made("a" * 24, ["shrimp"], day, True)
    updated = feed._extras(day, day, [])[-1]
    assert "shrimp" in updated["title"].lower() and updated["generation"] != pick["generation"]
    assert not calls.called


def test_extra_menu_binding_changes_without_charging_or_accepting_old_voice_picks(setup):
    feed, config, calls, _ = setup
    config["guest_mode"] = False
    feed.poll(kids(), NOW)
    paid = calls.call_count
    first = feed.status(NOW)
    assert [r["number"] for r in first["extras"]] == [6]
    request = dict(date=first["date"], generation=first["generation"], option=5, request_id="missing")
    with pytest.raises(PersonalError, match="no longer on this menu"):
        feed.select(request, NOW)
    feed.planner.save(family_recipes(DAY)[0], NOW.date(), favorite=True)
    second = feed.status(NOW)
    assert [r["number"] for r in second["extras"]] == [5, 6]
    assert all("steps" not in r and "ingredients" not in r for r in second["extras"])
    with pytest.raises(PersonalError, match="no longer current"):
        feed.select(request, NOW)
    config["guest_mode"] = True
    assert not feed.status(NOW).get("extras")
    with pytest.raises(PersonalError):
        feed.select(request | {"generation": second["generation"]}, NOW)
    assert calls.call_count == paid
