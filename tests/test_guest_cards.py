from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from PIL import Image, ImageDraw
import pytest

from flightwall.display import entry_render_state
from flightwall.home_briefing import voice_summary
from flightwall.household_policy import build_rotation, guest_operations_summary
from flightwall.render import BASE_SIZE, _guest_briefing, render_frame


NOW = datetime(2026, 11, 27, 18, tzinfo=timezone.utc)
CONFIG = {"timezone": "America/Chicago"}
DETAIL_CONFIG = CONFIG | {"demo": False, "presence_enabled": True, "guest_mode": False,
                          "guest_ops_enabled": True, "guest_ops_details_enabled": True}
GUEST = {"date": "2026-11-28", "guest": "Avery Rivers", "listing": "00 Manor on the Bay",
         "platform": "Vrbo"}


def words_on_guest_card(view, rows, **state):
    frame = Image.new("RGB", BASE_SIZE)
    with patch("flightwall.render._text") as draw_text:
        shown = _guest_briefing(ImageDraw.Draw(frame), view, state, CONFIG, NOW, rows)
    return shown, [str(call.args[2]).upper() for call in draw_text.call_args_list]


@pytest.mark.parametrize(("view", "kind", "title", "action"), [
    ("guest_ops", "arrival", "GUEST OPERATIONS", "CHECK-IN"),
    ("guest_ops", "departure", "GUEST OPERATIONS", "CHECK-OUT"),
    ("guest_staying", None, "CURRENTLY STAYING", "CHECKS OUT"),
])
def test_guest_cards_use_compact_header_and_have_room_for_booking_details(view, kind, title, action):
    shown, words = words_on_guest_card(view, [GUEST | {"kind": kind}], rotation_paused=True)
    assert shown
    assert {title, action, "PAUSED", "TOMORROW 11/28", "AVERY RIVERS", "00 MANOR ON THE BAY", "VRBO"} <= set(words)
    assert "FLIGHTWALL" not in words
    assert "HOSPITABLE / SCHEDULED" not in words


def test_guest_cards_paginate_and_handle_empty_and_missing_details():
    rows = [GUEST | {"kind": "departure", "guest": f"Guest {i}"} for i in range(9)]
    shown, words = words_on_guest_card("guest_ops", rows, briefing_page=1)
    assert shown and "2 / 3" in words
    assert set(words).intersection(f"GUEST {i}" for i in range(9)) == {f"GUEST {i}" for i in range(4, 8)}
    assert words_on_guest_card("guest_ops", rows, briefing_page=3) == (False, [])
    assert words_on_guest_card("guest_messages", []) == (False, [])
    shown, empty = words_on_guest_card("guest_ops", [])
    assert shown and "NO ARRIVALS OR DEPARTURES" in empty
    assert words_on_guest_card("guest_staying", []) == (False, [])
    shown, unknown = words_on_guest_card("guest_messages", [{"date": "2026-11-27", "kind": "pending"}])
    assert shown and {"GUEST MESSAGES", "GUEST MESSAGE"} <= set(unknown)
    shown, support = words_on_guest_card("guest_messages", [
        {"date": "2026-11-27", "kind": "support", "platform": "Airbnb", "count": 3}])
    assert shown and {"AIRBNB SUPPORT", "3 UNREAD UPDATES", "CHECK YOUR AIRBNB SUPPORT INBOX"} <= set(support)


def test_guest_message_cards_give_each_topic_and_action_room():
    rows = [GUEST | {"kind": "pending", "guest": f"Guest {i}",
                     "message_brief": {"topic": "checkout_time", "action": "notice", "minutes": 360}}
            for i in range(3)]
    shown, words = words_on_guest_card("guest_messages", rows, briefing_page=1)
    assert shown and {"GUEST MESSAGES", "2 / 2", "GUEST 2", "VRBO / 11/28"} <= set(words)
    assert not {"GUEST 0", "GUEST 1"} & set(words)
    assert any("6:00" in word for word in words)
    assert any("NO REPLY" in word or "FYI" in word for word in words)


def test_guest_second_page_survives_projection_and_hides_on_away_even_when_paused():
    now, day = NOW.isoformat(), NOW.date().isoformat()
    rows = [GUEST | {"kind": "arrival", "guest": f"Guest {i}"} for i in range(6)]
    status = {"snapshot": {"demo": False, "flights": []}, "backend_available": True,
              "presence": {"chris": {"state": "home", "last_seen": now, "stale": False}},
              "home_briefing": {"guest_ops": {"synced": now, "day": day, "detail": True, "rows": rows}}}
    entries = build_rotation(status, DETAIL_CONFIG, NOW)
    second_page = next(entry for entry in entries if entry["key"] == "guest_ops:1")
    state = entry_render_state(status, DETAIL_CONFIG, second_page, NOW) | {"rotation_paused": True}
    with patch("flightwall.render._text") as draw_text:
        image = render_frame(state, DETAIL_CONFIG)
    assert image.size == BASE_SIZE
    visible = [call.args[2] for call in draw_text.call_args_list]
    assert "GUEST OPERATIONS" in visible and "Guest 0" not in visible and {"Guest 4", "Guest 5"} <= set(visible)

    # The paused renderer may still hold a snapshot from before the latest update.
    state["presence"]["chris"]["state"] = "away"
    with patch("flightwall.render._text") as draw_text:
        render_frame(state, DETAIL_CONFIG)
    hidden = [call.args[2] for call in draw_text.call_args_list]
    assert all(word not in hidden for word in ("GUEST OPERATIONS", "Guest 4", "Guest 5"))


