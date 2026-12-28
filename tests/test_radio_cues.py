"""Independent receivers, synthetic captions, no external services."""
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pygame
import pytest

from flightwall import airframes, airframes_listen, broadcastify_radio as bc, radio_review as review
from flightwall.config import private_json
from flightwall.flight_radio import RadioCache
from flightwall.past_flights import PastFlights
from flightwall.radio_cues import Cue, candidates, cues, unique_candidate
from flightwall.radio_provider import Clip as Reference
from test_radio_provider import configure
from flightwall.radio_playback import RadioPlayback
from test_broadcastify_radio import NOW, setup_radio, _poll_times
from test_past_flights import CONFIG, page


GROUP = "c-71149"
TEXT = "Delta one two three, runway two six right, cleared to land."
HEARD = int(NOW.timestamp()) - 690


def _job(root, monkeypatch, *, age=690, **changes):
    radio, status, departure, token = setup_radio(root, monkeypatch)
    radio.broadcast.observe(status, status["config"], NOW, 10, True)
    job = radio.broadcast.receiver
    (root/"airframes.key").write_text("af_synthetic_example")
    (root/"airframes.key").chmod(0o600)
    private_json(root/airframes_listen.OPT_IN, dict(schema=2, timezone="UTC",
                 legs={token:int(bc.stamp(departure).timestamp())}))
    row = dict(id=1, callsigns=["DAL123"], text=TEXT, frequencyId="airport:KATL:TWR:123850",
               heardAt=(NOW-timedelta(seconds=age)).isoformat(), feedId="synthetic") | changes
    client = airframes.AirframesClient(root)
    client._rows = Mock(return_value=[row])
    RadioCache(root).append(job.key, job.ident, client.poll(job.ident, NOW), NOW, airframes=True)
    return job


def _read(job):
    return cues(job.root, job.key, job.ident, job.departure, job.token, int(NOW.timestamp()), HEARD-30)


def _enhanced(job, text=TEXT):
    configure(job.root, primary="enhanced", audio_per_flight=0)
    clip = Reference("sample", job.ident, NOW-timedelta(seconds=690), 12, True, text,
                     frequency="airport:KATL:TWR:123850", single_callsign=True, duration_ms=4100)
    RadioCache(job.root).append(job.key, job.ident, [clip], NOW)
    return _read(job)


def test_delayed_receiver_and_wrong_runway(tmp_path, monkeypatch):
    job = _job(tmp_path, monkeypatch, age=888)
    hint, = _enhanced(job, "Delta 123, runway 26R cleared to land")
    assert hint.duration_ms == 4100 and hint.agrees(TEXT, job.ident)
    assert not hint.agrees(TEXT.replace("right", "left"), job.ident)
    assert not hint.agrees(TEXT.replace("cleared", "not cleared"), job.ident)
    assert not hint.agrees(TEXT.replace("one two three", "one two three four"), job.ident)
    assert not hint.agrees("Delta 123 thank you", job.ident)
    row = bc.api.Call(GROUP, HEARD+26, 4, "late")
    assert candidates(hint, [row, row]) == [row]
    assert not candidates(hint, [bc.api.Call(GROUP, HEARD+31, 4, "later"),
                                 bc.api.Call(GROUP, HEARD+26, 9, "long"),
                                 bc.api.Call("c-71148", HEARD, 4, "wrong")])
    assert not list((tmp_path/"radio-cache").glob("*.audio"))
    configure(tmp_path, primary="enhanced", audio_per_flight=1)
    assert not _read(job)
    (tmp_path/"enhanced-radar.key").unlink()
    assert not _read(job)


def test_departure_decimal_and_altitude_survive_spoken_number_style():
    cue = Cue("c-321787", HEARD, "Departure, Delta 123, 4.2 for 14,000", "ref", 3900)
    assert cue.agrees("Departure, Delta one two three, four-point-two for fourteen thousand", "DAL123")
    for mismatch in ("42 for 14,000", "4.2 for 1,400", "4.2 not for 14,000", "4.2 for 15,000"):
        assert not cue.agrees("Departure, Delta 123, " + mismatch, "DAL123")


