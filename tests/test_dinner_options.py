"""Private synthetic meal generation: no provider or household data required."""
import base64
import copy
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
import threading
from unittest.mock import Mock

from PIL import Image, PngImagePlugin
import pytest

from flightwall import dinner_options as meals
from flightwall.config import private_json
from flightwall.personal import PersonalError, PersonalStore


NOW = datetime(2026, 11, 1, 16, tzinfo=timezone.utc)  # 10 AM after Central DST change.
KEY = "sk-" + "fictional_only_" * 3


def recipes():
    return [{"number": n, "dessert": n == 4, "title": f"Synthetic meal {n}", "sides": "Rice" if n != 2 else "",
             "minutes": 30 if n < 4 else 55, "servings": 8,
             "ingredients": ["8 fictional portions"], "steps": ["Cook ingredients safely."]}
            for n in range(1, 5)]


def response(rows=None):
    return {"status": "completed", "output": [{"type": "message", "role": "assistant", "content": [
        {"type": "output_text", "text": json.dumps({"options": recipes() if rows is None else rows})}]}]}


def photo():
    image = Image.new("RGB", (512, 512))
    for box, color in zip(((0, 0, 256, 256), (256, 0, 512, 256), (0, 256, 256, 512), (256, 256, 512, 512)),
                          ("red", "green", "blue", "yellow")):
        image.paste(color, box)
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("PrivateExample", "must not survive sanitation")
    out = BytesIO()
    image.save(out, "PNG", pnginfo=metadata)
    return {"data": [{"b64_json": base64.b64encode(out.getvalue()).decode()}]}


def kids(now=NOW):
    return {"state": "home", "stale": False, "last_sync": now.isoformat(),
            "until": (now + timedelta(days=2)).isoformat()}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    config = {"demo": False, "timezone": "America/Chicago", "dinner_options_enabled": True,
              "personal_enabled": True, "dinner_options_monthly_limit_usd": 3,
              "dinner_options_servings": 8, "dinner_options_max_minutes": 60,
              "dinner_options_preferences": "Easy varied meals; optional spice.", "kids_stale_minutes": 30,
              "dinner_start": "14:30", "dinner_end": "19:00"}
    data = tmp_path / "data"
    data.mkdir()
    (data / "openai.key").write_text(KEY, encoding="ascii")
    personal = PersonalStore(data, lambda: config)
    feed = meals.DinnerOptions(data, lambda: config, personal)
    calls = Mock(side_effect=lambda path, *_: response() if path == "/v1/responses" else photo())
    monkeypatch.setattr(meals, "request_json", calls)
    monkeypatch.setattr(meals.time, "monotonic", lambda: 0)
    monkeypatch.setattr("flightwall.personal._now", lambda: NOW)
    return feed, config, calls, personal


@pytest.mark.parametrize("guest,expected", [(False, ["rice"]), (True, [])])
def test_meals_only_use_likely_pantry_staples_outside_guest_mode(setup, guest, expected):
    from flightwall.family_pantry import Pantry
    feed, config, calls, _ = setup
    Pantry(feed.data_dir).verify([["rice", True], ["milk", False]], 0, NOW.date())
    config["guest_mode"] = guest
    feed.poll(kids(), NOW)
    prompt = calls.call_args_list[0].args[2]["input"]
    assert '"likely_ingredients": ' + json.dumps(expected) in prompt


def test_ready_has_four_sanitized_images_safe_fields_and_private_recipe_detail(setup):
    feed, config, calls, _ = setup
    result = feed.poll(kids(), NOW)
    assert result["status"] == "ready" and len(result["generation"]) == 24
    assert len(result["options"]) == 4
    colors = [(255, 0, 0), (0, 128, 0), (0, 0, 255), (255, 255, 0)]
    for option, color in zip(result["options"], colors):
        assert set(option) == {"number", "title", "sides", "minutes", "image_data"} | (
            {"dessert"} if option["number"] == 4 else set())
        with Image.open(BytesIO(base64.b64decode(option["image_data"].split(",")[1]))) as image:
            assert image.size == (512, 512) and image.mode == "RGB"
            assert image.getpixel((128, 128)) == color and not image.info
    assert feed.status(NOW, include_recipes=True)["options"][0]["servings"] == 8
    assert feed.voice_context(NOW) == {"dinner_options_date": "2026-11-01", "dinner_options_generation": result["generation"]}
    assert calls.call_count == 2
    text = calls.call_args_list[0].args[2]
    assert text["model"] == "gpt-6.2-sol" and text["store"] is False and text["max_output_tokens"] == 4400
    assert text["reasoning"] == {"effort": "low"}
    assert text["text"]["format"]["strict"] is True
    assert config["dinner_options_preferences"] in text["input"]
    assert not {"kids", "calendar", "presence", "openai_enabled"}.intersection(text)
    image = calls.call_args_list[1].args[2]
    assert image["model"] == "gpt-image-2" and image["n"] == 1 and image["quality"] == "low"
    assert image["size"] == "1024x1024" and image["output_format"] == "png"
    assert "preferences" not in image["prompt"]
    usage = json.loads(feed.usage_path.read_text())
    assert usage["reserved_cents"] == 10 and len(usage["attempts"]) == 1


