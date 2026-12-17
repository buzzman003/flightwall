"""Airframes captions are not evidence of speaker identity or a license to copy audio."""
from datetime import timedelta
from unittest.mock import Mock

from PIL import ImageDraw
import pytest

from flightwall import flight_hud, radio_playback
from flightwall.flight_radio import FlightRecorder
from flightwall.flight_history import flight_key
from test_flight_radio import configure, clip, update, NOW
from test_gate_graphics import _scene
from test_taxi_display import tracked


def activate(root):
    root.chmod(0o700)
    key = root/"airframes.key"
    key.write_text("af_synthetic_example")
    key.chmod(0o600)
    return key


def test_airframes_caption_isolation_and_no_audio_even_with_both_keys(tmp_path, monkeypatch):
    configure(tmp_path)
    path = activate(tmp_path)
    state = tracked("takeoff")
    key = flight_key(state)
    recorder = FlightRecorder(tmp_path)
    recorder.provider.poll = Mock()
    recorder.airframes.poll = Mock(return_value=[
        clip(1),clip(1),clip(2,NOW-timedelta(seconds=30)),clip(3,ident="DAL1230")])
    update(recorder,state)
    recorder.provider.poll.assert_not_called()
    recorder.airframes.poll.assert_called_once_with("DAL123",NOW)
    p = radio_playback.RadioPlayback(tmp_path)
    item, = p.cache.rows(key,NOW)
    assert item["source"] == "Airframes.io" and item["controller"] is None
    assert not item["audio"] and not list(p.cache.path.glob("*.audio"))
    p.cache.sound = Mock(side_effect=AssertionError("Unexpected audio access"))
    frame = {}
    p.update(frame,key,NOW,1)
    assert frame["radio"]["playing"] is False and p.status(1).startswith("AIRFRAMES")
    assert "MATCHED CAPTIONS  1" in p.summary(key,NOW,1)
    frame.update(now=NOW.isoformat(),history_replay=True)
    p.update(frame,key,NOW,2,1)
    assert frame["radio"]["id"] == item["id"]
    path.unlink()
    p.update(frame,key,NOW,4,1)
    assert "radio" not in frame and not p.holding


def test_invalid_airframes_key_never_triggers_paid_fallback(tmp_path):
    configure(tmp_path)
    activate(tmp_path).write_text("invalid")
    recorder = FlightRecorder(tmp_path)
    recorder.provider.poll = Mock()
    recorder.airframes.poll = Mock()
    update(recorder,tracked("takeoff"))
    recorder.airframes.poll.assert_not_called()
    recorder.provider.poll.assert_not_called()


@pytest.mark.parametrize("guest,deadhead",[(True,False),(False,True)])
def test_airframes_radio_rejects_hidden_flights(tmp_path,guest,deadhead):
    activate(tmp_path)
    state = tracked("takeoff")
    state["config"]["guest_mode"] = guest
    state["operating_flight"]["deadhead"] = deadhead
    state["snapshot"]["flights"][0]["deadhead"] = deadhead
    recorder = FlightRecorder(tmp_path)
    recorder.airframes.poll = Mock()
    update(recorder,state)
    recorder.airframes.poll.assert_not_called()


def test_hud_distinguishes_airframes_captions_from_digital_activity(monkeypatch):
    labels = []
    paint = ImageDraw.ImageDraw.text
    def record(draw,xy,text,*args,**kwargs):
        labels.append(text)
        return paint(draw,xy,text,*args,**kwargs)
    monkeypatch.setattr(ImageDraw.ImageDraw,"text",record)
    frame = _scene("taxi_out",fix=True)
    frame["radio"] = dict(text="Sample only",at=NOW.isoformat(),controller=None,source="Airframes.io",
                          playing=False,logo=None)
    frame["datalink"] = dict(count=2,age_minutes=2,protocol="ACARS",source="ADSB.lol + Airframes.io",
                             label="5U")
    flight_hud.hud(frame,(1440,730),False,False)
    assert "Sample only" in labels and any("CALLSIGN MATCH" in v for v in labels)
    assert not any("AIRCRAFT   /" in v or "Enhanced Radar" in v or "Weather request" in v for v in labels)
    assert "Airframes.io and its community of feeders" in labels
    del frame["radio"]
    labels.clear()
    flight_hud.hud(frame,(1440,730),False,False)
    assert "Weather request" in labels and "Airframes.io and its community of feeders" in labels
    assert any("ODbL" in v for v in labels)
