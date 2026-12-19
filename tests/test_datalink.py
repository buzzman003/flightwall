"""All identities, link frames, keys, roster and clock readings are synthetic."""
from datetime import timedelta
import json
import threading
from unittest.mock import Mock

import pytest

from flightwall import datalink as link
from flightwall.display import entry_render_state, fresh_household_status
from flightwall.flight_scene_data import flight_scene
from test_flight_scene_data import NOW, sample
from test_hybrid_feed import FLIGHT, NOW as GATE, poll, wall


def _state():
    state = sample()
    state["config"].update(nearby_enabled=True, taxi_tracking_enabled=True, datalink_enabled=True)
    return state


def _target(state):
    return (state["config"], state["operating_flight"],
            state["operating_status"] | {"registration": "N123AB", "ident_icao": "DAL123"})


def _frame(now=NOW, **fields):
    return {"type": "message", "ts": now.isoformat(), "protocol": "acars", "label": "5U",
            "aircraft": {"reg": ".N123AB", "callsign": "DL0123", "icao": "a05ed9"},
            "text": "never display this", **fields}


@pytest.mark.parametrize("row", [{"reg": "N123AB"}, {"callsign": "DL123"},
    {"reg": "N123AC", "callsign": "DL123", "icao": "A05ED9"},
    {"reg": "N123AB", "callsign": "DL123", "icao": "A05EDA"},
    {"reg": "N123AB", "callsign": "AA123"}, {"reg": "N123AB", "callsign": "DAL123A"},
    {"reg": "N123AB", "callsign": "DL123", "icao": []}, [], None])
def test_wrong_partial_or_ambiguous_identity_is_ignored(row):
    window = link._identity(*_target(_state()), NOW)
    assert not link._observation(_frame(aircraft=row), window.key, 0, NOW)


def test_only_label_categories_and_recent_dual_matches():
    key = link._identity(*_target(_state()), NOW).key
    assert link._address("N123AB") == "A05ED9"
    assert link._address("N1") == "A00001"
    assert link._address("N99999") == "ADF7C7"
    assert link._observation(_frame(), key, 0, NOW) == (NOW, "ACARS", "5U")
    assert link._observation(_frame(aircraft={"icao": "A05ED9", "callsign": "DAL123"}), key, 0, NOW)
    for frame in (_frame(type="position"), _frame(protocol="unknown"), _frame(ts="broken"),
                  _frame(NOW + timedelta(seconds=1)), _frame(NOW - timedelta(seconds=900))):
        assert not link._observation(frame, key, 0, NOW)
    assert not link._observation(_frame(), key, NOW.timestamp()+1, NOW)
    assert link._observation(_frame(label="secret"), key, 0, NOW)[-1] == ""
    assert link.topic_for("ACARS", "5U") == "Weather request"
    assert link.topic_for("ACARS", "H1") == "Aircraft systems"
    assert link.topic_for("ACARS", "Q2") == "Arrival estimate"
    assert link.topic_for("VDL2", "5U") == "Weather request"
    assert link.topic_for("VDL2", "H1") == "Aircraft systems"
    assert link.topic_for("VDL2", "unknown") == "Digital message"


@pytest.mark.parametrize(("index", "patch"), [
    (0, {"datalink_enabled": False}), (0, {"guest_mode": True}), (0, {"demo": True}),
    (0, {"taxi_tracking_enabled": False}), (0, {"nearby_enabled": False}),
    (0, {"airline": "AA"}), (1, {"traveler": "lisa"}), (1, {"deadhead": True}),
    (1, {"standby": True}), (1, {"cancelled": True}), (1, {"status": "inactive"}),
    (2, {"status": "stale"}), (2, {"phase": "at_gate"}), (2, {"phase": "scheduled"}),
    (2, {"atc_ident": "DAL788"}), (2, {"ident_icao": "DAL788", "atc_ident": "DAL123"}),
    (2, {"flight_id": "other"}), (2, {"cancelled": True}), (2, {"diverted": True}),
    (2, {"times": {"actual_off": NOW.isoformat(), "actual_in": NOW.isoformat()}})])
def test_link_requires_active_operating_leg(index, patch):
    target = _target(_state())
    target[index].update(patch)
    assert link._identity(*target, NOW) is None


