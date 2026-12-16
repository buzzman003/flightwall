"""Only synthetic Home Assistant, Amazon and private exchange fixtures."""

import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from integrations.home_assistant.custom_components import flightwall_echo as bridge
from integrations.home_assistant.custom_components.flightwall_echo import shopping
from test_echo_shopping import counted_page, paged_api, row


IDENT = "04ab" * 8
VERSIONED = row("native-id-one", "Peas") | {"version": 3}
OTHER = row("native-id-two", "Corn") | {"version": 10}
CHECKED = VERSIONED | {"itemStatus": "COMPLETE", "version": 4}


def request(**overrides):
    return json.dumps({"schema": 1, "id": IDENT, "token": "b" * 64,
                       "requested_at": datetime.now(timezone.utc).isoformat(), **overrides}).encode()


def test_request_permits_only_a_fresh_opaque_selection():
    assert bridge._decode_completion(IDENT, request())[0] == "b" * 64
    now = datetime.now(timezone.utc)
    for kwargs in ({"token": "Peas"}, {"item": "Peas"}, {"list": "other"}, {"itemId": "123"},
                   {"schema": True}, {"id": IDENT[::-1]}, {"token": True}, {"version": 1},
                   {"requested_at": now.replace(tzinfo=None).isoformat()},
                   {"requested_at": (now - timedelta(seconds=121)).isoformat()},
                   {"requested_at": (now + timedelta(minutes=1)).isoformat()}):
        with pytest.raises(ValueError):
            bridge._decode_completion(IDENT, request(**kwargs))
    with pytest.raises(ValueError):
        bridge._decode_completion(IDENT, b'{"token":"a",' + request()[1:])


@pytest.fixture
def shopping_api(monkeypatch):
    async def executor(fn, *args):
        return fn(*args)

    api, _ = paged_api()
    api.set_todo_list_item_checked_status = AsyncMock(return_value=None)
    api.add_todo_list_item = api.delete_todo_list_item = api.rename_todo_list_item = AsyncMock()
    api.todo_lists = [SimpleNamespace(list_type="SHOP", id="default"),
                      SimpleNamespace(list_type="CUSTOM", id="other")]
    coordinator = SimpleNamespace(api=api, last_update_success=True, todo_list_items={})
    entries = [SimpleNamespace(runtime_data=coordinator)]
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_loaded_entries=lambda _: entries),
                           async_add_executor_job=executor)
    worker = bridge._Completions(hass, asyncio.Lock())
    ready = []
    worker.ready = SimpleNamespace(publish=ready.append, clear=lambda close=False: ready.clear())
    queue, results = [], []
    enabled = Mock(return_value=True)
    claim = Mock(return_value=True)
    monkeypatch.setattr(bridge, "_completion_enabled", enabled)
    monkeypatch.setattr(bridge, "_completion_queue", lambda: queue if enabled() else None)
    monkeypatch.setattr(bridge, "_claim_completion", claim)
    monkeypatch.setattr(bridge, "_result", lambda *args: results.append(args))

    def pages(*rows):
        api._todo_handler = paged_api(*rows)[0]._todo_handler

    async def sample(*items):
        pages({"itemInfoList": list(items)})
        assert await worker.poll(api, "default")
        active = []
        names, complete = await shopping._read_items(api, "default", active=active)
        payload = {"schema": 1, "sampled_at": datetime.now(timezone.utc).isoformat(),
                   "complete": complete, "items": names}
        await worker.publish(api, "default", payload, active)
        assert payload["sampled_at"] == ready[-1]["sampled_at"]
        return ready[-1]["tokens"]

    async def submit(*responses, supplied=None):
        token = supplied if supplied is not None else ready[-1]["tokens"][0]
        monkeypatch.setattr(bridge, "_completion_request", lambda _: (token, datetime.now(timezone.utc)))
        queue.append(IDENT)
        pages(*responses)
        return await worker.poll(api, "default")

    yield SimpleNamespace(api=api, coordinator=coordinator, entries=entries, worker=worker,
                          pages=pages, queue=queue, hass=hass,
                          claim=claim, enabled=enabled, results=results, ready=ready,
                          sample=sample, submit=submit, check=api.set_todo_list_item_checked_status)
    api.delete_todo_list_item.assert_not_awaited()


