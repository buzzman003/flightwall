"""Private family video library. The TV opens local files, never browser URLs."""
from contextlib import contextmanager, suppress
from array import array
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
import threading
import time

from PIL import Image, ImageChops, ImageStat

from .config import private_json
from .couple_photos import _album, _identity, _read_file
from .highlight_player import DECODER, _decoder_available, _decoder_env

_PROBE = Path("/usr/bin/ffprobe")
MAX_SECONDS = 20 * 60
MAX_UPLOAD = 2 * 1024 ** 3
# A hard safety limit for the private index, never an eviction threshold.
MAX_SLOTS = 2048
_INDEX_BYTES = 2 * 1024 ** 2
# Twenty minutes at 3 Mbps video + 128 kbps audio, plus muxing headroom.
_MAX_NORMALIZED = 512 * 1024 ** 2
_RESERVE = 4 * 1024 ** 3
_FOLDER = "family-videos"
_INDEX = "family-videos.json"
_DEFAULTS = {"seconds": 30, "muted": False, "volume": 100, "first_only": True}
_OWNERS = ("chris", "lisa")
_UPLOAD = threading.Lock()
_WRITE = threading.RLock()


class Busy(Exception):
    pass


class Unavailable(Exception):
    pass


class LibraryFull(OSError):
    pass


class InsufficientSpace(OSError):
    pass


@dataclass(frozen=True)
class Video:
    key: str
    path: Path
    duration: float
    added: float
    has_audio: bool
    identity: tuple
    new_upload: bool = False


def _available():
    try:
        info = _PROBE.stat()
        return (_decoder_available() and stat.S_ISREG(info.st_mode)
                and info.st_uid == 0 and not info.st_mode & 0o022 and os.access(_PROBE, os.X_OK))
    except OSError:
        return False


def _check_private(info, directory=False):
    if (not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode)
            or (not directory and info.st_nlink != 1)
            or (os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077))):
        raise ValueError("Invalid private video storage")
    return info


def _folder(data_dir, owner=None, *, create=False):
    root = Path(data_dir) / _FOLDER
    if owner is not None and owner not in _OWNERS:
        raise ValueError
    for path in ([root, root / owner] if owner else [root]):
        if create:
            path.mkdir(mode=0o700, exist_ok=True)
        _check_private(path.lstat(), directory=True)
    return path


def _validate(prefs):
    if (not isinstance(prefs, dict) or set(prefs) not in (set(_DEFAULTS), set(_DEFAULTS) - {"first_only"})
            or type(prefs.get("first_only", False)) is not bool
            or (prefs.get("first_only") and prefs["muted"])
            or type(prefs["seconds"]) is not int
            or prefs["seconds"] not in range(0, MAX_SECONDS + 1, 10)
            or type(prefs["muted"]) is not bool or type(prefs["volume"]) is not int
            or not 0 <= prefs["volume"] <= 100):
        raise ValueError
    return prefs


def _set_preferences(doc, fields):
    # Keep the old three-field record readable and silent on a rollback.
    prefs = dict(_validate(fields))
    doc["first_only"] = prefs.pop("first_only", False)
    if doc["first_only"]:
        prefs["muted"] = True
    doc["settings"] = prefs


def _preferences(doc):
    if doc.get("first_only"):
        return dict(doc["settings"], muted=False, first_only=True)
    return dict(doc["settings"])


def _index(data_dir):
    path = Path(data_dir) / _INDEX
    try:
        info = _check_private(path.lstat())
    except FileNotFoundError:
        doc = {"items": []}
        _set_preferences(doc, _DEFAULTS)
        return doc
    if not 0 < info.st_size <= _INDEX_BYTES:
        raise ValueError
    raw = _read_file(path, _identity(info), _INDEX_BYTES)
    if raw is None:  # The backend may have atomically published a new index.
        raise ValueError
    doc = json.loads(raw)
    _validate(doc["settings"])
    if (type(doc.get("first_only", False)) is not bool or "first_only" in doc["settings"]
            or (doc.get("first_only") and not doc["settings"]["muted"])):
        raise ValueError
    items = doc["items"]
    if not isinstance(items, list) or len(items) > MAX_SLOTS:
        raise ValueError
    for row in items:
        if (row["owner"] not in _OWNERS or not re.fullmatch("[a-f0-9]{32}", row["token"])
                or not all(re.fullmatch("[a-f0-9]{64}", row[k]) for k in ("key", "source"))
                or type(row["size"]) is not int or not 0 < row["size"] <= _MAX_NORMALIZED
                or type(row["added"]) is not int or row["added"] < 0
                or type(row["duration"]) not in (int, float) or not 0 < row["duration"] <= MAX_SECONDS
                or type(row["audio"]) is not bool or type(row.get("new_upload", False)) is not bool):
            raise ValueError
    if any(len({r[k] for r in items}) != len(items) for k in ("token", "key", "source")):
        raise ValueError
    return doc


