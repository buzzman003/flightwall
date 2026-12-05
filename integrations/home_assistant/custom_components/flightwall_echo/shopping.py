"""Export only unchecked items from the Amazon account's built-in shopping list."""

import asyncio
from collections.abc import Mapping
from contextlib import suppress
from datetime import datetime, timezone
from hashlib import sha256
from http import HTTPMethod
import os
import stat
import unicodedata


_REFRESH = 60
_CHECK = 2
_MIN_READ_INTERVAL = 5
_PAGE_SIZE = 100
_MAX_PAGES = 24
_MAX_ITEMS = 100


def _enabled(directory):
    try:
        info = (directory / "shopping-enabled").lstat()
    except FileNotFoundError:
        return False
    return (stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
            and not info.st_mode & 0o077 and info.st_size == 0)


def _active_name(row):
    if row.get("itemStatus") == "COMPLETE":
        return None
    name = row.get("itemName")
    if row.get("itemStatus") != "ACTIVE" or not isinstance(name, str):
        raise ValueError("Unknown shopping item")
    name = " ".join("".join(" " if unicodedata.category(c).startswith("C") else c
                            for c in name).split())
    if not name:
        raise ValueError("Missing shopping item")
    return name


async def _read_items(api, list_id):
    # aioamazondevices 18.0.4's public get_todo_list_items drops nextToken.
    # Use its existing authenticated read transport for the same v2 endpoint.
    handler = api._todo_handler
    seen_items = {}
    seen_cursors = set()
    names = []
    token = None
    for _ in range(_MAX_PAGES):
        response = await handler._call_lists_api(
            method=HTTPMethod.POST, path=f"{list_id}/items/fetch",
            query={"limit": _PAGE_SIZE}, input_data={"nextToken": token} if token else {},
        )
        page = await handler._http_wrapper.response_to_json(response, "(todo)ItemsFetch")
        if not isinstance(page, Mapping) or page.get("failures") or not isinstance(page.get("itemInfoList"), list):
            raise ValueError("Incomplete shopping page")
        rows = page["itemInfoList"]
        if len(rows) > _PAGE_SIZE:
            raise ValueError("Unexpected shopping page size")
        for row in rows:
            item_id = row.get("itemId") if isinstance(row, Mapping) else None
            if not isinstance(item_id, str) or not item_id:
                raise ValueError("Missing shopping item ID")
            key = sha256(item_id.encode()).digest()
            name = _active_name(row)
            if key in seen_items:
                if seen_items[key] != name:
                    # The same item changed between pages. Retry on the next read.
                    raise ValueError("Shopping list changed during read")
                continue
            seen_items[key] = name
            if name is not None:
                if len(names) == _MAX_ITEMS:
                    return names, False
                names.append(name[:256])
                if len(name) > 256:
                    return names, False
        token = page.get("nextToken")
        if token is None or token == "":
            return names, True
        if not isinstance(token, str) or len(token) > 16384:
            raise ValueError("Invalid shopping continuation")
        fingerprint = sha256(token.encode()).digest()
        if fingerprint in seen_cursors:
            return names, False
        seen_cursors.add(fingerprint)
    return names, False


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
                        async with asyncio.timeout(40):
                            names, complete = await _read_items(coordinator.api, list_id)
                        active = hass.config_entries.async_loaded_entries("alexa_devices")
                        if len(active) != 1 or active[0].runtime_data is not coordinator:
                            raise ValueError("Alexa account changed")
                        payload = {"schema": 1, "sampled_at": datetime.now(timezone.utc).isoformat(),
                                   "complete": complete, "items": names}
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
