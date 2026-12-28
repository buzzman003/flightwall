"""Local TV integration using synthetic flight state, audio bytes and provider."""
from datetime import timedelta
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch
import wave

from PIL import Image
import pytest

from flightwall import flight_radio as radio, radio_playback as playback
from flightwall.config import private_json
from flightwall.flight_history import flight_key
from flightwall.radio_provider import Clip
from test_ground_window import NOW, clock, sample
from test_taxi_display import tracked


KEY = "a"*32
SECOND = "b"*32


def clip(index=1, at=NOW, *, ident="DAL123", sound=True):
    raw = BytesIO()
    if sound:
        with wave.open(raw,"wb") as stream:
            stream.setparams((1, 2, 8000, 16, "NONE", "not compressed"))
            stream.writeframes(bytes(32))
    return Clip(f"synthetic-id-{index}", ident, at, 1, index == 1,
                f"Delta 123  \n test {index}", raw.getvalue())


def configure(root, *, approved=True, count=4):
    root.chmod(0o700)
    private_json(root / "radio-provider.json", dict(enabled=True, family_use_approved=approved,
                                                    audio_per_flight=count, monthly_limit_cents=100))
    path = root / "enhanced-radar.key"
    path.write_text("sk_synthetic_offline")
    path.chmod(0o600)
    Image.new("RGBA",(12,8),"white").save(root / "enhanced-radar-white.png")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("A radio integration test attempted real provider or sound hardware access")
    monkeypatch.setattr("flightwall.radio_provider._get", unexpected)
    monkeypatch.setattr(playback, "_play", unexpected)


def update(recorder, state):
    feeds = SimpleNamespace(live=state.get("operating_live"),
                            taxi_for_display=lambda *_:state.get("operating_taxi"))
    recorder.update(feeds, state["snapshot"], state["config"], state["operating_flight"],
                    state["operating_status"], NOW)
    if recorder.worker:
        recorder.worker.join(3)
        assert not recorder.worker.is_alive()


@pytest.mark.parametrize("raw, expected", [
    ("DL0123","DAL123"), ("dal 123","DAL123"), ("DL0042A",None),
    ("DL0000",None), ("DL12345",None), ("AA123",None), ("DAL123&",None), (None,None)])
def test_callsign_is_an_exact_delta_identifier(raw, expected):
    assert radio.callsign(raw) == expected


@pytest.mark.parametrize("blocked", ["opt_out", "no_logo", "no_key", "guest_mode", "demo",
                                     "stale", "deadhead", "foreign", "wrong_provider"])
def test_recording_does_not_enable_paid_radio(tmp_path, blocked):
    configure(tmp_path, approved=blocked != "opt_out")
    state = tracked("takeoff")
    if blocked in ("no_logo","no_key"):
        (tmp_path / ("enhanced-radar-white.png" if blocked == "no_logo" else "enhanced-radar.key")).unlink()
    elif blocked in ("demo","guest_mode"):
        state["config"][blocked] = True
    elif blocked == "stale":
        state["snapshot"]["last_sync"] = clock(-7200)
    elif blocked == "deadhead":
        state["operating_flight"]["deadhead"] = True
        state["snapshot"]["flights"][0]["deadhead"] = True
    elif blocked == "foreign":
        state["config"]["airline"] = "AA"
    elif blocked == "wrong_provider":
        state["operating_status"]["flight_id"] = "another"
    recorder = radio.FlightRecorder(tmp_path)
    recorder.provider.poll = Mock(return_value=[clip()])
    update(recorder,state)
    recorder.provider.poll.assert_not_called()
    assert not recorder.cache.path.exists()
    if blocked in ("opt_out","no_logo","no_key"):
        assert recorder.history.flights(NOW)


@pytest.mark.parametrize("phase, count, ceiling", [
    ("gate_out",4,2), ("taxi_out",4,2), ("takeoff",4,3), ("approach",4,4),
    ("rollout",4,4), ("taxi_in",4,4), ("gate_in",4,4), ("gate_out",1,0),
    ("takeoff",50,37), ("gate_in",0,0)])
def test_phase_reserves_arrival_audio_and_throttles_repeated_polls(tmp_path,phase,count,ceiling):
    configure(tmp_path, count=count)
    state = sample() if phase == "gate_out" else tracked(phase)
    key = flight_key(state)
    recorder = radio.FlightRecorder(tmp_path)
    recorder.provider.poll = Mock(return_value=[clip(sound=ceiling > 0)])
    update(recorder,state)
    update(recorder,state)
    recorder.provider.poll.assert_called_once_with("DAL123", NOW, since=NOW-timedelta(seconds=65),
                                                   flight_key=key, audio_ceiling=ceiling)
    row, = recorder.cache.rows(key, NOW)
    assert row["audio"] == (ceiling > 0) and row["controller"]
    assert row["text"] == "Delta 123 test 1"