def test_link_from_matched_aircraft_to_private_animation(wall, monkeypatch):
    wall.config.update({"datalink_enabled": True})
    with pytest.raises(ValueError):
        wall.config.update({"datalink_enabled": True}, remote=True)
    now = GATE + timedelta(seconds=2)
    monkeypatch.setattr("flightwall.feeds.utcnow", lambda: now)
    monkeypatch.setattr(link, "_utcnow", lambda: now)
    connected = threading.Event()

    def fake(key, stop, receive, *, max_bytes, max_seconds):
        assert max_bytes == link.MAX_BYTES and max_seconds == link.MAX_SECONDS
        for frame in [_frame(now, label="H1"), _frame(now, label="H1"),
                      _frame(GATE), _frame(now, aircraft={"reg": "N123AB"})]:
            assert receive(frame)
        connected.set()
        stop.wait(6)
        return 0

    monkeypatch.setattr("flightwall.datalink_transport.run_stream", fake)
    urls = poll(wall)
    assert urls[-1].endswith("/v2/reg/N123AB")  # Surface first, no extra AeroAPI call.
    assert wall.feeds.datalink._worker is None
    wall.feeds.datalink._next = 0
    wall.feeds._poll_taxi(wall.config.get(), FLIGHT, now, True)
    assert connected.wait(3)
    tv = wall.display_status(now)
    try:
        link_row = tv["operating_datalink"]
        assert link_row["count"] == 2 and link_row["label"] == "H1"
        assert "N123AB" not in str(link_row) and "never display" not in str(link_row)
        assert "operating_datalink" not in wall.status(now)
        assert "datalink_enabled" not in wall.status(now)["config"]
        assert "operating_datalink" not in fresh_household_status(tv, tv["config"], now, backend_available=False)
        frame = entry_render_state(tv, tv["config"], {"view": "flight_scene"}, now)
        assert flight_scene(frame, now, tv["config"])["datalink"]["count"] == 2
        assert not entry_render_state(tv, tv["config"], {"view": "home"}, now).get("operating_datalink")
        assert wall.feeds.adsb_usage(now)["requests_last_24h"] == 2
        assert json.loads(wall.feeds.datalink._path.read_text()) == [now.isoformat()]
        wall.feeds._poll_taxi(wall.config.get(), FLIGHT, now, False)
        assert wall.feeds.datalink._lease.is_set()
        assert "operating_datalink" not in wall.display_status(now)
    finally:
        wall.feeds.datalink.close()
        wall.feeds.datalink._worker.join(2)


def test_cruise_expiry_privacy_and_provider_authority(monkeypatch, tmp_path):
    state = _state()
    config, flight, provider = _target(state)
    before = flight_scene(state, NOW)
    tracker = link.Datalink(tmp_path)
    monkeypatch.setattr(link, "_utcnow", lambda: NOW)
    event = NOW - timedelta(seconds=895)

    def fake(key, stop, receive, **kwargs):
        receive(_frame(event))
        return 429

    monkeypatch.setattr("flightwall.datalink_transport.run_stream", fake)
    backoff = Mock()
    tracker.poll(config, flight, provider, NOW, lambda: "test", lambda *a, **k: 0, backoff)
    tracker._worker.join(3)
    backoff.assert_called_once_with(NOW, 429)
    state["operating_datalink"] = row = tracker.snapshot(config, flight, provider, NOW)
    assert not tracker.snapshot(config, flight, provider | {"registration": "N123AC"}, NOW)
    assert not tracker.snapshot(config, flight, provider, NOW + timedelta(seconds=5))
    assert flight_scene(state, NOW) == before | {"datalink": dict(
        count=1, protocol="ACARS", label="5U", age_minutes=14, direction="unknown")}
    assert "datalink" not in flight_scene(state, NOW+timedelta(seconds=5))
    for change in ({"flight_id": "x"}, {"provider_flight_id": "y"}, {"observed_at": "?"}, {"count": True},
                   {"label": "sensitive"}, {"protocol": "ACARS?"}, {"label": []}, {"oldest_at": None},
                   {"oldest_at": (event - timedelta(seconds=1)).isoformat()},
                   {"count": 2, "oldest_at": (event - timedelta(minutes=15)).isoformat()}):
        state["operating_datalink"] = row | change
        assert flight_scene(state, NOW) == before
    tracker.close()


