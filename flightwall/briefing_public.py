"""Public headlines and local civil dates from the publishers' feeds."""
from datetime import datetime, time, timedelta, timezone
from html import unescape
from http.client import HTTPException
import json
import re
from urllib.parse import urlencode
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .content import _date, _external_text, _request


NEWS_SOURCES = (
    ("NPR", "https://feeds.npr.org/1001/rss.xml"),
    ("BBC News", "https://feeds.bbci.co.uk/news/rss.xml"),
)
EVENT_SOURCES = (
    ("Destin Parks & Recreation",
     "https://www.cityofdestin.com/common/modules/iCalendar/iCalendar.aspx?catID=26&feed=calendar"),
    ("Fort Walton Beach",
     "https://www.fwb.org/common/modules/iCalendar/iCalendar.aspx?catID=24&feed=calendar"),
)
BASE_EVENT_SOURCES = (
    ("Hurlburt Field FSS", "https://myhurlburt.com/wp-json/tribe/events/v1/events",
     ("1sofss-special-events", "community-center", "hurlburt-field-library", "youth-programs")),
    ("Eglin AFB FSS", "https://eglin96fss.com/wp-json/tribe/events/v1/events",
     ("family", "holiday-fun", "library", "youth")),
)
REGIONAL_ZONE = ZoneInfo("America/Chicago")
MAX_BYTES = 256_000
MAX_ROWS = 6
MAX_BASE_BYTES = 512_000
MAX_BASE_CANDIDATES = 20
MAX_BASE_EVENTS = 2
MAX_EVENT_ROWS = MAX_ROWS + len(BASE_EVENT_SOURCES) * MAX_BASE_EVENTS
MAX_HEADLINE_CANDIDATES = 100
HEADLINE_MAX_AGE = timedelta(hours=24)
EVENT_HORIZON = timedelta(days=7)
_VEVENT = re.compile(r"^BEGIN:VEVENT\r?\n(.*?)^END:VEVENT\r?$", re.M | re.S)
_ICAL_DATE = re.compile(r"\d{8}")
_ICAL_TIME = re.compile(r"(\d{8}T\d{6})(Z|[+-]\d{2}:?\d{2})?")
_ICAL_LINE = re.compile(r'((?:[^":]|"[^"]*")+):(.*)')
EVENT_LOCATION_LIMIT = 144


def _headlines(raw, source, now, zone):
    feed = raw.decode("utf-8-sig")
    if "<!DOCTYPE" in feed.upper() or "<!ENTITY" in feed.upper():
        raise ValueError("Unsupported RSS declaration")
    root = ET.fromstring(feed)
    for item in root.findall("./channel/item")[:50]:
        published = _date(item.findtext("pubDate"))
        if not published:
            continue
        stamp = datetime.fromisoformat(published)
        if not now - HEADLINE_MAX_AGE <= stamp <= now:
            continue
        try:
            title = _external_text(item.findtext("title"))
        except ValueError:
            continue
        yield stamp, {"title": title, "source": source, "date": stamp.astimezone(zone).date().isoformat(),
                      "published_at": stamp.isoformat()}


def _event_when(prop, value, source, zone):
    if _ICAL_DATE.fullmatch(value):
        return datetime.strptime(value, "%Y%m%d").date(), None, True
    match = _ICAL_TIME.fullmatch(value)
    if not match:
        raise ValueError("Invalid calendar time")
    wall, offset = match.groups()
    if offset:
        stamp = datetime.strptime(wall + offset, "%Y%m%dT%H%M%S%z")
    else:
        stamp = datetime.strptime(wall, "%Y%m%dT%H%M%S")
        tzid = next((part[5:].strip('"') for part in prop.split(";")[1:]
                     if part[:5].upper() == "TZID="), "")
        # The Fort Walton Beach publisher confirmed its civil clocks, even
        # though its export assigns them the Eastern zone.
        if source == "Fort Walton Beach" and tzid == "America/New_York":
            tzid = REGIONAL_ZONE.key
        try:
            event_zone = ZoneInfo(tzid) if tzid else REGIONAL_ZONE
        except (OSError, ValueError, ZoneInfoNotFoundError):
            return stamp.date(), None, False
        stamp = stamp.replace(tzinfo=event_zone)
    stamp = stamp.astimezone(timezone.utc).astimezone(zone)
    return stamp.date(), stamp, False


