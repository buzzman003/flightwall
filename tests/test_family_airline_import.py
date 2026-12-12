"""Fictional two-mailbox booking tests. Do not use live reservations here."""
from copy import deepcopy
from datetime import timedelta
import json
from types import SimpleNamespace
import sys
from unittest.mock import Mock

import pytest

from flightwall.airline_mail import AirlineMail, BREEZE_QUERY, CATEGORY_QUERY, KNOWN_QUERY
from flightwall.airline_travel import airline_key, parse_airline
from flightwall.delta_travel import DeltaReview
from flightwall.personal_tracking import personal_tracking_targets
from flightwall.personal_travel import visible_travel
from test_airline_mail import Mailbox, message, meta, pdf_ticket
from test_airline_travel import CWT_INVOICE, NOW, PASSENGER, SALT, cwt, part, reservation, script
from test_myid_travel import NOW as MYID_NOW, receipt


def owner(tmp_path):
    cfg = {"demo": False, "chris_airline_mail_enabled": True, "chris_breeze_mail_enabled": True,
           "delta_travel_owner_names": json.dumps([PASSENGER]),
           "delta_travel_lisa_names": json.dumps(["Taylor Lane"]),
           "lisa_airline_mail_enabled": True, "lisa_ticket_pdfs_enabled": True}
    feed = AirlineMail(tmp_path, lambda: cfg, person="chris")
    feed.client = Mailbox()
    return feed, feed.client, cfg


def test_two_profiles_on_one_locator_isolate_names_and_cancellations(tmp_path):
    first, m1, cfg = owner(tmp_path)
    second = AirlineMail(tmp_path, lambda: cfg, person="lisa")
    m2 = second.client = Mailbox()
    node = reservation("G4")
    node["underName"] = [node["underName"], {"@type": "Person", "name": "Taylor Lane"}]
    for feed, mail in [(first, m1), (second, m2)]:
        message(mail, "test1", node, domain="allegiantair.com")
        mail.pages[CATEGORY_QUERY, None] = mail.pages[KNOWN_QUERY, None]
        assert feed.sync(NOW)["matched_legs"] == 1
        assert sum(action == "body" for action, *_ in mail.calls) == 1
        assert not any(c[2]["q"] == BREEZE_QUERY for c in mail.calls if c[0] == "list")
    rows = first.travel.list_records()
    assert sorted((r["traveler"], r["number"]) for r in rows) == [("chris", "G41234"), ("lisa", "G41234")]
    message(m1, "void", node | {"reservationStatus": "ReservationCancelled"}, 1,
            "Flight cancellation", "allegiantair.com")
    m1.pages[KNOWN_QUERY, None] = {"messages": [{"id": "void"}]}
    assert first.sync(NOW + timedelta(minutes=2))["status"] == "ready"
    rows = second.travel.list_records()
    assert [r["traveler"] for r in visible_travel(rows, cfg, NOW)] == ["lisa"]
    assert [r["traveler"] for r in personal_tracking_targets(rows, ("chris", "lisa"))] == ["lisa"]
    for path in (first.travel.storage.path, first.travel.airline_evidence):
        assert not any(x in path.read_text() for x in (PASSENGER, "Taylor Lane", "EXMPL7", "allegiantair"))


def test_owner_read_scope_downgrade_drops_cursors_and_stops_inflight_read(tmp_path):
    feed, mail, cfg = owner(tmp_path)
    def downgrade(action):
        if action == "structure":
            cfg["chris_airline_mail_enabled"] = False
    mail.after = downgrade
    assert feed.sync(NOW)["status"] == "waiting"
    assert mail.calls[-1][0] == "structure"
    assert not feed.travel.list_records()
    mail.calls.clear()
    feed.sync(NOW)
    assert [c[2]["q"] for c in mail.calls if c[0] == "list"] == [BREEZE_QUERY]


