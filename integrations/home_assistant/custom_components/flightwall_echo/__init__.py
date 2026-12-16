"""Private Echo snapshots with separate opt-ins for recipe adds and checkoffs."""

from __future__ import annotations

import asyncio
from collections import Counter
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
_COMPLETE_FILE = re.compile(r"shopping-complete-([0-9a-f]{32})\.json")
_COMPLETE_METHOD = "set_todo_list_item_checked_status"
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


def _write_enabled(marker_name):
    from .shopping import _enabled

    try:
        _private_directory(_EXCHANGE)
        marker = (_EXCHANGE / marker_name).lstat()
        return (stat.S_ISREG(marker.st_mode) and marker.st_uid == os.geteuid()
                and stat.S_IMODE(marker.st_mode) == 0o600 and marker.st_size == 0
                and marker.st_nlink == 1 and _enabled(_EXCHANGE))
    except OSError:
        return False


def _recipe_enabled():
    return _write_enabled("recipe-add-enabled")


def _completion_enabled():
    return _write_enabled("shopping-complete-enabled")


def _queue(pattern, prefix, enabled):
    """Flight Wall owns cleanup of requests, claims and results."""
    if not enabled():
        return None
    pending = []
    for path in _EXCHANGE.iterdir():
        match = pattern.fullmatch(path.name)
        if not match:
            continue
        ident = match[1]
        if ((_EXCHANGE / f"{prefix}-claim-{ident}").exists()
                or (_EXCHANGE / f"{prefix}-result-{ident}.json").exists()):
            continue
        with suppress(FileNotFoundError):
            pending.append((path.lstat().st_mtime_ns, ident))
    return [ident for _, ident in sorted(pending)[:32]]


def _recipe_queue():
    return _queue(_RECIPE_FILE, "recipe", _recipe_enabled)


def _completion_queue():
    return _queue(_COMPLETE_FILE, "shopping", _completion_enabled)


def _unique_recipe_keys(pairs):
    if len(pairs) != len(dict(pairs)):
        raise ValueError("Duplicate field")
    return dict(pairs)


def _read_request(ident, action, enabled):
    """Read only a private, bounded request. Never accept list/account selectors."""
    if not re.fullmatch("[0-9a-f]{32}", ident) or not enabled():
        raise ValueError("Shopping writes disabled")
    path = _EXCHANGE / f"{action}-{ident}.json"
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                or not 0 < info.st_size <= 4096):
            raise ValueError("Invalid shopping request file")
        raw = stream.read(4097)
        if len(raw) != info.st_size or os.fstat(descriptor).st_mtime_ns != info.st_mtime_ns:
            raise ValueError("Shopping request changed")
    return raw


def _recipe_request(ident):
    return _decode_recipe(ident, _read_request(ident, "recipe-add", _recipe_enabled))


def _completion_request(ident):
    return _decode_completion(ident, _read_request(ident, "shopping-complete", _completion_enabled))


def _decode_request(ident, raw, field):
    row = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_recipe_keys)
    if (not isinstance(row, dict) or set(row) != {"schema", "id", field, "requested_at"}
            or type(row["schema"]) is not int or row["schema"] != 1 or row["id"] != ident):
        raise ValueError("Invalid shopping request")
    if not isinstance(row["requested_at"], str):
        raise ValueError("Invalid shopping time")
    stamp = datetime.fromisoformat(row["requested_at"])
    if (stamp.utcoffset() != timedelta(0)
            or not -timedelta(seconds=5) <= datetime.now(_UTC) - stamp < _RECIPE_AGE):
        raise ValueError("Expired shopping request")
    return row[field], stamp


def _decode_completion(ident, raw):
    token, stamp = _decode_request(ident, raw, "token")
    if not isinstance(token, str) or not re.fullmatch("[0-9a-f]{64}", token):
        raise ValueError("Invalid shopping selection")
    return token, stamp


def _decode_recipe(ident, raw):
    item, stamp = _decode_request(ident, raw, "item")
    if (not isinstance(item, str) or not 1 <= len(item) <= 180 or item != " ".join(item.split())
            or any(unicodedata.category(c).startswith("C") for c in item)):
        raise ValueError("Invalid ingredient")
    return item, stamp