def _ical_text(text):
    return re.sub(r'\\([nN,;\\"])', lambda match: " " if match[1].lower() == "n" else match[1], text)


def _event_location(value):
    # CivicEngage may put multiline, escaped HTML into LOCATION.
    return _external_text(unescape(_ical_text(value[:20000])), EVENT_LOCATION_LIMIT).lstrip(" -").strip()


def _event_end(prop, value, source, zone):
    # CivicEngage's "No set end time" is exported as a local 11:59 p.m.
    if source in {"Destin Parks & Recreation", "Fort Walton Beach"} and value.endswith("T235900"):
        return None
    try:
        return _event_when(prop, value, source, zone)[1]
    except (OverflowError, ValueError):
        return None


def _events(raw, source, now, zone):
    start = now.astimezone(zone).date()
    unfolded = re.sub(r"\r?\n[ \t]", "", raw.decode("utf-8-sig"))
    for entry in _VEVENT.finditer(unfolded):
        values = {}
        depth = 0
        for line in entry[1].splitlines():
            match = _ICAL_LINE.fullmatch(line)
            if not match:
                continue
            prop, value = match.groups()
            key = prop.split(";", 1)[0].upper()
            if key == "BEGIN":
                depth += 1
            elif key == "END":
                depth = max(0, depth - 1)
            elif depth == 0 and key in {"SUMMARY", "DTSTART", "DTEND", "LOCATION", "STATUS"}:
                values[key] = prop, value
        if values.get("STATUS", ("", ""))[1].strip().upper() in {"CANCELLED", "CANCELED"}:
            continue
        try:
            day, begins, all_day = _event_when(*values["DTSTART"], source, zone)
            title = _external_text(_ical_text(values["SUMMARY"][1]))
        except (KeyError, OverflowError, ValueError):
            continue
        if start <= day <= start + EVENT_HORIZON:
            row = {"title": title, "source": source, "date": day.isoformat()}
            if all_day:
                row["all_day"] = True
            if begins is not None:
                row["start"] = begins.isoformat()
                if "DTEND" in values:
                    ends = _event_end(*values["DTEND"], source, zone)
                    if ends is not None and ends.astimezone(timezone.utc) > begins.astimezone(timezone.utc):
                        row["end"] = ends.isoformat()
            if "LOCATION" in values:
                try:
                    location = _event_location(values["LOCATION"][1])
                except ValueError:
                    location = ""
                if location:
                    row["location"] = location
            yield (day, begins.time() if begins is not None else time.min), row


def _fetch(sources, parse, now, timezone_name, *, newest_first=False, max_rows=MAX_ROWS):
    zone = ZoneInfo(timezone_name)
    results = []
    for source, url in sources:
        try:
            results.extend(parse(_request(url, max_bytes=MAX_BYTES), source, now, zone))
        except (OSError, HTTPException, ValueError, ET.ParseError):
            continue
    rows, seen = [], set()
    for _, row in sorted(results, key=lambda entry: entry[0], reverse=newest_first):
        title = row["title"].casefold()
        key = title if newest_first else (row["date"], title)
        if key not in seen:
            rows.append(row)
            seen.add(key)
        if len(rows) >= max_rows:
            break
    return rows


def _base_time(value):
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=REGIONAL_ZONE)