def test_finished_worker_cannot_append_to_a_departed_session(tmp_path):
    configure(tmp_path)
    recorder = radio.FlightRecorder(tmp_path)
    recorder.latest = SECOND
    recorder.provider.poll = Mock(return_value=[clip()])
    recorder._fetch(KEY, "DAL123", NOW, "taxi_in")
    assert not recorder.cache.path.exists()


def test_prune_drops_expired_rows_or_orphaned_audio_only(tmp_path):
    cache = radio.RadioCache(tmp_path)
    early = NOW - timedelta(seconds=10)
    cache.append(KEY, "DAL123", [clip(1,early), clip(1,early), clip(2),
                                  clip(3,ident="DAL1234"), clip(4,NOW+timedelta(seconds=1))], NOW)
    cache.append(SECOND, "DAL123", [clip(4)], NOW)
    first, last = cache.rows(KEY,NOW)
    assert cache.sound(KEY,first) == clip().wav and not cache.sound(SECOND,first)
    assert "synthetic-id" not in (cache.path/(KEY+".json")).read_text()
    other = cache.path / "unrelated.txt"
    other.write_text("retain")
    later = early+radio.LIFE
    cache.prune({KEY}, later)
    assert cache.rows(KEY,later) == [last] and not cache.rows(SECOND,later)
    assert cache.sound(KEY,first) is None and cache.sound(KEY,last) == clip().wav
    cache.prune({KEY}, NOW+radio.LIFE)
    assert list(cache.path.iterdir()) == [other]


def test_corrupt_audio_falls_back_to_captions_and_preview_is_silent(tmp_path):
    configure(tmp_path)
    player = playback.RadioPlayback(tmp_path)
    player.cache.append(KEY, "DAL123", [clip()], NOW)
    path, = player.cache.path.glob("*.audio")
    path.write_text('"broken"')
    for flag in ("preview","taxi_replay"):
        scene = {flag:True}
        player.update(scene,KEY,NOW,0)
        assert not player.holding and "radio" not in scene
    scene = {}
    player.update(scene,KEY,NOW,1)
    assert scene["radio"]["text"] == "Delta 123 test 1" and not scene["radio"]["playing"]
    player.update(scene,KEY,NOW,6.1)
    assert not player.holding and "radio" not in scene


def test_removed_attribution_cancels_live_audio_and_clears_reused_frame(tmp_path):
    configure(tmp_path)
    player = playback.RadioPlayback(tmp_path)
    player.cache.append(KEY,"DAL123",[clip()],NOW)
    scene = {"paused": True}
    channel = Mock()
    with patch.object(playback,"_play",return_value=channel):
        player.update(scene,KEY,NOW,1)
        assert player.enabled and scene["radio"]["logo"].size == (12,8)
        (tmp_path/"enhanced-radar-white.png").unlink()
        player.update(scene,KEY,NOW,3.1)
        channel.stop.assert_called_once()
        assert not player.enabled and not player.holding and "radio" not in scene


def test_held_live_card_refreshes_without_replaying_old_calls(tmp_path):
    configure(tmp_path)
    player = playback.RadioPlayback(tmp_path)
    player.cache.append(KEY,"DAL123",[clip(0,NOW-timedelta(seconds=301)),clip(1)],NOW)
    channel = Mock()
    channel.get_busy.return_value = False
    with patch.object(playback, "_play", return_value=channel) as play:
        for tick in (0,1,2,3):
            frame = {"paused":True}
            player.update(frame,KEY,NOW,tick)
            if tick < 2.5:
                assert frame["radio"]["text"].endswith("test 1") and frame["radio"]["playing"]
        assert not player.holding
        player.stop()
        player.update({},KEY,NOW,4)
        play.assert_called_once_with(clip().wav)
        later = NOW+timedelta(seconds=6)
        player.cache.append(KEY,"DAL123",[clip(1),clip(2,later)],later)
        player.update({"paused":True},KEY,later,7)
        assert play.call_count == 2 and player.row["text"].endswith("test 2")
        configure(tmp_path, approved=False)
        player.update({},KEY,later,11)
        channel.stop.assert_called_once()
        assert not player.enabled and not player.holding


