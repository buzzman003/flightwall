"""Paired phones, shopping and local-only inventory. All data synthetic."""
from datetime import date, timedelta
import json

import pytest

from flightwall.family_pantry import Pantry, foods
from test_family_companion import phone, join, change, groceries

DAY = date(2026, 12, 14)
KEY = "b" * 24


def receipt(name, index):
    return {"name": name, "id": f"{index:032x}"}


_TEN = ["milk", "eggs", "rice", "tomatoes", "steak", "mushrooms", "salt", "apples", "grapes", "sugar"]


def test_refresh_progress_is_unique_durable_and_carries_across_batch_boundaries(tmp_path):
    store = Pantry(tmp_path)
    assert store.refresh_batch(DAY) == (0, (), 0) and not store.path.exists()
    store.verify([[n, True] for n in _TEN[:7]], 0, DAY)
    store.unpack(_TEN[:8], DAY)
    store.verify([["eggs", True]], 2, DAY)
    assert Pantry(tmp_path).refresh_batch(DAY) == (0, tuple(sorted(_TEN[:8])), 8)
    store.observe([], DAY, purchases=[receipt("grapes", 1), receipt("grape", 2)])
    assert store.refresh_batch(DAY)[2] == 9
    store.unpack(["sugar"], DAY)
    assert Pantry(tmp_path).refresh_batch(DAY) == (1, tuple(sorted(_TEN)), 0)
    # A checkoff arriving after unpack must not contribute again to the next ten.
    store.observe([], DAY, purchases=[receipt("sugar", 3), receipt("grapes", 1)])
    store.verify([["eggs", True]], store.summary(DAY, [])["revision"], DAY)
    assert store.refresh_batch(DAY) == (1, tuple(sorted(_TEN)), 0)
    more = ["bananas", "onions", "yogurt", "lettuce", "avocados", "soy sauce", "garlic",
            "shrimp", "salmon", "butter", "cheese", "tea"]
    store.observe([], DAY, purchases=[receipt(n, i + 4) for i, n in enumerate(more)])
    assert Pantry(tmp_path).refresh_batch(DAY) == (2, tuple(sorted(_TEN + more)), 2)
    assert store.refresh_batch(DAY + timedelta(days=28)) == (2, (), 0)


def test_refresh_prunes_nonpositive_old_and_listed_foods(tmp_path):
    store = Pantry(tmp_path)
    store.unpack(_TEN[:9], DAY)
    store.verify([["steak", False]], 1, DAY, skipped=["eggs"])
    store.made(KEY, ["milk"], DAY, False)
    store.observe(["grapes"], DAY, local=True)
    assert store.refresh_batch(DAY)[2] == 5
    store.shopping(["garlic"], {"items": [None]}, DAY, reviewed=True)
    assert "garlic" in store.on_hand(DAY) and store.refresh_batch(DAY)[2] == 5
    store.observe([], DAY, local=True)
    assert store.refresh_batch(DAY)[2] == 5
    later = DAY + timedelta(days=3)
    assert Pantry(tmp_path).refresh_batch(later) == (0, ("rice", "salt"), 2)
    store.unpack(["sugar", "rice"], later)
    assert store.refresh_batch(later) == (0, ("rice", "salt", "sugar"), 3)


def test_refresh_waits_for_unpacked_item_to_clear_both_lists(tmp_path):
    store = Pantry(tmp_path)
    store.observe(["milk"], DAY)
    store.observe(["milk"], DAY, local=True)
    store.unpack(_TEN, DAY)
    assert store.refresh_batch(DAY) == (0, tuple(sorted(_TEN[1:])), 9)
    store.observe([], DAY, purchases=[receipt("milk", 1)])
    assert store.refresh_batch(DAY)[2] == 9
    store.observe([], DAY, local=True, purchases=[receipt("milk", 2)])
    assert store.refresh_batch(DAY) == (1, tuple(sorted(_TEN)), 0)
    store.observe([], DAY, local=True, purchases=[receipt("milk", 2)])
    assert store.refresh_batch(DAY)[2] == 0


