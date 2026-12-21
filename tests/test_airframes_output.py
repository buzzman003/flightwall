"""Synthetic radio packets and simulated Linux subprocesses. No real audio device."""
from array import array
from contextlib import nullcontext
from types import SimpleNamespace
import subprocess
import threading
from unittest.mock import Mock

import pytest

from flightwall import airframes_output as audio


def page(number, flags, packet):
    # A structural fixture, with decoding replaced by a bounded PCM result.
    return (b"OggS\0" + bytes([flags]) + bytes(8) + b"test" + number.to_bytes(4, "little")
            + bytes(4) + bytes([1, len(packet)]) + packet)


HEAD = page(0, 2, b"OpusHead\x01\x01" + bytes(9))
OGG = HEAD + page(1, 0, b"OpusTags") + page(2, 4, b"sample")
SINK = b"alsa_output.pci-0000_06_00.1.hdmi-stereo-extra1\n"
PCM = array("h", [1200, -900] * 4800).tobytes()


@pytest.fixture
def calls(monkeypatch):
    monkeypatch.setattr(audio, "_tool", lambda name: "/usr/bin/" + name)
    fake = Mock()
    monkeypatch.setattr(audio, "_pipe", fake)
    return fake


@pytest.mark.parametrize("data", [None, b"", b"not ogg", OGG[:-1], OGG * 2,
                                  OGG.replace(b"OpusHead", b"vorbis00"),
                                  HEAD + page(2, 4, b"gap"), OGG + bytes(1_000_000)])
def test_non_opus_chained_truncated_and_oversized_inputs_never_run(calls, data):
    assert audio.decode_ogg(data, 100) is None
    calls.assert_not_called()


def test_decoder_is_pipe_only_bounded_and_preserves_channel_balance(calls):
    for duration in (None, True, 1.2, 0, -1, 25001):
        assert audio.decode_ogg(OGG, duration) is None
    calls.assert_not_called()
    calls.return_value = array("h", [-32768, 16384, 0, 8192]).tobytes()
    assert array("h", audio.decode_ogg(OGG, 1035)) == array("h", [-24000, 12000, 0, 6000])
    args, data, limit, timeout = calls.call_args.args
    assert args[0] == "/usr/bin/ffmpeg" and args[-1] == "pipe:1"
    assert data is OGG and limit == 1035 * 192 and timeout <= 5
    for option, expected in (("-protocol_whitelist", "pipe"), ("-i", "pipe:0"),
                             ("-t", "1.035"), ("-ac", "2"), ("-ar", "48000")):
        assert args[args.index(option)+1] == expected
    assert args[args.index("-i")-2:args.index("-i")] == ["-f", "ogg"]
    assert "-vn" in args and args[-3:-1] == ["-f", "s16le"]
    calls.return_value = PCM
    assert max(array("h", audio.decode_ogg(OGG, 100))) == 4800
    for result in (None, b"", bytes(12), b"a" * 5, PCM + b"more"):
        calls.return_value = result
        assert audio.decode_ogg(OGG, 100) is None
    calls.side_effect = OSError("decoder unavailable")
    assert audio.decode_ogg(OGG, 100) is None


def test_no_implicit_or_non_hdmi_output(calls):
    stop = threading.Event()
    for pcm in (None, b"", b"abc", bytes(25 * 192000 + 4)):
        assert not audio.play_hdmi(pcm, stop)
    stop.set()
    assert not audio.play_hdmi(PCM, stop)
    calls.assert_not_called()
    stop.clear()
    for bad in (None, b"", b"alsa_output.pci-0.analog-stereo", b"alsa_input.usb-hdmi",
                SINK.strip() + b".monitor", SINK + b"second", b"alsa_output.not-hdmi;unsafe", b"\xff"):
        calls.reset_mock()
        calls.return_value = bad
        assert not audio.play_hdmi(PCM, stop)
        assert calls.call_count == 1 and calls.call_args.args[0] == ["/usr/bin/pactl", "get-default-sink"]


def test_only_named_hdmi_with_faint_wakeup_short_fades_and_silent_tail(calls):
    stop = threading.Event()
    calls.side_effect = [SINK, b""]
    assert audio.play_hdmi(PCM, stop)
    cmd, payload, limit, timeout, event = calls.call_args.args
    assert cmd[0] == "/usr/bin/pacat" and "--playback" in cmd and "--record" not in cmd
    assert {"--device=" + SINK.decode().strip(), "--format=s16le", "--channels=2", "--raw",
            "--rate=48000", "--latency-msec=120", "--property=node.dont-fallback=true"} <= set(cmd)
    assert event is stop and 2.35 <= timeout <= 5 and limit == 0
    assert audio.hdmi_playback_budget(PCM) == pytest.approx(sum(c.args[3] for c in calls.call_args_list))
    assert len(payload) == len(PCM) + 2250 * 192
    assert 0 < max(array("h", payload[:384000])) <= 8
    actual = payload[384000:-48000]
    assert actual[:4] == actual[-4:] == bytes(4)
    assert actual[1920:-1920] == PCM[1920:-1920] and payload[-48000:] == bytes(48000)
    calls.side_effect = [SINK, None]
    assert not audio.play_hdmi(PCM, stop)


@pytest.mark.parametrize("reason", ["cancel", "oversize", "timeout"])
def test_pipe_kills_and_reaps_without_logging_or_falling_back(monkeypatch, reason):
    stop = threading.Event()
    child = Mock()
    child.poll.return_value = None
    child.stdout.fileno.return_value = 23
    child.stdin = None
    spawn = Mock(return_value=child)
    monkeypatch.setattr(audio.subprocess, "Popen", spawn)
    monkeypatch.setattr(audio, "_environment", lambda: {})
    monkeypatch.setattr(audio.os, "set_blocking", Mock())
    selector = Mock()
    selector.get_map.return_value = {23: child.stdout}
    selector.select.return_value = [(SimpleNamespace(fd=23), audio.selectors.EVENT_READ)]
    monkeypatch.setattr(audio.selectors, "DefaultSelector", lambda: nullcontext(selector))

    def read(fd, n):
        assert fd == 23 and n == 257
        if reason == "cancel":
            stop.set()
        return b"x" * (n if reason == "oversize" else 1)

    monkeypatch.setattr(audio.os, "read", read)
    assert audio._pipe(["/usr/bin/pactl"], b"", 256, 0 if reason == "timeout" else 1, stop) is None
    assert spawn.call_args.kwargs["stderr"] == subprocess.DEVNULL
    assert not spawn.call_args.kwargs.get("shell")
    child.kill.assert_called_once()
    child.stdout.close.assert_called_once()
    child.wait.assert_called_once_with(timeout=.4)
