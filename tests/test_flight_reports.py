"""Offline checks of scheduled, live and paired Companion report scopes."""
from datetime import timedelta
import json
from unittest.mock import Mock

import pytest

from flightwall import flight_reports as reports
from flightwall.config import DEFAULTS
from test_airframes_airport import ATIS, GND, TWR
from test_airframes_plans import NOW, START, END, plan


CONFIG = DEFAULTS | dict(demo=False, flightaware_enabled=True, airline="DL", timezone="America/Chicago")
LEG = dict(id="private-roster-id", number="123", origin="ATL", destination="JFK", deadhead=False,
           start=START.isoformat(), end=END.isoformat(), description="secret")
RETURN = LEG | dict(id="return", origin="JFK", destination="ATL",
                    start=(END+timedelta(minutes=45)).isoformat(),
                    end=(END+timedelta(hours=4)).isoformat())


def board(*rows, now=NOW, provider=None):
    result = dict(backend_available=True, snapshot=dict(demo=False, last_sync=now.isoformat(),
                                                       flights=list(rows) or [LEG]))
    if provider is not None:
        leg = result["snapshot"]["flights"][0]
        status = dict(flight_id=leg["id"], provider_flight_id="private-provider", status="fresh",
                      origin=leg["origin"], destination=leg["destination"], number=leg["number"])
        result.update(operating_flight=dict(leg), operating_status=status | provider)
    return result


class Deferred:
    """Control precisely when the in-flight provider response arrives."""
    def __init__(self, target, args, **kwargs):
        self.target, self.args = target, args
        self.pending = False

    def start(self):
        self.pending = True

    def is_alive(self):
        return self.pending

    def finish(self):
        assert self.pending
        self.pending = False
        self.target(*self.args)


def _rows(endpoint, params, now):
    if endpoint == "frequencies":
        facility = params["facility_id"]
        return [r | dict(id=r["id"].replace("airport:KATL", facility), facilityId=facility,
                         liveFeedCount=int(facility == "airport:KJFK")) for r in (GND, TWR)]
    if endpoint == "atis":
        return [ATIS | dict(airport=airport, type=role, letter=letter, issuedAt=now.isoformat())
                for airport, role, letter in [("KATL", "departure", "D"), ("KATL", "arrival", "X"),
                                               ("KJFK", "arrival", "A"), ("KJFK", "departure", "B")]]
    assert endpoint == "plans"
    return [plan(), plan(2, "BRAVO")]


@pytest.fixture
def manager(monkeypatch, tmp_path):
    client = Mock(enabled=True, status="ready")
    client._rows.side_effect = _rows
    monkeypatch.setattr(reports, "AirframesClient", lambda root: client)
    monkeypatch.setattr(reports, "Thread", Deferred)
    instance = reports.FlightReports(tmp_path)
    instance.tick = 1.
    monkeypatch.setattr(reports, "monotonic", lambda: instance.tick)
    return instance


def _run(manager, status, now=NOW, jobs=4):
    for _ in range(jobs):
        manager.update(status, CONFIG, now)
        manager.worker.finish()
        manager.tick += 6


