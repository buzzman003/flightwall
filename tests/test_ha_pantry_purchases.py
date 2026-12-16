"""The Echo bridge must never count disappearance alone as a purchase."""

import asyncio
from datetime import datetime, timedelta, timezone
import json
import re
from types import SimpleNamespace

import pytest

from integrations.home_assistant.custom_components.flightwall_echo import shopping
from test_echo_shopping import counted_page, paged_api
from test_ha_shopping_completion import CHECKED, OTHER, VERSIONED, shopping_api


@pytest.fixture
def ctx(shopping_api):
    ctx = shopping_api
    assert ctx.worker.purchases.path.name == "shopping-purchases.json"
    ctx.receipts = []
    ctx.worker.purchases = SimpleNamespace(publish=ctx.receipts.append,
                                          clear=lambda close=False: ctx.receipts.clear())
    return ctx


async def refresh(ctx, *items, partial=False):
    open_count = sum(item["itemStatus"] == "ACTIVE" for item in items)
    response = counted_page(list(items), open_count + int(partial), cursor=None if partial else "history")
    api, calls = paged_api(response)
    ctx.api._todo_handler = api._todo_handler
    watched, rows = ctx.worker.watch(), []
    names, complete = await shopping._read_items(ctx.api, "default", active=rows, watched=watched)
    assert len(calls) == 1
    payload = {"schema": 1, "sampled_at": datetime.now(timezone.utc).isoformat(),
               "complete": complete, "items": names}
    await ctx.worker.publish(ctx.api, "default", payload, rows, watched)
    if not ctx.receipts:
        return None
    sample = ctx.receipts[-1]
    assert sample["sampled_at"] == payload["sampled_at"] == ctx.ready[-1]["sampled_at"]
    assert set(sample) == {"schema", "sampled_at", "items"} and sample["schema"] == 1
    assert "native-id" not in json.dumps(sample)
    return sample["items"]


def test_echo_only_fresh_individual_transition_committed_before_open_list(ctx, monkeypatch, tmp_path):
    monkeypatch.setattr(shopping, "_CHECK", .002)
    monkeypatch.setattr(shopping, "_REFRESH", .002)
    monkeypatch.setattr(shopping, "_MIN_READ_INTERVAL", .002)
    monkeypatch.setattr(shopping, "_enabled", lambda _: True)
    old = OTHER | {"itemId": "past", "itemStatus": "COMPLETE"}
    before = counted_page([old, OTHER, VERSIONED], 2, cursor="history")
    after = counted_page([CHECKED, OTHER, old], 1, cursor="history")
    ctx.pages(before, after, after)
    results = []
    sink = SimpleNamespace(path=tmp_path / "echo-shopping.json", clear=lambda close=False: None,
                           publish=lambda payload: results.append((payload, ctx.receipts[-1])))

    async def case():
        task = asyncio.create_task(shopping.mirror_shopping(ctx.hass, sink, ctx.worker))
        try:
            while len(results) < 3:
                await asyncio.sleep(.001)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(asyncio.wait_for(case(), timeout=2))
    assert all(snapshot["sampled_at"] == receipt["sampled_at"] for snapshot, receipt in results)
    assert results[0][1]["items"] == []
    assert results[1][1]["items"] == results[2][1]["items"]
    assert results[1][0]["items"] == ["Corn"]
    item, = results[1][1]["items"]
    assert set(item) == {"id", "name"} and item["name"] == "Peas"
    assert re.fullmatch("[0-9a-f]{32}", item["id"])
    assert ctx.receipts == []
    ctx.check.assert_not_awaited()


