"""Pure household display policy. Unknown presence never grants privacy.

Upstream integrations own identity, freshness and card validation. This module
does no I/O and never infers a person's physical presence from a flight roster.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from . import camera_rotation
from .outlook import ACTIVITIES_PER_PAGE, activity_agenda, calendar_fresh, trip_preview
from .personal import dinner_daily_window, dinner_meal_date, personal_card_visible
from .card_preferences import card_enabled


HOME_BRIEFING_VIEWS = {
    "home_headlines": ("headlines", "home_briefing_enabled"),
    "home_events": ("events", "home_briefing_enabled"),
    "guest_ops": ("guest_ops", "guest_ops_enabled"),
    "guest_staying": ("guest_staying", "guest_ops_details_enabled"),
    "guest_messages": ("guest_messages", "guest_ops_details_enabled"),
    "guest_calendar": ("guest_calendar", "guest_calendar_enabled"),
}
HEADLINES_PER_PAGE = 2
LOCAL_EVENTS_PER_PAGE = 2
MAX_HEADLINES = 6
GUEST_ROWS_PER_PAGE = 4
GUEST_MESSAGES_PER_PAGE = 2
GUEST_CALENDAR_PER_PAGE = 7


def visible_civic_alerts(status, config, now):
    snapshot = status.get("snapshot") or {}
    if (config.get("demo") is True or snapshot.get("demo") is not False
            or status.get("backend_available", True) is not True or family_focus_active(status, config, now)):
        return []
    from .civic_alerts import visible_alerts
    return visible_alerts(status.get("civic_alerts"), now)


def _time(value):
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, str):
        try:
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return result if result.tzinfo is not None else None


def _now(value):
    return _time(value) or datetime.now(timezone.utc)


def _known(record, state):
    return isinstance(record, dict) and record.get("stale") is False and record.get("state") == state


def both_adults_away(presence):
    """Pause paid lookups only when both records in a fresh snapshot say Away."""
    return isinstance(presence, dict) and all(_known(presence.get(person), "away") for person in ("chris", "lisa"))


def either_adult_home(presence):
    return isinstance(presence, dict) and any(_known(presence.get(person), "home") for person in ("chris", "lisa"))


def home_briefing_sections(status, config, now):
    """Return eligible sections without trusting a previously computed Home flag."""
    payload = status.get("home_briefing")
    snapshot = status.get("snapshot")
    demo = snapshot.get("demo") if isinstance(snapshot, dict) else status.get("demo")
    if not isinstance(payload, dict) or demo is not False or status.get("backend_available") is not True:
        return {}
    from .home_briefing import PUBLIC_SECTIONS, enabled, visible_sections

    if not enabled(config):
        return {}

    presence = status.get("presence")
    chris = presence.get("chris") if isinstance(presence, dict) else None
    if _known(chris, "away"):
        return {}
    seen = _time(chris.get("last_seen") or chris.get("observed_at")) if _known(chris, "home") else None
    ttl = config.get("presence_ttl_minutes", 90)
    phone_home = seen is not None and type(ttl) is int and -300 <= (now - seen).total_seconds() < ttl * 60
    checkin_until = _time(status.get("host_checkin_until"))
    host_allowed = phone_home or (checkin_until is not None and now < checkin_until)
    if not host_allowed:
        from .briefing_fallback import public_briefing_fallback_active
        if not public_briefing_fallback_active(config, status.get("public_briefing_fallback_until"), now):
            return {}
    if not host_allowed or family_focus_active(status, config, now):
        payload = {section: payload[section] for section in PUBLIC_SECTIONS if section in payload}
    fresh = visible_sections(payload, now, config.get("timezone", "UTC"))
    if config.get("guest_ops_details_enabled") is not True:
        if fresh.get("guest_ops", {}).get("detail") is True:
            fresh.pop("guest_ops", None)
        fresh.pop("guest_staying", None)
        fresh.pop("guest_messages", None)
        fresh.pop("guest_calendar", None)
    if config.get("guest_ops_enabled") is not True:
        for section in ("guest_ops", "guest_staying", "guest_messages", "guest_calendar"):
            fresh.pop(section, None)
    if not fresh.get("guest_staying", {}).get("rows"):
        fresh.pop("guest_staying", None)
    if "guest_messages" in fresh and config.get("guest_ops_support_mail_enabled") is not True:
        messages = fresh["guest_messages"]
        messages["rows"] = [row for row in messages["rows"] if row.get("source") != "airbnb_mail"]
        if not messages["rows"]:
            fresh.pop("guest_messages")
    return {section: fresh[section] for section, flag in HOME_BRIEFING_VIEWS.values()
            if config.get(flag) is True and section in fresh}


def guest_operations_tomorrow(config, now):
    """Return the board-local target date once the evening cutoff passes."""
    try:
        local = now.astimezone(ZoneInfo(config.get("timezone") or "UTC"))
    except (TypeError, ValueError, OverflowError, ZoneInfoNotFoundError):
        return None
    return (local.date() + timedelta(days=1)).isoformat() if local.hour >= 17 else None


def guest_operations_display_rows(rows, config, now):
    tomorrow = guest_operations_tomorrow(config, now)
    return [row for row in rows if row["date"] == tomorrow] if tomorrow else rows


def guest_operations_summary(status, config, now, sections=None):
    if config.get("guest_ops_summary_enabled") is not True:
        return {}
    from .host_operations_focus import operations_summary

    if sections is None:
        sections = home_briefing_sections(status, config, now)
    summary = operations_summary(sections, now, config.get("timezone", "UTC"), status.get("guest_ops_focus"))
    if summary:
        summary["rows"] = guest_operations_display_rows(summary["rows"], config, now)
    return summary


def _flights(status, config):
    snapshot = status.get("snapshot") or {}
    if not isinstance(snapshot, dict) or snapshot.get("demo"):
        return []
    result = []
    for flight in snapshot.get("flights") or []:
        if not isinstance(flight, dict) or flight.get("deadhead") and not config.get("show_deadheads", True):
            continue
        start, end = _time(flight.get("start")), _time(flight.get("end"))
        if start and end and start < end:
            result.append((flight, start, end))
    return sorted(result, key=lambda entry: entry[1])


def _priority_flight(status, config, now):
    from .flight_alerts import fresh_status, within_tracking_window
    live_status = fresh_status(status.get("operating_status"), now)
    confirmed = live_status.get("status") == "fresh" or (
        config.get("flight_focus_only") is True and live_status.get("status") == "stale")
    arrived_id = (status.get("recent_vps_arrival") or {}).get("flight_id") if recent_vps_arrival(status, now) else None
    if (config.get("flightaware_enabled") is True and confirmed
            and live_status.get("source") == "FlightAware AeroAPI"
            and live_status.get("provider_flight_id")
            and live_status.get("phase") in {"departed_gate", "airborne"}):
        matched = next((flight for flight, _, _ in _flights(status, config)
                        if flight.get("id") != arrived_id and flight.get("id") == live_status.get("flight_id")
                        and (flight.get("origin"), flight.get("destination")) ==
                        (live_status.get("origin"), live_status.get("destination"))
                        and not flight.get("deadhead") and within_tracking_window(flight, now,
                            live_status if config.get("flightaware_household_gate_tracking_enabled") is True else None)), None)
        if matched:
            return matched
    def minutes(key):
        value = config.get(key, 60)
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1440 else 60
    before = timedelta(minutes=minutes("flight_window_before_minutes"))
    after = timedelta(minutes=minutes("flight_window_after_minutes"))
    candidates = [entry for entry in _flights(status, config)
                  if entry[0].get("id") != arrived_id and entry[1] - before <= now < entry[2] + after]
    if not candidates:
        return None
    def order(entry):
        flight, start, end = entry
        phase = 0 if start <= now < end else 1 if now < start else 2
        return phase, abs((start - now).total_seconds())
    return min(candidates, key=order)[0]


def recent_vps_arrival(status, now=None):
    """A short actual-arrival exception for the local map, never presence."""
    now = _now(now)
    record = status.get("recent_vps_arrival") if isinstance(status, dict) else None
    snapshot = status.get("snapshot") if isinstance(status, dict) else None
    if (not isinstance(record, dict) or not isinstance(snapshot, dict) or snapshot.get("demo") is not False
            or record.get("destination") != "VPS" or record.get("source") != "FlightAware AeroAPI"
            or record.get("basis") not in {"actual_on", "actual_in"} or not record.get("flight_id")):
        return False
    arrived = _time(record.get("arrived_at"))
    if arrived is None or not timedelta(0) <= now - arrived < timedelta(hours=1):
        return False
    return any(isinstance(row, dict) and row.get("id") == record["flight_id"]
               and row.get("destination") == "VPS" and not row.get("deadhead")
               for row in snapshot.get("flights") or [])


def household_context(status, config, now=None):
    """Return explicit booleans; every private-room condition must be known."""
    status, config, now = status or {}, config or {}, _now(now)
    presence = status.get("presence") or {}
    chris = presence.get("chris") if isinstance(presence, dict) else None
    lisa = presence.get("lisa") if isinstance(presence, dict) else None
    kids = status.get("kids")
    result = {"chris_home": _known(chris, "home"), "chris_away": _known(chris, "away"),
              "lisa_home": _known(lisa, "home"), "lisa_away": _known(lisa, "away"),
              "kids_home": _known(kids, "home"), "kids_away": _known(kids, "away")}
    result["private_lisa"] = bool(config.get("lisa_private_enabled") is True
                                  and config.get("guest_mode", False) is False
                                  and result["lisa_home"] and result["chris_away"] and result["kids_away"])
    # A real roster can control display timing while a phone is in airplane
    # mode. This is a display choice, never evidence of physical presence.
    result["flight_priority"] = _priority_flight(status, config, now) is not None
    result["recent_vps_arrival"] = recent_vps_arrival(status, now)
    # Only the phone may establish that Chris has physically left home.
    result["trip_away"] = result["chris_away"]
    return result


def _visible(item, now, *, require_window=False):
    if not isinstance(item, dict):
        return False
    start = _time(item.get("display_start") or item.get("start"))
    end = _time(item.get("display_end") or item.get("end") or item.get("expires_at"))
    if require_window and (start is None or end is None):
        return False
    return not (start and now < start or end and now >= end)


def filter_personal_items(items, status, config, now=None):
    """Keep active household cards; a configured kids filter fails closed."""
    now = _now(now)
    if config.get("personal_enabled", True) is not True:
        return []
    context = household_context(status, config, now)
    return [dict(item) for item in items or [] if personal_card_visible(item, config, now)
            and not (item.get("kind") == "dinner" and config.get("kids_filter_enabled") is True and not context["kids_home"])]


def kids_home_current(status, config, now=None):
    """Recheck a dated custody observation, not a cached room boolean."""
    now = _now(now)
    kids = status.get("kids") if isinstance(status, dict) else None
    if not _known(kids, "home"):
        return False
    observed, until = _time(kids.get("last_sync")), _time(kids.get("until"))
    age = config.get("kids_stale_minutes", 30)
    age = age if type(age) in (int, float) and math.isfinite(age) and 1 <= age <= 1440 else 30
    return bool(observed and until and timedelta(minutes=-5) <= now - observed <= timedelta(minutes=age) and now < until)


def _family_window_day(status, config, now):
    """Local date of an eligible family afternoon, independent of display preferences."""
    outlook = status.get("custody_outlook")
    if (config.get("guest_mode") or config.get("demo") or status.get("demo")
            or (status.get("snapshot") or {}).get("demo")
            or status.get("backend_available", True) is not True
            or config.get("kids_filter_enabled", True) is not True
            or not isinstance(outlook, dict) or outlook.get("stale") is not False):
        return None
    try:
        zone = ZoneInfo(config.get("timezone") or outlook.get("timezone") or "UTC")
        local = now.astimezone(zone)
    except (TypeError, ValueError, OverflowError, ZoneInfoNotFoundError):
        return None
    if not 14 * 60 + 30 <= local.hour * 60 + local.minute < 19 * 60:
        return None
    if (not kids_home_current(status, config, now) or status["kids"].get("parent", "Mom") != "Mom"
            or not calendar_fresh(outlook.get("last_sync"), now, config.get("kids_stale_minutes", 30))):
        return None
    # The ten-day board labels travel days and change days separately. A
    # partial interval with Mom on one of those days is not a Mom's House day.
    day = local.date().isoformat()
    trips = outlook.get("custody_trip_days", {})
    days = outlook.get("days")
    if not isinstance(days, list) or not isinstance(trips, dict) or day in trips:
        return None
    states = [row.get("state") for row in days if isinstance(row, dict) and row.get("date") == day]
    return day if states == ["home"] else None


def family_focus_active(status, config, now):
    """Apply the shared exception before filtering the TV payload and each card."""
    day = _family_window_day(status, config, now)
    return bool(day and not camera_rotation.includes(status.get("_family_rotation"), day))


def dessert_dates(status, config, now):
    """Only the household's current dinner window can show saved dessert titles."""
    if (config.get("personal_enabled", True) is not True or config.get("dinner_cards_visible", True) is not True
            or config.get("dinner_options_enabled") is not True or config.get("guest_mode", False) is not False
            or config.get("demo") is True or status.get("demo") is True
            or (status.get("snapshot") or {}).get("demo") is True
            or status.get("backend_available", True) is not True
            or config.get("kids_filter_enabled") is True and not kids_home_current(status, config, now)):
        return ()
    window = dinner_daily_window(config, now)
    if not window or not window[0] <= now < window[1]:
        return ()
    today = window[0].date()
    return today.isoformat(), (today + timedelta(days=1)).isoformat()


