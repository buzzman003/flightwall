"""Unknown-location eligibility for public headlines and Local Events on the TV."""
from datetime import date, datetime, time, timedelta, timezone
import json
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .flight_alerts import SOURCE, fresh_status, gate_follow_window, stamp
from .mycrew import clean_trip_days
from .outlook import calendar_fresh
from .personal_travel import reservation_schedule
from .presence import FUTURE_SKEW_SECONDS


LEASE = timedelta(seconds=30)
TRAVEL_BUFFER = timedelta(hours=1)


def _lease_deadline(config, now):
    if (config.get("home_briefing_public_fallback_enabled") is not True
            or config.get("home_briefing_enabled") is not True
            or config.get("presence_enabled") is not True
            or config.get("guest_mode") is not False or config.get("demo") is not False
            or not isinstance(now, datetime) or now.utcoffset() is None):
        return None
    try:
        zone = ZoneInfo(config["timezone"])
        local = now.astimezone(zone)
        lease_end = now.astimezone(timezone.utc) + LEASE
        if config.get("home_briefing_public_fallback_all_day") is True:
            return lease_end
        if 11 <= local.hour < 17:
            return None
        day = local.date() + timedelta(days=local.hour >= 17)
        cutoff = datetime.combine(day, time(11), zone).astimezone(timezone.utc)
        return min(lease_end, cutoff)
    except (KeyError, TypeError, ValueError, OverflowError, ZoneInfoNotFoundError):
        return None


def public_briefing_fallback_active(config, until, now):
    end = _lease_deadline(config, now)
    if end is None:
        return False
    try:
        return now < stamp(until) <= end
    except (TypeError, ValueError, OverflowError):
        return False


def _confirmed_presence(record, config, now):
    if (not isinstance(record, dict) or record.get("stale") is not False
            or record.get("state") not in ("home", "away")):
        return False
    try:
        seen = stamp(record.get("last_seen") or record.get("observed_at"))
        ttl = config.get("presence_ttl_minutes", 90)
        return (type(ttl) is int and 5 <= ttl <= 1440
                and -timedelta(seconds=FUTURE_SKEW_SECONDS) <= now - seen < timedelta(minutes=ttl))
    except (TypeError, ValueError, OverflowError):
        return False


def _explicit_trip_windows(snapshot, config, now):
    if not calendar_fresh(snapshot.get("last_sync"), now, config.get("kids_stale_minutes", 30),
                          failed=bool(snapshot.get("error"))):
        return
    spans = clean_trip_days(snapshot.get("trip_days"))
    try:
        spans += clean_trip_days(json.loads(config.get("planned_trip_days", "[]")))
    except (ValueError, TypeError, RecursionError):
        pass
    zone = ZoneInfo(config["timezone"])
    for span in spans:
        try:
            start, end = (datetime.combine(date.fromisoformat(span[key]), time(), zone).astimezone(timezone.utc)
                          for key in ("start_date", "end_date"))
        except (ValueError, OverflowError):
            continue
        yield start, end


def _travel_windows(snapshot, config, bookings, now, operating_status):
    yield from _explicit_trip_windows(snapshot, config, now)
    provider = fresh_status(operating_status, now)
    flights = snapshot.get("flights")
    for row in flights if isinstance(flights, (list, tuple)) else ():
        if (not isinstance(row, dict) or row.get("cancelled") is True
                or row.get("status") in ("cancelled", "canceled", "inactive")):
            continue
        try:
            start, end = stamp(row["start"]), stamp(row["end"])
            if not timedelta(0) < end - start <= timedelta(days=2):
                continue
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if (provider.get("status") == "fresh" and provider.get("source") == SOURCE
                and provider.get("cancelled") is True and provider.get("provider_flight_id")
                and row.get("id") and provider.get("flight_id") == row["id"]
                and all(provider.get(key) == row.get(key) for key in ("number", "origin", "destination"))):
            continue
        # A matched, delayed flight can still indicate travel past its scheduled end.
        if isinstance(provider.get("times"), dict) and gate_follow_window(row, now, provider):
            yield now, now + LEASE
        first = start - TRAVEL_BUFFER
        if row.get("report"):
            try:
                report = stamp(row["report"])
                if start - timedelta(hours=4) <= report < first:
                    first = report
            except (TypeError, ValueError, OverflowError):
                pass
        yield first, end + TRAVEL_BUFFER
    for row in bookings if isinstance(bookings, (list, tuple)) else ():
        if (not isinstance(row, dict) or row.get("traveler", "chris") != "chris"
                or row.get("status") not in ("confirmed", "listed", "jumpseat_requested", "flown")):
            continue
        try:
            start, end = reservation_schedule(row)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        yield start - TRAVEL_BUFFER, end + TRAVEL_BUFFER


def public_briefing_expiry(config, snapshot, bookings, chris_presence, now, *, operating_status=None):
    """Return a short display deadline. Never return or modify a phone state."""
    expiry = _lease_deadline(config, now)
    if expiry is None or not isinstance(snapshot, dict) or snapshot.get("demo") is not False:
        return None
    now = now.astimezone(timezone.utc)
    if _confirmed_presence(chris_presence, config, now):
        return None
    for start, finish in _travel_windows(snapshot, config, bookings, now, operating_status):
        if start <= now < finish:
            return None
        if now < start < expiry:
            expiry = start
    return expiry
