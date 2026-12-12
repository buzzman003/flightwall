"""Fictional staff-travel receipts. Do not use private ticket identifiers."""
from datetime import datetime, timezone
import base64
import json

import pytest

from flightwall.delta_travel import DeltaReview
from flightwall.myid_travel import parse_myid
from flightwall.personal_travel import PersonalTravel, visible_travel


NOW = datetime(2026, 12, 15, 10, tzinfo=timezone.utc)


def receipt(state="LISTED", *, change=None):
    def table(*rows):
        return "<table>" + "".join("<tr>" + "".join(f"<td>{v}</td>" for v in row)
                                    + "</tr>" for row in rows) + "</table>"
    body = (table(["Name(s):", "MR Jordan Morgan"])
            + table(["Booking Reference:", "SAMPL1"], ["Ticketing Airline:", "Allegiant Air (G4)"])
            + table(["Flightno", "Date", "From", "Dept*", "To", "Arrv*", "Travel Status", "Status", "Class"],
                    ["G4123", "18 Dec 2026", "ATL", "10:05", "VPS", "10:25",
                     "Pilot Commuting Listing", state, "Economy"])
            + table(["Traveller:", "MR Jordan Morgan"])
            + "<p>Changes / cancellations / standby policies</p>")
    if change:
        body = body.replace(*change)
    raw = body.encode()
    return {"mimeType": "text/html", "body": {"size": len(raw), "data": base64.urlsafe_b64encode(raw).decode()}}


def parse(part, *, traveler="chris", cancel=False):
    return parse_myid(part, ("JORDAN MORGAN",), NOW, b"A"*32, traveler=traveler, allow_cancellation=cancel)


@pytest.mark.parametrize("person", ["lisa", "chris"])
def test_local_clocks_and_listing_privacy(tmp_path, person):
    ticket = parse(receipt(), traveler=person)
    row, = ticket["records"]
    assert (row["traveler"], row["number"], row["status"]) == (person, "G4123", "listed")
    assert (row["start"], row["end"]) == ("2026-12-18T15:05:00+00:00", "2026-12-18T16:25:00+00:00")
    assert not any(field in json.dumps(ticket) for field in ["SAMPL1", "Jordan", "Commuting", "Economy"])
    travel = PersonalTravel(tmp_path, lambda: {"demo": False})
    travel.import_airline_receipt(ticket["booking_key"], [row], NOW)
    assert visible_travel(travel.list_records(), {"demo": False}, NOW) == [row]
    cancelled = parse(receipt("CANCELLED", change=("Allegiant Air (G4)", "G4")), traveler=person, cancel=True)
    assert cancelled["booking_key"] == ticket["booking_key"]
    assert cancelled["records"][0]["status"] == "cancelled"


@pytest.mark.parametrize("state,fare,expected", [
    ("CONFIRMED", "Positive Space", "confirmed"),
    ("CONFIRMED", "Non-rev listing", "listed"),
    ("REQUESTED", "Jump seat", "jumpseat_requested"),
    ("STANDBY", "Travel", "listed"),
])
def test_travel_status(state, fare, expected):
    assert parse(receipt(state, change=("Pilot Commuting Listing", fare)))["records"][0]["status"] == expected


@pytest.mark.parametrize("change", [("MR Jordan Morgan", "MR Jordan L Morgan"), ("G4123", "MX123"),
                                    ("10:25", "08:45"), ("18 Dec", "32 Dec"), ("VPS", "ZZZ"),
                                    ("LISTED", "OPEN"), ("LISTED", "CANCELED"), ("Flightno", "Flight"),
                                    ("SAMPL1", "BAD"), ("Traveller:", "Name(s):"),
                                    ("<td>Traveller:</td><td>MR Jordan Morgan", "<td>Traveller:</td><td>MR Terry Tate")])
def test_ambiguous_or_unverified_fields_require_review(change):
    with pytest.raises(DeltaReview):
        parse(receipt(change=change))


def test_only_explicit_next_day_is_accepted():
    row, = parse(receipt(change=("10:25", "03:10 +1")))["records"]
    assert row["end"] == "2026-12-19T09:10:00+00:00"
