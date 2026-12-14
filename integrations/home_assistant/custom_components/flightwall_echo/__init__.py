"""Private Echo snapshots and opt-in, add-only recipe shopping requests."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from contextlib import suppress
from datetime import datetime, timedelta, timezone
import hmac
import json
import logging
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
from threading import Lock
import unicodedata


_LOGGER = logging.getLogger(__name__)
_DOMAIN = "flightwall_echo"
_EXCHANGE = Path("/flightwall-exchange")
_SNAPSHOT = "echo-timers.json"
_CHECK_INTERVAL = 1
_REFRESH_INTERVAL = 30
_QUERY_TIMEOUT = 15
_MAX_ROWS = 10
_MAX_DURATION = timedelta(days=7)
_UTC = timezone.utc
_TIMER_TYPE = "Timer"
_RECIPE_FILE = re.compile(r"recipe-add-([0-9a-f]{32})\.json")
_RECIPE_AGE = timedelta(minutes=2)


def _timer_label(value):
    if not isinstance(value, str):
        return "Alexa timer"
    clean = "".join(
        character if not unicodedata.category(character).startswith("C") else " "
        for character in value
    )
    return " ".join(clean.split())[:64].strip() or "Alexa timer"


def _project(devices, schedules, sampled_at, salt):
    """Keep only known online devices' active timer label and aware deadline."""
    timers = []
    for serial, types in schedules.items():
        device = devices.get(serial)
        if (
            not isinstance(serial, str)
            or not isinstance(types, Mapping)
            or getattr(device, "online", False) is not True
            or getattr(device, "notifications_supported", False) is not True
        ):
            continue
        timer = types.get(_TIMER_TYPE)
        if getattr(timer, "status", None) != "ON":
            continue
        ends = getattr(timer, "next_occurrence", None)
        if not isinstance(ends, datetime) or ends.utcoffset() is None:
            continue
        ends = ends.astimezone(_UTC)
        if not sampled_at < ends <= sampled_at + _MAX_DURATION:
            continue
        label = _timer_label(getattr(timer, "label", None))
        deadline = ends.isoformat()
        identity = json.dumps([serial, label, deadline], ensure_ascii=True).encode()
        timer_id = "echo-" + hmac.digest(salt, identity, "sha256").hex()[:32]
        timers.append({"id": timer_id, "label": label, "ends_at": deadline})
    timers.sort(key=lambda row: (datetime.fromisoformat(row["ends_at"]), row["id"]))
    return {"schema": 1, "sampled_at": sampled_at.isoformat(), "timers": timers[:_MAX_ROWS]}


def _project_alerts(devices, schedules, sampled_at):
    """Export upcoming occurrences only. Matching broadcasts share a TV alert."""
    occurrences = set()
    for serial, types in schedules.items():
        device = devices.get(serial)
        if (not isinstance(types, Mapping) or getattr(device, "online", False) is not True
                or getattr(device, "notifications_supported", False) is not True):
            continue
        for kind in ("Alarm", "Reminder"):
            item = types.get(kind)
            deadline = getattr(item, "next_occurrence", None)
            if (getattr(item, "status", None) != "ON" or not isinstance(deadline, datetime)
                    or deadline.utcoffset() is None or not sampled_at < deadline <= sampled_at + _MAX_DURATION):
                continue
            label = getattr(item, "label", None)
            label = label if isinstance(label, str) else ""
            label = "".join(c if not unicodedata.category(c).startswith("C") else " " for c in label)
            label = " ".join(label.split())[:140].strip()
            occurrences.add((deadline.astimezone(_UTC).isoformat(), kind, label or kind))
    return {"schema": 1, "sampled_at": sampled_at.isoformat(),
            "alerts": [{"due_at": due, "kind": kind, "label": label}
                       for due, kind, label in sorted(occurrences)[:32]]}


def _private_directory(parent):
    mode = parent.lstat()
    if not stat.S_ISDIR(mode.st_mode) or mode.st_uid != os.geteuid() or mode.st_mode & 0o077:
        raise OSError("Echo timer exchange requires a private local mount")


