"""Synthetic slot-three overrides with no household state or external services."""
from datetime import timedelta
from unittest.mock import Mock

import pytest

from flightwall.dinner_options import _cookbook_image, family_recipes
from flightwall.family_planner import recipe_key
from flightwall.household_policy import _valid_dinner_rows
from flightwall.personal import PersonalError
from test_dinner_options import NOW, kids, setup


DAY = NOW.date()
TOKEN = "cab" * 8


def replace(feed, target=DAY, *, token=TOKEN):
    option = family_recipes(target + timedelta(days=1))[2] | {"generation": token, "image_data": None}

    def apply(day, rows):
        return ([*rows[:2], option, rows[3]], True) if day == target else (rows, False)

    feed.pantry_pick.apply = Mock(side_effect=apply)
    return option


def selection(menu, number, *, token=None):
    return {"date": menu["date"], "generation": token or menu["generation"],
            "option": number, "request_id": f"select-{number}"}


def test_override_binds_speech_but_preserves_other_receipts_and_private_fields(setup):
    feed, config, calls, _ = setup
    config["guest_mode"] = False
    prior = feed.poll(kids(), NOW)
    original = feed.companion_dinner_options(NOW, DAY)
    before = feed.path.read_bytes(), feed.usage_path.read_bytes()
    pick = replace(feed)
    tv = feed.status(NOW)
    phone = feed.companion_dinner_options(NOW, DAY)
    voice = feed.voice_context(NOW)
    assert tv["pantry_active"] and phone["pantry_active"]
    assert _valid_dinner_rows(tv["options"])
    assert tv["generation"] == voice["dinner_options_generation"] != prior["generation"]
    assert phone["generation"] == original["generation"] == feed.status(NOW, True)["base_generation"]
    for index in (0, 1, 3):
        assert phone["options"][index] == original["options"][index]
        assert tv["options"][index] == prior["options"][index]
    assert phone["options"][2]["generation"] == TOKEN
    assert tv["options"][2]["title"] == pick["title"]
    assert tv["options"][2]["image_data"] == _cookbook_image(pick["title"])
    assert tv["options"][2]["image_data"]
    assert "generation" not in tv["options"][2] and "ingredients" not in tv["options"][2]
    assert before == (feed.path.read_bytes(), feed.usage_path.read_bytes())
    assert calls.call_count == 2
    with pytest.raises(PersonalError):
        feed.select(selection(prior, 3), NOW)
    with pytest.raises(PersonalError):
        feed.select(selection(original, 3), NOW, companion=True)
    with pytest.raises(PersonalError):
        feed.select(selection(phone, 3, token=TOKEN), NOW)
    queued = Mock()
    feed.select(selection(original, 1), NOW, companion=True, on_selected=queued)
    assert queued.call_args.args[2] == original["generation"]
    queued.reset_mock()
    result = feed.select(selection(tv, 3), NOW, on_selected=queued)
    assert result["item"]["title"] == pick["title"]
    assert queued.call_args.args[2] == TOKEN
    assert "generation" not in queued.call_args.args[0]
    replay = Mock()
    feed.select(selection(tv, 3), NOW, on_selected=queued, on_replay=replay)
    queued.assert_called_once()
    assert replay.call_args.args[2] == TOKEN
    replace(feed, token="d"*24)
    assert feed.picture_for(result["item"], NOW) == tv["options"][2]["image_data"]
    assert feed.status(NOW)["generation"] != tv["generation"]


def test_local_override_survives_dawn_without_offline_voice_or_new_paid_requests(setup):
    feed, config, calls, _ = setup
    config["guest_mode"] = False
    target = DAY + timedelta(days=1)
    today = feed.companion_dinner_options(NOW, DAY)
    original = feed.companion_dinner_options(NOW, target)
    pick = replace(feed, target)
    menu = feed.companion_dinner_options(NOW, target, preview=True)
    assert menu["source"] == "local" and menu["pantry_active"]
    assert menu["generation"] == original["generation"]
    assert feed.companion_dinner_options(NOW, DAY) == today
    assert feed.companion_dinner_options(NOW + timedelta(days=1), target) == menu
    assert feed.voice_context(NOW + timedelta(days=1)) == {}
    assert menu["options"][2]["title"] == pick["title"]
    assert menu["options"][2]["generation"] == TOKEN
    with pytest.raises(PersonalError):
        feed.select(selection(original, 3), NOW, companion=True)
    queued = Mock()
    result = feed.select(selection(menu, 3, token=TOKEN), NOW, companion=True, on_selected=queued)
    assert result["item"]["title"] == pick["title"] and queued.call_args.args[2] == TOKEN
    calls.assert_not_called()
    assert not feed.path.exists() and not feed.usage_path.exists()


def test_planner_keeps_frozen_recipe_and_extras_use_effective_options(setup):
    feed, config, _, _ = setup
    config["guest_mode"] = False
    feed.poll(kids(), NOW)
    original = feed.companion_dinner_options(NOW, DAY)["options"][2]
    feed.planner.save(original, DAY, day=DAY, favorite=True)
    replace(feed)
    pick = feed.companion_dinner_options(NOW, DAY)["options"][2]
    identity = recipe_key(pick)
    feed.planner.save(pick, DAY, favorite=True)
    saved = feed.planner.get(identity, DAY)
    assert "generation" not in saved and saved["image_data"] == pick["image_data"]
    assert recipe_key(saved) == identity
    assert feed.planner.summary(DAY)["week"][str(DAY)]["key"] == recipe_key(original)
    menu = feed.companion_dinner_options(NOW, DAY)
    assert menu["extras"][0]["title"] == original["title"]
    queued = Mock()
    feed.select({"saved": identity, "date": str(DAY), "request_id": "saved-pick"}, NOW,
                companion=True, on_selected=queued)
    assert queued.call_args.args[2] == TOKEN
    feed.pantry_pick.apply = Mock(side_effect=ValueError("damaged optional snapshot"))
    assert feed.companion_dinner_options(NOW, DAY)["options"][2] == original
    assert feed.planner.get(identity, DAY) == saved


def test_guest_and_demo_do_not_read_private_pick(setup):
    feed, config, _, _ = setup
    config["guest_mode"] = False
    original = feed.poll(kids(), NOW)
    replace(feed)
    config["guest_mode"] = True
    assert feed.status(NOW)["options"] == original["options"]
    assert not feed.companion_dinner_options(NOW, DAY)["options"]
    config.update(guest_mode=False, demo=True)
    assert not feed.status(NOW)["options"]
    feed.pantry_pick.apply.assert_not_called()
