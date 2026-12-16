"""Two-way shopping with synthetic Home Assistant files and a private test outbox."""
from datetime import datetime, timezone
import json

import pytest

from flightwall.config import private_json
from test_family_companion import phone, groceries, change
from test_recipe_mail import SETTINGS


def publish(exchange, names, tokens, complete=True):
    stamp = {"schema": 1, "sampled_at": datetime.now(timezone.utc).isoformat()}
    private_json(exchange / "echo-shopping.json", stamp | {"complete": complete, "items": names})
    private_json(exchange / "shopping-ready.json", stamp | {"tokens": tokens})


@pytest.fixture
def bridge(phone, groceries):
    exchange, _ = groceries
    phone.router.companion.callbacks["companion_groceries"] = phone.runtime.groceries.view
    (exchange / "shopping-complete-enabled").touch(mode=0o600)
    publish(exchange, ["milk", "eggs"], ["a" * 64, "b" * 64])
    return exchange


def first(phone):
    return phone("groceries").value()["sections"][0]["items"][0]


def test_paired_shopping_check_off_confirmation_and_reverse_sync(phone, bridge):
    assert phone("groceries", Cookie="").status == 401
    assert phone("groceries", {"store": "publix", "save": True}).status == 200
    assert phone("groceries").value()["store"] == "publix"
    phone.runtime._shopping_edit("add", {"item": "milk"})
    milk = first(phone)
    assert milk["name"].lower() == "milk" and milk["source"] == "both"
    assert "a" * 64 not in str(milk)
    check = {"store": "publix", "check": milk["id"]}
    for _ in range(2):
        assert phone("groceries", check).status == 200
    assert first(phone)["pending"]
    job, = bridge.glob("shopping-complete-*.json")
    data = json.loads(job.read_text())
    assert data["token"] == "a" * 64
    publish(bridge, ["eggs"], ["b" * 64])
    private_json(bridge / f"shopping-result-{data['id']}.json",
                 {"schema": 1, "id": data["id"], "status": "completed"})
    phone.runtime.groceries.poll()
    assert not job.exists() and first(phone)["name"] == "eggs"
    publish(bridge, [], [])
    assert not phone("groceries").value()["sections"]
    assert phone("groceries", check).status == 400


def test_version_changes_partial_lists_and_guest_mode_block_writes(phone, bridge):
    check = {"store": "sams", "check": first(phone)["id"]}
    assert phone("groceries", check | {"name": "eggs"}).status == 400
    publish(bridge, ["milk"], ["c" * 64])
    assert phone("groceries", check).status == 400
    publish(bridge, ["milk"], ["a" * 64], complete=False)
    assert not first(phone)["id"] and phone("groceries", check).status == 400
    phone.runtime.config.update({"guest_mode": True})
    assert phone("groceries", check).status == 403
    assert not list(bridge.glob("shopping-complete-*.json"))


def test_closed_menu_still_allows_inventory_only(phone, bridge):
    phone.router.companion.callbacks["companion_dinner_options"] = lambda *a, **kw: {"status": "closed"}
    pantry = phone("state").value()["pantry"]
    payload = change("pantry", checks=[["rice", False]], revision=pantry["revision"])
    assert phone("apply", payload).status == 200
    assert phone("state").value()["pantry"]["items"]["rice"] == "need"
    assert not list(bridge.glob("recipe-add-*.json")) and not list(bridge.glob("shopping-complete-*.json"))


def test_send_to_tv_includes_only_requested_groceries_with_full_recipe(phone, bridge, groceries):
    _, menu = groceries
    private_json(phone.runtime.recipe_mail.credentials, SETTINGS)
    phone("groceries", {"store": "publix", "save": True})
    ingredients = phone("recipe", menu).value()["ingredients"]
    assert phone("apply", change("ingredients", **menu, index=[1])).status == 200
    assert phone("apply", change("option", **menu)).status == 200
    msg, = json.loads(phone.runtime.recipe_mail.outbox.read_text(encoding="utf-8")).values()
    shopping, full = msg["body"].split("\nIngredients\n")
    assert "Publix" in shopping and "Shopping for this recipe" in shopping
    assert ingredients[1] in shopping and ingredients[0] not in shopping
    assert "Directions" in full and all(line in full for line in ingredients)


def test_alexa_checkoff_updates_pantry_and_count_then_readd_takes_precedence(phone, bridge):
    runtime = phone.runtime
    runtime._sample_alexa_pantry()
    state = phone("state").value()
    assert state["alexaShoppingCount"] == 2 and state["pantry"]["items"]["milk"] == "list"
    publish(bridge, ["eggs"], ["b" * 64])
    before = json.loads((bridge / "echo-shopping.json").read_text())
    file = bridge / "shopping-purchases.json"
    receipt = {"id": "3" * 32, "name": "milk"}
    private_json(file, {"schema": 1, "sampled_at": before["sampled_at"], "items": [receipt]})
    runtime._sample_alexa_pantry()
    state = phone("state").value()
    assert state["alexaShoppingCount"] == 1 and state["pantry"]["items"]["milk"] == "have"
    rev = state["pantry"]["revision"]
    runtime._sample_alexa_pantry()
    assert phone("state").value()["pantry"]["revision"] == rev
    publish(bridge, ["milk", "eggs"], ["c" * 64, "b" * 64])
    runtime._sample_alexa_pantry()
    assert phone("state").value()["pantry"]["items"]["milk"] == "list"
    publish(bridge, [], [])
    runtime._sample_alexa_pantry()
    state = phone("state").value()
    assert state["alexaShoppingCount"] == 0 and state["pantry"]["items"]["milk"] == "removed"
    assert not list(bridge.glob("recipe-add-*.json"))


def test_local_checkoff_but_not_remove_records_purchase(phone, bridge):
    phone.runtime._shopping_edit("add", {"item": "rice"})
    phone.runtime._shopping_edit("add", {"item": "salt"})
    rows = [row for group in phone("groceries").value()["sections"] for row in group["items"]]
    rice = next(row for row in rows if row["name"] == "rice")
    assert phone("groceries", {"store": "walmart", "check": rice["id"]}).status == 200
    phone.runtime._shopping_edit("remove", {"item": "salt"})
    items = phone("state").value()["pantry"]["items"]
    assert items["rice"] == "have" and items["salt"] == "removed"


@pytest.mark.parametrize("case", ["opted-out", "stale", "partial", "wrong-id", "extra-field"])
def test_bad_purchase_evidence_never_creates_inventory(phone, bridge, case):
    publish(bridge, [], [], complete=case != "partial")
    stamp = json.loads((bridge / "echo-shopping.json").read_text())["sampled_at"]
    receipt = {"id": "c" * 32, "name": "eggs"}
    if case == "opted-out":
        (bridge / "shopping-complete-enabled").unlink()
    if case == "wrong-id":
        receipt["id"] = "bad"
    if case == "extra-field":
        receipt["raw"] = "unsupported"
    if case == "stale":
        stamp = "2020-01-01T10:00:00Z"
    private_json(bridge / "shopping-purchases.json", {"schema": 1, "sampled_at": stamp, "items": [receipt]})
    phone.runtime._sample_alexa_pantry()
    assert "eggs" not in phone("state").value()["pantry"]["items"]