def dessert_text(title):
    if isinstance(title, str) and 0 < len(title) <= 80 and title.strip() and title.isprintable():
        return title.strip()
    return None


def dessert_title(status, config, now, day):
    """Recheck the TV-only projection when paused, offline, or crossing a boundary."""
    options = status.get("dinner_options")
    selected = options.get("selected_desserts") if isinstance(options, dict) else None
    if not isinstance(selected, dict) or day.isoformat() not in dessert_dates(status, config, now):
        return None
    return dessert_text(selected.get(day.isoformat()))


def pending_dinner(status, config, now=None, *, tomorrow=False):
    """Keep snack hours in the deck whenever the children are known Home."""
    if tomorrow:
        options = status.get("dinner_options")
        if not isinstance(options, dict) or not options.get("selected_desserts"):
            return None
    now = _now(now)
    if (config.get("personal_enabled", True) is not True or config.get("dinner_cards_visible", True) is not True
            or config.get("demo") is True or status.get("demo") is True
            or (status.get("snapshot") or {}).get("demo") is True
            or status.get("backend_available", True) is not True or not kids_home_current(status, config, now)):
        return None
    window = dinner_daily_window(config, now)
    if window is None or not window[0] <= now < window[1]:
        return None if tomorrow else {"kind": "dinner", "dinner_pending": True, "snack_only": True}
    first, last = window
    if tomorrow:
        first, last = first + timedelta(days=1), last + timedelta(days=1)
    dessert = dessert_title(status, config, now, first.date())
    if tomorrow and not dessert:
        return None
    if any(dinner_meal_date(item, config) == first.date() and personal_card_visible(item, config, now)
           for item in status.get("personal_items") or []):
        return None
    return {"kind": "dinner", "dinner_pending": True, "tomorrow_pending": tomorrow,
            "title": "MAIN TO BE DECIDED" if dessert else "MENU TO BE DECIDED",
            "timezone": first.tzinfo.key, "start": first.isoformat(), "end": last.isoformat()}


