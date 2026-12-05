from datetime import datetime, timedelta, timezone

from PIL import Image, ImageColor
import pytest

from flightwall.config import DEFAULTS
from flightwall.display import _present_frame, attach_guest_calendar, entry_render_state
from flightwall.home_briefing import visible_sections, voice_summary
from flightwall.host_calendar_view import BOOKING_GRID_BOX, calendar_page, draw_booking_grid
from flightwall.household_policy import build_rotation
from flightwall.render import compose_display_overlays, render_frame


NOW = datetime(2026, 11, 29, 23, 30, tzinfo=timezone.utc)
CONFIG = DEFAULTS | {"demo": False, "timezone": "America/Chicago", "presence_enabled": True,
                     "guest_ops_enabled": True, "guest_ops_details_enabled": True,
                     "guest_calendar_enabled": True}


def status():
    section = {"detail": True, "day": "2026-11-29", "synced": NOW.isoformat()}
    days = ["arrival", "booked", "departure", "clear", "turnover", "overlap", "clear"]
    return {"snapshot": {"demo": False, "flights": []}, "backend_available": True,
            "presence": {"chris": {"state": "home", "last_seen": NOW.isoformat(), "stale": False}},
            "home_briefing": {"guest_ops": section | {"rows": []},
                              "guest_calendar": section | {"rows": [
                                  {"listing": f"Unit {n}", "days": days, "guest": "Sensitive"}
                                  for n in range(8)]}}}


def test_private_calendar_pages_follow_host_cards_and_render_without_the_led_filter():
    data = status()
    entries = build_rotation(data, CONFIG, NOW)
    assert [entry["key"] for entry in entries if entry["view"].startswith("guest_")] == [
        "guest_ops:0", "guest_calendar:0", "guest_calendar:1"]
    state = entry_render_state(data, CONFIG, next(e for e in entries if e["key"] == "guest_calendar:1"), NOW)
    assert calendar_page(state, CONFIG, NOW)[1][0][0] == "Unit 7"
    assert "Sensitive" not in repr(state["home_briefing"])
    state["shopping_list"] = {"items": [{"name": "Milk"}]}
    frame = compose_display_overlays(Image.new("RGB", (512, 256)), state, NOW, presentation=True)
    attach_guest_calendar(frame, state, CONFIG, (1920, 1080), NOW)
    box, image = frame.info["guest_calendar_patch"]
    assert box == BOOKING_GRID_BOX
    x, y, _, _ = box
    assert image.width > 484 and image.height > 170
    for led in (True, False):
        output = _present_frame(frame, CONFIG | {"led_effect": led, "brightness": 1}, (1920, 960))
        assert output.getpixel((round(x * 1920 / 512) + 2, round(y * 960 / 256) + 2)) == image.getpixel((2, 2))

    private = visible_sections(data["home_briefing"], NOW, CONFIG["timezone"])
    assert "Unit 7" not in repr(voice_summary(private, NOW.date()))
    assert draw_booking_grid(*calendar_page(state, CONFIG, NOW)[:2], (484, 170)).size == (484, 170)


