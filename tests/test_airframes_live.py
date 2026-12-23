"""Synthetic operating scenes and mocked network, decoder and HDMI."""
from datetime import datetime, timedelta, timezone
from threading import Event
from unittest.mock import Mock

import pytest

from flightwall import airframes, airframes_listen as listen
from flightwall.config import private_json
from flightwall.display import entry_render_state
from flightwall.flight_scene_data import flight_scene
from flightwall.radio_playback import RadioPlayback
from test_airframes_replay import activate
from test_taxi_display import NOW, tracked


KEY = "b" * 32
CHANNEL = "artcc:ZTL:CTR:123450"


@pytest.mark.parametrize("phase", ["taxi_out", "takeoff", "approach", "rollout", "taxi_in", "gate_in"])
def test_live_scene_normalizes_numeric_roster_only_when_exact(phase):
    status = tracked(phase)
    status["operating_flight"]["deadhead"] = False
    status["snapshot"]["flights"][0]["deadhead"] = False
    config = status["config"]
    state = entry_render_state(status, config, {"view": "flight_scene"}, NOW)
    scene = flight_scene(state, NOW, config)
    assert scene["number"] == "DL123"
    assert listen.live_leg(state, scene, config) == status["operating_flight"]["start"]
    for prop in ("demo", "guest_mode"):
        assert not listen.live_leg(state, scene, dict(config, **{prop: True}))
    for change in (dict(history_replay=True), dict(taxi_replay=True), dict(preview=True),
                   dict(number="DL1230"), dict(origin="JFK"), dict(phase="history")):
        assert not listen.live_leg(state, scene | change, config)
    for change in (dict(status="stale"), dict(flight_id="other"), dict(provider_flight_id=None),
                   dict(number="DL123"), dict(cancelled=True), dict(diverted=True)):
        assert not listen.live_leg(state | {"operating_status": state["operating_status"] | change}, scene, config)
    state["operating_flight"]["deadhead"] = True
    assert not listen.live_leg(state, scene, config)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    activate(tmp_path)
    now = datetime.now(timezone.utc)
    private_json(tmp_path / listen.OPT_IN, dict(schema=1, operating_day=now.date().isoformat(), timezone="UTC"))
    heard = now - timedelta(seconds=15)
    phrase = dict(callsigns=["DAL123"], text="Delta one two three, synthetic test")
    shared = dict(feedId="private-receiver", frequencyId=CHANNEL)
    message = dict(id=12, **shared, **phrase, heardAt=heard.isoformat())
    call = dict(**shared, transcript=phrase, audioOffsetMs=0, durationMs=2000,
                startedAt=(heard-timedelta(seconds=3)).isoformat(),
                audioUrl="https://fsn1.your-objectstorage.com/airframes-atc-audio/synthetic/file.opus?"
                         "X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-SignedHeaders=host&X-Amz-Signature=" + "a"*64)
    archive = Mock(return_value=[call])

    def network(endpoint, params, key):
        if endpoint == "transcripts":
            data = [message]
        else:
            assert endpoint == "transmissions" and params["frequency"] == CHANNEL
            data = archive()
        return 200, {}, {"data": data}

    monkeypatch.setattr(airframes, "_get", network)
    monkeypatch.setattr(listen, "_download", Mock(return_value=b"sample-ogg"))
    monkeypatch.setattr(listen, "decode_ogg", Mock(return_value=b"synthetic-pcm"))
    started = Event()

    def play(pcm, cancel):
        assert pcm == b"synthetic-pcm"
        started.set()
        cancel.wait(3)
        return True

    monkeypatch.setattr(listen, "play_hdmi", play)
    player = RadioPlayback(tmp_path)
    client = airframes.AirframesClient(tmp_path)
    player.cache.append(KEY, "DAL123", client.poll("DAL123", now), now, airframes=True)
    scene = dict(number="DL123", now=now.isoformat())
    yield player, scene, now, archive, started
    player.stop()


def test_one_call_needs_second_frame_is_discarded_and_does_not_repeat(setup, tmp_path):
    player, scene, now, archive, started = setup
    departure = now.isoformat()
    player.update(scene, KEY, now, 1, live_departure=departure)
    job = player.listen
    assert job.ready.wait(2) and not started.is_set()
    assert not scene["radio"]["playing"]
    assert scene["radio"]["channel"] == "ZTL  CTR  123.450 MHz"
    player.update(scene, KEY, now, 2, live_departure=departure)
    assert started.wait(2)
    player.update(scene, KEY, now, 8, live_departure=departure)
    assert player.holding and scene["radio"]["playing"]
    player.stop()
    assert job.cancel.is_set() and job.done.wait(1)
    player.update(scene, KEY, now, 11, live_departure=departure)
    assert "radio" not in scene and not player.holding
    archive.assert_called_once()
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert not path.name.endswith((".opus", ".audio"))
            for forbidden in (b"private-receiver", b"X-Amz", b"sample-ogg", b"synthetic-pcm"):
                assert forbidden not in path.read_bytes()


