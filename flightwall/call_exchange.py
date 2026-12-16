"""A short, memory-only audio buffer in each direction for one paired call."""
import base64
import hmac
import re
import secrets
import time


MAX_PCM = 16000  # 500 ms of 16 kHz signed 16-bit mono
MAX_RETURN = 131072
STATES = {"off", "waiting", "starting", "connected", "unavailable", "declined"}
ENDED = 409, {"error": "This call ended."}


def _encoded(data):
    return base64.b64encode(data).decode("ascii")


def _length(headers, maximum):
    sizes = headers.get_all("Content-Length", [])
    if ("Transfer-Encoding" in headers or "Content-Encoding" in headers
            or headers.get_all("Content-Type") != ["application/octet-stream"]
            or len(sizes) != 1 or not re.fullmatch(r"0|[1-9][0-9]{0,5}", sizes[0])
            or int(sizes[0]) > maximum):
        raise ValueError
    return int(sizes[0])


class _Latest:
    def __init__(self):
        self.audio = []
        self.picture_at = 0
        self.picture = b""

    def add(self, now, audio, picture=b""):
        # Empty heartbeats must never prolong an old utterance or image.
        if audio:
            self.audio.append((now, audio[-MAX_PCM:]))
            self.audio = self.audio[-24:]
        if picture:
            self.picture_at = now
            self.picture = picture

    def take(self, now):
        audio = b"".join(data for at, data in self.audio if now - at <= .5)
        picture = self.picture if now - self.picture_at <= .5 else b""
        self.audio.clear()
        self.picture = b""
        return audio[-MAX_PCM:], picture


class CallExchange:
    """All access is serialized by the presentation lock. No history or URLs."""
    def __init__(self, talkback):
        self.token = secrets.token_urlsafe(32)
        self.talkback = talkback
        self.state = "waiting" if talkback else "off"
        self.inbound, self.outbound = _Latest(), _Latest()
        self.last = self.rate_at = time.monotonic()
        self.display_at = None
        self.allowance = 4.
        self.playback_ok = True

    def matches(self, headers):
        tokens = headers.get_all("X-Call-Token", [])
        return (len(tokens) == 1 and tokens[0].isascii()
                and hmac.compare_digest(tokens[0], self.token))

    def upload(self, share, owner, handler):
        headers = handler.headers
        try:
            size = _length(headers, MAX_PCM)
            if size % 2 or "X-Share-Seconds" in headers:
                raise ValueError
        except ValueError:
            return 400, {"error": "Check the audio packet."}
        with share.changed:
            if (not share._valid() or share.call is not self or share.owner != owner
                    or headers.get_all("X-Share-ID") != [share.current["id"]] or not self.matches(headers)):
                return ENDED
            now = time.monotonic()
            self.allowance = min(4., self.allowance + (now - self.rate_at) * 30)
            self.rate_at = now
            if self.allowance < 1:
                return 429, {"error": "Slow down audio updates."}
            self.allowance -= 1
        raw = handler.rfile.read(size)
        with share.changed:
            if len(raw) != size or not share._valid() or share.call is not self or share.owner != owner:
                return ENDED
            self.last = now = time.monotonic()
            ready = self.display_at is not None and now - self.display_at < 1.5
            if raw == bytes(2) or not ready:  # A muted mic sends only a heartbeat.
                self.inbound.take(now)
            else:
                self.inbound.add(now, raw)
            audio, picture = self.outbound.take(now)
            return 200, {"audio": _encoded(audio), "picture": _encoded(picture),
                         "return_state": self.state, "playback_ok": self.playback_ok,
                         "display_ready": ready}


def display_exchange(share, handler):
    """Native TV only. The phone cannot set or acknowledge the room's consent."""
    headers = handler.headers
    try:
        size = _length(headers, MAX_PCM + MAX_RETURN)
        lengths = headers.get_all("X-PCM-Length", [])
        states = headers.get_all("X-Return-State", [])
        playback = headers.get_all("X-Playback-OK", [])
        if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,5}", lengths[0])
                or len(states) != 1 or states[0] not in STATES or playback not in (["1"], ["0"])):
            raise ValueError
        length = int(lengths[0])
        if (length % 2 or length > min(size, MAX_PCM) or size - length > MAX_RETURN
                or size and states[0] != "connected"):
            raise ValueError
        raw = handler.rfile.read(size)
        picture = raw[length:]
        if len(raw) != size or (picture and not (picture.startswith(b"\xff\xd8") and picture.endswith(b"\xff\xd9"))):
            raise ValueError
    except ValueError:
        return 400, {"error": "Invalid call packet."}
    with share.changed:
        call = share.call
        if (not call or not share._valid() or headers.get_all("X-Share-ID") != [share.current["id"]]
                or (not call.talkback and states[0] != "off")):
            return ENDED
        now = time.monotonic()
        call.display_at = now
        call.state, call.playback_ok = states[0], playback == ["1"]
        if call.state == "connected":
            call.outbound.add(now, raw[:length], picture)
        else:
            call.outbound.take(now)
        incoming, _ = call.inbound.take(now)
        return 200, {"audio": _encoded(incoming), "talkback": call.talkback}