def test_refresh_legacy_pantry_has_no_retroactive_counts_or_read_writes(tmp_path):
    store = Pantry(tmp_path)
    store.unpack(_TEN, DAY)
    old = json.loads(store.path.read_text())
    del old["batch"], old["pending"]
    store.path.write_text(json.dumps(old))
    original = store.path.read_bytes()
    assert store.refresh_batch(DAY) == (0, tuple(sorted(_TEN)), 0)
    assert store.path.read_bytes() == original
    store.unpack(["bananas"], DAY)
    assert Pantry(tmp_path).refresh_batch(DAY) == (0, tuple(sorted(_TEN + ["bananas"])), 1)


@pytest.mark.parametrize("invalid", [{"batch": -1}, {"batch": False}, {"pending": _TEN},
                                     {"pending": ["garlic", "garlic"]}, {"pending": ["private"]}])
def test_refresh_rejects_broken_progress_without_replacing_pantry(tmp_path, invalid):
    store = Pantry(tmp_path)
    store.unpack(["garlic"], DAY)
    store.path.write_text(json.dumps(json.loads(store.path.read_text()) | invalid))
    original = store.path.read_bytes()
    with pytest.raises(ValueError):
        store.refresh_batch(DAY)
    assert store.path.read_bytes() == original


def test_household_checkoff_spellings_stay_conservative():
    for variant in ("1 pint of half and half", "half & half", "half-and-half", "1/2 & 1/2", "½ and ½"):
        assert foods([variant], shopping=True) == {"half and half"}
    assert foods(["popcorn", "1 dozen eggs", "1 gallon of 2% milk",
                  "2 lbs of extra lean ground beef"], shopping=True) == {
        "plain popped popcorn", "eggs", "milk", "ground beef"}
    assert foods(["93% lean ground beef", "80/20 ground beef"], shopping=True) == {"ground beef"}
    assert not foods(["popcorn chicken", "ground beef seasoning", "almond milk", "1/2 and half note"],
                     shopping=True)


@pytest.mark.parametrize("local", [False, True])
def test_checkoff_learns_once_per_purchase_across_restarts_and_readds(tmp_path, local):
    store = Pantry(tmp_path)
    store.observe(["eggs", "milk"], DAY, local=local)
    first = receipt("1 dozen eggs", 1)
    store.observe([], DAY, local=local, purchases=[first])
    state = store.summary(DAY, [])
    assert state["items"] == {"eggs": "have", "milk": "removed"}
    assert state["checked"] == 0 and first["id"] not in str(state)
    assert "dozen" not in store.path.read_text()
    store = Pantry(tmp_path)
    later = DAY + timedelta(days=3)
    store.observe([], later, local=local, purchases=[first])
    assert store.summary(later, [])["revision"] == state["revision"]
    assert store.summary(later, [])["items"]["eggs"] == "recheck"
    assert not store.on_hand(later)
    store.observe(["eggs"], later, local=local)
    store.observe([], later, local=local, purchases=[first])
    assert not store.on_hand(later)
    store.observe(["eggs"], later, local=local)
    store.observe([], later, local=local, purchases=[receipt("eggs", 2)])
    assert store.on_hand(later) == ("eggs",)
    store.observe(["eggs"], later, local=local)
    assert not store.on_hand(later)


def test_receipts_cannot_override_other_list_or_manual_decision(tmp_path):
    store = Pantry(tmp_path)
    first = receipt("milk", 1)
    store.observe(["milk"], DAY)
    store.observe(["milk"], DAY, local=True)
    store.observe([], DAY, purchases=[first])
    assert store.summary(DAY, [])["items"] == {"milk": "list"}
    store.observe([], DAY, local=True)
    store.observe([], DAY, purchases=[first])
    assert not store.on_hand(DAY)
    second = receipt("milk", 2)
    store.observe([], DAY, purchases=[second])
    assert store.on_hand(DAY) == ("milk",)
    store.verify([["milk", False]], store.summary(DAY, [])["revision"], DAY)
    store.observe([], DAY, purchases=[second])
    assert not store.on_hand(DAY)