def test_history_pause_preserves_caption_and_seek_resets_only_this_replay(tmp_path):
    configure(tmp_path)
    player = playback.RadioPlayback(tmp_path)
    player.cache.append(KEY,"DAL123",[clip(1,NOW-timedelta(seconds=40)),clip(2)],NOW)
    channel = Mock()
    channel.get_busy.return_value = False
    def frame(tick, offset, serial=0, paused=False):
        scene = dict(history_replay=True, history_paused=paused, now=clock(offset))
        player.update(scene,KEY,NOW,tick,serial=serial)
        return scene.get("radio")
    with patch.object(playback,"_play",return_value=channel) as play:
        assert frame(1,-42) is None
        assert frame(2,-40)["text"].endswith("test 1")
        assert frame(14,-40,paused=True) and channel.pause.called
        assert frame(15,-40) and channel.unpause.called
        assert frame(17,-20) is None and play.call_count == 1
        assert frame(18,0)["text"].endswith("test 2")
        assert frame(19,-40,serial=1)["text"].endswith("test 1")
        assert channel.stop.called and play.call_count == 3 and not player.live_seen
        player.update({},None,NOW,20)
        assert not player.holding


def test_local_match_counts_include_transcript_only_without_buying_new_links(tmp_path):
    configure(tmp_path)
    player = playback.RadioPlayback(tmp_path)
    player.cache.append(KEY, "DAL123", [clip(1), clip(2,sound=False)], NOW)
    assert player.summary(KEY,NOW,0) == ""
    player.status(1)
    assert player.summary(KEY,NOW,1) == "MATCHED TRANSMISSIONS  2   /   SAVED AUDIO  1"
    assert player.summary(SECOND,NOW,1).endswith("AUDIO  0")


@pytest.mark.parametrize("controller, label", [(True,"ATC"), (False,"AIRCRAFT")])
def test_replay_captions_are_attributed_and_use_the_source_role(controller, label, monkeypatch):
    from PIL import ImageDraw
    from test_gate_graphics import _scene
    from flightwall.flight_hud import hud
    from flightwall.flight_scene import _camera
    scene = _scene("taxi_out",fix=True)
    scene.update(history_replay=True,history_duration=1000,history_elapsed=650,history_speed=16,
                 history_paused=True,history_gap=True,position_source="ADSB.lol",
                 radio=dict(id=KEY,at=NOW.isoformat(),playing=True,controller=controller,
                            logo=Image.new("RGBA",(20,4),"white"),text="Test "*38))
    labels = []
    paint = ImageDraw.ImageDraw.text
    def record(draw, xy, text, *args, **kwargs):
        labels.append(text)
        return paint(draw,xy,text,*args,**kwargs)
    monkeypatch.setattr(ImageDraw.ImageDraw,"text",record)
    hud(scene,(1440,730),False,False)
    assert {"REPLAY","PAUSED","Data provided by Enhanced Radar."}.issubset(labels)
    assert any("GAP" in line and "ODbL" in line for line in labels)
    assert any(line.startswith("AUDIO   /   "+label+"   /") for line in labels)
    assert not any("POSSIBLE RADIO" in line for line in labels)
    assert _camera(scene,(1440,730),8.25)[-1] == 1.


def test_sdl_fallback_and_volume_are_local_only(monkeypatch):
    pygame = pytest.importorskip("pygame")
    mixer = Mock()
    mixer.get_init.return_value = False
    monkeypatch.setattr(pygame,"mixer",mixer)
    assert _sdl_play(clip().wav) is mixer.Sound.return_value.play.return_value
    mixer.init.assert_called_once()
    mixer.Sound.return_value.set_volume.assert_called_once_with(.65)
    mixer.Sound.return_value.play.assert_called_once_with(maxtime=60000)
    mixer.init.side_effect = pygame.error("offline audio device")
    assert _sdl_play(clip().wav) is None


# Keep a reference before the autouse fixture prevents accidental audio output.
_sdl_play = playback._play


@pytest.mark.parametrize("has_audio", [True, False])
def test_primary_with_airframes_backup(tmp_path, monkeypatch, has_audio):
    configure(tmp_path)
    private_json(tmp_path/"radio-provider.json", dict(enabled=True, family_use_approved=True,
                                                      primary="enhanced", audio_per_flight=35,
                                                      monthly_limit_cents=2000))
    (tmp_path/"airframes.key").write_text("af_synthetic_example")
    (tmp_path/"airframes.key").chmod(0o600)
    state = tracked("takeoff")
    recorder = radio.FlightRecorder(tmp_path)
    recorder.provider.poll = Mock(return_value=[clip(1)] if has_audio else [])
    recorder.airframes.poll = Mock(return_value=[clip(2)])
    update(recorder, state)
    recorder.provider.poll.assert_called_once()
    assert recorder.airframes.poll.call_count == int(not has_audio)
    p = playback.RadioPlayback(tmp_path)
    play = Mock(return_value=Mock())
    monkeypatch.setattr(playback, "_play", play)
    frame = {}
    p.update(frame, flight_key(state), NOW, 1)
    assert frame["radio"]["source"] == ("Enhanced Radar" if has_audio else "Airframes.io")
    assert bool(frame["radio"]["logo"]) == has_audio
    assert play.call_count == int(has_audio)
