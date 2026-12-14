"""No credentials, live Home Assistant instance, Amazon writes or outgoing mail."""

import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from integrations.home_assistant.custom_components import flightwall_echo as bridge
from integrations.home_assistant.custom_components.flightwall_echo import shopping


IDENT = "04ab" * 8
ITEM = "2 cups of flour"


def request(**changes):
    row = {"schema": 1, "id": IDENT, "requested_at": datetime.now(timezone.utc).isoformat(), "item": ITEM}
    return json.dumps(row | changes).encode()


def test_request_accepts_only_a_single_fresh_ingredient():
    assert bridge._decode_recipe(IDENT, request())[0] == ITEM
    now = datetime.now(timezone.utc)
    for changes in (
        {"id": "1" * 32}, {"schema": True}, {"item": 3}, {"item": ""}, {"item": "two\nlines"},
        {"item": "a" * 181}, {"item": "hidden\u202ecmd"}, {"item": "  padded"}, {"list": "other"},
        {"requested_at": (now - timedelta(seconds=125)).isoformat()},
        {"requested_at": (now + timedelta(seconds=30)).isoformat()},
        {"requested_at": now.replace(tzinfo=None).isoformat()}, {"requested_at": None},
    ):
        with pytest.raises(ValueError):
            bridge._decode_recipe(IDENT, request(**changes))
    with pytest.raises(ValueError):
        bridge._decode_recipe(IDENT, b'{"schema":1,' + request()[1:])


@pytest.fixture
def shop(monkeypatch):
    async def executor(function, *args):
        return function(*args)

    api = SimpleNamespace(todo_lists=[SimpleNamespace(id="other", list_type="CUSTOM"),
                                      SimpleNamespace(id="native", list_type="SHOP")],
                          add_todo_list_item=AsyncMock())
    coordinator = SimpleNamespace(api=api, last_update_success=True)
    entries = [SimpleNamespace(runtime_data=coordinator)]
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_loaded_entries=lambda name: entries),
                           async_add_executor_job=executor)
    reader = AsyncMock(side_effect=[([], True), ([ITEM], True)])
    monkeypatch.setattr(shopping, "_read_items", reader)
    return SimpleNamespace(api=api, hass=hass, entries=entries, coordinator=coordinator, read=reader)


def test_requires_one_account_one_native_list_and_working_writer(shop):
    assert bridge._shop_target(shop.hass) == (shop.api, "native")
    shop.entries.append(shop.entries[0])
    assert bridge._shop_target(shop.hass) is None
    shop.entries.pop()
    shop.api.todo_lists.append(SimpleNamespace(id="second", list_type="SHOP"))
    assert bridge._shop_target(shop.hass) is None
    shop.api.todo_lists.pop()
    shop.coordinator.last_update_success = False
    assert bridge._shop_target(shop.hass) is None
    shop.coordinator.last_update_success = True
    del shop.api.add_todo_list_item
    assert bridge._shop_target(shop.hass) is None


@pytest.fixture
def submit(monkeypatch, shop):
    monkeypatch.setattr(bridge, "_recipe_request", lambda ident: (ITEM, "stamp"))
    monkeypatch.setattr(bridge, "_claim_recipe", lambda ident, row: True)
    return lambda: asyncio.run(bridge._add_ingredient(shop.hass, IDENT, shop.api, "native"))


@pytest.mark.parametrize("page,status", [
    ((["2 CUPS of  ＦLOUR"], True), "existing"),
    (([], False), "unavailable"),
    ((["item"] * 100, True), "unavailable"),
    (OSError("private data"), "unavailable"),
])
def test_duplicate_full_and_incomplete_lists_never_write(shop, submit, page, status):
    shop.read.side_effect = [page]
    assert submit() == status
    shop.api.add_todo_list_item.assert_not_awaited()


def test_changed_account_at_claim_stops_addition(monkeypatch, shop, submit):
    def change_account(ident, request):
        shop.entries.clear()
        return True

    monkeypatch.setattr(bridge, "_claim_recipe", change_account)
    assert submit() == "unavailable"
    shop.api.add_todo_list_item.assert_not_awaited()


