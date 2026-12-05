from datetime import datetime, timezone
import json
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from flightwall import briefing_public as briefing
from flightwall.home_briefing import visible_sections


NOW = datetime(2026, 11, 29, 18, tzinfo=timezone.utc)
CENTRAL = ZoneInfo("America/Chicago")


def test_municipal_calendar_uses_central_time_and_a_plain_text_location():
    ics = br"""BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20261204T170000
DTEND;TZID=America/New_York:20261204T200000
SUMMARY:Winter Wonderland
LOCATION;ALTREP="https://calendar.example/venue": - &lt;p&gt;Rigdon Center&lt;/p&gt;1958 Lewis Turner Blvd\,
  Fort Walton Beach
BEGIN:VALARM
SUMMARY:Alarm summary
LOCATION:Alarm location
END:VALARM
END:VEVENT
END:VCALENDAR
"""
    events = [row for _, row in briefing._events(ics, "Fort Walton Beach", NOW, CENTRAL)]
    assert events == [
        {"title": "Winter Wonderland", "source": "Fort Walton Beach", "date": "2026-12-04",
         "start": "2026-12-04T17:00:00-06:00", "end": "2026-12-04T20:00:00-06:00",
         "location": "Rigdon Center 1958 Lewis Turner Blvd, Fort Walton Beach"}
    ]


def test_normal_tzid_and_explicit_offsets_follow_the_display_timezone(monkeypatch):
    ics = b"""BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;TZID="America/New_York":20261201T001500
DTEND;TZID="America/New_York":20261201T011500
SUMMARY:Remote event
END:VEVENT
BEGIN:VEVENT
DTSTART:20261201T003000Z
DTEND:20261201T021500+0100
SUMMARY:Event with an explicit offset
END:VEVENT
END:VCALENDAR
"""
    monkeypatch.setattr(briefing, "EVENT_SOURCES", (briefing.EVENT_SOURCES[0],))
    monkeypatch.setattr(briefing, "_request", lambda *_args, **_kwargs: ics)
    found = briefing.fetch_events(NOW, "America/Chicago")
    assert [(row["date"], row["start"], row["end"]) for row in found] == [
        ("2026-11-30", "2026-11-30T18:30:00-06:00", "2026-11-30T19:15:00-06:00"),
        ("2026-11-30", "2026-11-30T23:15:00-06:00", "2026-12-01T00:15:00-06:00"),
    ]


def test_all_day_and_missing_clock_keep_only_verified_details():
    ics = b"""BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261201
DTEND;VALUE=DATE:20261202
SUMMARY:All-day event
LOCATION: <b>  </b>
END:VEVENT
BEGIN:VEVENT
DTSTART;TZID=Custom/Unsupported:20261201T180000
SUMMARY:Unverified time zone
END:VEVENT
BEGIN:VEVENT
DTSTART:20261202T100000
DTEND;TZID=America/Chicago:20261202T235900
SUMMARY:No set end time
END:VEVENT
BEGIN:VEVENT
DTSTART:20261202T150000
DTEND:20261202T140000
SUMMARY:Invalid end time
END:VEVENT
END:VCALENDAR
"""
    rows = [row for _, row in briefing._events(ics, "Destin Parks & Recreation", NOW, CENTRAL)]
    assert rows[0] == {"title": "All-day event", "source": "Destin Parks & Recreation",
                       "date": "2026-12-01", "all_day": True}
    assert rows[1] == {"title": "Unverified time zone", "source": "Destin Parks & Recreation",
                       "date": "2026-12-01"}
    assert [row["start"] for row in rows[2:]] == ["2026-12-02T10:00:00-06:00", "2026-12-02T15:00:00-06:00"]
    assert all("end" not in row and "all_day" not in row for row in rows[2:])


def _base_event(title, date, tags, **changes):
    return {
        "title": title,
        "start_date": date + " 10:00:00",
        "end_date": date + " 11:00:00",
        "timezone": "America/Chicago",
        "status": "publish",
        "hide_from_listings": False,
        "is_virtual": False,
        "all_day": False,
        "categories": [{"slug": tag} for tag in tags],
        "venue": {"venue": "Community &amp; Rec Center", "phone": "fixture phone"},
        "description": "unprocessed fixture details",
    } | changes


