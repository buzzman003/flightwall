from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from flightwall.config import DEFAULTS
from flightwall.display import ANIMATED_VIEWS, RotationCursor, entry_render_state
from flightwall.household_policy import build_rotation
from flightwall.render import render_frame


NOW = datetime(2026, 7, 22, 21, tzinfo=timezone.utc)
MEETING = NOW + timedelta(hours=3)
CONFIG = DEFAULTS | {"demo": False, "timezone": "America/New_York"}
ALERT = {
    "id": "example-hearing",
    "jurisdiction": "Fort Walton Beach",
    "title": "Waterfront redevelopment",
    "summary": "New public beach access is on the agenda.",
    "meeting_at": MEETING.isoformat(),
    "venue": "City Hall, 123 Main St",
    "source_url": "https://www.fwb.org/AgendaCenter",
    "comment_deadline": (MEETING + timedelta(days=1)).isoformat(),
    "comment_url": "https://www.fwb.org/PublicComment",
    "valid_until": (NOW + timedelta(hours=36)).isoformat(),
}


def active_status(*rows):
    return {"backend_available": True, "snapshot": {"demo": False, "flights": []},
            "civic_alerts": list(rows)}


def labels_for(state, config=CONFIG):
    with patch("flightwall.render._text") as drawing:
        frame = render_frame(state, config)
    assert frame.size == (512, 256)
    return [call.args[2] for call in drawing.call_args_list]


def test_card_uses_independent_sorted_slots_and_central_meeting_details():
    sooner = dict(ALERT, id="sooner", meeting_at=(MEETING - timedelta(hours=1)).isoformat())
    status = active_status(ALERT, sooner)
    entries = build_rotation(status, CONFIG, NOW)
    first, second = [slot for slot in entries if slot["view"] == "civic_alert"]
    assert [first["key"], second["key"]] == ["civic_alert:sooner", "civic_alert:example-hearing"]
    assert second["duration_seconds"] >= 20
    assert second["view"] not in ANIMATED_VIEWS
    home = next(slot for slot in entries if slot["view"] == "home")
    assert "civic_alert" not in entry_render_state(status, CONFIG, home, NOW)
    labels = labels_for(entry_render_state(status, CONFIG, second, NOW))
    assert {"COUNCIL ALERT", "Fort Walton Beach", "WATERFRONT REDEVELOPMENT",
            "NEW PUBLIC BEACH ACCESS IS ON THE", "AGENDA.", "Wed 07/22 7:00 PM CDT", "CITY HALL, 123 MAIN ST",
            "Thu 07/23 7:00 PM CDT", "www.fwb.org / LINK IN COUNCIL WATCH CHAT"} <= set(labels)


def test_meeting_disappears_at_start_when_online_comment_is_still_open():
    status = active_status(ALERT)
    slot = next(slot for slot in build_rotation(status, CONFIG, NOW) if slot["view"] == "civic_alert")
    # Keep the old selected row in a paused renderer frame across the deadline.
    state = entry_render_state(status, CONFIG, slot, NOW) | {"now": MEETING.isoformat(), "rotation_paused": True}
    labels = labels_for(state)
    assert "CITY HALL, 123 MAIN ST" not in labels
    assert "COUNCIL ALERT" in labels
    assert "ONLINE COMMENT BY" in labels


@pytest.mark.parametrize("reason", ["deadline", "stale", "withdrawn", "offline", "demo"])
def test_expired_or_unavailable_council_card_is_removed_from_paused_selection(reason):
    row = {key: value for key, value in ALERT.items() if key not in {"comment_deadline", "comment_url"}}
    status = active_status(row)
    config = CONFIG.copy()
    entries = build_rotation(status, config, NOW)
    cursor = RotationCursor(entries, 0)
    alert_index = next(index for index, slot in enumerate(entries) if slot["view"] == "civic_alert")
    cursor.select(entries, alert_index, 1)
    state = entry_render_state(status, config, entries[alert_index], NOW) | {"rotation_paused": True}
    now = NOW
    if reason == "deadline":
        now = MEETING
    elif reason == "stale":
        now = NOW + timedelta(hours=1)
        row["valid_until"] = now.isoformat()
        state["civic_alert"] = state["civic_alert"] | {"valid_until": now.isoformat()}
    elif reason == "withdrawn":
        status["civic_alerts"] = []
    elif reason == "offline":
        status["backend_available"] = False
        state["backend_available"] = False
    else:
        config["demo"] = True

    current = build_rotation(status, config, now)
    assert all(slot["view"] != "civic_alert" for slot in current)
    assert cursor.tick(current, 2, automatic=False)["view"] != "civic_alert"
    fresh = entry_render_state(status, config, entries[alert_index], now)
    assert "COUNCIL ALERT" not in labels_for(fresh, config)
    if reason != "withdrawn":
        assert "COUNCIL ALERT" not in labels_for(state | {"now": now.isoformat()}, config)
