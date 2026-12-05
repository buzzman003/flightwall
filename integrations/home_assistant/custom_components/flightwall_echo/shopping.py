"""Export only unchecked items from the Amazon account's built-in shopping list."""

import asyncio
from collections.abc import Mapping
from contextlib import suppress
from datetime import datetime, timezone
import os
import stat
import unicodedata


_REFRESH = 60
_CHECK = 2
_MIN_READ_INTERVAL = 5
_SOURCE_LIMIT = 100  # aioamazondevices 18.0.4 get_list_items default page size


def _enabled(directory):
    try:
        info = (directory / "shopping-enabled").lstat()
    except FileNotFoundError:
        return False
    return (stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
            and not info.st_mode & 0o077 and info.st_size == 0)


def _project(rows, now):
    if not isinstance(rows, Mapping):
        raise ValueError("Incomplete shopping list")
    names = []
    complete = len(rows) < _SOURCE_LIMIT
    for row in rows.values():
        if row.status == "COMPLETE":
            continue
        if row.status != "ACTIVE" or not isinstance(row.name, str):
            raise ValueError("Unknown shopping item")
        name = " ".join("".join(" " if unicodedata.category(c).startswith("C") else c
                                for c in row.name).split())
        if not name:
            raise ValueError("Missing shopping item")
        if len(name) > 256 or len(names) >= _SOURCE_LIMIT:
            complete = False
        if len(names) < _SOURCE_LIMIT:
            names.append(name[:256])
    return {"schema": 1, "sampled_at": now.isoformat(), "complete": complete, "items": names}


async def mirror_shopping(hass, sink):
    """Pull on account/list changes, Amazon push updates, and once a minute."""
    loop = asyncio.get_running_loop()
    previous = None
    next_read = retry_after = 0.0
    published = False
    try:
        await hass.async_add_executor_job(sink.clear)
        while True:
            try:
                entries = hass.config_entries.async_loaded_entries("alexa_devices")
                coordinator = entries[0].runtime_data if len(entries) == 1 else None
                allowed = await hass.async_add_executor_job(_enabled, sink.path.parent)
                lists = ([entry for entry in coordinator.api.todo_lists if entry.list_type == "SHOP"]
                         if allowed and coordinator is not None else [])
                if len(lists) == 1 and coordinator.last_update_success:
                    list_id = lists[0].id
                    # HA's push handler mutates its per-list dictionary in place.
                    # This signature is a change hint, never our proof of freshness.
                    cached = coordinator.todo_list_items.get(list_id, {})
                    revision = (coordinator, list_id, tuple((key, item.version, item.status)
                                                             for key, item in cached.items()))
                    tick = loop.time()
                    if tick >= retry_after and (revision != previous or tick >= next_read):
                        previous = revision
                        retry_after = tick + _MIN_READ_INTERVAL
                        next_read = tick + _REFRESH
                        async with asyncio.timeout(20):
                            rows = await coordinator.api.get_todo_list_items(list_id)
                        active = hass.config_entries.async_loaded_entries("alexa_devices")
                        if len(active) != 1 or active[0].runtime_data is not coordinator:
                            raise ValueError("Alexa account changed")
                        payload = _project(rows, datetime.now(timezone.utc))
                        await hass.async_add_executor_job(sink.publish, payload)
                        published = True
                else:
                    previous = None
                    if published:
                        await hass.async_add_executor_job(sink.clear)
                        published = False
            except Exception:
                # Account/API errors can include private information. A failed read
                # never renews the snapshot or becomes a confirmed empty list.
                if published:
                    with suppress(OSError):
                        await hass.async_add_executor_job(sink.clear)
                    published = False
                previous = None
                retry_after = loop.time() + _REFRESH
            await asyncio.sleep(_CHECK)
    finally:
        with suppress(OSError):
            await hass.async_add_executor_job(sink.clear, True)
