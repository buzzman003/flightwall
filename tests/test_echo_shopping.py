import asyncio
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest

from flightwall.echo_shopping import EchoShopping, FILE, FOLDER, read_shopping_items
from flightwall.render import shopping_ticker_names
from integrations.home_assistant.custom_components.flightwall_echo import shopping


def row(item_id, name, status="ACTIVE"):
    return {"itemId": item_id, "itemName": name, "itemStatus": status}


def paged_api(*pages):
    calls = []

    async def fetch(*, method, path, query, input_data):
        assert method == "POST" and query == {"limit": 100}
        assert input_data.get("listAttributesToAggregate") == [{"type": "totalActiveItemsCount"}]
        calls.append((path, {k: v for k, v in input_data.items() if k != "listAttributesToAggregate"}))
        page = pages[len(calls) - 1]
        if isinstance(page, Exception):
            raise page
        return page

    async def decode(response, label):
        return response

    handler = SimpleNamespace(_call_lists_api=fetch, _http_wrapper=SimpleNamespace(response_to_json=decode))
    return SimpleNamespace(_todo_handler=handler), calls


def counted_page(rows, count, *, cursor=None, capped=False, list_id="default"):
    return {"itemInfoList": rows, "nextToken": cursor, "aggregationError": None, "listInfo": {
        "listId": list_id, "listType": "SHOP", "aggregationError": {}, "aggregatedAttributes": {
            "totalActiveItemsCount": json.dumps({"count": count, "hasMore": capped})}}}


@pytest.mark.parametrize("open_count", [0, 6])
def test_exact_count_proves_every_open_item_without_downloading_checked_history(open_count):
    rows = [row(str(i), f"Item {i}", "ACTIVE" if i < open_count else "COMPLETE") for i in range(100)]
    api, calls = paged_api(counted_page(rows, open_count, cursor="thousands more checked items"))
    assert asyncio.run(shopping._read_items(api, "default")) == ([f"Item {i}" for i in range(open_count)], True)
    assert len(calls) == 1


def test_count_follows_pages_until_all_distinct_open_items_match():
    first = counted_page([row("a", "Peas")], 2, cursor="page-2")
    second = counted_page([row("a", "Peas"), row("b", "Peas")], 2, cursor="checked-history")
    api, calls = paged_api(first, second)
    assert asyncio.run(shopping._read_items(api, "default")) == (["Peas", "Peas"], True)
    assert len(calls) == 2


@pytest.mark.parametrize("pages, outcome", [
    ([counted_page([], 1)], ([], False)),
    ([counted_page([], 0, list_id="other")], ValueError),
    ([counted_page([row("a", "Peas")], 0)], ValueError),
    ([counted_page([], False)], ValueError),
    ([counted_page([], 0, capped="false")], ValueError),
    ([counted_page([], 2, cursor="p"), counted_page([], 3)], ValueError),
    ([counted_page([], 2, cursor="p"), {"itemInfoList": []}], ValueError),
    ([counted_page([row("a", "Peas")], 1, capped=True, cursor=str(i)) for i in range(3)], (["Peas"], False)),
])
def test_count_inconsistencies_and_lower_bounds_do_not_certify_partial_shopping_list(pages, outcome):
    api, _ = paged_api(*pages)
    if outcome is ValueError:
        with pytest.raises(ValueError):
            asyncio.run(shopping._read_items(api, "default"))
    else:
        assert asyncio.run(shopping._read_items(api, "default")) == outcome


def test_full_page_with_no_continuation_is_complete():
    api, _ = paged_api({"itemInfoList": [row(str(i), f"Thing {i}") for i in range(100)]})
    names, complete = asyncio.run(shopping._read_items(api, "default"))
    assert complete and len(names) == 100


def test_read_all_pages_even_through_checked_history_and_keep_distinct_identities():
    first = [row("a", "Peas")] + [row(str(i), "unused", "COMPLETE") for i in range(99)]
    api, calls = paged_api({"itemInfoList": first, "nextToken": "page-2"},
                           {"itemInfoList": [row("old", "unused", "COMPLETE")], "nextToken": "page-3"},
                           {"itemInfoList": [row("a", "Peas"), row("b", "Peas"), row("c", "Green\nbeans")]})
    assert asyncio.run(shopping._read_items(api, "default")) == (["Peas", "Peas", "Green beans"], True)
    assert [body for _, body in calls] == [{}, {"nextToken": "page-2"}, {"nextToken": "page-3"}]
    assert all(path == "default/items/fetch" for path, _ in calls)


def test_repeated_cursor_and_exhausted_read_budget_never_authorize_email(monkeypatch):
    page = {"itemInfoList": [row("a", "Peas")], "nextToken": "again"}
    api, _ = paged_api(page, page)
    assert asyncio.run(shopping._read_items(api, "default")) == (["Peas"], False)
    monkeypatch.setattr(shopping, "_MAX_PAGES", 1)
    api, _ = paged_api(page)
    assert asyncio.run(shopping._read_items(api, "default")) == (["Peas"], False)


