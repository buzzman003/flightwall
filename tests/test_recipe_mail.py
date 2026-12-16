"""Selected recipes only, with no real credentials or delivery."""
from contextlib import nullcontext
import json
from unittest.mock import MagicMock

import pytest

from flightwall.config import private_json
from flightwall.recipe_mail import RecipeMail, ShoppingMail


SETTINGS = {"sender": "example-sender@gmail.com", "recipient": "example-recipient@example.net",
            "app_password": "syntheticonlyabc"}
OPTION = {"number": 3, "title": "Test noodles", "minutes": 30, "servings": 8, "sides": "Broccoli",
          "ingredients": ["8 cups dry noodles"], "steps": ["Cook until tender."]}


def test_shopping_email_delivers_the_native_snapshot_once_only_to_bound_recipient(tmp_path):
    factory = MagicMock()
    smtp = factory.return_value.__enter__.return_value
    smtp.send_message.return_value = {}
    queue = ShoppingMail(tmp_path, nullcontext, smtp_factory=factory)
    private_json(queue.credentials, SETTINGS)
    with pytest.raises(ValueError):
        queue.bind_recipient("other@example.net")
    source = MagicMock(return_value=["Olives", "Whole milk"])
    assert queue.queue_list("request-A", source) == "not_configured"
    queue.bind_recipient(SETTINGS["recipient"])
    assert queue.queue_list("request-A", source) == "queued"
    assert queue.queue_list("request-A", source) == "queued"
    source.assert_called_once()
    factory.assert_not_called()
    queue.poll()
    assert queue.queue_list("request-A", source) == "accepted"
    queue.poll()
    smtp.send_message.assert_called_once()
    msg = smtp.send_message.call_args.args[0]
    assert msg["To"] == SETTINGS["recipient"] and msg["Subject"] == "Alexa shopping list"
    assert msg.get_content().splitlines() == [
        "Walmart · Destin", "", "Dairy, eggs & refrigerated", "- Whole milk", "", "Pantry", "- Olives"]
    assert "Olives" not in queue.outbox.read_text()


def test_shopping_email_unavailable_empty_guest_and_changed_recipient(tmp_path):
    allow = True
    factory = MagicMock()
    queue = ShoppingMail(tmp_path, nullcontext, enabled=lambda: allow, smtp_factory=factory)
    private_json(queue.credentials, SETTINGS)
    queue.bind_recipient(SETTINGS["recipient"])
    assert queue.queue_list("one", lambda: None) == "unavailable"
    assert queue.queue_list("one", lambda: []) == "empty"
    assert not queue.outbox.exists()
    assert queue.queue_list("one", lambda: ["Apples"]) == "queued"
    allow = False
    assert queue.queue_list("two", lambda: ["Apples"]) == "disabled"
    queue.poll()
    allow = True
    private_json(queue.credentials, {**SETTINGS, "recipient": "changed@example.net"})
    with pytest.raises(ValueError):
        queue.poll()
    assert queue.queue_list("three", lambda: ["Apples"]) == "not_configured"
    factory.assert_not_called()


@pytest.mark.parametrize("fail", [False, True])
def test_recipe_dispatch_reserves_once_and_strips_bodies_even_if_delivery_uncertain(tmp_path, fail):
    smtp_factory = MagicMock()
    smtp = smtp_factory.return_value.__enter__.return_value
    smtp.send_message.return_value = {}
    if fail:
        smtp.send_message.side_effect = OSError("Synthetic connection failure")
    queue = RecipeMail(tmp_path, nullcontext, smtp_factory=smtp_factory)
    private_json(queue.credentials, SETTINGS)
    queue.queue(OPTION, "2026-11-04", "synthetic")
    queue.queue(OPTION, "2026-11-04", "synthetic")
    smtp_factory.assert_not_called()
    if fail:
        with pytest.raises(OSError):
            queue.poll()
    else:
        queue.poll()
    queue.poll()
    queue.queue(OPTION, "2026-11-04", "synthetic")
    smtp.send_message.assert_called_once()
    msg = smtp.send_message.call_args.args[0]
    assert str(msg["To"]) == SETTINGS["recipient"]
    assert "8 cups dry noodles" in msg.get_content() and "Cook until tender." in msg.get_content()
    ledger = json.loads(queue.outbox.read_text())
    assert len(ledger) == 1
    assert next(iter(ledger.values()))["status"] == ("unconfirmed" if fail else "accepted")
    assert "noodles" not in json.dumps(ledger) and SETTINGS["recipient"] not in json.dumps(ledger)
    status = queue.status()
    assert status["recent"]["unconfirmed" if fail else "accepted"] == 1
    assert SETTINGS["recipient"] not in json.dumps(status)


def test_switching_recipient_does_not_send_prior_queued_recipe(tmp_path):
    smtp_factory = MagicMock()
    queue = RecipeMail(tmp_path, nullcontext, smtp_factory=smtp_factory)
    private_json(queue.credentials, SETTINGS)
    queue.queue(OPTION, "2026-11-04", "synthetic")
    private_json(queue.credentials, SETTINGS | {"recipient": "different@example.net"})
    queue.poll()
    smtp_factory.assert_not_called()


def test_switching_recipient_while_authenticating_cancels_dispatch(tmp_path):
    smtp_factory = MagicMock()
    smtp = smtp_factory.return_value.__enter__.return_value
    queue = RecipeMail(tmp_path, nullcontext, smtp_factory=smtp_factory)
    private_json(queue.credentials, SETTINGS)
    queue.queue(OPTION, "2026-11-04", "synthetic")
    smtp.login.side_effect = lambda *_: private_json(queue.credentials, SETTINGS | {"recipient": "new@example.net"})
    queue.poll()
    smtp.send_message.assert_not_called()


@pytest.mark.parametrize("stage", ["connect", "login"])
def test_pre_submission_failure_remains_queued_across_restart(tmp_path, stage):
    smtp_factory = MagicMock()
    smtp = smtp_factory.return_value.__enter__.return_value
    failure = smtp_factory if stage == "connect" else smtp.login
    failure.side_effect = ConnectionRefusedError()
    smtp.send_message.return_value = {}
    queue = RecipeMail(tmp_path, nullcontext, smtp_factory=smtp_factory)
    private_json(queue.credentials, SETTINGS)
    queue.queue(OPTION, "2026-11-04", "synthetic")
    with pytest.raises(ConnectionRefusedError):
        queue.poll()
    assert queue.status()["recent"]["queued"] == 1
    queue.poll()
    failure.assert_called_once()
    failure.side_effect = None
    restarted = RecipeMail(tmp_path, nullcontext, smtp_factory=smtp_factory)
    restarted.poll()
    smtp.send_message.assert_called_once()
    assert restarted.status()["recent"]["accepted"] == 1
