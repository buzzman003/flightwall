"""Decode one private camera clip without blocking the display or opening a window."""
from contextlib import suppress
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import selectors
import stat
import subprocess
import sys
import threading
import time

from PIL import Image


HA_BASE = Path("/userdata/system/flightwall-home-assistant")
EXCHANGE = HA_BASE / "eufy-pilot" / "flightwall-highlights"
MAIN_EXCHANGE = HA_BASE / "config" / "flightwall-highlights"
DECODER = Path("/usr/bin/ffmpeg")
CLIP_NAME = re.compile(r"clip-[a-f0-9]{32}\.mp4")
MAX_CLIP_BYTES = 96 * 1024 * 1024
FRAME_SIZE = (1280, 720)
FPS = 24
PLAY_SECONDS = 120
EXCERPT_SECONDS = 8
FRAME_BYTES = FRAME_SIZE[0] * FRAME_SIZE[1] * 3


def _private(info, mode):
    return info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == mode


def _open_clip(path):
    exchange = path.parent
    if exchange not in (EXCHANGE, MAIN_EXCHANGE) or not CLIP_NAME.fullmatch(path.name) or exchange.resolve(strict=True) != exchange:
        raise ValueError("Unexpected camera clip path")
    directory = os.open(exchange, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if not _private(os.fstat(directory), 0o700):
            raise ValueError("Camera clip directory is not private")
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or not _private(info, 0o600)
                    or info.st_nlink != 1 or not 0 < info.st_size <= MAX_CLIP_BYTES):
                raise ValueError("Camera clip file is invalid")
        except BaseException:
            os.close(fd)
            raise
        return fd
    finally:
        os.close(directory)


def _decoder_available():
    if sys.platform != "linux":
        return False
    try:
        info = DECODER.stat()
        return stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022 and os.access(DECODER, os.X_OK)
    except OSError:
        return False


def _video_args(fd, seek, length):
    """Both private decoders read one checked MOV descriptor, never an input URL."""
    width, height = FRAME_SIZE
    filters = (f"fps={FPS},scale={width}:{height}:force_original_aspect_ratio=decrease:flags=bilinear,"
               f"setsar=1,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black")
    return [str(DECODER), "-hide_banner", "-loglevel", "error", "-nostdin",
            "-max_alloc", "67108864", "-filter_threads", "1",
            "-protocol_whitelist", "fd,pipe", "-enable_drefs", "0", "-use_absolute_path", "0",
            "-max_pixels", "16777216", "-threads", "2", "-f", "mov", "-fd", str(fd), *seek, "-i", "fd:",
            "-map", "0:v:0", "-an", "-sn", "-dn", "-t", str(length),
            "-vf", filters, "-pix_fmt", "rgb24", "-threads", "1", "-f", "rawvideo", "pipe:1"]


def _decoder_args(fd, excerpt_start_ms=None):
    if excerpt_start_ms is None:
        return _video_args(fd, [], PLAY_SECONDS)
    if type(excerpt_start_ms) is not int or not 0 <= excerpt_start_ms <= (PLAY_SECONDS - EXCERPT_SECONDS) * 1000:
        raise ValueError("Invalid excerpt position")
    return _video_args(fd, ["-ss", f"{excerpt_start_ms / 1000:.3f}"], EXCERPT_SECONDS)


def _decoder_env():
    if not getattr(sys, "frozen", False):
        return None
    # The system decoder needs Batocera's libraries, outside the frozen bundle.
    env = os.environ.copy()
    original = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if original is None:
        env.pop("LD_LIBRARY_PATH", None)
    else:
        env["LD_LIBRARY_PATH"] = original
    return env


@dataclass
class _Job:
    stop: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    status: str = "loading"
    picture: Image.Image | None = None
    excerpt_start_ms: int | None = None
    frames: int = 0


def _play(job, fd, *, args=None, seconds=None):
    process = None
    outcome = "failed"
    try:
        if job.stop.is_set():
            return
        if args is None:
            seconds = PLAY_SECONDS if job.excerpt_start_ms is None else EXCERPT_SECONDS
            args = _decoder_args(fd, job.excerpt_start_ms)
        process = subprocess.Popen(args, pass_fds=(fd,), env=_decoder_env(),
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        next_frame_at = time.monotonic()
        deadline = next_frame_at + seconds + 8
        buffer = bytearray()
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while not job.stop.is_set() and time.monotonic() < deadline:
                if not selector.select(timeout=.10):
                    continue
                chunk = os.read(process.stdout.fileno(), min(65536, FRAME_BYTES - len(buffer)))
                if not chunk:
                    if not buffer and job.frames and process.wait(timeout=.5) == 0:
                        outcome = "finished"
                        job.stop.wait(max(0, next_frame_at - time.monotonic()))
                    break
                buffer.extend(chunk)
                if len(buffer) == FRAME_BYTES:
                    if job.stop.wait(max(0, next_frame_at - time.monotonic())):
                        break
                    job.picture = Image.frombytes("RGB", FRAME_SIZE, bytes(buffer))
                    job.status = "playing"
                    buffer.clear()
                    job.frames += 1
                    if job.frames >= FPS * seconds:
                        outcome = "finished"
                        job.stop.wait(1 / FPS)
                        break
                    now = time.monotonic()
                    next_frame_at = max(next_frame_at + 1 / FPS, now)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    finally:
        os.close(fd)
        if process is not None:
            with suppress(OSError):
                process.stdout.close()
            if process.poll() is None:
                with suppress(OSError):
                    process.terminate()
                try:
                    process.wait(timeout=.5)
                except subprocess.TimeoutExpired:
                    with suppress(OSError, subprocess.TimeoutExpired):
                        process.kill()
                        process.wait(timeout=.5)
        job.picture = None
        job.status = outcome


class HighlightPlayer:
    def __init__(self):
        self._job = None
        self._closing = None
        self._status = "idle"

    @property
    def status(self):
        return self._job.status if self._job is not None else self._status

    @property
    def active(self):
        return self.status in {"loading", "playing"}

    def frame(self):
        return self._job.picture if self._job is not None else None

    def start(self, path, *, excerpt_start_ms=None):
        """Start muted playback with a private file descriptor. Return immediately."""
        self.close()
        if self._closing is not None and self._closing.is_alive():
            self._status = "busy"
            return False
        self._closing = None
        if not _decoder_available():
            self._status = "unavailable"
            return False
        try:
            fd = _open_clip(Path(path))
        except (OSError, TypeError, ValueError):
            self._status = "failed"
            return False
        job = _Job(excerpt_start_ms=excerpt_start_ms)
        job.thread = threading.Thread(target=_play, args=(job, fd), daemon=True)
        try:
            job.thread.start()
        except RuntimeError:
            os.close(fd)
            self._status = "failed"
            return False
        self._job = job
        return True

    def close(self):
        """Hide frames immediately and let the worker stop its own decoder."""
        if self._job is not None:
            self._job.stop.set()
            self._closing = self._job.thread
            self._job = None
        self._status = "idle"
