"""Synthetic live TV, bounded transport and fake HDMI only."""
from datetime import timedelta
from threading import Event
from types import SimpleNamespace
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


def test_alternate_radio_pass_recovers_exact_call(tmp_path, monkeypatch):
    radio, state, _, token = setup_radio(tmp_path, monkeypatch)
    radio.broadcast.observe(state, state["config"], NOW, 10, True)
    job = radio.broadcast.receiver
    call = bc.api.Call("c-71149", int(NOW.timestamp())-2, 2, "test-url")
    download = Mock(return_value=b"audio")
    monkeypatch.setattr(bc.api, "download", download)
    monkeypatch.setattr(bc.audio, "decode", lambda data: (b"pcm", b"speech"))
    original = Mock(return_value=b"unfiltered")
    monkeypatch.setattr(bc.audio, "original_speech", original)
    send = Mock(side_effect=["Tower, checking in", "Delta one two three, checking in"])
    monkeypatch.setattr(bc.audio, "transcribe", send)
    heard = bc.recognize(call, "fake", job.ident, job.allowed, job.reserve, job.report)
    assert heard and heard.text == "Delta one two three, checking in" and heard.pcm == b"pcm"
    download.assert_called_once_with(call)
    original.assert_called_once_with(b"audio")
    assert send.call_count == 2
    send.assert_called_with("fake", b"unfiltered", spoken_numbers=True)
    assert bc.read_private_exchange(tmp_path, bc.USAGE, 8192)[token]["seconds"] == 2
    stats = bc.read_private_exchange(tmp_path, "broadcastify-results.json", 16384)[token]
    assert stats["alternate_attempt"] == stats["alternate_matched"] == stats["matched"] == 1
    # A spent optional allowance must leave the live receiver running.
    assert bc._reserve(tmp_path, token, seconds=2398)
    send.side_effect = ["Tower, checking in"]
    assert not bc.recognize(call, "fake", job.ident, job.allowed, job.reserve)
    assert send.call_count == 3 and not job.cancel.is_set()
    assert bc.read_private_exchange(tmp_path, bc.USAGE, 8192)[token]["seconds"] == 2401


@pytest.mark.parametrize("words", [None, "", "Delta 1234", "American 123", "Delta 456, Delta 789"])
def test_no_alternate_for_provider_failure_or_other_flight(monkeypatch, words):
    monkeypatch.setattr(bc.api, "download", Mock(return_value=b"mp3"))
    monkeypatch.setattr(bc.audio, "decode", Mock(return_value=(b"pcm", b"speech")))
    send = Mock(return_value=words)
    monkeypatch.setattr(bc.audio, "transcribe", send)
    monkeypatch.setattr(bc.audio, "original_speech", lambda data: pytest.fail("unexpected retry"))
    assert not bc.recognize(Mock(), "fake", "DAL123", lambda: True, Mock(return_value=True))
    assert send.call_count == 1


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


def _poll_times(job, monkeypatch, offsets):
    """Drive one channel through fixed slots without sleeping or touching the network."""
    pending = iter(offsets)
    elapsed = [next(pending)]
    job.groups = ("c-71149",)
    job.deadline = 10_000.
    monkeypatch.setattr(bc, "time", SimpleNamespace(
        time=lambda: NOW.timestamp() + elapsed[0], monotonic=lambda: elapsed[0]))

    def advance(seconds):
        try:
            elapsed[0] = next(pending)
        except StopIteration:
            job.cancel.set()

    monkeypatch.setattr(job.cancel, "wait", advance)
    job._receive()