def dinner_options_visible(status, config, now=None):
    """Daily ideas require dated Kids Home, current generation and no selection.

    This view is never a presence observation, an alert, or a cached private
    boolean. Missing/expired backend data fails closed even during manual pause.
    """
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    now = _now(now)
    if (not isinstance(status, dict) or config.get("personal_enabled", True) is not True
            or config.get("dinner_options_enabled") is not True
            or config.get("demo") is True or status.get("demo") is True
            or isinstance(status.get("snapshot"), dict) and status["snapshot"].get("demo") is True
            or config.get("dinner_options_card_visible", True) is not True
            or status.get("backend_available", True) is not True
            or status.get("dinner_today_selected") is not False):
        return False
    kids, options = status.get("kids"), status.get("dinner_options")
    if not kids_home_current(status, config, now) or not isinstance(options, dict) or options.get("status") != "ready":
        return False
    try:
        zone = ZoneInfo(config.get("timezone", "UTC"))
        local = now.astimezone(zone)
        if not (5, 0) <= (local.hour, local.minute) < (19, 0) or options.get("date") != local.date().isoformat():
            return False
        generated = _time(options.get("generated_at"))
        if not generated or generated > now or generated.astimezone(zone).date() != local.date():
            return False
    except (ValueError, TypeError, OverflowError, ZoneInfoNotFoundError):
        return False
    if (not isinstance(options.get("generation"), str) or not re.fullmatch(r"[a-f0-9]{24}", options["generation"])
            or not _valid_dinner_rows(options.get("options"))):
        return False
    page = status.get("dinner_page", 0)
    return page == 0 or page == 1 and _has_dinner_extras(options, config)


