"""Mirror open shopping items and recognize individual, freshly checked items."""

import asyncio
from collections.abc import Mapping
from contextlib import suppress
from datetime import datetime, timezone
from hashlib import sha256
from http import HTTPMethod
import json
import os
import stat
import unicodedata


_REFRESH = 60
_CHECK = 2
_MIN_READ_INTERVAL = 5
_PAGE_SIZE = 100
_MAX_PAGES = 24
_MAX_PAGES_WITHOUT_COUNT = 3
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


def _exact_active_count(page, list_id):
    """Amazon returns a JSON-encoded count. hasMore marks a lower bound."""
    info = page.get("listInfo")
    if info is None:
        return None
    if not isinstance(info, Mapping) or info.get("listId") != list_id or info.get("listType", "SHOP") != "SHOP":
        raise ValueError("Unexpected shopping list")
    if page.get("aggregationError") or info.get("aggregationError"):
        return None
    attributes = info.get("aggregatedAttributes")
    if not isinstance(attributes, Mapping) or "totalActiveItemsCount" not in attributes:
        return None
    encoded = attributes["totalActiveItemsCount"]
    if not isinstance(encoded, str) or len(encoded) > 256:
        raise ValueError("Invalid shopping count")
    aggregate = json.loads(encoded)
    if not isinstance(aggregate, dict):
        raise ValueError("Invalid shopping count")
    count, capped = aggregate.get("count"), aggregate.get("hasMore")
    if type(count) is not int or count < 0 or type(capped) is not bool:
        raise ValueError("Invalid shopping count")
    return None if capped else count


async def _read_items(api, list_id, *, active=None, checked=None, watched=None):
    # aioamazondevices 18.0.4's public get_todo_list_items drops nextToken.
    # Use its existing authenticated read transport for the same v2 endpoint.
    handler = api._todo_handler
    seen_items = {}
    seen_cursors = set()
    names = []
    token = None
    expected = None
    for page_number in range(1, _MAX_PAGES + 1):
        body = {"listAttributesToAggregate": [{"type": "totalActiveItemsCount"}]}
        if token:
            body["nextToken"] = token
        response = await handler._call_lists_api(
            method=HTTPMethod.POST, path=f"{list_id}/items/fetch",
            query={"limit": _PAGE_SIZE}, input_data=body,
        )
        page = await handler._http_wrapper.response_to_json(response, "(todo)ItemsFetch")
        if not isinstance(page, Mapping) or page.get("failures") or not isinstance(page.get("itemInfoList"), list):
            raise ValueError("Incomplete shopping page")
        active_count = _exact_active_count(page, list_id)
        if page_number > 1 and active_count != expected:
            raise ValueError("Shopping count changed during read")
        expected = active_count
        rows = page["itemInfoList"]
        if len(rows) > _PAGE_SIZE:
            raise ValueError("Unexpected shopping page size")
        for row in rows:
            item_id = row.get("itemId") if isinstance(row, Mapping) else None
            if not isinstance(item_id, str) or not item_id or row.get("listId", list_id) != list_id:
                raise ValueError("Missing shopping item ID")
            key = sha256(item_id.encode()).digest()
            name = _active_name(row)
            version = row.get("version")
            if type(version) is not int or not 0 <= version < 2 ** 63:
                version = None  # A missing version permits viewing, never a write.
            watching = watched is not None and item_id in watched
            identity = (name is not None, row.get("itemName") if name is not None or watching else None, version)
            if key in seen_items:
                if seen_items[key] != identity:
                    # The same item changed between pages. Retry on the next read.
                    raise ValueError("Shopping list changed during read")
                continue
            seen_items[key] = identity
            if name is not None:
                if len(names) == _MAX_ITEMS:
                    return names, False
                names.append(name[:256])
                if len(name) > 256:
                    return names, False
                if active is not None:
                    active.append((item_id, version, row["itemName"]))
            else:
                if checked is not None and item_id in checked and version is not None:
                    checked[item_id] = version
                if watching:
                    # Only COMPLETE rows for the previous active sample. Never
                    # fetch additional pages to discover checked history.
                    watched[item_id] = (version, row.get("itemName"))
        token = page.get("nextToken")
        if token is not None and (not isinstance(token, str) or len(token) > 16384):
            raise ValueError("Invalid shopping continuation")
        if expected is not None:
            if len(names) > expected:
                raise ValueError("Shopping count disagrees with items")
            if len(names) == expected:
                return names, True
        if not token:
            return names, expected is None
        if expected is None and page_number >= _MAX_PAGES_WITHOUT_COUNT:
            return names, False
        fingerprint = sha256(token.encode()).digest()
        if fingerprint in seen_cursors:
            return names, False
        seen_cursors.add(fingerprint)
    return names, False


async def mirror_shopping(hass, sink, completion=None):
    """Pull on account/list changes, Amazon push updates, and once a minute."""
    loop = asyncio.get_running_loop()
    previous = None
    next_read = retry_after = 0.0
    published = False
    try:
        await hass.async_add_executor_job(sink.clear)
        if completion is not None:
            await completion.clear()
        while True:
            try:
                entries = hass.config_entries.async_loaded_entries("alexa_devices")
                coordinator = entries[0].runtime_data if len(entries) == 1 else None
                allowed = await hass.async_add_executor_job(_enabled, sink.path.parent)
                lists = ([entry for entry in coordinator.api.todo_lists if entry.list_type == "SHOP"]
                         if allowed and coordinator is not None else [])
                if len(lists) == 1 and coordinator.last_update_success:
                    list_id = lists[0].id
                    if (completion is not None and (previous is not None or loop.time() >= retry_after)
                            and await completion.poll(coordinator.api, list_id)):
                        # Re-read immediately after a checkoff. HA push may arrive
                        # later, or be absent if the phone sent the same update.
                        previous, retry_after = None, 0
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
                        api = coordinator.api
                        rows = []
                        watched = completion.watch() if completion is not None else None
                        async with asyncio.timeout(40):
                            names, complete = await _read_items(api, list_id, active=rows, watched=watched)
                        active = hass.config_entries.async_loaded_entries("alexa_devices")
                        if (len(active) != 1 or active[0].runtime_data is not coordinator
                                or coordinator.api is not api or not coordinator.last_update_success
                                or [item.id for item in api.todo_lists if item.list_type == "SHOP"] != [list_id]
                                or not await hass.async_add_executor_job(_enabled, sink.path.parent)):
                            raise ValueError("Alexa account changed")
                        payload = {"schema": 1, "sampled_at": datetime.now(timezone.utc).isoformat(),
                                   "complete": complete, "items": names}
                        if completion is not None:
                            await completion.publish(api, list_id, payload, rows, watched)
                        # Commit the aligned public-to-Flight-Wall sample last.
                        await hass.async_add_executor_job(sink.publish, payload)
                        published = True
                else:
                    previous = None
                    if published:
                        await hass.async_add_executor_job(sink.clear)
                        published = False
                        if completion is not None:
                            await completion.clear()
            except Exception:
                # Account/API errors can include private information. A failed read
                # never renews the snapshot or becomes a confirmed empty list.
                if published:
                    with suppress(OSError):
                        await hass.async_add_executor_job(sink.clear)
                    published = False
                if completion is not None:
                    with suppress(OSError):
                        await completion.clear()
                previous = None
                retry_after = loop.time() + _REFRESH
            await asyncio.sleep(_CHECK)
    finally:
        with suppress(OSError):
            await hass.async_add_executor_job(sink.clear, True)
        if completion is not None:
            with suppress(OSError):
                await completion.clear(close=True)