class _Snapshot:
    """Serialize private writes and clear the file on connection loss or shutdown."""

    def __init__(self, path):
        self.path = path
        self.lock = Lock()
        self.closed = False

    def publish(self, payload):
        with self.lock:
            if self.closed:
                return
            _private_directory(self.path.parent)
            with tempfile.NamedTemporaryFile(
                dir=self.path.parent, prefix=".echo-timers-", mode="w", encoding="utf-8", delete=False
            ) as temporary:
                replacement = Path(temporary.name)
                try:
                    json.dump(payload, temporary, ensure_ascii=True, separators=(",", ":"))
                    temporary.flush()
                    os.fsync(temporary.fileno())
                    temporary.close()
                    os.replace(replacement, self.path)
                finally:
                    replacement.unlink(missing_ok=True)

    def clear(self, close=False):
        with self.lock:
            self.closed |= close
            _private_directory(self.path.parent)
            self.path.unlink(missing_ok=True)


def _alerts_enabled():
    try:
        marker = (_EXCHANGE / "alerts-enabled").lstat()
        return (stat.S_ISREG(marker.st_mode) and marker.st_uid == os.geteuid()
                and stat.S_IMODE(marker.st_mode) == 0o600)
    except OSError:
        return False


def _recipe_enabled():
    from .shopping import _enabled

    try:
        _private_directory(_EXCHANGE)
        marker = (_EXCHANGE / "recipe-add-enabled").lstat()
        return (stat.S_ISREG(marker.st_mode) and marker.st_uid == os.geteuid()
                and stat.S_IMODE(marker.st_mode) == 0o600 and marker.st_size == 0
                and _enabled(_EXCHANGE))
    except OSError:
        return False


def _recipe_queue():
    """Flight Wall owns cleanup of requests, claims and results."""
    if not _recipe_enabled():
        return None
    pending = []
    for path in _EXCHANGE.iterdir():
        match = _RECIPE_FILE.fullmatch(path.name)
        if not match:
            continue
        ident = match[1]
        if ((_EXCHANGE / f"recipe-claim-{ident}").exists()
                or (_EXCHANGE / f"recipe-result-{ident}.json").exists()):
            continue
        with suppress(FileNotFoundError):
            pending.append((path.lstat().st_mtime_ns, ident))
    return [ident for _, ident in sorted(pending)[:32]]


def _unique_recipe_keys(pairs):
    if len(pairs) != len(dict(pairs)):
        raise ValueError("Duplicate field")
    return dict(pairs)


def _recipe_request(ident):
    """Read only a private, bounded request. Never accept list/account selectors."""
    if not re.fullmatch("[0-9a-f]{32}", ident) or not _recipe_enabled():
        raise ValueError("Recipe additions disabled")
    path = _EXCHANGE / f"recipe-add-{ident}.json"
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                or not 0 < info.st_size <= 4096):
            raise ValueError("Invalid recipe file")
        raw = stream.read(4097)
        if len(raw) != info.st_size or os.fstat(descriptor).st_mtime_ns != info.st_mtime_ns:
            raise ValueError("Recipe request changed")
    return _decode_recipe(ident, raw)


def _decode_recipe(ident, raw):
    row = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_recipe_keys)
    if (not isinstance(row, dict) or set(row) != {"schema", "id", "item", "requested_at"}
            or type(row["schema"]) is not int or row["schema"] != 1 or row["id"] != ident):
        raise ValueError("Invalid recipe request")
    item = row["item"]
    if not isinstance(row["requested_at"], str):
        raise ValueError("Invalid recipe time")
    stamp = datetime.fromisoformat(row["requested_at"])
    if (not isinstance(item, str) or not 1 <= len(item) <= 180 or item != " ".join(item.split())
            or any(unicodedata.category(c).startswith("C") for c in item)
            or stamp.utcoffset() != timedelta(0)
            or not -timedelta(seconds=5) <= datetime.now(_UTC) - stamp < _RECIPE_AGE):
        raise ValueError("Invalid or expired ingredient")
    return item, stamp