def test_host_operations_only_show_tomorrow_after_five_local():
    # November 27 at 4:59 p.m. Central, then exactly 5 p.m.
    before = datetime(2026, 11, 27, 22, 59, tzinfo=timezone.utc)
    cutoff = before + timedelta(minutes=1)
    day = before.date().isoformat()
    current = [GUEST | {"date": day, "kind": "departure", "guest": f"Earlier Guest {i}"} for i in range(5)]
    tomorrow = [GUEST | {"kind": "arrival", "guest": "Tomorrow Guest"}]
    detail = {"synced": before.isoformat(), "day": day, "detail": True}
    status = {"snapshot": {"demo": False, "flights": []}, "backend_available": True,
              "presence": {"chris": {"state": "home", "last_seen": before.isoformat(), "stale": False}},
              "home_briefing": {
                  "guest_ops": detail | {"rows": current + tomorrow},
                  "guest_messages": detail | {"rows": [{"date": day, "kind": "pending"}]},
              }}
    config = DETAIL_CONFIG | {"guest_ops_summary_enabled": True}
    before_deck = build_rotation(status, config, before)
    assert [entry["key"] for entry in before_deck if entry["view"] == "guest_ops"] == ["guest_ops:0", "guest_ops:1"]
    assert len(guest_operations_summary(status, config, before)["rows"]) == 2
    retained = entry_render_state(status, config,
                                  next(entry for entry in before_deck if entry["view"] == "guest_ops"), before)
    after_deck = build_rotation(status, config, cutoff)
    assert [entry["key"] for entry in after_deck if entry["view"] == "guest_ops"] == ["guest_ops:0"]
    assert any(entry["view"] == "guest_messages" for entry in after_deck)
    summary = guest_operations_summary(status, config, cutoff)
    assert [row["date"] for row in summary["rows"]] == [GUEST["date"]]
    assert summary["rows"][0]["arrivals"] == 1
    assert voice_summary(status["home_briefing"], before.date())["guest_ops"]["today"]["departures"] == 5

    with patch("flightwall.render._text") as draw_text:
        render_frame(retained | {"now": cutoff.isoformat(), "rotation_paused": True}, config)
    words = [call.args[2] for call in draw_text.call_args_list]
    assert "Tomorrow Guest" in words
    assert not any(word.startswith("Earlier Guest") for word in words)

    summary_entry = next(entry for entry in after_deck if entry["view"] == "guest_summary")
    with patch("flightwall.render._text") as draw_text:
        render_frame(entry_render_state(status, config, summary_entry, cutoff), config)
    words = [call.args[2] for call in draw_text.call_args_list]
    assert {"HOST BRIEF", "TOMORROW", "CHECK-INS", "CHECKOUTS"} <= set(words)
    assert "TODAY" not in words

    status["home_briefing"]["guest_ops"]["rows"] = current
    with patch("flightwall.render._text") as draw_text:
        render_frame(entry_render_state(status, config, {"view": "guest_ops"}, cutoff), config)
    words = [call.args[2] for call in draw_text.call_args_list]
    assert {"TOMORROW", "NO ARRIVALS OR DEPARTURES"} <= set(words)


def test_host_operations_resume_today_and_tomorrow_at_local_midnight():
    midnight = datetime(2026, 11, 28, 6, tzinfo=timezone.utc)
    today = "2026-11-28"
    detail = {"synced": midnight.isoformat(), "day": today, "detail": True}
    rows = [GUEST | {"date": today, "kind": "arrival"},
            GUEST | {"date": "2026-11-29", "kind": "departure"}]
    status = {"snapshot": {"demo": False, "flights": []}, "backend_available": True,
              "presence": {"chris": {"state": "home", "last_seen": midnight.isoformat(), "stale": False}},
              "home_briefing": {"guest_ops": detail | {"rows": rows}}}
    config = DETAIL_CONFIG | {"guest_ops_summary_enabled": True}
    assert [row["date"] for row in guest_operations_summary(status, config, midnight)["rows"]] == [
        "2026-11-28", "2026-11-29"]
