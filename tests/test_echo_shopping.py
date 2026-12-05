import asyncio
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest

from flightwall.echo_shopping import EchoShopping, FILE, FOLDER, read_shopping_items
from flightwall.render import shopping_ticker_names
from integrations.home_assistant.custom_components.flightwall_echo import shopping


def row(name, status="ACTIVE"):
    return SimpleNamespace(name=name, status=status, version=1)


def test_project_only_unchecked_names_and_decline_partial_email(tmp_path):
    now = datetime.now(timezone.utc)
    exchange = tmp_path / FOLDER
    exchange.mkdir(mode=0o700)
    marker = exchange / "shopping-enabled"
    marker.touch(mode=0o600)
    path = exchange / FILE
    path.touch(mode=0o600)
    payload = shopping._project({"private1": row("Green\nbeans"), "private2": row("Milk", "COMPLETE")}, now)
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
    full = {str(i): row("Thing " + str(i)) for i in range(100)}
    partial = shopping._project(full, now)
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
    calls, writes, clears = [], [], []
    monkeypatch.setattr(shopping, "_enabled", lambda path: True)
    monkeypatch.setattr(shopping, "_CHECK", .001)
    monkeypatch.setattr(shopping, "_REFRESH", .01)
    monkeypatch.setattr(shopping, "_MIN_READ_INTERVAL", .001)
    source = [SimpleNamespace(id=id_, list_type=t) for id_, t in (
        ("todo", "TODO"), ("private", "CUSTOM"), ("default", "SHOP"))]

    async def read(list_id):
        calls.append(list_id)
        if len(calls) > 1:
            raise OSError("fixture")
        return {"secret": row("Peas")}

    async def executor(f, *args):
        return f(*args)

    coordinator = SimpleNamespace(api=SimpleNamespace(todo_lists=source, get_todo_list_items=read),
                                  todo_list_items={}, last_update_success=True)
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
    assert calls == ["default", "default"]
    assert len(writes) == 1 and writes[0]["items"] == ["Peas"]
    assert clears == [False, False, True]