def _sync_exchange():
    directory = os.open(_EXCHANGE, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _claim_recipe(ident, request):
    """A crash or lost response after this point must never replay an addition."""
    if (_recipe_request(ident) != request
            or (_EXCHANGE / f"recipe-result-{ident}.json").exists()):
        return False
    path = _EXCHANGE / f"recipe-claim-{ident}"
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return False
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    _sync_exchange()
    return True


def _recipe_result(ident, status):
    result = _Snapshot(_EXCHANGE / f"recipe-result-{ident}.json")
    result.publish({"schema": 1, "id": ident, "status": status})
    _sync_exchange()


def _shop_target(hass):
    entries = hass.config_entries.async_loaded_entries("alexa_devices")
    if len(entries) != 1:
        return None
    coordinator = entries[0].runtime_data
    if coordinator is None or not coordinator.last_update_success:
        return None
    api = coordinator.api
    lists = [entry.id for entry in api.todo_lists if entry.list_type == "SHOP"]
    if (len(lists) != 1 or not isinstance(lists[0], str) or not lists[0]
            or not callable(getattr(api, "add_todo_list_item", None))):
        return None
    return api, lists[0]


def _same_shop(hass, api, list_id):
    current = _shop_target(hass)
    return current is not None and current[0] is api and current[1] == list_id


def _normalized_item(name):
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


async def _add_ingredient(hass, ident, api, list_id):
    from .shopping import _MAX_ITEMS, _read_items

    status = "unavailable"
    try:
        request = await hass.async_add_executor_job(_recipe_request, ident)
        item, _ = request
        key = _normalized_item(item)
        async with asyncio.timeout(40):
            names, complete = await _read_items(api, list_id)
        if not complete or not _same_shop(hass, api, list_id):
            return status
        if key in map(_normalized_item, names):
            return "existing"
        if len(names) >= _MAX_ITEMS:
            return status
        if not await hass.async_add_executor_job(_claim_recipe, ident, request):
            return None  # Another worker owns this result.
        if not _same_shop(hass, api, list_id):
            return status
        status = "unconfirmed"
        # A timeout can mean that Amazon accepted the item but lost the reply.
        # Verify via a fresh read, never by resending the write.
        with suppress(Exception):
            async with asyncio.timeout(_QUERY_TIMEOUT):
                await api.add_todo_list_item(list_id, item)
        async with asyncio.timeout(40):
            for delay in (0, 2, 5):
                await asyncio.sleep(delay)
                if not _same_shop(hass, api, list_id):
                    break
                names, complete = await _read_items(api, list_id)
                if complete and key in map(_normalized_item, names) and _same_shop(hass, api, list_id):
                    return "added"
    except Exception:
        # Provider exceptions and malformed requests can contain private data.
        pass
    return status


async def _recipe_worker(hass):
    """Serialize additions separately from the read-only timer and list mirrors."""
    ready = _Snapshot(_EXCHANGE / "recipe-ready.json")
    next_heartbeat = 0.0
    loop = asyncio.get_running_loop()
    try:
        await hass.async_add_executor_job(ready.clear)
        while True:
            try:
                queue = await hass.async_add_executor_job(_recipe_queue)
                target = _shop_target(hass) if queue is not None else None
                if target is None:
                    if next_heartbeat:
                        await hass.async_add_executor_job(ready.clear)
                        next_heartbeat = 0.0
                else:
                    if loop.time() >= next_heartbeat:
                        await hass.async_add_executor_job(ready.publish, {
                            "schema": 1, "sampled_at": datetime.now(_UTC).isoformat()})
                        next_heartbeat = loop.time() + _REFRESH_INTERVAL
                    if queue:
                        status = await _add_ingredient(hass, queue[0], *target)
                        if status is not None:
                            await hass.async_add_executor_job(_recipe_result, queue[0], status)
            except Exception:
                # Snapshot age independently disables requests if this mount fails.
                pass
            await asyncio.sleep(_CHECK_INTERVAL)
    finally:
        with suppress(OSError):
            await hass.async_add_executor_job(ready.clear, True)


async def _write_alert_sample(hass, sink, devices, schedules, sampled_at):
    # Keep coordinator reads on its event loop and file I/O on the executor.
    try:
        if await hass.async_add_executor_job(_alerts_enabled):
            payload = _project_alerts(devices, schedules, sampled_at)
            await hass.async_add_executor_job(sink.publish, payload)
        else:
            await hass.async_add_executor_job(sink.clear)
    except (OSError, ValueError):
        pass  # Flight Wall ignores stale alert schedules independently.


async def _try_sync(coordinator):
    try:
        async with asyncio.timeout(_QUERY_TIMEOUT):
            await coordinator.sync_notifications()
    except Exception:
        # Provider errors can contain account traces. A failed sync never
        # triggers a new file timestamp and the display's freshness limit applies.
        return


async def _mirror(hass, snapshot, alerts=None):
    loop = asyncio.get_running_loop()
    salt = secrets.token_bytes(32)
    coordinator = None
    observed = None
    refresh = None
    refresh_at = 0.0
    published = False

    async def clear(close=False):
        await hass.async_add_executor_job(snapshot.clear, close)
        if alerts is not None:
            with suppress(OSError):
                await hass.async_add_executor_job(alerts.clear, close)

    try:
        await clear()
        while True:
            entries = hass.config_entries.async_loaded_entries("alexa_devices")
            current = entries[0].runtime_data if len(entries) == 1 else None
            if current is not coordinator:
                if refresh is not None:
                    refresh.cancel()
                    with suppress(asyncio.CancelledError):
                        await refresh
                    refresh = None
                if published:
                    await clear()
                    published = False
                coordinator = current
                observed = getattr(current, "notifications", None)
                refresh_at = 0.0

            if coordinator is not None:
                schedules = coordinator.notifications
                if not coordinator.last_update_success:
                    observed = schedules
                    if published:
                        await clear()
                        published = False
                else:
                    if isinstance(schedules, dict) and schedules is not observed:
                        observed = schedules
                        refresh_at = loop.time() + _REFRESH_INTERVAL
                        sampled_at = datetime.now(_UTC)
                        payload = _project(coordinator.data, schedules, sampled_at, salt)
                        await hass.async_add_executor_job(snapshot.publish, payload)
                        if alerts is not None:
                            await _write_alert_sample(hass, alerts, coordinator.data, schedules, sampled_at)
                        published = True
                    if loop.time() >= refresh_at and (refresh is None or refresh.done()):
                        refresh_at = loop.time() + _REFRESH_INTERVAL
                        refresh = asyncio.create_task(_try_sync(coordinator))
            await asyncio.sleep(_CHECK_INTERVAL)
    except (AttributeError, OSError, TypeError, ValueError):
        _LOGGER.warning("Flight Wall Echo timers are unavailable. Check the private mount and integration version.")
    finally:
        if refresh is not None:
            refresh.cancel()
            with suppress(asyncio.CancelledError):
                await refresh
        with suppress(OSError):
            await clear(True)


async def async_setup(hass, config):
    """Enable one local file export when explicitly added to configuration.yaml."""
    from homeassistant.core import callback
    from homeassistant.helpers.start import async_at_started

    if _DOMAIN not in config or config[_DOMAIN] not in (None, {}):
        return False

    @callback
    def start(_hass):
        from .shopping import mirror_shopping

        alerts = _Snapshot(_EXCHANGE / "echo-alerts.json")
        hass.async_create_background_task(
            _mirror(hass, _Snapshot(_EXCHANGE / _SNAPSHOT), alerts),
            "Flight Wall Echo timer bridge",
        )
        hass.async_create_background_task(
            mirror_shopping(hass, _Snapshot(_EXCHANGE / "echo-shopping.json")),
            "Flight Wall Alexa shopping list",
        )
        hass.async_create_background_task(
            _recipe_worker(hass), "Flight Wall recipe ingredients",
        )

    async_at_started(hass, start)
    return True
