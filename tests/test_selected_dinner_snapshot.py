"""Only a real, uncancelled dinner can prompt the family the following day."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from flightwall import personal
from flightwall.dinner_options import DinnerOptions
from flightwall.family_pantry import foods
from flightwall.family_planner import recipe_key


NOW = datetime(2026, 10, 31, 23, tzinfo=timezone.utc)  # 6 pm Central, before the fall clock change
DAY = NOW.date()
DINNER = {"kind": "dinner", "title": "Beef enchiladas", "date": str(DAY)}


@pytest.fixture
def store(tmp_path, monkeypatch):
    config = {"timezone": "America/Chicago", "demo": False, "dinner_options_enabled": True,
              "personal_enabled": True, "guest_mode": False}
    monkeypatch.setattr(personal, "_now", lambda: NOW)
    return personal.PersonalStore(tmp_path, lambda: config)


def test_selected_recipe_survives_pruning_without_keeping_recipe_text(store, monkeypatch):
    feed = DinnerOptions(store.data_dir, store.config_getter, store)
    recipe = dict(number=2, title=DINNER["title"], servings=8, minutes=40, sides="Beans",
                  ingredients=["1 lb ground beef", "1 cup salsa", "2 cups salsa", "Unrecognized ingredient"],
                  steps=["Fictional private recipe step."])
    key = feed.planner.save(recipe, DAY, day=DAY)["key"]
    assert store.selected_dinner(DAY) is None  # A draft plan alone isn't a meal selection.
    result = feed.select(dict(saved=key, date=str(DAY), request_id="family"), NOW, companion=True)
    expected = dict(id=result["item"]["id"], title=recipe["title"], key=key, foods=["ground beef", "salsa"])
    assert store.selected_dinner(DAY) == expected
    assert not {"key", "foods", "ingredients"} & result["item"].keys()
    assert not any(line in store.path.read_text() for line in recipe["ingredients"] + recipe["steps"])

    # The day the clocks change is 25 hours long. At 05:59 UTC it's
    # still Sunday night in Chicago, so Saturday's choice is still relevant.
    later = datetime(2026, 11, 2, 5, 59, tzinfo=timezone.utc)
    monkeypatch.setattr(personal, "_now", lambda: later)
    assert feed.planner.get(key, DAY + timedelta(days=1)) is None
    store.create({"kind": "dinner", "title": "Monday pasta", "date": "2026-11-02"})
    assert [row["title"] for row in store.list_items()] == ["Monday pasta"]
    before = store.path.read_bytes()
    reopened = personal.PersonalStore(store.data_dir, store.config_getter)
    assert reopened.selected_dinner(DAY) == expected
    assert not reopened.visible()
    assert store.path.read_bytes() == before
    monkeypatch.setattr(personal, "_now", lambda: later + timedelta(minutes=1))
    assert reopened.selected_dinner(DAY) is None


def test_voice_main_dessert_replacement_and_replay(store, monkeypatch):
    feed = DinnerOptions(store.data_dir, store.config_getter, store)
    menu = feed.companion_dinner_options(NOW, DAY)
    monkeypatch.setattr(feed, "status", lambda *args, **kwargs: menu)
    payload = {"date": str(DAY), "option": 1, "generation": menu["generation"], "request_id": "voice"}
    first = feed.select(payload, NOW)["item"]
    row = menu["options"][0]
    expected = dict(id=first["id"], title=row["title"], key=recipe_key(row), foods=sorted(foods(row["ingredients"])))
    assert store.selected_dinner(DAY) == expected
    feed.select(payload | {"option": 4, "request_id": "dessert"}, NOW)
    assert store.selected_dinner(DAY) == expected
    # Equal titles are insufficient to associate ingredients with a custom meal.
    replacement = store.create(DINNER | {"title": first["title"], "request_id": "custom"})["item"]
    assert feed.select(payload, NOW)["item"]["cancelled"] is True
    assert store.selected_dinner(DAY) == dict(id=replacement["id"], title=first["title"], key=None, foods=[])
    store.cancel(replacement["id"])
    assert store.selected_dinner(DAY) is None


@pytest.mark.parametrize("slot", [5, 6])
def test_future_extra_uses_recipe_identity_instead_of_slot_or_generation(store, slot):
    feed = DinnerOptions(store.data_dir, store.config_getter, store)
    feed.planner.save(feed.companion_dinner_options(NOW, DAY)["options"][0], DAY, favorite=True)
    target = DAY + timedelta(days=6)
    menu = feed.companion_dinner_options(NOW, target)
    row = next(extra for extra in menu["extras"] if extra["number"] == slot)
    result = feed.select({"date": str(target), "option": slot, "generation": row["generation"],
                          "request_id": "extra"}, NOW, companion=True)
    assert store.selected_dinner(DAY) is None
    assert store.selected_dinner(target) == dict(id=result["item"]["id"], title=row["title"],
                                                 key=recipe_key(row), foods=sorted(foods(row["ingredients"])))


def test_requestless_meal_survives_pruning_and_index_stays_bounded(store, monkeypatch):
    meal = store.create(DINNER)["item"]
    monkeypatch.setattr(personal, "_now", lambda: NOW + timedelta(days=1))
    for offset in range(1, 10):
        store.create(DINNER | {"date": str(DAY + timedelta(days=offset))})
    assert len(json.loads(store.path.read_bytes())["selected_dinners"]) == 8
    assert all(row["id"] != meal["id"] for row in store.list_items())
    assert store.selected_dinner(DAY) == dict(id=meal["id"], title=meal["title"], key=None, foods=[])
    assert store.selected_dinner(DAY + timedelta(days=8)) is None


def test_legacy_receipt_only_if_unambiguous_and_pre_cutoff(store, monkeypatch):
    meal = store.create(DINNER | {"request_id": "earlier-release"})["item"]
    monkeypatch.setattr(personal, "_now", lambda: NOW + timedelta(hours=1))
    store.create(DINNER | {"title": "Already expired", "request_id": "late"})
    state = json.loads(store.path.read_bytes())
    assert not state["items"]
    del state["selected_dinners"]
    store._write(state)
    monkeypatch.setattr(personal, "_now", lambda: NOW + timedelta(days=1))
    assert store.selected_dinner(DAY) == dict(id=meal["id"], title=meal["title"], key=None, foods=[])
    first, late = [record["item"] for record in state["requests"].values()]
    late["created_at"] = first["created_at"]
    store._write(state)
    assert store.selected_dinner(DAY) is None


def test_no_backdated_phantom_or_public_snapshot_injection(store, monkeypatch):
    for field in ("recipe", "key", "foods", "selected_dinners"):
        with pytest.raises(personal.PersonalError):
            store.create(DINNER | {field: "forged"})
    monkeypatch.setattr(personal, "_now", lambda: NOW + timedelta(hours=1))
    store.create(DINNER | {"request_id": "expired"})
    assert store.selected_dinner(DAY) is None


def test_bad_optional_data_keeps_core_readable_and_rollback_cancel_is_honored(store):
    item = store.create(DINNER | {"request_id": "shared"})["item"]
    state = json.loads(store.path.read_bytes())
    selected = state["selected_dinners"][str(DAY)]
    selected.update(key="a" * 24, foods=["invalid pantry food"])
    store._write(state)
    assert store.list_items() == [item]
    assert store.selected_dinner(DAY) == dict(id=item["id"], title=item["title"], key=None, foods=[])
    selected.update(key=None, foods=[])
    state["items"][0]["cancelled"] = True
    next(iter(state["requests"].values()))["item"]["cancelled"] = True
    store._write(state)
    assert store.selected_dinner(DAY) is None
