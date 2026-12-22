"""Synthetic metadata only. No external network, account or saved flights."""
from datetime import timedelta
import threading
from unittest.mock import Mock

import pytest

from flightwall import datalink as link
from flightwall import rotation_grants as grants
from flightwall.airframes import AirframesClient, routine_uplink
from flightwall.config import private_json
from flightwall.flight_scene_data import flight_scene
from test_datalink import NOW, _frame, _state, _target


def message(at=NOW, **extra):
    return {"timestamp": at.isoformat(), "sourceType": "acars", "label": "5U", "error": 0,
            "flightNumber": "DL0123", "flight": {"flightIcao": "DAL123"}, "tail": ".N123AB",
            "fromHex": "a05ed9", "linkDirection": "downlink", "text": "secret body", **extra}


@pytest.mark.parametrize("patch", [
    {"flightNumber": "DAL321"}, {"flightNumber": "", "flight": None}, {"flight": {"flightIata": "AA123"}},
    {"tail": "N123AC"}, {"fromHex": None}, {"fromHex": "A05EDA"}, {"toHex": "A05ED9"},
    {"linkDirection": "uplink"}, {"error": 1}, {"sourceType": []}, {"timestamp": None},
    {"timestamp": (NOW + timedelta(seconds=1)).isoformat()},
    {"timestamp": (NOW - timedelta(minutes=15)).isoformat()},
])
def test_reject_ambiguous_stale_and_unmatched_messages(patch):
    window = link._identity(*_target(_state()), NOW)
    assert link._airframes_observation(message(**patch), window.key, 0, NOW) is None


def test_only_allowlisted_topics_after_movement():
    window = link._identity(*_target(_state()), NOW)
    uplink = message(flightNumber=None, toHex="A05ED9", fromHex="123456", linkDirection="uplink")
    assert link._airframes_observation(uplink, window.key, 0, NOW) == (NOW, "ACARS", "5U")
    assert not link._airframes_observation(uplink, window.key, NOW.timestamp() + 1, NOW)
    for source, expected in (("vdl", "VDL2"), ("hfdl", "HFDL"), ("acars", "ACARS")):
        row = message(sourceType=source, label="secret")
        assert link._airframes_observation(row, window.key, 0, NOW) == (NOW, expected, "")


@pytest.fixture
def tracker(tmp_path, monkeypatch):
    instance = link.Datalink(tmp_path)
    instance._airframes = Mock(enabled=True)
    instance._airframes.messages.return_value = [message()]
    monkeypatch.setattr(link, "_utcnow", lambda: NOW)
    yield instance
    instance.close()


def test_independent_of_stream_budget_and_no_body_or_key_on_tv(tracker, tmp_path, monkeypatch):
    state = _state()
    args = _target(state)
    reserve, backoff = Mock(return_value=900), Mock()
    timer = Mock(return_value=100.)
    monkeypatch.setattr(link.time, "monotonic", timer)
    tracker.poll(*args, NOW, lambda: "test", reserve, backoff)
    tracker._airframes_worker.join(2)
    tracker._airframes.messages.assert_called_once_with("A05ED9", NOW)
    assert tracker._worker is None
    row = state["operating_datalink"] = tracker.snapshot(*args, NOW)
    assert row["source"] == "Airframes.io" and row["count"] == 1
    assert not any(s in str(row) for s in ("N123AB", "A05ED9", "secret"))
    assert not list(tmp_path.iterdir())
    assert flight_scene(state, NOW)["datalink"]["source"] == "Airframes.io"
    state["operating_datalink"] = row | {"source": "other"}
    assert "datalink" not in flight_scene(state, NOW)
    for elapsed in (1, 59, 60):
        timer.return_value = 100. + elapsed
        tracker.poll(*args, NOW + timedelta(seconds=elapsed), lambda: None, reserve, backoff)
        tracker._airframes_worker.join(2)
        assert tracker._airframes.messages.call_count == (2 if elapsed == 60 else 1)
    backoff.assert_not_called()
    tracker._airframes.enabled = False
    tracker.poll(*args, NOW, lambda: None, reserve, backoff)
    assert tracker.snapshot(*args, NOW) is None