def test_recognized_purchase_guides_meals_without_assuming_leftovers(tmp_path):
    store = Pantry(tmp_path)
    lines = ["2 lb lean ground beef", "2 cups cooked rice", "8 scallions"]
    bought = [receipt("ground beef", 1), receipt("rice", 2)]
    store.observe([], DAY, purchases=bought)
    assert store.line_estimates(lines, DAY) == [True, True, False]
    state = store.summary(DAY, [(KEY, {"ingredients": lines})])
    assert state["matches"][0]["hits"] == 2 and not state["idea"]
    store.made(KEY, lines, DAY, True)
    store.observe([], DAY, purchases=bought)
    assert store.leftover_kind(DAY, DAY + timedelta(days=1)) == "beef"
    assert store.on_hand(DAY) == ("rice",)
    assert not store.on_hand(DAY + timedelta(days=28))


def test_missing_snapshot_or_unrecognized_receipt_never_records_text(tmp_path):
    store = Pantry(tmp_path)
    store.observe(None, DAY, purchases=[receipt("garlic", 1)])
    store.observe([], DAY, purchases=[receipt("private reminder", 2), receipt("milk, note", 3),
                                      {"name": "eggs", "id": "bad"}, None, {}])
    assert not store.path.exists()
    store.observe(["garlic"], DAY)
    legacy = json.loads(store.path.read_text())
    del legacy["receipts"]
    store.path.write_text(json.dumps(legacy))
    store.observe([], DAY, purchases=[receipt("garlic", 1)])
    assert store.on_hand(DAY) == ("garlic",)


def test_only_full_food_names_are_retained(tmp_path):
    store = Pantry(tmp_path)
    assert foods(["1/3 cup low-sodium soy sauce", "8 cloves garlic", "1 cup coconut milk",
                  "1 tbsp garlic powder", "Optional: 1 tsp cumin", "2 chopped onions"]) == {
                      "soy sauce", "garlic", "coconut milk", "garlic powder", "onions"}
    store.observe(["2 lb ground beef", "private document", "milk, confidential", "milk chocolate chips"], DAY)
    assert "private" not in store.path.read_text() and "confidential" not in store.path.read_text()
    assert set(store.summary(DAY, [])["items"]) == {"ground beef", "milk chocolate chips"}
    assert store.on_hand(DAY) == ()


def test_clearing_an_alexa_list_never_proves_a_purchase(tmp_path):
    store = Pantry(tmp_path)
    store.observe(["eggs", "milk"], DAY)
    store.observe(None, DAY)
    assert store.summary(DAY, [])["items"] == {"eggs": "list", "milk": "list"}
    store.observe([], DAY)
    state = store.summary(DAY, [])
    assert state["items"] == {"eggs": "removed", "milk": "removed"}
    assert set(state["due"][:2]) == {"eggs", "milk"}
    store.verify([["eggs", True], ["milk", False]], state["revision"], DAY)
    assert store.on_hand(DAY) == ("eggs",)
    store.observe(["eggs"], DAY)
    assert not store.on_hand(DAY)
    # Keep a manual correction, but don't suggest an item while it's listed.
    store.verify([["eggs", True]], store.summary(DAY, [])["revision"], DAY)
    store.observe(["eggs"], DAY)
    assert store.on_hand(DAY) == ()
    assert store.summary(DAY, [])["items"]["eggs"] == "list"
    store.observe([], DAY)
    assert store.on_hand(DAY) == ("eggs",)