@pytest.mark.parametrize("after", [
    [OTHER],
    [CHECKED, OTHER | {"itemStatus": "COMPLETE", "version": 11}],
    [CHECKED],
    [CHECKED | {"itemId": "different"}, OTHER],
    [CHECKED | {"itemName": "Beans"}, OTHER],
    [CHECKED | {"version": 3}, OTHER],
    [CHECKED | {"version": 5}, OTHER],
    [CHECKED | {"version": True}, OTHER],
    [CHECKED, OTHER, VERSIONED | {"itemId": "replacement", "itemName": "PEAS"}],
])
def test_bulk_delete_readd_and_inconclusive_changes_are_skipped(ctx, after):
    asyncio.run(ctx.sample(VERSIONED, OTHER))
    assert asyncio.run(refresh(ctx, *after)) == []
    ctx.check.assert_not_awaited()


@pytest.mark.parametrize("condition", ["expired", "ambiguous", "partial", "opt-out", "account", "restart"])
def test_purchase_proof_requires_two_healthy_authorized_samples(ctx, condition):
    other = OTHER | {"itemName": "ＰＥＡＳ"} if condition == "ambiguous" else OTHER
    asyncio.run(ctx.sample(VERSIONED, other))
    if condition == "expired":
        ctx.worker.sample -= timedelta(seconds=131)
    elif condition == "partial":
        assert asyncio.run(refresh(ctx, CHECKED, other, partial=True)) is None
    elif condition == "opt-out":
        ctx.enabled.return_value = False
    elif condition == "account":
        ctx.entries.clear()
    elif condition == "restart":
        asyncio.run(ctx.worker.clear())
        assert asyncio.run(ctx.worker.poll(ctx.api, "default"))
    result = asyncio.run(refresh(ctx, CHECKED, other))
    assert result == (None if condition in {"opt-out", "account"} else [])
    ctx.check.assert_not_awaited()


@pytest.mark.parametrize("proof", [[CHECKED, OTHER], [OTHER]])
def test_companion_receipt_survives_checked_history_disappearing(ctx, proof):
    asyncio.run(ctx.sample(VERSIONED, OTHER))
    assert asyncio.run(ctx.submit(counted_page([VERSIONED, OTHER], 2),
                                  counted_page(proof, 1, cursor="history")))
    ctx.check.assert_awaited_once_with("default", "native-id-one", True, 3)
    item, = asyncio.run(refresh(ctx, OTHER))
    assert item["name"] == "Peas"
    assert asyncio.run(refresh(ctx, CHECKED, OTHER)) == [item]


def test_several_proven_purchases_persist_without_new_ids_and_drop_when_readded(ctx):
    third = OTHER | {"itemId": "third", "itemName": "Jam"}
    corn = OTHER | {"itemStatus": "COMPLETE", "version": 11}
    asyncio.run(ctx.sample(VERSIONED, OTHER, third))
    pair = asyncio.run(refresh(ctx, CHECKED, corn, third))
    assert [item["name"] for item in pair] == ["Peas", "Corn"]
    assert len({item["id"] for item in pair}) == 2
    assert asyncio.run(refresh(ctx, third)) == pair
    readded = VERSIONED | {"itemName": "ＰＥＡＳ", "itemId": "new-id"}
    assert asyncio.run(refresh(ctx, readded, third)) == pair[1:]
    stamp, event = ctx.worker.recent["corn"]
    ctx.worker.recent["corn"] = (stamp - timedelta(seconds=121), event)
    assert asyncio.run(refresh(ctx, third)) == []
    ctx.check.assert_not_awaited()


def test_individual_taps_until_empty_retain_stable_receipts_for_one_short_window(ctx):
    asyncio.run(ctx.sample(VERSIONED, OTHER))
    assert asyncio.run(ctx.submit(counted_page([VERSIONED, OTHER], 2), counted_page([OTHER], 1)))
    first, = asyncio.run(refresh(ctx, OTHER))
    ctx.queue.clear()
    assert asyncio.run(ctx.submit(counted_page([OTHER], 1), counted_page([], 0)))
    pair = asyncio.run(refresh(ctx))
    assert pair[0] == first and [item["name"] for item in pair] == ["Peas", "Corn"]
    assert ctx.check.await_count == 2
    asyncio.run(ctx.worker.clear())
    assert not ctx.worker.recent and not ctx.receipts
