"""Operating flight cadence against a scripted provider and real local quotas."""
from datetime import date, datetime, timedelta, timezone
import json
from unittest.mock import patch
from urllib.error import HTTPError

import pytest

from flightwall.arrival import arrival_stage
from flightwall.config import DEFAULTS
from flightwall.feeds import FlightFeeds


NOW = datetime(2026, 11, 4, 18, tzinfo=timezone.utc)
FLIGHT = {"id": "crew-leg", "number": "DL123", "origin": "VPS", "destination": "ATL",
          "start": "2026-11-04T17:00:00Z", "end": "2026-11-04T18:10:00Z", "deadhead": False}


def at(t):
    return NOW + timedelta(seconds=t)


def report(**overrides):
    return {"flights": [{"fa_flight_id": "leg-123", "ident_iata": FLIGHT["number"],
                         "origin": {"code_iata": "VPS"}, "destination": {"code_iata": "ATL"},
                         "scheduled_out": FLIGHT["start"], "scheduled_in": FLIGHT["end"],
                         "actual_out": FLIGHT["start"], "actual_off": "2026-11-04T17:08:00Z", **overrides}]}


def position(t, **overrides):
    # Provider altitude units are hundreds of feet. 6,000 is below
    # 5,000 above ATL (field elevation 1,026), 6,100 is above.
    return {"fa_flight_id": "leg-123", "last_position": {
        "timestamp": at(t).isoformat(), "latitude": 33.6495, "longitude": -84.7,
        "altitude": 60, "groundspeed": 170, "heading": 90, **overrides}}


def ground(t, **changes):
    return position(t, **({"longitude": -84.425, "altitude": 10, "groundspeed": 24} | changes))


@pytest.fixture
def provider(tmp_path):
    (tmp_path / "flightaware.key").write_text("test-only")
    feed = FlightFeeds(tmp_path)
    config = DEFAULTS | {"demo": False, "airline": "DL", "flightaware_enabled": True,
                         "flightaware_household_gate_tracking_enabled": True,
                         "flightaware_poll_seconds": 120, "nearby_enabled": False}

    def poll(t, *responses, selected=FLIGHT, allowed=True):
        with (patch("flightwall.feeds.utcnow", return_value=at(t)),
              patch("flightwall.feeds.time.monotonic", return_value=1000 + t),
              patch("flightwall.feeds.request_json", side_effect=responses) as request):
            feed.poll(config, selected, arrival_allowed=allowed)
        return ["position" if call.args[0].endswith("/position") else "status"
                for call in request.call_args_list]

    return feed, config, poll


def test_normal_cadence_then_fifteen_second_positions_and_independent_status(provider, tmp_path):
    feed, config, poll = provider
    assert poll(0, report(), position(0, altitude=61)) == ["status", "position"]
    assert poll(119) == []
    assert poll(120, report()) == ["status"]
    assert poll(239) == []
    assert poll(240, position(240)) == ["position"]
    assert poll(254) == []
    assert poll(255, report(), position(255)) == ["status", "position"]
    assert poll(269) == []
    assert poll(270, position(270)) == ["position"]
    assert poll(285, report(), position(285, altitude=64)) == ["status", "position"]
    assert poll(300) == []  # A go-around above the threshold restores normal polling.
    assert poll(404) == []
    assert poll(405, report()) == ["status"]
    ledger = json.loads((tmp_path / "flightaware-usage.json").read_text())
    assert ledger["count"] == 10 and ledger["reserved_milliusd"] == 75
    assert ledger["nearby_day_count"] == 0 and config["flightaware_poll_seconds"] == 120


def test_rollout_ends_at_a_slow_fix_outside_the_runway_then_gate_status_only(provider):
    feed, _, poll = provider
    assert poll(0, report(), position(0)) == ["status", "position"]
    assert poll(15, position(15)) == ["position"]
    landed = report(actual_on=at(29).isoformat())
    assert poll(30, landed, ground(30)) == ["status", "position"]
    assert arrival_stage(FLIGHT, feed.operating_status, feed.live, at(30)) == "rollout"
    assert poll(45, ground(45, latitude=33.641)) == ["position"]
    assert arrival_stage(FLIGHT, feed.operating_status, feed.live, at(45)) == "clear"
    assert poll(60) == []
    assert poll(164) == []
    assert poll(165, report(actual_on=at(29).isoformat(), actual_in=at(160).isoformat())) == ["status"]
    assert feed.live is None and feed.operating_status["phase"] == "at_gate"
    assert poll(500) == []