def test_new_cancellation_wins_even_during_historical_backfill(tmp_path):
    feed, mail, _ = owner(tmp_path)
    mail.pages[KNOWN_QUERY, None]["nextPageToken"] = "old"
    assert feed.sync(NOW)["matched_legs"] == 1
    message(mail, "closed", reservation() | {"reservationStatus": "ReservationCancelled"}, 1, "Flight cancelled")
    mail.pages[KNOWN_QUERY, None]["messages"].insert(0, {"id": "closed"})
    mail.pages[KNOWN_QUERY, "old"] = {"messages": [{"id": "test1"}], "nextPageToken": "older"}
    assert feed.sync(NOW + timedelta(minutes=2))["inspected"] == 2
    assert feed.travel.list_records()[0]["status"] == "cancelled"
    assert feed._next[KNOWN_QUERY] == "older"
    assert sum(action == "body" for action, *_ in mail.calls) == 2


def test_approved_dallas_airport_label_uses_central_time_without_guessing_city():
    invoice = CWT_INVOICE.replace("CHARLOTTE, NC", "DALLAS/F.WORTH,TX")
    first, second = cwt(invoice)["records"]
    assert first["destination"] == second["origin"] == "DFW"
    assert first["end"] == "2026-11-06T01:14:00+00:00"
    assert second["start"] == "2026-11-06T02:52:00+00:00"
    with pytest.raises(DeltaReview):
        cwt(invoice.replace("DALLAS/F.WORTH,TX", "DALLAS,TX"))


@pytest.mark.parametrize("kind", ["agency", "delta", "other", "wrong", "failed"])
def test_owner_no_pdf_no_other_person_no_duplicate_delta_listing(tmp_path, kind):
    feed, mail, _ = owner(tmp_path)
    if kind == "agency":
        pdf_ticket(mail)
    elif kind == "delta":
        row = meta("test1", "delta.com", "Non Revenue Listing")
        row["payload"]["headers"][0]["value"] = "no-reply@delta.com"
        mail.meta["test1"] = row
    elif kind == "other":
        message(mail, "test1", reservation() | {"underName": {"@type": "Person", "name": "Taylor Lane"}})
    elif kind == "wrong":
        message(mail, "test1", reservation(), domain="allegiantair.com")
    else:
        mail.meta["test1"]["payload"]["headers"][-1]["value"] = "mx.google.com; dmarc=fail header.from=aa.com"
    assert feed.sync(NOW)["matched_legs"] == 0
    if kind not in {"other", "wrong"}:
        assert all(action in {"list", "meta"} for action, *_ in mail.calls)
    mail.ticket_attachment.assert_not_called()
    assert not feed.travel.list_records()


@pytest.mark.parametrize(("subject", "body", "status"), [
    ("Flight confirmation", "<b>Fare:</b> <i>space available</i>", "listed"),
    ("Your standby listing", "", "listed"),
    ("Jump seat request", "", "jumpseat_requested"),
    ("Trip confirmation", "Jumpseat requested", "jumpseat_requested"),
    ("Flight reservation", "Read our standby policy. Jumpseat policies.", "confirmed"),
])
def test_airline_statuses_do_not_claim_boarding(tmp_path, subject, body, status):
    feed, mail, cfg = owner(tmp_path)
    message(mail, "test1", reservation("UA"), subject=subject, domain="united.com")
    mail.body["test1"] = part("text/html", script(reservation("UA")) + body)
    mail.structure["test1"]["body"]["size"] = mail.body["test1"]["body"]["size"]
    assert feed.sync(NOW)["status"] == "ready"
    row, = visible_travel(feed.travel.list_records(), cfg, NOW)
    assert (row["traveler"], row["status"]) == ("chris", status)
    assert bool(personal_tracking_targets([row], ("chris",))) == (status != "jumpseat_requested")