def _path(data_dir, row):
    return _folder(data_dir, row["owner"]) / ("family-video-" + row["key"] + ".mp4")


def _video(data_dir, row):
    path = _path(data_dir, row)
    info = _check_private(path.lstat())
    if info.st_size != row["size"]:
        raise ValueError
    return Video(row["key"], path, row["duration"], row["added"], row["audio"], _identity(info),
                 row.get("new_upload", False))


def open_video(video):
    """Revalidate the inventoried file before passing an owned descriptor to ffmpeg."""
    path = video.path
    if (_folder(path.parents[2], path.parent.name) != path.parent
            or path.name != "family-video-" + video.key + ".mp4"):
        raise ValueError
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if _identity(_check_private(os.fstat(fd))) != video.identity:
            raise ValueError
        return fd
    except BaseException:
        os.close(fd)
        raise


_INVALID = (OSError, ValueError, TypeError, KeyError, RecursionError)


def library_stamp(data_dir, presence_eligible):
    """Recheck the album gate before reusing the TV's local inventory."""
    try:
        if data_dir and _album(Path(data_dir), presence_eligible):
            return _identity(_check_private((Path(data_dir) / _INDEX).lstat()))
    except _INVALID:
        pass
    return None


def videos(data_dir, presence_eligible=False):
    """Called only after the same display readiness checks as family photos."""
    try:
        if not data_dir or not _album(Path(data_dir), presence_eligible):
            return ()
        result = []
        for row in _index(data_dir)["items"]:
            with suppress(OSError, ValueError):
                result.append(_video(data_dir, row))
        return tuple(result)
    except _INVALID:
        return ()


def settings(data_dir):
    try:
        return _preferences(_index(data_dir))
    except _INVALID:
        return dict(_DEFAULTS, muted=True, first_only=False)


def summary(data_dir, owner, enabled):
    """No filenames, original names, media bytes, other owners' records or hashes."""
    result = dict(_DEFAULTS, enabled=False, videoEnabled=False, count=0, slots=MAX_SLOTS, uploads=[])
    if not enabled or not _album(Path(data_dir), True):
        return result
    result["enabled"] = True
    try:
        doc = _index(data_dir)
        items = doc["items"]
        result.update(first_only=False)
        result.update(_preferences(doc), videoEnabled=_available(), count=len(items), uploads=[
            {"key": row["token"], "added": row["added"], "duration": row["duration"],
             "hasAudio": row["audio"]} for row in items if row["owner"] == owner])
    except _INVALID:
        pass
    return result


def change(data_dir, owner, action, fields):
    """The caller has rechecked pairing and holds the Companion mutation lock."""
    if owner not in _OWNERS or not _album(Path(data_dir), True):
        raise ValueError
    with _WRITE:
        doc = _index(data_dir)
        if action == "video_settings":
            _set_preferences(doc, fields)
            private_json(Path(data_dir) / _INDEX, doc)
        elif action == "remove_video" and set(fields) == {"key"}:
            row = next((r for r in doc["items"] if r["owner"] == owner and r["token"] == fields["key"]), None)
            if not row:
                raise ValueError
            path = _path(data_dir, row)
            doc["items"].remove(row)
            private_json(Path(data_dir) / _INDEX, doc)
            path.unlink(missing_ok=True)
        else:
            raise ValueError


def _input(fd):
    # MOV demuxer only. Ignore external references, network streams and playlists.
    return ["-protocol_whitelist", "fd", "-enable_drefs", "0", "-use_absolute_path", "0",
            "-max_streams", "12", "-threads", "2", "-f", "mov", "-fd", str(fd), "-i", "fd:"]


def _probe(stream):
    stream.seek(0)
    fd = stream.fileno()
    result = subprocess.run(
        [str(_PROBE), "-v", "error", "-max_alloc", "134217728", "-show_entries",
         "stream=codec_type,codec_name,width,height,duration:format=duration", "-of", "json",
         *_input(fd)], pass_fds=(fd,), env=_decoder_env(), stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15, check=True)
    data = json.loads(result.stdout)
    tracks = data["streams"]
    movie = next((s for s in tracks if s["codec_type"] == "video"), None)
    if (len(tracks) > 12 or not movie or movie["codec_name"] not in ("h264", "hevc")
            or not 2 <= movie["width"] <= 4096 or not 2 <= movie["height"] <= 4096
            or movie["width"] * movie["height"] > 4096 * 2160):
        raise ValueError
    length = float(data["format"]["duration"])
    duration = float(movie.get("duration", length))
    if not (0 < length <= MAX_SECONDS + .1 and 0 < duration <= MAX_SECONDS + .1):
        raise ValueError
    return min(duration, MAX_SECONDS), any(s["codec_type"] == "audio" for s in tracks)


