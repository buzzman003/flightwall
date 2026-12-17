"""Synthetic examples following https://docs.airframes.io/api/openapi.yaml."""
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import Mock

import pytest

from flightwall import airframes as air
from flightwall.config import private_json


NOW = datetime(2026, 12, 17, 14, 59, 30, tzinfo=timezone.utc)
KEY = "af_synthetic_for_tests"


def private_key(root, value=KEY):
    root.chmod(0o700)
    path = root / "airframes.key"
    path.write_bytes((value + "\n").encode())
    path.chmod(0o600)


def transcript(**updates):
    row = dict(id="example", heardAt=NOW.isoformat(), frequencyId="airport:KSFO:TWR:120500",
               callsigns=["DAL123"], text="Delta 123,\n  radio check", durationMs=2300)
    return {**row, **updates}


def emission(**updates):
    row = dict(sourceType="acars", linkDirection="downlink", fromHex="A1B2C3", timestamp=NOW.isoformat(),
               tail="N12345", flightNumber="DAL123", label="H1", error=0,
               flight=dict(flightIcao="DAL123", flightIata="DL123", crew="private"),
               station=dict(id=23), details={"unneeded": True}, text="sensitive", data="raw payload")
    return {**row, **updates}


@pytest.fixture
def service(tmp_path, monkeypatch):
    private_key(tmp_path)
    get = Mock(return_value=(200, {}, {"data": [transcript()]}))
    monkeypatch.setattr(air, "_get", get)
    return air.AirframesClient(tmp_path), get


def test_off_without_own_key_or_ineligible_scope(tmp_path, monkeypatch):
    get = Mock()
    monkeypatch.setattr(air, "_get", get)
    obj = air.AirframesClient(tmp_path)
    assert not obj.enabled and obj.poll("DAL123", NOW) == []
    for bad in ("sk_other_provider", "af_bad\nsecond", "not-a-secret", "af_" + "x" * 512):
        private_key(tmp_path, bad)
        assert not obj.enabled and not obj.messages("a1b2c3", NOW)
    private_key(tmp_path)
    assert obj.enabled
    for bad in ("DL123", "DAL123&x", "AAL123", "", "DAL12345"):
        assert not obj.poll(bad, NOW)
    for bad in ("A1B2%", "ffffff", "000000", "A1B2C3 ", None):
        assert not obj.messages(bad, NOW)
    assert not obj.poll("DAL123", NOW.replace(tzinfo=None))
    assert not obj.messages("A1B2C3", NOW.replace(tzinfo=None))
    assert not get.called
    assert not (tmp_path / "airframes-usage.json").exists()


def test_only_recent_exact_captions_no_audio(service, tmp_path):
    obj, get = service
    rows = [transcript(), transcript(), transcript(id=19, heardAt=int(NOW.timestamp() - 10) * 1000),
            transcript(id=20, callsigns=["DAL1234"]), transcript(id=21, callsigns="DAL123"),
            transcript(id=22, heardAt=(NOW - timedelta(minutes=16)).isoformat()),
            transcript(id=23, heardAt=(NOW + timedelta(seconds=1)).isoformat()),
            transcript(id=24, text=""), transcript(id=25, heardAt="bad"), None]
    get.return_value = 200, {}, dict(data=rows)
    first, second = obj.poll("DAL123", NOW)
    assert obj.status == "ready" and first.received_at < second.received_at
    assert first.id != second.id and first.id.startswith("airframes-")
    assert not first.wav and first.controller is None and first.channel_id == 0
    assert first.text == "Delta 123, radio check" and first.callsign == "DAL123"
    assert air.channel_label(first.frequency) == "KSFO  TWR  120.500 MHz"
    get.assert_called_once_with("transcripts", dict(callsign="DAL123", hours=1, limit=100), KEY)
    ledger = (tmp_path / "airframes-usage.json").read_text()
    assert all(s not in ledger for s in (KEY, "DAL123", "radio check", "example"))
    assert obj.poll("DAL123", NOW + timedelta(seconds=30))[0].id == first.id


def test_approach_control_labels_preserve_letter_and_number_facility_codes():
    assert air.channel_label("tracon:D21:APP:126225") == "D21  APP  126.225 MHz"
    assert air.channel_label("tracon:PCT:APP:119700") == "PCT  APP  119.700 MHz"
    assert not air.channel_label("tracon:D21:GND:121750")


@pytest.mark.parametrize("raw", [None, [], "https://example.invalid", "airport:KATL:GND:999999",
                                 "airport:KATL:TEST:121750", "airport:KATL:TWR:118100?secret"])
