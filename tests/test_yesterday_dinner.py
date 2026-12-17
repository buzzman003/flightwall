"""Paired family reminders use the board's day and the original selected main."""
from datetime import date, datetime, timedelta, timezone
import json
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from flightwall.family_cookbook import leftover_recipe
from flightwall.family_pantry import Pantry
from flightwall.family_planner import recipe_key
from test_family_companion import change, join, phone


DAY = date(2026, 10, 31)
NEXT = DAY + timedelta(days=1)
CENTRAL = ZoneInfo("America/Chicago")
MEAL = dict(number=2, title="Beef enchiladas", sides="Beans", servings=8, minutes=40,
            ingredients=["1 lb ground beef", "1 cup salsa", "2 cups cheese", "1 tsp salt"],
            steps=["Synthetic recipe for storage tests."])


@pytest.fixture
def clock(phone):
    join(phone)
    phone.runtime.config.update({"timezone": CENTRAL.key, "personal_enabled": True})
    with patch("flightwall.companion.datetime", wraps=datetime) as browser, \
            patch("flightwall.personal._now") as personal:
        def set_day(day, hour=10, minute=0):
            local = datetime(day.year, day.month, day.day, hour, minute, tzinfo=CENTRAL)
            browser.now.return_value = local
            personal.return_value = local.astimezone(timezone.utc)
            return local
        set_day(DAY)
        yield set_day


def select(phone, clock, meal=MEAL):
    when = clock(DAY, 17)
    feed = phone.runtime.dinner_options
    key = feed.planner.save(meal, DAY, day=DAY)["key"]
    item = feed.select({"saved": key, "date": str(DAY), "request_id": "dinner"},
                       when, companion=True)["item"]
    assert phone("state").value()["yesterdayDinner"] is None
    return item


def review(item, made=True, leftovers=True):
    return change("yesterday_dinner", date=str(DAY), dinner=item["id"], made=made, leftovers=leftovers)


def test_prompt_after_midnight_only_for_one_local_day_even_after_rollover(phone, clock):
    item = select(phone, clock)
    clock(DAY, 23, 59)
    assert phone("state").value()["yesterdayDinner"] is None
    for hour in (0, 10, 19, 23):
        clock(NEXT, hour)
        state = phone("state").value()
        assert state["yesterdayDinner"] == dict(date=str(DAY), id=item["id"], title=item["title"])
        assert str(DAY) not in state["meals"] and str(DAY) not in state["dates"]
        assert state["menuDate"] == state["tomorrow" if hour >= 19 else "today"]
    clock(NEXT + timedelta(days=1), 0)
    assert phone("state").value()["yesterdayDinner"] is None
    assert phone("apply", review(item)).status == 400


@pytest.mark.parametrize("made,leftovers", [(False, False), (True, False), (True, True)])
def test_late_answer_shared_once_with_no_reselection_or_new_shopping(phone, clock, tmp_path, made, leftovers):
    item = select(phone, clock)
    pantry = Pantry(tmp_path)
    pantry.unpack(["cheese", "salsa", "salt", "ground beef"], DAY)
    clock(NEXT)
    pantry.unpack(["cheese"], NEXT)
    pantry.observe(["salsa"], NEXT)
    today = phone.runtime.personal.create({"kind": "dinner", "title": "Pasta"})["item"]
    assert phone("state").value()["yesterdayDinner"]["id"] == item["id"]
    body = review(item, made, leftovers)
    assert phone("apply", body).status == 200
    after = pantry.path.read_bytes()
    join(phone, "chris")
    state = phone("state", {"images": True}).value()
    assert state["yesterdayDinner"] is None
    assert state["meals"][str(NEXT)]["title"] == today["title"]
    assert state["pantry"]["made"] == []
    assert pantry.summary(DAY, [])["made"] == ([recipe_key(MEAL)] if made else [])
    assert state["pantry"]["items"]["cheese"] == "have"
    assert state["pantry"]["items"]["salsa"] == "list"
    assert state["pantry"]["items"]["salt"] == "have"
    assert state["pantry"]["items"]["ground beef"] == ("used" if made else "have")
    assert bool(state["pantry"]["idea"]) == leftovers
    if leftovers:
        idea = state["leftoverPick"]
        assert idea["title"] == "Enchilada rice bowls" and idea["image"]
        ref = dict(date=str(NEXT), option=6, generation=idea["generation"])
        recipe = phone("recipe", ref).value()
        assert recipe["ingredients"][0] == "8 leftover enchiladas"
        assert all("beans" not in line for line in recipe["ingredients"])
        assert Pantry(tmp_path).leftover_kind(NEXT, NEXT) == "enchiladas"
        assert pantry.leftover_kind(NEXT, NEXT + timedelta(days=1)) is None
    assert phone("apply", body).status == 200
    assert phone("apply", review(item, True, not leftovers)).status == 400
    assert pantry.path.read_bytes() == after
    assert not phone.runtime.recipe_mail.outbox.exists()
    assert not list(tmp_path.rglob("recipe-add-*.json"))


