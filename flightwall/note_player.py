"""Local-only playback for family voice and video notes. No media in status."""
from contextlib import suppress
from datetime import datetime, timezone
import math
import os
from pathlib import Path
import select
import stat
import subprocess
import threading
import time

from PIL import Image, ImageDraw

from . import family_notes
from .call_media import _AUDIO, _environment, _speaker
from .highlight_player import DECODER, FRAME_BYTES, FRAME_SIZE, _decoder_available, _video_args
from .render import (AMBER, BASE_SIZE, BG, CYAN, GREEN, LINE, MUTED, PANEL, WHITE,
                     _deck_progress, _header, _text)
from .time_format import format_time


VIEW = "family_note"
_ERRORS = (OSError, ValueError, TypeError, OverflowError, subprocess.SubprocessError)


def _command(fd, audio_fd, video, start, length):
    # One decoder keeps the two tracks together. Both outputs are anonymous
    # pipes, and the only input is the already verified local MOV descriptor.
    seek = ["-re", "-ss", f"{start:.4f}"]
    duration = f"{length:.4f}"
    if video:
        command = _video_args(fd, seek, duration)
    else:
        command = [str(DECODER), "-hide_banner", "-loglevel", "error", "-nostdin",
                   "-max_alloc", "67108864", "-protocol_whitelist", "fd,pipe",
                   "-enable_drefs", "0", "-use_absolute_path", "0", "-threads", "1",
                   "-f", "mov", "-fd", str(fd), *seek, "-i", "fd:"]
    return [*command, "-map", "0:a:0", "-vn", "-sn", "-dn", "-t", duration,
            "-ac", "1", "-ar", "16000", "-flush_packets", "1", "-f", "s16le", f"pipe:{audio_fd}"]


class _Playback:
    """Keep HDMI and decoder activity bounded by the visible TV turn."""

    def __init__(self, root, note, start):
        self._children = []
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self.seen = time.monotonic()
        self.status = "loading"
        self.picture = self.started = None
        self.until = datetime.fromisoformat(note["until"]) if note["until"] else None
        self.worker = threading.Thread(target=self._run, args=(root, note, start),
                                       name="family-note", daemon=True)
        self.worker.start()

    def _allowed(self):
        return (not self._stop.is_set() and time.monotonic() - self.seen < 1.5
                and (self.until is None or datetime.now(timezone.utc) < self.until))

    def _spawn(self, command, **options):
        with self._lock:
            if not self._allowed():
                raise ValueError("Playback stopped")
            process = subprocess.Popen(command, env=_environment(), stderr=subprocess.DEVNULL,
                                       bufsize=0, **options)
            self._children.append(process)
            return process

    def stop(self):
        self._stop.set()
        with self._lock:
            for child in self._children:
                with suppress(OSError):
                    if child.poll() is None:
                        child.kill()
        self.picture = None

    def _run(self, root, note, start):
        outcome = "failed"
        fd = read = write = None
        try:
            if not _decoder_available():
                return
            sink = _speaker()
            path = family_notes.media_path(root, note["id"])
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) != 0o600 or not 0 < info.st_size <= family_notes.MAX_OUTPUT):
                return
            video = note["kind"] == "video"
            length = note["seconds"] - start
            read, write = os.pipe()
            speaker = self._spawn(["/usr/bin/pacat", "--playback", "--device=" + sink, *_AUDIO],
                                  stdin=read, stdout=subprocess.DEVNULL)
            os.close(read)
            read = None
            decoder = self._spawn(_command(fd, write, video, start, length), pass_fds=(fd, write),
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE if video else subprocess.DEVNULL)
            os.close(write)
            write = None
            stream = decoder.stdout
            raw = bytearray()
            self.started = time.monotonic()
            self.status = "playing"
            while self._allowed() and time.monotonic() - self.started < length + 3:
                if not os.fstat(fd).st_nlink:
                    break
                if decoder.poll() is not None and speaker.poll() is not None:
                    if not decoder.returncode and not speaker.returncode and (not video or self.picture is not None):
                        outcome = "finished"
                    break
                if speaker.poll() not in (None, 0):
                    break
                if stream is None:
                    self._stop.wait(.04)
                    continue
                if not select.select([stream], [], [], .04)[0]:
                    continue
                chunk = os.read(stream.fileno(), min(65536, FRAME_BYTES - len(raw)))
                if not chunk:
                    stream = None
                    continue
                raw.extend(chunk)
                if len(raw) == FRAME_BYTES:
                    self.picture = Image.frombytes("RGB", FRAME_SIZE, bytes(raw))
                    raw.clear()
        except _ERRORS:
            pass
        finally:
            self.stop()
            for handle in (fd, read, write):
                if handle is not None:
                    with suppress(OSError):
                        os.close(handle)
            for child in self._children:
                with suppress(OSError, subprocess.SubprocessError):
                    if child.stdout:
                        child.stdout.close()
                    child.wait(timeout=.5)
            self.status = outcome


