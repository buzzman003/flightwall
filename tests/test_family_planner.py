"""The paired family planner uses only its local, private recipe snapshots."""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from io import BytesIO
import json
import os
import re

from PIL import Image
import pytest

from flightwall.config import private_json
from flightwall.family_cookbook import family_recipes
from flightwall.family_planner import FamilyPlanner, MAX_FAVORITES, recipe_key


TODAY = date(2026, 12, 30)
TOMORROW = TODAY + timedelta(days=1)
FIRST, SECOND, THIRD, FOURTH = family_recipes(TODAY)
OTHER_DESSERT = family_recipes(TOMORROW)[3]
EMPTY = {"favorites": [], "week": {}, "sweets": {}, "desserts": {}}


def png(width=256):
    raw = BytesIO()
    Image.new("RGB", (width, width), "green").save(raw, "PNG")
    return "data:image/png;base64," + base64.b64encode(raw.getvalue()).decode("ascii")


def test_key_follows_content_across_numbering_pictures_and_serialization():
    key = recipe_key(FIRST)
    assert re.fullmatch("[0-9a-f]{24}", key)
    assert recipe_key(json.loads(json.dumps(FIRST, sort_keys=True))) == key
    assert recipe_key(FIRST | {"number": 2, "image_data": png()}) == key
    for field, changed in (("title", "Soup"), ("sides", ""), ("servings", 7),
                           ("minutes", 44), ("ingredients", ["1 carrot"]), ("steps", ["Mix."])):
        assert recipe_key(FIRST | {field: changed}) != key


def test_same_recipe_shared_between_devices_without_returning_images_in_summary(tmp_path):
    phone, tablet = FamilyPlanner(tmp_path), FamilyPlanner(tmp_path)
    assert phone.summary(TODAY) == EMPTY
    assert not phone.path.exists()
    recipe = FIRST | {"image_data": png(512)}
    summary = phone.save(recipe, TODAY, favorite=True, day=TODAY)
    assert set(summary) == {"title", "number", "sides", "servings", "minutes", "key"}
    assert tablet.summary(TODAY) == EMPTY | {"favorites": [summary], "week": {TODAY.isoformat(): summary}}
    assert tablet.get(summary["key"], TODAY) == recipe
    tablet.save(FIRST, TODAY, favorite=True, day=TOMORROW)
    assert phone.get(summary["key"], TODAY) == recipe
    assert len(phone.summary(TODAY)["favorites"]) == 1
    assert phone.path.read_text().count("data:image/png;base64,") == 1
    if os.name == "posix":
        assert phone.path.stat().st_mode & 0o077 == 0
    assert list(tmp_path.iterdir()) == [phone.path]
    # Reading a mutable copy must never edit the cached favorite or either pin.
    phone.get(summary["key"], TODAY)["ingredients"].clear()
    assert phone.get(summary["key"], TODAY) == recipe
    tablet.save(recipe, TODAY, favorite=False)
    assert phone.summary(TODAY)["favorites"] == []
    assert phone.clear(TODAY, TODAY, summary["key"])
    assert phone.get(summary["key"], TODAY) == recipe
    assert tablet.clear(TOMORROW, TODAY, summary["key"])
    assert not tablet.clear(TOMORROW, TODAY, summary["key"])
    assert phone.get(summary["key"], TODAY) is None
    assert "data:image/" not in phone.path.read_text()


def test_clear_checks_the_exact_meal_and_preserves_other_dates_and_favorites(tmp_path):
    planner = FamilyPlanner(tmp_path)
    before = planner.save(FIRST, TODAY, day=TOMORROW)
    after = planner.save(SECOND, TODAY, day=TOMORROW, favorite=True)
    planner.save(THIRD, TODAY, day=TODAY)
    assert planner.get(before["key"], TODAY) is None
    with pytest.raises(ValueError):
        planner.clear(TOMORROW, TODAY, before["key"])
    assert planner.summary(TODAY)["week"][TOMORROW.isoformat()] == after
    planner.clear(TOMORROW, TODAY, after["key"])
    assert planner.get(after["key"], TODAY) == SECOND | {"image_data": None}
    assert planner.summary(TODAY)["week"].keys() == {TODAY.isoformat()}


def test_seven_days_roll_over_at_local_midnight_and_only_favorites_survive(tmp_path):
    planner = FamilyPlanner(tmp_path)
    for offset in range(7):
        planner.save(FIRST | {"title": f"Dinner {offset}"}, TODAY, day=TODAY + timedelta(days=offset))
    favorite = planner.save(FOURTH, TODAY, favorite=True)
    week = planner.summary(TODAY)["week"]
    assert len(week) == 7 and list(week)[-1] == "2027-01-05"
    assert planner.get(week[TODAY.isoformat()]["key"], TOMORROW) is None
    planner.save(SECOND, TOMORROW, day=TOMORROW + timedelta(days=6))
    assert "Dinner 0" not in planner.path.read_text()
    assert planner.summary(TODAY + timedelta(days=8)) == EMPTY | {"favorites": [favorite]}