def _has_dinner_extras(options, config):
    return config.get("guest_mode", False) is False and _valid_dinner_rows(options.get("extras"), extras=True)


def _valid_dinner_rows(rows, *, extras=False):
    """Keep the four daily ideas intact if the optional second page is missing or invalid."""
    if not isinstance(rows, list) or len(rows) not in ((1, 2) if extras else (4,)):
        return False
    slots = (5, 6) if extras else (1, 2, 3, 4)
    dessert_slot = 5 if extras else 4
    numbers = set()
    def plain(value, maximum, *, empty=False):
        return (isinstance(value, str) and (empty or bool(value.strip())) and len(value) <= maximum
                and not any(ord(char) < 32 or ord(char) == 127 or 0xD800 <= ord(char) <= 0xDFFF
                            or char in "\u2028\u2029" for char in value))
    for row in rows:
        if (not isinstance(row, dict) or set(row) - {"number", "title", "sides", "minutes", "image_data", "dessert"}
                or type(row.get("number")) is not int or row["number"] not in slots or row["number"] in numbers
                or "dessert" in row and (row["dessert"] is not True or row["number"] != dessert_slot)
                or not plain(row.get("title"), 80) or not plain(row.get("sides", ""), 120, empty=True)
                or type(row.get("minutes")) is not int or not 1 <= row["minutes"] <= 120):
            return False
        data = row.get("image_data")
        if data is not None and (not isinstance(data, str) or len(data) > 1_100_000 or not data.startswith("data:image/png;base64,")):
            return False
        numbers.add(row["number"])
    return True


