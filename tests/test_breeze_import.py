"""Synthetic direct bookings only. No real ticket numbers or passenger data."""
import json
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from flightwall.airline_mail import AirlineMail, BREEZE_QUERY, KNOWN_QUERY
from flightwall.backend import Runtime
from flightwall.config import ConfigStore
from flightwall.flight_watches import _airline
from flightwall.onboarding import OnboardingRouter, SetupError
from flightwall.personal_tracking import personal_tracking_targets
from integrations.alexa import lambda_function as alexa
from test_airline_mail import Mailbox, meta
from test_airline_travel import NOW, PASSENGER, part, reservation, script


def build_feed(tmp_path, person="chris", *, standby=True):
    cfg = {"demo": False, "chris_breeze_mail_enabled": True, "lisa_airline_mail_enabled": True,
           "delta_travel_owner_names": json.dumps([PASSENGER]),
           "delta_travel_lisa_names": json.dumps(["Terry Taylor"])}
    feed = AirlineMail(tmp_path, lambda: cfg, person=person)
    mailbox = feed.client = Mailbox()
    query = BREEZE_QUERY if person == "chris" else KNOWN_QUERY
    mailbox.pages = {(query, None): {"messages": [{"id": "ticket"}]}}
    mailbox.meta["ticket"] = meta("ticket", "flybreeze.com", "Nice! Your Breeze booking is confirmed.")
    node = reservation("MX")
    node["underName"] = [{"@type": "Person", "name": PASSENGER if person == "chris" else "Terry Taylor"}]
    flight = node["reservationFor"]
    flight["departureAirport"]["iataCode"] = "PNS"
    flight["arrivalAirport"]["iataCode"] = "FLL"
    flight.update(departureTime="2026-11-05T19:46:00", arrivalTime="2026-11-05T22:31:00")
    body = script(node) + ("<span>Fare: NRSA</span>" if standby else "<p>See our standby policy.</p>")
    parts = [part("text/plain", "x" * 86000), part("text/html", " " * 76500 + body)]
    mailbox.body["ticket"] = {"mimeType": "multipart/alternative", "parts": parts}
    mailbox.structure["ticket"] = {"mimeType": "multipart/alternative", "parts": [
        {"mimeType": p["mimeType"], "body": {"size": p["body"]["size"]}} for p in parts]}
    return cfg, feed, mailbox, node


@pytest.mark.parametrize("person", ["chris", "lisa"])
@pytest.mark.parametrize("standby", [False, True])
def test_large_direct_booking_exact_profile_local_clocks_and_cancellation(tmp_path, person, standby):
    cfg, feed, mail, node = build_feed(tmp_path, person, standby=standby)
    assert feed.sync(NOW)["matched_legs"] == 1
    assert feed.sync(NOW)["matched_legs"] == 1
    assert [c[0] for c in mail.calls].count("body") == 1
    mail.ticket_attachment.assert_not_called()
    rows = feed.travel.list_records()
    assert len(rows) == 1 and rows[0]["traveler"] == person
    target, = personal_tracking_targets(rows, ("chris", "lisa"))
    assert target["start"] == "2026-11-06T01:46:00+00:00"
    assert target["end"] == "2026-11-06T03:31:00+00:00"
    assert target["reservation_status"] == ("listed" if standby else "confirmed")
    assert not any(s in f.read_text() for f in (feed.travel.storage.path, feed.travel.airline_evidence)
                   for s in ("Terry Taylor", PASSENGER, "EXMPL7", "NRSA"))
    cancelled = part("text/html", script(node | {"reservationStatus": "ReservationCancelled"}))
    mail.meta["cancel"] = meta("cancel", "flybreeze.com", "Your flight was cancelled")
    mail.meta["cancel"]["internalDate"] = str(int((NOW + timedelta(minutes=1)).timestamp() * 1000))
    mail.body["cancel"] = cancelled
    mail.structure["cancel"] = {"mimeType": "text/html", "body": {"size": cancelled["body"]["size"]}}
    next(iter(mail.pages.values()))["messages"].insert(0, {"id": "cancel"})
    assert feed.sync(NOW + timedelta(minutes=2))["status"] == "ready"
    assert not personal_tracking_targets(feed.travel.list_records(), ("chris", "lisa"))


@pytest.mark.parametrize("problem", ["disabled", "demo", "issuer", "authentication", "oversize", "name", "carrier"])
def test_breeze_consent_and_failure_boundaries(tmp_path, problem):
    cfg, feed, mail, node = build_feed(tmp_path)
    if problem == "disabled":
        cfg.pop("chris_breeze_mail_enabled")
        cfg["delta_travel_enabled"] = True
    elif problem == "demo":
        cfg["demo"] = True
    elif problem == "issuer":
        mail.meta["ticket"] = meta("ticket", "aa.com")
    elif problem == "authentication":
        mail.meta["ticket"]["payload"]["headers"][-1]["value"] = "mx.google.com; dmarc=fail header.from=flybreeze.com"
    elif problem == "oversize":
        mail.structure["ticket"]["parts"][0]["body"]["size"] = 129000
    elif problem == "name":
        cfg["delta_travel_owner_names"] = json.dumps(["Robin A Jordan"])
    else:
        mail.body["ticket"] = part("text/html", script(reservation("UA")))
    feed.sync(NOW)
    assert not feed.travel.list_records()
    if problem in {"disabled", "demo"}:
        assert not mail.calls
    if problem not in {"name", "carrier"}:
        assert all(c[0] != "body" for c in mail.calls)
    assert all(c[2]["q"] == BREEZE_QUERY for c in mail.calls if c[0] == "list")
    mail.ticket_attachment.assert_not_called()


def test_breeze_setup_and_worker_independent_of_delta_lisa_and_inbox(tmp_path):
    store = ConfigStore(tmp_path)
    router = OnboardingRouter(tmp_path, store.get, {"setup_save": store.update})
    flag = "chris_breeze_mail_enabled"
    assert store.get()[flag] is False and flag not in store.public()
    with pytest.raises(ValueError):
        store.update({flag: True}, remote=True)
    with pytest.raises(ValueError, match="passenger-name"):
        store.update({flag: True})
    body = {"settings": {flag: True, "delta_travel_owner_names": json.dumps([PASSENGER])},
            "consenting_person": "chris", "owner_consent": True}
    with pytest.raises(SetupError):
        router._save_settings(body | {"consenting_person": "lisa"})
    with pytest.raises(SetupError, match="Gmail"):
        router._save_settings(body)
    router._saved_authorization = lambda person, service: (person, service) == ("chris", "gmail")
    router._save_settings(body)
    runtime = Runtime(tmp_path, tmp_path / "install")
    for worker in (runtime.airline_mail, runtime.breeze_mail, runtime.messages, runtime.delta_travel):
        worker.sync = Mock()
    runtime._sync_messages()
    runtime.breeze_mail.sync.assert_called_once()
    for worker in (runtime.airline_mail, runtime.messages, runtime.delta_travel):
        worker.sync.assert_not_called()


def test_breeze_public_watch_aliases_agree_with_alexa_model():
    model = json.loads((Path(alexa.__file__).parent / "interaction-model-en-US.json").read_text(encoding="utf-8"))
    assert any(t["name"]["value"] == "Breeze" for slot in model["interactionModel"]["languageModel"]["types"]
               for t in slot["values"])
    for spoken in ("Breeze", "Breeze Airways", "Breeze Airlines", "M. X."):
        assert _airline(alexa._airline(spoken)) == "MX"
