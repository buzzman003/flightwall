from datetime import datetime, timedelta, timezone
import json
from unittest.mock import Mock

import pytest

from flightwall.home_action_mail import HomeActionMail, MAX_THREADS, sender_rules
from flightwall.messages import MessageError


NOW = datetime(2026, 12, 1, 18, tzinfo=timezone.utc)
CONFIG = {"home_actions_enabled": True, "home_action_senders": json.dumps({
    "legal": ["COUNSEL@example.net"], "military": ["reserve@example.net"],
    "medical": ["office@health.example"]})}


def message(minutes, sender="Counsel <counsel@example.net>", labels=("INBOX",)):
    stamp = NOW + timedelta(minutes=minutes)
    return {"internalDate": str(int(stamp.timestamp() * 1000)), "labelIds": list(labels),
            "payload": {"headers": [{"name": "From", "value": sender}]}}


def mail_fixture(tmp_path, threads):
    mail = HomeActionMail(tmp_path)
    mail.client = Mock()
    mail.client._token.return_value = {"client_id": "fixture", "refresh_token": "test-grant"}

    def api(path, parameters):
        if path == "/threads":
            return {"threads": [{"id": identifier} for identifier in threads]}
        return {"messages": threads[path.rsplit("/", 1)[1]]}

    mail.client.api.side_effect = api
    return mail


def test_open_threads_count_read_and_unread_matches_clear_after_reply(tmp_path):
    threads = {
        "read": [message(-6), message(-2, labels=("SENT", "DRAFT"))],
        "unread": [message(-12, "reserve@example.net", ("INBOX", "UNREAD"))],
        "replied": [message(-10), message(-1, "owner@example.net", ("SENT",))],
        "same_time": [message(-1), message(-1, "owner@example.net", ("SENT",))],
        "another_inbound": [message(-10, "office@health.example"), message(-8, labels=("SENT",)),
                            message(-1, "office@health.example")],
        "choose_latest": [message(-600), message(-1, "reserve@example.net")],
        "inside_domain": [message(-6, "Counsel <different@example.net>")],
        "near_address": [message(-5, "counsel@example.net.fake.test")],
        "outside_window": [message(-10_081), message(20)],
        "trash": [message(-5, labels=("INBOX", "TRASH"))],
        "spam": [message(-5, labels=("INBOX", "SPAM"))],
        "archived": [message(-50, labels=("IMPORTANT",))],
    }
    mail = mail_fixture(tmp_path, threads)
    mail.refresh(CONFIG, NOW)
    assert mail.snapshot(CONFIG, NOW) == {"counts": {"legal": 1, "military": 2, "medical": 1},
                                          "unread_counts": {"legal": 0, "military": 1, "medical": 0},
                                          "newest": {"legal": "2026-12-01T17:54:00Z", "military": "2026-12-01T17:59:00Z",
                                                     "medical": "2026-12-01T17:59:00Z"},
                                          "expires_at": "2026-12-01T18:15:00Z"}
    assert not any(tmp_path.iterdir())
    listing, *details = mail.client.api.call_args_list
    params = listing.args[1]
    assert params["labelIds"] == ["INBOX"] and "unread" not in params["q"]
    assert params["maxResults"] == MAX_THREADS and params["fields"] == "threads(id),nextPageToken,resultSizeEstimate"
    assert 'from:"counsel@example.net"' in params["q"]
    for detail in details:
        params = detail.args[1]
        assert params == {"format": "metadata", "metadataHeaders": ["From"],
                          "fields": "messages(internalDate,labelIds,payload(headers(name,value)))"}
    threads["read"].append(message(-1, "owner@example.net", ("SENT",)))
    calls = mail.client.api.call_count
    mail.refresh(CONFIG, NOW + timedelta(minutes=4))
    assert mail.client.api.call_count == calls
    mail.refresh(CONFIG, NOW + timedelta(minutes=5))
    assert mail.snapshot(CONFIG, NOW + timedelta(minutes=5))["counts"]["legal"] == 0


def test_counts_expire_and_are_bound_to_local_rules_and_durable_gmail_grant(tmp_path):
    mail = mail_fixture(tmp_path, {"legal": [message(-5)]})
    assert mail.snapshot(CONFIG, NOW) == {}
    mail.refresh(CONFIG, NOW)
    assert mail.snapshot(CONFIG, NOW - timedelta(seconds=1)) == {}
    assert mail.snapshot(CONFIG, NOW + timedelta(minutes=15)) == {}
    assert mail.snapshot(CONFIG | {"guest_mode": True}, NOW) == {}
    assert mail.snapshot(CONFIG | {"home_actions_enabled": False}, NOW) == {}
    assert mail.snapshot(CONFIG | {"home_action_senders": '{"legal":["different@example.net"]}'}, NOW) == {}
    mail.client.api.side_effect = MessageError("synthetic provider failure")
    mail.refresh(CONFIG, NOW + timedelta(minutes=10))
    assert mail.snapshot(CONFIG, NOW + timedelta(minutes=14))["expires_at"] == "2026-12-01T18:15:00Z"
    assert mail.snapshot(CONFIG, NOW + timedelta(minutes=15)) == {}
    mail.client._token.return_value["access_token"] = "rotated-access-token"
    assert mail.snapshot(CONFIG, NOW)["counts"]["legal"] == 1
    mail.client._token.return_value["refresh_token"] = "other-grant"
    assert mail.snapshot(CONFIG, NOW) == {}


def test_malformed_or_duplicate_senders_fail_locally(tmp_path):
    for value in ("[]", "not JSON", '{"news":["news@example.net"]}', '{"medical":["health.example"]}',
                  '{"legal":["sender@example.net"],"medical":["Sender@example.net"]}'):
        with pytest.raises(MessageError):
            sender_rules(value)
    mail = mail_fixture(tmp_path, {})
    mail.refresh(CONFIG | {"home_action_senders": "{}"}, NOW)
    mail.client.api.assert_not_called()
    assert mail.snapshot(CONFIG, NOW) == {}


def test_provider_list_is_bounded_and_repeat_thread_ids_are_counted_once(tmp_path):
    mail = mail_fixture(tmp_path, {"open": [message(-2)]})

    def feed(path, params):
        if path == "/threads":
            return {"threads": [{"id": "open"}] * MAX_THREADS + [{"id": "after-cap"}], "nextPageToken": "another"}
        return {"messages": [message(-1)]}

    mail.client.api.side_effect = feed
    mail.refresh(CONFIG, NOW)
    assert mail.client.api.call_count == 2
    assert mail.snapshot(CONFIG, NOW)["counts"]["legal"] == 1


def test_newer_answered_threads_do_not_hide_an_older_unanswered_one(tmp_path):
    mail = mail_fixture(tmp_path, {})
    def api(path, params):
        if path == "/threads":
            if "pageToken" not in params:
                return {"threads": [{"id": str(i)} for i in range(MAX_THREADS)], "nextPageToken": "second"}
            assert params["pageToken"] == "second"
            return {"threads": [{"id": "older"}, {"id": "0"}], "nextPageToken": "third"}
        if path == "/threads/older":
            return {"messages": [message(-600)]}
        return {"messages": [message(-20), message(-5, labels=("SENT",))]}
    mail.client.api.side_effect = api
    mail.refresh(CONFIG, NOW)
    assert mail.snapshot(CONFIG, NOW)["counts"]["legal"] == 1
    assert mail.client.api.call_count == MAX_THREADS + 3