def _base_events(raw, source, allowed, now, zone):
    calendar = json.loads(raw)
    entries = calendar.get("events") if isinstance(calendar, dict) else None
    if not isinstance(entries, list):
        return
    today = now.astimezone(zone).date()
    for event in entries[:MAX_BASE_CANDIDATES]:
        if (not isinstance(event, dict) or event.get("status") != "publish"
                or event.get("hide_from_listings") is not False or event.get("is_virtual") is True
                or str(event.get("event_status", "")).casefold() in {"cancelled", "canceled", "postponed"}):
            continue
        categories = event.get("categories")
        if not isinstance(categories, list):
            continue
        tags = {category["slug"] for category in categories if isinstance(category, dict)
                and isinstance(category.get("slug"), str)}
        special = bool(tags & {"1sofss-special-events", "holiday-fun"})
        if not tags.intersection(allowed) or ("ongoing" in tags and not special):
            continue
        event_zone = event.get("timezone")
        # Eglin sometimes tags local wall clocks as UTC+0. Its public event
        # pages display the original local clocks, not the converted values.
        if event_zone != REGIONAL_ZONE.key and (source, event_zone) != ("Eglin AFB FSS", "UTC+0"):
            continue
        try:
            start = _base_time(event.get("start_date"))
            local_start = start.astimezone(zone)
            title = _external_text(event.get("title"))
        except (TypeError, ValueError, OverflowError):
            continue
        all_day = event.get("all_day") is True
        day = start.date() if all_day else local_start.date()
        if not today <= day <= today + EVENT_HORIZON:
            continue
        row = {"title": title, "source": source, "date": day.isoformat()}
        if all_day:
            row["all_day"] = True
        else:
            row["start"] = local_start.isoformat()
            try:
                end = _base_time(event.get("end_date")).astimezone(timezone.utc)
                local_end = end.astimezone(zone)
            except (TypeError, ValueError, OverflowError):
                end = None
            if end is not None and end > start.astimezone(timezone.utc):
                if end <= now:
                    continue
                row["end"] = local_end.isoformat()
        venue = event.get("venue")
        if isinstance(venue, dict):
            try:
                row["location"] = _external_text(venue.get("venue"), EVENT_LOCATION_LIMIT)
            except ValueError:
                pass
        yield not special, row


def _event_order(row):
    return row["date"], row.get("start", "")


def _fetch_base_events(now, zone):
    today = now.astimezone(REGIONAL_ZONE).date()
    for source, endpoint, categories in BASE_EVENT_SOURCES:
        params = urlencode({"start_date": today.isoformat(), "end_date": (today + EVENT_HORIZON).isoformat(),
                            "per_page": MAX_BASE_CANDIDATES, "categories": ",".join(categories)})
        try:
            raw = _request(endpoint + "?" + params, max_bytes=MAX_BASE_BYTES)
            candidates = sorted(_base_events(raw, source, categories, now, zone),
                                key=lambda item: (item[0], _event_order(item[1])))
        except (OSError, HTTPException, ValueError, RecursionError):
            continue
        seen = set()
        for _, row in candidates:
            key = _event_order(row), row["title"].casefold()
            if key not in seen:
                yield row
                seen.add(key)
            if len(seen) == MAX_BASE_EVENTS:
                break


def fetch_headline_candidates(now, timezone_name):
    """Return a bounded pool of recent, dated stories ordered by publication time."""
    return _fetch(NEWS_SOURCES, _headlines, now, timezone_name, newest_first=True,
                  max_rows=MAX_HEADLINE_CANDIDATES)


def select_headlines(rows, previous=(), *, new_edition=True, recently_shown=()):
    """Keep a stable edition and prefer unseen stories when the next edition starts."""
    candidates = {}
    for row in rows:
        candidates.setdefault(row["title"].casefold(), row)
    prior = dict.fromkeys(row["title"].casefold() for row in previous)
    if new_edition:
        seen = prior.keys() | set(recently_shown)
        order = sorted(candidates, key=seen.__contains__)
    else:
        order = dict.fromkeys([title for title in prior if title in candidates] + list(candidates))
    ranked = [candidates[title] for title in order]
    selected = ranked[:MAX_ROWS]
    if new_edition and len({row["source"] for row in selected}) == 1:
        last = selected[-1]
        # Use both publishers when doing so still favors a fresh edition.
        other = next((row for row in ranked[MAX_ROWS:] if row["source"] != last["source"]
                      and (last["title"].casefold() in seen or row["title"].casefold() not in seen)), None)
        if other:
            selected[-1] = other
    return selected


def fetch_headlines(now, timezone_name):
    """Return up to six recent headlines with publication times and source attribution."""
    return select_headlines(fetch_headline_candidates(now, timezone_name))


def fetch_events(now, timezone_name):
    """Merge public city and base events from the coming week."""
    municipal = _fetch(EVENT_SOURCES, _events, now, timezone_name)
    return sorted([*municipal, *_fetch_base_events(now, ZoneInfo(timezone_name))], key=_event_order)