@pytest.mark.parametrize("returning", ["chris", "lisa"])
def test_both_away_defers_dinner_generation_until_an_adult_returns(setup, returning):
    feed, _, calls, _ = setup
    presence = {person: {"state": "away", "last_seen": NOW.isoformat(), "stale": False}
                for person in ("chris", "lisa")}
    feed.presence_getter = lambda now: presence
    assert feed.poll(kids(), NOW)["status"] == "paused_away"
    assert not feed.usage_path.exists() and not feed.path.exists()
    calls.assert_not_called()

    presence[returning]["state"] = "home"
    result = feed.poll(kids(), NOW)
    assert result["status"] == "ready"
    assert calls.call_count == 2
    presence[returning]["state"] = "away"
    assert feed.poll(kids(), NOW) == result
    assert calls.call_count == 2


def test_dinner_text_is_kept_if_both_adults_leave_before_photo_request(setup, monkeypatch):
    feed, _, calls, _ = setup
    initial = {"chris": {"state": "away", "last_seen": NOW.isoformat(), "stale": False},
               "lisa": {"state": "home", "last_seen": NOW.isoformat(), "stale": False}}
    left_at = NOW + timedelta(seconds=10)
    both_away = {**initial, "lisa": {"state": "away", "last_seen": left_at.isoformat(), "stale": False}}
    elapsed = 0
    monkeypatch.setattr(meals.time, "monotonic", lambda: elapsed)
    feed.presence_getter = lambda now: both_away if now >= left_at else initial

    def provider(path, *_):
        nonlocal elapsed
        assert path == "/v1/responses"
        elapsed = 15
        return response()

    calls.side_effect = provider
    result = feed.poll(kids(), NOW)
    assert result["status"] == "ready" and len(result["options"]) == 4
    assert all(option["image_data"] is None for option in result["options"])
    assert calls.call_count == 1
    assert json.loads(feed.usage_path.read_text())["reserved_cents"] == 10


def test_select_projects_saved_picture_and_notifies_only_after_creating_dinner(setup):
    feed, _, calls, _ = setup
    ready = feed.poll(kids(), NOW)
    chosen = {"option": 3, "date": ready["date"], "generation": ready["generation"], "request_id": "voice-request"}
    callback = Mock()
    result = feed.select(chosen, NOW, on_selected=callback)
    assert feed.picture_for(result["item"], NOW) == ready["options"][2]["image_data"]
    assert feed.picture_for(result["item"] | {"title": "Different menu"}, NOW) is None
    feed.select(chosen, NOW, on_selected=callback)
    callback.assert_called_once()
    assert callback.call_args.args[0]["ingredients"]
    assert calls.call_count == 2  # Reusing an existing image makes no provider call.
    feed.path.unlink()
    again = meals.DinnerOptions(feed.data_dir, feed.config_getter, feed.personal)
    assert again.picture_for(result["item"], NOW) == ready["options"][2]["image_data"]


def test_selected_picture_storage_failure_keeps_meal_and_recipe_callback_idempotent(setup, monkeypatch):
    feed, _, _, personal = setup
    ready = feed.poll(kids(), NOW)
    monkeypatch.setattr(feed, "_save_picture", Mock(side_effect=OSError("synthetic picture storage failure")))
    chosen = {"option": 3, "date": ready["date"], "generation": ready["generation"], "request_id": "picture-write-failure"}
    callback = Mock()
    result = feed.select(chosen, NOW, on_selected=callback)
    assert result["created"] is True and personal.list_items(NOW)[0]["title"] == "Synthetic meal 3"
    assert feed.select(chosen, NOW, on_selected=callback)["created"] is False
    callback.assert_called_once()


def test_retry_of_replaced_option_cannot_overwrite_current_meal_picture(setup):
    feed, _, _, _ = setup
    ready = feed.poll(kids(), NOW)
    first = {"option": 1, "date": ready["date"], "generation": ready["generation"], "request_id": "old-picture-choice"}
    second = first | {"option": 2, "request_id": "current-picture-choice"}
    old = feed.select(first, NOW)
    current = feed.select(second, NOW)
    path, = feed.picture_dir.glob("*.json")
    before = path.read_bytes()
    assert feed.select(first, NOW)["created"] is False
    assert path.read_bytes() == before
    assert feed.picture_for(current["item"], NOW) == ready["options"][1]["image_data"]
    assert feed._saved_picture(old["item"], feed.config_getter()) is None


