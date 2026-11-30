from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from flightwall.briefing_fallback import LEASE, public_briefing_expiry, public_briefing_fallback_active


CONFIG = {
    "home_briefing_public_fallback_enabled": True,
    "home_briefing_enabled": True,
    "presence_enabled": True,
    "presence_ttl_minutes": 90,
    "guest_mode": False,
    "demo": False,
    "timezone": "America/Chicago",
}
SNAPSHOT = {"demo": False, "flights": []}
NOW = datetime(2026, 11, 29, 23, tzinfo=timezone.utc)


def expiry(now=NOW, *, config=CONFIG, snapshot=SNAPSHOT, bookings=(), phone=None, provider=None):
    return public_briefing_expiry(config, snapshot, bookings, phone, now, operating_status=provider)


def test_evening_window_has_an_exclusive_local_cutoff_and_short_lease():
    assert expiry(NOW - timedelta(seconds=1)) is None
    assert expiry() == NOW + LEASE
    cutoff = datetime(2026, 11, 30, 17, tzinfo=timezone.utc)
    just_before = cutoff - timedelta(seconds=1)
    assert expiry(just_before) == cutoff
    assert public_briefing_fallback_active(CONFIG, cutoff.isoformat(), just_before)
    assert not public_briefing_fallback_active(CONFIG, cutoff.isoformat(), cutoff)
    assert not public_briefing_fallback_active(CONFIG, (NOW + 2 * LEASE).isoformat(), NOW)
    assert expiry(cutoff) is None
    spring_cutoff = datetime(2027, 3, 14, 16, tzinfo=timezone.utc)
    assert expiry(spring_cutoff - timedelta(seconds=1)) == spring_cutoff
    fall_fold = datetime(2026, 11, 1, 1, 59, 59, tzinfo=ZoneInfo(CONFIG["timezone"]))
    assert expiry(fall_fold) == fall_fold.astimezone(timezone.utc) + LEASE


def test_all_day_opt_in_allows_noon_without_extending_the_lease():
    noon = NOW - timedelta(hours=5)
    config = CONFIG | {"home_briefing_public_fallback_all_day": True}
    deadline = expiry(noon, config=config)
    assert expiry(noon) is None
    assert deadline == noon + LEASE
    assert public_briefing_fallback_active(config, deadline.isoformat(), noon)
    assert not public_briefing_fallback_active(config, deadline.isoformat(), deadline)
    assert not public_briefing_fallback_active(CONFIG, deadline.isoformat(), noon)
    assert expiry(noon, config=config | {"home_briefing_public_fallback_enabled": False}) is None


def test_explicit_fresh_phone_state_wins_and_ambiguity_does_not_create_state():
    phone = {"state": "away", "stale": False, "last_seen": NOW.isoformat()}
    assert expiry(phone=phone) is None
    assert expiry(phone=phone | {"state": "home"}) is None
    assert expiry(phone=phone | {"state": "unknown"}) == NOW + LEASE
    assert expiry(phone=phone | {"stale": True}) == NOW + LEASE
    assert phone == {"state": "away", "stale": False, "last_seen": NOW.isoformat()}


def test_public_switch_guest_mode_and_demo_fail_closed():
    for key, value in (("home_briefing_public_fallback_enabled", False), ("home_briefing_enabled", False),
                       ("presence_enabled", False), ("guest_mode", True), ("demo", True),
                       ("timezone", "not a time zone")):
        config = CONFIG | {key: value}
        assert expiry(config=config) is None
        assert not public_briefing_fallback_active(config, (NOW + LEASE).isoformat(), NOW)
    assert expiry(snapshot=SNAPSHOT | {"demo": True}) is None


def example_flight(start, end):
    return {"id": "example", "number": "DL123", "origin": "ATL", "destination": "LAX",
            "start": start.isoformat(), "end": end.isoformat()}


def test_all_day_opt_in_preserves_away_and_travel_exclusions():
    noon = NOW - timedelta(hours=5)
    config = CONFIG | {"home_briefing_public_fallback_all_day": True}
    away = {"state": "away", "stale": False, "last_seen": noon.isoformat()}
    flight = example_flight(noon - timedelta(minutes=30), noon + timedelta(hours=1))
    booking = {key: value for key, value in flight.items() if key != "id"} | {"status": "confirmed"}
    roster = SNAPSHOT | {"last_sync": noon.isoformat(), "trip_days": [
        {"start_date": "2026-11-29", "end_date": "2026-11-30"}]}

    assert expiry(noon, config=config, phone=away) is None
    assert expiry(noon, config=config, snapshot=roster) is None
    assert expiry(noon, config=config, snapshot=SNAPSHOT | {"flights": [flight]}) is None
    assert expiry(noon, config=config, bookings=[booking]) is None