def test_report_scope_preserves_roles_and_avoids_triggering_requests(manager, monkeypatch):
    status = board(provider={})
    assert manager.report(status, CONFIG, NOW) is None
    manager.update(status, CONFIG, NOW)
    pending = manager.report(status, CONFIG, NOW)
    assert pending["plan_status"] == "pending"
    assert all(a["state"] == "pending" for a in pending["airports"])
    worker = manager.worker
    manager.tick += 6
    manager.update(status, CONFIG, NOW)
    assert worker is manager.worker
    worker.finish()
    manager.tick += 6
    _run(manager, status, jobs=3)
    assert [call.args[0] for call in manager.client._rows.call_args_list] == [
        "frequencies", "frequencies", "atis", "plans"]
    current = manager.report(status, CONFIG, NOW)
    assert current["number"] == "DL123" and current["plan"]["changed"]
    assert [a["atis"]["letter"] for a in current["airports"]] == ["D", "A"]
    assert [a["radio"]["status"] for a in current["airports"]] == ["none", "live"]
    assert all(s not in json.dumps(current).lower() for s in ("private", "secret", "retain", "receiver"))
    assert manager.display(status, CONFIG, NOW) == dict(origin=dict(status="none", letter="D"),
                                                       destination=dict(status="live", letter="A"), revision=2)
    past = Mock(return_value=[dict(number="DL456")])
    monkeypatch.setattr(reports, "recaps", past)
    assert manager.companion("other", status, CONFIG, NOW) is None
    assert manager.companion("lisa", status, CONFIG, NOW) == dict(current=current, past=[])
    past.assert_not_called()
    assert manager.companion("chris", status, CONFIG, NOW) == dict(current=current, past=past.return_value)
    past.assert_called_once()
    assert manager.client._rows.call_count == 4


def test_same_number_on_reverse_leg_discards_outstanding_reply_and_old_cache(manager):
    first = board(LEG, RETURN)
    _run(manager, first, jobs=2)
    manager.update(first, CONFIG, NOW)
    old = manager.worker
    manager.tick += 6
    now = END + timedelta(hours=1)
    reverse = board(LEG, RETURN, now=now)
    assert manager.report(reverse, CONFIG, now) is None
    manager.update(reverse, CONFIG, now)
    old.finish()
    pending = manager.report(reverse, CONFIG, now)
    assert pending["atis_status"] == "pending"
    assert all(row["radio"] is None for row in pending["airports"])
    manager.tick += 6
    _run(manager, reverse, now)
    latest = manager.report(reverse, CONFIG, now)
    assert [(row["code"], row["atis"]["letter"]) for row in latest["airports"]] == [
        ("JFK", "B"), ("ATL", "X")]
    assert latest["plan"] is None
    request = manager.client._rows.call_args.args[1]
    assert (request["flight"], request["departure"], request["destination"]) == ("DAL123", "KJFK", "KATL")


def test_refresh_deadlines_cooldowns_and_expiry(manager):
    _run(manager, board())
    old = manager.worker
    manager.update(board(), CONFIG, NOW+timedelta(seconds=299))
    assert manager.worker is old
    manager.update(board(), CONFIG, NOW+timedelta(seconds=300))
    assert manager.worker is old
    manager.tick += 6
    manager.update(board(), CONFIG, NOW+timedelta(seconds=300))
    assert manager.worker is not old
    assert manager.report(board(), CONFIG, NOW+timedelta(seconds=419))["plan_status"] == "ready"
    for seconds in (-1, 420):
        expired = manager.report(board(), CONFIG, NOW+timedelta(seconds=seconds))
        assert expired["plan_status"] == expired["atis_status"] == "stale"
        assert expired["plan"] is None
        assert all(row["state"] == "stale" and not row["radio"] and not row["atis"]
                   for row in expired["airports"])


def test_tomorrow_is_local_future_polling_has_no_early_route_lookup(manager):
    # 01:00 UTC June 7 is June 6 in Chicago. Stop at the next local midnight.
    last = NOW.replace(day=8, hour=5)
    far = LEG | dict(start=last.isoformat(), end=(last+timedelta(hours=2)).isoformat())
    assert reports._select(board(far), CONFIG, NOW) is None
    before = far | dict(start=(last-timedelta(seconds=1)).isoformat())
    status = board(before)
    _run(manager, status, jobs=3)
    assert manager.report(status, CONFIG, NOW)["plan_status"] == "later"
    old = manager.worker
    for seconds in (1799, 1800):
        instant = NOW+timedelta(seconds=seconds)
        manager.tick += 6
        manager.update(board(before, now=instant), CONFIG, instant)
        assert (manager.worker is old) == (seconds < 1800)
    assert "plans" not in [c.args[0] for c in manager.client._rows.call_args_list]


