"""Synthetic Airframes plans, without any scheduled or recorded family legs."""
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
import json

import pytest

from flightwall.airframes_routes import route_plan
from flightwall import airframes


NOW = datetime(2026, 6, 7, 1, 0, tzinfo=timezone.utc)
START = NOW - timedelta(hours=1)
END = NOW + timedelta(hours=2)
ARGS = dict(callsign="DAL123", origin="KATL", destination="KJFK", start=START, end=END, now=NOW)


def plan(version=1, via="ALPHA", lat=35.223456, **updates):
    heard = (START + timedelta(minutes=version or 0)).isoformat()
    row = dict(v=1, id=100+(version or 0), flight_id=111, flight="DAL123", departure="KATL", destination="KJFK",
               first_seen_at=heard, received_at=heard, complete=True, source="fms", kind="active",
               icao="AABBCC", version=version, route_text="DO NOT RETAIN", tail="PRIVATE", element_count=3,
               diff={"added":["SECRET"], "from_version":0},
               elements=[dict(seq=2, type="airport", ident="KJFK", role="arrival",
                              lat=40.64, lon=-73.78, coord_source="airport"),
                         dict(seq=1, type="fix", ident=via, lat=lat, lon=-83, coord_source="navdata"),
                         dict(seq=0, type="airport", ident="KATL", role="departure",
                              lat=33.64, lon=-84.43, coord_source="airport")])
    return row | updates


def lookup(*rows):
    client = Mock()
    client._rows.return_value = list(rows)
    return route_plan(client, **ARGS)


def test_new_plan_compared_to_matching_version_without_any_free_text():
    before, after = plan(), plan(2, "BRAVO", lat=35.8, kind="cleared", source="pdc")
    report = lookup(after, before, after)
    assert report == dict(
        version=2, kind="cleared", at=after["received_at"], changed=True,
        summary="Added BRAVO · Removed ALPHA",
        points=[[33.64, -84.43], [35.8, -83], [40.64, -73.78]],
        previous=[[33.64, -84.43], [35.2235, -83], [40.64, -73.78]])
    assert all(word not in json.dumps(report) for word in ("SECRET", "AABBCC", "PRIVATE", "RETAIN"))


def test_exact_query_is_limited_to_this_leg_even_over_midnight():
    client = Mock()
    client._rows.return_value = []
    assert not route_plan(client, **ARGS)
    expected = dict(flight="DAL123", departure="KATL", destination="KJFK", elements="true",
                    kind="filed,active,cleared", limit=20, since="2026-06-06T22:00:00+00:00",
                    until=NOW.isoformat())
    client._rows.assert_called_once_with("plans", expected, NOW)
    later = END + timedelta(days=1)
    assert not route_plan(client, **(ARGS | dict(now=later)))
    assert client._rows.call_args.args[1]["until"] == (END + timedelta(hours=2)).isoformat()


@pytest.mark.parametrize("args", [
    dict(callsign=None), dict(callsign="DAL1234&tail="), dict(origin="ATL"), dict(destination="KATL"),
    dict(start=START.replace(tzinfo=None)), dict(end=START), dict(now=START-timedelta(hours=3)),
])
def test_invalid_leg_never_queries(args):
    client = Mock()
    assert route_plan(client, **(ARGS | args)) == {}
    client._rows.assert_not_called()


@pytest.mark.parametrize("changes", [
    dict(flight="DAL1234"), dict(flight="DAL123A"), dict(flight=None), dict(departure="KJFK"),
    dict(destination="KSEA"), dict(flight_id=False), dict(flight_id=None), dict(icao=[]),
    dict(kind="predicted"), dict(kind="requested"), dict(kind="logon"), dict(kind=[]),
    dict(source="adsc"), dict(source="cm_logon"), dict(version=None), dict(version=True),
    dict(version=0), dict(v=True), dict(v=2), dict(received_at="yesterday"),
    dict(received_at=NOW.replace(tzinfo=None).isoformat()),
    dict(received_at=(NOW+timedelta(seconds=1)).isoformat()),
    dict(first_seen_at=(START-timedelta(days=1)).isoformat()),
    dict(first_seen_at=None), dict(complete=False), dict(elements=[{}]), dict(element_count=4),
])
def test_unmatched_or_incomplete_data_never_fills_in_a_route(changes):
    assert not lookup(plan(**changes))


def test_ambiguous_plans_do_not_fall_back_to_previous_versions():
    for other in (plan(2, flight_id=222), plan(2, icao="ABCD01"), plan(2, complete=False),
                  plan(1, "OTHER"), plan(2, received_at=START.isoformat())):
        assert not lookup(plan(), other)
    assert not lookup(plan(), plan(2, lat=float("nan")))


def test_requests_gaps_and_repeated_versions_never_imply_changes():
    for rows in [(plan(), plan(2, "OTHER", kind="requested")),
                 (plan(3), plan(1, "OTHER")), (plan(), plan(2)), (plan(), plan())]:
        item = lookup(*rows)
        assert item["summary"] == "Via ALPHA"
        assert not item["changed"] and not item["previous"]


def test_omit_unknown_and_alternate_positions_and_reject_discontinuities():
    row = plan(via="free text")
    row["elements"][1]["coord_source"] = "learned"
    row["elements"].append(dict(seq=3, type="fix", ident="OTHER", lon=4., lat=50.,
                                role="alternate", coord_source="message"))
    row["element_count"] = 4
    report = lookup(row)
    assert report["points"] == [[33.64, -84.43], [40.64, -73.78]]
    assert report["summary"] == "2 mapped route points"
    row["elements"][1]["type"] = "discontinuity"
    assert not lookup(row)
    row["elements"][1] = dict(row["elements"][0])
    assert not lookup(row)


def test_bound_schematic_and_preserve_endpoints():
    elements = [dict(seq=i, type="coordinate", ident="", coord_source="message", lat=-5+i/10., lon=87.)
                for i in range(159)]
    report = lookup(plan(elements=elements, element_count=len(elements)))
    assert len(report["points"]) == 96
    assert report["points"][0] == [-5, 87] and report["points"][-1] == [10.8, 87]


def test_shared_api_worker_no_partial_pages_or_persisted_provider_rows(tmp_path, monkeypatch):
    client = airframes.AirframesClient(tmp_path)
    monkeypatch.setattr(client, "_key", lambda: "af_synthetic")
    get = Mock(return_value=(200, {}, dict(plans=[plan()], has_more=False)))
    monkeypatch.setattr(airframes, "_get", get)
    assert route_plan(client, **ARGS) == lookup(plan())
    assert get.call_args.args[0] == "plans" and airframes._ROUTES["plans"] == "/v1/route-plans"
    assert not route_plan(client, **ARGS) and get.call_count == 1
    get.return_value = (200, {}, dict(plans=[plan()], has_more=True))
    assert not route_plan(client, **(ARGS | dict(now=NOW+timedelta(minutes=5))))
    assert get.call_count == 2 and client.status == "unavailable"
    for path in tmp_path.glob("*.json"):
        data = path.read_text()
        assert not any(ident in data for ident in ("AABBCC", "ALPHA", "PRIVATE", "DAL123", "KATL", "KJFK"))
