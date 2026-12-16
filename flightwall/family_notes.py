"""Short, private recordings for the TV. No media URL or remote playback."""
from contextlib import contextmanager, suppress
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import threading
import time

from . import family_media
from .highlight_player import DECODER, _decoder_env


MAX_UPLOAD = 64 * 1024 ** 2
MAX_OUTPUT = 32 * 1024 ** 2
MAX_SECONDS = 120
MAX_PER_CALLER = 8
_UPLOAD = threading.Lock()
_KEY = re.compile(r"[0-9a-f]{32}")
# All fields are server-generated. A single rename publishes both the media
# and the inventory entry, including across backend / display restarts.
_NAME = re.compile(r"([0-9a-f]{32})\.(Chris|Lisa)\.(voice|video)\.(2h|ack)\."
                   r"([0-9]{16})\.([1-9][0-9]{0,5})\.([1-9][0-9]{0,7})\.mp4")
_PENDING = re.compile(r"\.pending-[a-z0-9_]{8}")


def _folder(data_dir, *, create=False):
    path = Path(data_dir).absolute() / "family-notes"
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    family_media._check_private(path.lstat(), directory=True)
    return path


@contextmanager
def _encoder(folder):
    """One writer, even if two backend processes overlap during a restart."""
    if not _UPLOAD.acquire(blocking=False):
        raise family_media.Busy
    fd = None
    try:
        if os.name == "posix":
            import fcntl
            fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise family_media.Busy from None
        for item in folder.iterdir():
            if _PENDING.fullmatch(item.name):
                item.unlink(missing_ok=True)
        yield
    finally:
        if fd is not None:
            os.close(fd)
        _UPLOAD.release()


def _records(data_dir):
    try:
        folder = _folder(data_dir)
        files = list(folder.iterdir())
    except (OSError, ValueError, TypeError):
        return
    now = datetime.now(timezone.utc)
    for path in files:
        if _PENDING.fullmatch(path.name):
            # Reap a partial transcode after power loss. An active upload
            # owns the non-blocking lock, so the TV never waits for it.
            with suppress(OSError, family_media.Busy), _encoder(folder):
                pass
            continue
        match = _NAME.fullmatch(path.name)
        if not match:
            continue
        key, caller, kind, expiry, stamp, millis, size = match.groups()
        created = datetime.fromtimestamp(int(stamp) / 1_000_000, timezone.utc)
        until = created + timedelta(hours=2) if expiry == "2h" else None
        try:
            if until and now >= until:
                path.unlink(missing_ok=True)
                continue
            if (not 0 < int(millis) <= MAX_SECONDS * 1000 or not 0 < int(size) <= MAX_OUTPUT
                    or family_media._check_private(path.lstat()).st_size != int(size)):
                continue
        except (OSError, ValueError):
            continue  # Concurrent dismissal, not a reason to hide other notes.
        yield path, {"id": key, "kind": kind, "caller": caller, "seconds": int(millis) / 1000,
                     "created": created.isoformat(), "until": until.isoformat() if until else None}


def list_notes(data_dir):
    """TV inventory only. The Companion must project this to its sender."""
    return sorted((row for _, row in _records(data_dir)), key=lambda row: row["created"])


def media_path(data_dir, key):
    if isinstance(key, str) and _KEY.fullmatch(key):
        for path, row in _records(data_dir):
            if row["id"] == key:
                return path
    raise ValueError("Recording unavailable")


def acknowledge(data_dir, key, *, caller=None):
    """The TV may dismiss either sender. A phone may retract only its own."""
    if isinstance(key, str) and _KEY.fullmatch(key):
        for path, row in _records(data_dir):
            if row["id"] == key and caller in (None, row["caller"]):
                path.unlink(missing_ok=True)
                return True
    return False


def _input(stream):
    # A buffered read followed by stream.seek(0) can leave the *descriptor*
    # thousands of bytes ahead. The child inherits that descriptor directly.
    stream.flush()
    fd = stream.fileno()
    os.lseek(fd, 0, os.SEEK_SET)
    head = os.read(fd, 12)
    os.lseek(fd, 0, os.SEEK_SET)
    if head[4:8] == b"ftyp":
        return family_media._input(fd)  # MOV, external data references disabled.
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return ["-protocol_whitelist", "fd", "-max_streams", "2", "-threads", "2",
                "-f", "matroska", "-fd", str(fd), "-i", "fd:"]
    raise ValueError


def _run(args, descriptors, seconds, *, probe=False):
    # No credentials, report files, URLs or paths from the browser or service.
    env = _decoder_env() or os.environ
    safe = {k: env[k] for k in ("LD_LIBRARY_PATH", "LANG") if k in env}
    return subprocess.run(args, pass_fds=descriptors, env=safe, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE if probe else subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, timeout=seconds, check=True)