def test_matched_poll_to_tv_handoff_uses_the_same_arrival_phase(provider):
    from flightwall.display import RotationCursor
    from flightwall.flight_scene_data import flight_scene
    from flightwall.household_policy import build_rotation

    feed, config, poll = provider
    cursor = None
    for t, replies, expected in (
            (0, (report(), position(0)), "approach"),
            (15, (position(15, altitude=25),), "approach"),
            (30, (report(actual_on=at(29).isoformat()), ground(30)), "rollout"),
            (45, (ground(45, latitude=33.641),), "taxi_in"),
            (165, (report(actual_on=at(29).isoformat(), actual_in=at(160).isoformat()),), "gate_in"),
            (460, (), "gate_in"), (1059, (), "gate_in"), (1060, (), None)):
        poll(t, *replies)
        state = {"snapshot": {"flights": [FLIGHT], "demo": False, "last_sync": at(t).isoformat()},
                 "config": config, "operating_flight": FLIGHT, "operating_live": feed.live,
                 "operating_status": feed.operating_status_for_config(config, FLIGHT, at(t))}
        entries = build_rotation(state, config, at(t))
        cursor = cursor or RotationCursor(entries, 0)
        slot = cursor.tick(entries, t)
        scene = flight_scene(state, at(t)) or {}
        assert scene.get("arrival_stage", scene.get("phase")) == expected
        assert slot["view"] == ("flight_scene" if expected else "buzz_board")
        assert bool(slot.get("arrival_hold")) == bool(expected)


def test_rollout_has_a_hard_time_limit_even_if_position_never_leaves_airstrip(provider):
    feed, _, poll = provider
    poll(0, report(), position(0))
    landed = report(actual_on=at(30).isoformat())
    for t in range(30, 210, 15):
        if t % 30:
            assert poll(t, ground(t)) == ["position"]
        else:
            assert poll(t, landed, ground(t)) == ["status", "position"]
    assert poll(210) == []
    assert poll(315, landed) == ["status"]
    assert feed.live is None


def test_early_status_refresh_cannot_restart_the_fallback_after_a_clear_fix(provider):
    feed, config, poll = provider
    config["flightaware_poll_seconds"] = 60
    poll(0, report(), position(0))
    landed = report(actual_on=at(29).isoformat())
    assert poll(30, landed, ground(30, latitude=33.641)) == ["status", "position"]
    assert poll(90, landed) == ["status"]
    assert feed.live["observed_at"] == at(30).isoformat()
    assert arrival_stage(FLIGHT, feed.operating_status, feed.live, at(90)) == "clear"
    assert poll(105) == []


def test_phase_correction_discards_old_ground_fix_and_returns_to_normal_rate(provider):
    feed, _, poll = provider
    poll(0, report(), position(0))
    poll(30, report(actual_on=at(29).isoformat()), ground(30))
    assert poll(60, report()) == ["status"]
    assert feed.live is None and feed.operating_status["phase"] == "airborne"
    assert poll(75) == []
    assert poll(180, position(180, altitude=90)) == ["position"]


def test_out_of_order_fixes_cannot_restart_accelerated_polling(provider):
    feed, _, poll = provider
    poll(0, report(), position(0))
    assert poll(15, ground(-5, latitude=33.641)) == ["position"]
    assert feed.live is None
    assert poll(30) == []


@pytest.mark.parametrize("missing", [
    {}, HTTPError("https://invalid.example", 404, "private", {}, None),
    {"last_position": {"timestamp": "bad"}}, ground(30) | {"fa_flight_id": "different-leg"},
])
def test_missing_surface_data_keeps_touchdown_and_stops_position_requests(provider, missing):
    feed, _, poll = provider
    poll(0, report(), position(0))
    landed = report(actual_on=at(25).isoformat())
    assert poll(30, landed, missing) == ["status", "position"]
    assert feed.live is None and "private" not in (feed.error or "")
    assert feed.operating_status["status"] == "fresh" and feed.operating_status["phase"] == "landed"
    assert poll(45) == []
    assert poll(150, landed) == ["status"]


@pytest.mark.parametrize("change", [
    {"guest_mode": True}, {"flight_scene_visible": False},
    {"buzz_board_visible": False}, {"flight_cards_visible": False},
])
def test_disabled_or_private_cards_never_speed_up_spending(provider, change):
    _, config, poll = provider
    poll(0, report(), position(0))
    assert poll(15, allowed=False) == []  # Stale roster
    config.update(change)
    assert poll(30) == []
    assert poll(120, report()) == ["status"]


@pytest.mark.parametrize("status,fix", [
    (report(actual_off=None), position(0)), (report(), position(0, altitude=None)),
    (report(), position(0, latitude=30.483, longitude=-86.525, altitude=17)),
    (report(), position(-110)), (report(diverted=True), position(0)),
])
def test_departure_missing_altitude_stale_or_diverted_keeps_the_normal_rate(provider, status, fix):
    _, _, poll = provider
    poll(0, status, fix)
    assert poll(15) == []
    assert poll(120, status) == ["status"]


