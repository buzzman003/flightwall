"""Local Mom's House afternoons use a shorter TV rotation, never new permissions."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from flightwall.config import DEFAULTS, private_json
from flightwall.display import fresh_household_status
from flightwall.household_calendar import kids_snapshot
from flightwall.household_policy import build_rotation, family_focus_active, household_context
from flightwall.outlook import custody_outlook


ZONE = ZoneInfo("America/Chicago")
CONFIG = DEFAULTS | {
    "timezone": ZONE.key, "demo": False, "guest_mode": False, "presence_enabled": True,
    "kids_filter_enabled": True, "weather_enabled": True, "flightaware_enabled": True,
    "guest_ops_enabled": True, "guest_ops_summary_enabled": True, "guest_ops_details_enabled": True,
    "guest_calendar_enabled": True, "home_briefing_enabled": True, "lisa_private_enabled": True,
}
HOST = {"guest_summary", "guest_calendar", "guest_ops", "guest_staying", "guest_messages"}
LIMITED = HOST | {"civic_alert", "trip_summary", "trip_map"}
FAMILY = {"custody_outlook", "today_activities"}


def instant(clock="18:20", day="2026-12-16"):
    local = datetime.fromisoformat(day + "T" + clock).replace(tzinfo=ZONE)
    return local.astimezone(timezone.utc)


def current_status(now, parent="Mom"):
    local = now.astimezone(ZONE)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    today, tomorrow = start.date().isoformat(), end.date().isoformat()
    sync = now.isoformat()
    intervals = [{"parent": parent, "start": start.isoformat(), "end": end.isoformat()}]
    outlook = custody_outlook(intervals, sync, CONFIG, now)
    outlook.update(activity_last_sync=sync, activity_dates=[today, tomorrow],
                   activities=[{"title": "Practice", "start": sync, "end": (now + timedelta(hours=1)).isoformat()}])
    detail = {"detail": True, "day": today, "synced": sync}
    upcoming = {"id": "future", "number": "DL100", "origin": "ATL", "destination": "VPS",
                "start": (now + timedelta(days=1)).isoformat(), "end": (now + timedelta(days=1, hours=1)).isoformat()}
    return {
        "backend_available": True, "snapshot": {"demo": False, "flights": [upcoming], "last_sync": sync},
        "kids": kids_snapshot(intervals, sync, now), "custody_outlook": outlook,
        "presence": {"chris": {"state": "home", "stale": False, "last_seen": sync}},
        "civic_alerts": [{"id": "hearing", "jurisdiction": "Destin", "title": "Public hearing",
                          "summary": "Test hearing", "source_url": "https://www.cityofdestin.com/",
                          "venue": "City Hall", "meeting_at": (now + timedelta(days=2)).isoformat()}],
        "home_briefing": {
            "events": {"synced": sync, "rows": [{"date": tomorrow, "title": "Market", "source": "City"}]},
            "headlines": {"synced": sync, "rows": [{"date": today, "title": "Story", "source": "News"}]},
            "guest_ops": detail | {"rows": [{"date": tomorrow, "kind": "arrival", "listing": "Room 1"}]},
            "guest_staying": detail | {"rows": [{"date": tomorrow, "listing": "Room 2"}]},
            "guest_calendar": detail | {"rows": [{"listing": "Room 1", "days": ["clear"] * 7}]},
            "guest_messages": detail | {"rows": [{"date": today, "kind": "pending", "guest": "Sample"}]},
        },
    }


def views(status, now, config=CONFIG, *, static=True):
    return {slot["view"] for slot in build_rotation(status, config, now, static_cards_open=static)}


@pytest.mark.parametrize("day", ["2026-03-08", "2026-11-01", "2026-12-16"])
@pytest.mark.parametrize("clock,active", [
    ("14:29:59.999999", False), ("14:30:00", True), ("18:59:59.999999", True), ("19:00:00", False),
])
def test_local_window_including_dst_and_a_different_utc_date(day, clock, active):
    now = instant(clock, day)
    status = current_status(now)
    assert family_focus_active(status, CONFIG, now) is active
    assert family_focus_active(fresh_household_status(status, CONFIG, now), CONFIG, now) is active
    deck = views(status, now)
    assert FAMILY | {"weather", "home_headlines", "home_events"} <= deck
    if active:
        assert deck.isdisjoint(LIMITED)
    else:
        assert LIMITED <= deck


def test_evening_family_cards_survive_static_cutoff_and_honor_settings_and_privacy():
    now = instant()
    status = current_status(now)
    deck = views(status, now, static=False)
    assert FAMILY <= deck and deck.isdisjoint(LIMITED)
    assert not FAMILY & views(status, now, CONFIG | {"custody_card_visible": False}, static=False)
    assert "custody_outlook" not in views(status, now, CONFIG | {"custody_outlook_enabled": False}, static=False)
    assert "today_activities" not in views(status, now, static=False, config=CONFIG | {"kids_filter_enabled": False})
    dad = views(current_status(now, "Dad"), now, static=False)
    assert dad.isdisjoint(FAMILY) and "guest_summary" in dad  # Active next-day arrival after 5 pm.
    status["presence"] = {}
    assert "home_headlines" not in views(status, now)
    assert not household_context(status, CONFIG, now)["private_lisa"]


def test_cached_snapshot_rechecks_focus_on_the_boundary_without_losing_host_data():
    before = instant("18:59:59")
    status = current_status(before)
    status["guest_ops_focus"] = {"test": True}
    narrowed = fresh_household_status(status, CONFIG, before)
    assert set(narrowed["home_briefing"]) == {"headlines", "events"}
    assert "guest_ops_focus" not in narrowed
    after = before + timedelta(seconds=1)
    resumed = fresh_household_status(status, CONFIG, after)
    assert LIMITED <= views(resumed, after)
    assert resumed["guest_ops_focus"] == status["guest_ops_focus"]
    assert "guest_summary" in views(resumed, after, static=False)


@pytest.mark.parametrize("change", ["no_day", "two_rows", "travel", "transfer", "unknown_day", "kids_away",
                                    "expired", "old_day", "old_kids", "stale", "offline", "demo", "guest"])
def test_stale_uncertain_or_conflicting_schedules_do_not_start_focus(change):
    now = instant()
    status = current_status(now)
    plan, kids = status["custody_outlook"], status["kids"]
    row = plan["days"][0]
    old = (now - timedelta(minutes=CONFIG["kids_stale_minutes"], seconds=1)).isoformat()
    if change == "no_day":
        plan["days"].pop(0)
    elif change == "two_rows":
        plan["days"].append(row | {"state": "away"})
    elif change == "travel":
        plan["custody_trip_days"] = {row["date"]: {"parent": "Mom", "place": "Tennessee"}}
    elif change == "transfer":
        row["state"] = "mixed"
    elif change == "unknown_day":
        row["state"] = "unknown"
    elif change == "kids_away":
        kids.update(state="away", parent="Dad")
    elif change == "expired":
        kids["until"] = now.isoformat()
    elif change == "old_day":
        plan["last_sync"] = old
    elif change == "old_kids":
        kids["last_sync"] = old
    elif change == "stale":
        plan["stale"] = True
    elif change == "offline":
        status["backend_available"] = False
    elif change == "demo":
        status["snapshot"]["demo"] = True
    config = CONFIG | {"guest_mode": change == "guest"}
    assert not family_focus_active(status, config, now)
    assert views(status, now, config, static=False).isdisjoint(FAMILY)


def test_live_leg_and_normal_weather_survive_while_future_trip_pages_are_hidden():
    now = instant()
    status = current_status(now)
    leg = {"id": "active", "number": "DL101", "origin": "VPS", "destination": "ATL",
           "start": (now - timedelta(minutes=20)).isoformat(), "end": (now + timedelta(minutes=45)).isoformat()}
    status["snapshot"]["flights"].insert(0, leg)
    status.update(operating_flight=leg, operating_status={
        "source": "FlightAware AeroAPI", "status": "fresh", "phase": "airborne",
        "provider_flight_id": "example", "flight_id": leg["id"], "origin": "VPS", "destination": "ATL",
        "number": leg["number"], "fetched_at": now.isoformat(),
    })
    deck = views(status, now)
    assert {"details", "flight_status", "weather"} | FAMILY <= deck
    assert {"map", "operating_map"} & deck
    assert deck.isdisjoint(LIMITED)


def test_all_cards_exception_restores_every_group_without_granting_access(tmp_path):
    from flightwall import camera_rotation
    now = instant()
    today = now.astimezone(ZONE).date()
    status = current_status(now)
    for scope in ("camera", "all"):
        camera_rotation.set_resume(tmp_path, today, str(today + timedelta(days=1)), scope=scope)
        status["_family_rotation"] = camera_rotation.load(tmp_path)
        ready = fresh_household_status(status, CONFIG, now)
        deck = views(ready, now, static=False)
        assert FAMILY <= deck
        if scope == "camera":
            assert deck.isdisjoint(LIMITED)
        else:
            assert LIMITED <= deck
    assert "guest_ops" in ready["home_briefing"]
    assert not household_context(status, CONFIG, now)["private_lisa"]
    for presence in ({}, {"chris": {"state": "away", "stale": False, "last_seen": now.isoformat()}}):
        filtered = fresh_household_status(status | {"presence": presence}, CONFIG, now)
        assert views(filtered, now).isdisjoint(HOST)
    assert views(status, now, CONFIG | {"guest_ops_enabled": False}).isdisjoint(HOST)
    assert views(status, now, CONFIG | {"guest_mode": True}).isdisjoint(HOST)
    assert views(fresh_household_status(status, CONFIG, now, backend_available=False), now).isdisjoint(HOST)
    # A cached record is checked against the board-local date on every frame.
    tomorrow = now + timedelta(days=1)
    after = current_status(tomorrow) | {"_family_rotation": status["_family_rotation"]}
    assert views(after, tomorrow).isdisjoint(LIMITED)
    evening = instant("19:00")
    late = current_status(evening) | {"_family_rotation": status["_family_rotation"]}
    assert "guest_calendar" not in views(late, evening, static=False)


def test_all_cards_exception_needs_verified_scope(tmp_path):
    from flightwall import camera_rotation
    now = instant()
    today = now.astimezone(ZONE).date()
    status = current_status(now)
    for scope in ("true", "ALL", True, ["all"]):
        private_json(tmp_path / camera_rotation.FILE,
                     {"start": str(today), "resume": str(today + timedelta(days=2)), "scope": scope})
        status["_family_rotation"] = camera_rotation.load(tmp_path)
        assert views(status, now).isdisjoint(LIMITED)


def test_live_display_reads_family_hours_on_poll_and_restores_on_pause(tmp_path, monkeypatch):
    from test_display_transitions import gui, key
    from flightwall import camera_rotation, display
    pygame = pytest.importorskip("pygame")
    now = instant()
    today = now.astimezone(ZONE).date()
    status = current_status(now) | {"config": CONFIG}
    decks = []
    def rotation(current, config, clock, **kwargs):
        entries = build_rotation(current, config, clock, **kwargs)
        decks.append({slot["view"] for slot in entries})
        if len(decks) == 2:
            camera_rotation.set_resume(tmp_path, today, str(today + timedelta(days=6)), scope="all")
        elif len(decks) == 3:
            camera_rotation.set_resume(tmp_path, today, None)
        return entries

    monkeypatch.setattr(display, "build_rotation", rotation)
    gui(monkeypatch, [[], [key(pygame, pygame.K_SPACE)], []], times=[0, 3, 6],
        status=status, slots=None, wall_start=now, data_dir=tmp_path)
    assert decks[-3].isdisjoint(LIMITED)
    assert LIMITED | FAMILY <= decks[-2]
    assert decks[-1].isdisjoint(LIMITED)
