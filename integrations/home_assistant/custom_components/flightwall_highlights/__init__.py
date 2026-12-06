"""Private exchange for Flight Wall's saved eufy person clips."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import blake2s
from io import BytesIO
import json
import logging
import os
from pathlib import Path
import re
import stat
import tempfile
from unicodedata import category
from zoneinfo import ZoneInfo


DOMAIN = "flightwall_highlights"
EUFY_DOMAIN = "eufy_home_security"
UTC = timezone.utc
LOG = logging.getLogger(__name__)
TOKEN = re.compile("[0-9a-f]{32}")
CLIP = re.compile(r"clip-[0-9a-f]{32}\.mp4")
THUMB = re.compile(r"thumb-[0-9a-f]{32}\.jpg")
PERSON_KINDS = {"PERSON", "IDENTITY_PERSON", "STRANGER_PERSON"}
MAX_CAMERA = 4
MAX_EVENTS = 100
MAX_TAGS = 3072
MAX_DURATION = 120
MAX_BYTES = 96 * 1024 * 1024
# The SDK bounds dates by the container's clock. Leave room for a timezone
# difference and a short DST day, then cut the index by elapsed time below.
ARCHIVE_DAYS = 5
ARCHIVE_REFRESH = 60
PLAY_TIMEOUT = 38
CLIP_TTL = 150
THUMB_LIMIT = 256 * 1024
THUMB_PREFIX_LIMIT = 8 * 1024 * 1024
THUMB_SIZE = (640, 360)
THUMB_CACHE_SIZE = 8
REQUEST_AGE = timedelta(seconds=25)
INDEX_AGE = timedelta(minutes=15)
HIGHLIGHT_WINDOW = timedelta(hours=48)
RECORDING_SETTLE = timedelta(seconds=30)
ACTIVITY_BURST = timedelta(minutes=2)


def _moment(value):
    if not isinstance(value, str) or len(value) > 40:
        return None
    with suppress(ValueError, OverflowError):
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is not None:
            return parsed.astimezone(UTC)
    return None


def _event_id(station_serial, camera_serial, key_type, key):
    identity = json.dumps([station_serial, camera_serial, key_type, key]).encode()
    return blake2s(identity, digest_size=16).hexdigest()


def _keys(station, device, record_id, path):
    if type(record_id) is int and record_id > 0:
        yield _event_id(station, device, "record", record_id)
    if isinstance(path, str) and 0 < len(path) <= 4096:
        yield _event_id(station, device, "path", path)


def _name(value):
    clean = "".join(char if category(char)[0] != "C" else " " for char in value)
    return " ".join(clean.split())[:48].strip() or "Camera"


def _in_window(at, now):
    return now - HIGHLIGHT_WINDOW < at <= now


def _keep_tags(tags, now):
    return OrderedDict(
        (key, stamp) for key, stamp in tags.items()
        if now - HIGHLIGHT_WINDOW < stamp <= now + timedelta(minutes=1)
    )


def _person_evidence(event, camera_pairs, now):
    """Keep an authenticated person detection and its exact archive references."""
    pair = (event.station_sn, event.device_sn)
    if (
        pair not in camera_pairs
        or not event.authenticated
        or getattr(event.detection, "name", None) not in PERSON_KINDS
        or type(event.event_time_ms) is not int
    ):
        return {}
    try:
        when = datetime.fromtimestamp(event.event_time_ms / 1000, UTC)
    except (OverflowError, OSError, ValueError):
        return {}
    return _keep_tags(dict.fromkeys(_keys(*pair, event.record_id, event.video_path), when), now)


@dataclass(frozen=True)
class _SeenClip:
    id: str
    camera: str
    at: datetime
    station: object
    row: object
    trigger_offset: float


def _match(camera, camera_name, row, now, zone, tags):
    station = camera.station
    if (
        row.device_sn != camera.device_sn
        or row.station_sn not in (None, station.serial)
        or not row.video_path
    ):
        return None
    if row.size_bytes is not None and row.size_bytes > MAX_BYTES:
        return None
    keys = tuple(_keys(station.serial, camera.device_sn, row.record_id, row.video_path))
    for key in keys:
        stamp = tags.get(key)
        if stamp is None or not _in_window(stamp, now):
            continue
        # A verified detection resolves otherwise ambiguous fall-back times.
        start, end = row.times_near(stamp, zone)
        if start is None or end is None:
            continue
        start, end = start.astimezone(UTC), end.astimezone(UTC)
        if (0 < (end - start).total_seconds() <= MAX_DURATION
                and end <= now - RECORDING_SETTLE
                and start - timedelta(seconds=20) <= stamp <= end + timedelta(seconds=20)):
            return _SeenClip(keys[0], camera_name, stamp.astimezone(UTC), station, row,
                             (stamp - start).total_seconds())
    return None


def _activity_rows(clips):
    """Flag the newest clip in each short, same-camera burst without matching people."""
    newest_by_camera = {}
    for clip in clips:
        camera = clip.station.serial, clip.row.device_sn
        newest = newest_by_camera.get(camera)
        highlight = newest is None or newest - clip.at >= ACTIVITY_BURST
        if highlight:
            newest_by_camera[camera] = clip.at
        yield {"id": clip.id, "camera": clip.camera, "at": clip.at.isoformat(), "highlight": highlight}


@dataclass(frozen=True)
class _Request:
    id: str
    nonce: str

    @classmethod
    def fresh(cls, data, now):
        if not isinstance(data, dict) or type(data.get("schema")) is not int or data["schema"] != 1:
            return None
        clip_id, nonce = data.get("id"), data.get("nonce")
        if any(not isinstance(value, str) or TOKEN.fullmatch(value) is None for value in (clip_id, nonce)):
            return None
        stamp = _moment(data.get("requested_at"))
        if stamp is None or not now - REQUEST_AGE <= stamp <= now + timedelta(seconds=5):
            return None
        return cls(clip_id, nonce)

    def reply(self, status):
        return {"schema": 1, "id": self.id, "nonce": self.nonce, "status": status}

    def matches(self, data):
        return (
            isinstance(data, dict) and data.get("schema") == 1
            and self.id == data.get("id") and self.nonce == data.get("nonce")
        )


@dataclass(frozen=True)
class _ThumbnailRequest:
    id: str
    requested_at: datetime

    @classmethod
    def fresh(cls, data, now):
        request = cls.parse(data)
        if request and now - REQUEST_AGE <= request.requested_at <= now + timedelta(seconds=5):
            return request
        return None

    @classmethod
    def parse(cls, data):
        if (not isinstance(data, dict) or set(data) != {"schema", "id", "requested_at"}
                or type(data["schema"]) is not int or data["schema"] != 1
                or not isinstance(data["id"], str) or not TOKEN.fullmatch(data["id"])):
            return None
        stamp = _moment(data["requested_at"])
        return cls(data["id"], stamp) if stamp is not None else None


class _Exchange:
    """File protocol inside the resident pilot's private config bind."""

    def __init__(self, root):
        self.root = root

    def prepare(self):
        self.root.mkdir(mode=0o700, exist_ok=True)
        self._check()
        self.clear_media()
        self.clear_thumbnails()
        self.remove("index.json")

    def _check(self):
        metadata = self.root.lstat()
        if (
            not stat.S_ISDIR(metadata.st_mode)
            or metadata.st_uid != os.geteuid()
            or stat.S_IMODE(metadata.st_mode) != 0o700
        ):
            raise OSError("Camera highlights exchange requires a private local directory")

    def read(self, name, limit):
        self._check()
        try:
            source = os.open(self.root / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        with os.fdopen(source, "rb") as handle:
            meta = os.fstat(handle.fileno())
            if (
                not stat.S_ISREG(meta.st_mode)
                or meta.st_uid != os.geteuid()
                or meta.st_mode & 0o077
                or meta.st_nlink != 1
                or not 0 < meta.st_size <= limit
            ):
                return None
            raw = handle.read(limit + 1)
        if len(raw) <= limit:
            with suppress(ValueError, UnicodeError, RecursionError):
                return json.loads(raw)
        return None

    def write(self, name, data):
        self._check()
        with tempfile.NamedTemporaryFile(mode="w", dir=self.root, prefix=".highlights-json-",
                                         encoding="utf-8", delete=False) as handle:
            path = Path(handle.name)
            try:
                json.dump(data, handle, ensure_ascii=True, separators=(",", ":"))
                handle.flush()
                handle.close()
                os.replace(path, self.root / name)
            finally:
                path.unlink(missing_ok=True)

    def remove(self, name):
        self._check()
        (self.root / name).unlink(missing_ok=True)

    def clear_media(self, expired_only=False):
        self._check()
        cutoff = datetime.now(UTC).timestamp() - CLIP_TTL
        for path in self.root.iterdir():
            if CLIP.fullmatch(path.name) and (not expired_only or path.lstat().st_mtime <= cutoff):
                path.unlink(missing_ok=True)
                self.remove("playback.json")
            elif not expired_only and (
                path.name.startswith(".highlights-work-")
                or path.name.startswith(".highlights-json-")
            ) and not path.is_dir():
                path.unlink(missing_ok=True)
        if not expired_only:
            self.remove("playback.json")

    def request(self, name="request.json"):
        with suppress(OSError):
            return self.read(name, 2048)
        return None

    def clear_thumbnails(self):
        self._check()
        for path in self.root.iterdir():
            if THUMB.fullmatch(path.name) or (path.name.startswith(".highlights-thumb-") and not path.is_dir()):
                path.unlink(missing_ok=True)

    def publish_thumbnail(self, request, data):
        if not 0 < len(data) <= THUMB_LIMIT:
            return
        if request != _ThumbnailRequest.parse(self.request("thumbnail-request.json")):
            return
        with tempfile.NamedTemporaryFile(mode="wb", dir=self.root, prefix=".highlights-thumb-",
                                         delete=False) as handle:
            path = Path(handle.name)
            try:
                handle.write(data)
                handle.close()
                if request == _ThumbnailRequest.parse(self.request("thumbnail-request.json")):
                    os.replace(path, self.root / f"thumb-{request.id}.jpg")
            finally:
                path.unlink(missing_ok=True)

    def publish_media(self, target, request):
        if not request.matches(self.request()):
            raise ValueError("Camera clip request ended")
        stored = target.lstat()
        if not stat.S_ISREG(stored.st_mode) or not 0 < stored.st_size <= MAX_BYTES:
            raise ValueError("Camera clip output is invalid")
        os.chmod(target, 0o600)
        os.replace(target, self.root / f"clip-{request.nonce}.mp4")

    def respond(self, request, status):
        if request.matches(self.request()):
            self.write("playback.json", request.reply(status))
        else:
            self.remove(f"clip-{request.nonce}.mp4")


class _PreviewUnavailable(Exception):
    """The selected recording did not yield a usable preview."""


class _SampleReady(Exception):
    """Stop a thumbnail's archive transfer at its private prefix-size cap."""


async def _extract_frame(hass, source, output, position):
    from custom_components.eufy_home_security.snapshots import ffmpeg_command

    process = await asyncio.create_subprocess_exec(
        *ffmpeg_command(hass), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-protocol_whitelist", "file", "-f", "mpegts", "-threads", "2", "-i", str(source),
        "-map", "0:v:0", "-an", "-sn", "-dn", "-ss", f"{position:.2f}", "-frames:v", "1",
        "-vf", "scale=640:360:force_original_aspect_ratio=decrease", "-q:v", "3", "-f", "image2",
        "-update", "1", str(output),
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        if await process.wait() != 0:
            raise _PreviewUnavailable("The video frame could not be extracted")
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()


async def _stage_media(hass, exchange, request, selected):
    """Transfer one archive clip and copy its streams into a bounded MP4."""
    from custom_components.eufy_home_security.history import _async_remux
    from custom_components.eufy_home_security.snapshots import ffmpeg_command

    run_io = hass.async_add_executor_job
    await run_io(exchange._check)

    def open_source():
        return tempfile.NamedTemporaryFile(
            mode="w+b", suffix=".ts", prefix=".highlights-work-", dir=exchange.root, delete=False,
        )

    ts = await run_io(open_source)
    source = Path(ts.name)
    target = source.with_suffix(".mp4")
    transferred = 0

    async def write(chunk):
        nonlocal transferred
        transferred += len(chunk)
        if transferred > MAX_BYTES:
            raise ValueError("Camera clip exceeds its size limit")
        await run_io(ts.write, chunk)

    try:
        async with asyncio.timeout(PLAY_TIMEOUT):
            clip = await selected.station.async_download_recording(selected.row, write, wait=False)
            await run_io(ts.close)
            if not clip.complete or not clip.video_frames or not 0 < clip.duration_s <= MAX_DURATION:
                raise _PreviewUnavailable("Archive transfer did not produce a complete short clip")
            await _async_remux(ffmpeg_command(hass), source, target, codec=clip.codec)
            if not _in_window(selected.at, datetime.now(UTC)):
                raise ValueError("The requested clip is outside the highlight window")
            await run_io(exchange.publish_media, target, request)
    finally:
        await run_io(ts.close)
        await run_io(source.unlink, True)
        await run_io(target.unlink, True)


def _jpeg_thumbnail(data):
    from PIL import Image

    if not 0 < len(data) <= 8 * 1024 * 1024:
        raise ValueError("Unexpected eufy thumbnail size")
    with Image.open(BytesIO(data), formats=("JPEG",)) as image:
        if not 0 < image.width * image.height <= 4096 * 4096:
            raise ValueError("Unexpected eufy thumbnail dimensions")
        image.thumbnail(THUMB_SIZE, Image.Resampling.LANCZOS)
        with BytesIO() as output:
            image.convert("RGB").save(output, "JPEG", quality=80)
            result = output.getvalue()
    if not 0 < len(result) <= THUMB_LIMIT:
        raise ValueError("Camera thumbnail output exceeded its private bound")
    return result


async def _capture_thumbnail(hass, exchange, selected):
    """Fetch the exact event's still, or use video around its trigger time."""
    from eufy_home_security.events import is_station_still_path
    from eufy_home_security.exceptions import EufySecurityError

    run_io = hass.async_add_executor_job
    still_path = selected.row.thumb_path
    if is_station_still_path(still_path):
        with suppress(EufySecurityError, TimeoutError, OSError, ValueError):
            async with asyncio.timeout(6):
                still = await selected.station.async_fetch_still(still_path, timeout=5)
                if still.is_image:
                    return await run_io(_jpeg_thumbnail, still.data)

    await run_io(exchange._check)

    def open_sample():
        return tempfile.NamedTemporaryFile(mode="w+b", suffix=".ts", prefix=".highlights-thumb-",
                                           dir=exchange.root, delete=False)

    handle = await run_io(open_sample)
    source = Path(handle.name)
    target = source.with_suffix(".jpg")
    transferred = 0

    async def write(chunk):
        nonlocal transferred
        piece = chunk[:THUMB_PREFIX_LIMIT - transferred]
        transferred += len(piece)
        await run_io(handle.write, piece)
        if transferred == THUMB_PREFIX_LIMIT:
            raise _SampleReady()

    def read_frame():
        with target.open("rb") as image:
            return _jpeg_thumbnail(image.read(THUMB_LIMIT + 1))

    try:
        with suppress(EufySecurityError, TimeoutError, _SampleReady):
            async with asyncio.timeout(9):
                await selected.station.async_play_recording(selected.row, write, wait=False, realtime=False)
        await run_io(handle.close)
        if not transferred:
            raise _PreviewUnavailable("No video for the selected thumbnail")
        offset = min(5.0, max(0.5, selected.trigger_offset + 0.5))
        for position in (offset, 0.0):
            try:
                await run_io(target.unlink, True)
                async with asyncio.timeout(2):
                    await _extract_frame(hass, source, target, position)
                    return await run_io(read_frame)
            except (_PreviewUnavailable, OSError, ValueError, TimeoutError):
                continue
        raise _PreviewUnavailable("No representative frame for the selected thumbnail")
    finally:
        await run_io(handle.close)
        await run_io(source.unlink, True)
        await run_io(target.unlink, True)


class _Broker:
    def __init__(self, hass, exchange, zone):
        self.hass = hass
        self.exchange = exchange
        self.zone = zone
        self.tags = OrderedDict()
        self.dirty = False
        self.subscriptions = {}
        self.cameras = {}
        self.selected = {}
        self.sampled = None
        self.seen = OrderedDict()
        self.thumbnail_cache = OrderedDict()

    def _discover(self):
        from custom_components.eufy_home_security.station_recordings import RecordingError, _camera
        from eufy_home_security.events import SecurityEvent
        from homeassistant.helpers import entity_registry

        registry = entity_registry.async_get(self.hass)
        cameras, clients = {}, {}
        for entry in self.hass.config_entries.async_entries(EUFY_DOMAIN):
            for entity in entity_registry.async_entries_for_config_entry(registry, entry.entry_id):
                if entity.domain != "camera" or entity.disabled:
                    continue
                with suppress(RecordingError):
                    camera = _camera(self.hass, entity.entity_id)
                    if camera.station.is_standalone:
                        continue
                    pair = (camera.station.serial, camera.device_sn)
                    if pair in cameras or len(cameras) >= MAX_CAMERA:
                        continue
                    state = self.hass.states.get(entity.entity_id)
                    label = state.name if state else entity.name or entity.original_name or "Camera"
                    cameras[pair] = (camera, _name(label))
                    clients[entry.entry_id] = entry.runtime_data.eufy
        for entry_id, (client, unsubscribe) in tuple(self.subscriptions.items()):
            if clients.get(entry_id) is not client:
                unsubscribe()
                del self.subscriptions[entry_id]

        def receive(event):
            if isinstance(event, SecurityEvent):
                self._receive(event)

        self.cameras = cameras
        for entry_id, client in clients.items():
            if entry_id not in self.subscriptions:
                self.subscriptions[entry_id] = (client, client.subscribe(receive))

    def _receive(self, event):
        evidence = _person_evidence(event, self.cameras, datetime.now(UTC))
        for key, stamp in evidence.items():
            if key not in self.tags or stamp > self.tags[key]:
                self.tags[key] = stamp
                self.tags.move_to_end(key)
                self.dirty = True
        while len(self.tags) > MAX_TAGS:
            self.tags.popitem(last=False)

    async def _refresh(self, now):
        from custom_components.eufy_home_security.station_recordings import RecordingError

        day = now.astimezone(self.zone).date()
        verified, success = {}, False
        for camera, label in tuple(self.cameras.values()):
            cursor = None
            with suppress(RecordingError, TimeoutError):
                async with asyncio.timeout(14):
                    for _ in range(4):
                        page = await camera.recordings.async_page(
                            camera, days=ARCHIVE_DAYS, limit=60, before=cursor, day=day,
                        )
                        success = True
                        for row in page.rows:
                            result = _match(camera, label, row, now, self.zone, self.tags)
                            if result is not None and (result.id not in verified or verified[result.id].at < result.at):
                                verified[result.id] = result
                        if not page.more or not page.next or page.next == cursor:
                            break
                        cursor = page.next
        now = datetime.now(UTC)
        if not success:
            return False
        clips = sorted((clip for clip in verified.values() if _in_window(clip.at, now)),
                       key=lambda clip: (clip.at, clip.id), reverse=True)[:MAX_EVENTS]
        payload = {
            "schema": 3, "sampled_at": now.isoformat(), "events": list(_activity_rows(clips)),
        }
        await self.hass.async_add_executor_job(self.exchange.write, "index.json", payload)
        self.sampled = now
        self.selected = {clip.id: clip for clip in clips}
        return True

    def _selected_clip(self, event_id, now):
        selected = self.selected.get(event_id)
        if (
            selected and self.sampled and timedelta(0) <= now - self.sampled < INDEX_AGE
            and _in_window(selected.at, now)
        ):
            return selected
        return None

    async def _play(self, request, now):
        run_io = self.hass.async_add_executor_job
        status = "unavailable"
        await run_io(self.exchange.clear_media)
        if selected := self._selected_clip(request.id, now):
            # Only a current request from the display starts this transfer.
            try:
                await _stage_media(self.hass, self.exchange, request, selected)
                status = "ready"
            except Exception as error:
                LOG.warning("Camera highlight playback unavailable (%s)", type(error).__name__)
        try:
            await run_io(self.exchange.respond, request, status)
        finally:
            if selected is not None and status != "ready":
                await run_io(self.exchange.remove, f"clip-{request.nonce}.mp4")

    async def _thumbnail(self, request, now):
        selected = self._selected_clip(request.id, now)
        if selected is None:
            return
        key = (selected.id, selected.at)
        try:
            picture = self.thumbnail_cache.get(key)
            if picture is None:
                async with asyncio.timeout(20):
                    picture = await _capture_thumbnail(self.hass, self.exchange, selected)
                self.thumbnail_cache[key] = picture
            self.thumbnail_cache.move_to_end(key)
            while len(self.thumbnail_cache) > THUMB_CACHE_SIZE:
                self.thumbnail_cache.popitem(last=False)
            if _in_window(selected.at, datetime.now(UTC)):
                await self.hass.async_add_executor_job(self.exchange.publish_thumbnail, request, picture)
        except Exception as error:
            LOG.debug("Camera highlight thumbnail unavailable (%s)", type(error).__name__)

    async def _save_tags(self, now):
        kept = _keep_tags(self.tags, now)
        if not self.dirty and self.tags == kept:
            return
        self.tags = kept
        payload = {key: stamp.isoformat() for key, stamp in kept.items()}
        self.dirty = False
        try:
            await self.hass.async_add_executor_job(self.exchange.write, "person-tags.json", payload)
        except OSError:
            self.dirty = True
            raise

    async def run(self):
        run_io = self.hass.async_add_executor_job
        refresh = player = playback_request = None
        thumbnail = thumbnail_request = None
        try:
            await run_io(self.exchange.prepare)
            stored = await run_io(self.exchange.read, "person-tags.json", 262144)
            if isinstance(stored, dict):
                tags = OrderedDict(
                    (key, stamp) for key, raw in tuple(stored.items())[-MAX_TAGS:]
                    if TOKEN.fullmatch(key) and (stamp := _moment(raw)) is not None
                )
                self.tags = _keep_tags(tags, datetime.now(UTC))
                self.dirty = len(tags) != len(self.tags)
            loop = asyncio.get_running_loop()
            next_scan = next_discovery = 0.0
            while True:
                now = datetime.now(UTC)
                tick = loop.time()
                if tick >= next_discovery:
                    previous = self.cameras.keys()
                    self._discover()
                    if self.cameras.keys() != previous:
                        next_scan = 0.0
                    next_discovery = tick + 15
                for key in tuple(self.thumbnail_cache):
                    if not _in_window(key[1], now):
                        del self.thumbnail_cache[key]
                if refresh is not None and refresh.done():
                    next_scan = tick + (ARCHIVE_REFRESH if refresh.result() else 30)
                    refresh = None
                if refresh is None and tick >= next_scan and self.cameras:
                    refresh = asyncio.create_task(self._refresh(now))
                raw = await run_io(self.exchange.request)
                if playback_request is not None and not playback_request.matches(raw):
                    if player is not None:
                        player.cancel()
                        await asyncio.gather(player, return_exceptions=True)
                        player = None
                    await run_io(self.exchange.clear_media)
                    playback_request = None
                if player is not None and player.done():
                    player.result()
                    player = None
                if player is None:
                    await run_io(self.exchange.clear_media, True)
                    request = _Request.fresh(raw, now)
                    if request and request.nonce not in self.seen:
                        self.seen[request.nonce] = None
                        if len(self.seen) > 128:
                            self.seen.popitem(last=False)
                        if thumbnail is not None:
                            thumbnail.cancel()
                            await asyncio.gather(thumbnail, return_exceptions=True)
                            thumbnail = None
                        player = asyncio.create_task(self._play(request, now))
                        playback_request = request
                raw_thumbnail = await run_io(self.exchange.request, "thumbnail-request.json")
                selection = _ThumbnailRequest.parse(raw_thumbnail) if playback_request is None else None
                if thumbnail_request != selection:
                    if thumbnail is not None:
                        thumbnail.cancel()
                        await asyncio.gather(thumbnail, return_exceptions=True)
                        thumbnail = None
                    await run_io(self.exchange.clear_thumbnails)
                    thumbnail_request = selection
                    if selection and _ThumbnailRequest.fresh(raw_thumbnail, now):
                        thumbnail = asyncio.create_task(self._thumbnail(selection, now))
                await self._save_tags(now)
                await asyncio.sleep(1)
        finally:
            for _, unsubscribe in self.subscriptions.values():
                unsubscribe()
            for task in (refresh, player, thumbnail):
                if task is not None:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
            with suppress(OSError):
                await self._save_tags(datetime.now(UTC))
                await run_io(self.exchange.clear_media)
                await run_io(self.exchange.clear_thumbnails)
                await run_io(self.exchange.remove, "index.json")


async def async_setup(hass, config):
    """Start inside the opt-in camera pilot with no listening network endpoint."""
    zone = ZoneInfo(hass.config.time_zone)
    exchange = _Exchange(Path(hass.config.path("flightwall-highlights")))

    async def run():
        broker = _Broker(hass, exchange, zone)
        while True:
            try:
                await broker.run()
            except Exception as error:
                LOG.warning("Flight Wall camera highlights is unavailable (%s)", type(error).__name__)
                broker = _Broker(hass, exchange, zone)
                await asyncio.sleep(30)

    hass.async_create_background_task(run(), "Flight Wall private camera highlights")
    return True
