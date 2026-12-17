"""Synthetic metadata only. No external network, account or saved flights."""
from datetime import timedelta
import threading
from unittest.mock import Mock

import pytest

from flightwall import datalink as link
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
