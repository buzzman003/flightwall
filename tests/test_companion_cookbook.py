"""Synthetic local cookbook, planner boundaries and recipe delivery."""
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import Mock

import pytest

from flightwall import dinner_options as meals
from flightwall.backend import Runtime
from flightwall.config import private_json
from flightwall.personal import PersonalError, dinner_meal_date


NOW = datetime(2026, 12, 14, 2, tzinfo=timezone.utc)  # 20:00 on Dec 13 in Central time.
TOMORROW = NOW.date()
TODAY = TOMORROW - timedelta(days=1)


@pytest.fixture
def board(tmp_path, monkeypatch):
    runtime = Runtime(tmp_path, tmp_path / "bin")
    runtime.config.update({"demo": False, "guest_mode": False, "personal_enabled": True,
                           "timezone": "America/Chicago", "dinner_options_enabled": True,
                           "dinner_options_monthly_limit_usd": 5})
    monkeypatch.setattr("flightwall.personal._now", lambda: NOW)
    original = meals._now
    monkeypatch.setattr(meals, "_now", lambda value=None: original(value or NOW))
    monkeypatch.setattr(meals, "request_json", Mock(side_effect=AssertionError("unexpected model call")))
    return runtime


def selection(menu, number=2):
    return {"option": number, "date": menu["date"], "generation": menu["generation"],
            "request_id": "family-synthetic"}


def test_cookbook_rotates_and_preserves_tomorrow_choices_at_midnight(board):
    feed = board.dinner_options
    titles, desserts = [], []
    previous = set()
    for i in range(27):
        now = NOW + timedelta(days=i)
        day = TOMORROW + timedelta(days=i)
        menu = feed.companion_dinner_options(now, day)
        assert menu["status"] == "ready" and menu["source"] == "local"
        assert menu == feed.companion_dinner_options(now + timedelta(hours=4), day)
        options = menu["options"]
        assert len(options) == 4 and [row["number"] for row in options] == [1, 2, 3, 4]
        current = {row["title"] for row in options}
        assert not current.intersection(previous)
        titles.extend(row["title"] for row in options[:3])
        desserts.append(options[3]["title"])
        assert options[3]["dessert"] is True and all("dessert" not in row for row in options[:3])
        previous = current
        for row in options:
            assert row["servings"] == 8 and len(row["steps"]) >= 3 and len(row["ingredients"]) >= 6
            assert row["image_data"] is None
            assert 20 <= row["minutes"] <= (45 if row["number"] <= 2 else 60)
    assert len(set(titles[:78])) == 78 and len(set(titles)) == 80
    assert len(set(desserts[:24])) == 24 and desserts[24:] == desserts[:3]
    assert not set(titles).intersection(desserts)
    assert not feed.path.exists() and not feed.usage_path.exists()
    assert feed.voice_context(NOW) == {}


def test_tomorrow_recipe_is_queued_once_for_exact_option(board):
    feed = board.dinner_options
    private_json(board.recipe_mail.credentials, {"sender": "example-sender@gmail.com",
                                                "recipient": "recipient@example.test",
                                                "app_password": "syntheticonlyabc"})
    menu = feed.companion_dinner_options(NOW, TOMORROW)
    request = selection(menu)
    with pytest.raises(PersonalError):
        board.select_dinner_option(request)  # Voice must never pick from the offline menu.
    first = board.select_dinner_option(request, companion=True)
    retry = board.select_dinner_option(request, companion=True)
    assert first["created"] and not retry["created"]
    assert first["recipe_status"] == retry["recipe_status"] == "queued"
    assert dinner_meal_date(first["item"]) == TOMORROW
    assert first["item"]["title"] == menu["options"][1]["title"]
    rows = json.loads(board.recipe_mail.outbox.read_text())
    assert len(rows) == 1
    body = next(iter(rows.values()))["body"]
    option = menu["options"][1]
    assert str(TOMORROW) in body and "Serves 8" in body
    assert all(line in body for line in option["ingredients"] + option["steps"])
    assert not feed.usage_path.exists()