def test_cross_provider_duplicates_and_source_fallback(tracker, monkeypatch):
    args = _target(_state())
    earlier = NOW - timedelta(seconds=5)
    tracker._airframes.messages.return_value = [message(), message(), message(earlier)]

    def stream(key, stop, receive, **kwargs):
        receive(_frame(earlier + timedelta(milliseconds=234)))

    monkeypatch.setattr("flightwall.datalink_transport.run_stream", stream)
    tracker.poll(*args, NOW, lambda: "test", Mock(return_value=0), Mock())
    tracker._airframes_worker.join(2)
    tracker._worker.join(2)
    row = tracker.snapshot(*args, NOW)
    assert row["source"] == "ADSB.lol + Airframes.io" and row["count"] == 2
    assert row["observed_at"] == NOW.isoformat()
    assert row["oldest_at"] == earlier.isoformat()
    tracker._airframes.enabled = False
    tracker.poll(*args, NOW, lambda: "test", Mock(), Mock())
    row = tracker.snapshot(*args, NOW)
    assert row["source"] == "ADSB.lol" and row["count"] == 1
    assert row["observed_at"] == (earlier + timedelta(milliseconds=234)).isoformat()


def test_morning_index_tracks_airframes_seconds_even_with_newer_stream_data(tracker, tmp_path, monkeypatch):
    from flightwall.day_reel import MorningIndex
    from flightwall.feeds import FlightFeeds

    config, flight, status = _target(_state())
    # The synthetic flight departs at 21 UTC, before 09:00 local in this zone.
    config.update(flightaware_household_gate_tracking_enabled=True, timezone="Asia/Tokyo")
    flight.update(deadhead=False)
    token = grants.leg_id("DAL123", "ATL", "VPS", flight["start"])
    assert grants.early_tracking(tmp_path, config, flight, NOW) is False
    private_json(tmp_path/grants.EARLY_TRACKING_FILE, dict(
        schema=2, timezone=config["timezone"], legs={token:int(NOW.timestamp())-3600}))
    assert grants.early_tracking(tmp_path, config, flight, NOW)
    earlier = NOW-timedelta(seconds=35)
    later = NOW-timedelta(seconds=16)
    tracker._airframes.messages.return_value = [
        message(earlier, sourceType="vdl2"), message(earlier, sourceType="vdl2"),
        message(later, sourceType="vdl"), message(NOW, sourceType="vdl2", label="Q0"),
        message(NOW-timedelta(seconds=6)), message(NOW-timedelta(seconds=900), sourceType="vdl2")]

    def stream(key, stop, receive, **kwargs):
        receive(_frame(NOW-timedelta(seconds=2), protocol="vdl2"))

    monkeypatch.setattr("flightwall.datalink_transport.run_stream", stream)
    tracker.poll(config, flight, status, NOW, lambda: "test", Mock(return_value=0), Mock())
    tracker._airframes_worker.join(2)
    tracker._worker.join(2)
    feeds = FlightFeeds(tmp_path)
    feeds.datalink = tracker
    feeds._taxi_status = Mock(return_value=status)
    feeds._paid_pause_reason = Mock(return_value=None)
    args = config, flight, status, NOW
    live = feeds.datalink_for_display(*args)
    assert live["source"] == "ADSB.lol + Airframes.io"
    index = MorningIndex(tmp_path)
    index.observe(feeds, config, flight, status, {"phase": "airborne"}, "a"*32, NOW)
    assert index.hits == {int(earlier.timestamp()), int(later.timestamp())}
    assert feeds.datalink_for_display(*args) == live
    feeds._paid_pause_reason.return_value = "household_away"
    assert not feeds.datalink_for_replay(*args)
    feeds._paid_pause_reason.return_value = None
    assert not feeds.datalink_for_replay(dict(config, guest_mode=True), flight, status, NOW)
    assert not feeds.datalink_for_replay(config, dict(flight, id="different"), status, NOW)
    tracker._airframes.enabled = False
    assert not feeds.datalink_for_replay(*args)


def test_prefer_airframes_on_ties_but_allow_newer_stream_activity(tracker, monkeypatch):
    args = _target(_state())
    earlier = NOW - timedelta(seconds=2)
    tracker._airframes.messages.return_value = [message(earlier), message(NOW, label="5U")]

    def stream(key, stop, receive, **kwargs):
        receive(_frame(earlier + timedelta(milliseconds=480)))
        receive(_frame(earlier + timedelta(milliseconds=930)))
        receive(_frame(NOW, label="Q2"))
        receive(_frame(NOW, protocol="vdl2"))

    monkeypatch.setattr("flightwall.datalink_transport.run_stream", stream)
    tracker.poll(*args, NOW, lambda: "test", Mock(return_value=0), Mock())
    tracker._airframes_worker.join(2)
    tracker._worker.join(2)
    row = tracker.snapshot(*args, NOW)
    assert row["count"] == 4 and row["oldest_at"] == earlier.isoformat()
    assert (row["protocol"], row["label"]) == ("ACARS", "5U")
    later = NOW + timedelta(seconds=1)
    monkeypatch.setattr(link, "_utcnow", lambda: later)
    assert tracker._receive(tracker._lease, _frame(later, label="H1"))
    row = tracker.snapshot(*args, later)
    assert row["count"] == 5 and row["label"] == "H1"
    assert row["observed_at"] == later.isoformat()
    tracker._airframes.messages.assert_called_once()