def test_structured_itinerary_array_provider_and_integer_number(tmp_path):
    feed, mail, cfg = owner(tmp_path)
    cfg["chris_breeze_mail_enabled"] = False
    node = reservation("9X")
    leg = node["reservationFor"]
    leg.update(provider=leg.pop("airline"), flightNumber=42)
    leg2 = reservation("UA")["reservationFor"]
    leg2.update(departureAirport={"@type": "Airport", "iataCode": "STL"},
                arrivalAirport={"@type": "Airport", "iataCode": "ORD"},
                departureTime="2026-11-07T12:00", arrivalTime="2026-11-07T13:00")
    node["reservationFor"] = [leg, leg2]
    message(mail, "test1", node, domain="regional.example")
    mail.pages[CATEGORY_QUERY, None] = mail.pages[KNOWN_QUERY, None]
    assert feed.sync(NOW)["matched_legs"] == 2
    assert {r["number"] for r in feed.travel.list_records()} == {"9X42", "UA1234"}
    leg["airline"] = leg2["airline"]
    with pytest.raises(DeltaReview):
        parse_airline(part("text/html", script(node)), [PASSENGER], NOW, SALT, traveler="chris")


def mixed_ticket(mail, text, ident="test1", event="Confirmation", received=NOW):
    row = mail.meta[ident] = meta(ident, "myidtravel.com", "myIDTravel Leisure Booking/Listing " + event)
    row["internalDate"] = str(int(received.timestamp() * 1000))
    payload = {"mimeType": "multipart/mixed", "parts": [
        {"mimeType": "text/calendar", "filename": "event.ics", "body": {"attachmentId": "cal", "size": 400}},
        text,
        {"mimeType": "image/png", "filename": "photo.png", "body": {"attachmentId": "img", "size": 600000}},
        {"mimeType": "text/html", "filename": "ticket.html", "body": {"attachmentId": "att", "size": 7000}}]}
    structure = mail.structure[ident] = deepcopy(payload)
    del structure["parts"][1]["body"]["data"]
    mail.body[ident] = payload
    return structure, payload


@pytest.mark.parametrize("person", ["chris", "lisa"])
def test_staff_listing_and_cancellation_through_both_mailboxes(tmp_path, person):
    feed, mail, cfg = owner(tmp_path)
    if person == "lisa":
        feed = AirlineMail(tmp_path, lambda: cfg, person="lisa")
        feed.client = mail
    cfg["delta_travel_owner_names" if person == "chris" else "delta_travel_lisa_names"] = '["Jordan Morgan"]'
    mixed_ticket(mail, receipt(), received=MYID_NOW)
    assert feed.sync(MYID_NOW)["matched_legs"] == 1
    row, = visible_travel(feed.travel.list_records(), cfg, MYID_NOW)
    assert (row["traveler"], row["number"], row["status"]) == (person, "G4123", "listed")
    later = MYID_NOW + timedelta(minutes=15)
    mixed_ticket(mail, receipt("CANCELLED"), "void", "Cancellation", later)
    mail.pages[KNOWN_QUERY, None]["messages"].insert(0, {"id": "void"})
    assert feed.sync(later)["status"] == "ready"
    assert feed.travel.list_records()[0]["status"] == "cancelled"
    assert not visible_travel(feed.travel.list_records(), cfg, later)
    mail.ticket_attachment.assert_not_called()


