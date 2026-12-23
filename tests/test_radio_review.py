"""No real identities, archive traffic, speech services or HDMI output."""
from datetime import datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock

import pygame
import pytest

from flightwall import broadcastify_radio as bc, radio_review as review
from flightwall.config import private_json
from flightwall.airframes import routine_uplink
from test_atl_radio import _scene, NOW as TAXI_TIME
from test_broadcastify_radio import setup_radio, NOW, _captured, _poll_times
from test_past_flights import CONFIG, page
from flightwall.past_flights import PastFlights


@pytest.fixture
def library(tmp_path, monkeypatch):
    player, state, departure, token = setup_radio(tmp_path, monkeypatch)
    grant = dict(schema=2, timezone="UTC", legs={token: int(bc.stamp(departure).timestamp())})
    for name in (bc.GRANT, review.GRANT):
        private_json(tmp_path / name, grant)
    key = bc.flight_key(state)
    flight = SimpleNamespace(number="DL123", key=key, origin="ATL", destination="GRR",
                             start=bc.stamp(departure)-timedelta(minutes=5), end=NOW,
                             duration=100., label="DL123 ATL-GRR")
    at = int(NOW.timestamp())-10
    clip = bc.Clip("c-71149", at, "sensitive", b"speech", sha256(b"verified").hexdigest())
    job = SimpleNamespace(key=key, token=token, departure=departure, allowed=lambda: True)
    review.remember(tmp_path, job, clip, NOW)
    review.remember(tmp_path, job, clip, NOW)
    now = NOW+timedelta(days=1)
    monkeypatch.setattr(review, "datetime", type("Clock", (datetime,), {"now": staticmethod(lambda zone: now)}))
    monkeypatch.setattr(review, "time", SimpleNamespace(time=now.timestamp, monotonic=lambda: 1.))
    call = bc.api.Call(clip.group, at, 2, "private-url")
    monkeypatch.setattr(bc.api, "archive", Mock(return_value=[call]))
    monkeypatch.setattr(bc.api, "download", Mock(return_value=b"verified"))
    monkeypatch.setattr(bc.audio, "decode", Mock(return_value=(b"pcm", b"speech")))
    monkeypatch.setattr(review, "play_hdmi", Mock(return_value=True))
    return flight, now, call


def test_radio_only_select_play_and_repeat(tmp_path, library):
    flight, now, call = library
    past = PastFlights(tmp_path)
    past._history = Mock()
    past._history.flights.return_value = [flight]
    def key(k):
        return past.handle(pygame.event.Event(pygame.KEYDOWN, key=k), CONFIG, now, 20.)
    assert key(pygame.K_r)
    r = past.review
    assert r.opened and not past.active and len(r.rows) == 1
    assert "RADIO ONLY" in page(past) and "123.850" in page(past)
    assert not bc.api.archive.called
    for _ in range(2):
        r.check(flight, now)
        assert key(pygame.K_RETURN)
        r.worker.join(2)
        assert not r.busy and "FINISHED" in r.status
        assert bc.api.archive.call_args.args[1:] == (call.group, call.ts-30, call.ts+30)
    assert review.play_hdmi.call_count == 2
    assert key(pygame.K_ESCAPE) and not r.opened
    assert "1 VERIFIED CALL" in page(past)
    assert all(x not in (tmp_path/review.BOOK).read_text() for x in
               ("private-url", "sensitive", "DL123", "pcm", "verified", "ATL", "GRR"))


@pytest.mark.parametrize("issue", ["revoked", "bytes", "empty", "wrong_time", "duplicate", "wrong_flight",
                                    "budget", "expired", "offline", "new", "cancel"])