def test_custom_dinner_picture_is_private_persistent_and_bound_to_exact_meal(setup):
    feed, config, calls, personal = setup
    item = personal.create({"kind": "dinner", "title": "Lasagna", "sides": "Italian garlic bread",
                            "ready_time": "18:45", "date": "2026-11-01"})["item"]
    original = calls.side_effect
    def provider(path, key, payload):
        usage = json.loads(feed.usage_path.read_text())
        assert usage["reserved_cents"] == 10 and len(usage["attempts"]) == 1
        assert next(iter(usage["attempts"])).startswith("photo|2026-11-01|")
        assert path == "/v1/images/generations"
        assert all(value not in payload["prompt"] for value in (config["dinner_options_preferences"], item["id"], item["start"]))
        assert "Lasagna" in payload["prompt"] and "Italian garlic bread" in payload["prompt"]
        return original(path, key, payload)
    calls.side_effect = provider
    assert feed.poll_picture(kids(), NOW)
    picture = feed.picture_for(item, NOW)
    with Image.open(BytesIO(base64.b64decode(picture.split(",")[1]))) as image:
        assert image.size == (512, 512) and image.mode == "RGB" and not image.info
    assert not feed.path.exists()
    record_path, = feed.picture_dir.glob("*.json")
    record = json.loads(record_path.read_text())
    assert set(record) == {"schema", "key", "image_data"}
    assert not any(value in record_path.read_text() for value in ("Lasagna", "Italian garlic bread", KEY))
    again = meals.DinnerOptions(feed.data_dir, lambda: config, personal)
    assert again.poll_picture(kids(), NOW) and calls.call_count == 1
    assert again.picture_for(item, NOW) == picture
    assert again.picture_for(item | {"sides": "Salad"}, NOW) is None
    assert again.picture_for(item | {"cancelled": True}, NOW) is None


def test_both_away_defers_custom_picture_without_blocking_manual_dinner(setup):
    feed, _, calls, personal = setup
    presence = {person: {"state": "away", "last_seen": NOW.isoformat(), "stale": False}
                for person in ("chris", "lisa")}
    feed.presence_getter = lambda now: presence
    item = personal.create({"kind": "dinner", "title": "Lasagna", "date": "2026-11-01"})["item"]
    assert not feed.poll_picture(kids(), NOW)
    assert not feed.usage_path.exists()
    assert personal.list_items(NOW) == [item] and feed.picture_for(item, NOW) is None
    calls.assert_not_called()

    presence["lisa"] = {"state": "unknown", "last_seen": None, "stale": True}
    assert feed.poll_picture(kids(), NOW)
    assert feed.picture_for(item, NOW)
    calls.assert_called_once()


@pytest.mark.parametrize("changes,kids_change", [
    ({"demo": True}, {}), ({"dinner_options_enabled": False}, {}),
    ({"personal_enabled": False}, {}), ({"guest_mode": True}, {}),
    ({"dinner_options_monthly_limit_usd": 0}, {}), ({}, {"state": "away"}),
    ({}, {"state": "unknown"}), ({}, {"stale": True}),
    ({}, {"last_sync": (NOW - timedelta(minutes=30)).isoformat()}),
])
def test_custom_picture_requires_generation_consent_budget_and_fresh_kids_home(setup, changes, kids_change):
    feed, config, calls, personal = setup
    personal.create({"kind": "dinner", "title": "Lasagna", "date": "2026-11-01"})
    config.update(changes)
    assert not feed.poll_picture(kids() | kids_change, NOW)
    calls.assert_not_called()
    assert not feed.usage_path.exists() and not feed.picture_dir.exists()


def test_custom_pictures_include_future_meals_and_skip_expired_meals(setup):
    feed, _, calls, personal = setup
    expired = personal.create({"kind": "dinner", "title": "Yesterday", "date": "2026-10-31"})["item"]
    tomorrow = personal.create({"kind": "dinner", "title": "Lasagna tomorrow", "date": "2026-11-02"})["item"]
    assert feed.poll_picture(kids(), NOW)
    assert calls.call_count == 1 and feed.picture_for(tomorrow, NOW)
    assert feed.picture_for(expired, NOW) is None


def test_changed_same_day_dish_or_sides_gets_a_new_picture_without_reusing_another_meal(setup):
    feed, _, calls, personal = setup
    first = personal.create({"kind": "dinner", "title": "Lasagna", "sides": "Garlic bread", "date": "2026-11-01"})["item"]
    assert feed.poll_picture(kids(), NOW)
    second = personal.create({"kind": "dinner", "title": "Lasagna", "sides": "Salad", "date": "2026-11-01"})["item"]
    assert feed.picture_for(second, NOW) is None
    assert feed.poll_picture(kids(), NOW)
    assert feed.picture_for(first, NOW) is None and feed.picture_for(second, NOW)
    usage = json.loads(feed.usage_path.read_text())
    assert usage["reserved_cents"] == 20 and len(usage["attempts"]) == 2 and calls.call_count == 2
    assert len(list(feed.picture_dir.glob("*.json"))) == 1


def test_failed_custom_picture_keeps_reservation_and_never_retries_after_restart(setup):
    feed, config, calls, personal = setup
    item = personal.create({"kind": "dinner", "title": "Lasagna", "date": "2026-11-01"})["item"]
    calls.side_effect = OSError("provider failure")
    assert not feed.poll_picture(kids(), NOW)
    again = meals.DinnerOptions(feed.data_dir, lambda: config, personal)
    again.poll_picture(kids(), NOW)
    assert calls.call_count == 1 and again.picture_for(item, NOW) is None
    assert json.loads(feed.usage_path.read_text())["reserved_cents"] == 10


