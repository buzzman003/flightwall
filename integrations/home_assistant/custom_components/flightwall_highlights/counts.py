"""Prepare count-only samples for Flight Wall without a model key in Home Assistant."""

import asyncio
from base64 import b64encode
from contextlib import suppress
from datetime import datetime, timedelta, timezone
import re


POLICY = "count-policy.json"
REQUEST = "count-request.json"
RESULTS = "count-results.json"
MAX_FRAME_BYTES = 96 * 1024
WINDOW = timedelta(hours=48)
REQUEST_LIFETIME = timedelta(seconds=70)
_EVENT_ID = re.compile(r"[0-9a-f]{32}")


def _at(value):
    if not isinstance(value, str) or len(value) > 40:
        return None
    with suppress(ValueError, OverflowError):
        date = datetime.fromisoformat(value)
        if date.utcoffset() == timedelta():
            return date.astimezone(timezone.utc)
    return None


def _policy(value, now):
    if (isinstance(value, dict) and set(value) == {"schema", "checked_at", "accepting"}
            and type(value["schema"]) is int and value["schema"] == 1 and type(value["accepting"]) is bool
            and (checked := _at(value["checked_at"])) is not None
            and -timedelta(seconds=5) <= now - checked < timedelta(seconds=75)):
        return True, value["accepting"]
    return False, False


def _counts(value, now):
    if (not isinstance(value, dict) or set(value) != {"schema", "counts"}
            or type(value["schema"]) is not int or value["schema"] != 1
            or not isinstance(value["counts"], dict) or len(value["counts"]) > 2048):
        return {}
    result = {}
    for event_id, item in value["counts"].items():
        if (not _EVENT_ID.fullmatch(event_id) or not isinstance(item, dict) or set(item) != {"at", "people"}
                or (at := _at(item["at"])) is None):
            return {}
        people = item["people"]
        if people is not None and (type(people) is not int or not 1 <= people <= 3):
            return {}
        if now - WINDOW < at <= now:
            result[event_id, at] = people
    return result


async def _sample_frame(command, path, position):
    """Extract only bounded image pixels; skip typical timestamp/logo margins."""
    process = await asyncio.create_subprocess_exec(
        *command, "-hide_banner", "-loglevel", "error", "-nostdin", "-protocol_whitelist", "file",
        "-ss", f"{position:.2f}", "-threads", "1", "-i", str(path), "-map", "0:v:0", "-an", "-sn", "-dn",
        "-vf", "crop=iw:trunc(ih*0.84/2)*2:0:trunc(ih*0.08/2)*2,scale=512:288:force_original_aspect_ratio=decrease",
        "-map_metadata", "-1", "-threads", "1", "-frames:v", "1", "-c:v", "mjpeg", "-q:v", "6", "-f", "image2pipe", "pipe:1",
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(3):
            # A successful readexactly would mean the payload exceeded the bound.
            try:
                await process.stdout.readexactly(MAX_FRAME_BYTES + 1)
            except asyncio.IncompleteReadError as eof:
                if await process.wait() == 0 and eof.partial.startswith(b"\xff\xd8"):
                    return b64encode(eof.partial).decode("ascii")
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()
    return None


class GroupCounts:
    def __init__(self, hass, exchange):
        self.hass = hass
        self.exchange = exchange
        self.enabled = self.accepting = False
        self.results = {}
        self.pending = None
        self.failed = {}

    def _read(self, filename, size):
        with suppress(OSError, ValueError, RecursionError):
            return self.exchange.read(filename, size)
        return None

    def _snapshot(self, now):
        enabled, accepting = _policy(self._read(POLICY, 1024), now)
        results = _counts(self._read(RESULTS, 512 * 1024), now) if enabled else {}
        return enabled, accepting, results

    async def sync(self, now):
        self.enabled, self.accepting, self.results = await self.hass.async_add_executor_job(self._snapshot, now)
        if self.pending is not None:
            key, requested = self.pending
            if not self.enabled or key in self.results or now - requested >= REQUEST_LIFETIME:
                await self.close()
        self.failed = {key: retry for key, retry in self.failed.items() if now < retry}

    def needed(self, selected, now):
        key = selected.id, selected.at
        return (self.accepting and self.pending is None and now - WINDOW < selected.at <= now
                and key not in self.results and key not in self.failed)

    async def sample(self, selected, media):
        from custom_components.eufy_home_security.snapshots import ffmpeg_command

        initial = datetime.now(timezone.utc)
        if not self.needed(selected, initial):
            return
        key = selected.id, selected.at
        # Sample two instants near the trigger. Counts describe the largest group visible together.
        position = min(6.0, max(0.5, selected.trigger_offset + 0.5))
        frames = []
        command = ffmpeg_command(self.hass)
        positions = (position, position + 2) if position == 0.5 else (position, position + 2, 0.5)
        for point in positions:
            with suppress(OSError, ValueError, TimeoutError):
                if frame := await _sample_frame(command, media, point):
                    frames.append(frame)
            if len(frames) == 2:
                break
        now = datetime.now(timezone.utc)
        if not frames:
            self.failed[key] = now + timedelta(minutes=5)
            return
        run_io = self.hass.async_add_executor_job
        _, accepting, results = await run_io(self._snapshot, now)
        if accepting and key not in results and self.needed(selected, now):
            data = {"schema": 1, "id": selected.id, "at": selected.at.isoformat(),
                    "requested_at": now.isoformat(), "frames": frames}
            self.pending = key, now
            try:
                await run_io(self.exchange.write, REQUEST, data)
            except OSError:
                await self.close()

    async def close(self):
        self.pending = None
        with suppress(OSError):
            await self.hass.async_add_executor_job(self.exchange.remove, REQUEST)