def _cards(value):
    if isinstance(value, list):
        return [card for card in value if isinstance(card, dict)]
    if isinstance(value, dict):
        return _cards(value.get("cards", []))
    return []


def _has_source(card):
    source = card.get("source")
    name = source.get("name") if isinstance(source, dict) else source
    url = card.get("source_url") or card.get("url") or (source.get("url") if isinstance(source, dict) else None)
    try:
        parsed = urlsplit(url or "")
    except ValueError:
        return False
    return bool(isinstance(name, str) and name.strip() and parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password)


def _fresh_health(card, config, now):
    if card.get("stale") is True or not _has_source(card):
        return False
    published = _time(card.get("published_at") or card.get("source_date"))
    fetched = _time(card.get("fetched_at") or card.get("observed_at") or card.get("updated_at"))
    if not published or not fetched or published > now + timedelta(minutes=5):
        return False
    age = config.get("health_max_age_hours", 168)
    age = age if isinstance(age, (int, float)) and not isinstance(age, bool) and 1 <= age <= 8760 else 168
    return timedelta(minutes=-5) <= now - fetched <= timedelta(hours=age)


def _message_allowed(card, profile=None):
    # Connectors supply metadata only after sender/category filtering. Retain a
    # second explicit category check so arbitrary inbox content cannot slip in.
    category = str(card.get("category") or card.get("source_kind") or "").lower()
    allowed = {"rental", "lawyer"} if profile == "chris" else {"personal"} if profile == "lisa" else set()
    return category in allowed and card.get("filtered", True) is not False


def card_visible(view, card, context, config, now=None):
    """A final renderer gate for a slot retained while presence changes."""
    if not isinstance(card, dict) or not isinstance(context, dict) or not _visible(card, _now(now)):
        return False
    private = (config.get("lisa_private_enabled") is True and config.get("guest_mode", False) is False
               and context.get("private_lisa") is True and context.get("lisa_home") is True
               and context.get("chris_away") is True and context.get("kids_away") is True)
    if view == "message":
        profile = card.get("profile") or card.get("owner") or card.get("recipient")
        return config.get("guest_mode", False) is False and config.get("messages_enabled") is True and _message_allowed(card, profile) and bool(
            context.get("chris_home") is True if profile == "chris" else
            private if profile == "lisa" else False)
    if view == "inspiration":
        profile = card.get("profile") or card.get("owner") or config.get("inspiration_profile") or "lisa"
        return config.get("inspiration_enabled") is True and (profile == "public" or profile == "lisa" and private)
    if view == "health":
        return config.get("health_enabled") is True and private and _fresh_health(card, config, _now(now))
    if view == "layover":
        return context.get("chris_away") is True and _visible(card, _now(now), require_window=True)
    if view == "local_visit":
        return config.get("local_visits_enabled", True) is True and _visible(card, _now(now), require_window=True)
    return False


def _operating_map_available(status, selected, config, now, *, allow_landed=False):
    """Only an independently fresh, exactly associated provider position."""
    from .flight_alerts import fresh_status
    current = fresh_status(status.get("operating_status"), now)
    live = status.get("operating_live")
    if (config.get("flightaware_enabled") is not True or config.get("demo") is True
            or (status.get("snapshot") or {}).get("demo") is not False
            or not isinstance(selected, dict) or selected.get("deadhead") or not isinstance(live, dict)
            or current.get("status") != "fresh" or current.get("source") != "FlightAware AeroAPI"
            or (current.get("phase") not in ("scheduled", "departed_gate", "airborne")
                and not (allow_landed and current.get("phase") == "landed"))
            or current.get("cancelled") is True or current.get("diverted") is True
            or current.get("flight_id") != selected.get("id") or live.get("flight_id") != selected.get("id")
            or not current.get("provider_flight_id") or current["provider_flight_id"] != live.get("provider_flight_id")
            or (current.get("origin"), current.get("destination")) != (selected.get("origin"), selected.get("destination"))
            or live.get("source") not in {"FlightAware", "FlightAware AeroAPI"}):
        return False
    observed = _time(live.get("observed_at"))
    latitude, longitude = live.get("latitude"), live.get("longitude")
    return bool(observed and timedelta(0) <= now - observed <= timedelta(seconds=300)
                and all(type(value) in (int, float) and math.isfinite(value) for value in (latitude, longitude))
                and -85 <= latitude <= 85 and -180 <= longitude <= 180)