class NotePlayer:
    def __init__(self, root):
        self.root = Path(root) if isinstance(root, (str, os.PathLike)) else None
        self.rows = {}
        self.refresh_at = 0.
        self.stamp = None
        self.job = None
        self.stop()

    def stop(self):
        if self.job:
            self.job.stop()
        self.job = self.key = self.picture = None
        self.start = self.position = 0.
        self.status = "idle"

    def dismiss(self):
        if self.key is None:
            return
        row = self.rows.get(self.key)
        self.stop()
        self.refresh_at = 0.
        if row:
            with suppress(*_ERRORS):
                family_notes.acknowledge(self.root, row["id"])

    def slots(self, now, wall_now, permitted):
        if not permitted or self.root is None:
            self.stop()
            self.rows.clear()
            self.refresh_at = 0.
            return []
        # A phone can retract a visible note, including a paused one. Check
        # for a directory change every displayed frame without walking it.
        stamp = self.stamp
        if self.key or now >= self.refresh_at:
            try:
                stamp = (self.root / "family-notes").lstat().st_mtime_ns
            except OSError:
                stamp = None
        if stamp != self.stamp or now >= self.refresh_at:
            self.stamp = stamp
            self.refresh_at = now + 1
            try:
                self.rows = {VIEW + ":" + row["id"]: row for row in family_notes.list_notes(self.root)}
            except (*_ERRORS, KeyError):
                self.rows.clear()
        slots = []
        for key, row in list(self.rows.items()):
            try:
                if (row["kind"] not in ("voice", "video") or row["caller"] not in ("Chris", "Lisa")
                        or not 0 < row["seconds"] <= family_notes.MAX_SECONDS
                        or datetime.fromisoformat(row["created"]) > wall_now
                        or row["until"] and datetime.fromisoformat(row["until"]) <= wall_now):
                    del self.rows[key]
                    continue
            except (*_ERRORS, KeyError):
                del self.rows[key]
                continue
            slots.append({"view": VIEW, "key": key, "duration_seconds": max(3, row["seconds"])})
        if self.key is not None and self.key not in self.rows:
            self.stop()
        return slots

    def update(self, entry, paused):
        key = entry["key"]
        if key != self.key:
            self.stop()
        if key not in self.rows:
            return
        self.key = key
        row = self.rows[key]
        if self.status in ("failed", "finished"):
            return
        if self.job:
            self.job.seen = time.monotonic()
            self.status = self.job.status
            if self.job.started is not None:
                self.position = min(row["seconds"], self.start + self.job.seen - self.job.started)
            if self.job.picture is not None:
                self.picture = self.job.picture
            if self.status in ("finished", "failed"):
                self.job = None
                self.picture = None
                return
            if paused:
                self.job.stop()
                self.job = None
        if paused:
            self.status = "paused"
        elif not self.job:
            self.start = self.position
            if self.start >= row["seconds"]:
                self.status = "finished"
                return
            self.status = "loading"
            try:
                self.job = _Playback(self.root, row, self.start)
            except (*_ERRORS, RuntimeError):
                self.status = "failed"

    def render(self, state, wall_now, zone):
        row = self.rows[self.key]
        duration = row["seconds"]
        played = min(1., self.position / duration)
        state["card_remaining"] = 1 - played
        state["display_timezone"] = zone.key
        state["demo"] = False
        image = Image.new("RGB", BASE_SIZE, BG)
        draw = ImageDraw.Draw(image)
        _header(draw, state, wall_now, "")
        video = row["kind"] == "video"
        label = {"loading": "OPENING", "playing": "PLAYING", "paused": "PAUSED",
                 "finished": "PLAYED", "failed": "UNAVAILABLE"}.get(self.status, "")
        when = datetime.fromisoformat(row["created"]).astimezone(zone)
        stamp = format_time(when, date_format="%a %b %d")
        clock = lambda t: "%d:%02d" % divmod(int(t), 60)
        elapsed = clock(self.position) + " / " + clock(math.ceil(duration))
        x = 338 if video else 310
        draw.rounded_rectangle((14, 42, 497, 227), 7, fill=PANEL, outline=LINE)
        draw.line((x-14, 55, x-14, 214), fill=LINE)
        _text(draw, (x, 59), "VIDEO NOTE" if video else "VOICE NOTE", CYAN, 2)
        _text(draw, (x, 85), row["caller"], WHITE, 4)
        _text(draw, (x, 124), stamp, MUTED)
        _text(draw, (x, 148), elapsed, WHITE, 2)
        draw.rectangle((x, 171, 482, 174), fill=LINE)
        draw.rectangle((x, 171, x + round((482 - x) * played), 174), fill=AMBER)
        draw.rounded_rectangle((x, 190, x+18, 208), 3, fill=CYAN)
        _text(draw, (x+7, 196), "D", BG)
        _text(draw, (x+26, 193), "DISMISS", WHITE, 2)
        if video and self.picture is not None:
            image.info["camera_highlight_video"] = ((18, 46, 302, 178), self.picture)
        else:
            center = (x - 1) // 2
            if not video:
                # An animated equalizer motif. Audio never goes into the UI.
                for index in range(-25, 26):
                    swing = math.sin(index * .72 + 5 * self.position)
                    height = round(2 + (1 - abs(index)/26) * (16 + 22 * swing * swing))
                    color = CYAN if (index+25)/50 > played else AMBER
                    left = center + index * 5
                    draw.rounded_rectangle((left-1, 119-height, left+1, 119+height), 1, fill=color)
            _text(draw, (center, 125 if video else 182), label, GREEN if self.status == "playing" else AMBER,
                  2, align="center")
        _deck_progress(draw, state, image)
        return image
