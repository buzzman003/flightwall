from contextlib import nullcontext
from datetime import datetime, timezone
import json
from unittest.mock import Mock, patch

import pytest

from flightwall.guest_message_brief import (
    MAX_DAILY_REQUESTS, GuestMessageSummaries, message_brief, message_brief_lines, message_facts,
)
from flightwall.guest_operations import _latest_guest_message


NOW = datetime(2026, 11, 29, 17, 30, tzinfo=timezone.utc)
CONFIG = {"demo": False, "guest_mode": False, "presence_enabled": True,
          "guest_ops_enabled": True, "guest_ops_details_enabled": True,
          "guest_message_summaries_enabled": True, "timezone": "America/Chicago"}


@pytest.mark.parametrize(("body", "fact", "lines"), [
    ("We will be checking out at 6 a.m. tomorrow.", {"topic": "checkout_time", "action": "notice", "minutes": 360},
     ("GUEST SHARED CHECKOUT PLANS AT 6:00 AM", "FYI / NO REPLY INDICATED")),
    ("Can we check out late at 1:30 PM?", {"topic": "late_departure", "action": "reply", "minutes": 810},
     ("GUEST ASKS ABOUT LATE CHECKOUT AT 1:30 PM", "REPLY IN HOSPITABLE")),
    ("The pool is leaking water.", {"topic": "pool_leak", "action": "investigate"},
     ("GUEST REPORTS A POOL OR HOT TUB LEAK", "CHECK THE ISSUE AND FOLLOW UP")),
    ("We already checked out.", {"topic": "checked_out", "action": "notice"},
     ("GUEST SAYS THEY CHECKED OUT", "FYI / NO REPLY INDICATED")),
    ("We're locked out. The code is 1234.", {"topic": "lockout", "action": "investigate"},
     ("GUEST REPORTS BEING LOCKED OUT", "CHECK THE ISSUE AND FOLLOW UP")),
    ("Thank you!", {"topic": "thanks", "action": "notice"},
     ("GUEST SENT AN ACKNOWLEDGMENT", "FYI / NO REPLY INDICATED")),
])
def test_message_facts_distinguish_notice_question_and_problem(body, fact, lines):
    assert message_facts(body) == (fact,)
    assert message_brief_lines(fact) == lines


def test_unclear_and_unsafe_projections_remain_generic():
    assert message_facts(None) == message_facts("x" * 4801) == message_facts("Test phrase.") == ()
    assert message_brief({"topic": "checkout_time", "action": "notice", "minutes": -60}) is None
    assert message_brief({"topic": "pool", "action": "ignore"}) is None
    assert message_brief({"topic": "pool", "action": "review", "body": "Private text."}) is None
    assert message_brief_lines(None) == ("GUEST MESSAGE / DETAILS UNAVAILABLE", "REVIEW IN HOSPITABLE")


@pytest.mark.parametrize("body", [
    "Thank you for the update. Have a great day!",
    "Okay, thank you for letting us know!",
    "Thank you so much for getting back to me.",
    "We really appreciate your quick response.",
    "Thanks for following up. Have a nice evening!",
    "Sounds good!",
])
def test_gratitude_and_standard_acknowledgments_are_fyi(body):
    assert message_facts(body) == ({"topic": "thanks", "action": "notice"},)


@pytest.mark.parametrize("body", [
    "Thank you, we need help with something.",
    "Thanks, please see https://example.invalid/report",
    "We appreciate it if someone could look into that.",
])
def test_gratitude_does_not_mask_substantive_or_unclear_content(body):
    assert not any(fact["topic"] == "thanks" for fact in message_facts(body))


def _response(topic):
    return {"status": "completed", "output": [{"type": "message", "role": "assistant",
                                               "content": [{"type": "output_text", "text": json.dumps({"topic": topic})}]}]}


