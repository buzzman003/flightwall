"""End-to-end route selection without real aircraft, network or home locations."""
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from flightwall import airframes, feeds
from flightwall.config import DEFAULTS
from flightwall.flight_alerts import fresh_nearby_route


NOW = datetime(2026, 12, 17, 17, tzinfo=timezone.utc)
CONFIG = DEFAULTS | dict(demo=False, nearby_enabled=True, nearby_enrichment_enabled=True,
                         home_latitude=40.11, home_longitude=-75.21, nearby_radius_miles=5,
                         flightaware_enabled=True, timezone="UTC")
PLANE = dict(hex="a1b2c3", callsign="DAL123", registration="N123AB", latitude=40.12, longitude=-75.21,
             source="ADSB.lol", observed_at=NOW.isoformat(), distance_miles=1.0)
POINT = dict(timestamp=int(NOW.timestamp() * 1000), type="observed", lat=40.12, lon=-75.21)
REPORT = dict(hex="A1B2C3", tail="N123AB", flightIcao="DAL123", departure="KATL", arrival="PHL",
              status="active", phase="airborne", position=POINT)


@pytest.mark.parametrize("change", [
    dict(hex="c1b2c3"), dict(tail="N123AC"), dict(flightIcao="DAL321"), dict(flightIcao=None),
    dict(status="cancelled"), dict(phase="on-ground"), dict(phase="diverted"),
    dict(departure="ZZZZ"), dict(departure="Unknown"), dict(arrival=None), dict(arrival="KATL"),
    dict(position=None), dict(position=POINT | dict(lat=True)), dict(position=POINT | dict(lat=39)),
    dict(position=POINT | dict(type="predicted")), dict(position=POINT | dict(timestamp=None)),
    dict(position=POINT | dict(timestamp=NOW.timestamp()-301)),
    dict(position=POINT | dict(timestamp=NOW.timestamp()+1)),
])
def test_reject_wrong_identity_position_or_incomplete_pair(change):
    assert feeds._airframes_route(PLANE, [REPORT | change], NOW) is None


def test_second_identity_is_mandatory_and_unambiguous():
    assert not feeds._airframes_route(PLANE, [REPORT, REPORT | dict(arrival="MIA")], NOW)
    tail = PLANE | dict(callsign=None)
    assert not feeds._airframes_route(tail, [REPORT], NOW)
    assert feeds._airframes_route(tail, [REPORT | dict(flightIcao=None)], NOW)["origin"] == "KATL"
    for address in ("~a1b2c3", "ffffff", "000000"):
        assert not feeds._airframes_route(PLANE | dict(hex=address), [REPORT | dict(hex=address)], NOW)


def test_bound_route_expires_without_retaining_provider_payload():
    fix = POINT | dict(timestamp=NOW.timestamp()-220, lat=39.9)
    route = feeds._airframes_route(PLANE, [REPORT | dict(position=fix, internal="private")], NOW)
    assert route["source"] == "Airframes.io" and route["destination"] == "PHL"
    assert not set(route) & {"internal", "position", "actual_off", "provider_flight_id"}
    row = PLANE | dict(route=route)
    assert fresh_nearby_route(row, NOW+timedelta(seconds=80)) == route
    assert not fresh_nearby_route(row, NOW+timedelta(seconds=81))
    assert not fresh_nearby_route(row | dict(callsign="DAL456"), NOW)
    assert not fresh_nearby_route(row | dict(registration="N123AC"), NOW)
    assert not fresh_nearby_route(row | dict(source="unknown"), NOW)
    assert not fresh_nearby_route(row | dict(observed_at=(NOW-timedelta(seconds=121)).isoformat()), NOW)


