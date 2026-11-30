from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from flightwall import briefing_public as briefing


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
