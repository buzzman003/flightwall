"""Offline archive metadata checks. All channels, keys and rows are synthetic."""
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import Mock

import pytest

from flightwall import airframes as air
from flightwall.config import private_json


NOW = datetime(2026, 12, 17, 23, 59, 58, 750000, tzinfo=timezone.utc)
HEARD = NOW.replace(microsecond=0) - timedelta(seconds=10)
FREQ = "airport:KATL:GND:121750"
KEY = "af_synthetic_for_tests"
ROW = dict(id="test-recording", frequencyId=FREQ, audioUrl="https://example.invalid/test?sig=secret")
RETRY = "airframes-transmissions-retry.json"
LEDGER = "airframes-usage.json"


@pytest.fixture
def client(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    key = tmp_path / "airframes.key"
    key.write_text(KEY, encoding="ascii")
    key.chmod(0o600)
    monkeypatch.setattr(air, "HTTPSConnection", Mock(side_effect=AssertionError("No live connections")))
    return air.AirframesClient(tmp_path)


@pytest.fixture
def get(monkeypatch):
    fake = Mock(return_value=(200, {}, {"data": [ROW]}))
    monkeypatch.setattr(air, "_get", fake)
    return fake


def test_fixed_host_query_utc_before_and_no_link_following(client, tmp_path, monkeypatch, caplog):
    transport = Mock()
    response = Mock(status=200)
    response.getheader.side_effect = lambda key, default: default
    response.read1.side_effect = [json.dumps({"data": [ROW, None, 1]}).encode(), b""]
    transport.return_value.getresponse.return_value = nullcontext(response)
    monkeypatch.setattr(air, "HTTPSConnection", transport)
    local = timezone(timedelta(hours=-6))
    assert client.transmissions(FREQ, HEARD.astimezone(local), NOW.astimezone(local)) == [ROW]
    assert client.status == "ready"
    transport.assert_called_once_with("api.airframes.io", timeout=4)
    transport.return_value.request.assert_called_once_with(
        "GET", "/v1/atc/transmissions?frequency=airport%3AKATL%3AGND%3A121750"
        "&before=2026-12-17T23%3A59%3A54Z&limit=25",
        headers={"Authorization": "Bearer " + KEY, "Accept": "application/json"})
    transport.return_value.close.assert_called_once()
    saved = [p for p in tmp_path.iterdir() if p.name not in {"airframes.key", ".airframes.lock"}]
    assert {p.name for p in saved} == {LEDGER, RETRY}
    retained = caplog.text + "".join(p.read_text() for p in saved)
    assert not any(s in retained for s in (KEY, FREQ, "test-recording", "sig=secret", "example.invalid"))


def test_reject_invalid_scope_and_missing_key_before_reserving(client, get, tmp_path):
    for frequency in (None, [], "tracon:D21:GND:121750", FREQ + "&limit=1000", "airport:KATL:TWR:117500"):
        assert not client.transmissions(frequency, HEARD, NOW)
    for heard, now in ((None, NOW), (HEARD.isoformat(), NOW), (HEARD, None),
                       (HEARD.replace(tzinfo=None), NOW), (HEARD, NOW.replace(tzinfo=None)),
                       (NOW + timedelta(microseconds=1), NOW), (NOW - timedelta(minutes=15), NOW)):
        assert not client.transmissions(FREQ, heard, now)
    assert client.status == "invalid transmission"
    (tmp_path / "airframes.key").unlink()
    assert not client.transmissions(FREQ, HEARD, NOW) and client.status == "disabled"
    get.assert_not_called()
    assert not list(tmp_path.glob("*.json"))


def test_restart_and_midnight_keep_precision_and_old_ledger_shape(client, get, tmp_path):
    stamp = int(NOW.timestamp())
    old = dict(hour=stamp // 3600, day=stamp // 86400, daily=100, hourly=30, messages=stamp+40,
               transcripts=stamp+15, blocked=0)
    private_json(tmp_path / LEDGER, old)
    assert client.transmissions(FREQ, NOW, NOW) == [ROW]
    assert json.loads((tmp_path / LEDGER).read_text()) == dict(old, daily=101, hourly=31)
    assert json.loads((tmp_path / RETRY).read_text()) == NOW.timestamp() + 3
    other = air.AirframesClient(tmp_path)
    assert not other.transmissions("tracon:D21:APP:126225", NOW, NOW + timedelta(seconds=2.999))
    assert other.status == "backoff" and get.call_count == 1
    assert other.transmissions(FREQ, HEARD, NOW + timedelta(seconds=3)) == [ROW]
    assert json.loads((tmp_path / LEDGER).read_text())["daily"] == 1
    get.return_value = 200, {}, []
    other.nearby(40, -75, 100, NOW + timedelta(seconds=3))
    assert other.status == "ready" and get.call_count == 3


@pytest.mark.parametrize("metric,limit", [("hourly", 220), ("daily", 3080)])
def test_archive_yields_to_nearby_captions_and_datalink(client, get, tmp_path, metric, limit):
    start = NOW.replace(minute=0, second=0, microsecond=0)
    ledger = air._usage(tmp_path, int(start.timestamp()))
    ledger[metric] = limit
    private_json(tmp_path / LEDGER, ledger)
    assert not client.transmissions(FREQ, start, start) and client.status == "quota"
    get.assert_not_called()
    get.side_effect = [(200, {}, []), (200, {}, {"data": []}), (200, {}, [])]
    client.nearby(40, -75, 100, NOW)
    client.poll("DAL123", NOW)
    client.messages("ABC123", NOW)
    assert [c.args[0] for c in get.call_args_list] == ["nearby", "transcripts", "messages"]


def test_late_calls_keep_three_requests_for_the_other_feeds(client, get, tmp_path):
    ledger = air._usage(tmp_path, int(NOW.timestamp()))
    ledger["hourly"] = ledger["daily"] = 496
    private_json(tmp_path / LEDGER, ledger)
    get.return_value = 200, {}, {"data": []}
    client.transmissions(FREQ, HEARD, NOW)
    assert get.call_count == 1 and client.status == "ready"
    assert air._limits("transmissions", int(NOW.timestamp())) == (497, 3080)
    assert air._limits("nearby", int(NOW.timestamp())) == (498, 4040)


@pytest.mark.parametrize("body", [None, [], {"data": [ROW] * 26}, {"data": {"private": KEY}}])
def test_bad_response_backoff_is_local(client, get, tmp_path, body):
    get.return_value = 200, {}, body
    assert not client.transmissions(FREQ, HEARD, NOW) and client.status == "unavailable"
    restarted = air.AirframesClient(tmp_path)
    assert not restarted.transmissions(FREQ, HEARD, NOW + timedelta(seconds=119))
    assert restarted.status == "backoff"
    get.return_value = 200, {}, {"data": []}
    restarted.poll("DAL123", NOW)
    assert restarted.status == "ready" and get.call_count == 2


def test_archive_429_blocks_other_workers(client, get, tmp_path):
    get.return_value = 429, {"Retry-After": "600"}, None
    assert not client.transmissions(FREQ, HEARD, NOW)
    restarted = air.AirframesClient(tmp_path)
    assert not restarted.poll("DAL123", NOW + timedelta(seconds=150))
    assert restarted.status == "backoff" and get.call_count == 1


def test_key_change_during_request_discards_response(client, get, tmp_path):
    def replace(*_):
        (tmp_path / "airframes.key").write_text("af_replacement_synthetic", encoding="ascii")
        return 200, {}, dict(data=[ROW])

    get.side_effect = replace
    assert not client.transmissions(FREQ, HEARD, NOW) and client.status == "disabled"
    assert json.loads((tmp_path / LEDGER).read_text())["hourly"] == 1


def test_invalid_retry_is_private_to_archive(client, get, tmp_path):
    private_json(tmp_path / RETRY, False)
    assert not client.transmissions(FREQ, HEARD, NOW) and client.status == "unavailable"
    get.assert_not_called()
    get.return_value = 200, {}, []
    client.messages("ABC123", NOW)
    assert client.status == "ready"