def test_work_schedule_blocks_only_the_bounded_travel_window_and_clamps_transition():
    opening = NOW + timedelta(seconds=12)
    start = opening + timedelta(hours=1)
    flight = example_flight(start, start + timedelta(hours=4))
    snapshot = SNAPSHOT | {"flights": [flight]}
    assert expiry(snapshot=snapshot) == opening
    assert expiry(opening, snapshot=snapshot) is None
    assert expiry(start, snapshot=snapshot) is None
    assert expiry(start + timedelta(hours=5), snapshot=snapshot) is not None
    earlier_report = NOW - timedelta(seconds=1)
    assert expiry(snapshot=SNAPSHOT | {"flights": [flight | {"report": earlier_report.isoformat()}]}) is None
    assert expiry(snapshot=SNAPSHOT | {"flights": [flight | {"cancelled": True}]}) == NOW + LEASE


def test_fresh_explicit_work_trip_dates_cover_overnight_gaps_until_local_midnight():
    first_midnight = datetime(2026, 11, 30, 6, tzinfo=timezone.utc)
    final_midnight = first_midnight + timedelta(days=2)
    flights = [example_flight(first_midnight + timedelta(hours=8), first_midnight + timedelta(hours=11)),
               example_flight(first_midnight + timedelta(hours=32), first_midnight + timedelta(hours=35))]
    trip = [{"start_date": "2026-11-30", "end_date": "2026-12-02"}]
    for check_time, expected in (
        (first_midnight - timedelta(seconds=1), first_midnight),
        (first_midnight, None),
        (first_midnight + timedelta(hours=23), None),
        (first_midnight + timedelta(hours=24), None),
        (final_midnight, final_midnight + LEASE),
    ):
        snapshot = SNAPSHOT | {"last_sync": check_time.isoformat(), "flights": flights, "trip_days": trip}
        assert expiry(check_time, snapshot=snapshot) == expected
    gap = first_midnight + timedelta(hours=23)
    fresh = SNAPSHOT | {"last_sync": gap.isoformat(), "flights": flights, "trip_days": trip}
    assert expiry(gap, snapshot=fresh | {"error": "Sync failed"}) == gap + LEASE
    assert expiry(gap, snapshot=fresh | {"last_sync": (gap - timedelta(hours=1)).isoformat()}) == gap + LEASE
    assert expiry(gap, snapshot=fresh | {"trip_days": []}) == gap + LEASE
    config = CONFIG | {"planned_trip_days": '[{"start_date":"2026-11-30","end_date":"2026-12-02"}]'}
    assert expiry(gap, snapshot=fresh | {"trip_days": []}, config=config) is None


def test_only_chris_active_noncancelled_personal_bookings_are_indications():
    flight = example_flight(NOW - timedelta(minutes=20), NOW + timedelta(hours=2))
    booking = {key: value for key, value in flight.items() if key != "id"} | {"status": "confirmed"}
    assert expiry(bookings=[booking]) is None
    assert expiry(bookings=[booking | {"traveler": "lisa"}]) == NOW + LEASE
    assert expiry(bookings=[booking | {"status": "cancelled"}]) == NOW + LEASE
    assert expiry(bookings=[booking | {"start": "malformed"}]) == NOW + LEASE


def test_only_matched_operating_status_extends_or_cancels_roster_travel():
    flight = example_flight(NOW - timedelta(hours=4), NOW - timedelta(hours=2))
    snapshot = SNAPSHOT | {"flights": [flight]}
    delayed = {"status": "fresh", "source": "FlightAware AeroAPI", "fetched_at": NOW.isoformat(),
               "flight_id": flight["id"], "provider_flight_id": "public-id", "number": flight["number"],
               "origin": flight["origin"], "destination": flight["destination"], "phase": "airborne",
               "times": {"estimated_in": (NOW + timedelta(minutes=45)).isoformat()}}
    assert expiry(snapshot=snapshot, provider=delayed) is None
    assert expiry(snapshot=snapshot, provider=delayed | {"flight_id": "unmatched"}) == NOW + LEASE
    active = {"flights": [example_flight(NOW - timedelta(hours=1), NOW + timedelta(hours=1))], "demo": False}
    assert expiry(snapshot=active, provider=delayed | {"cancelled": True}) == NOW + LEASE
    assert expiry(snapshot=active, provider=delayed | {"cancelled": True, "destination": "LGA"}) is None
