"""One private, temporary TV presentation. No gallery, URLs or media history."""
from contextlib import suppress
from datetime import datetime, timedelta, timezone
import hmac
import io
import os
import re
import secrets
import stat
import subprocess
import tempfile
import threading
import time

from PIL import Image, ImageOps

from . import family_media, heic
from .call_exchange import CallExchange


MiB = 1024 ** 2
LIMIT = {"share-photo": 20 * MiB, "share-frame": MiB, "share-video": 512 * MiB}
SECONDS = (0, 30, 120, 300)
MAX_JPEG = 12 * MiB
LIVE_TIMEOUT = 6
# The native board polls every two seconds. Never infer a live board
# from the service still running or from the saved sleep schedule.
BOARD_TIMEOUT = 15
LIVE_LONG_EDGE = 1920
LIVE_SHORT_EDGE = 1080
LIVE_RATE = 34  # 30 Hz capture, with allowance for clock and network jitter.
LIVE_BURST = 3


def _picture(raw, live):
    if not live and raw[4:8] == b"ftyp":
        image = heic.decode(raw)
    else:
        with Image.open(io.BytesIO(raw), formats=["JPEG"] if live else ["JPEG", "PNG"]) as source:
            short, long = sorted(source.size)
            if (short < 1 or long > 16000 or short * long > 52_000_000
                    or (live and (long > LIVE_LONG_EDGE or short > LIVE_SHORT_EDGE))):
                raise ValueError
            if live:
                # Camera rolls and stills always take the metadata-stripping
                # path below. Screen encoders produce RGB JPEG with no embedded
                # user data. Check the header and forward those bytes once, in
                # RAM, to the native-only decoder. Never spool a stream.
                if not raw.endswith(b"\xff\xd9"):
                    raise ValueError
                if (source.mode == "RGB" and source.format == "JPEG"
                        and all(marker == "APP0" and data.startswith(b"JFIF\0") and len(data) == 14
                                for marker, data in source.applist)):
                    return raw
            source.draft("RGB", (3840, 2160))
            source.thumbnail((3840, 3840), Image.Resampling.LANCZOS)
            image = ImageOps.exif_transpose(source).convert("RGB")
    # Strip EXIF, GPS, file names and any attached data. No frame goes to disk.
    output = io.BytesIO()
    image.save(output, "JPEG", quality=90 if live else 94, subsampling=0)
    if output.tell() > MAX_JPEG:
        raise ValueError
    return output.getvalue()