@pytest.mark.parametrize("delayed", [False, True])
def test_paused_inset_keeps_newest_match_until_its_own_expiry(monkeypatch, tmp_path, delayed):
    state = _state()
    config, flight, provider = _target(state)
    tracker = link.Datalink(tmp_path)
    tracker._window = link._identity(config, flight, provider, NOW)
    tracker._lease = lease = link._Lease()
    lease.renew(provider["fetched_at"], NOW)
    monkeypatch.setattr(link, "_utcnow", lambda: NOW)
    old = NOW - timedelta(seconds=899)
    latest = NOW - timedelta(minutes=14)
    assert tracker._receive(lease, _frame(old, label="5U"))
    state["operating_datalink"] = tracker.snapshot(config, flight, provider, NOW)
    entry = {"view": "flight_scene"}
    paused = entry_render_state(state, config, entry, NOW) | {"rotation_paused": True}
    assert flight_scene(paused, NOW, config)["datalink"]["label"] == "5U"

    # The next valid update replaces the inset. Replay, out-of-order traffic
    # and a newer packet for another aircraft cannot overwrite its topic.
    for _ in range(2):
        assert tracker._receive(lease, _frame(latest, label="Q2"))
    if delayed:
        assert tracker._receive(lease, _frame(old + timedelta(seconds=12), label="H1"))
    assert tracker._receive(lease, _frame(NOW, aircraft={"reg": "N123AC", "callsign": "DL123"}))
    row = state["operating_datalink"] = tracker.snapshot(config, flight, provider, NOW)
    assert row["count"] == 2 + delayed and row["observed_at"] == latest.isoformat()
    paused = entry_render_state(state, config, entry, NOW) | {"rotation_paused": True}
    current = flight_scene(paused, NOW, config)["datalink"]
    assert current["count"] == row["count"] and current["label"] == "Q2"

    # Hold this exact frame across both expiries, without a backend refresh.
    one_second = NOW + timedelta(seconds=1)
    held = flight_scene(paused, one_second, config)["datalink"]
    assert held["label"] == "Q2" and held["count"] == 1
    assert held.get("count_incomplete", False) is delayed
    assert row["count"] == 2 + delayed
    assert flight_scene(paused, NOW + timedelta(seconds=59), config)["datalink"]["label"] == "Q2"
    assert "datalink" not in flight_scene(paused, NOW + timedelta(seconds=60), config)
    refreshed = tracker.snapshot(config, flight, provider, one_second)
    assert refreshed["count"] == 1 + delayed and refreshed["label"] == "Q2"
    assert tracker.snapshot(config, flight, provider, NOW + timedelta(seconds=60)) is None
    tracker.close()


def test_stream_budget_is_durable_and_fails_closed(tmp_path):
    path = tmp_path / "usage"
    reserve = Mock(return_value=0)
    for index in range(link.MAX_STARTS):
        now = NOW + timedelta(minutes=index*2)
        assert link._reserve(path, now, reserve)
        reserve.assert_called_with(now, link=True, keyed=True, priority=True)
        assert not link._reserve(path, now + timedelta(seconds=119), reserve)
    assert not link._reserve(path, NOW + timedelta(hours=23), reserve)
    assert link._reserve(path, NOW + timedelta(days=1), reserve)
    path.write_text("broken")
    tracker = link.Datalink(tmp_path)
    tracker._path = path
    tracker.poll(*_target(_state()), NOW, lambda: "test", reserve, Mock())
    assert not tracker._worker and path.read_text() == "broken"


def test_lease_stops_if_backend_stalls(monkeypatch):
    lease = link._Lease()
    monkeypatch.setattr(link.time, "monotonic", lambda: 50)
    lease.renew((NOW - timedelta(seconds=280)).isoformat(), NOW)
    assert not lease.is_set()
    monkeypatch.setattr(link.time, "monotonic", lambda: 70)
    assert lease.is_set()


def test_radio_handshake_counts_without_delaying_due_taxi_fix(tmp_path):
    from flightwall.feeds import FlightFeeds
    feed = FlightFeeds(tmp_path)
    reserve = feed._reserve_nearby_request
    assert not reserve(NOW, keyed=True, tracking=True)
    assert not reserve(NOW+timedelta(seconds=1), keyed=True, priority=True, link=True)
    assert reserve(NOW+timedelta(seconds=4), keyed=True, tracking=True) == 1
    assert not reserve(NOW+timedelta(seconds=5), keyed=True, tracking=True)
    assert feed.adsb_usage(NOW+timedelta(seconds=6))["requests_last_24h"] == 3
    feed._save_nearby_retry(NOW+timedelta(seconds=6), 1800)
    assert reserve(NOW+timedelta(seconds=7), keyed=True, priority=True, link=True) == 1799