def _normalize(source, output):
    """Decode and re-encode only picture and optional sound. Never publish the source."""
    duration, _ = _probe(source)
    source.seek(0)
    source_fd, output_fd = source.fileno(), output.fileno()
    filters = ("fps=30,scale=w='min(iw,if(gte(iw,ih),1920,1080))':"
               "h='min(ih,if(gte(iw,ih),1080,1920))':force_original_aspect_ratio=decrease:"
               "force_divisible_by=2:flags=bicubic,setsar=1")
    subprocess.run(
        [str(DECODER), "-y", "-hide_banner", "-loglevel", "error", "-nostdin", "-xerror",
         "-max_alloc", "134217728", "-max_pixels", "8847360", "-filter_threads", "1",
         *_input(source_fd), "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn",
         "-map_metadata", "-1", "-map_metadata:s", "-1", "-map_chapters", "-1",
         "-t", str(duration), "-fs", str(_MAX_NORMALIZED), "-vf", filters,
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-threads:v", "2", "-preset", "veryfast",
         "-crf", "21", "-maxrate", "3000k", "-bufsize", "6M", "-g", "60",
         "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-ar", "48000",
         "-f", "mp4", "-fd", str(output_fd), "fd:"],
        pass_fds=(source_fd, output_fd), env=_decoder_env(), stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2400, check=True)
    if not 0 < os.fstat(output_fd).st_size <= _MAX_NORMALIZED:
        raise ValueError
    actual, audio = _probe(output)
    if not math.isclose(duration, actual, abs_tol=.25):
        raise ValueError
    return actual, audio


def _require_space(folder, remaining):
    if shutil.disk_usage(folder).free < _RESERVE + remaining:
        raise InsufficientSpace


def _receive(body, size, source, folder):
    digest = hashlib.sha256()
    deadline = time.monotonic() + 1800
    read = getattr(body, "read1", body.read)
    until_check = 0
    while size > 0:
        if until_check <= 0:
            _require_space(folder, size + _MAX_NORMALIZED)
            until_check = 32 * 1024 ** 2
        block = read(min(size, 256 * 1024))
        if not block or len(block) > size or time.monotonic() > deadline:
            raise ValueError
        source.write(block)
        digest.update(block)
        size -= len(block)
        until_check -= len(block)
    source.flush()
    return digest.hexdigest()


def _sample(fd, duration, *, audio):
    """Read only normalized local copies. Discard the comparison data after this upload."""
    os.lseek(fd, 0, os.SEEK_SET)
    stream = (["-map", "0:a:0", "-ac", "1", "-ar", "4000", "-f", "s16le"]
              if audio else ["-map", "0:v:0", "-vf", "fps=2,scale=48:32:flags=area",
                             "-pix_fmt", "rgb24", "-threads", "1", "-f", "rawvideo"])
    return subprocess.run(
        [str(DECODER), "-nostdin", "-loglevel", "error", "-xerror", "-filter_threads", "1",
         "-max_alloc", "134217728", "-max_pixels", "8847360", *_input(fd),
         "-t", str(duration), *stream, "pipe:1"], pass_fds=(fd,), env=_decoder_env(),
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=90, check=True).stdout


def _same_sound(left, right):
    # A shared duration or a silent track alone is insufficient evidence.
    if len(left) != len(right) or len(left) < 16000:
        return False
    a, b = array("h", left), array("h", right)
    energy = sum(x*x for x in a) * sum(y*y for y in b)
    return energy > 0 and sum(x*y for x, y in zip(a, b)) >= .995 * math.sqrt(energy)


