"""Native-display-only photos from a fixed, private local directory."""
from __future__ import annotations

from datetime import date
from functools import lru_cache
import hashlib
import heapq
import io
import json
import os
from pathlib import Path
import random
import re
import shutil
import stat
import tempfile
import threading

from PIL import Image, ImageChops, ImageOps, ImageStat
from .config import private_json

VIEW = "couple_photos"
FOLDER = "couple-photos"
ARCHIVE = "family-photos"
ARCHIVE_WINDOW = 128
RESERVE = 4 * 1024 ** 3
ALWAYS_ON = "couple_photos_always_on"
ALBUM_SLOTS = 100
MAX_PHOTOS = 128
MAX_DAILY = 3
MAX_UPLOAD = 12 * 1024 * 1024
MAX_UPLOAD_PIXELS = 24_000_000
_JOURNAL = "photo-rotation-cache.json"
_JOURNAL_LIMIT = 256 * 1024
_MAX_RECORDS = 1024
_UPLOAD_LOCK = threading.Lock()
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


def _decode(raw):
    try:
        with Image.open(io.BytesIO(raw)) as source:
            if (source.format != "JPEG" or max(source.size) > MAX_DIMENSION
                    or source.width * source.height > MAX_PIXELS):
                return None
            picture = ImageOps.exif_transpose(source).convert("RGB")
            picture.info.clear()
            return picture
    except (OSError, ValueError, TypeError, Image.DecompressionBombError):
        return None


def _album(data_dir, presence_eligible):
    """Only read or add to an existing household album that was enabled locally."""
    settings = data_dir / "config.json"
    identity = _file_identity(settings, 256 * 1024)
    if identity is None:
        return None
    try:
        config = json.loads(_read_file(settings, identity, 256 * 1024))
        if (not isinstance(config, dict) or config.get("couple_photos_enabled") is not True
                or (not presence_eligible and config.get(ALWAYS_ON) is not True)):
            return None
        directory = data_dir / FOLDER
        return directory if stat.S_ISDIR(directory.lstat().st_mode) else None
    except (OSError, ValueError, TypeError, RecursionError):
        return None


def prepare_upload(raw, kind="image/jpeg"):
    """Bake orientation and strip all EXIF, location, comments, profiles and appended data."""
    if kind in ("image/heic", "image/heif"):
        from .heic import decode
        with decode(raw) as image:
            return _encode(image)
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_UPLOAD:
        raise ValueError("Choose a JPEG up to 12 MiB.")
    try:
        with Image.open(io.BytesIO(raw), formats=("JPEG",)) as source:
            if source.width * source.height > MAX_UPLOAD_PIXELS or max(source.size) > 10000:
                raise ValueError("Photo is too large.")
            bounds = (3840, 2160) if source.width >= source.height else (2160, 3840)
            source.thumbnail(bounds, Image.Resampling.LANCZOS)
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.info.clear()
        return _encode(image)
    except (OSError, TypeError, SyntaxError, ValueError, IndexError, Image.DecompressionBombError):
        pass
    raise ValueError("Choose a smaller, valid JPEG.")


def _encode(image):
    for quality in (91, 82, 70, 58, 45):
        output = io.BytesIO()
        image.save(output, "JPEG", quality=quality)
        if output.tell() <= MAX_BYTES:
            return output.getvalue()
    raise ValueError("Photo cannot fit the display size.")


def save_jpeg(data_dir, raw_jpeg_bytes):
    return save_prepared(data_dir, prepare_upload(raw_jpeg_bytes))


def _archived(directory, data):
    target = directory / ("family-photo-" + hashlib.sha256(data).hexdigest() + ".jpg")
    try:
        info = target.lstat()
    except FileNotFoundError:
        return target, False
    if (not stat.S_ISREG(info.st_mode) or _read_file(target, _identity(info), MAX_BYTES) != data):
        raise OSError("Invalid archived photo.")
    return target, True


def _fingerprint(raw):
    """A cheap, in-memory shortlist only. Never rely on a thumbnail to skip a save."""
    with Image.open(io.BytesIO(raw), formats=("JPEG",)) as image:
        w, h = image.size
        if min(w, h) < 256 or max(w, h) > MAX_DIMENSION or w * h > MAX_PIXELS:
            return None
        image.draft("L", (24, 24))
        return w / h, image.convert("L").resize((24, 24)).tobytes()