def test_live_enhanced_search_rejects_competing_flight(tmp_path, monkeypatch):
    job = _job(tmp_path, monkeypatch, age=888)
    hint, = _enhanced(job)
    archive = [bc.api.Call(GROUP, HEARD, 4, "other"), bc.api.Call(GROUP, HEARD+20, 4, "original")]
    monkeypatch.setattr(bc.api, "archive", Mock(return_value=archive))
    monkeypatch.setattr(bc.api, "live", Mock(return_value=[]))
    monkeypatch.setattr(bc.api, "download", lambda r: r.url.encode())
    monkeypatch.setattr(bc.audio, "decode", lambda raw: (b"pcm", raw))
    def blind(key, audio):
        assert key == "fake"
        return TEXT if audio == b"original" else "Delta 987 runway 26 right cleared to land"
    monkeypatch.setattr(bc.audio, "transcribe", blind)
    job.replays.remember = Mock()
    _poll_times(job, monkeypatch, [0, 40])
    bc.api.archive.assert_called_once_with({"api_key":"synthetic"}, GROUP, HEARD-42, HEARD+30)
    clip, = job.ready
    assert clip.cue_id == hint.uid and clip.ts == HEARD+20 and clip.text == TEXT
    assert job.replays.remember.call_count == 1


@pytest.mark.parametrize("case", ["verified", "disputed", "revoked"])
def test_enhanced_private_review(tmp_path, monkeypatch, case):
    job = _job(tmp_path, monkeypatch, age=2000)
    _enhanced(job)
    start = int(bc.stamp(job.departure).timestamp())
    for name in (bc.GRANT, review.GRANT, airframes_listen.OPT_IN):
        private_json(tmp_path/name, dict(schema=2, timezone="UTC", legs={job.token:start}))
    flight = SimpleNamespace(key=job.key, number="DL123", origin="ATL", destination="GRR",
                             start=NOW-timedelta(minutes=20), end=NOW, duration=1200., label="example")
    now = NOW+timedelta(days=1)
    monkeypatch.setattr(review, "datetime", type("Clock", (datetime,), {"now": staticmethod(lambda zone: now)}))
    monkeypatch.setattr(review, "time", SimpleNamespace(time=now.timestamp, monotonic=lambda: 1.))
    player = PastFlights(tmp_path).review
    archive = [bc.api.Call(GROUP, HEARD-3, 4, "one"), bc.api.Call(GROUP, HEARD+13, 4, "two")]
    monkeypatch.setattr(bc.api, "archive", Mock(return_value=archive))
    monkeypatch.setattr(bc.api, "download", lambda r: r.url.encode())
    monkeypatch.setattr(bc.audio, "decode", lambda data: (b"pcm", data))
    def recognize(key, data):
        if case == "revoked":
            (tmp_path/"radio-provider.json").unlink()
        return TEXT if case == "disputed" or data == b"two" else TEXT.replace("right", "left")
    monkeypatch.setattr(bc.audio, "transcribe", recognize)
    player.open(flight, now)
    player.check(flight, now)
    player.lookup()
    player.worker.join(2)
    player.check(flight, now)
    assert len(player.rows) == int(case == "verified")
    if case == "verified":
        assert player.rows[0].ts == HEARD+13
        assert TEXT not in (tmp_path/review.BOOK).read_text()


@pytest.mark.parametrize("changes", [
    {"frequencyId": "airport:KGRR:TWR:123850"}, {"frequencyId": "airport:KATL:GND:123850"},
    {"frequencyId": "artcc:ZTL:CTR:123850"}, {"callsigns": ["DAL123", "DAL456"]},
    {"text": "Delta 123"}, {"text": "Delta 1234, cleared to land."},
    {"text": TEXT + " " * 200}, {"age": 880}, {"age": -5},
])
def test_wrong_scope_and_ambiguous_captions_never_guide_a_lookup(tmp_path, monkeypatch, changes):
    assert not _read(_job(tmp_path, monkeypatch, **changes))


def test_both_providers_same_leg_and_grants_required(tmp_path, monkeypatch):
    job = _job(tmp_path, monkeypatch)
    cue, = _read(job)
    assert cue == Cue(GROUP, HEARD, TEXT) and TEXT not in repr(cue)
    assert not cues(job.root, "b"*32, job.ident, job.departure, job.token, int(NOW.timestamp()), HEARD-30)
    assert not cues(job.root, job.key, job.ident, job.departure, "0"*64, int(NOW.timestamp()), HEARD-30)
    (tmp_path/airframes_listen.OPT_IN).unlink()
    assert not _read(job)


def test_clearance_readback_and_ambiguous_recordings():
    hint = Cue(GROUP, HEARD, TEXT)
    assert hint.agrees("Runway 26 right cleared to land, DAL123.", "DAL123")
    for other in ["Delta 123 runway 26 left cleared to land", "Delta 123 runway 26 right NOT cleared to land",
                  "Delta 1234 runway 26 right cleared to land", "Delta 123", "Delta 123, hold short"]:
        assert not hint.agrees(other, "DAL123")
    first = bc.api.Call(GROUP, HEARD-3, 3, "first")
    second = bc.api.Call(GROUP, HEARD+1, 3, "other")
    assert unique_candidate(hint, [first, second]) is None
    assert unique_candidate(hint, [first, first]) == first
    assert unique_candidate(hint, [bc.api.Call("c-71148", HEARD-3, 3, "wrong")]) is None
    assert not hint.overlaps(bc.api.Call(GROUP, HEARD-9, 3, "late"))