def test_local_and_alexa_needs_are_independent_and_not_purchases(phone):
    join(phone)
    store = phone.router.companion.pantry
    day = date.fromisoformat(phone("state").value()["today"])
    store.verify([["eggs", True], ["milk", True]], 0, day)
    assert phone("apply", change("shopping", title="eggs")).status == 200
    assert store.on_hand(day) == ("milk",)
    store.observe(["eggs", "milk"], day)
    assert store.on_hand(day) == ()
    store.observe([], day)
    assert store.summary(day, [])["items"] == {"eggs": "list", "milk": "removed"}
    phone.runtime._shopping_edit("remove", {"item": "eggs"})
    assert store.summary(day, [])["items"] == {"eggs": "removed", "milk": "removed"}
    assert store.on_hand(day) == ()


def test_menu_estimates_recheck_on_target_date_without_advancing_weekly_checks(tmp_path):
    store = Pantry(tmp_path)
    sunday = DAY - timedelta(days=1)
    store.verify([["eggs", True], ["salt", True], ["rice", True]], 0, sunday)
    choices = [(KEY, {"ingredients": ["2 eggs", "1 tsp salt", "2 cups rice"]})]
    next_week = store.summary(sunday, choices, menu_day=DAY + timedelta(days=2))
    assert next_week["checked"] == 3 and next_week["week"] == str(DAY - timedelta(days=7))
    assert next_week["items"]["eggs"] == "have" and next_week["matches"][0]["check"] == ["eggs"]
    assert store.line_estimates(choices[0][1]["ingredients"], DAY + timedelta(days=2)) == [False, True, True]
    monday = store.summary(DAY, choices)
    assert monday["checked"] == 0 and monday["week"] == str(DAY)
    assert monday["matches"][0]["hits"] == 3


def test_recipe_browsing_is_read_only_for_pantry_and_shopping(phone, groceries):
    exchange, _ = groceries
    store = phone.router.companion.pantry
    for day in phone("state").value()["dates"]:
        state = phone("state", {"menu": day}).value()
        assert state["menuDate"] == day
        assert not state["pantry"]["items"] and state["pantry"]["revision"] == 0
        for row in state["options"]:
            response = phone("recipe", {"date": day, "option": row["number"], "generation": state["generation"]})
            assert response.status == 200 and not any(response.value()["likely"])
    assert not store.path.exists() and not phone.runtime.recipe_shopping.path.exists()
    assert not list(exchange.glob("recipe-add-*.json"))


def test_only_deliberate_review_learns_skips_and_never_claims_optional_items(tmp_path):
    lines = ["2 lb ground beef", "2 tbsp olive oil", "8 cups cooked rice", "Optional: hot sauce"]
    store = Pantry(tmp_path)
    result = {"items": ["pending", None, None, None]}
    store.shopping(lines, result, DAY, [0])
    assert store.on_hand(DAY) == ()
    store.shopping(lines, result, DAY, [0], reviewed=True)
    assert store.on_hand(DAY) == ("olive oil", "rice")
    state = store.summary(DAY, [(KEY, {"ingredients": lines})])
    assert state["matches"] == [{"key": KEY, "hits": 2, "total": 3, "check": ["ground beef"], "unknown": 0}]
    assert state["items"]["ground beef"] == "list"
    assert state["items"]["rice"] == "skip"


def test_weekly_ten_then_five_recheck_intervals_and_unrelated_phones(tmp_path):
    store = Pantry(tmp_path)
    assert store.summary(DAY, [])["checked"] == 0
    assert not store.path.exists()
    names = ["milk", "olive oil", "cumin", "salt", "eggs", "onions", "sugar", "garlic", "rice", "honey"]
    store.verify([[k, True] for k in names], 0, DAY)
    assert store.on_hand(DAY) == tuple(sorted(names))
    state = Pantry(tmp_path).summary(DAY, [])
    assert state["checked"] == 10 and not set(state["due"]).intersection(names)
    store.verify([[k, False] for k in state["due"][:5]], state["revision"], DAY)
    assert store.summary(DAY, [])["checked"] == 15
    with pytest.raises(ValueError):
        store.verify([["milk", False]], state["revision"], DAY)
    later = DAY + timedelta(days=7)
    assert store.summary(later, [])["checked"] == 0
    assert "milk" not in store.on_hand(later) and "olive oil" in store.on_hand(later)
    assert not store.on_hand(DAY + timedelta(days=28)) and not store.on_hand(DAY - timedelta(days=1))


