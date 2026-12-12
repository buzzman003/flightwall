"""Synthetic, carrier-specific markup including the otherwise unsupported large HTML."""
from copy import deepcopy
from datetime import datetime, timezone

import pytest

from flightwall.airline_mail import AirlineMail
from flightwall.allegiant_travel import parse_allegiant
from flightwall.delta_travel import DeltaReview
from flightwall.personal_travel import visible_travel
from test_airline_mail import meta
from test_airline_travel import part
from test_family_airline_import import owner


NOW = datetime(2026, 10, 29, tzinfo=timezone.utc)


def receipt(*, name="Jordan Morgan", change=None):
    fields = ["Your booking is confirmed!", "Guest", "Example Person", "Book Date", "10/29/2026",
              "Your confirmation number is:", "SAMPLE", "Flight Details", "change/cancel",
              "Departing Flight Information", "Date", "Mon, Nov 02, 2026", "Flight #", "312",
              "Departure Airport", "MidAmerica (BLV)", "Map", "Departs", "07:05", "PM",
              "Arrival Airport", "Destin (VPS)", "Map", "Arrives", "08:46", "PM",
              "Passenger Name:", name, "Seat Assignment"]
    body = "<style>" + " " * 150000 + "</style>" + "".join(f"<div>{v}</div>" for v in fields)
    if change:
        body = body.replace(*change)
    return {"mimeType": "multipart/alternative", "parts": [
        part("text/plain", "Read the HTML itinerary"), part("text/html", body)]}


@pytest.mark.parametrize("person", ["lisa", "chris"])
def test_direct_itinerary_through_mail_and_display(tmp_path, person):
    feed, mail, cfg = owner(tmp_path)
    if person == "lisa":
        feed = AirlineMail(tmp_path, lambda: cfg, person=person)
        feed.client = mail
    key = "delta_travel_lisa_names" if person == "lisa" else "delta_travel_owner_names"
    cfg[key] = '["Jordan Morgan"]'
    mail.meta["test1"] = meta("test1", "t.allegiant.com", "Your Allegiant itinerary")
    mail.meta["test1"]["internalDate"] = str(int(NOW.timestamp() * 1000))
    mail.body["test1"] = receipt()
    structure = mail.structure["test1"] = deepcopy(mail.body["test1"])
    for item in structure["parts"]:
        del item["body"]["data"]
    assert feed.sync(NOW)["matched_legs"] == 1
    row, = visible_travel(feed.travel.list_records(), cfg, NOW)
    assert (row["traveler"], row["number"], row["status"]) == (person, "G4312", "confirmed")
    assert row["start"] == "2026-11-03T01:05:00+00:00"
    assert row["end"] == "2026-11-03T02:46:00+00:00"
    private = feed.travel.airline_evidence.read_text()
    assert all(item not in private for item in ("Jordan Morgan", "SAMPLE", "Seat Assignment"))


@pytest.mark.parametrize("change", [
    ("Jordan Morgan", "Jordan M Morgan"), ("SAMPLE", "INVALID"),
    ("(BLV)", "(ZZZ)"), ("(BLV)", "(VPS)"), ("07:05", "07:95"), ("08:46", "06:30"),
    ("Mon,", "Sun,"), ("Flight #", "Number"), ("Your booking is confirmed!", "Your trip"),
    ("Passenger Name:", "Billing name"), ("Flight Details", "Flight Details</div><div>Flight Details"),
    ("change/cancel", "Returning Flight Information"), ("07:05", "17:05")])
def test_ambiguous_flight_or_nonpassenger_rejected(change):
    with pytest.raises(DeltaReview):
        parse_allegiant(receipt(change=change), ["Jordan Morgan"], NOW, b"A"*32, traveler="lisa")


def test_do_not_turn_a_change_notice_back_into_a_booking():
    with pytest.raises(DeltaReview):
        parse_allegiant(receipt(), ["Jordan Morgan"], NOW, b"B"*32, traveler="chris", allow_cancellation=True)