@pytest.mark.parametrize("mode", ["ok", "ambiguous", "mismatch", "wrong_ident", "early"])
def test_caption_guided_archive_spends_one_slot_and_checks_original(tmp_path, monkeypatch, mode):
    job = _job(tmp_path, monkeypatch, age=620 if mode == "early" else 690)
    call = bc.api.Call(GROUP, HEARD-3, 3, "original")
    rows = [call, bc.api.Call(GROUP, HEARD-22, 2, "unrelated")]
    if mode == "ambiguous":
        rows.append(bc.api.Call(GROUP, HEARD+1, 2, "adjacent"))
    words = {"mismatch": "Delta 123, runway 26 left cleared to land.",
             "wrong_ident": "Delta 456 runway 26 right cleared to land."}.get(
                 mode, "Delta 123 runway 26 right cleared to land.")
    monkeypatch.setattr(bc.api, "archive", Mock(return_value=rows))
    monkeypatch.setattr(bc.api, "live", Mock(return_value=[]))
    monkeypatch.setattr(bc.api, "download", Mock(return_value=b"original bytes"))
    monkeypatch.setattr(bc.audio, "decode", Mock(return_value=(b"hdmi", b"speech")))
    monkeypatch.setattr(bc.audio, "transcribe", Mock(return_value=words))
    job.replays.remember = Mock()
    _poll_times(job, monkeypatch, [0] if mode == "early" else [0, 40])
    if mode == "early":
        assert not bc.api.archive.called and not bc.api.download.called
        return
    bc.api.archive.assert_called_once_with({"api_key":"synthetic"}, GROUP, HEARD-30, HEARD+30)
    assert bc.api.live.call_count == 1
    assert not job.catchups  # The narrow read never replaces broad archive coverage.
    usage = bc.read_private_exchange(tmp_path, bc.USAGE, 8192)[job.token]
    assert usage["polls"] == 2
    if mode == "ambiguous":
        assert not bc.api.download.called and usage["clips"] == 0
    else:
        bc.api.download.assert_called_once_with(call)
        bc.audio.transcribe.assert_called_once_with("fake", b"speech")
    assert len(job.ready) == job.replays.remember.call_count == int(mode == "ok")
    if mode == "ok":
        assert job.ready[0].text == words and job.ready[0].pcm == b"hdmi"
        assert job.ready[0].digest == bc.sha256(b"original bytes").hexdigest()
        results = bc.read_private_exchange(tmp_path, "broadcastify-results.json", 16384)[job.token]
        assert results["caption_lookup"] == results["caption_confirmed"] == 1


def test_current_hint_reaches_back_once_and_orders_live_audio(tmp_path, monkeypatch):
    job = _job(tmp_path, monkeypatch, age=100)
    now = int(NOW.timestamp())
    first = bc.api.Call(GROUP, now-113, 2, "unrelated")
    target = bc.api.Call(GROUP, now-102, 2, "target")
    live = Mock(return_value=[first, target])
    monkeypatch.setattr(bc.api, "live", live)
    monkeypatch.setattr(bc.api, "archive", Mock(return_value=[]))
    monkeypatch.setattr(bc.api, "download", Mock(side_effect=lambda c: c.url.encode()))
    monkeypatch.setattr(bc.audio, "decode", lambda raw: (b"hdmi", raw))
    monkeypatch.setattr(bc.audio, "transcribe", lambda key, speech: TEXT if speech == b"target" else "DL456")
    _poll_times(job, monkeypatch, [0, 40, 80])
    assert live.call_args_list[0].args[-2:] == (now-130, now)
    assert live.call_args_list[-1].args[-2:] == (now-20, now+80)
    assert [c.args[0] for c in bc.api.download.call_args_list] == [target, first]
    assert len(job.ready) == 1


@pytest.mark.parametrize("case", ["match", "revoked", "ambiguous", "different", "expired",
                                   "two_legs", "stopped", "wrong_time", "limited", "duplicate"])
