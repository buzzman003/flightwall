"""Shared ingredient submissions never need a real Alexa account or email."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import Mock

import pytest

from flightwall.config import private_json
from flightwall import recipe_shopping


@pytest.fixture
def checklist(tmp_path):
    board = recipe_shopping.RecipeShopping(tmp_path, lambda: True, Mock(return_value="scheduled"))
    board.exchange.mkdir(mode=0o700)
    for name in ("shopping-enabled", "recipe-add-enabled"):
        (board.exchange / name).touch(mode=0o600)
    sample = {"schema": 1, "sampled_at": datetime.now(timezone.utc).isoformat()}
    private_json(board.exchange / "recipe-ready.json", sample)
    private_json(board.exchange / "echo-shopping.json", sample | {"complete": True, "items": []})
    return board


def menu(days=0, option=1):
    day = datetime.now(timezone.utc).date() + timedelta(days=days)
    return {"date": day.isoformat(), "generation": "a" * 24, "option": option}


def jobs(board):
    requests = (json.loads(path.read_text(encoding="utf-8"))
                for path in board.exchange.glob("recipe-add-*.json"))
    return {job["item"]: job["id"] for job in requests}


def finish(board, item, status):
    token = jobs(board)[item]
    private_json(board.exchange / f"recipe-result-{token}.json",
                 {"schema": 1, "id": token, "status": status})


@pytest.mark.parametrize("invalid", [
    None, 1, "0", True, [], {"index": 1}, (0, 1), [0, False], [0, -1], [0, 21],
    [0, 1.0], [0, 0], [0, {}], [0, [1]], list(range(21)),
])
def test_invalid_batch_is_rejected_as_a_whole(checklist, invalid):
    with pytest.raises(ValueError):
        checklist.checklist(menu(), [f"Item {i}" for i in range(21)], "ingredients", invalid)
    assert not checklist.path.exists() and not jobs(checklist)


@pytest.mark.parametrize("malformed", [None, "", "  ", "x" * 181, "hidden\u202etext"])
def test_invalid_last_item_cannot_submit_first_item(checklist, malformed):
    with pytest.raises(ValueError):
        checklist.checklist(menu(), ["limes", malformed], "ingredients", [0, 1])
    assert not checklist.path.exists() and not jobs(checklist)


def test_twenty_items_are_precommitted_once_and_shared_across_devices(checklist, monkeypatch):
    items = [f"Ingredient {i}" for i in range(20)]
    indices = list(range(len(items)))
    writes = []

    def capture(path, data):
        writes.append(path)
        if path != checklist.path:
            row, = checklist._load().values()
            assert len(row["items"]) == len(items)
        private_json(path, data)

    monkeypatch.setattr(recipe_shopping, "private_json", capture)

    def submit(indices):
        return checklist.checklist(menu(6), items, "ingredients", indices)

    with ThreadPoolExecutor(max_workers=2) as devices:
        responses = list(devices.map(submit, (indices, indices[::-1])))
    assert all(response["items"] == ["pending"] * 20 for response in responses)
    assert writes[0] == checklist.path and len(writes) == 21
    assert set(jobs(checklist)) == set(items)
    assert "Ingredient" not in checklist.path.read_text(encoding="utf-8")
    assert not checklist.schedule.called


def test_bulk_and_single_requests_share_receipts_only_retrying_definite_failures(checklist):
    items = ["lemons", "eggs", "milk", "apples", "pasta", "butter"]
    board = menu(6)
    checklist.checklist(board, items, "ingredient", 0)
    checklist.checklist(board, items, "ingredients", [0, 1, 2, 3, 4])
    assert len(list(checklist.exchange.glob("recipe-add-*.json"))) == 5
    before = jobs(checklist)
    for item, status in zip(items, ["added", "existing", "unconfirmed", "unavailable"]):
        finish(checklist, item, status)
    checklist.poll()
    checklist.poll()
    checklist.schedule.assert_called_once_with("lemons")
    assert checklist.checklist(board, items)["items"] == [
        "added", "existing", "unconfirmed", "unavailable", "pending", None]
    checklist.checklist(board, items, "ingredients", [5, 4, 3, 2, 1, 0])
    assert set(jobs(checklist)) == {"apples", "pasta", "butter"}
    assert jobs(checklist)["pasta"] == before["pasta"]
    assert jobs(checklist)["apples"] != before["apples"]
    assert checklist.checklist(menu(5), items)["items"] == [None] * 6


def test_equivalent_ingredient_lines_share_one_uncertain_write(checklist):
    items = ["  2  CUPS Flour", "2 cups ＦLOUR", "1 cup flour"]
    state = checklist.checklist(menu(), items, "ingredients", [0, 1, 2])
    assert state["items"] == ["pending"] * 3
    assert set(jobs(checklist)) == {"2 CUPS Flour", "1 cup flour"}
    finish(checklist, "2 CUPS Flour", "unconfirmed")
    checklist.poll()
    state = checklist.checklist(menu(), items, "ingredient", 1)
    assert state["items"] == ["unconfirmed", "unconfirmed", "pending"]
    assert set(jobs(checklist)) == {"1 cup flour"}


def test_no_queue_while_offline_or_gathered(checklist):
    items = ["apples", "milk"]
    checklist.checklist(menu(), items, "gathered")
    assert checklist.checklist(menu(), items, "ingredients", [0, 1])["gathered"]
    checklist.checklist(menu(), items, "reopen")
    (checklist.exchange / "recipe-ready.json").unlink()
    assert not checklist.checklist(menu(), items, "ingredients", [0, 1])["ready"]
    assert not jobs(checklist) and not checklist.schedule.called


def test_partial_publish_survives_restart_and_protects_claimed_write(checklist, monkeypatch):
    items = ["milk", "limes", "sugar"]

    def interrupted(path, data):
        if data.get("item") == "limes":
            raise OSError("write interrupted")
        private_json(path, data)

    with monkeypatch.context() as local:
        local.setattr(recipe_shopping, "private_json", interrupted)
        with pytest.raises(OSError):
            checklist.checklist(menu(), items, "ingredients", [0, 1, 2])
    assert set(jobs(checklist)) == {"milk"}
    (checklist.exchange / f"recipe-claim-{jobs(checklist)['milk']}").touch(mode=0o600)
    rows = checklist._load()
    for entry in next(iter(rows.values()))["items"].values():
        entry["at"] = (datetime.now(timezone.utc) - timedelta(minutes=4)).isoformat()
    private_json(checklist.path, rows)
    restarted = recipe_shopping.RecipeShopping(checklist.directory, lambda: True, checklist.schedule)
    restarted.poll()
    assert restarted.checklist(menu(), items)["items"] == ["unconfirmed", "unavailable", "unavailable"]
    restarted.checklist(menu(), items, "ingredients", [0, 1, 2])
    assert set(jobs(restarted)) == {"limes", "sugar"}
    assert not checklist.schedule.called


def test_weekly_planning_retains_legacy_rows_and_favorites_then_prunes(checklist):
    now = datetime.now(timezone.utc)
    # Four suggestions plus two saved recipes per day exceeds the former 32-row limit.
    for day in range(7):
        for option in range(1, 7):
            checklist.checklist(menu(day, option), ["peas"], "gathered")
    rows = checklist._load()
    assert len(rows) == 42
    for row in rows.values():
        row.pop("updated")
        row["started"] = (now - timedelta(days=6)).isoformat()
    old = menu(-5)
    old_key = f"{old['date']}/{old['generation']}/{old['option']}"
    expired = (now - timedelta(days=11)).isoformat()
    rows[old_key] = {"started": expired, "gathered": True, "items": {}}
    next(iter(rows.values()))["started"] = expired  # Today/future still retained.
    private_json(checklist.path, rows)
    checklist.poll()
    assert len(checklist._load()) == 42
    assert not checklist.checklist(old, ["peas"])["gathered"]
    assert checklist.checklist(menu(6, 6), ["peas"])["gathered"]
