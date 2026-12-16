"""Roster-only readers use exactly the household calendar's validated flight data."""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from flightwall.backend import Runtime
from flightwall.config import private_json
from flightwall.household_calendar import HouseholdCalendars


NOW = datetime(2026, 12, 16, 14, tzinfo=timezone.utc)


def roster(manager, config):
    start, end = (NOW + timedelta(hours=1)).isoformat(), (NOW + timedelta(hours=2)).isoformat()
    roles = {}
    for role, key, name in manager._roles(config):
        item = {"id": "test", "number": "DL123", "origin": "VPS", "destination": "ATL",
                "start": start, "end": end, "deadhead": False, "source": name}
        snapshot = {"flights": [item], "last_sync": NOW.isoformat(), "source": name,
                    "layovers": [{"airport": "ATL", "start": end, "end": (NOW + timedelta(days=1)).isoformat(),
                                  "hotel": "Example", "city": "Atlanta", "source_label": name}]}
        if role == "secondary":
            snapshot.update(last_sync=(NOW - timedelta(days=2)).isoformat(), error="Refresh failed",
                            brief_leave_warnings=[{"flight_id": "test", "reason": "visit_not_matched"}])
        roles[role] = {"binding": manager._flight_binding(role, key, name, config), "snapshot": snapshot}
    return {"schema_version": 1, "profiles": {}, "flight_roles": roles, "family": {}}


def test_roster_matches_full_status_and_rechecks_time_settings_and_disk(tmp_path):
    config = {"demo": False, "calendar_id": "first", "secondary_calendar_id": "second",
              "hotel_details_enabled": True, "brief_leave_times_enabled": True}
    manager = HouseholdCalendars(tmp_path, config.copy)
    state = roster(manager, config)
    private_json(manager.path, state)
    before = manager.flight_snapshot(NOW)
    assert before == manager.status(NOW)["flight_snapshot"]
    assert len(before["flights"]) == len(before["layovers"]) == 1
    assert before["brief_leave_warnings"] and before["error"] == "Refresh failed"
    assert before["last_sync"] == (NOW - timedelta(days=2)).isoformat()
    later = NOW + timedelta(hours=1)
    assert manager.flight_snapshot(later) == manager.status(later)["flight_snapshot"]
    assert manager.flight_snapshot(later)["brief_leave_warnings"] == []
    config.update(secondary_calendar_id="other", hotel_details_enabled=False)
    current = manager.flight_snapshot(NOW)
    assert current == manager.status(NOW)["flight_snapshot"]
    assert current["error"] is None and current["layovers"] == [] and current["last_sync"] == NOW.isoformat()
    state["flight_roles"]["primary"]["snapshot"]["flights"][0]["number"] = "DL456"
    private_json(manager.path, state)
    assert manager.flight_snapshot(NOW)["flights"][0]["number"] == "DL456"


@pytest.mark.parametrize("broken", ["missing", "invalid", "invalid_stamp", "unselected"])
def test_fallback_still_matches_full_status(tmp_path, broken):
    config = {"demo": False, "calendar_id": "first", "secondary_calendar_id": "second"}
    manager = HouseholdCalendars(tmp_path, config.copy)
    if broken == "invalid":
        manager.path.write_text("{")
    elif broken != "missing":
        state = roster(manager, config)
        if broken == "invalid_stamp":
            state["flight_roles"]["primary"]["snapshot"]["last_sync"] = "invalid"
        else:
            config.update(calendar_id="other", secondary_calendar_id="changed")
        private_json(manager.path, state)
    result = manager.flight_snapshot(NOW)
    assert result == manager.status(NOW)["flight_snapshot"]
    assert result["flights"] == [] and result["last_sync"] is None


def test_runtime_snapshot_does_not_assemble_nonflight_status(tmp_path):
    runtime = Runtime(tmp_path / "state", tmp_path / "install")
    try:
        runtime.config.update({"demo": False, "calendar_id": "first", "secondary_calendar_id": "second"})
        private_json(runtime.household.path, roster(runtime.household, runtime.config.get()))
        expected = runtime.household.status(NOW)["flight_snapshot"]
        with patch("flightwall.household_calendar._now", return_value=NOW), \
             patch.object(runtime.household, "client_for", side_effect=AssertionError), \
             patch("flightwall.household_calendar.kids_snapshot", side_effect=AssertionError), \
             patch("flightwall.household_calendar.custody_outlook", side_effect=AssertionError):
            result = runtime.snapshot()
            assert result == expected
            result["flights"].clear()
            assert runtime.snapshot() == expected
    finally:
        runtime.stop()
