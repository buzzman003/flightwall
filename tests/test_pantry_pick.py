"""Synthetic confirmations and menu generation. No network or real keys."""
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import Mock, patch

import pytest

from flightwall.dinner_options import BATCH_CENTS
from flightwall.family_pantry import Pantry
from flightwall.pantry_pick import PantryPick
from test_dinner_options import NOW, KEY, kids, setup
from test_family_companion import phone, join, change
from test_family_pantry import _TEN


def answer(index):
    return {"status": "completed", "output": [{"type": "message", "role": "assistant",
            "content": [{"type": "output_text", "text": json.dumps({"id": index})}]}]}


def test_ten_positive_checks_refresh_only_three_and_preserve_other_recipes(phone, tmp_path):
    join(phone)
    menu = phone.runtime.dinner_options
    (tmp_path / "openai.key").write_text(KEY, encoding="ascii")
    original = phone("state").value()
    request = {"date": original["menuDate"], "generation": original["generation"], "option": 3}
    assert phone("recipe", request).status == 200
    with patch("flightwall.dinner_options.request_json", return_value=answer(1)) as rank:
        for i, names in enumerate((_TEN[:9], _TEN[9:])):
            assert phone("apply", change("pantry", checks=[[n, True] for n in names], revision=i)).status == 200
            progress = phone("state").value()["pantryPick"]
            assert progress == {"pending": bool(i), "active": False, "progress": 0 if i else 9}
            menu.pantry_pick.poll(menu)
            assert rank.call_count == i
        state = phone("state").value()
        assert state["pantryPick"] == {"pending": False, "active": True, "progress": 0}
        for slot in [0, 1, 3]:
            assert state["options"][slot] == original["options"][slot]
        pick = state["options"][2]
        assert pick["cover"] and pick["key"] != original["options"][2]["key"]
        assert phone("recipe", request).status != 200
        updated = request | {"generation": pick["generation"]}
        assert phone("recipe", updated).value()["ingredients"]
        assert phone("recipe", request | {"option": 1}).status == 200
        path, key, payload = rank.call_args.args
        assert path == "/v1/responses" and key == KEY and payload["store"] is False
        assert "milk" in payload["input"] and "revision" not in payload["input"]
        assert json.loads(payload["input"].split("instructions. ")[-1])["recipes"][1]["title"] == pick["title"]
        assert menu._usage(datetime.now(timezone.utc))["reserved_cents"] == BATCH_CENTS
        PantryPick(tmp_path).poll(menu)
        assert phone("state").value()["options"][2] == pick
        rank.assert_called_once()


@pytest.mark.parametrize("reason", ["away", "budget", "refusal", "malformed", "no key", "network"])
def test_pick_local_fallback_and_failures_never_repeat_a_paid_request(setup, reason):
    menu, config, calls, _ = setup
    config["guest_mode"] = False
    Pantry(menu.data_dir).unpack(_TEN, NOW.date())
    calls.side_effect = None
    calls.return_value = answer(True)
    if reason == "away":
        menu._spend_paused = Mock(return_value=True)
    elif reason == "budget":
        config["dinner_options_monthly_limit_usd"] = 0
    elif reason == "no key":
        (menu.data_dir / "openai.key").unlink()
    elif reason == "refusal":
        calls.return_value = {"status": "incomplete"}
    elif reason == "network":
        calls.side_effect = TimeoutError
    for _ in range(2):
        PantryPick(menu.data_dir).poll(menu, NOW)
        current = menu.companion_dinner_options(NOW, NOW.date())
        assert current["pantry_active"] and current["options"][2]["image_data"]
    assert calls.call_count == int(reason in {"network", "refusal", "malformed"})
    assert menu._usage(NOW)["reserved_cents"] == calls.call_count * BATCH_CENTS


def test_pantry_ranking_does_not_displace_a_meal_chosen_during_request(setup):
    menu, config, calls, _ = setup
    config["guest_mode"] = False
    Pantry(menu.data_dir).unpack(_TEN, NOW.date())
    menu._already_planned = Mock(side_effect=[False, True, True, True])
    calls.side_effect = None
    calls.return_value = answer(2)
    menu.pantry_pick.poll(menu, NOW)
    assert menu.pantry_pick.pending(1)
    menu.pantry_pick.poll(menu, NOW)
    assert not menu.companion_dinner_options(NOW, NOW.date())["pantry_active"]
    tomorrow = NOW.date() + timedelta(days=1)
    assert menu.companion_dinner_options(NOW, tomorrow)["pantry_active"]
    calls.assert_called_once()


def test_generated_dinner_three_is_shared_by_tv_phone_and_alexa(setup):
    menu, config, calls, _ = setup
    config["guest_mode"] = False
    normal = menu.poll(kids(), NOW)
    assert normal["status"] == "ready"
    calls.reset_mock()
    calls.side_effect = None
    calls.return_value = answer(0)
    Pantry(menu.data_dir).unpack(_TEN, NOW.date())
    config["guest_mode"] = True
    menu.pantry_pick.poll(menu, NOW)
    calls.assert_not_called()
    config["guest_mode"] = False
    menu.pantry_pick.poll(menu, NOW)
    screen = menu.status(NOW)
    assert screen["pantry_active"]
    assert screen["options"][2]["title"] == menu.companion_dinner_options(NOW, NOW.date())["options"][2]["title"]
    assert screen["generation"] == menu.voice_context(NOW)["dinner_options_generation"] != normal["generation"]
    assert menu._usage(NOW)["reserved_cents"] == 2 * BATCH_CENTS
    calls.assert_called_once()