def _sync_exchange():
    directory = os.open(_EXCHANGE, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _claim(ident, request, prefix, read):
    """A crash or lost response after this point must never replay a write."""
    if (read(ident) != request or (_EXCHANGE / f"{prefix}-result-{ident}.json").exists()):
        return False
    path = _EXCHANGE / f"{prefix}-claim-{ident}"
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


def _claim_recipe(ident, request):
    return _claim(ident, request, "recipe", _recipe_request)


def _claim_completion(ident, request):
    return _claim(ident, request, "shopping", _completion_request)


def _result(ident, status, prefix):
    result = _Snapshot(_EXCHANGE / f"{prefix}-result-{ident}.json")
    result.publish({"schema": 1, "id": ident, "status": status})
    _sync_exchange()


def _recipe_result(ident, status):
    _result(ident, status, "recipe")


def _shop_target(hass, method="add_todo_list_item"):
    entries = hass.config_entries.async_loaded_entries("alexa_devices")
    if len(entries) != 1:
        return None
    coordinator = entries[0].runtime_data
    if coordinator is None or not coordinator.last_update_success:
        return None
    api = coordinator.api
    lists = [entry.id for entry in api.todo_lists if entry.list_type == "SHOP"]
    if (len(lists) != 1 or not isinstance(lists[0], str) or not lists[0]
            or not callable(getattr(api, method, None))):
        return None
    return api, lists[0]


def _same_shop(hass, api, list_id, method="add_todo_list_item"):
    current = _shop_target(hass, method)
    return current is not None and current[0] is api and current[1] == list_id


def _normalized_item(name):
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def _item_tokens(salt, list_id, names, rows):
    """Opaque selections tied to an exact active row, including its version."""
    if len(names) != len(rows):
        raise ValueError("Mismatched selection count")
    counts = Counter(map(_normalized_item, names))
    tokens = []
    for name, (item_id, version, raw) in zip(names, rows):
        if (counts[_normalized_item(name)] != 1 or raw != name or version is None
                or len(item_id) > 1024 or not item_id.isprintable()):
            tokens.append(None)
            continue
        identity = json.dumps([list_id, item_id, version, raw], ensure_ascii=True).encode()
        tokens.append(hmac.digest(salt, identity, "sha256").hex())
    return tokens


class _Completions:
    """One native list and one in-memory key per healthy connection."""

    def __init__(self, hass, writes):
        self.hass = hass
        self.job = hass.async_add_executor_job
        self.writes = writes
        self.ready = _Snapshot(_EXCHANGE / "shopping-ready.json")
        self.purchases = _Snapshot(_EXCHANGE / "shopping-purchases.json")
        self.active = {}
        self.confirmed = set()
        self.recent = {}
        self.api = self.list_id = self.salt = self.sample = None
        self.tokens = set()

    async def clear(self, close=False):
        self.api = self.list_id = self.salt = self.sample = None
        self.tokens.clear()
        self.active.clear()
        self.confirmed.clear()
        await self._clear_files(close)

    async def _clear_files(self, close=False):
        self.recent.clear()
        with suppress(OSError):
            await self.job(self.ready.clear, close)
        with suppress(OSError):
            await self.job(self.purchases.clear, close)

    def _current(self, api, list_id):
        return (self.api is api and self.list_id == list_id
                and _same_shop(self.hass, api, list_id, _COMPLETE_METHOD))

    def watch(self):
        return dict.fromkeys(self.active) if self._fresh() else {}

    def _purchases(self, watched, rows, names):
        # Only bridge short races between consecutive taps and the consumer's
        # next poll. Never seed from checked history or carry across outages.
        if not self._fresh():
            self.recent.clear()
            return []
        now = datetime.now(_UTC)
        open_names = set(map(_normalized_item, names))
        self.recent = {key: (stamp, event) for key, (stamp, event) in self.recent.items()
                       if key not in open_names and timedelta(0) <= now - stamp < timedelta(seconds=120)}
        remaining = {item_id for item_id, _, _ in rows}
        # An entire list disappearing together may be a bulk clear. Only
        # explicit one-at-a-time Companion confirmations can override that.
        bulk = len(self.active) > 1 and self.active.keys().isdisjoint(remaining)
        for item_id, (version, name, token) in self.active.items():
            if item_id in remaining or not token or _normalized_item(name) in open_names:
                continue
            confirmed = token in self.confirmed
            if bulk and not confirmed:
                continue
            # A mere disappearance may be deletion. Require the exact next
            # COMPLETE row unless the requested native checkoff was accepted
            # and reconciled and Amazon subsequently omitted checked history.
            evidence = watched.get(item_id) if watched else None
            if evidence != (version + 1, name) and not (confirmed and evidence is None):
                continue
            receipt = hmac.digest(self.salt, b"purchase:" + token.encode(), "sha256").hex()[:32]
            self.recent[_normalized_item(name)] = (now, {"id": receipt, "name": name})
        while len(self.recent) > 100:
            self.recent.pop(next(iter(self.recent)))
        return [event for _, event in self.recent.values()]

    async def publish(self, api, list_id, payload, rows, watched=None):
        if self.api is None:
            return
        items = self._purchases(watched, rows, payload["items"]) if payload["complete"] else []
        self.active.clear()
        self.confirmed.clear()
        self.sample = None
        self.tokens.clear()
        try:
            if (not payload["complete"] or not await self.job(_completion_enabled)
                    or not self._current(api, list_id)):
                await self._clear_files()
                return
            tokens = _item_tokens(self.salt, list_id, payload["items"], rows)
            stamp = payload["sampled_at"]
            await self.job(self.ready.publish, {"schema": 1, "sampled_at": stamp, "tokens": tokens})
            with suppress(OSError):
                await self.job(self.purchases.publish, {"schema": 1, "sampled_at": stamp, "items": items})
            self.sample = datetime.fromisoformat(stamp)
            self.tokens = set(tokens) - {None}
            self.active = {item_id: (version, name, token)
                           for (item_id, version, name), token in zip(rows, tokens)}
        except (OSError, ValueError):
            # A checkoff outage must not disable read-only shopping.
            await self._clear_files()

    async def poll(self, api, list_id):
        """Return True when the mirror needs a fresh sample immediately."""
        try:
            queue = await self.job(_completion_queue)
            if queue is None or not _same_shop(self.hass, api, list_id, _COMPLETE_METHOD):
                if self.api is not None:
                    await self.clear()
                return False
            if self.api is not api or self.list_id != list_id:
                await self.clear()
                self.api, self.list_id, self.salt = api, list_id, secrets.token_bytes(32)
                return True
            if not queue or self.writes.locked():
                return False
            ident = queue[0]
            async with self.writes:
                status = await self._complete(ident, api, list_id)
            if status is not None:
                await self.job(_result, ident, status, "shopping")
            return True
        except Exception:
            # Neither request contents nor Amazon diagnostics belong in HA logs.
            await self.clear()
            return False

    def _fresh(self):
        return (self.sample is not None
                and -timedelta(seconds=5) <= datetime.now(_UTC) - self.sample < timedelta(seconds=130))

    async def _complete(self, ident, api, list_id):
        from .shopping import _read_items

        status = "unavailable"
        try:
            request = await self.job(_completion_request, ident)
            token, _ = request
            if not self._fresh() or token not in self.tokens:
                return "stale"
            active = []
            async with asyncio.timeout(40):
                names, complete = await _read_items(api, list_id, active=active)
            if not complete or not self._current(api, list_id):
                return status
            tokens = _item_tokens(self.salt, list_id, names, active)
            if tokens.count(token) != 1 or not self._fresh():
                return "stale"
            item_id, version, name = active[tokens.index(token)]
            if not await self.job(_claim_completion, ident, request):
                return None
            if (not await self.job(_completion_enabled)
                    or not self._current(api, list_id) or not self._fresh()):
                return status
            # The only operation is checking this exact, versioned item.
            # Never replay an ambiguous response, even following a restart.
            status = "unconfirmed"
            accepted = False
            with suppress(Exception):
                async with asyncio.timeout(_QUERY_TIMEOUT):
                    reply = await api.set_todo_list_item_checked_status(list_id, item_id, True, version)
                    accepted = reply is not False
            async with asyncio.timeout(40):
                for delay in (0, 1, 3):
                    await asyncio.sleep(delay)
                    if not self._current(api, list_id):
                        break
                    # The active-count shortcut may omit all checked history.
                    # If the write timed out, absence alone is inconclusive.
                    checked = {item_id: -1}
                    watched = {item_id: None}
                    remaining = []
                    _, complete = await _read_items(api, list_id, active=remaining, checked=checked, watched=watched)
                    if (complete and self._current(api, list_id)
                            and not any(row[0] == item_id for row in remaining)
                            and (accepted or checked[item_id] > version)):
                        if watched[item_id] == (version + 1, name) or (accepted and watched[item_id] is None):
                            self.confirmed.add(token)
                        return "completed"
        except Exception:
            pass
        return status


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


async def _recipe_worker(hass, writes=None):
    """Serialize additions separately from the read-only timer and list mirrors."""
    ready = _Snapshot(_EXCHANGE / "recipe-ready.json")
    writes = writes or asyncio.Lock()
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
                    if queue and not writes.locked():
                        async with writes:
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
        writes = asyncio.Lock()
        hass.async_create_background_task(
            _mirror(hass, _Snapshot(_EXCHANGE / _SNAPSHOT), alerts),
            "Flight Wall Echo timer bridge",
        )
        hass.async_create_background_task(
            mirror_shopping(hass, _Snapshot(_EXCHANGE / "echo-shopping.json"), _Completions(hass, writes)),
            "Flight Wall Alexa shopping list",
        )
        hass.async_create_background_task(
            _recipe_worker(hass, writes), "Flight Wall recipe ingredients",
        )

    async_at_started(hass, start)
    return True