def test_recent_archive_recovers_late_upload_in_one_paid_slot(tmp_path, monkeypatch):
    radio, status, _, token = setup_radio(tmp_path, monkeypatch)
    radio.broadcast.observe(status, status["config"], NOW, 10, True)
    job = radio.broadcast.receiver
    ts = int(NOW.timestamp())
    first = bc.api.Call("c-71149", ts-2, 2, "test-url")
    late = bc.api.Call("c-71149", ts-700, 2, "test-url")
    # The same call may have a different expiring URL on its second appearance.
    again = bc.api.Call("c-71149", late.ts, 2, "other-url")
    live = Mock(return_value=[first])
    archive = Mock(return_value=[late, again, late])
    monkeypatch.setattr(bc.api, "live", live)
    monkeypatch.setattr(bc.api, "archive", archive)
    monkeypatch.setattr(bc.api, "download", lambda call: b"audio")
    monkeypatch.setattr(bc.audio, "decode", lambda data: (b"pcm", b"speech"))
    transcribe = Mock(side_effect=["Delta 1234, test", "Delta 123, test"])
    monkeypatch.setattr(bc.audio, "transcribe", transcribe)
    _poll_times(job, monkeypatch, [0, 40, 80])
    assert live.call_count == 2
    archive.assert_called_once_with({"api_key": "synthetic"}, first.group, ts-750, ts-570)
    assert transcribe.call_count == 2 and [clip.ts for clip in job.ready] == [late.ts]
    assert bc.read_private_exchange(tmp_path, bc.USAGE, 8192)[token] == dict(polls=3, clips=2, seconds=2)
    assert bc.read_private_exchange(tmp_path, "broadcastify-results.json", 16384)[token]["archive_ok"] == 1
    assert all(b"Delta 123" not in p.read_bytes() and b"other-url" not in p.read_bytes()
               for p in tmp_path.iterdir() if p.is_file())


def test_archive_delay_preserves_live_cursor(tmp_path, monkeypatch):
    radio, state, _, _ = setup_radio(tmp_path, monkeypatch)
    radio.broadcast.observe(state, state["config"], NOW, 10, True)
    live, archive = Mock(return_value=[]), Mock(return_value=[])
    monkeypatch.setattr(bc.api, "live", live)
    monkeypatch.setattr(bc.api, "archive", archive)
    _poll_times(radio.broadcast.receiver, monkeypatch, [0, 40, 80])
    ts = int(NOW.timestamp())
    start, end = archive.call_args.args[-2:]
    assert ts + 40 - bc._AGE < start < end < ts + 40 - 600
    assert end - start == 180
    assert live.call_args_list[1].args[-2:] == (ts - 20, ts + 80)


def test_archive_budget_survives_display_interruptions(tmp_path, monkeypatch):
    radio, state, _, token = setup_radio(tmp_path, monkeypatch)
    live, archive = Mock(return_value=[]), Mock(return_value=[])
    monkeypatch.setattr(bc.api, "live", live)
    monkeypatch.setattr(bc.api, "archive", archive)
    for i, times in enumerate(([0, 40], [80, 120], [360, 400], [720, 760], [1080, 1120])):
        radio.broadcast.observe(state, state["config"], NOW, 10+i, True)
        _poll_times(radio.broadcast.receiver, monkeypatch, times)
        radio.broadcast.close()
    assert archive.call_count == 3
    assert live.call_count == 7
    assert bc.read_private_exchange(tmp_path, bc.USAGE, 8192)[token]["polls"] == 10


def test_archive_backoff_never_falls_through_to_live(tmp_path, monkeypatch):
    radio, state, _, token = setup_radio(tmp_path, monkeypatch)
    radio.broadcast.observe(state, state["config"], NOW, 10, True)
    live, archive = Mock(return_value=[]), Mock(side_effect=bc.api.Backoff)
    monkeypatch.setattr(bc.api, "live", live)
    monkeypatch.setattr(bc.api, "archive", archive)
    _poll_times(radio.broadcast.receiver, monkeypatch, [0, 40, 80, 335, 340])
    assert archive.call_count == 1 and live.call_count == 2
    assert live.call_args.args[-1] == int(NOW.timestamp())+340
    assert bc.read_private_exchange(tmp_path, bc.USAGE, 8192)[token]["polls"] == 3