def test_generation_and_date_are_rechecked_at_confirmation(board):
    feed = board.dinner_options
    menu = feed.companion_dinner_options(NOW, TOMORROW)
    for change in ({"generation": "0"*24}, {"date": str(TODAY)}, {"date": str(TOMORROW + timedelta(days=1))},
                   {"option": True}, {"option": 5}, {"preview": True}, {"ingredients": ["override"]}):
        with pytest.raises(PersonalError):
            board.select_dinner_option(selection(menu) | change, companion=True)
    assert not board.personal.list_items(NOW)
    assert not board.recipe_mail.outbox.exists()


@pytest.mark.parametrize("disabled", [{"demo": True}, {"personal_enabled": False},
                                      {"guest_mode": True}, {"dinner_options_enabled": False}])
def test_no_cookbook_if_access_or_meal_ideas_disabled(board, disabled):
    feed = board.dinner_options
    menu = feed.companion_dinner_options(NOW, TOMORROW)
    board.config.update(disabled)
    assert not feed.companion_dinner_options(NOW, TOMORROW, preview=True)["options"]
    with pytest.raises(PersonalError):
        board.select_dinner_option(selection(menu), companion=True)


def test_local_cutoff_and_read_only_recipe_access(board):
    board.config.update({"dinner_end": "20:00"})
    feed = board.dinner_options
    open_menu = feed.companion_dinner_options(NOW - timedelta(seconds=1), TODAY)
    assert open_menu["status"] == "ready"
    assert feed.companion_dinner_options(NOW, TODAY)["status"] == "closed"
    assert feed.companion_dinner_options(NOW, TODAY, preview=True) == open_menu
    with pytest.raises(PersonalError):
        board.select_dinner_option(selection(open_menu), companion=True)
    assert not board.personal.list_items(NOW)


def test_generated_recipes_win_and_displace_stale_preview(board):
    board.config.update({"dinner_end": "21:00"})
    feed = board.dinner_options
    menu = feed.companion_dinner_options(NOW, TODAY)
    generated = dict(schema=1, date=str(TODAY), generation="a"*24, attempted_at=NOW.isoformat(),
                     generated_at=NOW.isoformat(), status="ready", options=menu["options"])
    generated["options"][1]["title"] = "Synthetic daily choice"
    private_json(feed.path, generated)
    current = feed.companion_dinner_options(NOW, TODAY)
    assert current["source"] == "generated" and current["options"] == generated["options"]
    with pytest.raises(PersonalError):
        board.select_dinner_option(selection(menu), companion=True)
    result = board.select_dinner_option(selection(current), companion=True)
    assert result["item"]["title"] == "Synthetic daily choice"
    assert result["recipe_status"] == "unavailable"  # No SMTP configuration.


@pytest.mark.parametrize("cap,counts", [
    (5, {31: "unconfigured", 50: "budget_limited", 51: "budget_limited", 101: "unavailable"}),
    (10, {51: "unconfigured", 99: "unconfigured", 100: "budget_limited", 101: "unavailable"}),
])
def test_recorded_usage_valid_up_to_ten_dollars_even_after_lowering_limit(board, cap, counts):
    board.config.update({"dinner_options_monthly_limit_usd": cap})
    feed = board.dinner_options
    attempts = {f"photo|{TODAY}|{n:064x}": {"generation": f"{n:024x}",
                "at": NOW.isoformat(), "month": "2026-12"} for n in range(101)}
    for count, expected in counts.items():
        private_json(feed.usage_path, {"schema": 1, "month": "2026-12",
                                      "reserved_cents": count * meals.BATCH_CENTS,
                                      "attempts": dict(list(attempts.items())[:count])})
        assert feed.status(NOW)["status"] == expected
        assert feed.companion_dinner_options(NOW, TODAY, preview=True)["source"] == "local"


def test_retained_recipe_and_picture_attempts_fit_a_full_year(board):
    board.config.update({"dinner_options_monthly_limit_usd": 10})
    feed = board.dinner_options
    attempts = {}
    for month in range(1, 13):
        stamp = NOW.replace(month=month)
        for n in range(100):
            attempts[f"photo|{stamp.date()}|{n:064x}"] = {
                "generation": f"{n:024x}", "at": stamp.isoformat(), "month": stamp.strftime("%Y-%m")}
    private_json(feed.usage_path, {"schema": 1, "month": "2026-12", "reserved_cents": 1000,
                                  "attempts": attempts})
    assert feed.status(NOW)["status"] == "budget_limited"