def test_selection_never_exposes_or_guesses_provider_identity(shopping_api):
    ctx = shopping_api
    tokens = asyncio.run(ctx.sample(VERSIONED, OTHER, row("a", "Missing"),
                                    row("b", "Bad") | {"version": True},
                                    row("c", "ＣＯＲＮ") | {"version": 5}))
    assert len(tokens[0]) == 64 and tokens[1:] == [None] * 4
    assert set(ctx.ready[0]) == {"schema", "sampled_at", "tokens"}
    assert not any(value in json.dumps(ctx.ready) for value in ("native-id", "default", "Peas", "Corn"))


def test_exact_checkoff_uses_id_and_version_not_position(shopping_api):
    ctx = shopping_api

    async def case():
        await ctx.sample(VERSIONED, OTHER)
        assert await ctx.submit(counted_page([OTHER, VERSIONED], 2), counted_page([OTHER], 1, cursor="history"))

    asyncio.run(case())
    ctx.claim.assert_called_once()
    ctx.check.assert_awaited_once_with("default", "native-id-one", True, 3)
    assert ctx.results == [(IDENT, "completed", "shopping")]


def test_live_mirror_updates_both_snapshots_after_checkoff_without_push(shopping_api, tmp_path, monkeypatch):
    ctx = shopping_api
    monkeypatch.setattr(shopping, "_CHECK", .002)
    monkeypatch.setattr(shopping, "_enabled", lambda _: True)
    before, after = counted_page([VERSIONED, OTHER], 2), counted_page([CHECKED, OTHER], 1)
    ctx.pages(before, before, after, after)
    samples = []
    sink = SimpleNamespace(path=tmp_path / "echo-shopping.json", publish=samples.append,
                           clear=lambda close=False: None)

    async def exercise():
        task = asyncio.create_task(shopping.mirror_shopping(ctx.hass, sink, ctx.worker))
        try:
            while not ctx.ready:
                await asyncio.sleep(.001)
            assert samples[0]["sampled_at"] == ctx.ready[0]["sampled_at"]
            assert set(samples[0]) == {"schema", "sampled_at", "complete", "items"}
            first, second = ctx.ready[0]["tokens"]
            monkeypatch.setattr(bridge, "_completion_request", lambda ident: (first, datetime.now(timezone.utc)))
            ctx.queue.append(IDENT)
            monkeypatch.setattr(bridge, "_completion_queue", lambda: ctx.queue if not ctx.results else [])
            while len(ctx.ready) < 2:
                await asyncio.sleep(.001)
            assert samples[-1]["items"] == ["Corn"] and ctx.ready[-1]["tokens"] == [second]
            assert ctx.results == [(IDENT, "completed", "shopping")]
            ctx.check.assert_awaited_once_with("default", "native-id-one", True, 3)
            ctx.enabled.return_value = False
            monkeypatch.setattr(bridge, "_completion_queue", lambda: None)
            while ctx.ready:
                await asyncio.sleep(.001)
            assert not ctx.worker.tokens
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(asyncio.wait_for(exercise(), timeout=2))


@pytest.mark.parametrize("page, outcome", [
    (counted_page([VERSIONED | {"version": 4}], 1), "stale"),
    (counted_page([VERSIONED | {"itemName": "Green peas"}], 1), "stale"),
    (counted_page([VERSIONED | {"itemId": "replacement"}], 1), "stale"),
    (counted_page([VERSIONED, OTHER | {"itemName": "PEAS"}], 2), "stale"),
    (counted_page([CHECKED], 0), "stale"),
    (counted_page([VERSIONED], 2), "unavailable"),
    (counted_page([VERSIONED], 1, list_id="other"), "unavailable"),
    (counted_page([VERSIONED | {"listId": "other"}], 1), "unavailable"),
    (ValueError("Provider data is private"), "unavailable"),
])
def test_stale_duplicate_edited_and_incomplete_reads_never_claim_or_write(shopping_api, page, outcome):
    ctx = shopping_api
    asyncio.run(ctx.sample(VERSIONED))
    asyncio.run(ctx.submit(page))
    ctx.check.assert_not_awaited()
    ctx.claim.assert_not_called()
    assert ctx.results == [(IDENT, outcome, "shopping")]