def test_touchdown_without_a_runway_hint_still_gets_late_tower_audio(tmp_path, monkeypatch):
    radio, state, _, token = setup_radio(tmp_path, monkeypatch)
    radio.broadcast.observe(state, state["config"], NOW, 10, True)
    job = radio.broadcast.receiver
    ts = int(NOW.timestamp())
    group = "c-71149"
    # The three best-effort checks already ran on approach. The crew
    # leaves the tower channel before its archive catches up.
    job.catchups[group] = (bc._CATCHUPS_PER_CHANNEL, ts-200)
    scene = dict(phase="rollout", destination="ATL", origin="GRR")
    job.tune((group,), (), ts, bc._surface_channels(scene, (group,)))
    def handoff(*args):
        job.tune((), (), ts+30)
        return []
    live = Mock(side_effect=handoff)
    archive = Mock(return_value=[bc.api.Call(group, ts+3, 2, "private-url")])
    monkeypatch.setattr(bc.api, "live", live)
    monkeypatch.setattr(bc.api, "archive", archive)
    monkeypatch.setattr(bc.api, "download", lambda call: b"audio")
    monkeypatch.setattr(bc.audio, "decode", lambda data: (b"pcm", b"speech"))
    # The callsign at the end must still be recognized by the bookmark
    # and highlights check, even if the TV caption is shorter.
    transcript = "Readback, " * 21 + "cleared to land runway two six right Delta 123."
    monkeypatch.setattr(bc.audio, "transcribe", Mock(return_value=transcript))
    remember = Mock()
    monkeypatch.setattr("flightwall.radio_review.remember", remember)
    _poll_times(job, monkeypatch, [0, 590, 815, 895, 1100])
    assert live.call_count == archive.call_count == remember.call_count == 1
    start, end = archive.call_args.args[-2:]
    assert ts+815-bc._AGE < start <= ts+3 <= end == ts+815-bc._ARCHIVE_DELAY
    [clip] = job.ready
    assert clip.text == transcript and len(clip.caption(NOW)["text"]) == 200
    stats = bc.read_private_exchange(tmp_path, "broadcastify-results.json", 16384)[token]
    assert stats["live_ok"] == stats["archive_ok"] == stats["recovered_123850"] == 1
    assert bc.read_private_exchange(tmp_path, bc.USAGE, 8192)[token] == dict(polls=2, clips=1, seconds=1)


def test_delayed_scans_yield_to_live_audio(tmp_path, monkeypatch):
    radio, state, _, _ = setup_radio(tmp_path, monkeypatch)
    radio.broadcast.observe(state, state["config"], NOW, 10, True)
    job = radio.broadcast.receiver
    job.groups = ("c-71146", "c-71147")
    job.priority = ()
    job.deadline = 10000
    seen = []
    elapsed = [0]
    monkeypatch.setattr(bc, "time", SimpleNamespace(
        time=lambda: NOW.timestamp() + elapsed[0], monotonic=lambda: elapsed[0]))
    def advance(seconds):
        elapsed[0] += 20
        if elapsed[0] >= 120:
            job.cancel.set()
    def read(kind):
        def fetch(*args):
            seen.append(kind)
            return []
        return fetch
    monkeypatch.setattr(job.cancel, "wait", advance)
    monkeypatch.setattr(bc.api, "live", read("live"))
    monkeypatch.setattr(bc.api, "archive", read("archive"))
    job._receive()
    assert seen == ["live", "live", "archive", "live", "live", "archive"]


def test_archive_shares_live_grant_and_poll_ceiling(tmp_path, monkeypatch):
    radio, state, _, token = setup_radio(tmp_path, monkeypatch)
    radio.broadcast.observe(state, state["config"], NOW, 10, True)
    assert bc._reserve(tmp_path, token, polls=bc._LIMITS["polls"]-1)
    live, archive = Mock(return_value=[]), Mock(return_value=[])
    monkeypatch.setattr(bc.api, "live", live)
    monkeypatch.setattr(bc.api, "archive", archive)
    _poll_times(radio.broadcast.receiver, monkeypatch, [0, 40])
    assert live.call_count == 1 and not archive.called
    assert bc.read_private_exchange(tmp_path, bc.USAGE, 8192)[token]["polls"] == bc._LIMITS["polls"]