@pytest.mark.parametrize("failure", ("exception", "backoff"))
def test_failure_never_claims_no_coverage(manager, failure):
    if failure == "exception":
        manager.client._rows.side_effect = TimeoutError("private response")
    else:
        manager.client.status = failure
    _run(manager, board())
    result = manager.report(board(), CONFIG, NOW)
    assert result["plan_status"] == result["atis_status"] == "unknown"
    assert result["plan"] is None
    assert all(row["state"] == "unknown" and row["radio"] is row["atis"] is None
               for row in result["airports"])
    assert "private" not in json.dumps(result)
    manager.client.enabled = False
    assert not manager.report(board(), CONFIG, NOW)


@pytest.mark.parametrize("change", [dict(demo=True), dict(guest_mode=True), dict(flight_cards_visible=False),
                                     dict(flight_scene_visible=False), dict(buzz_board_visible=False),
                                     dict(flightaware_enabled=False)])
def test_disabled_before_requests_and_rechecked_on_reads(manager, change):
    status = board(provider={})
    config = CONFIG | change
    manager.update(status, config, NOW)
    assert not manager.worker
    manager.tick += 6
    _run(manager, status)
    assert manager.display(status, config, NOW) is None
    assert manager.companion("chris", status, config, NOW) is None


@pytest.mark.parametrize("change", [dict(deadhead=True), dict(deadhead=None), dict(standby=True),
                                     dict(cancelled=True), dict(number="AA123"), dict(traveler="other")])
def test_ineligible_legs(manager, change):
    manager.update(board(LEG | change), CONFIG, NOW)
    assert manager.worker is None


def test_stale_or_invalid_roster_and_cancelled_status_never_use_cached_leg(manager):
    status = board(provider={})
    _run(manager, status)
    for patch in (dict(last_sync=(NOW-timedelta(days=1)).isoformat()), dict(demo=True), dict(error="offline")):
        assert not manager.report(status | {"snapshot": status["snapshot"] | patch}, CONFIG, NOW)
    assert not manager.report(status | dict(backend_available=False), CONFIG, NOW)
    for phase in ("cancelled", "tracking_ended", "blocked", "diverted"):
        assert not manager.report(board(provider=dict(phase=phase)), CONFIG, NOW)
    assert not manager.report(board(LEG, LEG | dict(id="second")), CONFIG, NOW)
    assert not manager.display(board(provider=dict(status="stale")), CONFIG, NOW)


def test_demo_or_missing_snapshot_hides_even_cached_companion_history(manager, monkeypatch):
    past = Mock(return_value=[dict(number="DL456")])
    monkeypatch.setattr(reports, "recaps", past)
    status = board(provider={})
    _run(manager, status)
    for patch in (dict(demo=True), dict(snapshot=None), dict(snapshot={}), dict(backend_available=False)):
        assert manager.companion("chris", status | patch, CONFIG, NOW) is None
    past.assert_not_called()
    assert manager.report(status | dict(demo=True), CONFIG, NOW) is None


def test_hidden_upcoming_trips_suppress_even_fresh_preflight_match(manager):
    before = START - timedelta(minutes=30)
    status = board(now=before, provider={})
    assert reports._select(status, CONFIG, before) is not None
    manager.update(status, CONFIG | dict(trip_cards_visible=False), before)
    assert not manager.worker


def test_tv_cannot_mix_a_scheduled_leg_with_a_different_or_invalid_live_flight(manager):
    _run(manager, board())
    for patch in (dict(number="456"), dict(destination="LGA"), dict(origin="JFK"),
                  dict(provider_flight_id=""), dict(flight_id="unrelated")):
        assert manager.display(board(provider=patch), CONFIG, NOW) is None
    for patch in (dict(start=None), dict(start="invalid"), dict(start=END.isoformat())):
        status = board(provider={})
        status["operating_flight"].update(patch)
        assert manager.display(status, CONFIG, NOW) is None
