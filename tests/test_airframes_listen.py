"""Synthetic calls and opt-ins. No provider, player or device access."""
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from flightwall import airframes_listen as listen
from flightwall.airframes import archive_binding
from flightwall.config import private_json


HEARD = datetime(2026, 12, 18, 5, 59, 59, tzinfo=timezone.utc)
DEPARTURE = "2026-12-17T06:00:00Z"
GRANT = dict(schema=1, timezone="America/Chicago", operating_day="2026-12-17")
FREQUENCY = "airport:KATL:GND:121750"
CALL = "DAL123"
WORDS = "Delta 123, radio check"
FEED = "synthetic-receiver"
HOST = "fsn1.your-objectstorage.com"
PATH = "/airframes-atc-audio/test/airport:KATL%3AGND/clip_1.opus"
QUERY = ("X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Credential=test%2Ffake"
         "&X-Amz-SignedHeaders=host&X-Amz-Expires=3600&X-Amz-Signature=" + "a" * 64)
TARGET = PATH + "?" + QUERY
URL = "https://" + HOST + TARGET


def caption(text=WORDS):
    token = archive_binding(FEED, FREQUENCY, HEARD, CALL, text)
    return dict(id=sha256(token.encode()).hexdigest()[:32], text=text[:192],
                at=HEARD.isoformat(), source="Airframes.io", frequency=FREQUENCY)


def recording(**changes):
    return dict(feedId=FEED, frequencyId=FREQUENCY, audioUrl=URL, audioOffsetMs=0,
                durationMs=2350, startedAt=(HEARD - timedelta(seconds=2)).isoformat(),
                transcript=dict(callsigns=[CALL], text=WORDS)) | changes


def test_match_requires_one_recording_even_if_only_one_url_is_usable():
    row = recording(transcript=dict(callsigns=[CALL], text="Delta 123,\n radio  check"))
    other = recording(feedId="unrelated")
    assert listen._match([None, other, row], caption(), CALL, HEARD) == (TARGET, 2350)
    assert not listen._match([row, row], caption(), CALL, HEARD)
    assert not listen._match([row, recording(audioUrl=None)], caption(), CALL, HEARD)
    assert not listen._match([row], caption(), "DAL1234", HEARD)
    assert not listen._match([row], caption(), CALL, HEARD + timedelta(milliseconds=1))
    assert not listen._match([row], caption() | {"id": "0" * 32}, CALL, HEARD)


def test_match_uses_original_words_beyond_display_limit():
    text = WORDS + " test" * 50
    item = caption(text)
    assert len(item["text"]) == 192
    for wrong in (item["text"], text + " changed"):
        row = recording(transcript=dict(callsigns=[CALL], text=wrong))
        assert not listen._match([row], item, CALL, HEARD)
    row = recording(transcript=dict(callsigns=[CALL], text=text))
    assert listen._match([row], item, CALL, HEARD) == (TARGET, 2350)


@pytest.mark.parametrize("patch", [
    {"frequencyId": "airport:KATL:GND:121900"}, {"feedId": None}, {"feedId": "other"},
    {"startedAt": None}, {"startedAt": "2026-12-18T05:59:58"}, {"transcript": None},
    {"transcript": {"callsigns": [CALL, "DAL456"], "text": WORDS}},
    {"transcript": {"callsigns": CALL, "text": WORDS}},
    {"transcript": {"callsigns": [CALL], "text": ""}},
    {"audioOffsetMs": None}, {"audioOffsetMs": 1}, {"audioOffsetMs": False},
    {"durationMs": True}, {"durationMs": 0}, {"durationMs": 25001}, {"durationMs": "100"},
    {"audioUrl": "https://example.invalid/audio.opus"},
])
def test_incomplete_ambiguous_or_unplayable_recordings_are_skipped(patch):
    assert not listen._match([recording(**patch)], caption(), CALL, HEARD)


@pytest.mark.parametrize("lag_ms,valid", [(-1001, False), (-1000, True), (7350, True), (7351, False)])
def test_timestamp_jitter_is_bounded_by_spoken_duration(lag_ms, valid):
    start = HEARD - timedelta(milliseconds=lag_ms)
    row = recording(startedAt=start.isoformat())
    assert bool(listen._match([row], caption(), CALL, HEARD)) is valid


def test_only_the_original_signed_request_target_is_returned():
    assert listen._signed_path(URL) == TARGET


@pytest.mark.parametrize("bad", [
    None, {}, "", URL.replace("https:", "http:"), URL.replace(HOST, HOST + ".invalid"),
    URL.replace(HOST, "user@" + HOST), URL.replace(HOST, HOST + ":443"),
    URL.replace("atc-audio", "other"), URL.replace(".opus", ".mp3"),
    URL.replace("/test/", "/../"), URL.replace("/test/", "/%2e%2E/"),
    URL.replace("/test/", "/%252e/"), URL.replace("/test/", "/a%2Fb/"),
    URL.replace("/test/", "/a%5cb/"), URL.replace("/test/", "/a\\b/"),
    URL + "#fragment", URL + "\r\n", URL + " ", URL + "&extra=à",
    URL.replace("AWS4-HMAC-SHA256", "other"), URL.replace("=host&", "=other&"),
    URL.split("?")[0], URL[:-1], URL + "&X-Amz-Signature=",
    URL + "&X-Amz-Signature=" + "a" * 64, URL + "&x=y" * 17, URL + "&x=" + "a" * 4096,
])
def test_untrusted_or_malformed_archive_links_are_rejected(bad):
    assert listen._signed_path(bad) is None


