"""One family-sized view of the operating roster. No mailbox or network reads."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .calendar_visibility import event_is_inactive
from .card_preferences import card_enabled
from .flight_alerts import confirmed_gate_arrival, operating_ident, provider_timeline, stamp, within_tracking_window
from .flight_context import _vps_visit
from .mycrew import clean_trip_days
from .outlook import calendar_fresh
from .time_format import format_leave_clock, format_time
from .vps_leave_plan import owner_leave_plan

UTC = timezone.utc
_EVENT = {"taxi_out": "gate_out", "airborne": "takeoff", "taxi_in": "landing", "at_gate": "gate_in"}
_PHASE = {"taxi_out": "LEFT GATE", "airborne": "AIRBORNE", "taxi_in": "LANDED", "at_gate": "AT GATE",
          "diverted": "DIVERTED", "tracking_ended": "TRACKING ENDED", "blocked": "TRACKING BLOCKED"}
_WARNINGS = {"diverted", "tracking_ended", "blocked"}


@dataclass(frozen=True)
class _Leg:
    row: dict
    number: str
    start: datetime
    end: datetime
    report: datetime | None


def _clock(value):
    try:
        return stamp(value)
    except (ValueError, TypeError, OverflowError):
        return None


def _roster(snapshot, config):
    rows = snapshot.get("flights")
    if not isinstance(rows, list):
        return []
    legs = []
    for row in rows:
        if (not isinstance(row, dict) or event_is_inactive(row) or row.get("cancelled")
                or row.get("status") or row.get("standby") or row.get("commute_role") or row.get("traveler")
                or row.get("deadhead") or not row.get("id")
                or any(not isinstance(row.get(key), str) or not re.fullmatch("[A-Z]{3}", row[key])
                       for key in ("origin", "destination")) or row["origin"] == row["destination"]):
            continue
        start, end, report = (_clock(row.get(k)) for k in ("start", "end", "report"))
        if not start or not end or not timedelta(0) < end - start <= timedelta(hours=48):
            continue
        try:
            number = operating_ident(row, config.get("airline"))
        except ValueError:
            continue
        legs.append(_Leg(row, number, start, end, report if report and start - timedelta(days=1) <= report <= start else None))
    return sorted(legs, key=lambda leg: leg.start)


def _matched_leg(status, config, now, legs):
    """Only an exact provider match can put a milestone on the family board."""
    tracked, feed = status.get("operating_flight"), status.get("operating_status")
    if config.get("flightaware_enabled") is not True or not isinstance(feed, dict) or not isinstance(tracked, dict):
        return None
    if (not feed.get("provider_flight_id") or tracked.get("id") != feed.get("flight_id")
            or any(feed.get(k) != tracked.get(k) for k in ("number", "origin", "destination"))
            or not within_tracking_window(tracked, now, feed if config.get("flightaware_household_gate_tracking_enabled") else None)):
        return None
    matches = [leg for leg in legs if leg.row == tracked]
    return matches[0] if len(matches) == 1 else None


def _observed(status, config, now, legs):
    leg = _matched_leg(status, config, now, legs)
    if not leg:
        return None
    feed, tracked = status["operating_status"], leg.row
    timeline = provider_timeline(feed, now)
    if timeline:
        phase = timeline["phase"]
        if phase in _WARNINGS:
            return leg, phase, None, None
        if phase in _EVENT:
            instant = _clock(timeline["events"].get(_EVENT[phase]))
            if instant and instant >= leg.start - timedelta(hours=4):
                return leg, phase, _EVENT[phase], instant
    gate = confirmed_gate_arrival(feed, tracked, now)
    if gate and gate[0] >= leg.start - timedelta(hours=4):
        return leg, "at_gate", "gate_in", gate[0]
    return None


def _recent_arrival(status, snapshot, now, legs):
    """The backend preserves an actual local arrival when polling changes legs."""
    from .household_policy import recent_vps_arrival

    record = status.get("recent_vps_arrival")
    if not recent_vps_arrival({"snapshot": snapshot, "recent_vps_arrival": record}, now):
        return None
    matches = [leg for leg in legs if leg.row["id"] == record["flight_id"] and leg.row["destination"] == "VPS"]
    arrived = _clock(record.get("arrived_at"))
    if len(matches) != 1 or not arrived or arrived < matches[0].start - timedelta(hours=4):
        return None
    leg = matches[0]
    if any(leg.start < other.start <= now for other in legs):
        return None
    feed = status.get("operating_status")
    if isinstance(feed, dict) and feed.get("flight_id") == record["flight_id"] and (
            feed.get("diverted") or feed.get("cancelled") or feed.get("phase") in _WARNINGS):
        return None
    phase = "at_gate" if record["basis"] == "actual_in" else "taxi_in"
    return leg, phase, _EVENT[phase], arrived


def _continuation(a, b, snapshot, zone):
    """Long gaps need explicit coverage. Never join across a hidden deadhead."""
    if (a.row["destination"] != b.row["origin"] or not timedelta(0) <= b.start - a.end <= timedelta(days=4)
            or any(isinstance(row, dict) and row.get("deadhead") and (t := _clock(row.get("start")))
                   and a.end <= t < b.start for row in snapshot["flights"])):
        return False
    day, end = a.end.astimezone(zone).date() + timedelta(days=1), b.start.astimezone(zone).date()
    if day < end:
        spans = clean_trip_days(snapshot.get("trip_days"))
        while day < end:
            if not any(span["start_date"] <= day.isoformat() < span["end_date"] for span in spans):
                return False
            day += timedelta(days=1)
    return True


def _leave(snapshot, config, target, now):
    """Use the same exact note match as Flight Brief. Keep the separate owner plan labeled."""
    if (not target or target.row["origin"] != "VPS" or target.start <= now
            or not config.get("local_visits_enabled") or not card_enabled("local_visit", config)):
        return None, None, None, False
    visit = _vps_visit(snapshot, config, target.row, target.start, target.end, now) or {}
    conflict = visit.get("brief_leave_conflict") is True
    if visit.get("scheduled_report_at"):
        at = _clock(visit.get("brief_leave_at"))
        first, last = (_clock(visit.get("brief_leave_window_" + key)) for key in ("start", "end"))
        if first and last and first < last:
            return first, last, "brief", conflict
        if at:
            return at, None, "brief", conflict
    plan = owner_leave_plan(target.row, config, now)
    if plan:
        return _clock(plan["window_start_at"]), _clock(plan["window_end_at"]), "owner_plan", conflict
    return None, None, None, conflict


def _visible_roster(status, config, now):
    if not isinstance(status, dict) or not isinstance(config, dict):
        return None
    snapshot = status.get("snapshot", status)
    if (config.get("demo") is not False or config.get("guest_mode") is not False
            or status.get("backend_available", True) is not True or not isinstance(snapshot, dict)
            or snapshot.get("demo") is not False or not card_enabled("buzz_board", config)
            or not card_enabled("details", config) or not isinstance(now, datetime) or now.utcoffset() is None
            or not calendar_fresh(snapshot.get("last_sync"), now, config.get("kids_stale_minutes", 30),
                                  failed=bool(snapshot.get("error")))):
        return None
    try:
        zone = ZoneInfo(config.get("timezone", "UTC"))
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        return None
    legs = _roster(snapshot, config)
    return (snapshot, zone, legs) if legs else None


def operating_scene_leg(status, config, now):
    """Require the tracked roster leg even when the family summary is between flights."""
    roster = _visible_roster(status, config, now)
    if not roster:
        return None
    legs = roster[2]
    feed, tracked = status.get("operating_status"), status.get("operating_flight")
    if isinstance(feed, dict) and feed.get("status") in ("paused_away", "paused_quiet_hours", "paused_budget"):
        if (config.get("flightaware_enabled") is not True or not card_enabled("trip_summary", config)
                or not isinstance(tracked, dict) or not tracked.get("id")
                or feed.get("scheduled_preview_id") != tracked["id"]):
            return None
        eligible = [leg for leg in legs if leg.end > now]
        if (not eligible or eligible[0].row != tracked or eligible[0].start <= now
                or any(other.start < eligible[0].end for other in eligible[1:])):
            return None
        return eligible[0]
    leg = _matched_leg(status, config, now, legs)
    if leg and status["operating_status"].get("phase") in ("scheduled", "at_gate"):
        if any(leg.start < other.start <= now < other.end for other in legs):
            return None
        if now < leg.start and not card_enabled("trip_summary", config):
            return None
    return leg


def buzz_summary(status, config, now):
    """Allowlisted family fields for the native TV and authenticated companion.

    All clocks are board-local ISO datetimes. An aircraft event is never a
    statement of passenger boarding, phone presence, or a live GPS position.
    """
    roster = _visible_roster(status, config, now)
    if not roster:
        return None
    snapshot, zone, legs = roster
    now = now.astimezone(UTC)
    today = now.astimezone(zone).date()
    observed = _observed(status, config, now, legs)
    if not observed and config.get("flightaware_enabled") is True:
        observed = _recent_arrival(status, snapshot, now, legs)
    live, phase, kind, event = observed or (None, "planned", None, None)
    active = [leg for leg in legs if leg.start <= now < leg.end]
    if len(active) > 1 and not live:
        return None
    previous = max((leg for leg in legs if leg.end <= now), key=lambda leg: leg.end, default=None)
    upcoming = next((leg for leg in legs if leg.start > now), None)
    # A completed prior leg must not displace a newer duty.
    if live and phase not in {"airborne", "taxi_in", "taxi_out"}:
        if (active and active[0].start > live.start or now >= max(live.end, event or live.end) + timedelta(hours=1)):
            live, phase, kind, event = None, "planned", None, None
    anchor = live or (active[0] if active else None)
    if not anchor and previous and (now < previous.end + timedelta(hours=1)
                                   or upcoming and _continuation(previous, upcoming, snapshot, zone)):
        anchor = previous
    if not anchor and upcoming and upcoming.start.astimezone(zone).date() <= today + timedelta(days=1):
        anchor = upcoming
    if not anchor or (not live and not card_enabled("trip_summary", config)
                      and (anchor.start > now or now >= anchor.end + timedelta(hours=1))):
        return None
    if not live:
        before = now < anchor.start
        kind = "scheduled_departure" if before else "scheduled_arrival"
        event = anchor.start if before else anchor.end

    chain = [anchor]
    if phase not in _WARNINGS and card_enabled("trip_summary", config):
        for candidate in legs[legs.index(anchor) + 1:]:
            if candidate.start <= now or not _continuation(chain[-1], candidate, snapshot, zone):
                break
            chain.append(candidate)
    following = chain[1] if len(chain) > 1 else None
    upcoming_report = next((leg for leg in chain if phase not in _WARNINGS and leg.report and leg.report > now), None)
    tonight = next((a.row["destination"] for a, b in zip(chain, chain[1:])
                    if b.report and a.end < b.report and b.report - a.end >= timedelta(hours=4)
                    and a.end.astimezone(zone).date() <= today < b.report.astimezone(zone).date()), None)
    departure = anchor if anchor.start > now and phase == "planned" else following
    leave, until, source, conflict = _leave(snapshot, config, departure, now)

    def local(value):
        return value.astimezone(zone).isoformat() if value else None

    return {
        "phase": phase, "number": anchor.number, "origin": anchor.row["origin"],
        "destination": anchor.row["destination"], "event_kind": kind, "event_at": local(event),
        "next_number": following.number if following else None,
        "next_origin": following.row["origin"] if following else None,
        "next_destination": following.row["destination"] if following else None,
        "next_at": local(following.start) if following else None, "tonight": tonight,
        "report_at": local(upcoming_report.report) if upcoming_report else None,
        "report_airport": upcoming_report.row["origin"] if upcoming_report else None,
        "leave_at": local(leave), "leave_until": local(until), "leave_source": source,
        "leave_conflict": conflict, "timezone": zone.key,
    }


def _active_hotel(state, config, model, now):
    """Resolve a TV-only label at paint time. Never include it in the API model."""
    if (config.get("hotel_details_enabled") is not True or config.get("presence_enabled") is not True
            or model["phase"] not in {"planned", "at_gate"} or model["destination"] != model["next_origin"]
            or model["event_kind"] not in {"scheduled_arrival", "gate_in"} or _clock(model["event_at"]) > now):
        return None
    presence = state.get("presence")
    phone = presence.get("chris") if isinstance(presence, dict) else None
    if not isinstance(phone, dict) or phone.get("state") != "away" or phone.get("stale") is not False:
        return None
    ttl = config.get("presence_ttl_minutes", 90)
    seen = _clock(phone.get("last_seen") or phone.get("observed_at"))
    if not seen or type(ttl) is not int or not -300 <= (now - seen).total_seconds() < 60 * ttl:
        return None
    rows = state.get("active_layovers")
    names = set()
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or row.get("airport") != model["destination"]:
            continue
        start, end, name = _clock(row.get("start")), _clock(row.get("end")), row.get("hotel")
        if (start and end and start <= now < end and isinstance(name, str)
                and re.fullmatch(r"[\w '&.-]{1,120}", name)
                and not re.search(r"\d{3}|www\.|https?|\b(?:crew|captain|phone|telephone|contact)\b", name, re.I)):
            names.add(name.strip())
    return names.pop() if len(names) == 1 else None


def draw_buzz(draw, image, state, config, now):
    from .buzz_sky import postcard
    from .render import _header, _text, _city, _width, WHITE, CYAN, AMBER, GREEN, MUTED, PANEL, LINE

    model = buzz_summary(state, config, now)
    if not model:
        return False
    zone = ZoneInfo(model["timezone"])
    phase = model["phase"]
    warning = phase in _WARNINGS
    accent = AMBER if warning or phase == "planned" else GREEN

    def time_label(key):
        local = _clock(model[key]).astimezone(zone)
        return format_time(local, date_format="%a %m/%d", include_zone=True)

    def fit(x, y, label, color, width):
        scale = 2 if _width(label, 2) <= width else 1
        _text(draw, (x, y + (3 if scale == 1 else 0)), label, color, scale, max_width=width)

    _header(draw, state, now, "WHERE'S BUZZ?", page_scale=2)
    tag = model["number"] + " / " + _PHASE.get(phase, "SCHEDULE")
    _text(draw, (497, 40), tag, accent, 2 if _width(tag, 2) < 320 else 1, align="right")
    tick = state.get("weather_motion_tick", 0) if config.get("motion_effects", True) is True else 0
    image.paste(postcard(now.astimezone(zone).month, tick if type(tick) is int else 0), (15, 62))
    shortcut = state.get("buzz_shortcut")
    if shortcut in ("F  WATCH IN 3D", "F  WATCH REPLAY"):
        draw.rectangle((19, 132, 128, 147), fill=PANEL, outline=CYAN)
        draw.rectangle((20, 133, 35, 146), fill=CYAN)
        _text(draw, (25, 136), "F", PANEL)
        _text(draw, (42, 136), shortcut[3:], CYAN, max_width=83)
    route = f"{model['origin']} > {model['destination']}"
    _text(draw, (223, 64), route, WHITE, 4)
    if warning:
        _text(draw, (224, 103), "ORIGINAL ROUTE", AMBER, 2)
        _text(draw, (224, 130), "CHECK AIRLINE FOR UPDATES", WHITE)
    else:
        caption = {"scheduled_departure": "Scheduled departure", "scheduled_arrival": "Scheduled arrival",
                   "gate_out": "Gate out", "takeoff": "Takeoff", "landing": "Touchdown", "gate_in": "Gate arrival"}
        _text(draw, (224, 100), caption[model["event_kind"]], accent, 2)
        fit(224, 120, time_label("event_at"), WHITE, 274)
        source = "Roster" if phase == "planned" else "FlightAware"
        city = _city(model["destination"])
        if model["tonight"] and (model["leave_at"] or model["leave_conflict"]):
            city = "Tonight planned / " + model["tonight"]
        _text(draw, (224, 141), f"{source} / {city}", MUTED, max_width=274)

    draw.line((15, 155, 497, 155), fill=LINE)
    draw.line((254, 160, 254, 198), fill=LINE)
    _text(draw, (15, 161), "NEXT FLIGHT / PLANNED", CYAN)
    if model["next_at"]:
        fit(15, 174, f"{model['next_number']}  {model['next_origin']} > {model['next_destination']}", WHITE, 232)
        _text(draw, (15, 193), time_label("next_at"), WHITE)
    else:
        _text(draw, (15, 178), "CHECK ROSTER" if warning else "NO NEXT LEG LISTED", MUTED, 2)
    _text(draw, (266, 161), "NEXT REPORT / PLANNED", CYAN)
    if model["report_at"]:
        local = _clock(model["report_at"]).astimezone(zone)
        fit(266, 174, model["report_airport"] + "  " + format_time(local, include_zone=True), WHITE, 231)
        _text(draw, (266, 193), local.strftime("%a %m/%d"), WHITE)
    else:
        _text(draw, (266, 178), "CHECK ROSTER" if warning else "NO REPORT LISTED", MUTED, 2)

    draw.rectangle((15, 205, 497, 226), fill=PANEL)
    if model["leave_at"] or model["leave_conflict"]:
        first, last = _clock(model["leave_at"]), _clock(model["leave_until"])
        label = "BUZZ BRIEF" if model["leave_source"] == "brief" else "OWNER PLAN"
        when = format_leave_clock(None, first, last, zone) if last else None
        if not when and first:
            when = time_label("leave_at") + (" TO " + time_label("leave_until") if last else "")
        if model["leave_conflict"]:
            label = (label + " / " if when else "") + "CONFLICT"
        orange = (255, 156, 67)
        _text(draw, (20, 207), "LEAVE HOME", orange, tracking=1)
        _text(draw, (20, 217), label, orange, max_width=134)
        fit(161, 209, when or "CHECK BUZZ BRIEF", orange, 333)
    else:
        hotel = _active_hotel(state, config, model, now)
        stop = model["destination"] if hotel else model["tonight"]
        if stop:
            label = ("STAY" if hotel else "TONIGHT") + " / PLANNED  " + _city(stop)
            if hotel:
                label += " / " + hotel
            fit(20, 209, label, CYAN, 474)
        else:
            hint = ("VERIFY WITH AIRLINE" if warning else "SCHEDULE ONLY / NO LIVE UPDATE"
                    if phase == "planned" else "FLIGHT EVENT / FLIGHTAWARE")
            fit(20, 209, hint, MUTED, 474)
    return True