def _probe(stream, kind, *, normalized=False):
    result = _run([str(family_media._PROBE), "-v", "error", "-max_alloc", "134217728",
                   "-max_pixels", "8847360", "-show_entries",
                   "stream=codec_type,codec_name,width,height,duration,channels:format=duration",
                   "-of", "json", *_input(stream)], (stream.fileno(),), 10, probe=True)
    data = json.loads(result.stdout)
    tracks = data["streams"]
    if sorted(s["codec_type"] for s in tracks) != (["audio", "video"] if kind == "video" else ["audio"]):
        raise ValueError
    for track in tracks:
        codec = track["codec_name"]
        if track["codec_type"] == "audio":
            if codec not in (("aac",) if normalized else ("opus", "aac")) or not 1 <= track["channels"] <= 2:
                raise ValueError
        elif (codec not in (("h264",) if normalized else ("vp8", "vp9", "h264", "hevc"))
              or not 2 <= track["width"] <= 4096 or not 2 <= track["height"] <= 4096
              or track["width"] * track["height"] > 8847360):
            raise ValueError
    # Browser WebM often has no duration. Limit the encode itself as well,
    # then measure the final MP4, including the audio track.
    limit = MAX_SECONDS if normalized else MAX_SECONDS + .5
    for item in [data["format"], *tracks]:
        if "duration" in item and not 0 < float(item["duration"]) <= limit:
            raise ValueError
    if normalized:
        return float(data["format"]["duration"])


def _normalize(source, output, kind):
    _probe(source, kind)
    video = []
    if kind == "video":
        filters = ("fps=24,scale=w='min(iw,if(gte(iw,ih),1280,720))':"
                   "h='min(ih,if(gte(iw,ih),720,1280))':force_original_aspect_ratio=decrease:"
                   "force_divisible_by=2:flags=bilinear,setsar=1")
        video = ["-map", "0:v:0", "-vf", filters, "-c:v", "libx264", "-pix_fmt", "yuv420p",
                 "-threads:v", "2", "-preset", "veryfast", "-crf", "23", "-maxrate", "1600k",
                 "-bufsize", "3200k", "-g", "48"]
    descriptors = source.fileno(), output.fileno()
    _run([str(DECODER), "-y", "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror",
          "-max_alloc", "134217728", "-max_pixels", "8847360", "-filter_threads", "1",
          *_input(source), *video, "-map", "0:a:0", "-sn", "-dn", "-map_metadata", "-1",
          "-map_metadata:s", "-1", "-map_chapters", "-1", "-t", str(MAX_SECONDS - .05),
          "-fs", str(MAX_OUTPUT), "-c:a", "aac", "-b:a", "96k", "-ac", "1", "-ar", "48000",
          "-f", "mp4", "-fd", str(output.fileno()), "fd:"], descriptors, 150)
    if not 0 < os.fstat(output.fileno()).st_size <= MAX_OUTPUT:
        raise ValueError
    return _probe(output, kind, normalized=True)


@contextmanager
def prepare(data_dir, caller, kind, expiry, body, size, check_access):
    """Normalize without locking the Companion. Publish only after reauthorization."""
    if (caller not in ("Chris", "Lisa") or kind not in ("voice", "video")
            or expiry not in ("2h", "ack") or not 0 < size <= MAX_UPLOAD):
        raise ValueError
    if not family_media._available():
        raise family_media.Unavailable
    folder = _folder(data_dir, create=True)
    with _encoder(folder):
        if sum(row["caller"] == caller for row in list_notes(data_dir)) >= MAX_PER_CALLER:
            raise family_media.LibraryFull
        family_media._require_space(folder, size + MAX_OUTPUT)
        output = tempfile.NamedTemporaryFile(dir=folder, prefix=".pending-", delete=False)
        pending = Path(output.name)
        try:
            with output, tempfile.TemporaryFile(dir=folder) as source:
                deadline = time.monotonic() + 180
                read = getattr(body, "read1", body.read)
                while size:
                    block = read(min(size, 256 * 1024))
                    if not block or len(block) > size or time.monotonic() > deadline:
                        raise ValueError
                    source.write(block)
                    size -= len(block)
                source.flush()
                check_access()
                seconds = _normalize(source, output, kind)
                output.flush()
                os.fsync(output.fileno())
                count = os.fstat(output.fileno()).st_size
                if not 0 < seconds <= MAX_SECONDS or not 0 < count <= MAX_OUTPUT:
                    raise ValueError

            def save():
                check_access()
                family_media._require_space(folder, 0)
                key, stamp = secrets.token_hex(16), time.time_ns() // 1000
                millis = max(1, round(seconds * 1000))
                name = f"{key}.{caller}.{kind}.{expiry}.{stamp}.{millis}.{count}.mp4"
                os.replace(pending, folder / name)

            yield save
        finally:
            pending.unlink(missing_ok=True)