@pytest.mark.parametrize("reason", ["revoked", "many", "another-list", "unhealthy", "timeout", "new-session",
                                    "claimed", "changed-at-claim", "revoked-at-claim", "busy", "missing-api"])
def test_lost_authority_before_checkoff(shopping_api, reason):
    ctx = shopping_api
    original = asyncio.run(ctx.sample(VERSIONED))[0]
    if reason == "revoked":
        ctx.enabled.return_value = False
    elif reason == "many":
        ctx.entries.extend(ctx.entries)
    elif reason == "another-list":
        ctx.api.todo_lists.append(SimpleNamespace(list_type="SHOP", id="extra"))
    elif reason == "unhealthy":
        ctx.coordinator.last_update_success = False
    elif reason == "timeout":
        ctx.worker.sample -= timedelta(seconds=131)
    elif reason == "new-session":
        asyncio.run(ctx.worker.clear())
        assert asyncio.run(ctx.sample(VERSIONED))[0] != original
    elif reason == "claimed":
        ctx.claim.return_value = False
    elif reason == "changed-at-claim":
        def changed(*_):
            ctx.entries.clear()
            return True
        ctx.claim.side_effect = changed
    elif reason == "revoked-at-claim":
        def revoke(*_):
            ctx.enabled.return_value = False
            return True
        ctx.claim.side_effect = revoke
    elif reason == "busy":
        asyncio.run(ctx.worker.writes.acquire())
    elif reason == "missing-api":
        del ctx.api.set_todo_list_item_checked_status
    asyncio.run(ctx.submit(counted_page([VERSIONED], 1), supplied=original))
    ctx.check.assert_not_awaited()
    if reason in ("claimed", "busy"):
        assert not ctx.results
    if reason in ("new-session", "timeout"):
        assert ctx.results == [(IDENT, "stale", "shopping")]


@pytest.mark.parametrize("last, outcome", [
    (counted_page([CHECKED], 0), "completed"),
    (counted_page([], 0), "unconfirmed"),
    (counted_page([OTHER | {"itemStatus": "COMPLETE"}], 0), "unconfirmed"),
    (counted_page([VERSIONED], 1), "unconfirmed"),
])
def test_uncertain_response_may_only_be_reconciled_by_reads(shopping_api, last, outcome, monkeypatch, caplog):
    ctx = shopping_api
    monkeypatch.setattr(bridge.asyncio, "sleep", AsyncMock())
    ctx.check.side_effect = TimeoutError("private provider failure")
    asyncio.run(ctx.sample(VERSIONED))
    asyncio.run(ctx.submit(counted_page([VERSIONED], 1), last, last, last))
    ctx.check.assert_awaited_once_with("default", "native-id-one", True, 3)
    assert ctx.results == [(IDENT, outcome, "shopping")]
    assert "private provider failure" not in caplog.text and "native-id" not in caplog.text


@pytest.mark.skipif(not hasattr(os, "geteuid"), reason="Linux private mount")
def test_opt_in_nonreplayable_completion_claim_and_receipt(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    monkeypatch.setattr(bridge, "_EXCHANGE", tmp_path)
    pending = tmp_path / f"shopping-complete-{IDENT}.json"
    pending.write_bytes(request())
    pending.chmod(0o600)
    for name in ("shopping-enabled", "recipe-add-enabled"):
        (tmp_path / name).touch(mode=0o600)
    assert bridge._completion_queue() is None and bridge._recipe_queue() == []
    opt_in = tmp_path / "shopping-complete-enabled"
    opt_in.touch(mode=0o600)
    assert bridge._completion_queue() == [IDENT]
    initial = bridge._completion_request(IDENT)
    pending.write_bytes(request(token="c" * 64))
    assert not bridge._claim_completion(IDENT, initial)
    current = bridge._completion_request(IDENT)
    assert bridge._claim_completion(IDENT, current) and not bridge._claim_completion(IDENT, current)
    assert not bridge._completion_queue()
    bridge._result(IDENT, "completed", "shopping")
    result = tmp_path / f"shopping-result-{IDENT}.json"
    assert json.loads(result.read_bytes()) == {"schema": 1, "id": IDENT, "status": "completed"}
    assert result.stat().st_mode & 0o777 == 0o600
    pending.unlink()
    pending.symlink_to(opt_in)
    with pytest.raises(OSError):
        bridge._completion_request(IDENT)