def test_radio_only_late_lookup_without_existing_bookmark(tmp_path, monkeypatch, case):
    job = _job(tmp_path, monkeypatch)
    start = int(bc.stamp(job.departure).timestamp())
    legs = {job.token: start}
    if case == "two_legs":
        other = (bc.stamp(job.departure)-timedelta(hours=9)).isoformat()
        legs[bc.leg_id(job.ident, "ATL", "GRR", other)] = start-9*3600
    for name in (bc.GRANT, review.GRANT, airframes_listen.OPT_IN):
        private_json(tmp_path / name, dict(schema=2, timezone="UTC", legs=legs))
    flight = SimpleNamespace(key=job.key, number="DL123", origin="ATL", destination="GRR",
                             start=NOW-timedelta(minutes=20), end=NOW, duration=1200., label="example")
    now = NOW+timedelta(days=29 if case == "expired" else 1)
    monkeypatch.setattr(review, "datetime", type("Clock", (datetime,), {"now": staticmethod(lambda zone: now)}))
    monkeypatch.setattr(review, "time", SimpleNamespace(time=now.timestamp, monotonic=lambda: 1.))
    past = PastFlights(tmp_path)
    past.flights = (flight,)
    player = past.review
    call = bc.api.Call(GROUP, HEARD-3, 3, "private-url")
    def archive(credentials, group, first, last):
        center = call.ts if player.rows else HEARD
        assert group == GROUP and (first, last) == (center-30, center+30)
        if case == "revoked":
            (tmp_path / review.GRANT).unlink()
        if case == "stopped":
            player.close()
        if case == "ambiguous":
            return [call, bc.api.Call(GROUP, HEARD, 2, "nearby")]
        if case == "wrong_time":
            return [bc.api.Call(GROUP, HEARD-23, 3, "earlier")]
        return [call]
    monkeypatch.setattr(bc.api, "archive", Mock(side_effect=archive))
    monkeypatch.setattr(bc.api, "download", Mock(return_value=b"original bytes"))
    monkeypatch.setattr(bc.audio, "decode", Mock(return_value=(b"hdmi", b"speech")))
    words = "Delta 123, runway 26 left cleared to land" if case == "different" else TEXT
    monkeypatch.setattr(bc.audio, "transcribe", Mock(return_value=words))
    monkeypatch.setattr(review, "play_hdmi", Mock(return_value=True))
    if case == "limited":
        private_json(tmp_path / bc.USAGE, {job.token: dict(bc._LIMITS)})
    if case == "duplicate":
        job.generation = job._files()
        review.remember(tmp_path, job, bc.Clip(GROUP, HEARD-3, TEXT, b"pcm", "b"*64), NOW)
        assert (tmp_path/review.BOOK).exists()
    player.open(flight, now)
    def key(k):
        return past.handle(pygame.event.Event(pygame.KEYDOWN, key=k), CONFIG, now, 1.)
    if case in ("expired", "two_legs", "duplicate"):
        assert not player.lookups
        return
    assert not player.rows and "CHECK AIRFRAMES.IO" in page(past)
    assert key(pygame.K_m)
    assert not bc.api.archive.called  # No frame lease yet.
    player.check(flight, now)
    assert key(pygame.K_m)
    player.worker.join(2)
    player.check(flight, now)
    assert not review.play_hdmi.called
    if case != "match":
        assert not player.rows and not (tmp_path/review.BOOK).exists()
        if case != "different":
            assert not bc.api.download.called
        return
    assert "VERIFIED CALL" in page(past)
    assert len(player.rows) == 1 and not player.lookups
    assert player.rows[0].ts == call.ts
    assert all(x not in (tmp_path/review.BOOK).read_text() for x in (TEXT, "private-url", "original bytes"))
    key(pygame.K_RETURN)
    player.worker.join(2)
    assert player.completed
    bc.audio.transcribe.assert_called_once_with("fake", b"speech")
    review.play_hdmi.assert_called_once()


@pytest.mark.parametrize("winner", ["airframes", "broadcastify", "interrupted"])
def test_confirmed_pair_plays_once_after_successful_output(tmp_path, monkeypatch, winner):
    job = _job(tmp_path, monkeypatch)
    cue, = _read(job)
    clip = bc.Clip(GROUP, HEARD-3, TEXT, b"pcm", cue_id=cue.uid)
    player = RadioPlayback(tmp_path)
    player.broadcast.receiver = job
    job.ready.append(clip)
    scene = dict(number="DL123", origin="ATL", destination="GRR")
    job.output = Mock(return_value=winner != "interrupted")
    if winner == "airframes":
        player.broadcast.heard.append((job.key, cue.uid))
        assert not player.broadcast.present(scene, job.key, job.departure, NOW)
        assert not job.output.called
    else:
        assert player.broadcast.present(scene, job.key, job.departure, NOW)
        player.broadcast.playing.join(1)
        assert job.output.called
        monkeypatch.setattr(airframes_listen.LiveCall, "begin", Mock(return_value=None))
        player.update(scene, job.key, NOW, 1., live_departure=job.departure)
        assert airframes_listen.LiveCall.begin.called == (winner == "interrupted")