@pytest.fixture
def wall(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    for file in ("airframes.key", "flightaware.key"):
        key = tmp_path / file
        key.write_text("af_synthetic_for_tests")
        key.chmod(0o600)
    feed = feeds.FlightFeeds(tmp_path, nearby_view_active=lambda: True)
    query = (40.11, -75.21, 5)
    feed._nearby_completed = query, [PLANE]
    feed.nearby = [PLANE]
    feed._nearby_receipt = query, NOW, True
    feed._flightaware = Mock(return_value={"flights": []})
    remote = Mock(return_value=(200, {}, [REPORT]))
    monkeypatch.setattr(airframes, "_get", remote)
    monkeypatch.setattr(feeds, "utcnow", lambda: NOW + timedelta(seconds=1))
    return feed, remote


def test_one_coarse_request_avoids_metered_lookup_and_survives_empty_budget(wall, tmp_path):
    feed, remote = wall
    for _ in range(2):
        feed._poll_nearby_routes(CONFIG, NOW, visible=True)
    assert remote.call_count == 1 and remote.call_args.args[1] == dict(
        lat=40, lon=-75, withPosition="true", radiusNm=110, limit=500)
    feed._flightaware.assert_not_called()
    now = NOW + timedelta(seconds=2)
    for cfg in (CONFIG, CONFIG | dict(flightaware_enabled=False, nearby_enrichment_monthly_limit_usd=0)):
        assert feed.nearby_for_config(cfg, now)[0]["route"]["origin"] == "KATL"
    assert not feed.nearby_for_config(CONFIG | dict(home_latitude=40.12), now)
    for change in (dict(nearby_enrichment_enabled=False), dict(guest_mode=True)):
        assert "route" not in feed.nearby_for_config(CONFIG | change, now)[0]
    (tmp_path / "airframes.key").unlink()
    assert "route" not in feed.nearby_for_config(CONFIG, now)[0]


def test_outer_rows_enriched_without_any_metered_call(wall):
    feed, _ = wall
    query = feed._nearby_completed[0]
    feed.nearby = []
    feed._nearby_completed = query, []
    feed._nearby_outer_completed = query, [PLANE | dict(distance_miles=7)]
    feed._poll_nearby_routes(CONFIG, NOW, visible=True)
    assert feed.nearby_outer_for_config(CONFIG, NOW+timedelta(seconds=2))[0]["route"]["origin"] == "KATL"
    feed._flightaware.assert_not_called()


@pytest.mark.parametrize("reply", [(403, {}, []), (200, {}, []), (200, {}, [REPORT | dict(arrival=None)])])
def test_provider_miss_preserves_existing_inner_fallback(wall, reply):
    feed, remote = wall
    remote.return_value = reply
    feed._poll_nearby_routes(CONFIG, NOW, visible=True)
    feed._flightaware.assert_called_once()
    assert feed._flightaware.call_args.kwargs == {"purpose": "nearby"}


def test_no_query_for_lease_loss_sleep_quiet_hours_away_or_opt_out(wall, monkeypatch):
    feed, remote = wall
    for change in (dict(nearby_enrichment_enabled=False), dict(demo=True), dict(guest_mode=True),
                   dict(nearby_enabled=False)):
        feed._poll_nearby_routes(CONFIG | change, NOW, visible=True)
    feed._poll_nearby_routes(CONFIG, NOW, visible=False)
    feed._nearby_view_active = lambda: False
    feed._poll_nearby_routes(CONFIG, NOW, visible=True)
    feed._nearby_view_active = lambda: True
    feed._poll_nearby_routes(CONFIG | dict(timezone="Asia/Tokyo", flightaware_quiet_hours_enabled=True),
                             NOW, visible=True)
    monkeypatch.setattr(feed, "paid_paused", lambda *_: True)
    feed._poll_nearby_routes(CONFIG, NOW, visible=True)
    remote.assert_not_called()
    feed._flightaware.assert_not_called()


def test_lease_ending_during_fetch_prevents_fallback_and_publication(wall):
    feed, remote = wall
    feed._nearby_view_active = Mock(side_effect=[True, False, False])
    feed._poll_nearby_routes(CONFIG, NOW, visible=True)
    assert remote.call_count == 1
    assert "route" not in feed.nearby_for_config(CONFIG, NOW+timedelta(seconds=2))[0]
    feed._flightaware.assert_not_called()
