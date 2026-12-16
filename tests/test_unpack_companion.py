"""Paired synthetic confirmations. No transcription, provider calls or real list."""
import json

import pytest

from test_family_companion import phone, groceries
from test_family_groceries import bridge, publish

TEXT = "I bought steak, chicken, grapes and mushrooms."


@pytest.fixture
def unpack(phone, bridge):
    phone.router.companion.callbacks["companion_unpack"] = phone.runtime.groceries.unpack
    phone.runtime._shopping_edit("add", {"item": "grapes"})
    publish(bridge, ["2 lb steak", "chicken", "chicken stock", "Greek yogurt"], list(c * 64 for c in "abcd"))
    phone.runtime._sample_alexa_pantry()

    def review(text=TEXT):
        response = phone("unpack", {"text": text})
        assert response.status == 200
        return {item["name"]: item for item in response.value()["items"]}
    return review


def test_unpack_multi_purchase_selects_only_equivalent_list_items(phone, unpack, bridge):
    pantry = phone.router.companion.pantry
    prior = pantry.path.read_bytes()
    rows = unpack()
    assert list(rows) == ["steak", "chicken", "grapes", "mushrooms"]
    assert rows["steak"]["label"] == "2 lb steak"
    assert rows["chicken"]["source"] == "alexa" and rows["grapes"]["source"] == "local"
    assert not rows["mushrooms"]["check"]
    assert pantry.path.read_bytes() == prior and not list(bridge.glob("shopping-complete-*.json"))
    checks = [row["check"] for row in rows.values() if row["check"]]
    body = {"text": TEXT, "save": True, "items": list(rows), "checks": checks}
    success = phone("unpack", body).value()
    assert success["local"] == 1 and success["queued"] == 2 and success["missed"] == 0
    assert not phone.runtime.shopping_list.get_items()
    assert {json.loads(p.read_text())["token"] for p in bridge.glob("shopping-complete-*.json")} == {"a"*64, "b"*64}
    assert phone("unpack", body).status == 400  # An old confirmation never replays jobs.
    publish(bridge, ["chicken stock", "Greek yogurt"], ["c" * 64, "d" * 64])
    phone.runtime._sample_alexa_pantry()
    items = phone("state").value()["pantry"]["items"]
    assert all(items[name] == "have" for name in rows)
    assert not list(bridge.glob("recipe-add-*.json"))
    assert TEXT not in pantry.path.read_text()


def test_unpack_stale_tampered_or_unpaired_cannot_apply(phone, unpack, bridge):
    key = unpack()["steak"]["check"]
    body = {"text": TEXT, "save": True, "items": ["steak"], "checks": [key]}
    assert phone("unpack", body, Cookie="").status == 401
    assert phone("unpack", body, Origin="https://wrong.invalid").status == 403
    for invalid in ({"checks": [key, key]}, {"save": False}, {"items": ["prescription"]},
                    {"checks": ["c" * 64]}, {"items": ["chicken"]}, {"extra": True}, {"items": []}):
        assert phone("unpack", body | invalid).status == 400
    publish(bridge, ["2 lb steak"], ["e" * 64])
    assert phone("unpack", body).status == 400
    phone.runtime.config.update({"guest_mode": True})
    assert phone("unpack", body).status == 403
    assert not list(bridge.glob("shopping-complete-*.json"))


def test_unpack_unlisted_offline_and_partial(phone, bridge, unpack):
    (bridge / "echo-shopping.json").unlink()
    text = "Add chicken and steak to the pantry. Add Greek yogurt to the pantry."
    rows = unpack(text)
    assert len(rows) == 3 and all(not entry["check"] for entry in rows.values())
    assert phone("unpack", {"text": text, "save": True, "items": ["steak"], "checks": []}).value()["saved"]
    pantry = json.loads(phone.router.companion.pantry.path.read_text())
    assert pantry["items"]["steak"][0] == "have" and pantry["items"]["chicken"][0] == "list"
    assert not list(bridge.glob("shopping-complete-*.json"))


def test_unpack_ambiguous_matches_ignored(phone, bridge, unpack):
    publish(bridge, ["mushrooms", "2 cups mushrooms"], ["f"*64, "d"*64])
    rows = unpack("Add mushrooms to the pantry.")
    assert not rows["mushrooms"]["check"]
    assert not unpack("Don't add grapes to the pantry")
    assert not list(bridge.glob("shopping-complete-*.json"))


def test_skip_full_page_then_unpack_lettuce(phone, bridge, unpack):
    from test_family_companion import change
    def current():
        return phone("state").value()["pantry"]
    initial = current()
    skipped = ["lettuce"] + [key for key in initial["due"] if key != "lettuce"][:4]
    untouched = phone("groceries").value()
    request = change("pantry", checks=[], skipped=skipped, revision=initial["revision"])
    assert phone("apply", request).value()["saved"]
    after = current()
    assert all(after["items"][key] == "unknown" and key not in after["due"] for key in skipped)
    assert after["checked"] == initial["checked"]
    assert phone("apply", request).status == 400
    page = after["due"][:10]
    assert phone("apply", change("pantry", checks=[[page[0], False], [page[1], True]],
                                 skipped=page[2:], revision=after["revision"])).status == 200
    assert not set(page).intersection(current()["due"])
    assert phone("groceries").value() == untouched
    text = "add lettuce to the pantry"
    assert list(unpack(text)) == ["lettuce"]
    assert current()["items"]["lettuce"] == "unknown"
    assert phone("unpack", {"text": text, "save": True, "items": ["lettuce"], "checks": []}).value()["saved"]
    assert current()["items"]["lettuce"] == "have"
    assert phone("groceries").value() == untouched
    assert not list(bridge.glob("shopping-complete-*.json"))
    assert not list(bridge.glob("recipe-add-*.json"))
