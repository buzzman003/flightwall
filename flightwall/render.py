"""Pixel-perfect flight board. No network, account data, or display drivers here.

All views are composed at the LED wall's native 512 x 256 resolution.  The
optional final resize is nearest-neighbour, so the same layout works on a TV.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
import json
import math
from pathlib import Path
import textwrap
import unicodedata
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from PIL import Image, ImageDraw

from .timers import COMPLETED_RETENTION
from .rotation_tiles import draw_tile, icon_tray, tile_group
from .time_format import format_leave_clock, format_time

BASE_SIZE = (512, 256)
SHOPPING_TICKER_TOP = 244
SHOPPING_TEXT_X = 60
SHOPPING_PAGE_SECONDS = 5
SHOPPING_PIXELS_PER_SECOND = 12
ASSETS = Path(__file__).resolve().parent.parent / "assets" / "maps"
BG = (3, 9, 13)
PANEL = (7, 17, 23)
LINE = (25, 53, 62)
WHITE = (233, 241, 230)
AMBER = (255, 181, 67)
CYAN = (83, 214, 222)
MUTED = (117, 151, 158)
GREEN = (120, 222, 155)
TRIP_COLORS = (CYAN, AMBER, GREEN, (156, 177, 255), (241, 153, 204))
TRIP_PAGE_SIZE = 3

# An original, fixed-width 5 x 7 alphabet: an actual pixel font, with no system
# font lookup and no antialiasing. Slashes separate the seven glyph rows.
_GLYPHS = {
    " ":"00000/00000/00000/00000/00000/00000/00000",
    "A":"01110/10001/10001/11111/10001/10001/10001",
    "B":"11110/10001/10001/11110/10001/10001/11110",
    "C":"01111/10000/10000/10000/10000/10000/01111",
    "D":"11110/10001/10001/10001/10001/10001/11110",
    "E":"11111/10000/10000/11110/10000/10000/11111",
    "F":"11111/10000/10000/11110/10000/10000/10000",
    "G":"01111/10000/10000/10111/10001/10001/01111",
    "H":"10001/10001/10001/11111/10001/10001/10001",
    "I":"11111/00100/00100/00100/00100/00100/11111",
    "J":"00111/00010/00010/00010/10010/10010/01100",
    "K":"10001/10010/10100/11000/10100/10010/10001",
    "L":"10000/10000/10000/10000/10000/10000/11111",
    "M":"10001/11011/10101/10101/10001/10001/10001",
    "N":"10001/11001/10101/10011/10001/10001/10001",
    "O":"01110/10001/10001/10001/10001/10001/01110",
    "P":"11110/10001/10001/11110/10000/10000/10000",
    "Q":"01110/10001/10001/10001/10101/10010/01101",
    "R":"11110/10001/10001/11110/10100/10010/10001",
    "S":"01111/10000/10000/01110/00001/00001/11110",
    "T":"11111/00100/00100/00100/00100/00100/00100",
    "U":"10001/10001/10001/10001/10001/10001/01110",
    "V":"10001/10001/10001/10001/10001/01010/00100",
    "W":"10001/10001/10001/10101/10101/10101/01010",
    "X":"10001/10001/01010/00100/01010/10001/10001",
    "Y":"10001/10001/01010/00100/00100/00100/00100",
    "Z":"11111/00001/00010/00100/01000/10000/11111",
    "0":"01110/10001/10011/10101/11001/10001/01110",
    "1":"00100/01100/00100/00100/00100/00100/01110",
    "2":"01110/10001/00001/00010/00100/01000/11111",
    "3":"11110/00001/00001/01110/00001/00001/11110",
    "4":"00010/00110/01010/10010/11111/00010/00010",
    "5":"11111/10000/10000/11110/00001/00001/11110",
    "6":"01110/10000/10000/11110/10001/10001/01110",
    "7":"11111/00001/00010/00100/01000/01000/01000",
    "8":"01110/10001/10001/01110/10001/10001/01110",
    "9":"01110/10001/10001/01111/00001/00001/01110",
    ":":"00000/00100/00100/00000/00100/00100/00000",
    ".":"00000/00000/00000/00000/00000/00100/00100",
    ",":"00000/00000/00000/00000/00100/00100/01000",
    "-":"00000/00000/00000/11111/00000/00000/00000",
    "/":"00001/00010/00010/00100/01000/01000/10000",
    "+":"00000/00100/00100/11111/00100/00100/00000",
    "(":"00010/00100/01000/01000/01000/00100/00010",
    ")":"01000/00100/00010/00010/00010/00100/01000",
    "?":"01110/10001/00001/00010/00100/00000/00100",
    "!":"00100/00100/00100/00100/00100/00000/00100",
    "|":"00100/00100/00100/00100/00100/00100/00100",
    "'":"00100/00100/00000/00000/00000/00000/00000",
    "<":"00010/00100/01000/10000/01000/00100/00010",
    ">":"01000/00100/00010/00001/00010/00100/01000",
    "=":"00000/00000/11111/00000/11111/00000/00000",
    "&":"01100/10010/10100/01000/10101/10010/01101",
    "@":"01110/10001/10111/10101/10111/10000/01111",
    "%":"11001/11010/00010/00100/01000/10110/00110",
}


def _clean(value):
    value = str(value or "").upper().replace("\u2013", "-").replace("\u2014", "-").replace("\u00b7", "/").replace("\u2019", "'")
    return unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")


def _width(value, scale=1, tracking=0):
    return max(0, len(_clean(value)) * (6 * scale + tracking) - scale - tracking)


def _text(draw, xy, value, color=WHITE, scale=1, max_width=None, align="left", tracking=0):
    value = _clean(value)
    if max_width is not None and _width(value, scale, tracking) > max_width:
        count = max(0, (max_width + scale + tracking) // (6 * scale + tracking) - 2)
        value = value[:count] + ".." if count else ""
    x, y = xy
    if align == "right":
        x -= _width(value, scale, tracking)
    elif align == "center":
        x -= _width(value, scale, tracking) // 2
    for char in value:
        rows = _GLYPHS.get(char, _GLYPHS["?"]).split("/")
        for dy, row in enumerate(rows):
            for dx, bit in enumerate(row):
                if bit == "1":
                    xx, yy = int(x + dx * scale), int(y + dy * scale)
                    draw.rectangle((xx, yy, xx + scale - 1, yy + scale - 1), fill=color)
        x += 6 * scale + tracking


def _dt(value, default=None):
    if isinstance(value, datetime):
        result = value
    elif value:
        try:
            result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (ValueError, TypeError):
            return default
    else:
        return default
    if result.tzinfo is None:
        return default
    return result


def _tz(config):
    try:
        return ZoneInfo(config.get("timezone") or "UTC")
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        return timezone.utc


def _flights(state, config, now):
    flights = []
    for flight in state.get("flights") or []:
        if not isinstance(flight, dict):
            continue
        if flight.get("deadhead") and not config.get("show_deadheads", True):
            continue
        start, end = _dt(flight.get("start")), _dt(flight.get("end"))
        if start and end and end > now:
            flights.append(flight)
    return sorted(flights, key=lambda f: _dt(f["start"]))


def _selected(state, flights):
    selected = state.get("selected_flight")
    if isinstance(selected, dict):
        return selected
    if isinstance(selected, str):
        for flight in flights:
            if flight.get("id") == selected:
                return flight
    return flights[0] if flights else None


@lru_cache(maxsize=2)
def _asset(name):
    try:
        return json.loads((ASSETS / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _airport(code):
    return _asset("airports.json").get(_clean(code))


def _city(code):
    airport = _airport(code)
    return airport.get("city", code) if airport else code


def _clock(draw, state, now):
    zone = _tz({"timezone": state.get("display_timezone", "UTC")})
    local = now.astimezone(zone)
    day = f"{local:%A %b} {local.day}"
    clock = format_time(local, include_zone=True)
    if state.get("demo", False):
        draw.rectangle((348, 9, 380, 22), outline=AMBER)
        _text(draw, (353, 12), "DEMO", AMBER)
        _text(draw, (496, 5), day, CYAN, align="right")
        _text(draw, (496, 18), clock, MUTED, align="right")
    else:
        divider = 496 - _width(clock) - 9
        _text(draw, (divider - 9, 13), day, CYAN, align="right")
        draw.line((divider, 11, divider, 21), fill=LINE)
        _text(draw, (496, 13), clock, MUTED, align="right")


def _header(draw, state, now, page, *, page_scale=1, page_tracking=0, page_color=CYAN, compact=False):
    if not compact:
        sweep = state.get("card_entry_logo_step")
        for row in range(3):
            for col in range(3):
                diagonal = row + col
                color = AMBER if diagonal == 2 else CYAN
                if type(sweep) is int and diagonal == sweep:
                    color = (255, 214, 135) if diagonal == 2 else (160, 242, 240)
                draw.rectangle((15 + col * 4, 10 + row * 4, 16 + col * 4, 11 + row * 4), fill=color)
        _text(draw, (35, 10), "FLIGHTWALL", WHITE, 2)
    _clock(draw, state, now)
    if state.get("rotation_paused") is True:
        _text(draw, (250, 13), "PAUSED", AMBER, align="center")
    elif type(state.get("rotation_hold_seconds")) is int and state["rotation_hold_seconds"] > 0:
        _text(draw, (250, 13), f"DELAY {state['rotation_hold_seconds']}S", CYAN, align="center", max_width=60)
    draw.line((14, 31, 497, 31), fill=LINE)
    _text(draw, (15, 10 if compact else 40), page, page_color, page_scale, tracking=page_tracking)


def deck_footer_width(state):
    count = state.get("deck_count")
    return 280 if type(count) is int and 10 < count <= 256 else 360


def _footer(draw, state, view, now, tz, personal_item=None):
    draw.line((14, 231, 497, 231), fill=LINE)
    source = state.get("source") or "CALENDAR"
    if view == "custody_outlook":
        outlook = state.get("custody_outlook")
        outlook = outlook if isinstance(outlook, dict) else {}
        status, color = ("SCHEDULE UNAVAILABLE / UNKNOWN IS NOT AWAY", AMBER) if outlook.get("stale", True) else ("", MUTED)
    elif view in {"today_activities", "home", "chris_agenda", "visit_activity", "couple_photos", "home_headlines", "home_events", "civic_alert", "buzz_board", "flight_scene",
                  "guest_summary", "guest_ops", "guest_staying", "guest_messages", "guest_calendar"}:
        status, color = "", MUTED
    elif view == "flight_watch":
        card = _selected_card(state, "flight_watch") or {}
        status, color = "PUBLIC REQUEST / " + str(card.get("date") or "DATE UNKNOWN")[:10], MUTED
        if card.get("status") == "stale":
            status, color = status + " / STALE", AMBER
    elif view == "personal_travel":
        status, color = "PERSONAL RESERVATIONS / SCHEDULED TIMES", MUTED
    elif view in {"trip_summary", "trip_map"}:
        status, color = "PLANNED TRIP / NOT LIVE TRACKING", MUTED
    elif view in {"message", "inspiration", "health", "layover", "local_visit", "setup"}:
        status = {"message": "PERSONAL MESSAGES", "inspiration": "A MOMENT FOR YOU", "health": "CURATED READING / CHECK ORIGINAL SOURCE",
                  "layover": "MY TRIP / USER-PROVIDED DETAILS", "local_visit": "CALENDAR SCHEDULE / NOT LIVE TRACKING",
                  "setup": "SETUP / YOUR SETTINGS SAVE LOCALLY"}[view]
        color = MUTED
        if state.get("demo"):
            status, color = "DEMONSTRATION / FICTIONAL CARD", AMBER
    elif view == "personal":
        if state.get("demo"):
            status, color = "SAMPLE CARD / FICTIONAL EXAMPLE", AMBER
        elif personal_item and personal_item.get("snack_only") is True:
            status, color = "", MUTED
        elif personal_item and personal_item.get("dinner_pending") is True:
            status, color = "PERSONAL BOARD / DINNER", MUTED
        elif personal_item:
            status, color = "PERSONAL BOARD / " + str(personal_item.get("source") or "MANUAL"), MUTED
        else:
            status, color = "PERSONAL BOARD / NO ACTIVE CARDS", MUTED
    elif state.get("demo"):
        status, color = "SAMPLE FLIGHTS / CONNECT YOUR CALENDAR", AMBER
    elif state.get("error"):
        status, color = "OFFLINE / CACHED SCHEDULE", AMBER
    else:
        synced = _dt(state.get("last_sync"))
        if synced:
            minutes = max(0, int((now - synced).total_seconds() // 60))
            status, color = f"{source} / SYNC {minutes}M AGO", MUTED
        else:
            status, color = "CONNECT YOUR FLIGHT CALENDAR", MUTED
    if status:
        _text(draw, (15, 234), status, color, max_width=deck_footer_width(state))


def _deck_position(state):
    count, index = state.get("deck_count"), state.get("deck_index")
    if (type(count) is not int or type(index) is not int or not 1 <= count <= 256
            or not 0 <= index < count):
        return None
    tray = icon_tray(count, index, state.get("deck_groups"))
    row = state.get("deck_top", 0)
    start = tray.top_row(row if type(row) is int else 0) * tray.columns
    return tray, start, 497 - tray.columns * 10


def _deck_progress(draw, state, image=None):
    """Show the actual eligible rotation, never a fixed list of view types.

    Two rows slide as a unit. The TV overlays just these icons after LED scaling.
    No keys, names or hidden-card counts are sent to the renderer.
    """
    if image is not None:
        image.info.pop("rotation_strip", None)
        image.info.pop("rotation_counts", None)
    position = _deck_position(state)
    if position is None:
        return
    tray, page_start, left = position
    count, index = state["deck_count"], state["deck_index"]
    groups = state.get("deck_groups")
    categorized = isinstance(groups, (tuple, list)) and len(groups) == count
    columns = tray.columns
    slots = tray.starts[page_start:page_start + 2 * columns]
    top = 234 if len(slots) > columns else 239
    draw.rectangle((300 if count > 10 else left - 22, 234, 498, 254), fill=BG)
    if image is not None and categorized:
        icons = tuple(tile_group(groups[slot]) for slot in slots)
        counts = tray.counts[page_start:page_start + len(slots)]
        if any(count > 1 for count in counts):
            image.info["rotation_counts"] = counts
        phase = state.get("deck_phase")
        image.info["rotation_strip"] = (left, top, columns, icons, tray.selected - page_start,
                                        phase % 24 if type(phase) is int else None)
    remaining = state.get("card_remaining")
    if type(remaining) in (float, int) and math.isfinite(remaining) and 0 <= remaining <= 1:
        ring = (left - 21, 237, left - 7, 251)
        draw.ellipse(ring, outline=LINE, width=2)
        if remaining > 0:
            draw.arc(ring, -90, -90 + 360 * remaining, fill=CYAN, width=2)
    for offset, slot in enumerate(slots):
        x = left + (offset % columns) * 10 + 2
        y = top + (offset // columns) * 10 + 2
        if categorized:
            draw_tile(draw, x, y, groups[slot], slot == index, state.get("deck_step"))
        else:
            draw.rectangle((x, y, x + 4, y + 4), fill=CYAN if slot == index else LINE)


def _arrow(draw, x, y, width=45, color=AMBER):
    draw.line((x, y, x + width, y), fill=color, width=2)
    draw.line((x + width - 8, y - 7, x + width, y, x + width - 8, y + 7), fill=color, width=2)


def _duration(start, end):
    minutes = max(0, int((end - start).total_seconds() // 60))
    return f"{minutes // 60}H {minutes % 60:02d}M"


def _taxi_replay_board(draw, scene, image):
    """Pixel-exact track for machines on the software renderer."""
    from .flight_surface import field_side, _airport_clock
    from .taxi_chart import segments, replay_clock, project
    from .operating_map import _runways
    side = field_side(scene)
    field = scene[side]
    centre = scene[side+"_lonlat"]
    _text(draw, (256, 111), "REPLAY   " + replay_clock(scene), CYAN, align="center")
    _text(draw, (15, 140), "LAST FIX AT " + field, MUTED)
    _text(draw, (15, 154), _airport_clock(scene.get("observed_at"), field), WHITE, 2, max_width=176)
    knots = scene.get("groundspeed_knots")
    speed = f"{knots:.0f} KT" if knots is not None else "-- KT"
    _text(draw, (15, 180), "SIGNAL GAP" if scene.get("taxi_gap") else speed, AMBER, 2)
    _text(draw, (15, 211), "ADSB.LOL / TAXI REPLAY", MUTED)
    paths = segments(scene.get("taxi_points", ()), centre)
    if not paths or image is None:
        return
    points = [fix.xy for group in paths for fix in group]
    if scene.get("taxi_bounds"):
        west, south, east, north = scene["taxi_bounds"]
        points.extend((project(west,south,centre), project(east,north,centre)))
    xx, yy = zip(*points)
    cx, cy = (min(xx)+max(xx))/2, (min(yy)+max(yy))/2
    scale = min(275/max(800,max(xx)-min(xx)), 66/max(230,max(yy)-min(yy)))
    def at(p):
        return round(146+(p[0]-cx)*scale), round(39+(p[1]-cy)*scale)
    # Clip the runway lines to this map without smoothing the LED pixels.
    chart = Image.new("RGB",(293,79),PANEL)
    pen = ImageDraw.Draw(chart)
    for a, b, _ in _runways().get(field, ()):
        pen.line([at(project(*p,centre)) for p in (a,b)], fill=LINE, width=2)
    for path in paths:
        coords = [at(fix.xy) for fix in path]
        if len(coords) > 1:
            pen.line(coords, fill=CYAN, width=2)
        pen.point(coords, fill=WHITE)
    x, y = coords[-1]
    pen.ellipse((x-3,y-3,x+3,y+3), fill=AMBER, outline=PANEL)
    image.paste(chart,(203,127))
    draw.rectangle((203,207,495,208), fill=LINE)
    end = 203+round(292*max(0.,min(1.,scene.get("replay_progress",0.))))
    draw.rectangle((203,207,end,208), fill=CYAN)


def _flight_scene_board(draw, state, now, scene, image=None):
    """A useful flight instrument strip on software-only and older displays."""
    from .flight_surface import GROUND_TITLES, field_side, ground_event, touchdown_clock, unpositioned
    from .taxi_chart import replay_hint
    replay = bool(scene.get("taxi_replay"))
    history = bool(scene.get("history_replay"))
    _header(draw, state, now, "PAST FLIGHT / REPLAY" if history else
            "BUZZ / TAXI REPLAY" if replay else "BUZZ / FLIGHT TRACK", page_scale=2)
    if replay_hint(scene):
        _text(draw, (497, 211), "T / " + replay_hint(scene), CYAN, align="right")
    _text(draw, (497, 40), scene["number"], AMBER, 2, align="right", max_width=180)
    _text(draw, (15, 73), scene["origin"], WHITE, 6)
    _text(draw, (497, 73), scene["destination"], WHITE, 6, align="right")
    rollout = scene["phase"] == "rollout"
    if rollout:
        phase = "LANDED"
        subtitle = "TOUCHDOWN " + touchdown_clock(scene)
    elif scene["phase"] in GROUND_TITLES:
        phase = GROUND_TITLES[scene["phase"]]
        subtitle = " ".join(ground_event(scene))
    else:
        phase = "APPROACH" if scene.get("arrival_stage") == "approach" else "AIRBORNE"
        subtitle = f"{scene['remaining_miles']:,.0f} MI TO {scene['destination']}"
    _text(draw, (256, 71), phase, CYAN, 2, align="center")
    _arrow(draw, 170, 99, 172)
    if replay:
        _taxi_replay_board(draw, scene, image)
        return
    _text(draw, (256, 111), subtitle, MUTED, align="center")
    if unpositioned(scene):
        side = field_side(scene)
        gate = scene.get("gate_"+side)
        field = scene[side] + (" / GATE "+gate if gate else " / GATE UNAVAILABLE")
        _text(draw, (256, 154), "TOUCHDOWN REPORTED" if rollout else field, GREEN, 2, align="center")
        caption = "SCHEDULE ONLY / TRACKING PAUSED" if scene.get("schedule_only") else "NO GROUND POSITION"
        _text(draw, (256, 184), caption, MUTED, 2, align="center")
        _text(draw, (15, 211), "FLIGHTAWARE / LANDING EVENT" if rollout else "ILLUSTRATED VIEW", MUTED)
        return
    adsb = scene.get("position_source") == "ADSB.lol"
    for index, (label, key, unit) in enumerate((("ALTITUDE", "altitude_feet", "FT"),
                                               ("GROUND SPEED", "groundspeed_knots", "KT"),
                                               ("TRACK" if adsb else "HEADING", "heading_degrees", "DEG"))):
        x = 15 + 163 * index
        value = scene[key]
        draw.rectangle((x, 137, x + 156, 197), fill=PANEL, outline=LINE)
        _text(draw, (x + 10, 148), label, MUTED)
        _text(draw, (x + 10, 167), f"{value:,.0f} {unit}" if value is not None else "--", WHITE, 2)
    source = "ADSB.LOL" if adsb else "FLIGHTAWARE"
    _text(draw, (15, 211), f"{source} / POSITION {int(scene['position_age_seconds'])}S AGO", MUTED)


def _details(draw, state, config, now, flight, flights, tz):
    if not flight:
        _idle(draw, state, config, now, flights, tz)
        return
    start, end = _dt(flight.get("start")), _dt(flight.get("end"))
    if start is None or end is None:
        _idle(draw, state, config, now, flights, tz)
        return
    active = start <= now < end
    past = now >= end
    _header(draw, state, now, "MY CURRENT LEG / SCHEDULE" if active else "MY RECENT LEG / SCHEDULE" if past else "MY NEXT LEG / SCHEDULE")
    number = str(flight.get("number") or "FLIGHT")
    if flight.get("deadhead"):
        number += " / DEADHEAD"
    _text(draw, (497, 40), number, AMBER, align="right", max_width=245)
    _text(draw, (20, 64), flight.get("origin", "---"), WHITE, 7, max_width=140)
    _text(draw, (492, 64), flight.get("destination", "---"), WHITE, 7, max_width=140, align="right")
    _arrow(draw, 232, 87, 47)
    _text(draw, (256, 107), _duration(start, end), MUTED, align="center")
    _text(draw, (21, 121), _city(flight.get("origin", "")), MUTED, max_width=203)
    _text(draw, (491, 121), _city(flight.get("destination", "")), MUTED, max_width=203, align="right")
    draw.rectangle((15, 141, 496, 194), fill=PANEL)
    draw.line((256, 149, 256, 186), fill=LINE)
    local_start, local_end = start.astimezone(tz), end.astimezone(tz)
    _text(draw, (26, 150), "DEPART / " + local_start.strftime("%Z"), CYAN)
    _text(draw, (270, 150), "ARRIVE / " + local_end.strftime("%Z"), CYAN)
    _text(draw, (25, 166), format_time(local_start), AMBER, 3)
    _text(draw, (270, 166), format_time(local_end), AMBER, 3)
    _text(draw, (239, 175), local_start.strftime("%d %b"), MUTED, align="right")
    _text(draw, (484, 175), local_end.strftime("%d %b"), MUTED, align="right")
    report = _dt(flight.get("report"))
    leave = _dt(flight.get("leave_at")) if config.get("brief_leave_times_enabled") is True else None
    leave_conflict = flight.get("leave_conflict") is True and config.get("brief_leave_times_enabled") is True
    if past:
        text = "SCHEDULED LEG ENDED"
    elif leave:
        text = "BRIEF LEAVE " + format_time(leave.astimezone(tz), date_format="%d %b", include_zone=True)
    elif leave_conflict:
        text = "BRIEF CONFLICT / CHECK LEAVE TIME"
    elif report:
        text = "REPORT " + format_time(report.astimezone(tz), include_zone=True)
    elif active:
        text = "SCHEDULED LEG IN PROGRESS"
    else:
        minutes = max(0, int((start - now).total_seconds() // 60))
        text = f"DEPARTS IN {minutes // 60}H {minutes % 60:02d}M"
    _text(draw, (16, 208), text, WHITE, max_width=300)
    remaining = sum(1 for f in flights if _dt(f.get("start")) and _dt(f["start"]) > start)
    _text(draw, (496, 208), "VERIFY REPORT" if leave_conflict else f"+{remaining} UPCOMING" if remaining else "FINAL SCHEDULED LEG", AMBER if leave_conflict else MUTED, align="right", max_width=170)


def great_circle(origin, destination, points=81):
    """Return (longitude, latitude) samples along the shortest spherical route."""
    lat1, lon1 = math.radians(origin[1]), math.radians(origin[0])
    lat2, lon2 = math.radians(destination[1]), math.radians(destination[0])
    a = (math.cos(lat1) * math.cos(lon1), math.cos(lat1) * math.sin(lon1), math.sin(lat1))
    b = (math.cos(lat2) * math.cos(lon2), math.cos(lat2) * math.sin(lon2), math.sin(lat2))
    angle = math.acos(max(-1.0, min(1.0, sum(x * y for x, y in zip(a, b)))))
    if abs(math.sin(angle)) < 1e-9:
        return [origin, destination]
    result = []
    for i in range(points):
        f = i / (points - 1)
        u, v = math.sin((1 - f) * angle) / math.sin(angle), math.sin(f * angle) / math.sin(angle)
        x, y, z = (u * x + v * y for x, y in zip(a, b))
        result.append((math.degrees(math.atan2(y, x)), math.degrees(math.atan2(z, math.hypot(x, y)))))
    return result


def _live_position(state):
    live = state.get("live")
    if not isinstance(live, dict) or not isinstance(live.get("source"), str) or not live["source"].strip():
        return None
    try:
        lat = float(live.get("latitude", live.get("lat")))
        lon = float(live.get("longitude", live.get("lon")))
    except (ValueError, TypeError):
        return None
    if not math.isfinite(lat) or not math.isfinite(lon) or not -90 <= lat <= 90 or not -180 <= lon <= 180:
        return None
    return lon, lat


def _map(draw, image, state, config, now, flight, tz, page="ROUTE MAP / GREAT CIRCLE"):
    _header(draw, state, now, page)
    if not flight:
        _text(draw, (256, 116), "NO UPCOMING FLIGHT", WHITE, 2, align="center")
        _text(draw, (256, 146), "YOUR NEXT ROUTE WILL APPEAR HERE", MUTED, align="center")
        return
    origin_code, dest_code = flight.get("origin", "---"), flight.get("destination", "---")
    _text(draw, (497, 40), f"{origin_code} > {dest_code}", AMBER, align="right")
    a, b = _airport(origin_code), _airport(dest_code)
    if not a or not b:
        _text(draw, (256, 108), f"{origin_code} > {dest_code}", WHITE, 3, align="center")
        _text(draw, (256, 152), "MAP COORDINATES UNAVAILABLE", MUTED, align="center")
        return
    route = great_circle((a["lon"], a["lat"]), (b["lon"], b["lat"]))
    center_lon = route[len(route) // 2][0]
    center_lat = (min(lat for _, lat in route) + max(lat for _, lat in route)) / 2
    coslat = max(0.2, math.cos(math.radians(center_lat)))

    def wrap(lon):
        return ((lon - center_lon + 180) % 360) - 180

    xx = [wrap(lon) * coslat for lon, lat in route]
    yy = [lat - center_lat for lon, lat in route]
    # Regional routes retain geographic context; city pairs stay in the header.
    span_x, span_y = max(4.8, max(xx) - min(xx)), max(2.4, max(yy) - min(yy))
    zoom = min(348 / (span_x * 1.35), 118 / (span_y * 1.5))
    cx, cy = 255, 133

    def project(point):
        lon, lat = point
        return (int(round(cx + wrap(lon) * coslat * zoom)), int(round(cy - (lat - center_lat) * zoom)))

    map_image = Image.new("RGB", BASE_SIZE, BG)
    md = ImageDraw.Draw(map_image)
    md.rectangle((15, 57, 496, 201), fill=(5, 15, 21))
    # The grid is latitude/longitude, not decorative straight route segments.
    grid_step = 5 if zoom > 10 else 10
    for lat in range(-80, 90, grid_step):
        y = project((center_lon, lat))[1]
        if 57 <= y <= 201:
            md.line((15, y, 496, y), fill=(10, 26, 34))
    for lon in range(-180, 181, grid_step):
        x = project((lon, center_lat))[0]
        if 15 <= x <= 496:
            md.line((x, 57, x, 201), fill=(10, 26, 34))
    world = _asset("world.json")
    for ring in world.get("land", []):
        projected = [project(p) for p in ring]
        # Avoid a dateline-closing polygon spanning an entire map.
        if not projected or max(x for x, y in projected) < 15 or min(x for x, y in projected) > 496 or max(y for x, y in projected) < 57 or min(y for x, y in projected) > 201:
            continue
        if max(x for x, y in projected) - min(x for x, y in projected) < 360 * coslat * zoom * 0.85:
            md.polygon(projected, fill=(10, 27, 33), outline=(38, 79, 88))
    for line in world.get("states", []):
        projected = [project(p) for p in line]
        if len(projected) > 1:
            for p1, p2 in zip(projected, projected[1:]):
                if abs(p2[0] - p1[0]) < 200:
                    md.line((p1, p2), fill=(29, 60, 68))
    route_pixels = [project(p) for p in route]
    md.line(route_pixels, fill=(68, 53, 30), width=5)
    md.line(route_pixels, fill=AMBER, width=2)
    for p in (route_pixels[0], route_pixels[-1]):
        x, y = p
        md.ellipse((x - 4, y - 4, x + 4, y + 4), fill=BG, outline=AMBER)
        md.rectangle((x - 1, y - 1, x + 1, y + 1), fill=WHITE)
    live_pos = _live_position(state)
    plotted_live = False
    if live_pos:
        x, y = project(live_pos)
        if 23 <= x <= 488 and 65 <= y <= 193:
            md.polygon(((x, y - 6), (x - 4, y + 4), (x, y + 2), (x + 4, y + 4)), fill=CYAN)
            plotted_live = True
    image.paste(map_image.crop((15, 57, 497, 202)), (15, 57))
    if live_pos:
        _text(draw, (16, 213), "LIVE POSITION / " + str(state["live"]["source"]), CYAN, max_width=475)
    else:
        _text(draw, (16, 213), "PLANNED ROUTE / NOT LIVE TRACKING", MUTED)
    # Small compass is a map reference, not an aircraft.
    _text(draw, (484, 68), "N", CYAN)
    draw.line((486, 81, 486, 95), fill=CYAN)
    draw.line((482, 85, 486, 81, 490, 85), fill=CYAN)
    return plotted_live


def _schedule(draw, state, config, now, flights, tz):
    _header(draw, state, now, "MY UPCOMING FLIGHTS")
    _text(draw, (497, 40), now.astimezone(tz).strftime("TIMES %Z"), AMBER, align="right")
    if not flights:
        _text(draw, (256, 115), "YOUR BOARD IS CLEAR", WHITE, 2, align="center")
        _text(draw, (256, 147), "NEW CALENDAR FLIGHTS APPEAR AUTOMATICALLY", MUTED, align="center")
        return
    _text(draw, (22, 63), "DATE / FLIGHT", MUTED)
    _text(draw, (174, 63), "ROUTE", MUTED)
    _text(draw, (376, 63), "DEPART", MUTED)
    _text(draw, (489, 63), "ARRIVE", MUTED, align="right")
    for index, flight in enumerate(flights[:4]):
        y = 80 + index * 35
        start, end = _dt(flight["start"]).astimezone(tz), _dt(flight["end"]).astimezone(tz)
        if index == 0:
            draw.rectangle((15, y - 4, 496, y + 26), fill=PANEL)
            draw.rectangle((15, y - 4, 17, y + 26), fill=AMBER)
        _text(draw, (24, y), start.strftime("%d %b"), CYAN)
        _text(draw, (24, y + 13), str(flight.get("number", "")) + (" DH" if flight.get("deadhead") else ""), MUTED, max_width=132)
        _text(draw, (174, y + 4), f"{flight.get('origin', '---')} > {flight.get('destination', '---')}", WHITE, 2, max_width=181)
        _text(draw, (376, y + 6), format_time(start), AMBER)
        _text(draw, (489, y + 6), format_time(end), WHITE, align="right")
    _text(draw, (16, 223), f"{len(flights)} UPCOMING / CALENDAR SCHEDULE", MUTED)


def _idle(draw, state, config, now, flights, tz):
    _header(draw, state, now, "OFF DUTY / FLIGHT CLOCK")
    local = now.astimezone(tz)
    _text(draw, (256, 73), format_time(local), WHITE, 7, align="center")
    _text(draw, (256, 134), local.strftime("%A / %d %B / %Z"), CYAN, align="center")
    draw.line((116, 157, 396, 157), fill=LINE)
    if flights:
        f = flights[0]
        _text(draw, (256, 175), "NEXT " + f"{f.get('origin', '---')} > {f.get('destination', '---')}", AMBER, 2, align="center")
        _text(draw, (256, 202), format_time(_dt(f["start"]).astimezone(tz), date_format="%a %d %b /", include_zone=True), MUTED, align="center")
    else:
        _text(draw, (256, 177), "NO UPCOMING FLIGHTS", AMBER, 2, align="center")
        _text(draw, (256, 204), "CONNECT YOUR CALENDAR TO FILL THE BOARD", MUTED, align="center")


def _nearby(draw, state, config, now, flights, tz):
    nearby = state.get("nearby") or []
    if not nearby:
        _idle(draw, state, config, now, flights, tz)
        return
    provider = str(nearby[0].get("source") or "PROVIDER DATA")[:18]
    _header(draw, state, now, "NEARBY TRAFFIC / " + provider)
    for i, aircraft in enumerate(nearby[:4]):
        y = 70 + i * 36
        draw.line((16, y + 27, 495, y + 27), fill=LINE)
        _text(draw, (20, y), aircraft.get("callsign") or aircraft.get("number") or aircraft.get("flight") or "UNKNOWN", WHITE, 2, max_width=190)
        route = f"{aircraft.get('origin') or '---'} > {aircraft.get('destination') or '---'}"
        _text(draw, (224, y + 4), route, AMBER, max_width=130)
        altitude = aircraft.get("altitude")
        _text(draw, (492, y + 4), f"{altitude} FT" if altitude is not None else "ALT --", MUTED, align="right", max_width=125)
    _text(draw, (16, 219), "YOUR FLIGHT SCHEDULE TAKES PRIORITY", CYAN)


def _visible_personal(items, now, config=None):
    """Defend against a stale backend frame leaving an expired card onscreen."""
    from .personal import personal_card_visible
    visible = []
    for item in items or []:
        if not isinstance(item, dict) or item.get("kind") not in {"appointment", "dinner"}:
            continue
        if not isinstance(item.get("title"), str) or not item["title"].strip():
            continue
        if personal_card_visible(item, config, now):
            visible.append(item)
    return visible


def _selected_personal(state, now, config=None):
    selected = state.get("selected_personal_item")
    if isinstance(selected, dict):
        if selected.get("dinner_pending") is True:
            from .household_policy import pending_dinner
            return pending_dinner(state, config or {}, now, tomorrow=selected.get("tomorrow_pending") is True)
        return next(iter(_visible_personal([selected], now, config)), None)
    items = _visible_personal(state.get("personal_items"), now, config)
    if isinstance(selected, str):
        return next((item for item in items if item.get("id") == selected), None)
    return items[0] if items else None


def _dinner_kids_allowed(state, config, now):
    if config.get("kids_filter_enabled") is not True:
        return True
    if "kids" in state:
        from .household_policy import kids_home_current
        return state.get("backend_available", True) is True and kids_home_current(state, config, now)
    # Legacy renderer inputs carry an already rechecked context; new GUI
    # snapshots additionally supply the dated record for an independent check.
    context = state.get("household_context")
    return isinstance(context, dict) and context.get("kids_home") is True


def _draw_title(draw, title, xy, width, height, scales=(4, 3, 2), color=WHITE, *, gap=9):
    """Fit a complete short title, wrapping words before reducing its size."""
    title = " ".join(_clean(title).split())
    for scale in scales:
        chars = max(1, (width + scale) // (6 * scale))
        lines = textwrap.wrap(title, width=chars, break_long_words=True, break_on_hyphens=False)
        line_height = 7 * scale + gap
        capacity = max(1, (height + gap) // line_height)
        if len(lines) <= capacity:
            break
    if len(lines) > capacity:
        lines = lines[:capacity]
        lines[-1] = lines[-1][:max(0, chars - 2)].rstrip() + ".."
    text_height = len(lines) * line_height - gap
    x, y = xy
    y += max(0, (height - text_height) // 2)
    for index, line in enumerate(lines):
        _text(draw, (x, y + index * line_height), line, color, scale, max_width=width)


def _civic_alert(draw, state, config, now):
    from .civic_alerts import visible_alerts

    if config.get("demo") or state.get("demo") or state.get("backend_available", True) is not True:
        return False
    alerts = visible_alerts([state.get("civic_alert")], now)
    if not alerts:
        return False
    alert = alerts[0]
    meeting = _dt(alert.get("meeting_at"))
    deadline = _dt(alert.get("comment_deadline"))
    zone = ZoneInfo("America/Chicago")
    _header(draw, state, now, "COUNCIL ALERT", page_scale=2, page_color=AMBER)
    _text(draw, (496, 45), alert["jurisdiction"], CYAN, max_width=295, align="right")
    _draw_title(draw, alert["title"], (17, 62), 478, 46, scales=(3, 2, 1))
    _draw_title(draw, alert["summary"], (17, 111), 478, 40, scales=(2, 1), color=MUTED)

    draw.rectangle((14, 154, 497, 225), fill=PANEL, outline=LINE)
    if meeting:
        _text(draw, (22, 165), "ATTEND", AMBER)
        _text(draw, (115, 162), format_time(meeting.astimezone(zone), include_zone=True, date_format="%a %m/%d"),
              WHITE, scale=2, max_width=368)
        _draw_title(draw, alert["venue"], (22, 178), 462, 25 if deadline else 41, scales=(2, 1))
    if deadline:
        link = urlsplit(alert["comment_url"])
        host = link.hostname
        if link.path not in {"", "/"} or link.query or link.fragment:
            host += " / LINK IN COUNCIL WATCH CHAT"
        clock = format_time(deadline.astimezone(zone), include_zone=True, date_format="%a %m/%d")
        if meeting:
            _text(draw, (22, 205), "ONLINE COMMENT BY", AMBER)
            _text(draw, (142, 205), clock, WHITE, max_width=341)
        else:
            _text(draw, (22, 165), "ONLINE COMMENT BY", AMBER)
            _text(draw, (22, 181), clock, WHITE, scale=2, max_width=462)
        _text(draw, (22, 216 if meeting else 207), host, CYAN, max_width=462)
    return True


def _snack_notice(draw, local_now, top):
    # Recheck the household-local cutoff on every frame, including while paused.
    snacks_closed = local_now.hour >= 17
    color = (244, 92, 92) if snacks_closed else GREEN
    fill = (43, 11, 16) if snacks_closed else (8, 28, 21)
    draw.rectangle((25, top, 486, top + 25), fill=fill, outline=color, width=2)
    _text(draw, (256, top + 6), "NO MORE SNACKS" if snacks_closed else "SNACKS OK",
          color, 2, align="center", max_width=440)


def _personal(draw, state, config, now, item, image=None):
    if item is None:
        _header(draw, state, now, "PERSONAL BOARD")
        _text(draw, (256, 108), "YOUR HOME BOARD IS CLEAR", WHITE, 2, align="center")
        _text(draw, (256, 143), "NEW CARDS APPEAR ON THEIR SCHEDULE", MUTED, align="center")
        return
    tz = _tz({"timezone": config.get("timezone") or item.get("timezone") or "UTC"})
    local_now = now.astimezone(tz)
    if item.get("snack_only") is True:
        _header(draw, state, now, "HOME BOARD")
        _text(draw, (25, 67), "SNACKS", CYAN, 2)
        _snack_notice(draw, local_now, 113)
        _text(draw, (256, 151), "SNACKS END AT 5:00 PM", MUTED, align="center")
        return
    start, end = _dt(item.get("start")), _dt(item.get("end"))
    dinner = item["kind"] == "dinner"
    shown_date = start.astimezone(tz) if start else local_now
    if dinner:
        from .personal import dinner_meal_date
        shown_date = dinner_meal_date(item, config) or shown_date.date()
        relative = ("TODAY / " if shown_date == local_now.date() else
                    "TOMORROW / " if shown_date == local_now.date() + timedelta(days=1) else "")
        date_label = relative + shown_date.strftime("%a %d %b")
    else:
        date_label = ("TODAY / " if shown_date.date() == local_now.date() else "") + shown_date.strftime("%a %d %b")
    _header(draw, state, now, "HOME BOARD" if dinner else "MY APPOINTMENT")
    _text(draw, (497, 40), date_label, AMBER, align="right", max_width=265)
    footer_y = 209
    if dinner:
        tomorrow = shown_date == local_now.date() + timedelta(days=1)
        _text(draw, (25, 67), "TOMORROW'S DINNER" if tomorrow else "TONIGHT'S DINNER", CYAN, 2)
        # Small place setting, drawn as pixels just like the rest of the wall.
        draw.ellipse((462, 62, 482, 82), outline=LINE, width=2)
        draw.ellipse((467, 67, 477, 77), outline=CYAN)
        draw.line((454, 63, 454, 81), fill=CYAN)
        draw.line((451, 62, 451, 68, 457, 68, 457, 62), fill=CYAN)
        draw.line((489, 62, 489, 81), fill=AMBER)
        sides = item.get("sides") if isinstance(item.get("sides"), str) else None
        ready, ready_until = _dt(item.get("ready_at")), _dt(item.get("ready_until"))
        photo = state.get("dinner_image")
        photo_present = (item.get("dinner_pending") is not True and image is not None
                         and isinstance(photo, Image.Image))
        width = 358 if photo_present else 464
        if photo_present:
            image.paste(photo.resize((88, 88), Image.Resampling.LANCZOS), (400, 81))
        if sides or ready:
            _draw_title(draw, item["title"], (25, 89), width, 40, scales=(3, 2))
            if sides:
                _paragraph(draw, "SIDES / " + sides, (25, 134), width, lines=2, gap=3, color=WHITE)
            if ready:
                clock = format_time(ready.astimezone(tz))
                if ready_until and ready_until > ready:
                    clock += " - " + format_time(ready_until.astimezone(tz), include_zone=True)
                else:
                    clock = format_time(ready.astimezone(tz), include_zone=True)
                _text(draw, (25, 158), "EXPECTED READY / " + clock, CYAN, max_width=width)
        else:
            _draw_title(draw, item["title"], (25, 96), width, 62)
        _snack_notice(draw, local_now, 171)
        from .household_policy import dessert_title
        dessert = dessert_title(state, config, now, shown_date)
        if dessert:
            _text(draw, (25, 201), "DESSERT", AMBER)
            _paragraph(draw, dessert, (81, 201), 405, lines=2, gap=2, color=WHITE)
            footer_y = 221
        from .personal import dinner_display_window
        current_window = dinner_display_window(item, config, now)
        until = current_window[1] if current_window else _dt(item.get("display_end")) or end
        if until:
            _text(draw, (25, footer_y), "CLEARS AT " + format_time(until.astimezone(tz), include_zone=True), MUTED, max_width=300)
        else:
            _text(draw, (25, footer_y), "TONIGHT'S MEAL", MUTED)
    else:
        _draw_title(draw, item["title"], (25, 63), 464, 72, scales=(3, 2))
        draw.rectangle((15, 145, 496, 196), fill=PANEL)
        draw.line((256, 153, 256, 187), fill=LINE)
        for x, label, value in ((26, "START", start), (270, "ENDS", end)):
            local = value.astimezone(tz) if value else None
            _text(draw, (x, 153), label + (" / " + local.strftime("%Z") if local else ""), CYAN)
            _text(draw, (x - 1, 170), format_time(local) if local else "--:--", AMBER, 3, max_width=215)
        if start and end and start <= now < end:
            status = "APPOINTMENT IN PROGRESS"
        elif start and start > now:
            minutes = max(0, int((start - now).total_seconds() // 60))
            status = f"STARTS IN {minutes // 60}H {minutes % 60:02d}M"
        else:
            status = "PERSONAL APPOINTMENT"
        _text(draw, (16, 209), status, WHITE, max_width=300)
    if item.get("dinner_pending") is not True:
        source = _clean(item.get("source") or "MANUAL")
        _text(draw, (496, footer_y), "VIA " + source, MUTED, align="right", max_width=165)


def _dinner_option_photo_box(index):
    return 22 + index * 122, 90, 104, 53


def _dinner_tiles(state):
    """Use identical photo bounds on the LED board and the presentation layer."""
    menu = state["dinner_options"]
    if state.get("dinner_page") == 1:
        extras = {row["number"]: row for row in menu["extras"]}
        for index, number in enumerate((5, 6)):
            yield number, (22, 67 + 86 * index, 70, 70), extras.get(number)
    else:
        for option in sorted(menu["options"], key=lambda row: row["number"]):
            number = option["number"]
            yield number, _dinner_option_photo_box(number - 1), option


@lru_cache(maxsize=2)
def _dinner_symbol(number):
    """Pixel illustrations for saved recipes that have no photo."""
    art = Image.new("RGB", (70, 70), BG)
    pen = ImageDraw.Draw(art)
    pen.ellipse((4, 4, 65, 65), fill=PANEL, outline=LINE)
    if number == 5:
        pen.polygon([(35, 12), (42, 27), (58, 29), (46, 41), (49, 57),
                     (35, 49), (21, 57), (24, 41), (12, 29), (28, 27)], fill=AMBER)
        pen.polygon([(35, 12), (35, 35), (12, 29), (28, 27)], fill=(255, 223, 133))
        pen.polygon([(35, 35), (58, 29), (46, 41), (49, 57)], fill=(237, 133, 49))
        for x, y in ((17, 18), (53, 16), (58, 46)):
            pen.line((x - 2, y, x + 2, y), WHITE)
            pen.line((x, y - 2, x, y + 2), WHITE)
    else:
        for x, y in ((24, 20), (35, 14), (46, 20)):
            pen.line([(x, 31), (x + 2, 27), (x - 2, y + 4), (x, y)], fill=WHITE, width=2)
        pen.rectangle((26, 54, 44, 56), fill=CYAN)
        pen.chord((12, 18, 58, 53), 0, 180, fill=CYAN)
        pen.line((12, 36, 58, 36), fill=BG, width=2)
        pen.line((11, 34, 59, 34), fill=GREEN, width=2)
        pen.line([(18, 40), (22, 45), (28, 48)], fill=WHITE, width=2)
    return art


def _dinner_extra(draw, image, panel, number, box, option):
    from .display import decode_artwork
    from PIL import ImageOps
    x, y, w, h = box
    top = y - 6
    color = AMBER if number == 5 else CYAN
    label = "FAMILY FAVORITE" if number == 5 else "LEFTOVER IDEA"
    draw.rectangle((15, top, 497, top + 81), fill=panel, outline=LINE)
    picture = decode_artwork(option.get("image_data")) if option else None
    if picture is None:
        picture = _dinner_symbol(number)
    else:
        picture = ImageOps.fit(picture, (w, h), method=Image.Resampling.LANCZOS)
    image.paste(picture, (x, y))
    if not option:
        _text(draw, (107, top + 17), label, MUTED, tracking=1)
        hint = ("Star a recipe in the Companion" if number == 5
                else "Tap 'We made this' to log leftovers")
        _draw_title(draw, hint, (107, top + 32), 380, 37, scales=(2, 1))
        return
    draw.rectangle((105, top + 4, 124, top + 21), fill=color)
    _text(draw, (110, top + 6), str(number), BG, 2)
    _text(draw, (134, top + 11), label, color, tracking=1)
    if option.get("dessert"):
        _text(draw, (250, top + 11), "DESSERT", CYAN)
    _text(draw, (487, top + 11), f"{option['minutes']} MIN", MUTED, align="right")
    sides = option.get("sides")
    _draw_title(draw, option["title"], (107, top + 26), 380, 32 if sides else 52, scales=(2, 1), gap=4)
    if sides:
        _paragraph(draw, sides, (107, top + 61), 380, lines=2, color=MUTED, gap=3)


def _dinner_options(draw, image, state, config, now):
    """Daily ideas and optional second page share the same afternoon palette."""
    from .display import decode_artwork
    local = now.astimezone(_tz(config))
    choosing = (local.hour, local.minute) >= (14, 30)
    background = (27, 16, 12) if choosing else BG
    panel = (40, 24, 17) if choosing else PANEL
    image.paste(background, (0, 0, 512, 256))
    _header(draw, state, now, "WHAT'S FOR DINNER?", page_scale=2, page_color=AMBER if choosing else CYAN)
    _text(draw, (497, 44), local.strftime("%a %d %b"), AMBER, align="right", max_width=170)
    for number, box, option in _dinner_tiles(state):
        if number in (5, 6):
            _dinner_extra(draw, image, panel, number, box, option)
            continue
        photo_x, photo_y, photo_width, photo_height = box
        x = photo_x - 7
        draw.rectangle((x, 61, x + 116, 228), fill=panel, outline=LINE)
        _text(draw, (x + 8, 68), str(option["number"]), AMBER, 2)
        dessert = option.get("dessert") is True
        if dessert:
            _text(draw, (x + 109, 66), "DESSERT", CYAN, align="right")
        _text(draw, (x + 109, 77 if dessert else 72), f"{option['minutes']} MIN", MUTED, align="right", max_width=77)
        picture = decode_artwork(option.get("image_data"))
        if picture is not None:
            from PIL import ImageOps
            picture = ImageOps.fit(picture, (photo_width, photo_height), method=Image.Resampling.LANCZOS)
            image.paste(picture, (photo_x, photo_y))
        else:
            draw.rectangle((photo_x, photo_y, photo_x + photo_width - 1, photo_y + photo_height - 1), fill=BG)
            _text(draw, (photo_x + photo_width // 2, 105), "PHOTO", MUTED, align="center", max_width=90)
            _text(draw, (photo_x + photo_width // 2, 117), "UNAVAILABLE", MUTED, align="center", max_width=90)
        _paragraph(draw, option["title"], (x + 5, 151), 108, lines=8, gap=3)
    draw.line((14, 232, 498, 232), fill=LINE)


def _paragraph(draw, value, xy, width, *, scale=1, lines=4, color=WHITE, gap=6):
    """Bound all external card text to its allotted rectangle."""
    if isinstance(value, (list, tuple)):
        value = "\n".join(str(line) for line in value[:lines])
    value = _clean(value)
    chars = max(1, (width + scale) // (6 * scale))
    wrapped = []
    for paragraph in value.splitlines() or [""]:
        wrapped.extend(textwrap.wrap(paragraph, chars, break_on_hyphens=False) or [""])
    clipped = wrapped[:lines]
    if len(wrapped) > lines and clipped:
        clipped[-1] = clipped[-1][:max(0, chars - 2)].rstrip() + ".."
    for index, line in enumerate(clipped):
        _text(draw, (xy[0], xy[1] + index * (7 * scale + gap)), line, color, scale, max_width=width)


def _selected_card(state, view):
    value = state.get("selected_" + view) or state.get("selected_card")
    return value if isinstance(value, dict) else None


def _source_info(card):
    source = card.get("source")
    name = source.get("name", "") if isinstance(source, dict) else str(source or "")
    url = card.get("source_url") or card.get("url") or (source.get("url") if isinstance(source, dict) else "")
    try:
        parsed = urlsplit(str(url or ""))
        host = parsed.hostname or ""
    except ValueError:
        host = ""
    published = card.get("published_at") or card.get("source_date")
    date = _dt(published)
    date_label = date.strftime("%d %b %Y") if date else str(published or "")[:10]
    return name, host, date_label


def _empty_card(draw, state, now, view):
    page = {"message": "PERSONAL MESSAGES", "inspiration": "A MOMENT FOR YOU", "health": "CURATED HEALTH READING", "layover": "MY TRIP / LAYOVER"}[view]
    _header(draw, state, now, page)
    _text(draw, (256, 108), "NO CARD TO DISPLAY", WHITE, 2, align="center")
    _text(draw, (256, 145), "YOUR DISPLAY FOLLOWS YOUR PRIVACY SETTINGS", MUTED, align="center")


def _message(draw, state, config, now, card):
    profile = str(card.get("profile") or card.get("owner") or card.get("recipient") or "").upper()
    _header(draw, state, now, "MESSAGE FOR " + profile)
    timestamp = _dt(card.get("received_at") or card.get("date") or card.get("observed_at"))
    label = format_time(timestamp.astimezone(_tz(config)), date_format="%d %b", include_zone=True) if timestamp else "FILTERED EMAIL"
    _text(draw, (497, 40), label, AMBER, align="right", max_width=265)
    sender = card.get("sender_name") or card.get("sender") or card.get("source") or "YOUR INBOX"
    if isinstance(sender, dict):
        sender = sender.get("name") or "YOUR INBOX"
    _text(draw, (24, 65), "FROM / " + str(sender), CYAN, max_width=464)
    _draw_title(draw, card.get("title") or card.get("subject") or "MESSAGE", (24, 83), 464, 59, scales=(3, 2))
    draw.line((24, 155, 487, 155), fill=LINE)
    _paragraph(draw, card.get("body") or card.get("summary") or "Open your email to read the message.", (24, 169), 464, lines=4, color=MUTED, gap=5)
    needs_reply = card.get("needs_reply") is True
    reply_label = (card.get("reply_label") or "REPLY NEEDED") if needs_reply else "OPEN YOUR EMAIL TO READ / REPLY"
    _text(draw, (24, 221), reply_label, AMBER if needs_reply else MUTED, max_width=464)


def _abstract_art(image, state, card):
    """Original offline pixel artwork, or a decoded image supplied by the app.

    Only an in-memory PIL image is accepted; no card can open a file path or URL.
    """
    artwork = state.get("artwork_image")
    if isinstance(artwork, Image.Image):
        artwork = artwork.convert("RGB")
        ratio = max(144 / artwork.width, 139 / artwork.height)
        artwork = artwork.resize((max(144, round(artwork.width * ratio)), max(139, round(artwork.height * ratio))), Image.Resampling.LANCZOS)
        x, y = (artwork.width - 144) // 2, (artwork.height - 139) // 2
        artwork = artwork.crop((x, y, x + 144, y + 139))
    else:
        artwork = Image.new("RGB", (144, 139), (11, 28, 35))
        art = ImageDraw.Draw(artwork)
        for y in range(0, 139, 4):
            shade = y / 139
            art.rectangle((0, y, 143, y + 3), fill=(int(11 + shade * 4), int(28 + shade * 18), int(35 + shade * 16)))
        art.ellipse((82, 20, 113, 51), fill=AMBER)
        art.polygon(((0, 110), (37, 49), (78, 110)), fill=(30, 86, 94))
        art.polygon(((49, 113), (98, 62), (143, 109), (143, 139), (0, 139)), fill=(24, 64, 73))
        art.polygon(((14, 139), (78, 93), (65, 112), (101, 139)), fill=(94, 148, 144))
        art.rectangle((0, 130, 143, 138), fill=(8, 28, 35))
        for x, y in ((15, 18), (42, 28), (66, 15)):
            art.rectangle((x, y, x + 1, y + 1), fill=CYAN)
    image.paste(artwork, (15, 63))


def _inspiration(draw, image, state, config, now, card):
    _header(draw, state, now, "A MOMENT FOR YOU")
    _abstract_art(image, state, card)
    draw.rectangle((14, 62, 159, 202), outline=LINE)
    _draw_title(draw, card.get("title") or "A LITTLE PERSPECTIVE", (180, 65), 313, 54, scales=(2,))
    _paragraph(draw, card.get("body") or card.get("quote") or card.get("summary") or "", (180, 132), 313, lines=5, color=MUTED, gap=7)
    source = card.get("attribution") or _source_info(card)[0]
    if source:
        _text(draw, (496, 215), source, CYAN, align="right", max_width=468)


def _health(draw, state, config, now, card):
    _header(draw, state, now, "CURATED HEALTH READING")
    _text(draw, (497, 40), "SOURCE SUMMARY", AMBER, align="right")
    _draw_title(draw, card.get("title") or "SAVED READING", (24, 61), 464, 56, scales=(2,))
    _paragraph(draw, card.get("body") or card.get("summary") or "Open the original source for the full article.", (24, 128), 464, lines=4, color=WHITE, gap=7)
    draw.line((24, 187, 487, 187), fill=LINE)
    name, host, date = _source_info(card)
    _text(draw, (24, 199), "SOURCE / " + name, CYAN, max_width=298)
    _text(draw, (488, 199), date, AMBER, align="right", max_width=158)
    _text(draw, (24, 215), host, MUTED, max_width=464)


def _layover(draw, state, config, now, card):
    _header(draw, state, now, "MY TRIP / LAYOVER")
    airport = card.get("airport") or card.get("destination") or "---"
    city = card.get("city") or _city(airport)
    _text(draw, (24, 66), airport, WHITE, 5, max_width=140)
    _text(draw, (165, 70), city, CYAN, 2, max_width=325)
    end = _dt(card.get("end") or card.get("display_end"))
    if end:
        zone = _tz({"timezone": config.get("timezone") or card.get("timezone") or "UTC"})
        _text(draw, (165, 94), "UNTIL " + format_time(end.astimezone(zone), date_format="%d %b", include_zone=True), MUTED, max_width=325)
    draw.rectangle((15, 124, 496, 196), fill=PANEL)
    hotel = card.get("hotel") if card.get("hotel_user_provided") is True or config.get("hotel_details_enabled") is True else None
    if isinstance(hotel, dict):
        name, address = hotel.get("name"), hotel.get("address")
    else:
        name, address = hotel, None
    if name:
        _text(draw, (26, 135), "HOTEL / PROVIDED BY YOU", CYAN)
        _paragraph(draw, name, (26, 153), 454, scale=2, lines=2, color=WHITE, gap=6)
        if address:
            _text(draw, (26, 207), address, MUTED, max_width=454)
    else:
        _text(draw, (26, 139), "YOUR NEXT LEG", CYAN)
        _paragraph(draw, card.get("next_flight") or card.get("body") or "Your flight schedule stays on the board while you are away.", (26, 159), 454, lines=3, color=WHITE, gap=6)
        _text(draw, (26, 209), "HOTEL DETAILS APPEAR ONLY WHEN YOU ADD THEM", MUTED, max_width=454)


def _setup(draw, state, config, now):
    card = state.get("setup") or _selected_card(state, "setup") or {}
    if not isinstance(card, dict):
        card = {}
    _header(draw, state, now, "WELCOME / SETUP")
    _draw_title(draw, card.get("title") or "SET UP YOUR FLIGHT WALL", (24, 62), 464, 63, scales=(3, 2))
    _paragraph(draw, card.get("body") or "Open the setup page on your phone or computer connected to this network.", (24, 139), 464, lines=3, color=MUTED, gap=6)
    draw.rectangle((15, 187, 496, 222), fill=PANEL, outline=LINE)
    url = card.get("url") or state.get("setup_url")
    if isinstance(url, str) and url.startswith(("https://", "http://")):
        _paragraph(draw, url, (25, 196), 464, lines=2, color=AMBER, gap=5)
    else:
        _text(draw, (25, 201), "OPEN FLIGHT WALL SETUP IN THE PORTS MENU", CYAN, max_width=464)


def _local_visit(draw, state, config, now):
    from .vps_leave_plan import format_owner_plan, owner_leave_plan
    _header(draw, state, now, "MY LOCAL VISIT / SCHEDULE")
    card = _selected_card(state, "local_visit") or {}
    start, end = _dt(card.get("display_start")), _dt(card.get("display_end"))
    if not start or not end or not start <= now < end:
        _text(draw, (256, 115), "NO LOCAL VISIT TO DISPLAY", MUTED, 2, align="center", max_width=464)
        return
    airport = card.get("airport") or "---"
    _text(draw, (24, 62), airport, WHITE, 5, max_width=140)
    _text(draw, (165, 70), _city(airport), CYAN, 2, max_width=325)
    zone = _tz({"timezone": config.get("timezone") or card.get("timezone") or "UTC"})
    arrival, departure = _dt(card.get("arrival")), _dt(card.get("departure"))
    draw.rectangle((15, 111, 496, 222), fill=PANEL)
    draw.line((261, 121, 261, 197), fill=LINE)
    _text(draw, (26, 122), "SCHEDULED ARRIVAL", CYAN)
    if arrival:
        local = arrival.astimezone(zone)
        _text(draw, (26, 142), format_time(local), WHITE, 4, max_width=224)
        _text(draw, (26, 180), local.strftime("%a %d %b / %Z"), MUTED, max_width=224)
    else:
        _text(draw, (26, 145), "TIME UNKNOWN", MUTED, 2, max_width=224)
    _text(draw, (279, 122), "NEXT DEPARTURE", CYAN)
    if departure:
        local = departure.astimezone(zone)
        _text(draw, (279, 145), format_time(local), WHITE, 3, max_width=206)
        _text(draw, (279, 177), local.strftime("%a %d %b / %Z"), MUTED, max_width=206)
    else:
        _text(draw, (279, 146), "UNKNOWN", AMBER, 2, max_width=206)
        _text(draw, (279, 177), "NO MATCHING OUTBOUND", MUTED, max_width=206)
    minutes = card.get("duration_minutes")
    has_stay = departure and type(minutes) is int and minutes >= 0
    estimated_home = _dt(card.get("estimated_home_at"))
    if estimated_home:
        _text(draw, (26, 192), "EST. HOME / " + format_time(estimated_home.astimezone(zone), date_format="%a %m/%d"),
              MUTED, max_width=224)
    if has_stay:
        _text(draw, (279, 192), f"PLANNED STAY / {minutes // 60}H {minutes % 60:02d}M", MUTED, max_width=206)
    opted_in = config.get("brief_leave_times_enabled") is True
    leave = (format_leave_clock(_dt(card.get("leave_at")), _dt(card.get("leave_window_start")),
                                _dt(card.get("leave_window_end")), zone) if opted_in else None)
    conflict = opted_in and card.get("leave_conflict") is True
    outbound = [row for row in state.get("flights", []) if isinstance(row, dict)
                and row.get("origin") == "VPS" and _dt(row.get("start")) == departure] if airport == "VPS" and departure else []
    plan = owner_leave_plan(outbound[0], config, now) if len(outbound) == 1 else None
    plan_clock = format_owner_plan(plan, zone)
    if plan_clock:
        _text(draw, (26, 204), "LEAVE HOME / OWNER PLAN / " + plan_clock, AMBER, max_width=454)
    leave_y = 216 if plan_clock else 204
    if leave:
        label = ("BUZZ BRIEF / " if plan_clock else "LEAVE HOME BY / ") + leave
        boundary = _dt(card.get("leave_boundary_at"))
        if boundary:
            label += " / HARD BOUNDARY " + format_time(boundary.astimezone(zone))
        _text(draw, (26, leave_y), label, AMBER, max_width=404 if conflict else 454)
        if conflict:
            _text(draw, (484, leave_y), "VERIFY", AMBER, align="right")
    elif conflict:
        _text(draw, (26, leave_y), "BRIEF CONFLICT / CHECK LEAVE TIME AND REPORT", AMBER, max_width=454)
    elif has_stay and opted_in and not plan_clock:
        _text(draw, (26, 204), "LEAVE HOME BY / NOT IN MATCHED BRIEF", MUTED, max_width=454)
    elif not has_stay:
        _text(draw, (26, 204), "SCHEDULE ONLY / LOCATION NOT CONFIRMED", MUTED, max_width=454)


def _flight_watch(draw, image, state, config, now, tz):
    """A public request never supplies position or selection for an owned leg."""
    card = _selected_card(state, "flight_watch") or {}
    ident = _clean(card.get("ident") or "PUBLIC FLIGHT")[:24]
    status = card.get("status", "pending")
    flight = card.get("flight")
    if status in {"scheduled", "tracking", "live", "stale"} and isinstance(flight, dict):
        live = card.get("live")
        observed = _dt(live.get("observed_at")) if isinstance(live, dict) else None
        fresh = (status in {"tracking", "live"} and observed and 0 <= (now - observed).total_seconds() <= 300
                 and flight.get("id") and live.get("flight_id") == flight.get("id") and _live_position({"live": live}))
        watch_state = dict(state, live=live if fresh else None, selected_flight=flight)
        _map(draw, image, watch_state, config, now, flight, tz, page="PUBLIC REQUEST / " + ident)
        return
    _header(draw, state, now, "PUBLIC FLIGHT REQUEST")
    _text(draw, (256, 72), ident, WHITE, 4, align="center", max_width=464)
    _text(draw, (256, 117), "REQUESTED DATE / " + str(card.get("date") or "UNKNOWN")[:10], CYAN, align="center", max_width=464)
    title, detail = {
        "unconfigured": ("FLIGHT LOOKUP NOT CONFIGURED", "CONNECT A PUBLIC FLIGHT DATA PROVIDER"),
        "pending": ("LOOKUP PENDING", "WAITING FOR A PROVIDER RESPONSE"),
        "ambiguous": ("MORE THAN ONE FLIGHT MATCH", "CHECK THE FLIGHT NUMBER AND DATE"),
        "not_found": ("NO MATCH FOUND", "CHECK THE FLIGHT NUMBER AND DATE"),
        "unavailable": ("FLIGHT DATA UNAVAILABLE", "THIS REQUEST DOES NOT HAVE A LIVE POSITION"),
        "error": ("FLIGHT LOOKUP UNAVAILABLE", "TRY REFRESHING THIS PUBLIC REQUEST"),
    }.get(status, ("FLIGHT DATA UNAVAILABLE", "THIS REQUEST DOES NOT HAVE A LIVE POSITION"))
    draw.rectangle((15, 144, 496, 219), fill=PANEL)
    _text(draw, (256, 158), title, AMBER, 2, align="center", max_width=464)
    _text(draw, (256, 195), detail, MUTED, align="center", max_width=464)


def _personal_travel(draw, state, now, rows, tz):
    _header(draw, state, now, "PERSONAL FLIGHTS")
    for index, row in enumerate(rows):
        y = 62 + index * 54
        depart = _dt(row["start"]).astimezone(tz)
        arrive = _dt(row["end"]).astimezone(tz)
        draw.rectangle((15, y, 496, y + 47), fill=PANEL)
        _text(draw, (24, y + 7), f"{row['number']} / {row['origin']} > {row['destination']}",
              WHITE, 2, max_width=342)
        label = {"listed": "LISTED", "jumpseat_requested": "JUMPSEAT REQUESTED", "confirmed": "CONFIRMED"}.get(row.get("status"), "UNVERIFIED")
        label = ("LISA" if row.get("traveler") == "lisa" else "CHRIS") + " / " + label
        _text(draw, (486, y + 9), label, CYAN if row.get("status") == "confirmed" else AMBER, align="right")
        departure = format_time(depart, date_format="%a %d %b", include_zone=True)
        arrival = format_time(arrive, date_format="%d %b", include_zone=True)
        _text(draw, (24, y + 30), f"DEP {departure} / ARR {arrival}", MUTED, max_width=460)


def _trip_legs(state, config):
    preview = state.get("trip_preview")
    preview = preview if isinstance(preview, dict) else {}
    zone = _tz({"timezone": config.get("timezone") or preview.get("timezone") or "UTC"})
    days = preview.get("days")
    rows = []
    if isinstance(days, list):
        for day_index, day in enumerate(days):
            if not isinstance(day, dict) or not isinstance(day.get("legs"), list):
                continue
            color = day.get("color")
            if not isinstance(color, (list, tuple)) or len(color) != 3 or not all(isinstance(c, int) and 0 <= c <= 255 for c in color):
                color = TRIP_COLORS[day_index % len(TRIP_COLORS)]
            for index, leg in enumerate(day["legs"]):
                if isinstance(leg, dict):
                    rows.append(dict(leg, _trip_date=day.get("date"), _trip_color=tuple(color),
                                     _leg_number=leg.get("leg_number", index + 1)))
    if not rows and isinstance(preview.get("flights"), list):
        dates = []
        counts = {}
        for leg in preview["flights"]:
            if not isinstance(leg, dict):
                continue
            start = _dt(leg.get("start"))
            day = start.astimezone(zone).date().isoformat() if start else "UNKNOWN"
            if day not in dates:
                dates.append(day)
            counts[day] = counts.get(day, 0) + 1
            rows.append(dict(leg, _trip_date=day, _trip_color=TRIP_COLORS[dates.index(day) % len(TRIP_COLORS)],
                             _leg_number=leg.get("leg_number", counts[day])))
    return preview, rows, zone


def _trip_page(state, count):
    pages = max(1, math.ceil(count / TRIP_PAGE_SIZE))
    try:
        page = max(0, int(state.get("trip_page", 0))) % pages
    except (ValueError, TypeError, OverflowError):
        page = 0
    return page, pages


def _trip_date(value, pattern="%a %m/%d"):
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").strftime(pattern)
    except ValueError:
        return "DATE UNKNOWN"


def _trip_range(preview):
    return _trip_date(preview.get("start_date"), "%d %b") + " - " + _trip_date(preview.get("end_date"), "%d %b")


def _flight_designator(leg, config):
    from .flight_alerts import operating_ident
    try:
        return operating_ident(leg, config.get("airline", ""))
    except (ValueError, TypeError, AttributeError):
        return "FLIGHT N/A"


def _trip_summary(draw, state, config, now):
    from .vps_leave_plan import format_owner_plan, owner_leave_plan
    preview, legs, zone = _trip_legs(state, config)
    page, pages = _trip_page(state, len(legs))
    _header(draw, state, now, "UPCOMING TRIP / SCHEDULE")
    _text(draw, (497, 40), f"PAGE {page + 1}/{pages}", AMBER, align="right")
    if not legs:
        _text(draw, (256, 115), "NO UPCOMING TRIP TO DISPLAY", MUTED, 2, align="center", max_width=464)
        return
    for index, leg in enumerate(legs[page * TRIP_PAGE_SIZE:(page + 1) * TRIP_PAGE_SIZE]):
        y = 60 + index * 48
        color = leg["_trip_color"]
        draw.rectangle((15, y, 496, y + 43), fill=PANEL)
        draw.rectangle((22, y + 9, 47, y + 32), outline=color)
        _text(draw, (35, y + 14), leg["_leg_number"], color, 2, align="center", max_width=22)
        _text(draw, (56, y + 8), _trip_date(leg["_trip_date"]), color, max_width=70)
        visits = preview.get("local_visits")
        visit = next((item for item in visits if isinstance(item, dict) and item.get("airport") == leg.get("destination")
                      and _dt(item.get("arrival")) == _dt(leg.get("end"))), None) if isinstance(visits, list) else None
        kind = "DEADHEAD" if leg.get("deadhead") else str(leg.get("destination")) + " VISIT" if visit else "OPERATING"
        _text(draw, (56, y + 26), kind, GREEN if visit else MUTED, max_width=70)
        origin, destination = leg.get("origin", "---"), leg.get("destination", "---")
        _text(draw, (139, y + 7), f"{origin} > {destination}", WHITE, 2, max_width=180)
        _text(draw, (139, y + 28), _flight_designator(leg, config), MUTED, max_width=180)
        start, end = _dt(leg.get("start")), _dt(leg.get("end"))
        times = format_time(start.astimezone(zone)) + " > " + format_time(end.astimezone(zone)) if start and end else "TIME UNKNOWN"
        if start and end:
            overnight = (end.astimezone(zone).date() - start.astimezone(zone).date()).days
            if overnight:
                times += f" +{overnight}D"
        _text(draw, (333, y + 10), times, color, max_width=154)
        if start and end:
            first_zone, last_zone = start.astimezone(zone).strftime("%Z"), end.astimezone(zone).strftime("%Z")
            label = first_zone if first_zone == last_zone else first_zone + " > " + last_zone
            minutes = visit.get("duration_minutes") if visit else None
            if isinstance(minutes, int) and minutes >= 0:
                label += f" / {minutes // 60}H{minutes % 60:02d}M STAY"
            _text(draw, (333, y + 28), label, MUTED, max_width=154)
        departure = _dt(visit.get("departure")) if visit else None
        if departure:
            # The visit may end on a different day. Keep its full departure
            # date beside the inbound leg rather than only a stay duration.
            draw.rectangle((137, y + 22, 328, y + 42), fill=PANEL)
            _text(draw, (139, y + 23), "DEP " + format_time(departure.astimezone(zone), date_format="%m/%d", include_zone=True), CYAN, max_width=188)
            if config.get("brief_leave_times_enabled") is True:
                leave = _dt(visit.get("leave_at"))
                conflict = visit.get("leave_conflict") is True
                if leave:
                    _text(draw, (139, y + 34), "LEAVE " + format_time(leave.astimezone(zone), date_format="%m/%d", include_zone=True), AMBER, max_width=188)
                elif conflict:
                    _text(draw, (139, y + 34), "LEAVE TIME CONFLICT", AMBER, max_width=188)
                if conflict:
                    draw.rectangle((331, y + 35, 492, y + 42), fill=PANEL)
                    _text(draw, (333, y + 36), "BRIEF / VERIFY REPORT", AMBER, max_width=154)
        plan = owner_leave_plan(leg, config, now)
        plan_clock = format_owner_plan(plan, zone, short=True)
        if plan_clock:
            draw.rectangle((55, y + 24, 130, y + 39), fill=PANEL)
            _text(draw, (56, y + 26), "OWNER PLAN", AMBER, max_width=70)
            report = _dt(plan.get("report_at"))
            if report:
                report_label = format_time(report.astimezone(zone),
                    date_format="%m/%d" if report.astimezone(zone).date() != start.astimezone(zone).date() else None)
                draw.rectangle((137, y + 22, 328, y + 42), fill=PANEL)
                _text(draw, (139, y + 28), _flight_designator(leg, config) + " / RPT " + report_label, MUTED, max_width=180)
            draw.rectangle((331, y + 22, 492, y + 42), fill=PANEL)
            _text(draw, (333, y + 23), "LEAVE HOME", AMBER, max_width=154)
            _text(draw, (333, y + 34), plan_clock, AMBER, max_width=154)
    _text(draw, (16, 211), _trip_range(preview), CYAN)
    first, last = page * TRIP_PAGE_SIZE + 1, min((page + 1) * TRIP_PAGE_SIZE, len(legs))
    _text(draw, (497, 211), f"LEGS {first}-{last} OF {len(legs)}", MUTED, align="right")
    if config.get("brief_leave_times_enabled") is True:
        visible_ids = {leg.get("id") for leg in legs[page * TRIP_PAGE_SIZE:(page + 1) * TRIP_PAGE_SIZE]}
        warnings = state.get("brief_leave_warnings")
        warnings = warnings if isinstance(warnings, list) else []
        if any(isinstance(row, dict) and row.get("reason") == "visit_not_matched"
               and row.get("flight_id") in visible_ids for row in warnings):
            _text(draw, (16, 222), "VPS LEAVE NOTE / VISIT NOT MATCHED / CHECK BUZZ BRIEF", AMBER, max_width=481)


def _trip_map(draw, image, state, config, now):
    preview, legs, zone = _trip_legs(state, config)
    page, pages = _trip_page(state, len(legs))
    selected_indexes = set(range(page * TRIP_PAGE_SIZE, min((page + 1) * TRIP_PAGE_SIZE, len(legs))))
    page_only = len(legs) > 12
    _header(draw, state, now, "TRIP MAP / " + _trip_range(preview))
    _text(draw, (497, 40), f"PAGE {page + 1}/{pages}", AMBER, align="right")
    layer = Image.new("RGB", BASE_SIZE, BG)
    md = ImageDraw.Draw(layer)
    md.rectangle((15, 59, 324, 201), fill=(5, 15, 21))
    routes = []
    for index, leg in enumerate(legs):
        if page_only and index not in selected_indexes:
            continue
        origin, destination = _airport(leg.get("origin")), _airport(leg.get("destination"))
        if origin and destination:
            route = great_circle((origin["lon"], origin["lat"]), (destination["lon"], destination["lat"]))
            routes.append((index, leg, route))
    if routes:
        center_lon = routes[0][2][0][0]
        points = [point for _, _, route in routes for point in route]
        def wrap(lon):
            return ((lon - center_lon + 180) % 360) - 180
        center_lat = (min(p[1] for p in points) + max(p[1] for p in points)) / 2
        coslat = max(.2, math.cos(math.radians(center_lat)))
        longitudes = [wrap(point[0]) * coslat for point in points]
        center_x = (min(longitudes) + max(longitudes)) / 2
        span_x = max(4.8, max(longitudes) - min(longitudes))
        span_y = max(2.4, max(point[1] for point in points) - min(point[1] for point in points))
        zoom = min(244 / (span_x * 1.2), 100 / (span_y * 1.2))
        def project(point):
            return (round(170 + (wrap(point[0]) * coslat - center_x) * zoom), round(130 - (point[1] - center_lat) * zoom))
        world = _asset("world.json")
        for ring in world.get("land", []):
            projected = [project(point) for point in ring]
            if projected and max(x for x, y in projected) - min(x for x, y in projected) < 360 * coslat * zoom * .85:
                md.polygon(projected, fill=(10, 27, 33), outline=(38, 79, 88))
        for line in world.get("states", []):
            projected = [project(point) for point in line]
            for a, b in zip(projected, projected[1:]):
                if abs(a[0] - b[0]) < 310:
                    md.line((a, b), fill=(29, 60, 68))
        # Dim context routes first, then the current legend page's routes.
        routes.sort(key=lambda row: row[0] in selected_indexes)
        for index, leg, route in routes:
            selected = index in selected_indexes
            color = leg["_trip_color"] if selected else tuple(round(c * .38) for c in leg["_trip_color"])
            pixels = [project(point) for point in route]
            md.line(pixels, fill=color, width=2 if selected else 1)
            for point in (pixels[0], pixels[-1]):
                x, y = point
                md.ellipse((x - 2, y - 2, x + 2, y + 2), fill=BG, outline=color)
        # Keep the geographic layer clear. Dates and city pairs identify
        # routes in the legend instead of placing text over the route lines.
    else:
        _text(md, (170, 119), "MAP COORDINATES", MUTED, align="center")
        _text(md, (170, 133), "UNAVAILABLE", MUTED, align="center")
    image.paste(layer.crop((15, 59, 325, 202)), (15, 59))
    for index, leg in enumerate(legs[page * TRIP_PAGE_SIZE:(page + 1) * TRIP_PAGE_SIZE]):
        y, color = 62 + index * 48, leg["_trip_color"]
        _text(draw, (339, y), _trip_date(leg["_trip_date"]), color, max_width=158, tracking=1)
        origin, destination = leg.get("origin", "---"), leg.get("destination", "---")
        _text(draw, (339, y + 13), f"{origin} > {destination}", WHITE, 2, max_width=158)
        detail = ("DH / " if leg.get("deadhead") else "") + _flight_designator(leg, config)
        if not _airport(origin) or not _airport(destination):
            detail = "MAP COORDS UNAVAILABLE"
        _text(draw, (339, y + 32), detail, MUTED, max_width=158)
    first, last = page * TRIP_PAGE_SIZE + 1, min((page + 1) * TRIP_PAGE_SIZE, len(legs))
    _text(draw, (16, 213), "PAGE ROUTES" if page_only else "ALL ROUTES / DATE COLORS", CYAN, tracking=1)
    _text(draw, (497, 213), f"LEGEND {first if legs else 0}-{last} OF {len(legs)}", MUTED, align="right")


def _home_weather(draw, state, config, now, local):
    """Show the airport observation separately from the local forecast."""
    from .extra_views import _section_fresh, _temperature, _weather_icon_kind
    from .flight_context_views import _airport_icon, _report_ready
    from .trip_weather import HOME_AIRPORT

    if (config.get("weather_enabled") is not True or config.get("demo") is True
            or state.get("demo") is True or state.get("backend_available") is False):
        return False

    weather = state.get("weather")
    forecast, high_low, night = "", [], False
    if isinstance(weather, dict) and weather.get("source") == "National Weather Service":
        today = weather.get("today")
        if (isinstance(today, dict) and today.get("date") == local.date().isoformat()
                and today.get("stale") is False and weather.get("stale") is not True
                and state.get("weather_stale") is not True and _section_fresh(weather, "daily", now)):
            summary = today.get("summary")
            forecast = summary if isinstance(summary, str) and summary != "Forecast unavailable" else ""
            if today.get("temperature_unit") == "F":
                for name, label in (("high", "HI"), ("low", "LO")):
                    value = _temperature(today.get(name))
                    if value != "--":
                        high_low.append(f"{label} {value}F")
            low_start, low_end = _dt(today.get("low_start")), _dt(today.get("low_end"))
            night = low_start is not None and low_end is not None and low_start <= now < low_end
    if _weather_icon_kind(forecast, night=night) in {"rain", "thunder"}:
        high_low.append("RAIN POSSIBLE")

    aviation = state.get("trip_weather")
    airport = aviation.get("today_airport") if isinstance(aviation, dict) else None
    observed = airport.get("metar") if isinstance(airport, dict) and airport.get("icao") == HOME_AIRPORT else None
    stamp, temperature, conditions = None, "--", ""
    if _report_ready("metar", observed, HOME_AIRPORT, now):
        stamp = _dt(observed.get("observed_at"))
        temperature = _temperature(observed.get("temperature_f"))
        summary = observed.get("summary")
        if isinstance(summary, str) and summary != "Conditions not specified":
            conditions = summary.split(";", 1)[0].strip()

    if temperature == "--" and not conditions and not forecast and not high_low:
        return False
    draw.rectangle((14, 58, 497, 96), fill=PANEL, outline=LINE)
    if stamp is not None and (temperature != "--" or conditions):
        heading = "VPS OBS " + format_time(stamp.astimezone(local.tzinfo))
        value = " / ".join(filter(None, (temperature + "F" if temperature != "--" else "", conditions)))
        icon = conditions
    else:
        heading, value, icon = "NWS TODAY", forecast, forecast
    if value:
        _airport_icon(draw, (23, 70), {"summary": icon, "is_daytime": not night}, None)
        _text(draw, (55, 64), heading, MUTED)
        _text(draw, (55, 79), value, WHITE, max_width=223)
    if high_low:
        _text(draw, (488, 64), "NWS FORECAST", CYAN, align="right")
        _text(draw, (488, 79), " / ".join(high_low), WHITE, align="right", max_width=210)
    return True


def _home(draw, state, config, now):
    from .card_preferences import card_enabled
    _header(draw, state, now, "HOME / TODAY")
    local = now.astimezone(_tz(config))
    weather = _home_weather(draw, state, config, now, local)
    _text(draw, (26, 111 if weather else 73), format_time(local), WHITE, 4, max_width=204)
    _text(draw, (26, 154 if weather else 127), local.strftime("%Z"), CYAN, 2)
    _text(draw, (26, 181 if weather else 161), local.strftime("%A"), WHITE, 2, max_width=204)
    _text(draw, (26, 205 if weather else 188), local.strftime("%d %b %Y"), MUTED, max_width=204)
    items = _visible_personal(state.get("personal_items"), now, config) if config.get("personal_enabled", True) else []
    items = [item for item in items if card_enabled("personal", config, item)]
    if not _dinner_kids_allowed(state, config, now):
        items = [item for item in items if item.get("kind") != "dinner"]
    items.sort(key=lambda item: _dt(item.get("start")) or now)

    actions = []
    projected = state.get("home_actions")
    if (isinstance(projected, (list, tuple)) and config.get("guest_mode") is not True
            and config.get("demo") is not True and state.get("demo") is not True
            and state.get("backend_available") is not False):
        for row in projected[:32]:
            if not isinstance(row, dict) or not isinstance(row.get("label"), str) or not row["label"].strip():
                continue
            detail = row.get("detail")
            actions.append((row["label"][:120], detail.strip()[:120] if isinstance(detail, str) else ""))

    def item_clock(item):
        start = _dt(item.get("start"))
        label = str(item.get("kind", "APPOINTMENT")).upper()
        return label + " / " + format_time(start.astimezone(local.tzinfo), include_zone=True) if start else label

    if actions:
        top = 105 if weather else 65
        rows = actions + [(item["title"], item_clock(item)) for item in items[:2]]
        for index, (label, detail) in enumerate(rows[:4]):
            y = top + index * 26
            draw.rectangle((245, y, 497, y + 23), fill=PANEL, outline=LINE)
            draw.rectangle((255, y + 6, 258, y + 9), fill=AMBER if index < len(actions) else CYAN)
            _draw_title(draw, label, (267, y + 3), 223, 11 if detail else 17, scales=(2, 1))
            if detail:
                _text(draw, (267, y + 14), detail, MUTED, max_width=223)
        remaining = len(actions) + len(items) - 4
        if remaining > 0:
            _text(draw, (497, top + 106), f"+{remaining} MORE", MUTED, align="right")
        return
    if not items:
        _text(draw, (369, 139 if weather else 108), "YOUR HOME BOARD", MUTED, 2, align="center", max_width=238)
        _text(draw, (369, 167 if weather else 136), "IS CLEAR", CYAN, 2, align="center", max_width=238)
    for index, item in enumerate(items[:2]):
        y = (104 if weather else 62) + index * (58 if weather else 75)
        draw.rectangle((245, y, 496, y + (55 if weather else 65)), fill=PANEL)
        _text(draw, (254, y + 8), item_clock(item), CYAN, max_width=234)
        _draw_title(draw, item["title"], (254, y + (20 if weather else 24)), 234, 33, scales=(2,))
    if len(items) > 2:
        _text(draw, (497, 222 if weather else 215), f"+{len(items) - 2} MORE ON YOUR BOARD", MUTED, align="right", max_width=242)


def _custody_outlook(draw, state, config, now):
    """Display only derived daily intervals; never guess a missing day's house."""
    _header(draw, state, now, "FAMILY / NEXT 10 DAYS", page_scale=2)
    outlook = state.get("custody_outlook")
    outlook = outlook if isinstance(outlook, dict) else {}
    zone = _tz({"timezone": config.get("timezone") or outlook.get("timezone") or "UTC"})
    first = now.astimezone(zone).date()
    rows = outlook.get("days")
    days = {row["date"]: row for row in rows if isinstance(row, dict) and isinstance(row.get("date"), str)} if isinstance(rows, list) else {}
    from .outlook import calendar_fresh
    stale = (outlook.get("stale") is not False or state.get("backend_available") is False
             or not calendar_fresh(outlook.get("last_sync"), now, config.get("kids_stale_minutes", 30)))
    plan = outlook.get("buzz_plan")
    plan = plan if isinstance(plan, dict) else {}
    travel = outlook.get("travel_labels")
    private_outlook = (not config.get("guest_mode") and not config.get("demo") and not state.get("demo")
                       and state.get("backend_available") is not False)
    travel = travel if private_outlook and isinstance(travel, dict) else {}
    custody_trips = outlook.get("custody_trip_days")
    custody_trips = custody_trips if private_outlook and not stale and isinstance(custody_trips, dict) else {}
    planned_duty_fresh = (not config.get("guest_mode") and not state.get("demo")
                          and state.get("backend_available") is not False
                          and calendar_fresh(outlook.get("roster_last_sync"), now, config.get("kids_stale_minutes", 30)))
    if planned_duty_fresh and any(isinstance(item, dict) and item.get("gone") is True for item in plan.values()):
        _text(draw, (497, 51), "BUZZ = PLANNED DUTY", MUTED, align="right", max_width=196)
    _text(draw, (497, 40), zone.key, MUTED, align="right", max_width=196)
    names = {"home": "MOM'S HOUSE", "away": "DAD'S HOUSE", "unknown": "UNKNOWN"}
    colors = {"home": (255, 116, 119), "away": (105, 169, 255), "unknown": MUTED, "mixed": WHITE}
    for index in range(10):
        date = first + timedelta(days=index)
        key = date.isoformat()
        row = days.get(key, {})
        travel_label = travel.get(key)
        travel_label = travel_label if isinstance(travel_label, str) else ""
        kind = row.get("state") if not stale else "unknown"
        kind = kind if kind in colors else "unknown"
        trip = custody_trips.get(key)
        trip = trip if isinstance(trip, dict) else {}
        x, y = 15 + (index % 5) * 98, 60 + (index // 5) * 83
        draw.rectangle((x, y, x + 89, y + 74), fill=PANEL, outline=CYAN if index == 0 else LINE)
        _text(draw, (x + 6, y + 7), "TODAY" if index == 0 else date.strftime("%a"), WHITE)
        _text(draw, (x + 83, y + 7), date.strftime("%m/%d"), MUTED, align="right")
        if (trip.get("parent") in ("Mom", "Dad") and isinstance(trip.get("place"), str)
                and 1 <= len(trip["place"]) <= 13):
            parent = trip["parent"]
            color = colors["home" if parent == "Mom" else "away"]
            _text(draw, (x + 45, y + 23), "WITH " + parent.upper(), color, align="center", max_width=82)
            _text(draw, (x + 45, y + 37), trip["place"].upper(), color, align="center", max_width=82)
        elif kind != "mixed":
            _text(draw, (x + 45, y + 30), names[kind], colors[kind], align="center", max_width=82, tracking=1)
        else:
            title_offset, segment_offset, segment_spacing = (17, 26, 9) if travel_label else (22, 33, 10)
            _text(draw, (x + 45, y + title_offset), "CHANGE DAY", WHITE, align="center")
            segments = row.get("segments")
            segments = [part for part in segments if isinstance(part, dict)] if isinstance(segments, list) else []
            if not segments:
                _text(draw, (x + 45, y + segment_offset + segment_spacing), "MIXED / CHECK", MUTED, align="center", max_width=82)
            for part_index, part in enumerate(segments[:3]):
                part_kind = part.get("state", "unknown")
                part_kind = part_kind if part_kind in names else "unknown"
                start = _dt(part.get("start"))
                label = {"home": "MOM", "away": "DAD", "unknown": "?"}[part_kind]
                when = format_time(start.astimezone(zone)) if start else "--:--"
                _text(draw, (x + 6, y + segment_offset + part_index * segment_spacing), when + " " + label,
                      colors[part_kind], max_width=78)
            if len(segments) > 3:
                _text(draw, (x + 83, y + 64), "+", MUTED, align="right")
        if travel_label:
            _text(draw, (x + 45, y + 54), travel_label, CYAN, align="center", max_width=86)
        duty = plan.get(key)
        if planned_duty_fresh and isinstance(duty, dict) and duty.get("gone") is True:
            _text(draw, (x + 45, y + 64), "BUZZ GONE", AMBER, align="center", max_width=82)


def _visit_activity(draw, state, config, now):
    from .display import fresh_household_status

    if state.get("demo") is not False or state.get("backend_available") is not True:
        return False
    activity = fresh_household_status(state, config, now).get("visit_activity")
    if not activity:
        return False

    visit_day = date.fromisoformat(activity["visit_date"])
    _header(draw, state, now, activity["title"])
    _text(draw, (15, 60), visit_day.strftime("TOMORROW / %a %m/%d"), CYAN, 2)
    draw.rectangle((15, 87, 497, 175), fill=PANEL, outline=LINE)
    _draw_title(draw, activity["idea"], (28, 94), 456, 74, scales=(2, 1))
    _text(draw, (15, 191), "BRING", CYAN)
    _paragraph(draw, activity["bring"], (15, 206), 482, lines=2, gap=4)
    return True


_GUEST_TITLES = {"guest_ops": "GUEST OPERATIONS", "guest_staying": "CURRENTLY STAYING",
                 "guest_messages": "GUEST MESSAGES"}


def _guest_message_briefing(draw, state, now, today, rows):
    from .guest_message_brief import message_brief_lines
    from .household_policy import GUEST_MESSAGES_PER_PAGE

    page = state.get("briefing_page", 0)
    pages = math.ceil(len(rows) / GUEST_MESSAGES_PER_PAGE)
    if type(page) is not int or not 0 <= page < pages:
        return False
    _header(draw, state, now, _GUEST_TITLES["guest_messages"], page_scale=2, compact=True)
    if pages > 1:
        _text(draw, (497, 36), f"{page + 1} / {pages}", MUTED, align="right")
    start = page * GUEST_MESSAGES_PER_PAGE
    for index, row in enumerate(rows[start:start + GUEST_MESSAGES_PER_PAGE]):
        y = 48 + index * 88
        support = row["kind"] == "support"
        title = "AIRBNB SUPPORT" if support else row.get("guest") or "GUEST MESSAGE"
        platform = "AIRBNB" if support else (row.get("platform") or "")
        platform = "BOOKING.COM" if platform == "booking" else platform
        scheduled = date.fromisoformat(row["date"])
        if scheduled == today:
            day = "TODAY"
        else:
            day = scheduled.strftime("%m/%d")
        tag = " / ".join(value for value in (platform, day) if value)
        if support:
            count = row.get("count")
            listing = f"{count} UNREAD UPDATES" if type(count) is int and count > 1 else "UNREAD UPDATE"
        else:
            listing = row.get("listing") or ""
        summary, action = (("CHECK YOUR AIRBNB SUPPORT INBOX", "REVIEW SUPPORT UPDATE") if support
                           else message_brief_lines(row.get("message_brief"), sent_on=scheduled))
        draw.rectangle((15, y, 497, y + 81), fill=PANEL, outline=LINE)
        scale = 2 if _width(title, 2) <= 295 else 1
        _text(draw, (24, y + 8), title, WHITE, scale, max_width=295)
        _text(draw, (488, y + 9), tag, MUTED, align="right", max_width=155)
        _text(draw, (24, y + 26), listing, CYAN, max_width=464)
        draw.line((24, y + 38, 488, y + 38), fill=LINE)
        _paragraph(draw, summary, (24, y + 44), 464, lines=2, gap=2)
        _text(draw, (24, y + 69), action, AMBER, max_width=464)
    return True


def _guest_briefing(draw, view, state, config, now, rows):
    from .household_policy import GUEST_ROWS_PER_PAGE, guest_operations_display_rows, guest_operations_tomorrow

    today = now.astimezone(_tz(config)).date()
    if view == "guest_messages":
        return _guest_message_briefing(draw, state, now, today, rows)
    if view == "guest_ops":
        rows = guest_operations_display_rows(rows, config, now)
    if view == "guest_ops" and rows and "arrivals" in rows[0]:
        # Older installations may still have a private counts-only snapshot.
        _header(draw, state, now, _GUEST_TITLES[view], page_scale=2, compact=True)
        _text(draw, (264, 52), "ARRIVALS", CYAN, align="center")
        _text(draw, (416, 52), "DEPARTURES", CYAN, align="center")
        for index, row in enumerate(sorted(rows, key=lambda item: item["date"])[:4]):
            y = 67 + 39 * index
            scheduled = date.fromisoformat(row["date"])
            label = {today: "TODAY", today + timedelta(days=1): "TOMORROW"}.get(
                scheduled, scheduled.strftime("%a").upper())
            draw.rectangle((15, y, 497, y + 34), fill=PANEL, outline=CYAN if scheduled == today else LINE)
            _text(draw, (24, y + 13), label + " " + scheduled.strftime("%m/%d"), WHITE)
            _text(draw, (264, y + 10), str(row["arrivals"]), WHITE, 2, align="center")
            _text(draw, (416, y + 10), str(row["departures"]), WHITE, 2, align="center")
        return True

    page = state.get("briefing_page", 0)
    pages = max(1, math.ceil(len(rows) / GUEST_ROWS_PER_PAGE))
    if type(page) is not int or not 0 <= page < pages or (not rows and view == "guest_staying"):
        return False
    _header(draw, state, now, _GUEST_TITLES[view], page_scale=2, compact=True)
    if not rows:
        _text(draw, (256, 111), "NO ARRIVALS OR DEPARTURES", WHITE, 2, align="center")
        window = "TOMORROW" if guest_operations_tomorrow(config, now) else "TODAY OR TOMORROW"
        _text(draw, (256, 135), window, MUTED, align="center")
        return True
    page_label = f"{page + 1} / {pages}" if pages > 1 else ""
    label = " / ".join(part for part in ("SCHEDULED" if view == "guest_staying" else "", page_label) if part)
    if label:
        _text(draw, (497, 36), label, MUTED, align="right")

    start = page * GUEST_ROWS_PER_PAGE
    for index, row in enumerate(rows[start:start + GUEST_ROWS_PER_PAGE]):
        y = 48 + 45 * index
        platform = row.get("platform") or "-"
        if platform == "booking":
            platform = "BOOKING.COM"
        guest = row.get("guest") or "GUEST NAME UNAVAILABLE"
        listing = row.get("listing") or "LISTING UNAVAILABLE"
        if view == "guest_ops":
            arrival = row["kind"] == "arrival"
            action, accent = ("CHECK-IN", GREEN) if arrival else ("CHECK-OUT", AMBER)
        else:
            action, accent = "CHECKS OUT", CYAN
        scheduled = date.fromisoformat(row["date"])
        day = {today: "TODAY", today + timedelta(days=1): "TOMORROW"}.get(scheduled, scheduled.strftime("%a"))
        draw.rectangle((15, y, 497, y + 40), fill=PANEL, outline=LINE)
        draw.line((125, y + 1, 125, y + 39), fill=LINE)
        _text(draw, (24, y + 8), action, accent, max_width=93)
        _text(draw, (24, y + 26), day + " " + scheduled.strftime("%m/%d"), MUTED, max_width=93)
        name_scale = 2 if _width(guest, 2) <= 256 else 1
        _text(draw, (138, y + (6 if name_scale == 2 else 9)), guest, WHITE, name_scale, max_width=256)
        _text(draw, (138, y + 26), listing, WHITE, max_width=348)
        draw.rectangle((405, y + 6, 488, y + 18), outline=LINE)
        _text(draw, (447, y + 9), platform, CYAN, align="center", max_width=75)
    return True


def _guest_summary(draw, state, config, now):
    from .household_policy import guest_operations_summary

    summary = guest_operations_summary(state, config, now)
    if not summary:
        return False
    _header(draw, state, now, "HOST BRIEF", page_scale=2)
    panels = ((15, 482, "TOMORROW"),) if len(summary["rows"]) == 1 else (
        (15, 235, "TODAY"), (262, 235, "TOMORROW"))
    for (x, width, label), row in zip(panels, summary["rows"]):
        draw.rectangle((x, 64, x + width, 215), fill=PANEL, outline=LINE)
        _text(draw, (x + 10, 75), label, CYAN, 2)
        _text(draw, (x + width - 12, 79), date.fromisoformat(row["date"]).strftime("%a %m/%d"),
              MUTED, align="right")
        draw.line((x + 10, 96, x + width - 10, 96), fill=LINE)
        for offset, count, heading, color in ((10, row["arrivals"], "CHECK-INS", GREEN),
                                                (width // 2 + 9, row["departures"], "CHECKOUTS", AMBER)):
            _text(draw, (x + offset, 104), str(count), color, 2, max_width=100)
            _text(draw, (x + offset, 126), heading, MUTED)
        actions = []
        for action in row["actions"]:
            if action.startswith("VERIFY "):
                actions.extend(f"VERIFY TURNOVER / {name}" for name in row["turnover_listings"][:2])
            elif action.startswith("REVIEW "):
                actions.append(action)
        for index, action in enumerate(actions[:4] or ["NO FOLLOW-UPS LISTED"]):
            _text(draw, (x + 10, 147 + 16 * index), action,
                  WHITE if index == 0 else MUTED, max_width=width - 19)
    source = "HOSPITABLE / AI PRIORITY" if summary["ai_ordered"] else "HOSPITABLE"
    _text(draw, (15, 221), source, MUTED)
    return True


def _home_briefing(draw, view, state, config, now):
    from .household_policy import (HEADLINES_PER_PAGE, HOME_BRIEFING_VIEWS, LOCAL_EVENTS_PER_PAGE,
                                   MAX_HEADLINES, home_briefing_sections)

    section = home_briefing_sections(state, config, now).get(HOME_BRIEFING_VIEWS[view][0])
    if not section:
        return False
    rows = section["rows"]
    if view in _GUEST_TITLES:
        return _guest_briefing(draw, view, state, config, now, rows)
    if not rows:
        return False
    if view == "home_headlines":
        page = state.get("briefing_page", 0)
        count = min(len(rows), MAX_HEADLINES)
        if type(page) is not int or not 0 <= page * HEADLINES_PER_PAGE < count:
            return False
        start = page * HEADLINES_PER_PAGE
        _header(draw, state, now, "HEADLINES", page_scale=2)
        checked = _dt(section.get("synced"))
        if checked is not None:
            _text(draw, (497, 43), "CHECKED " + format_time(checked.astimezone(_tz(config))), MUTED, align="right")
        for index, row in enumerate(rows[start:min(start + HEADLINES_PER_PAGE, count)]):
            y = 67 + 80 * index
            draw.rectangle((15, y, 497, y + 74), fill=PANEL, outline=LINE)
            _draw_title(draw, row["title"], (25, y + 4), 460, 50, scales=(2, 1))
            published = date.fromisoformat(row["date"]).strftime("%m/%d")
            posted_at = _dt(row.get("published_at"))
            if posted_at is not None:
                published += " " + format_time(posted_at.astimezone(_tz(config)))
            _text(draw, (25, y + 61), row["source"] + " / " + published, MUTED, max_width=460)
    elif view == "home_events":
        page = state.get("briefing_page", 0)
        if type(page) is not int or not 0 <= page * LOCAL_EVENTS_PER_PAGE < len(rows):
            return False
        _header(draw, state, now, "LOCAL EVENTS", page_scale=2)
        pages = math.ceil(len(rows) / LOCAL_EVENTS_PER_PAGE)
        if pages > 1:
            _text(draw, (497, 43), f"{page + 1} / {pages}", MUTED, align="right")
        start_row = page * LOCAL_EVENTS_PER_PAGE
        zone = _tz(config)
        for index, row in enumerate(rows[start_row:start_row + LOCAL_EVENTS_PER_PAGE]):
            y = 63 + 82 * index
            scheduled = date.fromisoformat(row["date"])
            start, end = _dt(row.get("start")), _dt(row.get("end"))
            timing = "ALL DAY" if row.get("all_day") is True else "TIME UNLISTED"
            if start is not None:
                local_start = start.astimezone(zone)
                timing = format_time(local_start)
                if end is not None:
                    local_end = end.astimezone(zone)
                    timing += " - " + format_time(local_end)
                    if local_end.date() != local_start.date():
                        timing += local_end.strftime(" %m/%d")
            draw.rectangle((15, y, 497, y + 77), fill=PANEL, outline=LINE)
            _draw_title(draw, row["title"], (25, y + 5), 462, 37, scales=(2, 1))
            _text(draw, (25, y + 44), scheduled.strftime("%a %m/%d") + " / " + timing, CYAN, max_width=290)
            _text(draw, (487, y + 44), row["source"], MUTED, align="right", max_width=167)
            _draw_title(draw, row.get("location") or "VENUE UNLISTED", (25, y + 54), 462, 23, scales=(1,))
    return True


def _today_activities(draw, state, config, now):
    from .outlook import ACTIVITIES_PER_PAGE, activity_agenda, agenda_focus

    outlook = state.get("custody_outlook") or {}
    zone = _tz({"timezone": config.get("timezone") or outlook.get("timezone") or "UTC"})
    available = state.get("backend_available", True) and not state.get("demo")
    agenda = activity_agenda(outlook, config, now, backend_available=available)
    tomorrow = agenda is not None and agenda["tomorrow"]
    day = agenda["date"] if agenda is not None else now.astimezone(zone).date()
    _header(draw, state, now, "TOMORROW'S ACTIVITIES" if tomorrow else "TODAY'S ACTIVITIES",
            page_scale=2, page_color=AMBER if tomorrow else CYAN)
    date_label = day.strftime("%a %m/%d")
    rows = agenda["rows"] if agenda is not None else None
    if not rows:
        _text(draw, (497, 44), date_label, MUTED, align="right")
        label = "NO ACTIVITIES SCHEDULED" if rows == [] else "ACTIVITIES UNAVAILABLE"
        _text(draw, (256, 126), label, MUTED, 2, align="center")
        return

    pages = math.ceil(len(rows) / ACTIVITIES_PER_PAGE)
    page = state.get("agenda_page", 0)
    page = min(max(page, 0), pages - 1) if type(page) is int else 0
    offset = page * ACTIVITIES_PER_PAGE
    if pages > 1:
        date_label += f" / {page + 1} OF {pages}"
    _text(draw, (497, 44), date_label, MUTED, align="right")
    focus = agenda_focus(rows, now)
    for index, (start, end, title, all_day) in enumerate(rows[offset:offset + ACTIVITIES_PER_PAGE]):
        y = 60 + index * 28
        draw.rectangle((15, y, 497, y + 24), fill=PANEL, outline=LINE)
        if all_day:
            clock = "ALL DAY"
        else:
            begins = "EARLIER" if start.date() < day else format_time(start)
            ends = "NEXT DAY" if end.date() > day else format_time(end)
            clock = f"{begins} - {ends}"
        _text(draw, (23, y + 9), clock, CYAN, max_width=132)
        marker = focus[offset + index]
        width = 286 if marker else 327
        scale = 2 if _width(title, 2) <= width else 1
        _text(draw, (163, y + (6 if scale == 2 else 9)), title, WHITE, scale, max_width=width)
        if marker:
            _text(draw, (488, y + 9), marker, GREEN if marker == "NOW" else AMBER, align="right")


def visible_timers(state, now):
    """Bound display input and derive each countdown from its absolute deadline."""
    source = state.get("timers")
    if not isinstance(source, list):
        return []
    result = []
    for row in source:
        if not isinstance(row, dict) or row.get("status") == "cancelled":
            continue
        end = _dt(row.get("ends_at"))
        if end is None or now - end >= COMPLETED_RETENTION:
            continue
        remaining = max(0, math.ceil((end - now).total_seconds()))
        result.append({"label": str(row.get("label") or "TIMER"), "remaining_seconds": remaining})
        if len(result) == 5:
            break
    return result


def _timer_countdown(seconds):
    if seconds <= 0:
        return "DONE"
    if seconds < 3600:
        return f"{seconds // 60:02d}:{seconds % 60:02d}"
    if seconds < 10 * 3600:
        return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
    if seconds < 100 * 3600:
        return f"{seconds // 3600}H{seconds // 60 % 60:02d}M"
    return f"{seconds // 86400}D {seconds // 3600 % 24:02d}H"


def shopping_ticker_names(state):
    """Accept only bounded display names, never arbitrary objects or markup."""
    shopping = state.get("shopping_list")
    if not isinstance(shopping, dict) or shopping.get("enabled") is False or shopping.get("visible") is False:
        return []
    items = shopping.get("items")
    if not isinstance(items, list):
        return []
    names = []
    for item in items[:100]:
        name = item.get("name") if isinstance(item, dict) else None
        if isinstance(name, str):
            name = _clean(" ".join(name.split())[:80]).strip()
            if name:
                names.append(name)
    return names


def _overlay_progress(value, active):
    if value is None:
        return float(bool(active))
    try:
        return max(0.0, min(1.0, float(value)))
    except (ValueError, TypeError):
        return float(bool(active))


@lru_cache(maxsize=16)
def _shopping_panel(width):
    ticker = Image.new("RGB", (width, 11), PANEL)
    draw = ImageDraw.Draw(ticker)
    _text(draw, (3, 2), "SHOPPING", GREEN)
    draw.line((54, 1, 54, 9), fill=LINE)
    return ticker


def _shopping_offset(offset):
    try:
        offset = float(offset)
        return offset if math.isfinite(offset) else 0.0
    except (ValueError, TypeError):
        return 0.0


def _shopping_cycle(names):
    return "   /   ".join(names) + "   /   "


def _shopping_ticker(names, offset, width):
    ticker = _shopping_panel(width).copy()
    cycle = _shopping_cycle(names)
    offset = _shopping_offset(offset)
    pixels = int(offset) % (len(cycle) * 6)
    index, partial = divmod(pixels, 6)
    scroll_width = width - SHOPPING_TEXT_X - 2
    viewport = Image.new("RGB", (scroll_width, ticker.height), PANEL)
    letters = "".join(cycle[(index + i) % len(cycle)] for i in range((scroll_width + 11) // 6))
    _text(ImageDraw.Draw(viewport), (-partial, 2), letters, WHITE)
    ticker.paste(viewport, (SHOPPING_TEXT_X, 0))
    return ticker


@lru_cache(maxsize=2)
def _shopping_pages(names, columns):
    pages, line = [], ""
    for name in names:
        for part in textwrap.wrap(name, columns, break_on_hyphens=False):
            combined = line + " / " + part if line else part
            if len(combined) > columns:
                pages.append(line)
                line = part
            else:
                line = combined
    return (*pages, line)


def _timer_tiles(timers, progress):
    """Reveal countdowns along the top edge of the board."""
    cell_width, cell_height, gap = 94, 32, 5
    visible_height = round(cell_height * progress)
    if not visible_height:
        return []
    first = (BASE_SIZE[0] - (len(timers) * cell_width + (len(timers) - 1) * gap)) // 2
    patches = []
    for index, timer in enumerate(timers):
        tile = Image.new("RGB", (cell_width, cell_height), PANEL)
        draw = ImageDraw.Draw(tile)
        draw.rectangle((0, 0, cell_width - 1, cell_height - 1), outline=LINE)
        color = AMBER if timer["remaining_seconds"] == 0 else CYAN
        _text(draw, (cell_width // 2, 3), timer["label"], WHITE, align="center", max_width=cell_width - 8)
        _text(draw, (cell_width // 2, 14), _timer_countdown(timer["remaining_seconds"]), color,
              scale=2, align="center", max_width=cell_width - 6)
        if visible_height < cell_height:
            tile = tile.crop((0, 0, cell_width, visible_height))
        patches.append(((first + index * (cell_width + gap), 0, tile.width, tile.height), tile))
    return patches


def compose_display_overlays(image, state, now, timer_progress=None, *, presentation=False):
    """Draw timers and the footer ticker without changing any card geometry."""
    timers = visible_timers(state, now)
    names = shopping_ticker_names(state)
    tiles = _timer_tiles(timers, _overlay_progress(timer_progress, timers)) if timers else []
    if not tiles and not names:
        return image
    output = image.copy()
    if presentation and tiles:
        output.info["timer_tiles"] = tiles
    else:
        for (x, y, _, _), tile in tiles:
            output.paste(tile, (x, y))
    if names:
        position = _deck_position(state)
        right = position[2] - 27 if position else 498
        width = right - 15
        offset = state.get("shopping_ticker_offset", 0)
        if state.get("shopping_ticker_paged") is True:
            ticker = _shopping_panel(width).copy()
            pages = _shopping_pages(tuple(names), (width - SHOPPING_TEXT_X - 2) // 6)
            page = int(_shopping_offset(offset) // (SHOPPING_PAGE_SECONDS * SHOPPING_PIXELS_PER_SECOND))
            _text(ImageDraw.Draw(ticker), (SHOPPING_TEXT_X, 2), pages[page % len(pages)], WHITE)
        elif presentation:
            ticker = _shopping_panel(width)
            output.info["shopping_scroll"] = (right - 2, _shopping_cycle(names), _shopping_offset(offset))
        else:
            ticker = _shopping_ticker(names, offset, width)
        output.paste(ticker, (15, SHOPPING_TICKER_TOP))
    return output


def compose_timer_strip(image, state, now, progress=None):
    """Compatibility helper for callers composing the timer overlay alone."""
    return compose_display_overlays(image, state, now, progress)


def render_frame(state, config, size=BASE_SIZE, *, replay_scene=None):
    """Render a snapshot; explicit ``state['now']`` makes output deterministic.

    Schedule times and the header clock use the configured timezone, with its
    abbreviation beside each time group. Missing map
    coordinates are reported rather than guessed. A calendar never becomes
    claimed live tracking: the map stays a planned great-circle route.
    """
    state, config = state or {}, config or {}
    state = dict(state)
    state["display_timezone"] = config.get("timezone", "UTC")
    state.setdefault("demo", bool(config.get("demo", False)))
    state.setdefault("shopping_ticker_paged", config.get("shopping_ticker_paged", False))
    now = _dt(state.get("now")) or datetime.now(timezone.utc)
    tz = _tz(config)
    flights = _flights(state, config, now)
    flight = _selected(state, flights)
    image = Image.new("RGB", BASE_SIZE, BG)
    draw = ImageDraw.Draw(image)
    view = state.get("view", "details")
    from .card_preferences import card_enabled
    selected_item = _selected_personal(state, now, config) if view == "personal" else None
    if not card_enabled(view, config, selected_item):
        # A paused/manual slot can outlive its visibility preference. The home
        # board separately filters its mini-cards, so no hidden item leaks there.
        view = "home"
        state = dict(state, view="home", selected_personal_item=None, selected_card=None,
                     selected_layover=None, artwork_image=None)
    personal_item = None
    if view == "map":
        _map(draw, image, state, config, now, flight, tz)
    elif view == "schedule":
        _schedule(draw, state, config, now, flights, tz)
    elif view == "nearby":
        from .extra_views import render_nearby
        render_nearby(draw, image, state, config, now)
    elif view == "weather":
        from .extra_views import render_weather
        render_weather(draw, image, state, config, now)
    elif view == "flight_status":
        from .flight_status_view import render_operating
        render_operating(draw, image, state, config, now)
    elif view == "flight_brief":
        from .flight_brief_view import render_brief
        render_brief(draw, state, config, now)
    elif view == "buzz_board":
        from .buzz_board import draw_buzz
        if not draw_buzz(draw, image, state, config, now):
            view = "home"
            state = dict(state, view="home")
            _home(draw, state, config, now)
    elif view == "flight_scene":
        from .flight_scene_data import flight_scene
        # Never paint an old selection after an outage or expired position,
        # including during a paused or manually held slot.
        scene = flight_scene(state, now, config) if replay_scene is None else None
        if (replay_scene is not None and replay_scene.get("history_replay") is True
                and state.get("backend_available") is True and state.get("demo") is False
                and config.get("demo") is False and config.get("guest_mode") is False
                and card_enabled("buzz_board", config) and card_enabled("details", config)):
            scene = replay_scene
        if scene:
            _flight_scene_board(draw, state, now, scene, image)
            if scene.get("history_replay"):
                prefix = "PAUSED" if scene["history_paused"] else f"{scene['history_speed']}X"
                mark = "GAP / LAST SAMPLE" if scene.get("history_gap") else "REPLAY"
                draw.rectangle((12,204,500,222),fill=BG)
                _text(draw, (15,211), f"{mark}   {prefix}   {scene['now'][11:19]} UTC   ESC BACK", AMBER)
            if state.get("defer_display_overlays") and "scene_elapsed" in state:
                scene.update(paused=state.get("rotation_paused", False),
                             hold_seconds=state.get("rotation_hold_seconds", 0))
                image.info["flight_scene"] = (scene, state["scene_elapsed"])
        else:
            view = "home"
            state = dict(state, view="home")
            _home(draw, state, config, now)
    elif view in {"operating_map", "trip_weather", "airport_today", "national_radar", "airport_alerts"}:
        from .flight_context_views import render_context
        render_context(draw, image, state, config, now)
    elif view == "civic_alert":
        if not _civic_alert(draw, state, config, now):
            view = "home"
            state = dict(state, view="home")
            _home(draw, state, config, now)
    elif view == "personal":
        personal_item = selected_item
        if personal_item and personal_item.get("kind") == "dinner" and not _dinner_kids_allowed(state, config, now):
            personal_item = None
        _personal(draw, state, config, now, personal_item, image)
    elif view == "dinner_options":
        from .household_policy import dinner_options_visible
        if dinner_options_visible(state, config, now):
            _dinner_options(draw, image, state, config, now)
        else:
            view = "home"
            state = dict(state, view="home", selected_card=None)
            _home(draw, state, config, now)
    elif view == "setup":
        _setup(draw, state, config, now)
    elif view == "custody_outlook":
        _custody_outlook(draw, state, config, now)
    elif view == "today_activities":
        _today_activities(draw, state, config, now)
    elif view == "chris_agenda":
        from .chris_agenda import draw_agenda
        shown = draw_agenda(draw, state, config, now)
        if shown is None:
            view = "home"
            state = dict(state, view="home")
            _home(draw, state, config, now)
        elif shown and state.get("defer_display_overlays"):
            image.info["agenda_shown_ids"] = shown
    elif view == "visit_activity":
        if not _visit_activity(draw, state, config, now):
            view = "home"
            state = dict(state, view="home")
            _home(draw, state, config, now)
    elif view == "guest_calendar":
        from .host_calendar_view import BOOKING_GRID_BOX, calendar_page, draw_booking_grid

        selected = calendar_page(state, config, now)
        if selected is None:
            view = "home"
            state = dict(state, view="home")
            _home(draw, state, config, now)
        else:
            day, rows, page, pages = selected
            _header(draw, state, now, "BOOKING CALENDAR", page_scale=2, compact=True)
            label = "HOSPITABLE / 7 DAYS"
            if pages > 1:
                label += f" / {page} OF {pages}"
            _text(draw, (497, 38), label, MUTED, align="right")
            if not state.get("defer_display_overlays"):
                x, top, width, height = BOOKING_GRID_BOX
                image.paste(draw_booking_grid(day, rows, (width, height)), (x, top))
    elif view in {"guest_summary", "home_headlines", "home_events", *_GUEST_TITLES}:
        shown = (_guest_summary(draw, state, config, now) if view == "guest_summary"
                 else _home_briefing(draw, view, state, config, now))
        if not shown:
            view = "home"
            state = dict(state, view="home")
            _home(draw, state, config, now)
    elif view == "couple_photos":
        movie = state.get("family_video")
        _header(draw, state, now, "TOGETHER  /  VIDEO" if movie else "TOGETHER")
        if movie:
            _text(draw, (497, 40), movie, CYAN, align="right", max_width=266)
            if state.get("movie_wait"):
                _text(draw, (256, 135), state["movie_wait"], MUTED, align="center")
    elif view == "camera_highlights":
        from .camera_highlights import draw_highlights
        draw_highlights(draw, state, now)
    elif view == "local_visit":
        _local_visit(draw, state, config, now)
    elif view == "flight_watch":
        _flight_watch(draw, image, state, config, now, tz)
    elif view == "personal_travel":
        from .personal_travel import ROWS_PER_PAGE, visible_travel
        card = _selected_card(state, view) or {}
        rows = (visible_travel(card.get("legs"), config, now)
                if state.get("demo") is False and state.get("backend_available", True) is True else [])
        if rows:
            _personal_travel(draw, state, now, rows[:ROWS_PER_PAGE], tz)
        else:
            view = "home"
            state = dict(state, view="home", selected_card=None)
            _home(draw, state, config, now)
    elif view == "personal_tracking":
        from .personal_tracking_view import render_personal_tracking
        if not render_personal_tracking(draw, image, state, config, now):
            view = "home"
            state = dict(state, view="home", selected_card=None)
            _home(draw, state, config, now)
    elif view == "trip_summary":
        _trip_summary(draw, state, config, now)
    elif view == "trip_map":
        _trip_map(draw, image, state, config, now)
    elif view == "home":
        _home(draw, state, config, now)
    elif view in {"message", "inspiration", "health", "layover"}:
        from .household_policy import card_visible
        card = _selected_card(state, view)
        if not card_visible(view, card, state.get("household_context"), config, now):
            _empty_card(draw, state, now, view)
        elif view == "message":
            _message(draw, state, config, now, card)
        elif view == "inspiration":
            _inspiration(draw, image, state, config, now, card)
        elif view == "health":
            _health(draw, state, config, now, card)
        else:
            _layover(draw, state, config, now, card)
    else:
        _details(draw, state, config, now, flight, flights, tz)
    if view not in {"weather", "nearby", "flight_status", "operating_map", "trip_weather", "airport_today", "national_radar", "airport_alerts", "dinner_options", "personal_tracking", "camera_highlights"}:
        _footer(draw, state, view, now, tz, personal_item)
    _deck_progress(draw, state, image)
    if not state.get("defer_display_overlays") and not state.get("defer_timer_overlay"):
        image = compose_display_overlays(image, state, now, state.get("timer_strip_progress"))
    if tuple(size) != BASE_SIZE:
        image = image.resize(tuple(size), Image.Resampling.NEAREST)
    return image


def demo_snapshot(now=None):
    """Fictional examples relative to now, never copied from a real calendar."""
    now = _dt(now) or datetime.now(timezone.utc)
    start = now.replace(second=0, microsecond=0) + timedelta(hours=2)
    legs = [
        ("DEMO 104", "ATL", "MEM", start, 80, False),
        ("DEMO 105", "MEM", "ATL", start + timedelta(hours=3), 85, False),
        ("DEMO 208", "ATL", "LAX", start + timedelta(days=1), 285, False),
        ("DEMO 209", "LAX", "ATL", start + timedelta(days=1, hours=7), 255, True),
    ]
    flights = [{"id":f"demo-{i}", "number":number, "origin":origin, "destination":destination,
                "start":departure.isoformat(), "end":(departure + timedelta(minutes=duration)).isoformat(),
                "deadhead":deadhead, "source":"SAMPLE CALENDAR", "report":(departure - timedelta(minutes=55)).isoformat()}
               for i, (number, origin, destination, departure, duration, deadhead) in enumerate(legs)]
    return {"flights":flights, "source":"SAMPLE CALENDAR", "last_sync":now.isoformat(),
            "error":None, "demo":True, "now":now.isoformat(), "view":"details"}