@pytest.fixture
def transfer(monkeypatch):
    response = Mock(status=200)
    headers = {"Content-Length": "8"}
    response.getheader.side_effect = headers.get
    response.read1.side_effect = [b"OggS", b"data"]
    transport = Mock()
    transport.return_value.getresponse.return_value = nullcontext(response)
    monkeypatch.setattr(listen, "HTTPSConnection", transport)
    return transport, response, headers


def test_audio_uses_only_signed_target_without_api_key_or_disk(transfer, tmp_path, monkeypatch, caplog):
    transport, response, _ = transfer
    monkeypatch.chdir(tmp_path)
    assert listen._download(TARGET, Event()) == b"OggSdata"
    transport.assert_called_once_with(HOST, timeout=3)
    transport.return_value.request.assert_called_once_with(
        "GET", TARGET, headers={"Accept": "audio/ogg, audio/opus, application/octet-stream"})
    assert response.read1.call_args_list == [call(8), call(4)]
    transport.return_value.close.assert_called_once()
    assert not list(tmp_path.iterdir()) and "X-Amz-Signature" not in caplog.text


@pytest.mark.parametrize("status,updates", [
    (302, {"Location": "https://example.invalid/"}), (206, {}), (403, {}),
    (200, {"Content-Encoding": "gzip"}), (200, {"Content-Length": "0"}),
    (200, {"Content-Length": "1000001"}),
])
def test_no_redirect_partial_encoded_or_oversize_body(transfer, status, updates):
    transport, response, headers = transfer
    response.status = status
    headers.update(updates)
    assert not listen._download(TARGET, Event())
    assert transport.return_value.request.call_count == 1
    response.read1.assert_not_called()
    transport.return_value.close.assert_called_once()


def test_short_read_closes_without_partial_data(transfer):
    transport, response, _ = transfer
    response.read1.side_effect = [b"OggS", b""]
    assert not listen._download(TARGET, Event())
    transport.return_value.close.assert_called_once()


def test_cancel_before_open_and_during_final_block(transfer):
    transport, response, _ = transfer
    cancel = Event()
    cancel.set()
    assert not listen._download(TARGET, cancel)
    transport.assert_not_called()
    cancel.clear()

    def read(_):
        cancel.set()
        return b"OggSdata"

    response.read1.side_effect = read
    assert not listen._download(TARGET, cancel)
    transport.return_value.close.assert_called_once()


def test_final_block_cannot_bypass_total_deadline(transfer, monkeypatch):
    transport, response, _ = transfer
    clock = SimpleNamespace(monotonic=Mock(return_value=0.))
    monkeypatch.setattr(listen, "time", clock)

    def read(_):
        clock.monotonic.return_value = 5.1
        return b"OggSdata"

    response.read1.side_effect = read
    assert not listen._download(TARGET, Event())
    transport.return_value.close.assert_called_once()


def test_grant_covers_only_local_day_for_both_departure_and_playback(tmp_path):
    tmp_path.chmod(0o700)
    assert not listen._permitted(tmp_path, DEPARTURE, HEARD)
    private_json(tmp_path / listen.OPT_IN, GRANT)
    assert listen._permitted(tmp_path, DEPARTURE, HEARD)
    assert not listen._permitted(tmp_path, DEPARTURE, HEARD + timedelta(seconds=1))
    assert not listen._permitted(tmp_path, "2026-12-17T05:59:59Z", HEARD)
    assert not listen._permitted(tmp_path, "2026-12-18T06:00:00Z", HEARD)
    assert not listen._permitted(tmp_path, "2026-12-17T06:00:00", HEARD)
    assert not listen._permitted(tmp_path, DEPARTURE, HEARD.replace(tzinfo=None))
    assert not listen._permitted(tmp_path, DEPARTURE, None)


@pytest.mark.parametrize("grant", [
    {}, [], GRANT | {"schema": True}, GRANT | {"schema": 2}, GRANT | {"extra": True},
    GRANT | {"timezone": "../../etc"}, GRANT | {"timezone": "Invalid/Zone"},
    GRANT | {"timezone": None}, GRANT | {"operating_day": "2026-12-18"},
])
def test_no_malformed_or_out_of_scope_grant(tmp_path, grant):
    tmp_path.chmod(0o700)
    private_json(tmp_path / listen.OPT_IN, grant)
    assert not listen._permitted(tmp_path, DEPARTURE, HEARD)