def test_public_base_family_events_include_times_and_keep_municipal_slots(monkeypatch):
    now = datetime(2026, 12, 4, 20, tzinfo=timezone.utc)
    cities = b"BEGIN:VCALENDAR\r\n" + b"".join(
        f"BEGIN:VEVENT\r\nDTSTART;VALUE=DATE:2026120{day}\r\nSUMMARY:City event {day}\r\nEND:VEVENT\r\n".encode()
        for day in range(4, 10)
    ) + b"END:VCALENDAR\r\n"
    rows_by_host = {
        "myhurlburt.com": [
            _base_event("Library morning", "2026-12-05", ["hurlburt-field-library"]),
            _base_event("Library evening", "2026-12-06", ["hurlburt-field-library"]),
            _base_event("Tree lighting &amp; winter festival", "2026-12-04", ["1sofss-special-events"],
                        start_date="2026-12-04 16:00:00", end_date="2026-12-04 19:00:00"),
        ],
        "eglin96fss.com": [
            _base_event("Jubilee", "2026-12-05", ["holiday-fun"]),
            _base_event("Kids' craft time", "2026-12-06", ["family"], timezone="UTC+0"),
            _base_event("Repeat class", "2026-12-05", ["library", "ongoing"]),
            _base_event("Closed meeting", "2026-12-04", ["holiday-fun"], status="private"),
            _base_event("Hidden socials", "2026-12-04", ["holiday-fun"], hide_from_listings=True),
            _base_event("Finished festival", "2026-12-04", ["holiday-fun"]),
            _base_event("Cancelled festival", "2026-12-05", ["holiday-fun"], event_status="canceled"),
            _base_event("Other programming", "2026-12-05", ["food"]),
            _base_event("Virtual family meeting", "2026-12-05", ["holiday-fun"], is_virtual=True),
        ],
    }

    def request(url, *, max_bytes):
        parts = urlsplit(url)
        if parts.hostname not in rows_by_host:
            return cities
        query = parse_qs(parts.query)
        assert query["start_date"] == ["2026-12-04"]
        assert query["end_date"] == ["2026-12-11"]
        assert "categories" in query
        assert int(query["per_page"][0]) == briefing.MAX_BASE_CANDIDATES
        assert max_bytes == briefing.MAX_BASE_BYTES
        return json.dumps({"events": rows_by_host[parts.hostname]}).encode()

    monkeypatch.setattr(briefing, "_request", request)
    rows = briefing.fetch_events(now, "America/Chicago")
    assert len(rows) == briefing.MAX_EVENT_ROWS
    base = [row for row in rows if row["source"].endswith(" FSS")]
    assert [row["title"] for row in base] == [
        "Tree lighting & winter festival", "Library morning", "Jubilee", "Kids' craft time",
    ]
    assert base[0] == {
        "title": "Tree lighting & winter festival", "source": "Hurlburt Field FSS",
        "date": "2026-12-04", "start": "2026-12-04T16:00:00-06:00",
        "end": "2026-12-04T19:00:00-06:00", "location": "Community & Rec Center",
    }
    assert base[-1]["start"] == "2026-12-06T10:00:00-06:00"
    cache = {"events": {"rows": rows, "synced": now.isoformat()}}
    projected = visible_sections(cache, now, "America/Chicago")
    assert len(projected["events"]["rows"]) == briefing.MAX_EVENT_ROWS
    lighting_ends = datetime.fromisoformat(base[0]["end"])
    still_visible = visible_sections(cache, lighting_ends, "America/Chicago")["events"]["rows"]
    assert base[0]["title"] not in {row["title"] for row in still_visible}
    assert len(still_visible) == briefing.MAX_EVENT_ROWS - 1


def test_unavailable_base_feed_does_not_hide_the_other_base(monkeypatch):
    now = datetime(2026, 12, 4, 18, tzinfo=timezone.utc)

    def request(url, **_):
        hostname = urlsplit(url).hostname
        if hostname == "eglin96fss.com":
            raise URLError("Fixture feed unavailable")
        if hostname == "myhurlburt.com":
            event = _base_event("All-day holiday social", "2026-12-05", ["1sofss-special-events"], all_day=True)
            return json.dumps({"events": [event, event]}).encode()
        return b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n"

    monkeypatch.setattr(briefing, "_request", request)
    assert briefing.fetch_events(now, "America/Chicago") == [{
        "title": "All-day holiday social", "source": "Hurlburt Field FSS",
        "date": "2026-12-05", "all_day": True, "location": "Community & Rec Center",
    }]