@pytest.mark.parametrize("issue", [None, "attachment-inline", "second-html", "attachment-data", "payload-size"])
def test_myid_only_reads_the_verified_inline_html(tmp_path, monkeypatch, issue):
    feed, mail, _ = owner(tmp_path)
    assert "from:myidtravel.com" in KNOWN_QUERY
    text = part("text/html", "<p>Synthetic booking receipt</p>")
    structure, payload = mixed_ticket(mail, text)
    if issue == "attachment-inline":
        del structure["parts"][0]["body"]["attachmentId"]
    elif issue == "second-html":
        structure["parts"].append(structure["parts"][1])
    elif issue == "attachment-data":
        payload["parts"][3]["body"]["data"] = "eA=="
    elif issue == "payload-size":
        payload["parts"][1]["body"]["size"] += 1
    ticket = parse_airline(part("text/html", script(reservation("G4"))), [PASSENGER], NOW, SALT,
                           issuer="myidtravel.com", traveler="chris")
    assert ticket["booking_key"] == airline_key(SALT, "myidtravel.com", "EXMPL7")
    parser = Mock(return_value=ticket)
    monkeypatch.setitem(sys.modules, "flightwall.myid_travel", SimpleNamespace(parse_myid=parser))
    assert feed.sync(NOW)["matched_legs"] == int(issue is None)
    mail.ticket_attachment.assert_not_called()
    if issue is None:
        assert parser.call_args.args[0] == text
        assert parser.call_args.kwargs == {"traveler": "chris", "allow_cancellation": False}
    else:
        parser.assert_not_called()
        if issue in {"attachment-inline", "second-html"}:
            assert all(c[0] != "body" for c in mail.calls)


@pytest.mark.parametrize("person", ["chris", "lisa"])
@pytest.mark.parametrize("cancel", [False, True])
def test_direct_allegiant_large_template_and_passenger_scope(tmp_path, monkeypatch, person, cancel):
    feed, mail, cfg = owner(tmp_path)
    if person == "lisa":
        feed = AirlineMail(tmp_path, lambda: cfg, person="lisa")
        feed.client = mail
    assert "from:t.allegiant.com" in KNOWN_QUERY
    subject = "Your itinerary" + (" cancellation" if cancel else "")
    mail.meta["test1"] = meta("test1", "t.allegiant.com", subject)
    parts = [part("text/plain", "x" * (32 * 1024)), part("text/html", "x" * (192 * 1024))]
    payload = mail.body["test1"] = {"mimeType": "multipart/alternative", "parts": parts}
    structure = mail.structure["test1"] = deepcopy(payload)
    for item in structure["parts"]:
        del item["body"]["data"]
    parser = Mock(side_effect=DeltaReview())
    monkeypatch.setitem(sys.modules, "flightwall.allegiant_travel", SimpleNamespace(parse_allegiant=parser))
    assert feed.sync(NOW)["status"] == "review_needed"
    assert parser.call_count == 1
    assert parser.call_args.args[0] == payload
    assert tuple(parser.call_args.args[1]) == ((PASSENGER.upper(),) if person == "chris" else ("TAYLOR LANE",))
    assert parser.call_args.kwargs == {"traveler": person, "allow_cancellation": cancel}
    mail.ticket_attachment.assert_not_called()


@pytest.mark.parametrize("domain,plain,html,broad", [
    ("t.allegiant.com", 38, 192 * 1024 + 1, True),
    ("t.allegiant.com", 32 * 1024 + 1, 192 * 1024, True),
    ("t.allegiant.com", 38, 170000, False),
    ("allegiant.com", 38, 170000, True),
    ("t.allegiant.com.example", 38, 170000, True),
    ("news.t.allegiant.com", 38, 170000, True),
    ("allegiantair.com", 38, 170000, True),
    ("flybreeze.com", 38, 170000, True),
    ("myidtravel.com", 38, 170000, True),
])
def test_allegiant_larger_parts_are_bounded_before_body_request(tmp_path, domain, plain, html, broad):
    feed, mail, cfg = owner(tmp_path)
    cfg["chris_airline_mail_enabled"] = broad
    mail.pages[BREEZE_QUERY, None] = mail.pages[KNOWN_QUERY, None]
    mail.meta["test1"] = meta("test1", domain, "Your itinerary")
    mail.structure["test1"] = {"mimeType": "multipart/alternative", "parts": [
        {"mimeType": "text/plain", "body": {"size": plain}},
        {"mimeType": "text/html", "body": {"size": html}}]}
    assert feed.sync(NOW)["matched_legs"] == 0
    assert all(c[0] != "body" for c in mail.calls)
    mail.ticket_attachment.assert_not_called()