def test_mark_made_once_and_only_offer_leftovers_with_confirmation(tmp_path):
    store = Pantry(tmp_path)
    store.verify([["steak", True], ["cumin", True]], 0, DAY)
    store.made(KEY, ["2 lb steak", "1 tsp cumin"], DAY, True)
    state = store.summary(DAY, [])
    assert state["items"]["steak"] == "used" and store.on_hand(DAY) == ("cumin",)
    assert "steak" in state["idea"] and state["made"] == [KEY]
    store.made(KEY, ["steak"], DAY, False)
    assert store.summary(DAY, []) == state
    assert store.summary(DAY + timedelta(days=1), [])["idea"]
    assert not store.summary(DAY + timedelta(days=2), [])["idea"]
    store.made("c" * 24, ["1 cup chicken"], DAY, False)
    assert store.summary(DAY, [])["idea"] is None


def test_skipped_question_is_unknown_even_after_prior_have(tmp_path):
    store = Pantry(tmp_path)
    store.verify([["milk", True]], 0, DAY)
    store.verify([["eggs", True], ["sugar", False]], 1, DAY, skipped=["milk"])
    state = Pantry(tmp_path).summary(DAY, [])
    assert state["items"] == {"milk": "unknown", "eggs": "have", "sugar": "need"}
    assert state["checked"] == 2 and "milk" not in state["due"]
    assert not store.line_estimates(["milk"], DAY)[0]
    store.shopping(["milk"], {"items": [None]}, DAY, reviewed=True)
    assert store.on_hand(DAY) == ("eggs",)
    with pytest.raises(ValueError, match="Pantry changed"):
        store.verify([], 1, DAY, skipped=["garlic"])
    later = DAY + timedelta(days=2)
    assert store.summary(later, [])["due"][-1] == "milk"
    store.verify([["milk", True]], state["revision"], later)
    assert store.on_hand(later) == ("eggs", "milk")


def test_skip_whole_page_returns_last_two_dates_later_across_week_boundary(tmp_path):
    store = Pantry(tmp_path)
    sunday = DAY - timedelta(days=1)
    page = store.summary(sunday, [])["due"][:10]
    store.verify([], 0, sunday, skipped=page)
    for day in (sunday, DAY):
        state = Pantry(tmp_path).summary(day, [])
        assert state["checked"] == 0 and not set(page).intersection(state["due"])
        assert state["items"] == dict.fromkeys(page, "unknown")
        assert not store.on_hand(day)
    assert set(store.summary(DAY + timedelta(days=1), [])["due"][-10:]) == set(page)


def test_skip_never_checks_off_or_adds_to_shopping_list(tmp_path):
    store = Pantry(tmp_path)
    store.observe(["milk"], DAY)
    store.verify([], 1, DAY, skipped=["milk", "eggs"])
    assert store.summary(DAY, [])["items"] == {"milk": "list", "eggs": "unknown"}
    store.observe([], DAY)
    assert store.summary(DAY, [])["items"] == {"milk": "unknown", "eggs": "unknown"}
    assert not store.on_hand(DAY)
    assert list(tmp_path.iterdir()) == [store.path]


@pytest.mark.parametrize("skipped", [None, "milk", ["eggs", "eggs"], ["garlic"],
                                      ["unknown food"], [{}], ["milk"] * 11])
def test_bad_skips_cannot_partially_commit(tmp_path, skipped):
    store = Pantry(tmp_path)
    with pytest.raises(ValueError):
        store.verify([["garlic", True]], 0, DAY, skipped=skipped)
    assert not store.path.exists()


