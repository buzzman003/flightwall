"""Synthetic live TV, bounded transport and fake HDMI only."""
from datetime import timedelta
from threading import Event
from unittest.mock import Mock

import pytest
from PIL import Image, ImageDraw

from flightwall import broadcastify_radio as bc, flight_hud
from flightwall.config import private_json
from flightwall.radio_playback import RadioPlayback
from test_taxi_display import NOW, tracked


def setup_radio(root, monkeypatch):
    status = tracked("taxi_out")
    leg = status["operating_flight"]
    status["snapshot"]["flights"][0]["deadhead"] = leg["deadhead"] = False
    departure = leg["start"]
    token = bc.leg_id("DAL123", "ATL", "GRR", departure)
    grant = dict(schema=1, timezone="UTC", operating_day=NOW.date().isoformat(), legs=[token])
    private_json(root / bc.GRANT, grant)
    private_json(root / bc.KEY, {"api_key": "synthetic"})
    (root / "openai.key").write_bytes(b"fake")
    (root / "openai.key").chmod(0o600)
    monkeypatch.setattr(bc, "datetime", type("Clock", (bc.datetime,), {"now": staticmethod(lambda zone: NOW)}))
    monkeypatch.setattr(bc._Receiver, "_run", lambda self: None)
    return RadioPlayback(root), status, departure, token


def test_broadcastify_live_queue_to_hdmi(tmp_path, monkeypatch):
    radio, status, departure, token = setup_radio(tmp_path, monkeypatch)
    config = status["config"]
    radio.broadcast.observe(status, config, NOW, 10, True)
    job = radio.broadcast.receiver
    assert job and job.allowed() and job.token == token
    heard = int(NOW.timestamp()) - 2
    group = "c-71149"
    calls = [bc.api.Call(group, heard + i, 2, "test-url") for i in range(2)]
    monkeypatch.setattr(bc.time, "time", lambda: NOW.timestamp())
    monkeypatch.setattr(bc.api, "live", lambda *args: [calls[0], calls[0], calls[1]])
    monkeypatch.setattr(bc.api, "download", lambda call: b"fake audio")
    monkeypatch.setattr(bc.audio, "decode", lambda raw: (b"pcm", b"speech"))
    transcribe = Mock(side_effect=["Delta 1234, test", "Delta 123, test"])
    monkeypatch.setattr(bc.audio, "transcribe", transcribe)
    monkeypatch.setattr(job.cancel, "wait", lambda seconds: job.cancel.set())
    job._receive()
    assert len(job.ready) == 1 and transcribe.call_count == 2
    assert transcribe.call_args.args == ("fake", b"speech")
    job.cancel.clear()
    heard_audio, stopped = Event(), Event()

    def hdmi(data, cancel):
        if data == b"pcm":
            heard_audio.set()
        if cancel.wait(3):
            stopped.set()

    monkeypatch.setattr(bc, "play_hdmi", hdmi)
    scene = bc.flight_scene(status, NOW, config)
    # Rotation to a non-flight card doesn't erase a queued match.
    radio.stop()
    radio.update(scene, job.key, NOW, 11, live_departure=departure)
    assert heard_audio.wait(1) and radio.holding
    assert scene["radio"]["channel"] == "ATL TWR 123.850"
    assert scene["radio"]["text"] == "Delta 123, test"
    canvas = Image.new("RGBA", (800, 210))
    text = Mock()
    flight_hud._callsign_panel(canvas, ImageDraw.Draw(canvas), scene["radio"], 2, 50, int, text)
    assert "AI CALLSIGN MATCH" in str(text.call_args_list) and "Broadcastify" in str(text.call_args_list)
    radio.update(scene, job.key, NOW, 12, live_departure=departure)
    assert len(job.ready) == 0 and radio.holding
    playing = radio.broadcast.playing
    radio.stop()
    assert stopped.wait(1) and not radio.holding
    playing.join(2)
    result = bc.read_private_exchange(tmp_path, "broadcastify-results.json", 16384)[token]
    assert result["matched"] == 1 and result["transcribed"] == 2 and result["interrupted"] == 1
    assert bc.read_private_exchange(tmp_path, bc.USAGE, 8192) == {
        token: {"clips": 2, "polls": 1, "seconds": 2}}
    assert all(b"Delta 123" not in path.read_bytes() and b"test-url" not in path.read_bytes()
               for path in tmp_path.iterdir() if path.is_file())


@pytest.mark.parametrize("issue", ["disabled", "guest", "demo", "stale", "wrong_day", "reverse",
                                   "cancelled", "deadhead", "blocked", "missing_key", "hidden", "malformed"])