def test_model_receives_only_codes_and_cannot_invent_a_new_topic(tmp_path):
    helper = GuestMessageSummaries(tmp_path, lambda: CONFIG, nullcontext, lambda: "fixture",
                                   home_check=lambda _: True, clock=lambda: NOW)
    facts = message_facts("Alice booked code XY9876. We will check out at 6 am. "
                         "Where can we park? What's the Wi-Fi password? alice@example.invalid https://example.invalid/pool")
    assert facts == ({"topic": "parking", "action": "reply"},
                     {"topic": "internet", "action": "reply"},
                     {"topic": "checkout_time", "action": "notice", "minutes": 360})
    with patch("flightwall.guest_message_brief.request_json", return_value=_response("internet")) as request:
        assert helper(facts) == helper(facts) == facts[1]
        request.assert_called_once()
        path, key, body = request.call_args.args
        assert path == "/v1/responses" and key == "fixture" and body["store"] is False
        assert json.loads(body["input"]) == list(facts[:2])
        assert not any(text in json.dumps(body) for text in ("Alice", "XY9876", "example.invalid", "minutes"))
    assert not any(text in helper.path.read_text() for text in ("Alice", "XY9876", "parking"))
    with patch("flightwall.guest_message_brief.request_json", return_value=_response("unknown")):
        other = message_facts("Where is the parking? Are there extra towels?")
        assert helper(other) == other[0]


def test_presence_cap_and_failed_attempts_fail_closed(tmp_path):
    home = False
    helper = GuestMessageSummaries(tmp_path, lambda: CONFIG, nullcontext, lambda: "fixture",
                                   home_check=lambda _: home, clock=lambda: NOW)
    facts = tuple(message_facts("Where is the parking? " + question) for question in (
        "What is the Wi-Fi password?", "Can we get towels?", "Can we check in early?",
        "Can we check out late?", "Can we update the booking?",
    ))
    with patch("flightwall.guest_message_brief.request_json", side_effect=OSError) as request:
        assert helper(facts[0]) == facts[0][0]
        request.assert_not_called()
        home = True
        issue_and_fyi = message_facts("Pool is leaking. We will check out at 6 am.")
        assert helper(issue_and_fyi)["topic"] == "pool_leak"
        request.assert_not_called()
        for case in (*facts, *facts):
            assert helper(case) == case[0]
        assert request.call_count == MAX_DAILY_REQUESTS
        assert len(json.loads(helper.path.read_text())["attempts"]) == MAX_DAILY_REQUESTS
    new_process = GuestMessageSummaries(tmp_path, lambda: CONFIG, nullcontext, lambda: "fixture",
                                        home_check=lambda _: True, clock=lambda: NOW)
    with patch("flightwall.guest_message_brief.request_json") as request:
        assert new_process(facts[-1]) == facts[-1][0]
        request.assert_not_called()


def test_provider_uses_only_the_latest_pending_guest_text_and_passes_codes():
    identity = "00000000-0000-4000-8000-000000000008"
    first = "2026-11-29T16:30:00+00:00"
    last = "2026-11-29T17:20:00+00:00"
    callback = Mock(side_effect=lambda facts: facts[0])
    response = {"data": [
        {"reservation_id": identity, "sender_type": "host", "created_at": first, "body": "What's your reservation code?"},
        {"reservation_id": identity, "sender_type": "guest", "created_at": last, "body": "We will check out at 6 a.m.",
         "attachments": [{"url": "https://example.invalid/private"}]},
        {"reservation_id": identity, "sender_type": "guest", "created_at": first, "body": "How does the Wi-Fi work?"},
    ]}
    fact = {"topic": "checkout_time", "action": "notice", "minutes": 360}
    with patch("flightwall.guest_operations._get_page", return_value=response):
        assert _latest_guest_message(None, "fixture", identity, datetime.fromisoformat(last), NOW, callback) == (
            datetime.fromisoformat(last), fact)
        callback.assert_called_once_with((fact,))
        callback.reset_mock()
        response["data"][0]["created_at"] = NOW.isoformat()
        assert _latest_guest_message(None, "fixture", identity, datetime.fromisoformat(last), NOW, callback) is None
        callback.assert_not_called()