def test_custom_picture_and_four_options_share_one_decimal_monthly_allowance(setup):
    feed, config, calls, personal = setup
    config["dinner_options_monthly_limit_usd"] = "0.10"
    feed.poll(kids(), NOW)
    item = personal.create({"kind": "dinner", "title": "Lasagna", "date": "2026-11-01"})["item"]
    assert not feed.poll_picture(kids(), NOW)
    assert calls.call_count == 2 and feed.picture_for(item, NOW) is None
    config["dinner_options_monthly_limit_usd"] = "0.20"
    assert feed.poll_picture(kids(), NOW)
    assert calls.call_count == 3 and feed.picture_for(item, NOW)
    usage = json.loads(feed.usage_path.read_text())
    assert usage["reserved_cents"] == 20 and "2026-11-01" in usage["attempts"]
    assert len(usage["attempts"]) == 2


@pytest.mark.parametrize("change", ["meal", "consent", "kids", "key"])
def test_custom_picture_revalidates_selection_consent_and_presence_after_provider(setup, change):
    feed, config, calls, personal = setup
    item = personal.create({"kind": "dinner", "title": "Lasagna", "date": "2026-11-01"})["item"]
    presence = kids()
    def provider(*_):
        if change == "meal":
            personal.create({"kind": "dinner", "title": "Tacos", "date": "2026-11-01"})
        elif change == "consent":
            config["dinner_options_enabled"] = False
        elif change == "kids":
            presence["state"] = "away"
        else:
            (feed.data_dir / "openai.key").write_text(KEY + "changed", encoding="ascii")
        return photo()
    calls.side_effect = provider
    assert not feed.poll_picture(presence, NOW)
    assert not feed.picture_dir.exists() and feed.picture_for(item, NOW) is None
    assert json.loads(feed.usage_path.read_text())["reserved_cents"] == 10


def test_concurrent_custom_picture_workers_share_the_persisted_attempt_reservation(setup):
    feed, config, calls, personal = setup
    personal.create({"kind": "dinner", "title": "Lasagna", "date": "2026-11-01"})
    entered, release = threading.Event(), threading.Event()
    def provider(*_):
        entered.set()
        assert release.wait(5)
        return photo()
    calls.side_effect = provider
    thread = threading.Thread(target=lambda: feed.poll_picture(kids(), NOW))
    thread.start()
    assert entered.wait(5)
    try:
        other = meals.DinnerOptions(feed.data_dir, lambda: config, personal)
        other.poll_picture(kids(), NOW)
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive() and calls.call_count == 1
    assert json.loads(feed.usage_path.read_text())["reserved_cents"] == 10


@pytest.mark.parametrize("changed,status", [({"demo": True}, "demo"), ({"demo": 0}, "demo"),
    ({"dinner_options_enabled": False}, "off"), ({"personal_enabled": False}, "off"),
    ({"dinner_options_monthly_limit_usd": 0}, "budget_limited"),
    ({"dinner_options_monthly_limit_usd": 10.01}, "unavailable"),
    ({"dinner_options_max_minutes": 44}, "unavailable"),
    ({"dinner_options_servings": True}, "unavailable")])
def test_disabled_or_invalid_never_calls_provider(setup, changed, status):
    feed, config, calls, _ = setup
    config.update(changed)
    assert feed.poll(kids(), NOW)["status"] == status
    assert not feed.usage_path.exists()
    calls.assert_not_called()


def test_dinner_allowance_increase_preserves_usage_and_stops_at_ten_dollars(setup):
    feed, config, calls, _ = setup
    config["dinner_options_monthly_limit_usd"] = 5
    usage = feed._usage(NOW)
    def reserve(start, end):
        for n in range(start, end):
            usage["attempts"][f"2026-11-01|pantry|{n:064x}"] = {
                "generation": f"{n:024x}", "at": NOW.isoformat(), "month": usage["month"]}
        usage["reserved_cents"] = end * meals.BATCH_CENTS
        private_json(feed.usage_path, usage)
    reserve(0, 50)
    assert feed.poll(kids(), NOW)["status"] == "budget_limited"
    calls.assert_not_called()
    config["dinner_options_monthly_limit_usd"] = 10
    assert feed._usage(NOW) == usage
    reserve(50, 99)
    assert feed.poll(kids(), NOW)["status"] == "ready"
    assert feed._usage(NOW)["reserved_cents"] == 1000
    tomorrow = NOW + timedelta(days=1)
    calls.reset_mock()
    assert feed.poll(kids(tomorrow), tomorrow)["status"] == "budget_limited"
    calls.assert_not_called()


def test_food_consent_is_independent_of_inspiration_consent(setup):
    feed, config, _, _ = setup
    config["openai_enabled"] = False
    assert feed.poll(kids(), NOW)["status"] == "ready"


@pytest.mark.parametrize("changed", [{"state": "away"}, {"stale": True}, {"last_sync": None},
    {"last_sync": (NOW - timedelta(minutes=30)).isoformat()},
    {"last_sync": (NOW + timedelta(seconds=1)).isoformat()}, {"until": NOW.isoformat()}, {"until": None}])
