"""Read the labeled myIDTravel booking tables from an authenticated receipt.

Only the flight table carries travel status. The terms below it frequently
discuss cancellation, rebooking and standby even for an active booking.
"""
from datetime import datetime, timedelta, timezone
import re

from .airline_travel import _flight, airline_key
from .delta_travel import DeltaReview, MAX_LEGS, REVIEW, _MONTHS, _Tables, _bodies, owner_names


_HEAD = ("Flightno", "Date", "From", "Dept*", "To", "Arrv*", "Travel Status", "Status", "Class")
_NUMBER = re.compile(r"([A-Z0-9]{2})\s*([0-9]{1,4})", re.ASCII)
_DATE = re.compile(r"(\d{1,2}) ([A-Za-z]{3}) (\d{4})", re.ASCII)
_CLOCK = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d", re.ASCII)


def _traveler(value):
    # Strip a courtesy title only. A middle initial must itself be approved.
    value = re.sub(r"^(?:MR|MRS|MISS|MS|DR)\.?\s+", "", value.upper())
    return owner_names([value])[0]


def _single(rows, label):
    matches = [row for row in rows if row[0] == label]
    if len(matches) != 1 or len(matches[0]) != 2:
        raise DeltaReview(REVIEW)
    return matches[0][1]


def _leg(row, carrier, received, traveler, allow_cancellation):
    if len(row) != len(_HEAD):
        raise DeltaReview(REVIEW)
    flight, date, origin, start, destination, end, fare, state, _ = row
    number = _NUMBER.fullmatch(flight)
    match = _DATE.fullmatch(date)
    arrival = re.fullmatch(r"(\d\d:\d\d)(?:\s*(\+1))?", end, re.ASCII)
    if (not number or number[1] != carrier or not match or match[2].upper() not in _MONTHS
            or not _CLOCK.fullmatch(start) or not arrival or not _CLOCK.fullmatch(arrival[1])):
        raise DeltaReview(REVIEW)
    day = datetime(int(match[3]), _MONTHS[match[2].upper()], int(match[1])).date()
    arrival_day = day + timedelta(days=1 if arrival[2] else 0)
    state = state.upper()
    if allow_cancellation and state in {"CANCELED", "CANCELLED"}:
        status = "cancelled"
    elif state in {"LISTED", "STANDBY", "CONFIRMED", "REQUESTED"}:
        if re.search(r"\bjump[- ]?seat\b", fare, re.I) and state != "CONFIRMED":
            status = "jumpseat_requested"
        elif state == "REQUESTED":
            raise DeltaReview(REVIEW)
        elif state != "CONFIRMED" or re.search(r"\b(?:stand[- ]?by|listing|space[- ]available|NRSA)\b", fare, re.I):
            status = "listed"
        else:
            status = "confirmed"
    else:
        raise DeltaReview(REVIEW)
    # Reuse station-local DST, receipt age and absolute-duration validation.
    leg = _flight({"@type": "Flight", "airline": {"@type": "Airline", "iataCode": carrier},
                   "flightNumber": number[2],
                   "departureAirport": {"@type": "Airport", "iataCode": origin},
                   "arrivalAirport": {"@type": "Airport", "iataCode": destination},
                   "departureTime": f"{day}T{start}", "arrivalTime": f"{arrival_day}T{arrival[1]}"},
                  received)
    return leg | {"status": status, "traveler": traveler}


def parse_myid(payload, aliases, received, booking_salt, *, traveler, allow_cancellation=False):
    """Require one itinerary and exact passenger evidence. Never open attachments."""
    if (traveler not in ("chris", "lisa") or not isinstance(received, datetime)
            or received.utcoffset() is None or not isinstance(booking_salt, bytes) or len(booking_salt) != 32):
        raise DeltaReview(REVIEW)
    bodies = _bodies(payload)
    if set(bodies) != {"text/html"}:
        raise DeltaReview(REVIEW)
    parser = _Tables()
    try:
        parser.feed(bodies["text/html"])
        parser.close()
        if parser.stack:
            raise DeltaReview(REVIEW)
        rows = [row for table in parser.tables for row in table]
        passenger = _traveler(_single(rows, "Name(s):"))
        if passenger not in owner_names(list(aliases)):
            raise DeltaReview(REVIEW)
        if any(len(row) != 2 or _traveler(row[1]) != passenger
               for row in rows if row[0] in ("Traveller:", "Traveler:")):
            raise DeltaReview(REVIEW)
        locator = _single(rows, "Booking Reference:").upper()
        carrier = re.fullmatch(r"(?:[^()]{1,80} \(([A-Z0-9]{2})\)|([A-Z0-9]{2}))",
                               _single(rows, "Ticketing Airline:"))
        tables = [t for t in parser.tables if t and tuple(t[0]) == _HEAD]
        if (not carrier or not re.fullmatch(r"[A-Z0-9]{5,8}", locator)
                or len(tables) != 1 or not 1 <= len(tables[0])-1 <= MAX_LEGS
                or sum(row[0] == "Flightno" for row in rows) != 1):
            raise DeltaReview(REVIEW)
        code = carrier[1] or carrier[2]
        records = [_leg(row, code, received.astimezone(timezone.utc), traveler, allow_cancellation)
                   for row in tables[0][1:]]
        if len({(r["number"], r["start"], r["origin"], r["destination"]) for r in records}) != len(records):
            raise DeltaReview(REVIEW)
        return {"booking_key": airline_key(booking_salt, "myidtravel.com", locator),
                "records": sorted(records, key=lambda r: (r["start"], r["number"]))}
    except (ValueError, TypeError, OverflowError, IndexError, AssertionError):
        raise DeltaReview(REVIEW) from None
