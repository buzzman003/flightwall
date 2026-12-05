"""Send the next verified Echo timer per device to a private Flight Wall mount."""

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


class _Snapshot:
    """Serialize private writes and clear the file on connection loss or shutdown."""

    def __init__(self, path):
        self.path = path
        self.lock = Lock()
        self.closed = False

    def _private_parent(self):
        parent = self.path.parent
        mode = parent.lstat()
        if not stat.S_ISDIR(mode.st_mode) or mode.st_uid != os.geteuid() or mode.st_mode & 0o077:
            raise OSError("Echo timer exchange requires a private local mount")

    def publish(self, payload):
        with self.lock:
            if self.closed:
                return
            self._private_parent()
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
            self._private_parent()
            self.path.unlink(missing_ok=True)


def _alerts_enabled():
    try:
        marker = (_EXCHANGE / "alerts-enabled").lstat()
        return (stat.S_ISREG(marker.st_mode) and marker.st_uid == os.geteuid()
                and stat.S_IMODE(marker.st_mode) == 0o600)
    except OSError:
        return False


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

    async_at_started(hass, start)
    return True
