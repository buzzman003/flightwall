"""The carrier-wide feed is a distinct, read-only and profile-specific opt-in."""
import json
from functools import partial
from unittest.mock import Mock

import pytest

from flightwall.backend import Runtime
from flightwall.config import ConfigStore
from flightwall.onboarding import OnboardingRouter, SetupError


FLAG = "chris_airline_mail_enabled"
CHRIS = {"consenting_person": "chris", "owner_consent": True}
NAMES = {"delta_travel_owner_names": '["Morgan Example"]'}


def test_carrier_wide_opt_in_is_private_and_needs_the_correct_gmail(tmp_path):
    store = ConfigStore(tmp_path)
    router = OnboardingRouter(tmp_path, store.get, {"setup_save": store.update})
    assert store.get()[FLAG] is False
    assert FLAG not in store.public()
    with pytest.raises(ValueError, match="local CLI"):
        store.update({FLAG: True, **NAMES}, remote=True)
    with pytest.raises(ValueError, match="passenger-name"):
        store.update({FLAG: True})
    body = {"settings": {FLAG: True, **NAMES}}
    with pytest.raises(SetupError, match="Chris"):
        router._save_settings(body)
    with pytest.raises(SetupError, match="Chris"):
        router._save_settings(body | CHRIS | {"consenting_person": "lisa"})
    router._saved_authorization = lambda person, service: (person, service) == ("lisa", "gmail")
    with pytest.raises(SetupError, match="Chris's read-only Gmail"):
        router._save_settings(body | CHRIS)
    assert store.get()[FLAG] is False
    router._saved_authorization = lambda person, service: (person, service) == ("chris", "gmail")
    router._save_settings(body | CHRIS)
    record, = json.loads((tmp_path / "setup-consents.json").read_text())
    assert (record["person"], record["scope"]) == ("chris", "airline-travel")
    saved = ConfigStore(tmp_path).get()
    assert saved[FLAG] and not any(saved[k] for k in (
        "delta_travel_enabled", "chris_breeze_mail_enabled", "lisa_airline_mail_enabled",
        "lisa_ticket_pdfs_enabled", "messages_enabled", "chris_gmail_enabled", "lisa_gmail_enabled",
        "lisa_flight_tracking_enabled", "flightaware_enabled"))
    router._save_settings({"settings": {FLAG: False}})
    assert not store.get()[FLAG]


def test_chris_can_save_with_multiple_existing_lisa_names_but_not_edit_them(tmp_path):
    store = ConfigStore(tmp_path)
    names = '["TAYLOR M EXAMPLE","TAYLOR EXAMPLE"]'
    store.update({"lisa_airline_mail_enabled": True, "delta_travel_lisa_names": names})
    before = store.get()["delta_travel_lisa_names"]
    assert before != names  # Browser JSON.stringify omits spaces.
    router = OnboardingRouter(tmp_path, store.get, {"setup_save": store.update})
    router._saved_authorization = lambda person, service: (person, service) == ("chris", "gmail")
    settings = {FLAG: True, **NAMES, "delta_travel_lisa_names": names}
    router._save_settings({"settings": settings, **CHRIS})
    with pytest.raises(SetupError, match="Lisa"):
        router._save_settings({"settings": settings | {"delta_travel_lisa_names": '["Other Person"]'}, **CHRIS})
    assert store.get()["delta_travel_lisa_names"] == before
    assert store.get()[FLAG] and store.get()["lisa_airline_mail_enabled"]


@pytest.mark.parametrize("previous", [False, True])
def test_one_chris_worker_for_both_scopes_without_enabling_inbox(tmp_path, previous):
    runtime = Runtime(tmp_path, tmp_path / "install")
    runtime.config.update({"chris_breeze_mail_enabled": previous, **NAMES})
    assert runtime.config.get()[FLAG] is False
    runtime.setup_save({FLAG: True})
    assert runtime._mail_refresh.is_set()
    for worker in (runtime.airline_mail, runtime.breeze_mail, runtime.messages,
                   runtime.delta_travel, runtime.delta_travel_lisa):
        worker.sync = Mock()
    runtime._sync_messages()
    runtime.breeze_mail.sync.assert_called_once_with()
    for worker in (runtime.airline_mail, runtime.messages, runtime.delta_travel, runtime.delta_travel_lisa):
        worker.sync.assert_not_called()
    runtime.setup_save({FLAG: False})
    runtime._sync_messages()
    assert runtime.breeze_mail.sync.call_count == 1 + int(previous)


def test_shared_booking_remains_two_personal_flights_until_one_is_cancelled(tmp_path):
    from flightwall.airline_mail import KNOWN_QUERY
    from flightwall.personal_tracking import personal_tracking_targets
    from flightwall.personal_travel import visible_travel
    from test_airline_mail import Mailbox, message
    from test_airline_travel import NOW, PASSENGER, reservation

    board = Runtime(tmp_path, tmp_path / "install")
    board.config.update({"demo": False, FLAG: True, "lisa_airline_mail_enabled": True,
                         "delta_travel_lisa_names": json.dumps([PASSENGER]), **NAMES})
    for feed in (board.airline_mail, board.breeze_mail):
        feed.client = Mailbox()
        feed.sync = partial(feed.sync, NOW)
    booked = reservation("G4")
    owner = booked | {"underName": {"@type": "Person", "name": "Morgan Example"}}
    message(board.airline_mail.client, "test1", booked, domain="allegiantair.com")
    message(board.breeze_mail.client, "test1", owner, domain="allegiantair.com")
    board._sync_messages()
    config = board.config.get()
    records = board.personal_travel.list_records()
    assert {(row["traveler"], row["number"]) for row in visible_travel(records, config, NOW)} == {
        ("chris", "G41234"), ("lisa", "G41234")}
    assert visible_travel(records, config | {"guest_mode": True}, NOW) == []
    assert len(personal_tracking_targets(records, ("chris", "lisa"))) == 2
    mail = board.breeze_mail.client
    message(mail, "cancel", owner | {"reservationStatus": "ReservationCancelled"},
            minutes=1, subject="Flight canceled", domain="allegiantair.com")
    mail.pages[KNOWN_QUERY, None] = {"messages": [{"id": "cancel"}]}
    board._sync_messages()
    remaining = board.personal_travel.list_records()
    assert [row["traveler"] for row in visible_travel(remaining, config, NOW)] == ["lisa"]
    assert [row["traveler"] for row in personal_tracking_targets(remaining, ("chris", "lisa"))] == ["lisa"]
