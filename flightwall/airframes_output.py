"""Transient radio playback. Only the worker touches these anonymous pipes."""
from array import array
from contextlib import suppress
import math
import os
from pathlib import Path
import re
import selectors
import stat
import struct
import subprocess
import sys
import threading
import time

from .call_media import _environment


_RATE = 48_000
_BYTES_PER_SECOND = _RATE * 4
_WAKE_CYCLE_FRAMES = _RATE // 400
_WAKE_CYCLES = 800
_TAIL_BYTES = _BYTES_PER_SECOND // 4
_SINK_TIMEOUT = .75
_DRAIN_TIMEOUT = 2.
_MAX_MS = 25_000
_MAX_OGG = 1_000_000
_ERRORS = (OSError, ValueError, subprocess.SubprocessError)


def _tool(name):
    """Batocera system binaries only. Never search user-writable directories."""
    if sys.platform != "linux" or name not in ("ffmpeg", "pactl", "pacat"):
        raise OSError
    path = Path("/usr/bin") / name
    target = path.resolve(strict=True)
    info = target.stat()
    if (target.parent not in (Path("/usr/bin"), Path("/bin")) or info.st_uid != 0
            or not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022 or not os.access(path, os.X_OK)):
        raise OSError
    return str(path)


def _pipe(args, data, limit, timeout, cancel=None):
    """Pump both sides without blocking a cancel or buffering excess output."""
    deadline = time.monotonic() + timeout
    pending = memoryview(data)
    result = bytearray()
    if cancel is not None and cancel.is_set():
        return None
    child = subprocess.Popen(args, stdin=subprocess.PIPE if data else subprocess.DEVNULL,
                             stdout=subprocess.PIPE if limit else subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, bufsize=0, env=_environment())
    try:
        with selectors.DefaultSelector() as selector:
            for pipe, event in ((child.stdin, selectors.EVENT_WRITE), (child.stdout, selectors.EVENT_READ)):
                if pipe is not None:
                    os.set_blocking(pipe.fileno(), False)
                    selector.register(pipe, event)
            while cancel is None or not cancel.is_set():
                wait = min(.04, deadline - time.monotonic())
                if wait <= 0:
                    break
                if not selector.get_map():
                    # EOF on pacat's stdin requests a drain, not an abrupt stop.
                    try:
                        code = child.wait(timeout=wait)
                    except subprocess.TimeoutExpired:
                        continue
                    return bytes(result) if code == 0 and not (cancel and cancel.is_set()) else None
                for key, event in selector.select(wait):
                    try:
                        if event == selectors.EVENT_WRITE:
                            pending = pending[os.write(key.fd, pending[:65536]):]
                            if pending:
                                continue
                        else:
                            chunk = os.read(key.fd, min(65536, limit - len(result) + 1))
                            if chunk:
                                result.extend(chunk)
                                if len(result) > limit:
                                    return None
                                continue
                    except BlockingIOError:
                        continue
                    selector.unregister(key.fileobj)
                    key.fileobj.close()
    finally:
        if child.poll() is None:
            with suppress(OSError):
                child.kill()
        for pipe in (child.stdin, child.stdout):
            if pipe is not None:
                with suppress(OSError):
                    pipe.close()
        with suppress(*_ERRORS):
            child.wait(timeout=.4)
    return None


def _opus(data):
    """Single mono/stereo Ogg Opus stream. Reject chains and incomplete pages."""
    if (type(data) is not bytes or not 47 < len(data) <= _MAX_OGG
            or not data.startswith(b"OggS\x00\x02") or data[26:37] != b"\x01\x13OpusHead\x01"
            or data[37] not in (1, 2) or data[46] != 0):
        return False
    offset = page = 0
    while offset + 27 <= len(data):
        flags = data[offset+5]
        if (data[offset:offset+5] != b"OggS\x00" or data[offset+14:offset+18] != data[14:18]
                or int.from_bytes(data[offset+18:offset+22], "little") != page
                or flags & ~7 or (page and flags & 2)):
            return False
        body = offset + 27 + data[offset+26]
        offset = body + sum(data[offset+27:body])
        if flags & 4:
            return offset == len(data)
        page += 1
    return False