@pytest.mark.parametrize("zone,minutes,lookback", [("UTC", 59, 60), ("Asia/Dhaka", 5, 0)])
def test_both_poll_types_respect_preflight_and_local_day(tmp_path, monkeypatch, zone, minutes, lookback):
    radio, state, _, _ = setup_radio(tmp_path, monkeypatch)
    radio.broadcast.observe(state, state["config"], NOW, 10, True)
    job = radio.broadcast.receiver
    local = NOW.astimezone(bc.ZoneInfo(zone))
    job.departure = (NOW + timedelta(minutes=minutes)).isoformat()
    job.token = bc.leg_id("DAL123", "ATL", "GRR", job.departure)
    private_json(tmp_path / bc.GRANT, dict(schema=1, timezone=zone,
                                          operating_day=local.date().isoformat(), legs=[job.token]))
    job.generation = job._files()
    live, archive = Mock(return_value=[]), Mock(return_value=[])
    monkeypatch.setattr(bc.api, "live", live)
    monkeypatch.setattr(bc.api, "archive", archive)
    boundary = bc._ARCHIVE_DELAY + bc._CATCHUP_SECONDS - lookback
    _poll_times(job, monkeypatch, [0, 40, boundary - 40, boundary])
    earliest = int(NOW.timestamp()) - lookback
    assert live.call_count == 3 and archive.call_count == 1
    assert live.call_args_list[0].args[-2] == archive.call_args.args[-2] == earliest


def _captured(root, monkeypatch, *, count=1, early=True, zone="Pacific/Honolulu", highlights=False):
    radio, state, departure, token = setup_radio(root, monkeypatch)
    grant = dict(schema=2, timezone=zone, legs={token: int(bc.stamp(departure).timestamp())})
    private_json(root / bc.GRANT, grant)
    if early:
        private_json(root / bc.EARLY_TRACKING_FILE, grant)
    if highlights:
        private_json(root / bc.HIGHLIGHTS_FILE, grant)
    radio.broadcast.observe(state, state["config"], NOW, 10, True)
    job = radio.broadcast.receiver
    ts = int(NOW.timestamp())
    calls = [bc.api.Call("c-71149", ts-50+i, 2, "test-url") for i in range(count)]
    monkeypatch.setattr(bc.api, "live", Mock(return_value=calls))
    monkeypatch.setattr(bc.api, "download", Mock(return_value=b"audio"))
    monkeypatch.setattr(bc.audio, "decode", lambda raw: (b"pcm", b"speech"))
    monkeypatch.setattr(bc.audio, "transcribe", Mock(return_value="Delta 123, test"))
    _poll_times(job, monkeypatch, [0])
    assert job.ready
    radio.broadcast.close()
    scene = dict(day_reel=True, history_replay=True, history_key=job.key, number="DL123",
                 origin="ATL", destination="GRR", now=(NOW-timedelta(seconds=35)).isoformat(),
                 reel_start=ts-60, reel_end=ts-10, reel_elapsed=15.)
    return radio.broadcast, scene


def test_afternoon_audio_needs_both_live_and_highlight_grants(tmp_path, monkeypatch):
    radio, scene = _captured(tmp_path, monkeypatch, count=2, early=False, zone="UTC", highlights=True)
    monkeypatch.setattr(bc, "play_hdmi", lambda pcm, cancel: cancel.wait(2))
    assert not (tmp_path / bc.EARLY_TRACKING_FILE).exists()
    assert radio.replay(scene, NOW)
    stopped, thread = radio.cancel, radio.playing
    (tmp_path / bc.HIGHLIGHTS_FILE).unlink()
    assert not radio.replay(scene, NOW)
    thread.join(2)
    assert stopped.is_set() and not radio.replays.items


def test_replay_reserves_hdmi_wakeup_and_drain(tmp_path, monkeypatch):
    radio, scene = _captured(tmp_path, monkeypatch)
    clip = radio.replays.items[0].clip
    clip.pcm = bytes(4 * bc._HDMI_BYTES_PER_SECOND)
    # This call would start 27.5 s into a 30 s chapter. Four seconds of
    # speech need nine seconds total, plus one second of frame slack.
    scene.update(reel_start=clip.ts-55, reel_end=clip.ts+5,
                 now=(NOW-timedelta(seconds=65)).isoformat())
    output = Mock(return_value=True)
    monkeypatch.setattr(bc, "play_hdmi", output)
    assert not radio.replay(scene | {"reel_elapsed": 19.9}, NOW)
    assert radio.replay(scene | {"reel_elapsed": 20.}, NOW)
    radio.playing.join(2)
    output.assert_called_once_with(clip.pcm, radio.cancel)