def test_requires_explicit_fresh_kids_home(setup, changed):
    feed, _, calls, _ = setup
    feed.poll(kids() | changed, NOW)
    calls.assert_not_called()
    assert not feed.path.exists()


@pytest.mark.parametrize("hour", [4, 19, 23])
def test_local_generation_window_is_end_exclusive(setup, hour):
    feed, _, calls, _ = setup
    now = NOW.replace(hour=hour + 6) if hour < 18 else NOW.replace(hour=hour - 18) + timedelta(days=1)
    feed.poll(kids(now), now)
    calls.assert_not_called()


def test_first_launch_status_is_read_only_and_does_not_create_directory(tmp_path):
    data = tmp_path / "absent"
    config = {"demo": True}
    feed = meals.DinnerOptions(data, lambda: config, PersonalStore(data, lambda: config))
    assert feed.status(NOW)["status"] == "demo" and not data.exists()
    config.update(demo=False, dinner_options_enabled=True, dinner_options_monthly_limit_usd=3)
    assert feed.status(NOW)["status"] == "unconfigured" and not data.exists()


def test_missing_key_does_not_reserve_or_attempt(setup):
    feed, _, calls, _ = setup
    (feed.data_dir / "openai.key").unlink()
    feed.poll(kids(), NOW)
    assert feed.status(NOW)["status"] == "unconfigured"
    assert not feed.path.exists() and not feed.usage_path.exists()
    calls.assert_not_called()


def test_failed_attempt_is_reserved_once_even_after_restart(setup):
    feed, config, calls, personal = setup
    calls.side_effect = OSError("synthetic provider failure must never be exposed")
    assert feed.poll(kids(), NOW)["status"] == "failed"
    again = meals.DinnerOptions(feed.data_dir, lambda: config, personal)
    assert again.poll(kids(), NOW)["status"] == "failed"
    assert calls.call_count == 1
    assert json.loads(feed.usage_path.read_text())["reserved_cents"] == 10
    assert "provider failure" not in json.dumps(again.status(NOW))


def test_image_failure_keeps_honest_text_options(setup):
    feed, _, calls, _ = setup
    calls.side_effect = [response(), OSError("unavailable")]
    result = feed.poll(kids(), NOW)
    assert result["status"] == "ready" and all(item["image_data"] is None for item in result["options"])


@pytest.mark.parametrize("response_value", [{"status": "incomplete", "output": []},
    {"status": "completed", "output": [{"type": "message", "role": "assistant", "content": [{"type": "refusal", "refusal": "No"}]}]},
    {"status": "completed", "output": [{"type": "function_call"}]}])
def test_incomplete_refusal_or_tool_output_is_failed_without_image_call(setup, response_value):
    feed, _, calls, _ = setup
    calls.side_effect = None
    calls.return_value = response_value
    assert feed.poll(kids(), NOW)["status"] == "failed" and calls.call_count == 1


@pytest.mark.parametrize("mutation", [lambda rows: rows.pop(), lambda rows: rows[0].update(title="<b>Unsafe</b>"),
    lambda rows: rows[1].update(title=rows[0]["title"].upper()), lambda rows: rows[3].update(minutes=19),
    lambda rows: rows[3].update(dessert=False), lambda rows: rows[2].update(dessert=True),
    lambda rows: rows[0].update(minutes=46), lambda rows: rows[0].update(servings=7),
    lambda rows: rows[0].update(extra="not allowed"), lambda rows: rows[0].update(number=True)])
def test_model_recipe_schema_is_validated_beyond_provider_schema(mutation):
    rows = recipes()
    mutation(rows)
    with pytest.raises(ValueError):
        meals.parse_text(response(rows), 8, 60)


def test_decimal_allowance_is_reserved_before_call_and_next_day_is_limited(setup):
    feed, config, calls, _ = setup
    config["dinner_options_monthly_limit_usd"] = "0.10"
    original = calls.side_effect
    def verify(path, key, payload):
        assert json.loads(feed.usage_path.read_text())["reserved_cents"] == 10
        return original(path, key, payload)
    calls.side_effect = verify
    assert feed.poll(kids(), NOW)["status"] == "ready"
    tomorrow = NOW + timedelta(days=1)
    assert feed.poll(kids(tomorrow), tomorrow)["status"] == "budget_limited"
    assert calls.call_count == 2


def test_utc_month_rollover_resets_reservation_but_retains_daily_history(setup):
    feed, config, calls, _ = setup
    config["dinner_options_monthly_limit_usd"] = .10
    before = datetime(2026, 10, 31, 16, tzinfo=timezone.utc)
    assert feed.poll(kids(before), before)["status"] == "ready"
    calls.side_effect = [response([dict(row, title="New " + row["title"]) for row in recipes()]), photo()]
    assert feed.poll(kids(), NOW)["status"] == "ready"
    usage = json.loads(feed.usage_path.read_text())
    assert usage["month"] == "2026-11" and usage["reserved_cents"] == 10 and len(usage["attempts"]) == 2
    assert calls.call_count == 4