def test_plan_and_choose_dessert_before_or_after_the_main(tmp_path):
    planner = FamilyPlanner(tmp_path)
    date_key = TOMORROW.isoformat()
    dessert = FOURTH | {"image_data": png()}
    assert planner.select_dessert(dessert, TODAY, TOMORROW, "first-request")
    assert planner.summary(TODAY)["week"] == {}
    main = planner.save(FIRST, TODAY, day=TOMORROW)
    sweet = planner.save(FOURTH, TODAY, day=TOMORROW, favorite=True)
    assert sweet["dessert"] is True and sweet["number"] == 4
    assert planner.summary(TODAY) == {"favorites": [sweet], "week": {date_key: main},
                                      "sweets": {date_key: sweet}, "desserts": {date_key: sweet}}
    assert planner.clear(TOMORROW, TODAY, sweet["key"])
    planner.save(FOURTH, TODAY, favorite=False)
    assert planner.get(sweet["key"], TODAY) == dessert
    assert planner.summary(TODAY) == EMPTY | {"week": {date_key: main}, "desserts": {date_key: sweet}}
    alternative = planner.save(OTHER_DESSERT, TODAY, day=TOMORROW)
    assert planner.clear(TOMORROW, TODAY, main["key"])
    assert planner.summary(TODAY) == EMPTY | {"sweets": {date_key: alternative}, "desserts": {date_key: sweet}}
    assert planner.select_dessert(OTHER_DESSERT, TODAY, TOMORROW, "second-request")
    assert planner.get(sweet["key"], TODAY) is None
    assert planner.summary(TODAY)["desserts"] == {date_key: alternative}


def test_dessert_receipts_are_private_durable_and_cannot_revert_later_selections(tmp_path):
    planner = FamilyPlanner(tmp_path)
    token = "synthetic-dessert-request"
    assert planner.select_dessert(FOURTH, TODAY, TODAY, token)
    assert not planner.select_dessert(FOURTH, TODAY, TODAY, "other-device")
    assert planner.select_dessert(OTHER_DESSERT, TODAY, TODAY, "replacement")
    restarted = FamilyPlanner(tmp_path)
    assert token not in planner.path.read_text()
    assert not restarted.select_dessert(FOURTH, TODAY, TODAY, token)
    assert not restarted.select_dessert(FOURTH, TODAY, TODAY, "other-device")
    assert restarted.summary(TODAY)["desserts"][TODAY.isoformat()]["key"] == recipe_key(OTHER_DESSERT)
    with pytest.raises(ValueError):
        restarted.select_dessert(FOURTH, TODAY, TOMORROW, token)
    with pytest.raises(ValueError):
        restarted.select_dessert(OTHER_DESSERT, TODAY, TODAY, token)
    assert restarted.summary(TOMORROW) == EMPTY
    restarted.save(FIRST, TOMORROW, favorite=True)
    assert json.loads(planner.path.read_text())["requests"] == {}


def test_dessert_receipt_capacity_fails_closed_without_dropping_existing_receipts(tmp_path, monkeypatch):
    monkeypatch.setattr("flightwall.family_planner._MAX_REQUESTS", 1)
    planner = FamilyPlanner(tmp_path)
    assert planner.select_dessert(FOURTH, TODAY, TODAY, "one")
    with pytest.raises(ValueError):
        planner.select_dessert(OTHER_DESSERT, TODAY, TODAY, "two")
    assert not planner.select_dessert(FOURTH, TODAY, TODAY, "one")
    assert planner.select_dessert(OTHER_DESSERT, TOMORROW, TOMORROW, "three")


def test_dessert_flag_is_explicit_and_legacy_fourth_mains_remain_main_courses(tmp_path):
    planner = FamilyPlanner(tmp_path)
    old = FIRST | {"number": 4}
    key = recipe_key(old)
    assert key == recipe_key(FIRST) and key != recipe_key(old | {"dessert": True})
    private_json(planner.path, {"schema": 1, "favorites": [key], "week": {str(TODAY): key},
                                "recipes": {key: old}})
    assert planner.summary(TODAY)["week"][str(TODAY)]["number"] == 4
    with pytest.raises(ValueError):
        planner.select_dessert(old, TODAY, TODAY, "not-a-dessert")
    for invalid in (FIRST | {"dessert": True}, FOURTH | {"dessert": 1}, FOURTH | {"dessert": False}):
        with pytest.raises(ValueError):
            planner.save(invalid, TODAY, day=TODAY)
    planner.save(FOURTH, TODAY, day=TODAY)
    assert planner.summary(TODAY)["week"][str(TODAY)]["key"] == key
    assert planner.summary(TODAY)["sweets"][str(TODAY)]["key"] == recipe_key(FOURTH)
    assert not planner.summary(TODAY)["desserts"]


