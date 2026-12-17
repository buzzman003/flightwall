"""Synthetic directory counts and digital airport weather only."""
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from flightwall import airframes, airframes_airport as airport


NOW = datetime(2026, 12, 17, 23, 55, tzinfo=timezone.utc)
GND = dict(id="airport:KATL:GND:121750", facilityId="airport:KATL", service="GND", status="active",
           liveFeedCount=2, activity={"transmissions24h": 82, "transcribed24h": 40},
           name="untrusted", lat=33.9, receivers=["private"])
TWR = GND | dict(id="airport:KATL:TWR:119500", service="TWR")
ATIS = dict(airport="KATL", type="departure", letter="C", issuedAt="2026-12-17T23:45:00Z",
            available=True, crcOk=True, groundAddress="private",
            text="2345Z\r\nRWY 9L. WIND 090/06KT. 10SM BKN015. <untrusted> PRIVATE DETAILS.")


def _client(*rows):
    client = Mock()
    client._rows.return_value = list(rows)
    return client


def test_live_channels_and_traffic_are_separate_measures():
    client = _client(GND, TWR, GND | dict(id="airport:KATL:GND:121900", liveFeedCount=0),
                     TWR | dict(id="airport:KATL:TWR:254400", band="VHF"),
                     TWR | dict(id="airport:KATL:ATIS:119650", service="ATIS"))
    row = airport.coverage(client, "KATL", NOW)
    client._rows.assert_called_once_with("frequencies", dict(facility_id="airport:KATL", status="active",
                                                             limit=100), NOW)
    assert row == dict(icao="KATL", checked_at=NOW.isoformat(), status="live", ground=1, tower=1,
                       calls_24h=246, captions_24h=120)
    assert airport.clean_coverage(row | {"status": "none", "extra": "private"}) == row
    assert airport.clean_coverage(row | {"tower": True}) is None
    assert airport.clean_coverage(row | {"checked_at": "2026-01-01"}) is None


def test_outage_distinguished_from_inactivity_and_transcription_gaps():
    ground, tower = (row | {"liveFeedCount": 0} for row in (GND, TWR))
    result = airport.coverage(_client(ground, tower), "KATL", NOW)
    assert result["status"] == "none" and result["calls_24h"] == 164
    partial = airport.coverage(_client(ground | dict(activity=None), TWR), "KATL", NOW)
    assert partial["status"] == "partial" and partial["ground"] == 0 and partial["tower"] == 1
    assert partial["calls_24h"] is None and partial["captions_24h"] is None
    for rows in ([], [ground], [tower], [ground, tower, ground], [ground, tower | {"liveFeedCount": False}],
                 [ground, tower | {"facilityId": "airport:KABC"}], [ground, tower | {"status": "retired"}],
                 [ground, tower | {"id": "airport:KABC:TWR:119500"}], [ground, None],
                 [ground, tower | {"liveFeedCount": -1}], [ground, tower | {"liveFeedCount": 0.0}]):
        assert airport.coverage(_client(*rows), "KATL", NOW)["status"] == "unknown"


def test_only_fresh_arrival_and_departure_bulletins_and_no_raw_text():
    combined = ATIS | dict(type="combined", letter=None, issuedAt="2026-12-17T23:42:00Z", text="00000KT CLR")
    client = _client(ATIS, combined, ATIS | dict(type="enroute"),
                     ATIS | dict(airport="KGRR", type="arrival", text="VRB04G12KT 1 1/2SM OVC005"),
                     ATIS | dict(airport="KMIA"))
    result = airport.atis(client, ["KATL", "KGRR", "KATL"], NOW)
    client._rows.assert_called_once_with("atis", dict(airport="KATL,KGRR", hours=2, limit=20), NOW)
    assert result == {
        "KATL": {
            "departure": dict(type="departure", letter="C", issued_at="2026-12-17T23:45:00+00:00",
                              weather="090° 6 kt · 10 SM · BKN 1500 ft"),
            "arrival": dict(type="combined", letter="", issued_at="2026-12-17T23:42:00+00:00",
                            weather="calm · clear")},
        "KGRR": {"arrival": dict(type="arrival", letter="C", issued_at="2026-12-17T23:45:00+00:00",
                                 weather="VRB 4G12 kt · 1 1/2 SM · OVC 500 ft")}}
    record = result["KATL"]["departure"]
    assert airport.clean_atis(record | {"secret": "private"}, NOW) == record
    assert airport.clean_atis(record | {"weather": "RWY 9L"}, NOW) is None
    assert airport.clean_atis(record, NOW+timedelta(minutes=110)) is None


@pytest.mark.parametrize("change", [
    dict(available=False), dict(crcOk=0), dict(crcOk="true"), dict(type=None), dict(text=123),
    dict(letter="X\nZ"), dict(issuedAt="2026-12-17T21:55:00Z"), dict(issuedAt="2026-12-18T00:00:00Z"),
    dict(issuedAt="2026-12-17T23:54:00"), dict(issuedAt=None), dict(text="x"*8193)])
def test_digital_reports_fail_closed(change):
    assert airport.atis(_client(ATIS | change), ["KATL"], NOW) == {}


def test_bad_crc_has_neither_letter_nor_text_and_yields_to_recent_verified_report():
    partial = ATIS | dict(crcOk=False, letter="D", issuedAt="2026-12-17T23:53:00Z", text="21012KT private")
    result = airport.atis(_client(partial), ["KATL"], NOW)["KATL"]["departure"]
    assert result == dict(type="departure", issued_at="2026-12-17T23:53:00+00:00", letter="", weather="",
                          unverified=True)
    assert airport.clean_atis(result | {"weather": "private", "letter": "X"}, NOW) == result
    for rows in ((ATIS, partial), (partial, ATIS)):
        valid = airport.atis(_client(*rows), ["KATL"], NOW)["KATL"]["departure"]
        assert valid["letter"] == "C" and not valid.get("unverified")


def test_no_requests_for_bad_inputs():
    client = _client()
    for value in ("A", "KATL&all=1", None, "atl", "KATL,KGRR", []):
        assert airport.coverage(client, value, NOW) is None
        assert airport.atis(client, ["KATL", value], NOW) == {}
    assert airport.coverage(client, "KATL", NOW.replace(tzinfo=None)) is None
    assert airport.atis(client, ["KATL"]*51, NOW) == {}
    client._rows.assert_not_called()


def test_actual_client_handles_truncation_and_separate_limits(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    key = tmp_path/"airframes.key"
    key.write_bytes(b"af_synthetic_sample")
    key.chmod(0o600)
    client = airframes.AirframesClient(tmp_path)
    transport = Mock(side_effect=[
        (200, {}, {"data": [GND, TWR], "total": 3}),
        (200, {}, {"data": [ATIS]}),
        (200, {}, {"data": [GND, TWR], "total": 2})])
    monkeypatch.setattr(airframes, "_get", transport)
    assert airport.coverage(client, "KATL", NOW)["status"] == "unknown"
    assert client.status == "unavailable"
    assert airport.atis(client, ["KATL"], NOW)["KATL"]["departure"]["letter"] == "C"
    assert airport.coverage(client, "KATL", NOW)["status"] == "unknown"
    assert client.status == "backoff"
    assert airport.coverage(client, "KATL", NOW+timedelta(minutes=3))["status"] == "live"
    assert transport.call_count == 3
    for path in tmp_path.glob("*.json"):
        assert not any(value in path.read_bytes() for value in (b"af_synthetic", b"private", b"untrusted", b"RWY"))