@lru_cache(maxsize=2 * (ARCHIVE_WINDOW + MAX_PHOTOS - ALBUM_SLOTS))
def _stored_fingerprint(path, identity):
    raw = _read_file(path, identity, MAX_BYTES)
    return _fingerprint(raw) if raw else None


@lru_cache(maxsize=2)
def _recent_uploads(folder, stamp):
    # A new archive entry changes the directory stamp. Never decode the
    # whole archive for a retry. Exact matches still cover every upload.
    return heapq.nlargest(ARCHIVE_WINDOW, (
        (path, identity) for path in folder.iterdir()
        if re.fullmatch(r"family-photo-[a-f0-9]{64}\.jpg", path.name)
        and (identity := _file_identity(path, MAX_BYTES))
    ), key=lambda row: row[1][-1])


def _upload_candidates(folder):
    for slot in range(ALBUM_SLOTS + 1, MAX_PHOTOS + 1):
        path = folder / f"{slot:02d}.jpg"
        identity = _file_identity(path, MAX_BYTES)
        if identity:
            yield path, identity
    archive = folder.parent / ARCHIVE
    try:
        info = archive.lstat()
        if stat.S_ISDIR(info.st_mode):
            yield from _recent_uploads(archive, _identity(info))
    except OSError:
        return