def test_unknown_channels_leave_no_reference_but_keep_matched_caption(service, raw):
    obj, get = service
    get.return_value = 200, {}, dict(data=[transcript(frequencyId=raw)])
    caption, = obj.poll("DAL123", NOW)
    assert caption.frequency == "" and caption.text == "Delta 123, radio check"


def test_exact_hex_receiver_time_and_minimal_metadata(service, tmp_path):
    obj, get = service
    rows = [emission(), emission(fromHex="D4E5F6", toHex="a1b2c3", linkDirection="uplink"),
            emission(fromHex="D4E5F6"), emission(error=1), emission(timestamp=None),
            emission(timestamp=(NOW - timedelta(minutes=18)).isoformat(), createdAt=NOW.isoformat()),
            emission(flight={"flightIcao": ["DAL123"]}), emission(tail=["bad"])]
    get.return_value = 200, {}, rows
    outgoing, incoming = obj.messages("A1B2C3", NOW)
    get.assert_called_once_with("messages", dict(icao="a1b2c3", icao_direction="either",
                                since=(NOW - timedelta(minutes=15)).isoformat(), until=NOW.isoformat(), limit=50), KEY)
    assert incoming["toHex"] == "a1b2c3" and incoming["linkDirection"] == "uplink"
    assert outgoing["flight"] == dict(flightIcao="DAL123", flightIata="DL123")
    assert not ({"text", "data", "station", "details"} & outgoing.keys())
    assert "sensitive" not in repr(outgoing)
    assert "a1b2c3" not in (tmp_path / "airframes-usage.json").read_text()


@pytest.mark.parametrize("code,headers", [
    (429, {"Retry-After": "1800"}),
    (200, {"RateLimit": "minute;a=6;w=15, hour;a=0;w=1800"}),
    (200, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(NOW.timestamp()) + 1800)}),
])
def test_shared_backoff_across_restart_and_both_feeds(service, tmp_path, code, headers):
    obj, get = service
    get.return_value = code, headers, {"data": []}
    assert not obj.poll("DAL123", NOW)
    other = air.AirframesClient(tmp_path)
    assert not other.messages("A1B2C3", NOW + timedelta(minutes=15))
    assert other.status == "backoff" and get.call_count == 1
    get.return_value = 200, {}, []
    assert not other.messages("A1B2C3", NOW + timedelta(minutes=31))
    assert other.status == "ready" and get.call_count == 2


def test_local_quota_resets_by_utc_and_rejects_corruption(service, tmp_path):
    obj, get = service
    obj.poll("DAL123", NOW)
    assert not obj.poll("DAL123", NOW + timedelta(seconds=10)) and get.call_count == 1
    path = tmp_path / "airframes-usage.json"
    ledger = json.loads(path.read_text())
    ledger["hourly"] = 500
    private_json(path, ledger)
    assert not obj.poll("DAL123", NOW + timedelta(seconds=23)) and obj.status == "quota"
    assert obj.poll("DAL123", NOW + timedelta(minutes=1))
    ledger = json.loads(path.read_text())
    assert ledger["daily"] == 2 and ledger["hourly"] == 1
    ledger["daily"] = 5000
    private_json(path, ledger)
    assert not obj.poll("DAL123", NOW + timedelta(minutes=2)) and obj.status == "quota"
    private_json(path, {})
    assert not obj.poll("DAL123", NOW + timedelta(days=2))
    assert get.call_count == 2


def test_errors_and_secrets_stay_private(service, tmp_path, caplog):
    obj, get = service
    get.side_effect = TimeoutError(KEY)
    assert not obj.poll("DAL123", NOW) and obj.status == "unavailable"
    assert KEY not in caplog.text and KEY not in (tmp_path / "airframes-usage.json").read_text()
    get.side_effect = None
    get.return_value = 403, {}, {"message": KEY}
    assert not obj.poll("DAL123", NOW + timedelta(minutes=3))
    assert obj.status == "access denied" and KEY not in caplog.text


def test_http_contract_and_no_redirects(monkeypatch):
    transport = Mock()
    response = Mock(status=302)
    response.getheader.side_effect = lambda key, default: default
    transport.return_value.getresponse.return_value = nullcontext(response)
    monkeypatch.setattr(air, "HTTPSConnection", transport)
    assert air._get("transcripts", {"callsign": "DAL123"}, KEY)[0] == 302
    transport.assert_called_once_with("api.airframes.io", timeout=4)
    transport.return_value.request.assert_called_once_with(
        "GET", "/v1/atc/transcripts?callsign=DAL123",
        headers={"Authorization": "Bearer " + KEY, "Accept": "application/json"})
    assert not response.read1.called
    response.status = 200
    response.read1.side_effect = [b"x" * (air._MAX_BYTES + 1)]
    with pytest.raises(ValueError):
        air._get("messages", {}, KEY)