@pytest.mark.parametrize("limit", [{"flightaware_daily_limit": 4}, {"flightaware_monthly_limit_usd": .03}])
def test_no_second_request_after_final_status_consumes_the_budget(provider, limit):
    feed, config, poll = provider
    config.update(limit)
    assert poll(0, report(), position(0)) == ["status", "position"]
    assert poll(15, position(15)) == ["position"]
    assert poll(30, report()) == ["status"]
    assert feed.operating_status["reason"] in ("daily_limit", "monthly_limit")
    assert poll(45) == []


def test_expired_pricing_blocks_accelerated_requests_before_reserving(provider, tmp_path):
    feed, _, poll = provider
    poll(0, report(), position(0))
    before = (tmp_path / "flightaware-usage.json").read_bytes()
    with patch("flightwall.feeds.PRICING_CHECKED", date(2025, 11, 4)):
        assert poll(15) == []
    assert feed.operating_status["reason"] == "pricing_expired"
    assert (tmp_path / "flightaware-usage.json").read_bytes() == before
    assert poll(30) == []


def test_accelerated_status_check_cannot_switch_to_another_flight_or_buy_its_position(provider):
    feed, config, poll = provider
    config["flightaware_household_gate_tracking_enabled"] = False
    poll(0, report(), position(0))
    assert poll(30, report(fa_flight_id="new-leg")) == ["status"]
    assert feed.live is None and feed.operating_status.get("provider_flight_id") is None


def test_hold_blocks_accelerated_polls_and_outage_restores_normal_cadence(provider):
    feed, _, poll = provider
    poll(0, report(), position(0))
    with patch.object(feed, "_paid_pause_reason", return_value="household_away"):
        assert poll(15) == []
    assert poll(17, OSError("private network error")) == ["position"]
    assert "private" not in feed.error and feed.operating_status["status"] == "stale"
    assert poll(35) == []
    assert poll(137, report()) == ["status"]


def test_early_status_pacing_preserves_freshness_and_restores_gate_window(provider, tmp_path):
    feed, _, poll = provider
    scheduled = report(actual_out=None, actual_off=None)
    # Start four hours before departure. Keep status fresh without buying
    # ninety two-minute lookups before the first gate scene.
    for seconds in range(-18000, -7200, 120):
        assert poll(seconds, scheduled) == (["status"] if (seconds + 18000) % 240 == 0 else [])
        assert feed.operating_status["status"] == "fresh"
    usage = json.loads((tmp_path / "flightaware-usage.json").read_text())
    assert usage["count"] == 45 and usage["reserved_milliusd"] == 225
    assert poll(-7200, scheduled) == ["status"]
    assert poll(-7080, scheduled) == ["status"]


def test_earlier_estimated_out_restores_configured_rate(provider):
    _, _, poll = provider
    scheduled = report(actual_out=None, actual_off=None, estimated_out=at(-5400).isoformat())
    assert poll(-9120, scheduled) == ["status"]
    assert poll(-9000, scheduled) == ["status"]


def test_early_grant_is_operating_only_and_rechecked_at_spend(provider, tmp_path):
    feed, config, poll = provider
    config.update(timezone="Pacific/Honolulu", flightaware_quiet_hours_enabled=True,
                  presence_enabled=True)
    with patch("flightwall.rotation_grants.early_tracking", return_value=True) as grant:
        assert poll(0, allowed=False) == []
        grant.assert_not_called()
        with patch.object(feed.personal_tracking, "poll") as passengers:
            assert poll(1, report(), position(1)) == ["status", "position"]
            passengers.assert_not_called()
        assert feed.operating_status_for_config(config, FLIGHT, at(1))["status"] == "fresh"
        assert feed.paid_paused(config, at(1))
        assert feed._paid_pause_reason(config, at(1), purpose="household") == "quiet_hours"
        other = dict(FLIGHT, id="other")
        assert feed._paid_pause_reason(config, at(1), purpose="household", flight=other) == "quiet_hours"
        # Lose the grant between polling, reading the key, and reserving.
        grant.side_effect = [True, True, False, False]
        assert poll(16, position(16)) == []
        assert json.loads((tmp_path / "flightaware-usage.json").read_text())["count"] == 2


def test_early_grant_never_overrides_both_away_or_local_budget(provider, tmp_path):
    feed, config, poll = provider
    config.update(timezone="Pacific/Honolulu", flightaware_quiet_hours_enabled=True,
                  presence_enabled=True, flightaware_monthly_limit_usd=0)
    away = {who: {"state": "away", "stale": False} for who in ("chris", "lisa")}
    with patch("flightwall.rotation_grants.early_tracking", return_value=True) as grant:
        with patch("flightwall.feeds.PresenceStore.snapshot", return_value=away):
            assert poll(0) == []
            grant.assert_not_called()
        assert poll(1) == []
        assert feed.operating_status["reason"] == "monthly_limit"
        usage = json.loads((tmp_path / "flightaware-usage.json").read_text())
        assert usage["count"] == usage["reserved_milliusd"] == 0