def test_unavailable_or_wrong_leg_never_starts(tmp_path, monkeypatch, issue):
    radio, state, departure, token = setup_radio(tmp_path, monkeypatch)
    config = state["config"]
    if issue == "guest":
        config["guest_mode"] = True
    if issue == "demo":
        state["snapshot"]["demo"] = True
    if issue == "stale":
        state["operating_status"]["status"] = "stale"
    if issue in ("cancelled", "blocked"):
        state["operating_status"][issue] = True
    if issue == "deadhead":
        state["operating_flight"]["deadhead"] = True
    if issue == "hidden":
        config["flight_scene_visible"] = False
    if issue == "missing_key":
        (tmp_path / bc.KEY).unlink()
    if issue == "malformed":
        private_json(tmp_path / bc.GRANT, [])
    if issue in ("reverse", "wrong_day"):
        grant = bc.read_private_exchange(tmp_path, bc.GRANT, 2048)
        if issue == "reverse":
            grant["legs"] = [bc.leg_id("DAL123", "GRR", "ATL", departure)]
        else:
            grant["operating_day"] = (NOW - timedelta(days=1)).date().isoformat()
        private_json(tmp_path / bc.GRANT, grant)
    radio.broadcast.observe(state, config, NOW, 1, issue != "disabled")
    assert not radio.broadcast.receiver


@pytest.mark.parametrize("change", ["preview", "taxi_replay", "history_replay", "changed_leg", "expired", "revoked"])
def test_queued_clip_cannot_cross_live_scene_boundary(tmp_path, monkeypatch, change):
    radio, state, departure, token = setup_radio(tmp_path, monkeypatch)
    radio.broadcast.observe(state, state["config"], NOW, 1, True)
    job = radio.broadcast.receiver
    age = 900 if change == "expired" else 2
    job.ready.append(bc.Clip("c-71143", int(NOW.timestamp()) - age, "test caption", b"pcm"))
    if change == "revoked":
        (tmp_path / bc.GRANT).unlink()
    key = job.key if change != "changed_leg" else "other"
    scene = {"number": "DL123", change: True}
    assert not radio.broadcast.present(scene, key, departure, NOW)
    assert "radio" not in scene


def test_phase_routing_does_not_bleed_to_other_airports():
    outgoing = dict(origin="ATL", destination="GRR", phase="taxi_out")
    inbound = dict(origin="GRR", destination="ATL", phase="taxi_in")
    for scene in (outgoing, inbound):
        assert {"c-71143", "c-71144", "c-71149"} <= set(bc.channels(scene, NOW))
    assert not bc.channels(outgoing | {"phase": "taxi_in"}, NOW)
    assert not bc.channels(inbound | {"phase": "taxi_out"}, NOW)
    assert not bc.channels(inbound | {"phase": "airborne", "remaining_miles": 200}, NOW)
    assert "c-321781" in bc.channels(inbound | {"phase": "airborne", "remaining_miles": 20}, NOW)
    assert bc.channels(outgoing | {"phase": "gate_out", "ground_event_at": (NOW + timedelta(minutes=50)).isoformat()}, NOW) == ("c-71142",)


def test_each_leg_has_separate_durable_limits(tmp_path, monkeypatch):
    _, _, _, token = setup_radio(tmp_path, monkeypatch)
    other = "a" * 64
    grant = bc.read_private_exchange(tmp_path, bc.GRANT, 2048)
    private_json(tmp_path / bc.GRANT, grant | {"legs": [token, other]})
    assert bc._reserve(tmp_path, token, **bc._LIMITS)
    for field in bc._LIMITS:
        assert not bc._reserve(tmp_path, token, **{field: 1})
    assert bc._reserve(tmp_path, other, polls=1)
    private_json(tmp_path / bc.USAGE, {token: {}})
    assert not bc._reserve(tmp_path, token, polls=1)


def test_unavailable_channel_cannot_starve_others(tmp_path, monkeypatch):
    radio, status, _, _ = setup_radio(tmp_path, monkeypatch)
    radio.broadcast.observe(status, status["config"], NOW, 1, True)
    job = radio.broadcast.receiver
    groups = []
    now = [0]
    monkeypatch.setattr(bc.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(bc.time, "time", lambda: int(NOW.timestamp()) + now[0])
    monkeypatch.setattr(job, "allowed", lambda: len(groups) < 3)
    monkeypatch.setattr(job.cancel, "wait", lambda seconds: now.__setitem__(0, now[0] + 21))

    def failed(credentials, group, since, until):
        groups.append(group)
        raise bc.api.Unavailable

    monkeypatch.setattr(bc.api, "live", failed)
    job._receive()
    assert groups == list(job.groups[:3])
    assert len(set(groups)) == 3


def test_two_consecutive_matches_refresh_caption():
    first = bc.Clip("c-71143", 100, "first", b"pcm")
    second = bc.Clip("c-71143", 110, "second", b"pcm")
    assert first.caption(NOW)["id"] != second.caption(NOW)["id"]