def test_legacy_ice_cream_spelling_migrates_only_on_next_write(tmp_path):
    store = Pantry(tmp_path)
    old, new = "quart vanilla ice cream", "vanilla ice cream"
    store.verify([[new, True], ["garlic", True]], 0, DAY)
    legacy = json.loads(store.path.read_text().replace(new, old))
    del legacy["batch"], legacy["pending"]
    legacy["local"] = legacy["listed"] = [old]
    store.path.write_text(json.dumps(legacy))
    assert store.summary(DAY, [])["items"] == {new: "list", "garlic": "have"}
    assert store.summary(DAY, [])["checked"] == 2
    assert old in store.path.read_text()
    store.observe([], DAY, local=True)
    assert store.on_hand(DAY) == ("garlic",)
    store.observe([], DAY)
    assert store.on_hand(DAY) == ("garlic", new)
    assert old not in store.path.read_text()


@pytest.mark.parametrize("checks", [[], [["garlic", 1]], [["milk", False], ["milk", True]],
                                    [["not a food", True]], ["milk"], [["rice", True]] * 11])
def test_unknown_names_and_invalid_or_stale_checks_cannot_write(phone, checks):
    join(phone)
    assert phone("apply", change("pantry", checks=checks, revision=0)).status == 400
    assert not phone.router.companion.pantry.path.exists()


def test_shared_pantry_is_private_and_cannot_write_to_alexa_or_mail(phone, tmp_path):
    join(phone)
    pantry = phone("state").value()["pantry"]
    assert len(pantry["due"]) >= 15 and not pantry["items"]
    req = change("pantry", checks=[["milk", True], ["eggs", False]], revision=pantry["revision"])
    assert phone("apply", req, Cookie="").status == 401
    assert phone("apply", req | {"other": "invalid"}).status == 400
    assert phone("apply", req).status == 200
    join(phone, "chris", device="tablet")
    assert phone("state").value()["pantry"]["items"] == {"milk": "have", "eggs": "need"}
    assert phone("apply", req).status == 400
    assert not (tmp_path / "recipe-outbox.json").exists() and not (tmp_path / "recipe-shopping.json").exists()
    phone.runtime.config.update({"guest_mode": True})
    assert phone("apply", req).status == 403 and phone("state").status == 403


def test_phone_grocery_review_and_cooking_require_current_exact_recipe(phone, groceries):
    exchange, menu = groceries
    store = phone.router.companion.pantry
    assert phone("recipe", menu).value()["ingredients"]
    assert not store.path.exists()
    assert phone("apply", change("ingredients", index=[0], **menu)).status == 200
    state = phone("state").value()["pantry"]
    assert "skip" in state["items"].values() and "list" in state["items"].values()
    assert len(list(exchange.glob("recipe-add-*.json"))) == 1
    assert phone("apply", change("made", leftovers=True, **menu)).status == 400
    current = phone("state", {"menu": "today"}).value()
    payload = change("made", date=current["today"], generation=current["generation"], option=2, leftovers=True)
    assert phone("apply", payload | {"generation": "a"*24}).status == 400
    assert phone("apply", payload | {"option": 4}).status == 400
    assert phone("apply", payload).status == 200
    assert current["options"][1]["key"] in phone("state").value()["pantry"]["made"]
    assert not phone.runtime.personal.list_items()


def test_bad_private_storage_preserves_recipes_and_shopping(phone, groceries):
    exchange, menu = groceries
    path = phone.router.companion.pantry.path
    path.write_text("{")
    assert phone("state").value()["pantry"] is None
    assert phone("recipe", menu).status == 200
    answer = phone("apply", change("ingredient", index=1, **menu)).value()
    assert answer["shopping"]["items"][1] == "pending" and answer["shopping"]["pantryUnavailable"]
    assert len(list(exchange.glob("recipe-add-*.json"))) == 1 and path.read_text() == "{"