@pytest.mark.parametrize("why", ["expired", "no-date", "disabled", "preview", "taxi", "history", "serial"])
def test_archive_disabled_by_default_and_for_all_replays(setup, tmp_path, why):
    player, scene, now, archive, started = setup
    if why == "disabled":
        (tmp_path / listen.OPT_IN).unlink()
    if why in ("preview", "taxi", "history"):
        scene[why if why == "preview" else why+"_replay"] = True
    departure = (now - timedelta(days=int(why == "expired"))).isoformat()
    player.update(scene, KEY, now, 1, 0 if why == "serial" else None,
                  live_departure=None if why == "no-date" else departure)
    assert not player.listen and not started.is_set()
    archive.assert_not_called()


@pytest.mark.parametrize("why", ["hidden", "departure", "number", "remove", "key", "late"])
def test_pending_call_must_still_be_eligible_before_sound(setup, tmp_path, why):
    player, scene, now, archive, started = setup
    departure = now.isoformat()
    player.update(scene, KEY, now, 1, live_departure=departure)
    job = player.listen
    assert job.ready.wait(2)
    if why in ("remove", "key"):
        (tmp_path / ("airframes.key" if why == "key" else listen.OPT_IN)).unlink()
    elif why == "hidden":
        departure = None
    elif why == "number":
        scene["number"] = "DL124"
    elif why == "departure":
        departure = (now+timedelta(minutes=1)).isoformat()
    else:
        now += timedelta(minutes=15)
    player.update(scene, KEY, now, 2, live_departure=departure)
    assert job.done.wait(1) and not started.is_set()


@pytest.mark.parametrize("why", ["no-archive", "ambiguous", "no-clip", "bad-codec", "error"])
def test_failure_leaves_caption_then_unblocks_rotation(setup, why):
    player, scene, now, archive, started = setup
    if why == "no-archive":
        archive.return_value = []
    elif why == "ambiguous":
        archive.return_value *= 2
    elif why == "no-clip":
        listen._download.return_value = None
    elif why == "bad-codec":
        listen.decode_ogg.return_value = None
    else:
        listen._download.side_effect = TimeoutError
    player.update(scene, KEY, now, 1, live_departure=now.isoformat())
    assert player.listen.done.wait(2)
    assert player.holding and scene["radio"]["text"] and not started.is_set()
    player.update(scene, KEY, now, 7, live_departure=now.isoformat())
    assert not player.holding and "radio" not in scene


@pytest.mark.parametrize("outcome", ["late", "absent", "replaced", "duplicate", "blocked"])
def test_missing_airframes_recording_has_one_live_retry(setup, tmp_path, monkeypatch, outcome):
    player, scene, now, archive, started = setup
    departure = now.isoformat()
    rows = archive.return_value
    attempts = []

    def lookup(client, frequency, heard, at):
        attempts.append(frequency)
        client.status = "backoff" if outcome == "blocked" else "ready"
        if outcome == "duplicate":
            return rows * 2
        return rows if outcome == "late" and len(attempts) == 2 else []

    monkeypatch.setattr(airframes.AirframesClient, "transmissions", lookup)
    def update(tick):
        player.update(scene, KEY, now, tick, live_departure=departure)

    update(1)
    assert player.listen.done.wait(2)
    update(7)
    assert not player.holding
    player.stop()  # A card rotation can intervene.
    update(35)
    assert not player.holding and len(attempts) == 1
    if outcome == "replaced":
        private_json(tmp_path / listen.OPT_IN, dict(schema=1, operating_day=now.date().isoformat(), timezone="UTC"))
    update(60)
    if outcome == "late":
        assert player.listen.ready.wait(2) and not started.is_set()
        update(61)
        assert started.wait(2)
    elif outcome == "absent":
        assert player.listen.done.wait(2)
        update(70)
    else:
        assert not player.holding
    player.stop()
    update(140)
    assert not player.holding
    assert len(attempts) == (2 if outcome in ("late", "absent") else 1)
    assert started.is_set() == (outcome == "late")