def test_manual_review_fails_closed(tmp_path, library, issue):
    flight, now, call = library
    p = review.Review(tmp_path)
    p.open(flight, now)
    if issue == "revoked":
        (tmp_path/review.GRANT).unlink()
    if issue == "bytes":
        bc.api.download.return_value = b"replacement"
    if issue == "empty":
        bc.api.archive.return_value = []
    if issue == "duplicate":
        bc.api.archive.return_value *= 2
    if issue == "wrong_time":
        bc.api.archive.return_value = [bc.api.Call(call.group, call.ts+1, 1, "other")]
    if issue == "wrong_flight":
        flight.number = "DL124"
    if issue == "budget":
        assert bc._reserve(tmp_path, p.rows[0].token, polls=bc._LIMITS["polls"])
    if issue == "expired":
        now += timedelta(days=31)
    if issue == "offline":
        bc.api.archive.side_effect = bc.api.Unavailable()
    if issue == "new":
        review.time.time = lambda: call.ts+30
    if issue == "cancel":
        bc.api.download.side_effect = lambda _: (p.close(), b"verified")[1]
    p.check(flight, now)
    p.toggle()
    if p.worker:
        p.worker.join(2)
    assert not review.play_hdmi.called
    if issue in ("budget", "new", "wrong_flight", "expired", "revoked"):
        assert not bc.api.archive.called
    messages = {"budget":"REVIEW LIMIT", "new":"ARCHIVE PENDING", "duplicate":"AMBIGUOUS",
                "offline":"ARCHIVE UNAVAILABLE", "empty":"CALL MISSING", "wrong_time":"CALL MISSING",
                "bytes":"RECORDING CHANGED"}
    if issue in messages:
        assert messages[issue] in p.status


def test_radio_only_distinguishes_no_grant_from_no_bookmark(tmp_path, library):
    flight, now, _ = library
    p = PastFlights(tmp_path)
    p._history = Mock()
    p._history.flights.return_value = [flight]
    (tmp_path / review.BOOK).unlink()
    p.refresh(CONFIG, now, 1)
    p.review.open(flight, now)
    assert "NO SAVED MATCH" in page(p)
    (tmp_path / review.GRANT).unlink()
    p.review.open(flight, now)
    assert "REVIEW NOT ENABLED" in page(p)
    assert not bc.api.archive.called


def test_channel_priority_stays_bounded_and_exact():
    assert bc.priority_channels(_scene(343), TAXI_TIME) == ("c-71144",)
    assert bc.priority_channels(_scene(-1428,70,"rollout"), TAXI_TIME) == ("c-71148",)
    assert not bc.priority_channels(_scene(-1245), TAXI_TIME+timedelta(seconds=31))
    link = dict(excerpt="CONTACT ATLANTA TOWER 119.3", age_minutes=2, direction="uplink", source="Airframes.io")
    s = _scene(343) | dict(datalink=link)
    assert set(bc.priority_channels(s,TAXI_TIME)) == {"c-71144","c-150175"}
    assert not bc.priority_channels(s | {"history_replay":True}, TAXI_TIME)
    link["age_minutes"] = 15
    assert bc.priority_channels(s, TAXI_TIME) == ("c-71144",)
    assert routine_uplink("MONITOR ZTL 125.325") == "MONITOR ZTL 125.325"
    for bad in ("CONTACT TOWER 250.00", "CONTACT 121.995", "CONTACT 119.3\nDISPATCH", "PRIVATE 123.850"):
        assert routine_uplink(bad) is None
    groups = tuple(bc.api.CHANNELS)
    attempts, chosen = {}, []
    for i in range(1, 80):
        group = bc._next_group(groups, groups[-1:], attempts, i)
        chosen.append(group)
        attempts[group] = i
    assert len(set(chosen[:len(groups)])) == len(groups)
    assert chosen.count(groups[-1]) > 1.5*chosen.count(groups[0]) > 1


def test_failed_highlight_can_be_retried(tmp_path, monkeypatch):
    player, scene = _captured(tmp_path, monkeypatch)
    monkeypatch.setattr(bc, "play_hdmi", Mock(side_effect=[False, True]))
    for left in (1,0):
        assert player.replay(scene, NOW)
        player.playing.join(2)
        player.stop()
        assert len(player.replays.items) == left


def test_five_minute_focus_and_archive_retries_expired_url(tmp_path, monkeypatch):
    player, state, _, _ = setup_radio(tmp_path, monkeypatch)
    player.broadcast.observe(state, state["config"], NOW, 10, True)
    job = player.broadcast.receiver
    t = int(NOW.timestamp())
    group = "c-71149"
    call = bc.api.Call(group,t-250,1,"expired")
    job.tune((group,), (group,), t)
    monkeypatch.setattr(bc.api, "live", Mock(return_value=[call]))
    monkeypatch.setattr(bc.api, "archive", Mock(return_value=[call]))
    monkeypatch.setattr(bc.api, "download", Mock(side_effect=[None, b"audio"]))
    monkeypatch.setattr(bc.audio, "decode", lambda raw: (b"pcm", b"speech") if raw else None)
    monkeypatch.setattr(bc.audio, "transcribe", Mock(return_value="Delta 123, test"))
    _poll_times(job,monkeypatch,[0,40,80,400])
    assert bc.api.live.call_args_list[0].args[-2] == t-300
    assert bc.api.download.call_count == 2 and len(job.ready) == 1
    assert bc.audio.transcribe.call_count == 1