def _movie(source):
    """Use the same restricted local MOV demuxer as the family album. No audio."""
    duration, _ = family_media._probe(source)
    if duration > 600:
        raise ValueError
    source.seek(0)
    fd = source.fileno()
    return subprocess.Popen([
        str(family_media.DECODER), "-hide_banner", "-loglevel", "error", "-nostdin",
        "-max_alloc", "134217728", "-max_pixels", "8847360", "-filter_threads", "1",
        "-stream_loop", "-1", "-re", *family_media._input(fd),
        "-map", "0:v:0", "-an", "-sn", "-dn", "-map_metadata", "-1",
        "-vf", "fps=20,scale=w='min(iw,1600)':h='min(ih,900)':force_original_aspect_ratio=decrease:"
               "force_divisible_by=2,setsar=1",
        "-c:v", "mjpeg", "-threads:v", "2", "-q:v", "4", "-f", "mpjpeg", "pipe:1"],
        pass_fds=(fd,), env=family_media._decoder_env(), stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def _next_picture(stream):
    # Parse FFmpeg's multipart output using the exact frame length, not markers
    # inside image data or a search through an unbounded byte stream.
    for _ in range(6):
        line = stream.readline(128)
        if line.lower().startswith(b"content-length:"):
            size = int(line.split(b":")[1])
            if 0 < size <= MAX_JPEG and stream.readline(8) == b"\r\n":
                frame = stream.read(size)
                if len(frame) == size and frame.startswith(b"\xff\xd8") and frame.endswith(b"\xff\xd9"):
                    return frame
            break
    raise ValueError


def _kill(process):
    if process is not None:
        with suppress(OSError, subprocess.SubprocessError):
            process.kill()
            process.wait(timeout=1)


class QuickShare:
    def __init__(self, directory, allowed):
        self.directory, self.allowed = directory, allowed
        self.changed = threading.Condition()
        self.uploading = threading.Lock()
        self.current = self.owner = self.picture = self.process = None
        self.call = None
        self.sequence = self.generation = 0
        self.watching = False
        self._board = None

    def observe_board(self, state):
        """Native display only. This is an indicator, never a wake or consent command."""
        if state not in ("sleeping", "awake"):
            raise ValueError("Invalid board state")
        with self.changed:
            self._board = (state, time.monotonic() + BOARD_TIMEOUT)

    def family_state(self):
        with self.changed:
            state = self._board
            return {"share": self.state(),
                    "boardState": state[0] if state and time.monotonic() < state[1] else "unavailable"}

    def tray_matches(self, digest):
        path = self.directory / "desktop-share.sha256"
        try:
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_size != 64 or info.st_nlink != 1
                    or (os.name == "posix" and (info.st_mode & 0o077 or info.st_uid != os.geteuid()))):
                return False
            return hmac.compare_digest(path.read_bytes(), digest.encode("ascii"))
        except OSError:
            return False

    def _valid(self):
        if self.current is None:
            return False
        try:
            now = time.monotonic()
            return (now < min(self.deadline, self.fresh_until)
                    and (not self.call or now - self.call.last < 4) and self.allowed(self.owner))
        except Exception:
            return False

    def stop(self, key=None):
        with self.changed:
            if key is not None and (not self.current or self.current["id"] != key):
                return
            self.generation += 1
            process = self.process
            self.current = self.owner = self.picture = self.process = None
            self.call = None
            self.changed.notify_all()
        _kill(process)

    def state(self):
        with self.changed:
            if self.current and not self._valid():
                self.stop()
            return dict(self.current) if self.current else None

    def _watch(self):
        # Release temporary media even with no connected browser or TV.
        while True:
            with self.changed:
                if not self.state():
                    self.watching = False
                    return
            time.sleep(.4)

    def start_call(self, owner, caller, seconds, talkback):
        if type(talkback) is not bool or caller not in ("Chris", "Lisa"):
            return 400, {"error": "Check the call settings."}
        with self.changed:
            code, meta = self.start(owner, "live", seconds)
            if code != 200:
                return code, meta
            self.call = CallExchange(talkback)
            self.current.update(call=True, caller=caller, talkback=talkback)
            # Only return the capability in the originating tab's start response.
            return code, dict(self.current, call_token=self.call.token)

    def start(self, owner, kind, seconds, picture=None, process=None, generation=None):
        if type(seconds) is not int or seconds not in SECONDS:
            return 400, {"error": "Choose a display time."}
        with self.changed:
            if not self.allowed(owner):
                return 403, {"error": "Sharing is no longer available."}
            if generation is not None and generation != self.generation:
                return 409, {"error": "Sharing was stopped or another presentation started."}
            self.stop()
            key = secrets.token_hex(16)
            until = datetime.now(timezone.utc) + timedelta(seconds=seconds) if seconds else None
            self.current = {"id": key, "kind": kind, "until": until.isoformat() if until else None}
            self.owner, self.picture, self.process = owner, picture, process
            self.sequence = 1 if picture else 0
            now = time.monotonic()
            self.last_input = now
            self.allowance = float(LIVE_BURST)
            self.deadline = now + seconds if seconds else float("inf")
            self.fresh_until = now + LIVE_TIMEOUT if kind != "photo" else float("inf")
            if not self.watching:
                self.watching = True
                threading.Thread(target=self._watch, daemon=True, name="share-expiry").start()
            if process:
                threading.Thread(target=self._play, args=(key, process), daemon=True, name="share-clip").start()
            return 200, dict(self.current)

    def _play(self, key, process):
        try:
            with process.stdout as stream:
                while True:
                    data = _next_picture(stream)
                    with self.changed:
                        if not self.current or self.current["id"] != key:
                            return
                        self._update(data)
        except (ValueError, OSError):
            pass
        finally:
            self.stop(key)
            _kill(process)

    def _update(self, data):
        self.picture = data
        self.sequence += 1
        self.fresh_until = time.monotonic() + LIVE_TIMEOUT
        self.changed.notify_all()

    def read(self, key, seen):
        """Called by the native display only. Always take the newest frame."""
        with self.changed:
            if self.current and self.current["id"] == key and seen == self.sequence:
                self.changed.wait(timeout=.45)
            if not self.current or self.current["id"] != key or not self._valid():
                return None
            return self.sequence, self.picture if self.sequence != seen else None

    def upload(self, owner, endpoint, handler):
        headers = handler.headers
        live = endpoint == "share-frame"
        sizes = headers.get_all("Content-Length", [])
        times = headers.get_all("X-Share-Seconds", [])
        ids = headers.get_all("X-Share-ID", [])
        if ("Transfer-Encoding" in headers or "Content-Encoding" in headers
                or headers.get_all("Content-Type") != ["application/octet-stream"]
                or len(sizes) != 1 or not re.fullmatch("[0-9]{1,9}", sizes[0])
                or not 0 < int(sizes[0]) <= LIMIT[endpoint]
                or (live and (len(ids) != 1 or times))
                or (not live and (ids or len(times) != 1 or times[0] not in {str(x) for x in SECONDS}))):
            return 400, {"error": "Check the file size and display time."}
        ended = 409, {"error": "This screen share ended."}
        with self.changed:
            generation = self.generation
            if live:
                if (not self._valid() or self.current["kind"] != "live"
                        or self.current["id"] != ids[0] or self.owner != owner
                        or (self.call and not self.call.matches(headers))):
                    return ended
                stamp = time.monotonic()
                self.allowance = min(LIVE_BURST, self.allowance + (stamp - self.last_input) * LIVE_RATE)
                self.last_input = stamp
                if self.allowance < 1:
                    return 429, {"error": "Slow down screen updates."}
                self.allowance -= 1
        if not self.uploading.acquire(blocking=False):
            return 409, {"error": "Another share is uploading. Try again shortly."}
        size = int(sizes[0])
        try:
            if endpoint == "share-video":
                if not family_media._available():
                    return 503, {"error": "The TV video decoder is unavailable."}
                with tempfile.TemporaryFile(dir=self.directory) as source:
                    family_media._receive(handler.rfile, size, source, self.directory)
                    process = _movie(source)
                try:
                    result = self.start(owner, "video", int(times[0]), process=process, generation=generation)
                    if result[0] == 200:
                        process = None
                    return result
                finally:
                    _kill(process)
            raw = handler.rfile.read(size)
            if len(raw) != size:
                raise ValueError
            picture = _picture(raw, live)
            if not live:
                return self.start(owner, "photo", int(times[0]), picture=picture, generation=generation)
            with self.changed:
                if generation != self.generation or not self._valid():
                    return ended
                self._update(picture)
            return 200, {"ok": True}
        except family_media.InsufficientSpace:
            return 503, {"error": "The TV needs more free space to play that video."}
        except (OSError, ValueError, KeyError, TypeError, SyntaxError, subprocess.SubprocessError, Image.DecompressionBombError):
            return 400, {"error": "Choose a JPEG, PNG, HEIC or an H.264/HEVC MP4 or MOV up to 10 minutes."}
        finally:
            self.uploading.release()