def test_already_claimed_request_cannot_write_or_replace_result(monkeypatch, shop, submit):
    monkeypatch.setattr(bridge, "_claim_recipe", lambda ident, row: False)
    assert submit() is None
    shop.api.add_todo_list_item.assert_not_awaited()


def test_lost_write_response_reconciles_by_reading_only(shop, submit):
    shop.api.add_todo_list_item.side_effect = TimeoutError("account secret")
    assert submit() == "added"
    shop.api.add_todo_list_item.assert_awaited_once_with("native", ITEM)
    assert shop.read.await_count == 2


def test_unverified_write_never_retried_or_logged(shop, submit, monkeypatch, caplog):
    monkeypatch.setattr(bridge.asyncio, "sleep", AsyncMock())
    shop.read.side_effect = [([], True), ([ITEM], False), ([], True), OSError("account secret")]
    assert submit() == "unconfirmed"
    shop.api.add_todo_list_item.assert_awaited_once_with("native", ITEM)
    assert shop.read.await_count == 4
    assert "account secret" not in caplog.text and ITEM not in caplog.text


@pytest.mark.skipif(not hasattr(os, "geteuid"), reason="Linux-only private mount")
def test_private_markers_and_nonreplayable_claim(monkeypatch, tmp_path):
    tmp_path.chmod(0o700)
    monkeypatch.setattr(bridge, "_EXCHANGE", tmp_path)
    path = tmp_path / f"recipe-add-{IDENT}.json"
    path.write_bytes(request())
    path.chmod(0o600)
    assert bridge._recipe_queue() is None
    (tmp_path / "shopping-enabled").touch(mode=0o600)
    assert bridge._recipe_queue() is None
    enabled = tmp_path / "recipe-add-enabled"
    enabled.touch(mode=0o600)
    enabled.chmod(0o644)
    assert bridge._recipe_queue() is None
    enabled.chmod(0o600)
    assert bridge._recipe_queue() == [IDENT]
    row = bridge._recipe_request(IDENT)
    path.write_bytes(request(item="replaced"))
    assert not bridge._claim_recipe(IDENT, row)
    row = bridge._recipe_request(IDENT)
    assert bridge._claim_recipe(IDENT, row)
    assert not bridge._claim_recipe(IDENT, row)
    assert bridge._recipe_queue() == []
    path.unlink()
    path.symlink_to(enabled)
    with pytest.raises(OSError):
        bridge._recipe_request(IDENT)


@pytest.mark.skipif(not hasattr(os, "geteuid"), reason="Linux-only private mount")
def test_worker_claim_precedes_amazon_and_result_and_heartbeat_are_private(shop, monkeypatch, tmp_path):
    tmp_path.chmod(0o700)
    monkeypatch.setattr(bridge, "_EXCHANGE", tmp_path)
    monkeypatch.setattr(bridge, "_CHECK_INTERVAL", .002)
    for name in ("shopping-enabled", "recipe-add-enabled"):
        (tmp_path / name).touch(mode=0o600)
    path = tmp_path / f"recipe-add-{IDENT}.json"
    path.write_bytes(request())
    path.chmod(0o600)
    result = tmp_path / f"recipe-result-{IDENT}.json"
    ready = tmp_path / "recipe-ready.json"
    claims = []

    async def send(list_id, name):
        claims.append((tmp_path / f"recipe-claim-{IDENT}").read_bytes())

    shop.api.add_todo_list_item.side_effect = send

    async def exercise():
        task = asyncio.create_task(bridge._recipe_worker(shop.hass))
        try:
            while not result.exists():
                await asyncio.sleep(.005)
            assert set(json.loads(ready.read_bytes())) == {"schema", "sampled_at"}
            assert json.loads(result.read_bytes()) == {"schema": 1, "id": IDENT, "status": "added"}
            assert result.stat().st_mode & 0o777 == 0o600
            assert path.exists() and not bridge._recipe_queue()
            shop.entries.clear()
            while ready.exists():
                await asyncio.sleep(.005)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(asyncio.wait_for(exercise(), timeout=2))
    assert claims == [b""]
    shop.api.add_todo_list_item.assert_awaited_once_with("native", ITEM)