def test_replay_defers_when_remaining_time_only_fits_speech(tmp_path, monkeypatch):
    radio, scene = _captured(tmp_path, monkeypatch)
    radio.replays.items[0].clip.pcm = bytes(4 * bc._HDMI_BYTES_PER_SECOND)
    output = Mock()
    monkeypatch.setattr(bc, "play_hdmi", output)
    assert not radio.replay(scene | {"reel_elapsed": 25.}, NOW)
    output.assert_not_called()
    assert len(radio.replays.items) == 1


def test_replay_chapter_uses_one_exact_call_once_in_memory(tmp_path, monkeypatch):
    radio, scene = _captured(tmp_path, monkeypatch, count=2)
    played, release = Event(), Event()

    def play(data, cancel):
        assert data == b"pcm"
        played.set()
        release.wait(2)

    output = Mock(side_effect=play)
    monkeypatch.setattr(bc, "play_hdmi", output)
    assert not radio.replay(scene | {"reel_elapsed": 0}, NOW)
    assert radio.replay(scene, NOW) and played.wait(1)
    assert scene["radio"]["replay"] and scene["radio"]["text"] == "Delta 123, test"
    first = scene["radio"]["id"]
    assert radio.replay(scene, NOW)
    release.set()
    radio.playing.join(2)
    assert not radio.replay(scene, NOW) and not radio.replay(scene, NOW)
    assert "radio" not in scene
    assert output.call_count == 1
    radio.stop()
    assert radio.replay(scene, NOW) and first != scene["radio"]["id"]
    radio.playing.join(2)
    radio.stop()
    assert not radio.replay(scene, NOW)
    assert not radio.replays.items
    assert bc.api.live.call_count == 1 and bc.api.download.call_count == bc.audio.transcribe.call_count == 2
    assert all(b"Delta 123" not in p.read_bytes() and b"test-url" not in p.read_bytes()
               for p in tmp_path.iterdir() if p.is_file())


@pytest.mark.parametrize("change", [dict(number="DAL1234"), dict(origin="GRR", destination="ATL"),
                                    dict(history_key="other"), dict(day_reel=False), dict(preview=True),
                                    dict(history_replay=False), dict(reel_elapsed=30), dict(taxi_replay=True),
                                    dict(reel_start=NOW.timestamp()-40), dict(now=NOW.isoformat())])
def test_replay_mismatched_scene_cannot_consume_audio(tmp_path, monkeypatch, change):
    radio, scene = _captured(tmp_path, monkeypatch)
    output = Mock()
    monkeypatch.setattr(bc, "play_hdmi", output)
    assert not radio.replay(scene | change, NOW)
    assert not output.called and len(radio.replays.items) == 1


@pytest.mark.parametrize("removed", [bc.GRANT, bc.KEY, bc.EARLY_TRACKING_FILE, "openai.key", "next_day"])
def test_replay_revocation_stops_output_and_forgets_clips(tmp_path, monkeypatch, removed):
    radio, scene = _captured(tmp_path, monkeypatch, count=2)
    monkeypatch.setattr(bc, "play_hdmi", lambda pcm, cancel: cancel.wait(2))
    assert radio.replay(scene, NOW)
    cancel, thread = radio.cancel, radio.playing
    after = NOW
    if removed == "next_day":
        after += timedelta(days=1)
    else:
        (tmp_path / removed).unlink()
    assert not radio.replay(scene, after)
    thread.join(2)
    assert cancel.is_set() and not radio.replays.items and not radio.playing and "radio" not in scene


def test_replay_requires_opt_in_and_bounds_ram(tmp_path, monkeypatch):
    for args in (dict(early=False), dict(zone="UTC")):
        radio, scene = _captured(tmp_path, monkeypatch, **args)
        assert not radio.replays.items
    radio, scene = _captured(tmp_path, monkeypatch, count=10)
    assert len(radio.replays.items) == 8
    radio.observe({}, {}, NOW+timedelta(days=1), 20, False)
    assert not radio.replays.items
