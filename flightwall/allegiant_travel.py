"""Authenticated Allegiant transactional receipts, using only labeled flight fields."""
from datetime import datetime, timezone
from html.parser import HTMLParser
import re

from .airline_travel import ALLEGIANT_PART, ALLEGIANT_TOTAL, _flight, airline_key
from .delta_travel import DeltaReview, MAX_LEGS, REVIEW, _bodies, owner_names


class _Fields(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = False
        self.values = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self.skip = True

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head"):
            self.skip = False

    def handle_data(self, text):
        value = " ".join(text.split())
        if not self.skip and value:
            self.values.append(value)


def _airport(value):
    match = re.fullmatch(r"(?:[^()]{1,110} )?\(([A-Z]{3})\)", value)
    if not match:
        raise DeltaReview(REVIEW)
    return {"@type": "Airport", "iataCode": match[1]}


def _clock(day, value, period):
    if not re.fullmatch(r"(?:0?[1-9]|1[0-2]):[0-5][0-9]", value) or period not in ("AM", "PM"):
        raise DeltaReview(REVIEW)
    clock = datetime.strptime(value + period, "%I:%M%p").time()
    return datetime.combine(day, clock).isoformat(timespec="minutes")


def _segment(fields, names, received, traveler):
    if (len(fields) < 19 or fields[1:6:2] != ["Date", "Flight #", "Departure Airport"]
            or fields[7:9] != ["Map", "Departs"] or fields[11] != "Arrival Airport"
            or fields[13:15] != ["Map", "Arrives"] or fields[17] != "Passenger Name:"):
        raise DeltaReview(REVIEW)
    passenger = [owner_names([fields[i+1]])[0] for i, k in enumerate(fields) if k == "Passenger Name:"]
    if not 1 <= len(passenger) <= 16 or not names.intersection(passenger):
        raise DeltaReview(REVIEW)
    if not re.fullmatch(r"[A-Z][a-z]{2}, [A-Z][a-z]{2} [0-3]?\d, \d{4}", fields[2], re.ASCII):
        raise DeltaReview(REVIEW)
    day = datetime.strptime(fields[2], "%a, %b %d, %Y").date()
    if day.strftime("%a") != fields[2][:3]:
        raise DeltaReview(REVIEW)
    # Do not infer a missing day change, an assigned seat, or boarding.
    return _flight({"@type": "Flight", "flightNumber": fields[4],
                    "airline": {"@type": "Airline", "iataCode": "G4"},
                    "departureAirport": _airport(fields[6]), "arrivalAirport": _airport(fields[12]),
                    "departureTime": _clock(day, fields[9], fields[10]),
                    "arrivalTime": _clock(day, fields[15], fields[16])}, received) | {"traveler": traveler}


def parse_allegiant(payload, aliases, received, booking_salt, *, traveler, allow_cancellation=False):
    """Do not interpret changes or check-in notices as booking confirmations."""
    if (traveler not in {"chris", "lisa"} or not isinstance(received, datetime) or received.utcoffset() is None
            or not isinstance(booking_salt, bytes) or len(booking_salt) != 32 or allow_cancellation):
        raise DeltaReview(REVIEW)
    bodies = _bodies(payload, part_limit=ALLEGIANT_PART, total_limit=ALLEGIANT_TOTAL)
    fields = _Fields()
    try:
        fields.feed(bodies["text/html"])
        fields.close()
        values = fields.values
        label = "Your confirmation number is:"
        if values.count(label) != 1 or values.count("Flight Details") != 1:
            raise DeltaReview(REVIEW)
        at = values.index(label)
        if ("Your booking is confirmed!" not in values[:at] or values[at+2] != "Flight Details"
                or not re.fullmatch(r"[A-Z0-9]{6}", values[at+1])):
            raise DeltaReview(REVIEW)
        starts = [i for i, value in enumerate(values) if value.endswith(" Flight Information")]
        if (not 1 <= len(starts) <= MAX_LEGS or starts[0] <= at+2 or values[starts[0]] != "Departing Flight Information"
                or any(values[i] != "Returning Flight Information" for i in starts[1:])
                or values.count("Flight #") != len(starts)):
            raise DeltaReview(REVIEW)
        names = set(owner_names(list(aliases)))
        legs = [_segment(values[i:j], names, received.astimezone(timezone.utc), traveler)
                for i, j in zip(starts, starts[1:] + [len(values)])]
        if any(a["end"] >= b["start"] for a, b in zip(legs, legs[1:])):
            raise DeltaReview(REVIEW)
        return {"records": legs, "booking_key": airline_key(booking_salt, "t.allegiant.com", values[at+1])}
    except (ValueError, KeyError, TypeError, IndexError, AssertionError, OverflowError):
        raise DeltaReview(REVIEW) from None