def test_recent_meals_survive_restart_block_renamed_case_and_use_no_second_image(setup):
    feed, config, calls, personal = setup
    config["guest_mode"] = False
    assert feed.poll(kids(), NOW)["status"] == "ready"
    tomorrow = NOW + timedelta(days=1)
    fresh = meals.DinnerOptions(feed.data_dir, lambda: config, personal)
    repeated = [dict(row, title="New " + row["title"]) for row in recipes()]
    repeated[1]["title"] = "SYNTHETIC-meal 1!"
    calls.side_effect = [response(repeated)]
    assert fresh.poll(kids(tomorrow), tomorrow)["status"] == "failed"
    assert calls.call_count == 3 and calls.call_args.args[0] == "/v1/responses"
    prompt = calls.call_args.args[2]["input"]
    assert "Synthetic meal 1" in prompt and "8 fictional portions" not in prompt
    assert "Crispy mozzarella pita pizzas" in prompt
    assert len(fresh.companion_dinner_options(tomorrow, tomorrow.date())["options"]) == 4
    assert fresh.poll(kids(tomorrow), tomorrow)["status"] == "failed"
    assert calls.call_count == 3


def test_sixty_title_history_recycles_oldest_batch_only(setup):
    feed, config, calls, _ = setup
    titles = [f"Previous {i}" for i in range(60)]
    private_json(feed.recent_path, titles)
    assert feed.poll(kids(), NOW)["status"] == "ready"
    assert json.loads(feed.recent_path.read_text()) == titles[4:] + [r["title"] for r in recipes()]
    tomorrow = NOW + timedelta(days=1)
    calls.side_effect = [response([dict(row, title=titles[i]) for i, row in enumerate(recipes())]), photo()]
    assert feed.poll(kids(tomorrow), tomorrow)["status"] == "ready"
    assert len(json.loads(feed.recent_path.read_text())) == 60
    with pytest.raises(ValueError):
        meals._check_variety([{"title": "Crispy mozzarella pita pizzas"}], [])


@pytest.mark.parametrize("new_cap", [0, 3])
def test_in_flight_batch_cannot_cross_utc_reservation_month(setup, monkeypatch, new_cap):
    feed, config, calls, _ = setup
    before = datetime(2026, 11, 30, 23, 59, 59, tzinfo=timezone.utc)  # Still 6 PM Central.
    elapsed = [0]
    monkeypatch.setattr(meals.time, "monotonic", lambda: elapsed[0])
    def provider(*_):
        elapsed[0] = 2
        config["dinner_options_monthly_limit_usd"] = new_cap
        return response()
    calls.side_effect = provider
    result = feed.poll(kids(before), before)
    assert result["status"] == "failed" and calls.call_count == 1
    assert json.loads(feed.path.read_text())["status"] == "failed"
    assert json.loads(feed.usage_path.read_text())["month"] == "2026-11"


@pytest.mark.parametrize("change", [lambda value: value.update(reserved_cents=0),
    lambda value: value.update(month="2027-01"),
    lambda value: next(iter(value["attempts"].values())).update(at=(NOW + timedelta(days=1)).isoformat())])
def test_tampered_or_future_allowance_fails_closed(setup, change):
    feed, _, calls, _ = setup
    feed.poll(kids(), NOW)
    usage = json.loads(feed.usage_path.read_text())
    change(usage)
    private_json(feed.usage_path, usage)
    assert feed.status(NOW)["status"] == "unavailable"
    feed.poll(kids(), NOW)
    assert calls.call_count == 2


@pytest.mark.parametrize("changed", [{"demo": True}, {"dinner_options_enabled": False},
    {"personal_enabled": False}, {"dinner_options_monthly_limit_usd": 0}])
def test_consent_or_allowance_revoked_after_text_stops_image_and_commit(setup, changed):
    feed, config, calls, _ = setup
    def revoke(*_):
        config.update(changed)
        return response()
    calls.side_effect = revoke
    feed.poll(kids(), NOW)
    assert calls.call_count == 1
    assert json.loads(feed.path.read_text())["status"] == "failed"
    assert json.loads(feed.usage_path.read_text())["reserved_cents"] == 10


def test_key_rotation_after_text_prevents_image_and_commit(setup):
    feed, _, calls, _ = setup
    def rotate(*_):
        (feed.data_dir / "openai.key").write_text(KEY + "changed", encoding="ascii")
        return response()
    calls.side_effect = rotate
    assert feed.poll(kids(), NOW)["status"] == "failed" and calls.call_count == 1


def test_revocation_during_image_still_discards_result(setup):
    feed, config, calls, _ = setup
    def provider(path, *_):
        if path == "/v1/responses":
            return response()
        config["demo"] = True
        return photo()
    calls.side_effect = provider
    assert feed.poll(kids(), NOW)["status"] == "demo"
    assert json.loads(feed.path.read_text())["status"] == "failed"


def test_existing_actual_today_meal_prevents_generation_even_before_display_window(setup):
    feed, _, calls, personal = setup
    personal.create({"kind": "dinner", "title": "Already decided", "date": "2026-11-01"})
    feed.poll(kids(), NOW)
    calls.assert_not_called()


