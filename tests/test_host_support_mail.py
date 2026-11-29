"""Support mail fetches only bounded Gmail metadata and emits generic dates."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from flightwall import host_support_mail


NOW = datetime(2026, 11, 28, 2, tzinfo=timezone.utc)
SUPPORT_DOMAIN = "support-email.airbnb.com"


def notice(identifier, *, sender=SUPPORT_DOMAIN, received=NOW, labels=("UNREAD", "INBOX"), auth=None):
    if auth is None:
        auth = f"mx.google.com; dmarc=pass header.from={sender}"
    return {"id": identifier, "internalDate": str(int(received.timestamp() * 1000)),
            "labelIds": list(labels), "payload": {"headers": [
                {"name": "From", "value": f"Support <help@{sender}>"},
                {"name": "Authentication-Results", "value": auth},
            ]}}


def test_fetch_returns_one_generic_notice_per_local_day_and_metadata_only(tmp_path):
    notices = {
        "/messages/a": notice("a"),
        "/messages/b": notice("b", sender="supportmessaging.airbnb.com"),
        "/messages/c": notice("c", sender="airbnb.zendesk.com", received=NOW - timedelta(days=1)),
    }
    with patch.object(host_support_mail, "GmailClient") as factory:
        client = factory.return_value
        client.api.side_effect = lambda path, _: (
            {"messages": [{"id": "a"}, {"id": "b"}, {"id": "a"}, {"id": "c"}, {"id": "invalid/path"}]}
            if path == "/messages" else notices[path]
        )
        result = host_support_mail.fetch_airbnb_support(tmp_path, NOW, "America/Chicago")
    factory.assert_called_once_with(tmp_path)
    assert result == [{"date": "2026-11-27", "kind": "support", "platform": "Airbnb"},
                      {"date": "2026-11-26", "kind": "support", "platform": "Airbnb"}]
    assert [args.args[0] for args in client.api.call_args_list] == ["/messages", "/messages/a", "/messages/b", "/messages/c"]
    query = client.api.call_args_list[0].args[1]
    assert query["fields"] == "messages(id)"
    assert query["labelIds"] == ["UNREAD"]
    assert query["maxResults"] == host_support_mail.MAX_NOTICES
    assert query["q"].startswith(f"after:{int((NOW - timedelta(days=7)).timestamp())} ")
    for domain in host_support_mail.SUPPORT_DOMAINS:
        assert f"from:({domain})" in query["q"]
    for args in client.api.call_args_list[1:]:
        assert args.args[1] == {"format": "metadata", "metadataHeaders": ["From", "Authentication-Results"],
                               "fields": "id,labelIds,internalDate,payload(headers)"}


def test_aliases_unverified_senders_and_noninbound_or_stale_notices_are_omitted(tmp_path):
    notices = {
        "lookalike": notice("lookalike", sender=SUPPORT_DOMAIN + ".example.test"),
        "broad_domain": notice("broad_domain", sender="airbnb.com"),
        "sent": notice("sent", labels=("UNREAD", "SENT")),
        "spam": notice("spam", labels=("UNREAD", "SPAM")),
        "read": notice("read", labels=("INBOX",)),
        "old": notice("old", received=NOW - timedelta(days=7, minutes=1)),
        "future": notice("future", received=NOW + timedelta(minutes=1)),
        "mismatch": notice("different"),
        "forged": notice("forged", auth=f"other.example; dmarc=pass header.from={SUPPORT_DOMAIN}"),
        "wrong_dmarc": notice("wrong_dmarc", auth="mx.google.com; dmarc=pass header.from=other.example"),
        "forwarded": notice("forwarded", auth=f"mx.google.com; dmarc=fail header.from={SUPPORT_DOMAIN}"),
    }
    notices["forwarded"]["payload"]["headers"].append(
        {"name": "Authentication-Results", "value": f"mx.google.com; dmarc=pass header.from={SUPPORT_DOMAIN}"}
    )
    with patch.object(host_support_mail, "GmailClient") as factory:
        factory.return_value.api.side_effect = lambda path, _: (
            {"messages": [{"id": key} for key in notices]} if path == "/messages" else notices[path.rsplit("/", 1)[1]]
        )
        assert host_support_mail.fetch_airbnb_support(tmp_path, NOW, "America/Chicago") == []