@pytest.mark.parametrize("bad", [
    {}, {"itemInfoList": [], "failures": ["error"]}, {"itemInfoList": [], "nextToken": 0},
    {"itemInfoList": [row("a", "edited")]}, {"itemInfoList": [row("unknown", "x", "OTHER")]},
    {"itemInfoList": [{"itemName": "Missing ID", "itemStatus": "ACTIVE"}]},
])
def test_reject_invalid_or_inconsistent_page(bad):
    api, _ = paged_api({"itemInfoList": [row("a", "Peas")], "nextToken": "second"}, bad)
    with pytest.raises(ValueError):
        asyncio.run(shopping._read_items(api, "default"))


def test_project_only_unchecked_names_and_decline_partial_email(tmp_path):
    now = datetime.now(timezone.utc)
    exchange = tmp_path / FOLDER
    exchange.mkdir(mode=0o700)
    marker = exchange / "shopping-enabled"
    marker.touch(mode=0o600)
    path = exchange / FILE
    path.touch(mode=0o600)
    api, _ = paged_api({"itemInfoList": [row("private1", "Green\nbeans"), row("private2", "Milk", "COMPLETE")]})
    names, complete = asyncio.run(shopping._read_items(api, "default"))
    payload = {"schema": 1, "sampled_at": now.isoformat(), "complete": complete, "items": names}
    assert payload == {"schema": 1, "sampled_at": now.isoformat(), "complete": True, "items": ["Green beans"]}
    path.write_text(json.dumps(payload))
    assert read_shopping_items(tmp_path) == ["Green beans"]
    # Existing local shopping data stays intact outside this GUI frame.
    local = {"items": [{"name": "Green beans"}, {"name": "rice"}], "enabled": True, "visible": True}
    state = {"shopping_list": local}
    mirror = EchoShopping(tmp_path)
    mirror.add_to_ticker(state, 0, now, permitted=True)
    assert [row["name"] for row in state["shopping_list"]["items"]] == ["Green beans", "rice"]
    assert len(local["items"]) == 2 and state["shopping_list"] is not local
    private = {"shopping_list": {"items": []}}
    mirror.add_to_ticker(private, 0.1, now, permitted=False)
    assert not shopping_ticker_names(private)
    full = [row(str(i), "Thing " + str(i)) for i in range(100)]
    api, _ = paged_api({"itemInfoList": full, "nextToken": "more"}, {"itemInfoList": [row("101", "Peas")]})
    names, complete = asyncio.run(shopping._read_items(api, "default"))
    partial = payload | {"items": names, "complete": complete}
    assert not partial["complete"]
    path.write_text(json.dumps(partial))
    assert read_shopping_items(tmp_path) is None
    for update in ({"sampled_at": (now - timedelta(minutes=5)).isoformat()}, {"schema": True},
                   {"items": ["Private\u202eitem"]}, {"sampled_at": (now + timedelta(hours=1)).isoformat()}):
        path.write_text(json.dumps(payload | update))
        assert read_shopping_items(tmp_path) is None
    path.write_text(json.dumps(payload | {"items": []}))
    assert read_shopping_items(tmp_path) == []
    marker.unlink()
    assert read_shopping_items(tmp_path) is None


def test_only_default_shopping_type_is_requested_and_errors_clear_snapshot(monkeypatch, tmp_path):
    writes, clears = [], []
    monkeypatch.setattr(shopping, "_enabled", lambda path: True)
    monkeypatch.setattr(shopping, "_CHECK", .001)
    monkeypatch.setattr(shopping, "_REFRESH", .01)
    monkeypatch.setattr(shopping, "_MIN_READ_INTERVAL", .001)
    source = [SimpleNamespace(id=id_, list_type=t) for id_, t in (
        ("todo", "TODO"), ("private", "CUSTOM"), ("default", "SHOP"))]

    async def executor(f, *args):
        return f(*args)

    api, calls = paged_api({"itemInfoList": [row("secret", "Peas")]}, OSError("fixture"))
    api.todo_lists = source
    coordinator = SimpleNamespace(api=api, todo_list_items={}, last_update_success=True)
    entries = [SimpleNamespace(runtime_data=coordinator)]
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_loaded_entries=lambda name: entries),
                           async_add_executor_job=executor)
    sink = SimpleNamespace(path=tmp_path / FILE, clear=lambda closed=False: clears.append(closed), publish=writes.append)

    async def test():
        worker = asyncio.create_task(shopping.mirror_shopping(hass, sink))
        try:
            while len(clears) < 2:
                await asyncio.sleep(.005)
        finally:
            worker.cancel()
            with pytest.raises(asyncio.CancelledError):
                await worker

    asyncio.run(asyncio.wait_for(test(), timeout=7))
    assert calls == [("default/items/fetch", {}), ("default/items/fetch", {})]
    assert len(writes) == 1 and writes[0]["items"] == ["Peas"]
    assert clears == [False, False, True]