def _same_photo(a, b):
    """Allow slight JPEG noise but preserve edits and separate burst shots."""
    if a is None or b is None:
        return False
    small = a.resize((256, 256))
    if max(ImageStat.Stat(small).stddev) < 10:
        return False  # Too little detail to tell similar images apart.
    diff = ImageChops.difference(small, b.resize(small.size))
    if max(hi for _, hi in diff.getextrema()) > 9 or sum(ImageStat.Stat(diff).mean) / 3 > .65:
        return False
    # Compare every pixel at the smaller native resolution. A local change
    # (e.g. a face moving) can be lost in an otherwise tiny global average.
    resized = a.size != b.size
    if resized:
        if a.width < b.width:
            a, b = b, a
        a = a.resize(b.size)
    diff = ImageChops.difference(a, b)
    if sum(ImageStat.Stat(diff).mean) / 3 > (5 if resized else 2.5):
        return False
    blocks = diff.resize((b.width // 16, b.height // 16), Image.Resampling.BOX)
    return max(hi for _, hi in blocks.getextrema()) <= 24


def matching_upload(data_dir, data):
    """Find a possible re-encode before the shared mutation lock. Recheck at commit."""
    folder = _album(Path(data_dir), True)
    wanted = _fingerprint(data) if folder else None
    if not wanted:
        return data
    image = None
    for path, identity in _upload_candidates(folder):
        try:
            other = _stored_fingerprint(path, identity)
            if not other or wanted[0] != other[0]:
                continue
            if sum(abs(a - b) for a, b in zip(wanted[1], other[1])) > .75 * len(wanted[1]):
                continue
            candidate = _read_file(path, identity, MAX_BYTES)
            if not candidate:
                continue
            if candidate == data:
                return data
            if image is None:
                image = _decode(data)
            if _same_photo(image, _decode(candidate)):
                return candidate
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
    return data


def save_prepared(data_dir, data, *, match=None):
    """The 28 newest slots survive weekly sync. Retire older TV copies to an independent library."""
    if match is None:
        match = matching_upload(data_dir, data)
    with _UPLOAD_LOCK:
        folder = _album(Path(data_dir), True)
        if folder is None:
            raise ValueError("The shared album is unavailable.")
        # The same lock inode follows the weekly import through its directory exchange.
        flags = os.O_CREAT | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        lock = folder / ".photo-refresh.lock"
        with os.fdopen(os.open(lock, flags, 0o600), "wb") as handle:
            if os.name == "posix":
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX)
            opened = os.fstat(handle.fileno())
            if (not stat.S_ISREG(opened.st_mode) or _identity(opened) != _identity(lock.lstat())
                    or _album(Path(data_dir), True) != folder):
                raise OSError("Private album unavailable.")
            candidates = []
            for slot in range(ALBUM_SLOTS + 1, MAX_PHOTOS + 1):
                target = folder / f"{slot:02d}.jpg"
                try:
                    current = target.lstat()
                except FileNotFoundError:
                    candidates.append((False, 0, slot))
                    continue
                if not stat.S_ISREG(current.st_mode):
                    raise OSError("Invalid phone photo slot.")
                if (current.st_size in (len(data), len(match))
                        and _read_file(target, _identity(current), MAX_BYTES) in (data, match)):
                    return slot  # A retried request must never evict another memory.
                candidates.append((True, current.st_mtime_ns, slot))
            full, _, slot = min(candidates)
            archive = folder.parent / ARCHIVE
            if full or archive.exists() or archive.is_symlink():
                archive.mkdir(mode=0o700, exist_ok=True)
                if not stat.S_ISDIR(archive.lstat().st_mode):
                    raise OSError("Invalid photo archive.")
                if _archived(archive, data)[1] or (match is not data and _archived(archive, match)[1]):
                    return 0  # An older, already retained upload.
            if shutil.disk_usage(folder).free < RESERVE + len(data):
                raise OSError("Not enough space.")
            destination = folder / f"{slot:02d}.jpg"
            if full:
                identity = _file_identity(destination, MAX_BYTES)
                old = identity and _read_file(destination, identity, MAX_BYTES)
                if not old:
                    raise OSError("Cannot preserve older photo.")
                target, exists = _archived(archive, old)
                if not exists:
                    # Same private volume. The prior file must have a durable
                    # second name before we can atomically replace this slot.
                    os.link(destination, target)
                if os.name == "posix":
                    directory_fd = os.open(archive, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                    try:
                        os.fsync(directory_fd)
                    finally:
                        os.close(directory_fd)
            fd, tmp = tempfile.mkstemp(prefix=".upload-", dir=folder)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(tmp, destination)
            finally:
                Path(tmp).unlink(missing_ok=True)
            return slot


class LocalPhotoDeck:
    """One local-day exposure limit across normal, more and photos-only modes."""

    def __init__(self, data_dir):
        self.data_dir = Path(data_dir) if isinstance(data_dir, (str, os.PathLike)) else None
        self._refresh_at = float("-inf")
        self._presence_eligible = None
        self._entries = ()
        self._order = ()
        self._invalid = set()
        self._week = 0
        self._day = None
        self._history = {}
        self._hashes = {}
        self._journal_ok = False
        self._file = self._picture = self._projection = None
        self._archive_key = None
        self._archive = ()

    def _older_photos(self, day):
        """Walk a bounded, shifting slice of the library each day, even across restarts."""
        folder = self.data_dir / ARCHIVE
        try:
            info = folder.lstat()
            if not stat.S_ISDIR(info.st_mode):
                return ()
            key = _identity(info)
            if key != self._archive_key:
                # Only rescan when uploads change the archive, never per frame.
                paths = sorted(p for p in folder.iterdir()
                               if re.fullmatch(r"family-photo-[a-f0-9]{64}\.jpg", p.name))
                self._archive_key, self._archive = key, paths
        except OSError:
            return ()
        n = len(self._archive)
        if not n:
            return ()
        count = min(n, ARCHIVE_WINDOW)
        start = day.toordinal() * count % n
        entries = []
        for i in range(count):
            path = self._archive[(start + i) % n]
            identity = _file_identity(path, MAX_BYTES)
            if identity is not None:
                entries.append((0, path, identity))
        return entries

    def _inventory(self, presence_eligible, day):
        if self.data_dir is None:
            return ()
        directory = _album(self.data_dir, presence_eligible)
        if directory is None:
            return ()
        found = []
        for number in range(1, MAX_PHOTOS + 1):
            path = directory / f"{number:02d}.jpg"
            identity = _file_identity(path, MAX_BYTES)
            if identity is not None:
                found.append((number, path, identity))
        found.extend(self._older_photos(day))
        return tuple(found)

    def _resume(self, day):
        """Keep counts by image content, independent of file number, focus or restart."""
        self._day, self._history = day, {}
        path = self.data_dir / _JOURNAL
        try:
            identity = _file_identity(path, _JOURNAL_LIMIT)
            if identity is None:
                return not path.is_symlink() and not path.exists()
            saved = json.loads(_read_file(path, identity, _JOURNAL_LIMIT))
            previous = date.fromisoformat(saved["day"])
            rows = saved["shown"]
            if not isinstance(rows, list) or len(rows) > _MAX_RECORDS:
                return False
            for digest, count in rows:
                if (not re.fullmatch("[0-9a-f]{64}", digest) or digest in self._history
                        or type(count) is not int or not 0 <= count <= MAX_DAILY):
                    return False
                self._history[digest] = count
            if day != previous:
                # At midnight, continue an unfinished pass. Monday reseeds the
                # weekly shuffle, keeping the last two photos at the back.
                keep = MAX_PHOTOS + ARCHIVE_WINDOW if day.isocalendar()[:2] == previous.isocalendar()[:2] else 2
                self._history = dict.fromkeys(list(self._history)[-keep:], 0)
            return True
        except (OSError, TypeError, KeyError, ValueError, RecursionError):
            return False

    def _record(self, digest):
        count = self._history.pop(digest, 0)
        self._history[digest] = count + 1
        if len(self._history) > _MAX_RECORDS:
            return False
        try:
            private_json(self.data_dir / _JOURNAL, {"day": self._day.isoformat(),
                                                    "shown": list(self._history.items())})
            return True
        except OSError:
            return False

    def _available(self, entry):
        return entry not in self._invalid and self._history.get(self._hashes.get(entry), 0) < MAX_DAILY

    def _distinct(self, entries):
        # Keep the complete inventory so a copy can take over after weekly
        # refresh. Until a file has actually been read it gets its own slot.
        unique = {}
        for entry in entries:
            if entry in self._invalid:
                continue
            key = self._hashes.get(entry, entry)
            if entry == self._file or key not in unique:
                unique[key] = entry  # Never interrupt an already visible picture.
        return tuple(unique.values())

    def refresh(self, tick, permitted, local_day, *, presence_eligible=True):
        if not permitted:
            self._entries = self._order = ()
            self._archive_key, self._archive = None, ()
            self._invalid.clear()
            self._hashes.clear()
            self._refresh_at = float("-inf")
            self.select(False)
            return False
        # Date ordinals start on a Monday. Use the board's local date so a
        # daylight saving transition or a restart never shifts the selection.
        week = (local_day.toordinal() - 1) // 7
        previous = self._entries
        if (tick >= self._refresh_at or presence_eligible != self._presence_eligible
                or (self._day is not None and self._day != local_day)):
            self._presence_eligible = presence_eligible
            self._entries = self._inventory(presence_eligible, local_day)
            self._invalid.intersection_update(self._entries)
            self._refresh_at = tick + 1
        if self._entries and self._day != local_day:
            self._journal_ok = self._resume(local_day)
        if week != self._week or self._entries != previous:
            self._week = week
            self._hashes = {entry: self._hashes[entry] for entry in self._entries if entry in self._hashes}
            entries = list(self._entries)
            if len(entries) > 2:
                random.Random(week).shuffle(entries)
            # Break ties between unseen photos in favor of phone uploads.
            # Once shown, the normal least-recently-seen rule takes over.
            entries.sort(key=lambda item: -item[2][-1] if item[0] > ALBUM_SLOTS else 0)
            self._order = self._distinct(entries)
        # Finish displaying a third showing, including a paused frame.
        available = self._journal_ok and (self._file in self._order or any(map(self._available, self._order)))
        if not available:
            self.select(False)
        return available

    def select(self, visible):
        featured = self._order
        if visible and self._file in featured:
            return self._picture
        self._file = self._picture = self._projection = None
        if not visible or not self._journal_ok:
            return None
        # Hash only as needed. A fresh picture wins over every repeat. Once
        # each has appeared, the least recently shown eligible picture wins.
        rank = {key: i for i, key in enumerate(self._history)}
        while True:
            entry = min(filter(self._available, featured),
                        key=lambda item: rank.get(self._hashes.get(item), -1), default=None)
            if entry is None:
                return None
            number, path, identity = entry
            try:
                raw = (None if number == 0 and not stat.S_ISDIR(path.parent.lstat().st_mode)
                       else _read_file(path, identity, MAX_BYTES))
            except OSError:
                raw = None
            if raw is None:
                self._invalid.add(entry)
                continue
            digest = hashlib.sha256(raw).hexdigest()
            if number == 0 and path.name != "family-photo-" + digest + ".jpg":
                self._invalid.add(entry)
                continue
            if self._hashes.get(entry) != digest:
                self._hashes[entry] = digest
                self._order = featured = self._distinct(featured)
                if digest in rank or entry not in featured:
                    continue
            picture = _decode(raw)
            if picture is not None:
                self._journal_ok = self._record(digest)
                if not self._journal_ok:
                    return None
                self._file, self._picture = entry, picture
                return picture
            self._invalid.add(entry)

    def fit(self, size):
        """Keep the entire picture, with only one scaled surface cached."""
        if self._picture is None:
            return None
        if self._projection is None or self._projection[0] != size:
            picture = ImageOps.contain(self._picture, size, Image.Resampling.LANCZOS)
            self._projection = (size, picture)
        return self._projection[1]