def _same_frames(left, right):
    if len(left) != len(right) or len(left) < 4 * 48 * 32 * 3 or len(left) % (48 * 32 * 3):
        return False
    size = (48, len(left) // (48 * 3))
    delta = ImageChops.difference(Image.frombytes("RGB", size, left), Image.frombytes("RGB", size, right))
    return (max(hi for _, hi in delta.getextrema()) <= 26
            and sum(ImageStat.Stat(delta).mean) / 3 <= 1.8)


def _reencoded(data_dir, output, entry, items):
    """Two phones can export the same clip at different resolutions.

    Only pay for a comparison when the canonical durations agree. Check
    the waveform first and then frames across the entire movie. A missing
    signal, changed file or inconclusive comparison always keeps both.
    """
    duration = entry["duration"]
    if not entry["audio"] or duration < 2 or not _decoder_available():
        return None
    candidates = [row for row in items if row["audio"] and row["duration"] == duration]
    if any(row["key"] == entry["key"] for row in candidates):
        return None  # _commit handles exact matches.
    sound = frames = None
    for row in candidates[:4]:
        try:
            video = _video(data_dir, row)
            with os.fdopen(open_video(video), "rb") as f:
                if sound is None:
                    sound = _sample(output.fileno(), duration, audio=True)
                if not _same_sound(sound, _sample(f.fileno(), duration, audio=True)):
                    continue
                if frames is None:
                    frames = _sample(output.fileno(), duration, audio=False)
                if _same_frames(frames, _sample(f.fileno(), duration, audio=False)):
                    return video
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
    return None


def _commit(data_dir, pending, entry, matched=None):
    with _WRITE:
        if not _album(Path(data_dir), True):
            raise Unavailable
        doc = _index(data_dir)
        for row in doc["items"]:
            if row["key"] == entry["key"] or row["source"] == entry["source"]:
                _video(data_dir, row)  # Never report a missing or inaccessible file as a success.
                return
            if matched and row["key"] == matched.key:
                with suppress(OSError, ValueError):
                    if _video(data_dir, row) == matched:
                        return
        if len(doc["items"]) >= MAX_SLOTS:
            raise LibraryFull
        _require_space(pending.parent, _INDEX_BYTES)
        doc["items"].insert(0, entry)
        target = _path(data_dir, entry)
        os.replace(pending, target)
        try:
            private_json(Path(data_dir) / _INDEX, doc)
        except BaseException:
            target.unlink(missing_ok=True)
            raise


@contextmanager
def _upload_slot(data_dir):
    """One encoder per board, including during a backend restart."""
    if not _UPLOAD.acquire(blocking=False):
        raise Busy
    fd = None
    try:
        root = _folder(data_dir, create=True)
        if os.name == "posix":
            import fcntl
            fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Busy from None
        # A shutdown during conversion can leave the unpublished output behind.
        for owner in _OWNERS:
            try:
                folder = _folder(data_dir, owner)
            except FileNotFoundError:
                continue
            for path in folder.glob(".family-video-*"):
                if re.fullmatch(r"\.family-video-[a-z0-9_]{8}", path.name):
                    _check_private(path.lstat())
                    path.unlink()
        yield
    finally:
        if fd is not None:
            os.close(fd)
        _UPLOAD.release()


@contextmanager
def prepare(data_dir, owner, body, size, *, check_access=None):
    """Stream into private scratch on the HTTP worker. Commit only after reauthorization."""
    if (owner not in _OWNERS or not _album(Path(data_dir), True) or not _available()):
        raise Unavailable
    if not 1 <= size <= MAX_UPLOAD:
        raise ValueError
    with _upload_slot(data_dir):
        folder = _folder(data_dir, owner, create=True)
        with tempfile.TemporaryFile(dir=folder) as source:
            source_key = _receive(body, size, source, folder)
            if check_access is not None:
                check_access()
            items = _index(data_dir)["items"]
            match = next((r for r in items if r["source"] == source_key), None)
            if match:
                yield lambda: _video(data_dir, match)
                return
            if len(items) >= MAX_SLOTS:
                raise LibraryFull
            _require_space(folder, _MAX_NORMALIZED)
            output = tempfile.NamedTemporaryFile(dir=folder, prefix=".family-video-", delete=False)
            pending = Path(output.name)
            try:
                with output:
                    duration, audio = _normalize(source, output)
                    output.flush()
                    os.fsync(output.fileno())
                    output.seek(0)
                    digest = hashlib.sha256()
                    for chunk in iter(lambda: output.read(1024 * 1024), b""):
                        digest.update(chunk)
                    entry = dict(key=digest.hexdigest(), source=source_key, size=output.tell(),
                                 owner=owner, token=secrets.token_hex(16), added=int(time.time()),
                                 duration=duration, audio=audio, new_upload=True)
                    matched = _reencoded(data_dir, output, entry, items)
                if not 0 < entry["size"] <= _MAX_NORMALIZED:
                    raise ValueError
                yield lambda: _commit(data_dir, pending, entry, matched)
            finally:
                pending.unlink(missing_ok=True)
