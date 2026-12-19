"""Ephemeral audio for a single Broadcastify call, without a callsign prompt."""
from array import array
import subprocess

from . import companion_voice
from .airframes_output import _pipe, _tool


_MAX_MP3 = 900_000
_MIN_PCM = companion_voice.PCM_RATE * 2 * 7 // 10
_MAX_PCM = companion_voice.MAX_PCM


def decode(mp3: bytes) -> tuple[bytes, bytes] | None:
    """Return 48 kHz stereo for HDMI and 16 kHz mono for speech, both s16le."""
    if (type(mp3) is not bytes or not 4 <= len(mp3) <= _MAX_MP3
            or not (mp3.startswith(b"ID3") or (mp3[0] == 0xff and mp3[1] & 0xe0 == 0xe0))):
        return None
    try:
        command = [_tool("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror",
                   "-max_alloc", "16777216", "-threads", "1", "-filter_threads", "1",
                   "-protocol_whitelist", "pipe", "-codec_whitelist", "mp3,mp3float",
                   "-max_streams", "1", "-f", "mp3", "-i", "pipe:0", "-map", "0:a:0",
                   "-vn", "-sn", "-dn", "-ac", "1", "-ar", "48000",
                   "-af", "highpass=f=230,lowpass=f=3600,dynaudnorm=f=75:g=3:p=0.9:m=12:b=1",
                   "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"]
        # Do not pass -t. The pump rejects excess output instead of transcribing
        # a fragment that might end before the last digit of a callsign.
        raw = _pipe(command, mp3, 3 * _MAX_PCM, 4.)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if not raw or len(raw) % 2 or not 3 * _MIN_PCM <= len(raw) <= 3 * _MAX_PCM:
        return None
    # Batocera x86_64 is little endian. Use the same downmix for listening
    # and recognition. Limit boost to 12 dB and leave headroom for playback.
    samples = array("h", raw)
    low, high = min(samples), max(samples)
    if high - low < 128:
        return None
    gain = min(4., 20_000 / max(high, -low))
    mono = array("h", (int(sample * gain) for sample in samples))
    stereo = array("h", [0]) * (2 * len(mono))
    stereo[0::2] = stereo[1::2] = mono
    speech = array("h", ((a + b + c) // 3 for a, b, c in zip(mono[::3], mono[1::3], mono[2::3])))
    return stereo.tobytes(), speech.tobytes()


def transcribe(key: str, pcm16mono: bytes) -> str | None:
    """Send only the audio through the existing no-redirect transcription client."""
    if (not isinstance(key, str) or not key or not key.isascii()
            or not key.isprintable() or " " in key
            or type(pcm16mono) is not bytes or len(pcm16mono) % 2
            or not _MIN_PCM <= len(pcm16mono) <= _MAX_PCM):
        return None
    # A signal outside the speech band can disappear during downsampling.
    samples = array("h", pcm16mono)
    if max(samples) - min(samples) < 128:
        return None
    try:
        text = companion_voice.transcribe(key, pcm16mono, radio=True)["text"]
    except Exception:
        # HTTP errors and malformed responses can contain provider details.
        return None
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 600:
        return None
    return " ".join(text.split())