def test_poll_concurrency_reserves_one_batch(setup):
    feed, _, calls, _ = setup
    entered, release = threading.Event(), threading.Event()
    def provider(path, *_):
        if path == "/v1/responses":
            entered.set()
            assert release.wait(5)
            return response()
        return photo()
    calls.side_effect = provider
    thread = threading.Thread(target=lambda: feed.poll(kids(), NOW))
    thread.start()
    assert entered.wait(5)
    try:
        assert feed.poll(kids(), NOW)["status"] == "generating"
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive() and calls.call_count == 2


def test_cached_status_is_read_only_avoids_repeat_image_validation_and_returns_copy(setup, monkeypatch):
    feed, _, _, _ = setup
    feed.poll(kids(), NOW)
    validator = Mock(wraps=meals._thumbnail)
    monkeypatch.setattr(meals, "_thumbnail", validator)
    before = {path.name: path.stat().st_mtime_ns for path in feed.data_dir.iterdir()}
    result = feed.status(NOW)
    result["options"][0]["title"] = "caller mutation"
    assert feed.status(NOW)["options"][0]["title"] == "Synthetic meal 1"
    assert {path.name: path.stat().st_mtime_ns for path in feed.data_dir.iterdir()} == before
    validator.assert_not_called()
    document = json.loads(feed.path.read_text())
    document["options"][0]["title"] = "New stored meal"
    private_json(feed.path, document)
    assert feed.status(NOW)["options"][0]["title"] == "New stored meal"
    assert validator.call_count == 4


def test_corrupted_recursive_cache_cannot_break_status_or_start_paid_call(setup):
    feed, _, calls, _ = setup
    feed.path.write_text("[" * 2000 + "0" + "]" * 2000)
    assert feed.status(NOW)["status"] == "unavailable"
    assert feed.poll(kids(), NOW)["status"] == "unavailable"
    calls.assert_not_called()


def test_recursive_provider_payload_fails_attempt_instead_of_remaining_generating(setup):
    feed, _, calls, _ = setup
    calls.side_effect = RecursionError("synthetic nested provider JSON")
    assert feed.poll(kids(), NOW)["status"] == "failed"
    assert calls.call_count == 1


def test_corrupt_cached_photo_bomb_is_a_bounded_status_failure(setup, monkeypatch):
    feed, config, _, personal = setup
    feed.poll(kids(), NOW)
    fresh = meals.DinnerOptions(feed.data_dir, lambda: config, personal)
    monkeypatch.setattr(meals.Image, "open", Mock(side_effect=Image.DecompressionBombError("synthetic oversized photo")))
    assert fresh.status(NOW)["status"] == "unavailable"


def test_select_binds_actual_saved_fields_deduplicates_and_replaces_same_day(setup):
    feed, _, calls, personal = setup
    result = feed.poll(kids(), NOW)
    payload = {"option": 3, "date": result["date"], "generation": result["generation"], "request_id": "synthetic-choice"}
    first = feed.select(payload, NOW)
    replay = feed.select(payload, NOW)
    assert first["item"]["title"] == "Synthetic meal 3" and first["item"]["sides"] == "Rice"
    assert replay["created"] is False and len(personal.list_items(NOW)) == 1
    with pytest.raises(PersonalError):
        feed.select(payload | {"option": 2}, NOW)
    second = feed.select(payload | {"option": 2, "request_id": "synthetic-new-choice"}, NOW)
    assert second["item"]["title"] == "Synthetic meal 2" and "sides" not in second["item"]
    assert len(personal.list_items(NOW)) == 1 and calls.call_count == 2


@pytest.mark.parametrize("number", range(1, 5))
def test_select_each_displayed_title_preserves_recipe_and_numeric_retry_identity(setup, number):
    feed, _, calls, personal = setup
    result = feed.poll(kids(), NOW)
    option = result["options"][number - 1]
    payload = {"title": f"  SYNTHETIC\u2014MEAL {number}!  ", "date": result["date"],
               "generation": result["generation"], "request_id": f"title-choice-{number}"}
    first = feed.select(payload, NOW)
    assert first["item"]["title"] == option["title"]
    assert first["item"].get("sides", "") == option["sides"]
    numeric = {key: value for key, value in payload.items() if key != "title"} | {"option": number}
    replay = feed.select(numeric, NOW)
    assert replay["created"] is False and replay["item"]["id"] == first["item"]["id"]
    assert len(personal.list_items(NOW)) == (0 if number == 4 else 1) and calls.call_count == 2
    if number == 4:
        assert first["item"]["dessert"] is True
        assert feed.planner.summary(NOW.date())["desserts"][result["date"]]["title"] == option["title"]


