"""Synthetic Airframes route candidates, privacy and shared request budgets."""
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import Mock

import pytest

from flightwall import airframes as air
from flightwall.config import private_json


NOW = datetime(2026, 12, 17, 23, 59, 30, 700000, tzinfo=timezone.utc)
REGION = (40, -75, 110)
KEY = "af_synthetic_for_tests"
ROUTE = dict(hex="a1b2c3", flightIcao="DAL123", tail="N12345", departure="KATL", arrival="KPHL",
             phase="descent", status="active", lastSeenAt=NOW.isoformat(),
             position=dict(lat=40.1234, lon=-75.1234, alt=7000, type="observed",
                           timestamp=int(NOW.timestamp() * 1000)))


@pytest.fixture
def service(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    path = tmp_path / "airframes.key"
    path.write_text(KEY, encoding="ascii")
    path.chmod(0o600)
    get = Mock(return_value=(200, {}, [ROUTE]))
    monkeypatch.setattr(air, "_get", get)
    return air.AirframesClient(tmp_path), get


def test_only_regional_query_and_transient_scalar_route_candidates(service, tmp_path):
    client, get = service
    row = dict(ROUTE, position=dict(ROUTE["position"], source="private"), airline="private",
               station=dict(id=42), messages=["private"])
    get.return_value = 200, {}, [
        row, None, dict(row, position=None), dict(row, position=dict(lat=float("nan"))),
        dict(row, departure={"private": 1}), dict(row, phase=["private"]),
        dict(row, status="x" * 49), dict(row, hex="a1b2c3\n"),
    ]
    assert client.nearby(*REGION, NOW) == [ROUTE]
    assert client.status == "ready"
    assert air._ROUTES["nearby"] == "/v1/flights/live"
    get.assert_called_once_with("nearby", dict(lat=40, lon=-75, radiusNm=110,
                                              withPosition="true", limit=500), KEY)
    ledger = json.loads((tmp_path / "airframes-usage.json").read_text())
    stamp = int(NOW.timestamp())
    assert ledger == dict(day=stamp // 86400, hour=stamp // 3600, daily=1, hourly=1,
                          blocked=0, transcripts=0, messages=0)
    assert json.loads((tmp_path / "airframes-nearby-retry.json").read_text()) == NOW.timestamp() + 90


def test_no_exact_pin_or_implicit_activation(service, tmp_path):
    client, get = service
    for region in ((40.001, -75, 110), (40, -75.001, 110), (True, -75, 110),
                   (-90, 120, 110), (40, 181, 110), (40, -75, 89), (40, -75, 151),
                   (40, -75, "110"), (40, -75, 110.001)):
        assert not client.nearby(*region, NOW)
    assert not client.nearby(*REGION, NOW.replace(tzinfo=None))
    assert client.status == "invalid region"
    (tmp_path / "airframes.key").unlink()
    assert not client.nearby(*REGION, NOW) and client.status == "disabled"
    get.assert_not_called()
    assert not list(tmp_path.glob("*.json"))


def test_cooldown_survives_restart_midnight_and_other_feeds(service, tmp_path):
    client, get = service
    assert client.nearby(*REGION, NOW)
    other = air.AirframesClient(tmp_path)
    get.return_value = 200, {}, dict(data=[])
    other.poll("DAL123", NOW)
    assert other.status == "ready"
    get.return_value = 200, {}, []
    other.messages("A1B2C3", NOW)
    assert other.status == "ready"
    assert not other.nearby(*REGION, NOW + timedelta(seconds=89.9))
    assert other.status == "backoff" and get.call_count == 3
    get.return_value = 200, {}, [ROUTE]
    assert other.nearby(*REGION, NOW + timedelta(seconds=90)) == [ROUTE]
    ledger = json.loads((tmp_path / "airframes-usage.json").read_text())
    assert ledger["hourly"] == ledger["daily"] == 1


@pytest.mark.parametrize("key,count", [("daily", 4040), ("hourly", 260)])
def test_nearby_yields_to_operating_flights(service, tmp_path, key, count):
    client, get = service
    start = NOW.replace(minute=0, second=0, microsecond=0)
    ledger = air._usage(tmp_path, int(start.timestamp()))
    ledger[key] = count
    private_json(tmp_path / "airframes-usage.json", ledger)
    assert not client.nearby(*REGION, start) and client.status == "quota"
    get.assert_not_called()
    get.return_value = 200, {}, dict(data=[])
    client.poll("DAL123", NOW)
    assert client.status == "ready" and get.call_count == 1


@pytest.mark.parametrize("error", [403, 500, 200, None])
def test_endpoint_failures_are_local_and_reserved_before_network(service, tmp_path, error):
    client, get = service
    if error is None:
        get.side_effect = TimeoutError
    else:
        get.return_value = error, {}, [ROUTE] * 501
    assert not client.nearby(*REGION, NOW)
    get.side_effect = None
    get.return_value = 200, {}, []
    other = air.AirframesClient(tmp_path)
    assert not other.nearby(*REGION, NOW + timedelta(seconds=110))
    assert other.status == "backoff" and get.call_count == 1
    other.messages("A1B2C3", NOW + timedelta(seconds=110))
    assert other.status == "ready" and get.call_count == 2


def test_429_blocks_every_consumer(service, tmp_path):
    client, get = service
    get.return_value = 429, {"Retry-After": "300"}, None
    assert not client.nearby(*REGION, NOW)
    other = air.AirframesClient(tmp_path)
    assert not other.messages("A1B2C3", NOW + timedelta(seconds=120))
    assert other.status == "backoff" and get.call_count == 1


def test_malformed_cooldown_does_not_block_primary_feeds(service, tmp_path):
    client, get = service
    private_json(tmp_path / "airframes-nearby-retry.json", False)
    assert not client.nearby(*REGION, NOW) and client.status == "unavailable"
    get.assert_not_called()
    get.return_value = 200, {}, dict(data=[])
    client.poll("DAL123", NOW)
    assert client.status == "ready"