@pytest.mark.parametrize("size", [(484, 170), (1452, 510)])
def test_calendar_grid_has_dark_surfaces_and_light_outlines_around_booking_colors(size):
    states = ("arrival", "booked", "departure", "clear", "turnover", "overlap", "clear")
    image = draw_booking_grid("2026-11-29", (("Sample Unit", states),), size)
    width, height = size
    assert max(image.getpixel((2, 2))) < 60
    assert max(image.getpixel((2, height // 2))) < 40
    assert max(image.getpixel((2, height - 2))) < 40
    row = image.crop((width // 3, round(height * .16), width, round(height * .25)))
    colors = set(row.getdata())
    expected = ("#198563", "#356acc", "#e69a36", "#172c36", "#8261c5", "#ca5366", "#a2bac4")
    assert {ImageColor.getrgb(color) for color in expected} <= colors


@pytest.mark.parametrize("note", ["guest", "away", "backend", "expired", "disabled", "detail"])
def test_calendar_layer_rechecks_private_conditions_even_for_already_selected_card(note):
    data = status()
    state = entry_render_state(data, CONFIG, {"view": "guest_calendar"}, NOW)
    config, now = CONFIG.copy(), NOW
    if note == "guest":
        config["guest_mode"] = True
    elif note == "away":
        state["presence"]["chris"]["state"] = "away"
    elif note == "backend":
        state["backend_available"] = False
    elif note == "expired":
        now += timedelta(minutes=35)
    elif note == "disabled":
        config["guest_calendar_enabled"] = False
    elif note == "detail":
        config["guest_ops_details_enabled"] = False
    frame = Image.new("RGB", (512, 256))
    frame.info["guest_calendar_patch"] = ((0, 0, 10, 10), Image.new("RGB", (10, 10)))
    attach_guest_calendar(frame, state | {"rotation_paused": True}, config, (1920, 1080), now)
    assert "guest_calendar_patch" not in frame.info


def _briefing_without_phone():
    data = status()
    data["presence"] = {"chris": {"state": "unknown", "last_seen": NOW.isoformat(), "stale": False}}
    data["home_briefing"].update(
        headlines={"synced": NOW.isoformat(), "rows": [
            {"date": "2026-11-29", "title": "Public headline", "source": "Example News"}]},
        events={"synced": NOW.isoformat(), "rows": [
            {"date": "2026-11-30", "title": "Public event", "source": "Example City"}]},
    )
    return data


def _assert_renders_until(state, config, expiry):
    visible = render_frame(state, config)
    assert visible.tobytes() != render_frame(state | {"home_briefing": {}}, config).tobytes()
    expired = state | {"now": expiry.isoformat(), "rotation_paused": True}
    assert render_frame(expired, config).tobytes() == render_frame(expired | {"home_briefing": {}}, config).tobytes()


def test_explicit_checkin_renders_host_and_public_cards_and_rechecks_at_expiry():
    data = _briefing_without_phone()
    expiry = NOW + timedelta(minutes=2)
    data["host_checkin_until"] = expiry.isoformat()
    config = CONFIG | {"home_briefing_enabled": True, "guest_ops_summary_enabled": True}
    views = {"guest_summary", "guest_ops", "guest_calendar", "home_headlines", "home_events"}
    entries = {entry["view"]: entry for entry in build_rotation(data, config, NOW) if entry["view"] in views}
    assert set(entries) == views
    for entry in entries.values():
        state = entry_render_state(data, config, entry, NOW)
        _assert_renders_until(state, config, expiry)

    state = entry_render_state(data, config, entries["guest_calendar"], NOW)
    frame = render_frame(state, config)
    attach_guest_calendar(frame, state, config, (1920, 1080), NOW)
    assert "guest_calendar_patch" in frame.info
    attach_guest_calendar(frame, state | {"rotation_paused": True}, config, (1920, 1080), expiry)
    assert "guest_calendar_patch" not in frame.info


def test_evening_fallback_renders_only_public_cards_and_rechecks_at_expiry():
    data = _briefing_without_phone()
    expiry = NOW + timedelta(seconds=15)
    data["public_briefing_fallback_until"] = expiry.isoformat()
    config = CONFIG | {"home_briefing_enabled": True, "home_briefing_public_fallback_enabled": True,
                       "guest_ops_summary_enabled": True}
    views = {"home_headlines", "home_events"}
    entries = {entry["view"]: entry for entry in build_rotation(data, config, NOW)}
    assert views <= entries.keys()
    assert not any(view.startswith("guest_") for view in entries)
    for view in views:
        _assert_renders_until(entry_render_state(data, config, entries[view], NOW), config, expiry)
    hidden = entry_render_state(data, config, {"view": "guest_calendar"}, NOW)
    assert calendar_page(hidden, config, NOW) is None
