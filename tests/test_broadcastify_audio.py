"""Offline tests with synthetic PCM and a fake OpenAI endpoint."""
from array import array
from contextlib import nullcontext
from io import BytesIO
import subprocess
from unittest.mock import Mock
import wave

import pytest

from flightwall import broadcastify_audio as audio


MP3 = b"ID3" + bytes(200)
SPEECH = array("h", [-1000, 1000] * 5600).tobytes()


@pytest.fixture
def pump(monkeypatch):
    pipe = Mock()
    monkeypatch.setattr(audio, "_tool", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(audio, "_pipe", pipe)
    return pipe


@pytest.mark.parametrize("data", [None, bytearray(MP3), b"ID3", b"<html>", b"OggS",
                                  b"\xff\xdf\xff\xff", b"ID3" + bytes(899_998)])
def test_rejects_other_formats_before_spawning(pump, data):
    assert audio.decode(data) is None
    pump.assert_not_called()


@pytest.mark.parametrize("prefix,seconds", [(b"ID3", .7), (b"\xff\xfb\x90", 20)])
def test_single_bounded_decode_for_both_outputs(pump, prefix, seconds):
    mp3 = prefix + bytes(899_997)
    frames = int(seconds * 48_000)
    pump.return_value = array("h", [-32768] * 3 + [16384] * 3).tobytes() * (frames // 6)
    playback, speech = audio.decode(mp3)
    assert playback == array("h", [-20000] * 6 + [10000] * 6).tobytes() * (frames // 6)
    assert speech == array("h", [-20000, 10000]).tobytes() * (frames // 6)
    pipe_args, data, limit, timeout = pump.call_args.args
    assert pump.call_count == 1 and data is mp3 and limit == 1_920_000 and timeout == 4
    assert pipe_args[0] == "/usr/bin/ffmpeg" and pipe_args[-1] == "pipe:1"
    assert "-t" not in pipe_args and "-xerror" in pipe_args and "-nostdin" in pipe_args
    for flag, value in (("-i", "pipe:0"), ("-protocol_whitelist", "pipe"),
                        ("-codec_whitelist", "mp3,mp3float"), ("-max_streams", "1"),
                        ("-f", "mp3"), ("-map", "0:a:0")):
        assert pipe_args[pipe_args.index(flag) + 1] == value


def test_quiet_clip_has_limited_boost_and_downmix(pump):
    pump.return_value = array("h", [300, -100, 100, -300, 100, -100]).tobytes() * 5600
    playback, speech = audio.decode(MP3)
    expected = [1200, 1200, -400, -400, 400, 400]
    assert playback == array("h", expected + [-s for s in expected]).tobytes() * 5600
    assert speech == array("h", [400, -400]).tobytes() * 5600


def test_alternate_input_resamples_same_mp3_without_filter(pump):
    pump.return_value = SPEECH
    assert audio.original_speech(MP3) == SPEECH
    args, data, limit, timeout = pump.call_args.args
    assert args[args.index("-ar")+1] == "16000" and "-af" not in args
    assert data is MP3 and limit == 640000 and timeout == 4
    assert audio.original_speech(b"invalid") is None and pump.call_count == 1
    pump.return_value = SPEECH + b"x"
    assert audio.original_speech(MP3) is None


def test_rejects_silence_invalid_lengths_and_decoder_errors(pump):
    for raw in (None, bytes(67200), b"\xff\x7f" * 33600, SPEECH * 3 + b"x",
                (SPEECH * 3)[:-2], SPEECH * 86):
        pump.return_value = raw
        assert audio.decode(MP3) is None
    for error in (OSError(), subprocess.TimeoutExpired("ffmpeg", 4)):
        pump.side_effect = error
        assert audio.decode(MP3) is None


def test_only_speech_reaches_transcription_without_callsign_bias(monkeypatch):
    response = Mock()
    response.geturl.return_value = "https://api.openai.com/v1/audio/transcriptions"
    response.read.return_value = b'{"text":"Delta  twelve, cleared to land."}'
    opener = Mock()
    opener.open.return_value = nullcontext(response)
    monkeypatch.setattr(audio.companion_voice.urllib.request, "build_opener", lambda *args: opener)
    assert audio.transcribe("test", SPEECH) == "Delta twelve, cleared to land."
    request, = opener.open.call_args.args
    assert request.full_url == response.geturl.return_value
    assert request.get_header("Authorization") == "Bearer test"
    assert b"gpt-4o-transcribe" in request.data and b"Transcribe only audible speech" in request.data
    assert b'name="language"\r\n\r\nen' in request.data
    assert b"Delta" not in request.data and b"DAL" not in request.data
    with wave.open(BytesIO(request.data[request.data.index(b"RIFF"):])) as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (16000, 1, 2)
        assert wav.readframes(wav.getnframes()) == SPEECH
    assert audio.transcribe("test", SPEECH, spoken_numbers=True)
    alternate = opener.open.call_args.args[0].data
    assert b"Spell out numbers" in alternate and b"Write flight numbers" not in alternate
    assert b"Delta" not in alternate and b"DAL" not in alternate


def test_does_not_send_malformed_inputs_or_leak_errors(monkeypatch, capsys):
    send = Mock()
    monkeypatch.setattr(audio.companion_voice, "transcribe", send)
    for key in (None, "", "test\r\ninvalid", "a b"):
        assert audio.transcribe(key, SPEECH) is None
    for data in (None, bytes(len(SPEECH)), SPEECH[:-2], SPEECH + b"x", SPEECH * 29):
        assert audio.transcribe("test", data) is None
    send.assert_not_called()
    for response in (None, {}, {"text": " "}, {"text": 123}, {"text": "a" * 601}):
        send.return_value = response
        assert audio.transcribe("test", SPEECH) is None
    send.side_effect = OSError("Private provider details")
    assert audio.transcribe("test", SPEECH) is None
    assert capsys.readouterr() == ("", "")