@pytest.mark.parametrize("failure", [[], [message(flightNumber="DL321")], TimeoutError()])
def test_empty_unmatched_or_unavailable_airframes_leaves_stream_live(tracker, monkeypatch, failure):
    args = _target(_state())
    tracker._airframes.messages.side_effect = [failure]

    def stream(key, stop, receive, **kwargs):
        receive(_frame(NOW, label="Q2"))

    monkeypatch.setattr("flightwall.datalink_transport.run_stream", stream)
    tracker.poll(*args, NOW, lambda: "test", Mock(return_value=0), Mock())
    tracker._airframes_worker.join(2)
    tracker._worker.join(2)
    row = tracker.snapshot(*args, NOW)
    assert row["source"] == "ADSB.lol" and row["count"] == 1 and row["label"] == "Q2"


def test_private_lease_and_opt_in_rechecked_after_async_result(tracker):
    args = _target(_state())
    started, finish = threading.Event(), threading.Event()

    def request(*args):
        started.set()
        finish.wait(3)
        return [message()]

    tracker._airframes.messages.side_effect = request
    tracker._airframes.enabled = False
    tracker.poll(*args, NOW, lambda: None, Mock(), Mock())
    tracker._airframes.enabled = True
    args[0]["guest_mode"] = True
    tracker.poll(*args, NOW, lambda: None, Mock(), Mock())
    tracker._airframes.messages.assert_not_called()
    args[0]["guest_mode"] = False
    tracker.poll(*args, NOW, lambda: None, Mock(), Mock())
    assert started.wait(2)
    args[0]["guest_mode"] = True
    tracker.poll(*args, NOW, lambda: None, Mock(), Mock())
    finish.set()
    tracker._airframes_worker.join(2)
    args[0]["guest_mode"] = False
    assert not tracker._airframes_seen and not tracker.snapshot(*args, NOW)


@pytest.mark.parametrize("text", [
    "ARRIVAL GATE: A21", "GATE B7", "KATL ATIS INFO F", "ATIS INFORMATION A",
    "METAR KVPS 032100Z 27012G20KT 10SM -RA SCT020 BKN035 22/18 A2992=",
    "KATL 032100Z 00000KT 10SM CLR 25/14 A3012",
])
def test_exact_whole_uplinks_only(text):
    assert routine_uplink(text) == text
    for other in (text + " PAX 72", "WDR " + text, text + "\nCREW", text + "\x00", text * 100,
                  text + " RMK PRIVATE", "CLEAR TO LAND", "GATE CODE 4321", "ATIS ASK FOR JOHN", None, []):
        assert routine_uplink(other) is None


def granted_state(tmp_path):
    state = _state()
    config, flight, _ = _target(state)
    config.update(timezone="Asia/Tokyo", flightaware_household_gate_tracking_enabled=True)
    flight["deadhead"] = False
    state["snapshot"]["flights"] = [dict(flight)]
    token = grants.leg_id("DAL123", flight["origin"], flight["destination"], flight["start"])
    tmp_path.chmod(0o700)
    private_json(tmp_path / grants.EARLY_TRACKING_FILE, dict(
        schema=2, timezone=config["timezone"], legs={token: int(link.stamp(flight["start"]).timestamp())}))
    return state