def test_full_favorites_still_allow_seven_different_dinners_and_atomic_failure(tmp_path):
    planner = FamilyPlanner(tmp_path)
    for index in range(MAX_FAVORITES):
        planner.save(FIRST | {"title": f"Favorite {index}"}, TODAY, favorite=True)
    for index in range(7):
        day = TODAY + timedelta(days=index)
        planner.save(SECOND | {"title": f"Dinner {index}"}, TODAY, day=day)
        planner.save(FOURTH | {"title": f"Draft {index}"}, TODAY, day=day)
        planner.select_dessert(OTHER_DESSERT | {"title": f"Chosen {index}"}, TODAY, day, f"id-{index}")
    before = planner.summary(TODAY)
    assert len(before["favorites"]) == 32 and len(before["week"]) == 7
    assert len(before["sweets"]) == len(before["desserts"]) == 7
    with pytest.raises(ValueError):
        planner.save(THIRD, TODAY, favorite=True, day=TODAY)
    assert planner.summary(TODAY) == before
    planner.save(FIRST | {"title": "Favorite 0"}, TODAY, favorite=False)
    planner.save(THIRD, TODAY, favorite=True)
    assert len(planner.summary(TODAY)["favorites"]) == 32


@pytest.mark.parametrize("day", [TODAY - timedelta(days=1), TODAY + timedelta(days=7),
                                 TODAY.isoformat(), datetime(2026, 12, 30)])
def test_reject_outside_week_and_wrong_date_types(tmp_path, day):
    planner = FamilyPlanner(tmp_path)
    with pytest.raises(ValueError):
        planner.save(FIRST, TODAY, day=day)
    with pytest.raises(ValueError):
        planner.clear(day, TODAY, recipe_key(FIRST))
    assert not planner.path.exists()


@pytest.mark.parametrize("patch", [
    {"number": True}, {"servings": 0}, {"minutes": 500}, {"ingredients": []}, {"title": "Invalid\nname"},
    {"steps": ["x" * 241]}, {"ingredients": ["x"] * 21}, {"unexpected": "value"},
    {"image_data": "https://example.invalid/picture"}, {"image_data": "data:image/png;base64,AAAA"},
    {"image_data": "data:image/png;base64," + "A" * 1_100_000}, {"image_data": png(64)},
], ids=["number", "servings", "minutes", "missing-ingredient", "newline", "step-size", "ingredient-count",
        "extra-field", "external-image", "invalid-image", "oversize-image", "image-dimensions"])
def test_invalid_recipe_cannot_replace_a_planned_meal(tmp_path, patch):
    planner = FamilyPlanner(tmp_path)
    summary = planner.save(FIRST, TODAY, day=TODAY)
    with pytest.raises(ValueError):
        planner.save(SECOND | patch, TODAY, day=TODAY)
    assert planner.summary(TODAY)["week"][TODAY.isoformat()] == summary


def test_corrupt_or_changed_store_never_replaced_by_a_fresh_save(tmp_path):
    planner = FamilyPlanner(tmp_path)
    summary = planner.save(FIRST, TODAY, favorite=True)
    planner.summary(TODAY)  # Prime the verified cache before replacing the file.
    document = json.loads(planner.path.read_text())
    document["recipes"][summary["key"]]["title"] = "Swapped after save"
    private_json(planner.path, document)
    with pytest.raises(ValueError):
        planner.save(THIRD, TODAY, favorite=True)
    assert "Swapped after save" in planner.path.read_text()
    document["recipes"].clear()
    private_json(planner.path, document)
    with pytest.raises(ValueError):
        planner.summary(TODAY)


def test_private_file_bounds_checked_before_parsing_or_using_cache(tmp_path, monkeypatch):
    planner = FamilyPlanner(tmp_path)
    planner.save(FIRST, TODAY, favorite=True)
    assert planner.summary(TODAY)["favorites"]
    monkeypatch.setattr("flightwall.family_planner._MAX_BYTES", 20)
    with pytest.raises(ValueError, match="private"):
        planner.summary(TODAY)


def test_refuses_linked_store_even_after_priming_cache(tmp_path):
    planner = FamilyPlanner(tmp_path)
    planner.save(FIRST, TODAY, favorite=True)
    planner.summary(TODAY)
    try:
        os.link(planner.path, tmp_path / "copy.json")
    except OSError:
        pytest.skip("Filesystem does not support creating hard links")
    with pytest.raises(ValueError, match="private"):
        planner.summary(TODAY)


@pytest.mark.skipif(os.name != "posix", reason="POSIX mode check on Batocera")
def test_rejects_publicly_readable_planner(tmp_path):
    planner = FamilyPlanner(tmp_path)
    planner.save(FIRST, TODAY, favorite=True)
    planner.path.chmod(0o644)
    with pytest.raises(ValueError, match="private"):
        planner.summary(TODAY)


def test_simultaneous_device_writes_do_not_lose_a_favorite(tmp_path):
    def favorite(meal):
        FamilyPlanner(tmp_path).save(meal, TODAY, favorite=True)

    with ThreadPoolExecutor(4) as executor:
        list(executor.map(favorite, [FIRST, SECOND, THIRD, FOURTH]))
    favorites = FamilyPlanner(tmp_path).summary(TODAY)["favorites"]
    assert {row["key"] for row in favorites} == {recipe_key(r) for r in (FIRST, SECOND, THIRD, FOURTH)}