def test_title_selection_normalizes_unicode_typography_without_changing_saved_title(setup):
    feed, _, calls, _ = setup
    rows = recipes()
    rows[1]["title"] = "Cr\u00e8me-fra\u00eeche chicken"
    rows[1]["sides"] = "Roasted carrots"
    calls.side_effect = lambda path, *_: response(rows) if path == "/v1/responses" else photo()
    result = feed.poll(kids(), NOW)
    chosen = feed.select({"title": "  CR\u00c8ME  FRA\u00ceCHE, CHICKEN! ", "date": result["date"],
                          "generation": result["generation"], "request_id": "unicode-title"}, NOW)
    assert chosen["item"]["title"] == rows[1]["title"]
    assert chosen["item"]["sides"] == rows[1]["sides"]


def test_ambiguous_normalized_titles_require_a_number_without_writing(setup):
    feed, _, calls, personal = setup
    result = feed.poll(kids(), NOW)
    # New menus reject punctuation-only differences. Existing cached
    # menus must still require a number for an ambiguous spoken title.
    document = json.loads(feed.path.read_text())
    document["options"][0]["title"], document["options"][1]["title"] = "Chicken-rice", "Chicken rice"
    private_json(feed.path, document)
    assert result["status"] == "ready"
    with pytest.raises(PersonalError, match="select menu and the displayed number"):
        feed.select({"title": "CHICKEN, RICE", "date": result["date"],
                     "generation": result["generation"], "request_id": "ambiguous-title"}, NOW)
    assert personal.list_items(NOW) == []
    assert calls.call_count == 2


@pytest.mark.parametrize("title", ["Chicken meal that is not displayed", "Synthetic meal", "", " !? ",
                                    "X" * 161, "Synthetic\nmeal 1", "<Synthetic meal 1>", 3, None])
def test_title_selection_refuses_unmatched_partial_or_malformed_titles(setup, title):
    feed, _, calls, personal = setup
    result = feed.poll(kids(), NOW)
    with pytest.raises(PersonalError):
        feed.select({"title": title, "date": result["date"], "generation": result["generation"],
                     "request_id": "unmatched-title"}, NOW)
    assert personal.list_items(NOW) == [] and calls.call_count == 2


@pytest.mark.parametrize("changed", [{"date": "2026-10-31"}, {"generation": "f" * 24},
                                     {"option": 2}, {"request_id": ""}])
def test_title_selection_refuses_stale_set_or_multiple_selectors_without_writing(setup, changed):
    feed, _, calls, personal = setup
    result = feed.poll(kids(), NOW)
    payload = {"title": result["options"][0]["title"], "date": result["date"],
               "generation": result["generation"], "request_id": "stale-title"}
    with pytest.raises(PersonalError):
        feed.select(payload | changed, NOW)
    assert personal.list_items(NOW) == [] and calls.call_count == 2


@pytest.mark.parametrize("changed", [{"title": "forged"}, {"generation": "f" * 24}, {"date": "2026-10-31"},
    {"option": True}, {"option": 5}, {"request_id": ""}])
def test_selection_rejects_forged_stale_or_malformed_request(setup, changed):
    feed, _, _, personal = setup
    result = feed.poll(kids(), NOW)
    payload = {"option": 1, "date": result["date"], "generation": result["generation"], "request_id": "test"}
    with pytest.raises(PersonalError):
        feed.select(payload | changed, NOW)
    assert personal.list_items(NOW) == []


def test_selection_and_voice_context_close_at_7pm(setup):
    feed, _, _, _ = setup
    result = feed.poll(kids(), NOW)
    later = datetime(2026, 11, 2, 1, tzinfo=timezone.utc)
    assert feed.voice_context(later) == {}
    with pytest.raises(PersonalError):
        feed.select({"option": 1, "date": result["date"], "generation": result["generation"], "request_id": "late"}, later)


@pytest.mark.parametrize("bad", [{"data": [{"url": "https://untrusted.example/photo"}]}, {"data": []},
    {"data": [{"b64_json": "not base64"}]}])
def test_photo_url_or_invalid_payload_is_never_fetched(bad):
    with pytest.raises(ValueError):
        meals.parse_photos(bad)


def test_http_transport_uses_fixed_url_no_proxy_or_redirect_and_bounded_read(monkeypatch):
    class Reply:
        headers = {}
        def geturl(self): return "https://api.openai.com/v1/responses"
        def read(self, limit):
            assert limit == 256001
            return b'{"status":"completed"}'
        def __enter__(self): return self
        def __exit__(self, *_): pass
    opener = Mock()
    opener.open.return_value = Reply()
    builder = Mock(return_value=opener)
    monkeypatch.setattr(meals.urllib.request, "build_opener", builder)
    assert meals.request_json("/v1/responses", KEY, {}) == {"status": "completed"}
    assert builder.call_args.args[0].proxies == {}
    assert builder.call_args.args[1].redirect_request(None) is None
    request = opener.open.call_args.args[0]
    assert request.full_url == "https://api.openai.com/v1/responses"
    assert request.get_header("Authorization") == "Bearer " + KEY
    assert opener.open.call_args.kwargs["timeout"] == 45
    with pytest.raises(ValueError):
        meals.request_json("https://evil.invalid", KEY, {})
    Reply.geturl = lambda self: "https://evil.invalid/redirect"
    with pytest.raises(ValueError):
        meals.request_json("/v1/responses", KEY, {})