def build_rotation(status, config, now=None, *, static_cards_open=True):
    """Build stable, ordered slots for the GUI: key/view/duration_seconds/item.

    Individual item slots make independent card expiry and manual selection
    deterministic. Every caller should rebuild the list as presence changes.
    """
    status, config, now = status or {}, config or {}, _now(now)
    context = household_context(status, config, now)
    duration = config.get("rotation_seconds", 15)
    duration = duration if isinstance(duration, (int, float)) and not isinstance(duration, bool) and 3 <= duration <= 300 else 15
    focus = config.get("flight_focus_seconds", 60)
    focus = focus if isinstance(focus, (int, float)) and not isinstance(focus, bool) and 3 <= focus <= 600 else 60
    entries = []
    def add(view, key=None, item=None, seconds=None, **extra):
        if not card_enabled(view, config, item):
            return
        from .card_preferences import duration_override
        entry = {"key": key or view, "view": view,
                 "duration_seconds": duration_override(view, config, item) or seconds or duration, **extra}
        if item is not None:
            entry["item"] = dict(item)
        entries.append(entry)

    if status.get("setup_required") is True:
        add("setup", item=status.get("setup") if isinstance(status.get("setup"), dict) else {})
    selected = _priority_flight(status, config, now) if context["flight_priority"] else status.get("selected_flight")
    snapshot = status.get("snapshot") or {}
    family_day = _family_window_day(status, config, now)
    show_all = bool(family_day and camera_rotation.includes(status.get("_family_rotation"), family_day))
    family_focus = bool(family_day and not show_all)
    # Keep the family pages up and restore even the short-lived hosting
    # cards during the exception. All sections still require fresh permission.
    static_cards_open = static_cards_open or show_all
    preview = {} if family_focus else trip_preview(
        snapshot, config, now, exclude_id=selected.get("id") if context["flight_priority"] and selected else None)
    # Current-flight-only applies to flight views, not the family's short cards.
    # Outside current flight focus, the owner's normal preview remains useful.
    strict = config.get("flight_focus_only") is True and context["flight_priority"]
    operating_map = _operating_map_available(status, selected, config, now)
    if snapshot.get("demo") or context["flight_priority"]:
        views = ("details", "operating_map" if operating_map else "map") + (() if strict else ("schedule",))
        for view in views:
            add(view, seconds=focus if context["flight_priority"] and view in {"details", "map", "operating_map"} else duration,
                selected_flight=selected)
    elif not preview:
        add("home")
    from .buzz_board import buzz_summary
    buzz = buzz_summary(status, config, now)
    if buzz:
        add("buzz_board")
        if card_enabled("flight_scene", config):
            from .flight_scene_data import flight_scene
            scene = flight_scene(status, now, config)
            if scene:
                # Hold bounded gate, taxi and arrival views automatically.
                # Manual stepping, pause and explicit media playback still win.
                hold = (("ground_event_kind" in scene and
                         (not scene.get("gate_preview") or not scene.get("motion_disabled")))
                        or scene.get("arrival_stage") in ("approach", "rollout"))
                controls = {"arrival_hold": True} if hold else {}
                if scene.get("taxi_replays"):
                    controls["taxi_replays"] = scene["taxi_replays"]
                add("flight_scene", seconds=max(23, duration) if scene.get("gate_preview") else duration, **controls)
    if not any(entry["view"] == "home" for entry in entries):
        from .home_actions import visible_actions

        if visible_actions(status, config, now):
            add("home")
    for alert in visible_civic_alerts(status, config, now):
        add("civic_alert", "civic_alert:" + alert["id"], alert, seconds=max(duration, 20))
    if preview and not strict:
        for page in range((len(preview["flights"]) + 2) // 3):
            for view in ("trip_summary", "trip_map"):
                add(view, f"{view}:{page}", trip_page=page, trip_preview=preview)
    if config.get("nearby_enabled") is True and snapshot.get("demo") is not True:
        from .feeds import _nearby_fresh
        inner = status.get("nearby", [])
        # Accept a confirmed empty ring, but recheck retained positions that
        # can expire between the GUI's backend polls.
        nearby_ready = (status.get("nearby_status") == "ready" and status.get("backend_available", True) is True
                        and isinstance(inner, list)
                        and (not inner or any(isinstance(row, dict) and _nearby_fresh(row, now) for row in inner)))
        add("nearby", manual_only=not nearby_ready)
    if config.get("weather_enabled") is True and snapshot.get("demo") is False:
        add("weather")
    from .trip_weather import HOME_AIRPORT, airport_today_eligible, preview_airports, trip_weather_eligible
    airport_weather = status.get("trip_weather")
    if airport_today_eligible(status, config):
        today = airport_weather.get("today_airport") if isinstance(airport_weather, dict) else None
        airport = today if isinstance(today, dict) and today.get("icao") == HOME_AIRPORT else {"iata": "VPS", "icao": HOME_AIRPORT}
        add("airport_today", item=airport)
    section = status.get("national_radar")
    if (config.get("national_radar_enabled") is True and snapshot.get("demo") is False
            and isinstance(section, dict) and section.get("status") not in {None, "demo", "off", "idle", "outside_window"}):
        add("national_radar")
    from .flight_alerts import fresh_status, within_tracking_window
    operating = fresh_status(status.get("operating_status"), now)
    tracked = status.get("operating_flight")
    if (config.get("flightaware_enabled") is True and snapshot.get("demo") is False
            and isinstance(tracked, dict) and within_tracking_window(tracked, now,
                operating if config.get("flightaware_household_gate_tracking_enabled") is True else None)
            and (not strict or isinstance(selected, dict) and tracked.get("id") == selected.get("id"))
            and any(flight.get("id") == tracked.get("id") for flight, _, _ in _flights(status, config))):
        add("flight_status", "flight_status:" + str(tracked.get("id") or "current"))
    if (isinstance(tracked, dict) and status.get("flight_context") and status.get("backend_available", True) is True
            and (not strict or isinstance(selected, dict) and tracked.get("id") == selected.get("id"))):
        from .flight_brief_view import brief_rows
        if brief_rows(status["flight_context"], config):
            add("flight_brief", "flight_brief:" + str(tracked.get("id") or "current"))
    if (config.get("trip_weather_enabled") is True and isinstance(airport_weather, dict)
            and trip_weather_eligible(status, config, now)):
        received = {(row.get("iata"), row.get("icao")): row for row in _cards(airport_weather.get("airports"))[:4]
                    if isinstance(row.get("iata"), str) and isinstance(row.get("icao"), str)}
        for target in preview_airports(snapshot, config, now):
            code = target["iata"]
            airport = received.get((code, target["icao"]), {}) | target
            for page in range(max(1, math.ceil(len(airport["windows"]) / 2))):
                add("trip_weather", f"trip_weather:{code}:{page}", item=airport, weather_page=page)
    section = status.get("airport_alerts")
    if (config.get("airport_alerts_enabled") is True and snapshot.get("demo") is False
            and isinstance(section, dict) and section.get("status") == "ready" and _cards(section.get("events"))):
        fetched, issued = _time(section.get("fetched_at")), _time(section.get("issued_at"))
        if (fetched and issued and timedelta(0) <= now - fetched < timedelta(seconds=600)
                and timedelta(0) <= now - issued < timedelta(seconds=900)):
            add("airport_alerts")
    outlook = status.get("custody_outlook") or {}
    from .chris_agenda import PER_PAGE, permitted, visible_rows
    if status.get("backend_available", True) is True and snapshot.get("demo") is False and permitted(config, context):
        events, tasks = visible_rows(status.get("chris_agenda"), now, config.get("timezone", "UTC"))
        for page in range(math.ceil(max(len(events), len(tasks)) / PER_PAGE)):
            add("chris_agenda", f"chris_agenda:{page}", agenda_page=page)
    from .visit_activity import permitted as visit_permitted, visible_activity
    if (status.get("backend_available") is True and snapshot.get("demo") is False
            and visit_permitted(config, context)
            and visible_activity(status.get("visit_activity"), now, config.get("timezone", "UTC"))):
        add("visit_activity")
    briefing = home_briefing_sections(status, config, now)
    host_summary = guest_operations_summary(status, config, now, briefing)
    if host_summary and (static_cards_open or (guest_operations_tomorrow(config, now) and any(
            row["arrivals"] or row["departures"] for row in host_summary["rows"]))):
        add("guest_summary")
    for view in (("guest_ops", "guest_staying", "guest_messages") if static_cards_open else ()):
        section = briefing.get(view)
        if section is None:
            continue
        if section.get("detail") is True:
            rows = section["rows"]
            if view == "guest_ops":
                rows = guest_operations_display_rows(rows, config, now)
            count = len(rows)
            page_size = GUEST_MESSAGES_PER_PAGE if view == "guest_messages" else GUEST_ROWS_PER_PAGE
            for page in range(max(1, math.ceil(count / page_size))):
                add(view, f"{view}:{page}", briefing_page=page)
        else:
            add(view)
    if static_cards_open and "guest_calendar" in briefing:
        count = len(briefing["guest_calendar"]["rows"])
        for page in range(math.ceil(count / GUEST_CALENDAR_PER_PAGE)):
            add("guest_calendar", f"guest_calendar:{page}", seconds=max(duration, 20), briefing_page=page)
    if "headlines" in briefing:
        count = min(len(briefing["headlines"]["rows"]), MAX_HEADLINES)
        for page in range(math.ceil(count / HEADLINES_PER_PAGE)):
            add("home_headlines", f"home_headlines:{page}", briefing_page=page)
    if "events" in briefing:
        count = len(briefing["events"]["rows"])
        pages = math.ceil(count / LOCAL_EVENTS_PER_PAGE)
        # Stable slots let the cursor turn pages without resetting the deck
        # when the GUI rebuilds this list for every frame.
        for slot in range(min(2, pages)):
            add("home_events", "home_events" if slot == 0 else "home_events:1",
                briefing_page=slot, event_slot=slot, event_pages=pages)
    family_cards_open = static_cards_open or family_focus
    if family_cards_open and config.get("custody_outlook_enabled", True) and outlook.get("days"):
        add("custody_outlook")
    if family_cards_open and snapshot.get("demo") is not True and card_enabled("today_activities", config):
        agenda = activity_agenda(outlook, config, now, backend_available=status.get("backend_available", True))
        if agenda is not None:
            pages = max(1, math.ceil(len(agenda["rows"]) / ACTIVITIES_PER_PAGE))
            for page in range(pages):
                add("today_activities", f"today_activities:{page}", agenda_page=page)
    # Join snacks and meals to the family calendar without inheriting its timeout.
    pending = pending_dinner(status, config, now)
    if pending is not None:
        add("personal", "personal:dinner-pending", pending)
    if dinner_options_visible(status, config, now):
        add("dinner_options")
        if _has_dinner_extras(status["dinner_options"], config):
            add("dinner_options", "dinner_options:extras", dinner_page=1)
    # Preserve the original fallback keys when separating meals from appointments.
    personal = filter_personal_items(status.get("personal_items"), status, config, now)
    for index, item in enumerate(personal):
        if item.get("kind") == "dinner":
            add("personal", "personal:" + str(item.get("id") or index), item)
    tomorrow = pending_dinner(status, config, now, tomorrow=True)
    if tomorrow is not None:
        add("personal", "personal:tomorrow-dessert", tomorrow)
    if config.get("local_visits_enabled", True):
        for item in _cards(status.get("local_visits")):
            if card_visible("local_visit", item, context, config, now):
                add("local_visit", "local_visit:" + str(item.get("id")), item)
    for item in _cards(status.get("flight_watches"))[:5]:
        add("flight_watch", "flight_watch:" + str(item.get("id")), item)
    if snapshot.get("demo") is False and status.get("backend_available", True) is True:
        from .personal_travel import ROWS_PER_PAGE, visible_travel
        from .personal_tracking_view import tracking_rows
        for row in tracking_rows(status, config, now):
            add("personal_tracking", "personal_tracking:" + row["id"], row)
        travel = visible_travel(status.get("personal_travel"), config, now)
        for start in range(0, len(travel), ROWS_PER_PAGE):
            add("personal_travel", f"personal_travel:{start // ROWS_PER_PAGE}",
                {"legs": travel[start:start + ROWS_PER_PAGE]})
    for index, item in enumerate(personal):
        if item.get("kind") != "dinner":
            add("personal", "personal:" + str(item.get("id") or index), item)
    messages = status.get("messages") or {}
    if isinstance(messages, dict) and config.get("messages_enabled") is True and config.get("guest_mode", False) is False:
        for profile, allowed in (("chris", context["chris_home"]), ("lisa", context["private_lisa"])):
            if not allowed:
                continue
            for index, item in enumerate(_cards(messages.get(profile))[:8]):
                if _visible(item, now) and _message_allowed(item, profile):
                    add("message", f"message:{profile}:" + str(item.get("id") or index), {**item, "profile": profile})
    if config.get("inspiration_enabled") is True:
        inspiration = status.get("inspiration", status.get("inspiration_cards", []))
        for index, item in enumerate(_cards(inspiration)[:8]):
            profile = item.get("profile") or item.get("owner") or config.get("inspiration_profile") or "lisa"
            if _visible(item, now) and (profile == "public" or profile == "lisa" and context["private_lisa"]):
                add("inspiration", "inspiration:" + str(item.get("id") or index), item)
    if config.get("health_enabled") is True and context["private_lisa"]:
        for index, item in enumerate(_cards(status.get("health", status.get("health_cards", [])))[:8]):
            if _visible(item, now) and _fresh_health(item, config, now):
                add("health", "health:" + str(item.get("id") or index), item)
    if context["trip_away"]:
        layovers = status.get("layovers") or ([status["layover"]] if isinstance(status.get("layover"), dict) else [])
        for index, item in enumerate(_cards(layovers)[:4]):
            if _visible(item, now, require_window=True):
                add("layover", "layover:" + str(item.get("id") or index), item)
    if not any(not entry.get("manual_only") for entry in entries):
        add("home")
    return entries
