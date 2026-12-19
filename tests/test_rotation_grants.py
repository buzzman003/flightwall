"""Synthetic, offline coverage of the rotation opt-ins and renewal."""
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import Mock, patch

import pytest

from flightwall import airframes_listen as af, broadcastify_radio as bc
from flightwall import rotation_grants as grants
from flightwall.config import DEFAULTS, private_json
from flightwall.feeds import FlightFeeds, PRICING_CHECKED, PRICING_MAX_AGE_DAYS


START = datetime(2027, 1, 4, 11, 10, tzinfo=timezone.utc)
ZONE = "America/Chicago"
CONFIG = DEFAULTS | dict(demo=False, airline="DL", sleep_enabled=True,
                         timezone=ZONE, flightaware_enabled=True)


def token(start=START, number="DAL123"):
    return grants.leg_id(number, "ATL", "SEA", start.isoformat())


def grant():
    other = START + timedelta(days=10)
    return dict(schema=2, timezone=ZONE,
                legs={token(): int(START.timestamp()), token(other): int(other.timestamp())})


def state(now):
    flight = dict(id="test", origin="ATL", destination="SEA", number="DL123", deadhead=False,
                  start=START.isoformat(), end=(START + timedelta(hours=5)).isoformat())
    return dict(snapshot=dict(flights=[flight], last_sync=now.isoformat(), demo=False))


@pytest.mark.parametrize("offset,expected", [(-3601, False), (-3600, True), (-1, True),
                                             (0, True), (2999, True), (3000, False), (86400, False)])
def test_wake_window_hands_back_to_daytime(tmp_path, offset, expected):
    now = START + timedelta(seconds=offset)
    private_json(tmp_path / grants.WAKE_FILE, grant())
    wake = grants.FlightWake(tmp_path)
    assert wake.due(CONFIG, now) is expected
    assert wake.active(state(now), CONFIG, now) is expected


@pytest.mark.parametrize("offline", [False, True])
def test_first_early_frame_reloads_full_roster(tmp_path, monkeypatch, offline):
    from test_display_transitions import gui
    private_json(tmp_path / grants.WAKE_FILE, grant())
    before = START - timedelta(seconds=3603)
    heartbeat = Mock(return_value={"idle_only": True, "config": {"sleep_enabled": True}})
    run = gui(monkeypatch, [[], [], []], times=[0, 2.75, 3], wall_start=before,
              status=state(before) | {"config": CONFIG}, data_dir=tmp_path,
              idle_read=heartbeat, fail_fetch=offline)
    heartbeat.assert_called_once()
    assert run.frames[0].getbbox() is None
    assert len(run.states) == (0 if offline else 1)


@pytest.mark.parametrize("condition", ["demo", "guest", "wrong_leg", "deadhead", "cancelled",
                                       "removed", "failed", "stale", "different_zone", "provider_cancel"])
def test_wake_is_not_authority_to_show_unverified_flights(tmp_path, condition):
    private_json(tmp_path / grants.WAKE_FILE, grant())
    config = CONFIG.copy()
    current = state(START)
    snapshot = current["snapshot"]
    row = snapshot["flights"][0]
    if condition == "demo":
        config["demo"] = True
    elif condition == "guest":
        config["guest_mode"] = True
    elif condition == "wrong_leg":
        row["destination"] = "JFK"
    elif condition in ("deadhead", "cancelled"):
        row[condition] = True
    elif condition == "removed":
        snapshot["flights"].clear()
    elif condition == "failed":
        snapshot["error"] = "offline"
    elif condition == "stale":
        snapshot["last_sync"] = (START - timedelta(days=1)).isoformat()
    elif condition == "different_zone":
        config["timezone"] = "America/Denver"
    elif condition == "provider_cancel":
        current["operating_status"] = dict(flight_id="test", cancelled=True)
    assert not grants.FlightWake(tmp_path).active(current, config, START)


def test_rotation_audio_exact_leg_and_independent_revocation(tmp_path):
    for name in (af.OPT_IN, bc.GRANT):
        private_json(tmp_path / name, grant())
    for start in (START, START + timedelta(days=10)):
        key, dep = token(start), start.isoformat()
        assert bc.granted(tmp_path, key, dep, start)
        assert af._permitted(tmp_path, dep, start, key)
        assert not af._permitted(tmp_path, dep, start)
        assert bc._reserve(tmp_path, key, polls=1)
        for wrong, when in [(token(start, "DAL456"), start), (key, start + timedelta(days=1))]:
            assert not af._permitted(tmp_path, dep, when, wrong)
            assert not bc.granted(tmp_path, wrong, dep, when)
    assert len(json.loads((tmp_path / bc.USAGE).read_text())) == 2
    (tmp_path / af.OPT_IN).unlink()
    assert not af._permitted(tmp_path, START.isoformat(), START, token())
    assert bc.granted(tmp_path, token(), START.isoformat(), START)