def test_private_uplink_to_scene_with_independent_age_and_revocation(tmp_path, tracker, monkeypatch):
    state = granted_state(tmp_path)
    args = _target(state)
    tracker._airframes = AirframesClient(tmp_path)
    monkeypatch.setattr(tracker._airframes, "_key", lambda: "synthetic")
    uplink = message(NOW - timedelta(seconds=899), fromHex="D4E5F6", toHex="A05ED9",
                     linkDirection="uplink", sourceType="vdl", label="A9", text="GATE B12")
    response = [uplink, message(), message(text="GATE C19"), uplink | {"text": "WDR PRIVATE"},
                uplink | {"flightNumber": "DAL321", "text": "GATE C18"}]
    monkeypatch.setattr(tracker._airframes, "_rows", lambda *a: response)
    assert all("excerpt" not in m and "text" not in m for m in tracker._airframes.messages("A05ED9", NOW))
    tracker.poll(*args, NOW, lambda: None, Mock(), Mock())
    tracker._airframes_worker.join(2)
    row = state["operating_datalink"] = tracker.snapshot(*args, NOW)
    assert row["count"] == 2 and row["observed_at"] == NOW.isoformat()
    assert not any(x in str(row) for x in ("PRIVATE", "C19", "C18", "A05ED9", "N123AB", "secret"))
    projected = flight_scene(state, NOW)["datalink"]
    assert projected["direction"] == "uplink" and projected["excerpt"] == "GATE B12"
    assert projected["age_minutes"] == 14 and projected["protocol"] == "VDL2"
    assert "excerpt" not in flight_scene(state, NOW + timedelta(seconds=1))["datalink"]
    assert list(tmp_path.iterdir()) == [tmp_path / grants.EARLY_TRACKING_FILE]
    (tmp_path / grants.EARLY_TRACKING_FILE).unlink()
    assert "uplink" not in tracker.snapshot(*args, NOW)
    assert tracker._uplink is None
    row["uplink"]["excerpt"] = "GATE B12\nPRIVATE"
    assert "excerpt" not in flight_scene(state, NOW)["datalink"]


@pytest.mark.parametrize("changes", [
    {"toHex": "A05EDA"}, {"fromHex": "A05ED9"}, {"tail": "N123AC"}, {"flightNumber": "DL321"},
    {"linkDirection": "downlink"}, {"linkDirection": None}, {"sourceType": "hfdl"},
    {"excerpt": "CREW INFO"}, {"timestamp": (NOW - timedelta(minutes=15)).isoformat()},
])
def test_never_project_unmatched_or_unapproved_uplink(tmp_path, tracker, changes):
    state = granted_state(tmp_path)
    args = _target(state)
    tracker._airframes.messages.return_value = [message(), message(
        fromHex="D4E5F6", toHex="A05ED9", linkDirection="uplink", excerpt="GATE B12") | changes]
    tracker.poll(*args, NOW, lambda: None, Mock(), Mock())
    tracker._airframes_worker.join(2)
    assert "uplink" not in tracker.snapshot(*args, NOW)


@pytest.mark.parametrize("direction", ["downlink", "uplink"])
def test_exact_day_grant_handoff_or_systems_header(tmp_path, tracker, monkeypatch, direction):
    state = granted_state(tmp_path)
    cfg, flight, private = args = _target(state)
    (tmp_path/grants.EARLY_TRACKING_FILE).unlink()
    cfg["timezone"] = "UTC"
    token = grants.leg_id("DAL123", flight["origin"], flight["destination"], flight["start"])
    grant = dict(schema=2, timezone=cfg["timezone"], legs={token:int(link.stamp(flight["start"]).timestamp())})
    path = tmp_path/"flight-uplinks.json"
    private_json(path,grant)
    assert not grants.early_tracking(tmp_path,cfg,flight,NOW)
    assert grants.routine_text(tmp_path,cfg,flight,NOW)
    tracker._airframes = AirframesClient(tmp_path)
    monkeypatch.setattr(tracker._airframes, "_key", lambda: "synthetic")
    if direction == "downlink":
        safe = "#DFB123A456AB1234567890123456789"
        sample = message(label="H1", text=safe+" PRIVATE")
    else:
        safe = "CONTACT ATLANTA TOWER 119.300"
        sample = message(label="A9", text=safe, linkDirection="uplink", fromHex="123456", toHex="A05ED9")
    monkeypatch.setattr(tracker._airframes, "_rows", lambda *a: [sample])
    tracker.poll(*args, NOW, lambda: None, Mock(), Mock())
    tracker._airframes_worker.join(2)
    row = state["operating_datalink"] = tracker.snapshot(*args,NOW)
    assert "PRIVATE" not in str(row)
    shown = flight_scene(state, NOW)["datalink"]
    assert shown["direction"] == direction and shown["excerpt"] == safe
    path.unlink()
    assert safe not in str(tracker.snapshot(*args, NOW))
    assert not list(tmp_path.iterdir())
