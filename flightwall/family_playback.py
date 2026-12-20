"""One private Together video slot with resumable, bounded turns.

The display owns playback and the progress journal. Only the local, normalized
file descriptor reaches the decoder. First-play sound is scoped to one TV turn.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import threading

from . import family_media
from .config import private_json
from .couple_photos import MAX_DAILY, VIEW, _file_identity, _read_file
from .highlight_player import FPS, _Job, _decoder_available, _play, _video_args


KEY = "family-video"
PROGRESS = "family-video-progress.json"
_PROGRESS_BYTES = 512 * 1024


def command(fd, start, length, volume):
    if not (0 <= start < family_media.MAX_SECONDS and 0 < length <= family_media.MAX_SECONDS
            and type(volume) is int and 0 <= volume <= 100):
        raise ValueError("Invalid video segment")
    args = _video_args(fd, ["-ss", f"{start:.4f}"], f"{length:.4f}")
    if volume:
        # A separate bounded output on this same time line. Never change
        # system volume, mixer defaults or a security camera's muted player.
        args.extend(["-map", "0:a:0", "-vn", "-sn", "-dn", "-t", f"{length:.4f}",
                     "-af", f"volume={volume / 100:.2f}", "-ac", "2", "-ar", "48000",
                     "-f", "pulse", "-buffer_duration", "100", "-name", "Flight Wall", "default"])
    return args


def start_job(video, start, length, volume):
    fd = family_media.open_video(video)
    try:
        job = _Job()
        args = command(fd, start, length, volume)
        job.thread = threading.Thread(target=_play, args=(job, fd), daemon=True,
                                      kwargs={"args": args, "seconds": length})
        job.thread.start()
        return job
    except BaseException:
        os.close(fd)
        raise


def _resume(data_dir, day):
    path = data_dir / PROGRESS
    identity = _file_identity(path, _PROGRESS_BYTES)
    if identity is None:
        if path.is_symlink() or path.exists():
            raise ValueError
        return {}
    doc = json.loads(_read_file(path, identity, _PROGRESS_BYTES))
    if not isinstance(doc["plays"], list) or len(doc["plays"]) > family_media.MAX_SLOTS:
        raise ValueError
    result = {}
    for key, position, count in doc["plays"]:
        if (not isinstance(key, str) or not re.fullmatch("[a-f0-9]{64}", key) or key in result
                or type(position) not in (float, int) or not 0 <= position <= family_media.MAX_SECONDS
                or type(count) is not int or not 0 <= count <= MAX_DAILY):
            raise ValueError
        result[key] = (position, count if doc["day"] == day.isoformat() else 0)
    return result


def _clock(seconds):
    return "%d:%02d" % divmod(int(seconds), 60)


class FamilyVideos:
    def __init__(self, data_dir):
        self.root = Path(data_dir) if isinstance(data_dir, (str, os.PathLike)) else None
        self.day = self.job = self.active = self.candidate = self.picture = None
        self.scanned_day = None
        self.progress = {}
        self.items = ()
        self.retry = {}
        self.refresh_at = float("-inf")
        self.inventory_stamp = None
        self.scan_at = float("-inf")
        self.select_at = float("-inf")
        self.eligible = None
        self.prefs = {}
        self.position = self.start = self.end = self.volume = 0
        self.failed = False

    def _save(self, finished=False):
        item = self.active
        if item is None or self.failed or (not finished and self.position <= self.start):
            return
        count = self.progress.get(item.key, (0, 0))[1]
        at_end = finished and self.end >= item.duration - .001
        self.progress.pop(item.key, None)
        self.progress[item.key] = (0 if at_end else self.position, count + int(at_end))
        try:
            private_json(self.root / PROGRESS, {"day": self.day.isoformat(),
                         "plays": [[key, *pair] for key, pair in self.progress.items()]})
        except OSError:
            self.failed = True  # Don't keep replaying a clip with no usable journal.

    def _stop(self):
        if self.job is not None:
            self.job.stop.set()
            self.job = None

    def close(self):
        if self.active is not None and self.job is not None:
            # A navigation key can arrive between the first frame and update().
            self.position = max(self.position, min(self.end, self.base + self.job.frames / FPS))
        self._stop()
        if self.active is not None:
            self.select_at = float("-inf")
            if self.position > self.start:
                self._save(finished=self.position >= self.end)
        self.active = self.picture = None

    def _next(self, tick):
        rank = {key: n for n, key in enumerate(self.progress)}
        # New arrivals come first. Then finish a movie in order before
        # restarting any movie. Break ties by least recently played.
        def order(item):
            position, count = self.progress.get(item.key, (0, 0))
            return count, 0 if item.key not in rank else 1 if position else 2, rank.get(item.key, -1)

        return min((item for item in self.items if self.retry.get(item.key, 0) <= tick
                    and self.progress.get(item.key, (0, 0))[1] < MAX_DAILY), key=order, default=None)

    def slot(self, tick, permitted, day, presence_eligible):
        if not permitted or self.root is None:
            self.close()
            self.items, self.candidate = (), None
            self.inventory_stamp = None
            self.refresh_at = float("-inf")
            return None
        if tick >= self.refresh_at or self.eligible != presence_eligible or self.scanned_day != day:
            self.refresh_at = tick + 1
            self.scanned_day = day
            self.eligible = presence_eligible
            # Uploads, settings and removals atomically replace the index. Avoid
            # walking the entire library each second. open_video still checks
            # the exact file and private directories on every decoder start.
            stamp = family_media.library_stamp(self.root, presence_eligible)
            if not stamp or stamp != self.inventory_stamp or tick >= self.scan_at:
                self.items = family_media.videos(self.root, presence_eligible)
                self.prefs = family_media.settings(self.root) if self.items else {}
                self.inventory_stamp = stamp if self.items else None
                self.scan_at = tick + 120
            if not self.items or not _decoder_available():
                self.close()
                self.candidate = None
                self.items = ()
                self.inventory_stamp = None
                return None
            if self.day != day or self.active not in self.items:
                self.close()
            if self.day != day:
                self.day = day
                try:
                    self.progress = _resume(self.root, day)
                    self.failed = False
                except (OSError, TypeError, KeyError, ValueError, RecursionError):
                    self.failed = True
            keys = {item.key for item in self.items}
            self.progress = {k: v for k, v in self.progress.items() if k in keys}
            self.retry = {k: v for k, v in self.retry.items() if k in keys and v > tick}
            self.select_at = tick
        if self.failed:
            self.close()
            return None
        # This method runs every display frame, including between video turns.
        if tick >= self.select_at:
            self.candidate = self.active or self._next(tick)
            self.select_at = tick + 1
        if not self.candidate:
            return None
        if not self.active:
            self.start = self.position = self.progress.get(self.candidate.key, (0, 0))[0]
            if self.start >= self.candidate.duration - 1 / FPS:
                self.start = self.position = 0
            length = self.prefs["seconds"] or self.candidate.duration
            self.end = min(self.candidate.duration, self.start + length)
        return {"key": KEY, "view": VIEW, "family_video": True, "duration_seconds": self.end - self.start}

    def _play_from_here(self):
        self.base = self.position
        self.job = start_job(self.active, self.base, self.end - self.base, self.volume)

    def update(self, tick, visible, paused):
        """Advance by decoded frames only. Return False when this turn is over."""
        if not visible or self.candidate is None:
            self.close()
            return False
        if self.active is None:
            self.active = self.candidate
            # Journal membership persists through midnight, unlike the daily
            # replay count. Latch the decision across pause/resume in this turn.
            self.first_turn = self.active.new_upload and self.active.key not in self.progress
            self.volume = 0
            self.muted_fallback = False
        try:
            volume = (0 if self.prefs["muted"] or not self.active.has_audio or self.muted_fallback
                      or (self.prefs.get("first_only") and not self.first_turn)
                      else self.prefs["volume"])
            if self.job is not None:
                job = self.job
                if job.picture is not None:
                    self.picture = job.picture
                self.position = min(self.end, self.base + job.frames / FPS)
                if job.status == "finished" or self.position >= self.end:
                    self.position = self.end
                    self.close()
                    return False
                if job.status == "failed":
                    if not self.volume or job.frames:
                        raise ValueError
                    # HDMI sound unavailable. One silent retry on the same clip.
                    self.muted_fallback, volume = True, 0
                if paused or volume != self.volume:
                    self._stop()
                    self._save()
                elif (self.position - self.progress.get(self.active.key, (0, 0))[0] >= 5
                      or (job.frames and self.active.key not in self.progress)):
                    self._save()
            if self.job is None and not paused:
                self.volume = volume
                self._play_from_here()
        except (OSError, RuntimeError, ValueError):
            self.retry[self.active.key] = tick + 300
            self.close()
            return False
        return True

    def label(self):
        audio = f"SOUND {self.volume}%" if self.volume else "MUTED"
        return f"{_clock(self.position)} / {_clock(math.ceil(self.active.duration))}   {audio}"