def test_call_reel_starts_selected_plays_verified_calls_and_stops(tmp_path, library):
    flight, now, call = library
    import json
    rec = json.loads((tmp_path/review.BOOK).read_text())[0]
    private_json(tmp_path/review.BOOK, [dict(rec, ts=call.ts+i) for i in (-5, 0, 5)])
    def fetch(_, group, start, end):
        return [bc.api.Call(group, start+30, 2, "temporary")]
    bc.api.archive.side_effect = fetch
    flight.duration = (flight.end-flight.start).total_seconds()
    flight.scene_at = lambda t: dict(history_key=flight.key, history_replay=True)
    past = PastFlights(tmp_path)
    past._history = Mock()
    past._history.flights.return_value = [flight]
    def key(k):
        return past.handle(pygame.event.Event(pygame.KEYDOWN, key=k), CONFIG, now, 20.)
    assert key(pygame.K_r) and key(pygame.K_DOWN) and key(pygame.K_v)
    assert past.active and past.show_calls and not bc.api.archive.called
    for i, ts in enumerate((call.ts, call.ts+5)):
        view = past.scene(CONFIG, now, 21.+i)
        past.review.worker.join(2)
        assert view["history_elapsed"] == ts - flight.start.timestamp()
        assert view["radio"]["channel"].startswith("ATL TWR")
        assert view["radio"]["source"] == "Broadcastify"
        assert bc.api.archive.call_args.args[2:] == (ts-30, ts+30)
    assert past.scene(CONFIG, now, 24.) is None and not past.active
    assert review.play_hdmi.call_count == 2 and past.review.index == 2
    assert key(pygame.K_v) and key(pygame.K_ESCAPE)
    assert not past.active and past.review.cancel.is_set()


@pytest.mark.parametrize("stop", ["guest", "grant", "changed", "invalid_frame", "denied"])
def test_call_reel_terminates_safely(tmp_path, library, stop):
    import json
    flight, now, call = library
    rec = json.loads((tmp_path/review.BOOK).read_text())[0]
    private_json(tmp_path/review.BOOK, [rec, dict(rec, ts=call.ts+5)])
    flight.scene_at = lambda t: dict(history_key=flight.key, history_replay=stop != "invalid_frame")
    past = PastFlights(tmp_path)
    past._history = Mock()
    past._history.flights.return_value = [flight]
    for k in (pygame.K_r, pygame.K_v):
        past.handle(pygame.event.Event(pygame.KEYDOWN, key=k), CONFIG, now, 20.)
    if stop == "grant":
        (tmp_path / review.GRANT).unlink()
    if stop == "changed":
        bc.api.download.return_value = b"changed"
    if stop == "denied":
        bc.api.archive.side_effect = bc.api.Backoff()
    past.scene(CONFIG | {"guest_mode":stop=="guest"}, now, 21.)
    if past.review.worker:
        past.review.worker.join(2)
    assert past.scene(CONFIG, now, 22.) is None and not past.active
    assert bc.api.archive.call_count == int(stop in ("changed", "denied"))
    assert not review.play_hdmi.called


def test_saved_call_keeps_replay_room_inside_same_limit(tmp_path, library):
    flight, now, call = library
    row, = review.markers(tmp_path, flight, now)
    for name in ("polls", "clips"):
        assert bc._reserve(tmp_path, row.token, live_scan=True, **{name:bc._LIMITS[name]-3})
        assert not bc._reserve(tmp_path, row.token, live_scan=True, **{name:1})
    player = review.Review(tmp_path)
    player.open(flight, now)
    player.check(flight, now)
    player.toggle()
    player.worker.join(2)
    assert player.completed
    for name in ("polls", "clips"):
        assert bc._reserve(tmp_path, row.token, **{name:2})
        assert not bc._reserve(tmp_path, row.token, **{name:1})
