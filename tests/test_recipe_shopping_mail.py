"""Automatic recipe shopping batches use synthetic clocks, snapshots and SMTP."""
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from flightwall import echo_shopping, recipe_mail
from flightwall.config import private_json
from flightwall.recipe_mail import ShoppingMail


SETTINGS = {"sender": "example-sender@gmail.com", "recipient": "example-recipient@example.net",
            "app_password": "syntheticonlyabc"}


@pytest.fixture
def batch(tmp_path, monkeypatch):
    state = SimpleNamespace(allowed=True, elapsed=0, read=MagicMock(return_value=["Pasta"]), factory=MagicMock())

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (cls(2026, 12, 13, tzinfo=timezone.utc) + timedelta(seconds=state.elapsed)).astimezone(tz)

    monkeypatch.setattr(recipe_mail, "datetime", Clock)
    monkeypatch.setattr(echo_shopping, "read_shopping_items", state.read)
    state.smtp = state.factory.return_value.__enter__.return_value
    state.smtp.send_message.return_value = {}
    state.mail = ShoppingMail(tmp_path, nullcontext, enabled=lambda: state.allowed, smtp_factory=state.factory)
    private_json(state.mail.credentials, SETTINGS)
    state.mail.bind_recipient(SETTINGS["recipient"])
    return state


def test_one_email_after_last_distinct_addition_survives_restart_and_includes_entire_list(batch, tmp_path):
    mail = batch.mail
    assert mail.schedule_recipe_list("Pasta") == "scheduled"
    batch.elapsed = 899
    assert mail.schedule_recipe_list("Fresh basil") == "scheduled"
    batch.elapsed = 1000
    assert mail.schedule_recipe_list("fresh  BASIL") == "scheduled"
    raw = mail.outbox.read_text()
    assert "Pasta" not in raw and "basil" not in raw and SETTINGS["recipient"] not in raw
    assert len(json.loads(raw)) == 1
    batch.elapsed = 1798
    mail.poll()
    batch.read.assert_not_called()
    batch.factory.assert_not_called()
    batch.elapsed += 1
    batch.read.return_value = ["Olives", "Fresh basil", "Coffee"]
    restarted = ShoppingMail(tmp_path, nullcontext, smtp_factory=batch.factory)
    restarted.poll()
    mail.poll()
    batch.smtp.send_message.assert_called_once()
    message = batch.smtp.send_message.call_args.args[0]
    assert message["To"] == SETTINGS["recipient"] and message["Subject"] == "Alexa shopping list"
    assert message.get_content().splitlines() == [
        "Walmart · Destin", "", "Produce", "- Fresh basil", "", "Pantry", "- Olives", "", "Beverages", "- Coffee"]
    assert restarted.status()["recent"]["accepted"] == 1
    assert set(next(iter(json.loads(mail.outbox.read_text()).values()))) == {"created_at", "status", "binding"}


def test_voice_email_does_not_wait_for_recipe_email(batch):
    batch.mail.schedule_recipe_list("Pasta")
    assert batch.mail.queue_list("voice-request", lambda: ["Oil"]) == "queued"
    batch.mail.poll()
    batch.smtp.send_message.assert_called_once()
    assert batch.smtp.send_message.call_args.args[0].get_content().splitlines() == [
        "Walmart · Destin", "", "Pantry", "- Oil"]
    assert batch.mail.status()["recent"]["scheduled"] == 1
    batch.read.assert_not_called()


@pytest.mark.parametrize("unavailable", [None, [], ["Rice"]])
def test_must_have_complete_list_and_at_least_one_recipe_item_then_expire(batch, unavailable):
    batch.mail.schedule_recipe_list("Pasta")
    batch.elapsed = 900
    batch.read.return_value = unavailable
    batch.mail.poll()
    batch.elapsed = 4501
    batch.read.return_value = ["Pasta"]
    batch.mail.poll()
    batch.factory.assert_not_called()
    assert batch.mail.status()["recent"]["expired"] == 1
    assert "ingredients" not in batch.mail.outbox.read_text()


def test_wait_for_fresh_list_and_discard_obsolete_snapshot_during_login(batch):
    batch.mail.schedule_recipe_list("Pasta")
    batch.elapsed = 900
    batch.read.side_effect = [None, ["Pasta"], ["Pasta", "Soap"]]
    batch.mail.poll()
    batch.factory.assert_not_called()
    batch.mail.poll()
    batch.smtp.send_message.assert_not_called()
    batch.read.side_effect = None
    batch.read.return_value = ["Pasta", "Soap"]
    batch.mail.poll()
    batch.smtp.send_message.assert_called_once()
    assert "Soap" in batch.smtp.send_message.call_args.args[0].get_content()


def test_new_addition_during_login_defers_whole_batch(batch):
    batch.mail.schedule_recipe_list("Pasta")
    batch.elapsed = 900
    batch.smtp.login.side_effect = lambda *_: batch.mail.schedule_recipe_list("Oregano")
    batch.mail.poll()
    batch.smtp.login.side_effect = None
    batch.read.return_value = ["Pasta", "Oregano"]
    batch.elapsed = 1799
    batch.mail.poll()
    batch.smtp.send_message.assert_not_called()
    batch.elapsed += 1
    batch.mail.poll()
    batch.smtp.send_message.assert_called_once()
    assert "Oregano" in batch.smtp.send_message.call_args.args[0].get_content()


def test_guest_mode_and_recipient_binding_before_scheduling_and_sending(batch):
    batch.allowed = False
    assert batch.mail.schedule_recipe_list("Pasta") == "disabled"
    batch.allowed = True
    batch.mail.binding_file.unlink()
    assert batch.mail.schedule_recipe_list("Pasta") == "not_configured"
    batch.mail.bind_recipient(SETTINGS["recipient"])
    batch.mail.schedule_recipe_list("Pasta")
    batch.elapsed = 900
    batch.allowed = False
    batch.mail.poll()
    batch.allowed = True
    other = "changed@example.net"
    private_json(batch.mail.credentials, {**SETTINGS, "recipient": other})
    batch.mail.bind_recipient(other)
    batch.mail.poll()
    batch.factory.assert_not_called()
    batch.read.assert_not_called()


def test_retry_before_submit_but_never_duplicate_an_uncertain_send(batch, tmp_path):
    batch.mail.schedule_recipe_list("Pasta")
    batch.elapsed = 900
    batch.smtp.login.side_effect = ConnectionRefusedError()
    with pytest.raises(ConnectionRefusedError):
        batch.mail.poll()
    batch.mail.poll()
    batch.smtp.login.assert_called_once()
    batch.smtp.login.side_effect = None
    restarted = ShoppingMail(tmp_path, nullcontext, smtp_factory=batch.factory)
    batch.smtp.send_message.side_effect = OSError("synthetic disconnect")
    with pytest.raises(OSError):
        restarted.poll()
    ShoppingMail(tmp_path, nullcontext, smtp_factory=batch.factory).poll()
    batch.smtp.send_message.assert_called_once()
    assert restarted.status()["recent"]["unconfirmed"] == 1