def decode_ogg(data: bytes, duration_ms: int) -> bytes | None:
    """Decode one Opus clip to bounded 48 kHz stereo s16le, without padding."""
    if type(duration_ms) is not int or not 1 <= duration_ms <= _MAX_MS or not _opus(data):
        return None
    limit = duration_ms * (_BYTES_PER_SECOND // 1000)
    try:
        command = [_tool("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror",
                   "-max_alloc", "16777216", "-threads", "1", "-filter_threads", "1",
                   "-protocol_whitelist", "pipe", "-codec_whitelist", "opus,libopus", "-max_streams", "1",
                   "-f", "ogg", "-i", "pipe:0", "-map", "0:a:0", "-vn", "-sn", "-dn",
                   "-t", f"{duration_ms / 1000:.3f}", "-ac", "2", "-ar", str(_RATE),
                   "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"]
        raw = _pipe(command, data, limit, 4.)
    except _ERRORS:
        return None
    if not raw or len(raw) % 4 or len(raw) > limit:
        return None
    # Batocera x86_64 is little endian. Preserve stereo balance, cap boost
    # at 12 dB and leave headroom even for an input hitting full scale.
    samples = array("h", raw)
    peak = max(max(samples), -min(samples))
    if not peak:
        return None
    gain = min(4., 24000 / peak)
    return array("h", (int(value * gain) for value in samples)).tobytes()


def hdmi_playback_budget(pcm: bytes) -> float:
    """Allow for both subprocess timeouts without constructing padded audio."""
    wake = _WAKE_CYCLE_FRAMES * _WAKE_CYCLES / _RATE
    return _SINK_TIMEOUT + wake + (len(pcm) + _TAIL_BYTES) / _BYTES_PER_SECOND + _DRAIN_TIMEOUT


def _padded(pcm):
    # A tiny nonzero 400 Hz carrier (~-75 dBFS) wakes idle HDMI receivers.
    # Ramp only the first and last 8 ms of speech, leaving timing intact.
    tone = bytearray()
    for i in range(_WAKE_CYCLE_FRAMES):
        value = round(6 * math.sin(math.tau * i / _WAKE_CYCLE_FRAMES))
        tone.extend(struct.pack("<hh", value, value))
    samples = array("h", pcm)
    fade = min(_RATE * 8 // 1000, len(samples) // 4)
    for i in range(2 * fade):
        gain = (i // 2) / fade
        samples[i] = int(samples[i] * gain)
        samples[-1-i] = int(samples[-1-i] * gain)
    return bytes(tone) * _WAKE_CYCLES + samples.tobytes() + bytes(_TAIL_BYTES)


def play_hdmi(pcm: bytes, cancel: threading.Event) -> bool:
    """Block the media worker until this exact local HDMI sink drains or stops."""
    if (type(pcm) is not bytes or not 0 < len(pcm) <= _BYTES_PER_SECOND * 25 or len(pcm) % 4
            or cancel.is_set()):
        return False
    try:
        raw = _pipe([_tool("pactl"), "get-default-sink"], b"", 256, _SINK_TIMEOUT, cancel)
        if not raw or cancel.is_set():
            return False
        sink = raw.decode("ascii").strip()
        if (not re.fullmatch(r"alsa_output\.[A-Za-z0-9._-]*\bhdmi(?:[.-][A-Za-z0-9._-]+)?", sink, re.I)
                or re.search("monitor|virtual|loopback|remap|analog", sink, re.I)):
            return False
        command = [_tool("pacat"), "--playback", "--device=" + sink, "--raw", "--format=s16le",
                   "--rate=48000", "--channels=2", "--latency-msec=120", "--client-name=Flight Wall radio",
                   "--property=node.dont-move=true", "--property=node.dont-reconnect=true",
                   "--property=node.dont-fallback=true"]
        payload = _padded(pcm)
        return _pipe(command, payload, 0, len(payload) / _BYTES_PER_SECOND + _DRAIN_TIMEOUT, cancel) is not None
    except _ERRORS:
        return False
