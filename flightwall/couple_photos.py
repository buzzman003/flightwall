"""Native-display-only photos from a fixed, private local directory."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import random
import stat

from PIL import Image, ImageOps

VIEW = "couple_photos"
FOLDER = "couple-photos"
ALWAYS_ON = "couple_photos_always_on"
MAX_PHOTOS = 24
MAX_BYTES = 4 * 1024 * 1024
MAX_DIMENSION = 3840
MAX_PIXELS = 3840 * 2160


def display_ready(status, config):
    """The private album stays on the live native display outside Guest mode."""
    snapshot = status.get("snapshot")
    return (config.get("guest_mode", False) is False and config.get("demo") is False
            and status.get("backend_available") is True
            and isinstance(snapshot, dict) and snapshot.get("demo") is False)


def eligible(status, config):
    """Use only the GUI's freshly revalidated presence in the default mode."""
    presence = status.get("presence")
    if (not display_ready(status, config) or config.get("presence_enabled") is not True
            or not isinstance(presence, dict)):
        return False
    states = set()
    for person in ("chris", "lisa"):
        report = presence.get(person)
        if not isinstance(report, dict) or report.get("stale") is not False:
            return False
        state = report.get("state")
        if state not in ("home", "away"):
            return False
        states.add(state)
    return states == {"home", "away"}


def _identity(info):
    return info.st_mode, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _file_identity(path, limit):
    try:
        info = path.lstat()
        return _identity(info) if stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit else None
    except OSError:
        return None


def _read_file(path, identity, limit):
    """Read only the same regular file that was inventoried."""
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    nonblock = getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, os.O_RDONLY | nofollow | nonblock), "rb") as stream:
        if _identity(os.fstat(stream.fileno())) != identity:
            return None
        raw = stream.read(limit + 1)
        return raw if len(raw) == identity[3] and _identity(os.fstat(stream.fileno())) == identity else None


def _decode(path, identity):
    try:
        raw = _read_file(path, identity, MAX_BYTES)
        if raw is None:
            return None
        with Image.open(io.BytesIO(raw)) as source:
            if (source.format != "JPEG" or max(source.size) > MAX_DIMENSION
                    or source.width * source.height > MAX_PIXELS):
                return None
            picture = ImageOps.exif_transpose(source).convert("RGB")
            picture.info.clear()
            return picture
    except (OSError, ValueError, TypeError, Image.DecompressionBombError):
        return None


class LocalPhotoDeck:
    """Rotate through the whole private album with a stable weekly shuffle."""

    def __init__(self, data_dir):
        self.data_dir = Path(data_dir) if isinstance(data_dir, (str, os.PathLike)) else None
        self._refresh_at = float("-inf")
        self._presence_eligible = None
        self._entries = ()
        self._order = ()
        self._invalid = set()
        self._week = 0
        self._recent = []
        self._file = self._picture = self._projection = None

    def _inventory(self, presence_eligible):
        if self.data_dir is None:
            return ()
        settings = self.data_dir / "config.json"
        config_id = _file_identity(settings, 256 * 1024)
        if config_id is None:
            return ()
        try:
            saved = json.loads(_read_file(settings, config_id, 256 * 1024))
            if not isinstance(saved, dict) or saved.get("couple_photos_enabled") is not True:
                return ()
            if not presence_eligible and saved.get(ALWAYS_ON) is not True:
                return ()
            directory = self.data_dir / FOLDER
            if not stat.S_ISDIR(directory.lstat().st_mode):
                return ()
        except (OSError, ValueError, TypeError, RecursionError):
            return ()
        found = []
        for number in range(1, MAX_PHOTOS + 1):
            path = directory / f"{number:02d}.jpg"
            identity = _file_identity(path, MAX_BYTES)
            if identity is not None:
                found.append((number, path, identity))
        return tuple(found)

    def refresh(self, tick, permitted, local_day, *, presence_eligible=True):
        if not permitted:
            self._entries = self._order = ()
            self._invalid.clear()
            self._refresh_at = float("-inf")
            self.select(False)
            return False
        # Date ordinals start on a Monday. Use the board's local date so a
        # daylight saving transition or a restart never shifts the selection.
        week = (local_day.toordinal() - 1) // 7
        previous = self._entries
        if tick >= self._refresh_at or presence_eligible != self._presence_eligible:
            self._presence_eligible = presence_eligible
            self._entries = self._inventory(presence_eligible)
            self._invalid.intersection_update(self._entries)
            self._refresh_at = tick + 1
        if week != self._week or self._entries != previous:
            if week != self._week:
                self._recent = self._recent[-2:]
            self._week = week
            entries = list(self._entries)
            if len(entries) > 2:
                random.Random(week).shuffle(entries)
            self._order = tuple(entries)
        available = any(entry not in self._invalid for entry in self._order)
        if not available:
            self.select(False)
        return available

    def select(self, visible):
        featured = self._order
        if visible and self._file in featured:
            return self._picture
        self._file = self._picture = self._projection = None
        if not visible:
            return None
        # Keep recently shown photos at the back even across a weekly shuffle.
        rank = {number: index for index, number in enumerate(self._recent)}
        entries = sorted(featured, key=lambda item: rank.get(item[0], -1))
        for entry in entries:
            if entry in self._invalid:
                continue
            number, path, identity = entry
            picture = _decode(path, identity)
            if picture is not None:
                if number in self._recent:
                    self._recent.remove(number)
                self._recent.append(number)
                self._file, self._picture = entry, picture
                return picture
            self._invalid.add(entry)
        return None

    def fit(self, size):
        """Keep the entire picture, with only one scaled surface cached."""
        if self._picture is None:
            return None
        if self._projection is None or self._projection[0] != size:
            picture = ImageOps.contain(self._picture, size, Image.Resampling.LANCZOS)
            self._projection = (size, picture)
        return self._projection[1]