def test_late_answer_never_replaces_todays_leftovers(phone, clock, tmp_path):
    item = select(phone, clock)
    clock(NEXT)
    pantry = Pantry(tmp_path)
    pantry.made("d" * 24, ["2 cups turkey"], NEXT, True)
    assert phone("apply", review(item)).status == 200
    assert pantry.leftover_kind(NEXT, NEXT) == "turkey"
    assert phone("state").value()["pantry"]["made"] == ["d" * 24]


def test_same_day_confirmation_never_asks_again_including_consecutive_repeats(phone, clock, tmp_path):
    item = select(phone, clock)
    pantry = Pantry(tmp_path)
    pantry.made(recipe_key(MEAL), MEAL["ingredients"], DAY, False)
    clock(NEXT)
    assert phone("state").value()["yesterdayDinner"] is None
    pantry.made(recipe_key(MEAL), MEAL["ingredients"], NEXT, True)
    assert phone("state").value()["yesterdayDinner"] is None
    assert phone("apply", review(item)).status == 400


def test_custom_dinner_is_recognized_without_assuming_ingredients(phone, clock):
    item = phone.runtime.personal.create({"kind": "dinner", "title": "Secret family special"})["item"]
    clock(NEXT)
    assert phone("apply", review(item)).status == 200
    state = phone("state").value()
    assert state["pantry"]["items"] == {}
    assert "leftover portions" in state["leftoverPick"]["sides"]
    assert phone("apply", change("clear_idea", revision=state["pantry"]["revision"])).status == 200
    state = phone("state").value()
    assert state["pantry"]["idea"] is None and state["yesterdayDinner"] is None


@pytest.mark.parametrize("dish,kind", [("Beef enchiladas", "enchiladas"), ("Mushroom sliders", "meal")])
@pytest.mark.parametrize("late", [False, True])
def test_whole_dish_uses_legacy_compatible_storage_and_survives_clear(tmp_path, dish, kind, late):
    pantry = Pantry(tmp_path)
    key = "e" * 24
    selected = dict(title=dish, id="b" * 24, foods=[], key=key)
    pantry.unpack(["milk"], DAY)
    if late:
        assert pantry.review_dinner(selected, NEXT, True, True)
    else:
        pantry.made(key, [], DAY, True, title=dish)
    stored = json.loads(pantry.path.read_bytes())
    assert stored["leftovers"] is None and dish not in pantry.path.read_text()
    assert len(stored["made"]) <= 128
    assert all(len(k) in (24, 64) and v == str(DAY) for k, v in stored["made"].items())
    reopened = Pantry(tmp_path)
    reopened.unpack(["eggs"], NEXT)
    assert reopened.leftover_kind(NEXT, NEXT) == kind
    assert reopened.summary(NEXT, [])["made"] == []
    assert not reopened.needs_review(selected, NEXT)
    reopened.clear_idea(reopened.summary(NEXT, [])["revision"])
    assert not reopened.needs_review(selected, NEXT)
    assert reopened.leftover_kind(NEXT, NEXT) is None
    assert reopened.on_hand(NEXT) == ("eggs", "milk")


def test_whole_dish_pairings_rotate_and_stay_distinct():
    seen = set()
    for offset in range(7):
        day = NEXT + timedelta(days=offset)
        choice = leftover_recipe(day, "meal", set())
        assert recipe_key(choice)
        assert choice["title"] not in seen
        seen.add(choice["title"])
        assert leftover_recipe(day, "meal", {choice["title"].casefold()})["title"] != choice["title"]


def test_no_choice_means_no_prompt_and_old_action_cannot_target_the_wrong_meal(phone, clock):
    first = select(phone, clock)
    replacement = phone.runtime.personal.create(dict(kind="dinner", title="Roast turkey", request_id="new"))["item"]
    clock(NEXT)
    assert phone("apply", review(first)).status == 400
    assert phone("state").value()["yesterdayDinner"]["id"] == replacement["id"]
    assert phone("apply", review(replacement)).status == 200
    assert phone.router.companion.pantry.leftover_kind(NEXT, NEXT) == "turkey"
    assert phone("state").value()["pantry"]["items"] == {}
    clock(NEXT + timedelta(days=1))
    assert phone("state").value()["yesterdayDinner"] is None


@pytest.mark.parametrize("invalid", [dict(date=str(NEXT)), dict(dinner="0" * 24), dict(title="Turkey"),
                                     dict(made=1), dict(leftovers="yes"), dict(made=False, leftovers=True),
                                     dict(confirm=False), dict(foods=["eggs"])])
def test_untrusted_answers_rejected(phone, clock, invalid):
    item = select(phone, clock)
    clock(NEXT)
    assert phone("apply", review(item) | invalid).status == 400
    assert phone("state").value()["yesterdayDinner"]
    assert not phone.router.companion.pantry.path.exists()


@pytest.mark.parametrize("setting", [{"personal_enabled": False}, {"dinner_options_enabled": False},
                                    {"guest_mode": True}, {"demo": True}])
def test_private_mode_rechecked_on_write(phone, clock, setting):
    item = select(phone, clock)
    clock(NEXT)
    phone.runtime.config.update(setting)
    assert not phone("state").value().get("yesterdayDinner")
    assert phone("apply", review(item)).status in (400, 403)