def test_invalid_rotation_metadata(tmp_path):
    for data in (grant() | {"schema": True}, grant() | {"timezone": "../bad"},
                 grant() | {"legs": {token(): True}}, grant() | {"extra": 1}, {}):
        assert not grants.permits(data, token(), START.isoformat(), START)
    assert not grants.permits(grant(), token(), (START + timedelta(minutes=1)).isoformat(), START)


EARLY = CONFIG | dict(flightaware_household_gate_tracking_enabled=True, flightaware_quiet_hours_enabled=True)


def test_early_tracking_uses_only_separate_bounded_private_grant(tmp_path):
    flight = state(START)["snapshot"]["flights"][0]
    for name in (grants.WAKE_FILE, bc.GRANT, af.OPT_IN):
        private_json(tmp_path / name, grant())
    assert not grants.early_tracking(tmp_path, EARLY, flight, START)
    path = tmp_path / grants.EARLY_TRACKING_FILE
    private_json(path, grant())
    for offset, allowed in ((-3601, False), (-3600, True), (0, True), (21599, True), (21600, False)):
        assert grants.early_tracking(tmp_path, EARLY, flight, START + timedelta(seconds=offset)) is allowed
    for changes in ({"demo": True}, {"guest_mode": True}, {"flightaware_enabled": False},
                    {"timezone": "America/Denver"}, {"flightaware_household_gate_tracking_enabled": False}):
        assert not grants.early_tracking(tmp_path, EARLY | changes, flight, START)
    for changes in ({"id": ""}, {"origin": "JFK"}, {"destination": "JFK"}, {"number": "DL124"},
                    {"deadhead": None}, {"deadhead": True}, {"diverted": True}, {"cancelled": True},
                    {"start": (START + timedelta(seconds=1)).isoformat()}, {"end": START.isoformat()}):
        assert not grants.early_tracking(tmp_path, EARLY, flight | changes, START)
    for invalid in ([], grant() | {"schema": 1}, grant() | {"legs": {token(): int(START.timestamp())+1}}):
        private_json(path, invalid)
        assert not grants.early_tracking(tmp_path, EARLY, flight, START)


def test_early_tracking_fresh_operating_status_at_gate_and_revocation(tmp_path):
    private_json(tmp_path / grants.EARLY_TRACKING_FILE, grant())
    (tmp_path / "flightaware.key").write_text("fixture")
    feed = FlightFeeds(tmp_path)
    now = START - timedelta(minutes=59)
    flight = state(now)["snapshot"]["flights"][0]
    result = dict(flights=[dict(ident_iata="DL123", fa_flight_id="flight-123",
                               origin=dict(code_iata="ATL"), destination=dict(code_iata="SEA"),
                               scheduled_out=flight["start"], scheduled_in=flight["end"])])
    with patch("flightwall.feeds.utcnow", return_value=now), patch(
            "flightwall.feeds.request_json", return_value=result) as get:
        feed.poll(EARLY, flight, arrival_allowed=False)
        get.assert_not_called()
        feed.poll(EARLY, flight, arrival_allowed=True)
        get.assert_called_once()
        status = feed.operating_status_for_config(EARLY, flight, now)
        assert status["status"] == "fresh" and status["provider_flight_id"] == "flight-123"
        (tmp_path / grants.EARLY_TRACKING_FILE).unlink()
        assert feed.operating_status_for_config(EARLY, flight, now)["status"] == "paused_quiet_hours"


def test_renewed_nominal_rates_preserve_december_spending(tmp_path):
    feed = FlightFeeds(tmp_path)
    now = datetime.combine(PRICING_CHECKED, datetime.min.time(), timezone.utc) + timedelta(hours=18)
    path = tmp_path / "flightaware-usage.json"
    private_json(path, dict(schema_version=2, day=str(now.date()), month=now.strftime("%Y-%m"),
                            count=2, reserved_milliusd=15, pricing_checked="2026-10-31",
                            nearby_day_count=1, nearby_reserved_milliusd=5))
    with patch("flightwall.feeds.utcnow", return_value=now):
        feed._allow_paid_request(CONFIG, "/flights/DAL123?max_pages=1")
        feed._allow_paid_request(CONFIG, "/flights/test/position")
    after = json.loads(path.read_text())
    assert after["reserved_milliusd"] == 30 and after["count"] == 4
    assert after["nearby_reserved_milliusd"] == 5
    assert after["pricing_checked"] == PRICING_CHECKED.isoformat()
    assert PRICING_CHECKED + timedelta(days=PRICING_MAX_AGE_DAYS) >= START.date() + timedelta(days=27)
