from datetime import datetime, timedelta, timezone
import json
import os
from unittest.mock import Mock

import pytest

from flightwall import echo_shopping, grocery_sections as sections
from flightwall.family_cookbook import DESSERTS, _MAINS
from flightwall.render import shopping_ticker_names


def test_store_is_one_private_preference_and_nothing_else(tmp_path):
    assert sections.get_store(None) == sections.get_store(tmp_path) == "walmart"
    assert set(sections.STORES) == {"walmart", "publix", "sams"}
    for value in ("publix", "sams"):
        sections.set_store(tmp_path, value)
        assert sections.get_store(str(tmp_path)) == value
    path, = tmp_path.iterdir()
    assert path.is_file() and json.loads(path.read_text()) == {"store": "sams"}
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0
    for invalid in ("../publix", "unknown", {}, [], None):
        with pytest.raises(ValueError):
            sections.set_store(tmp_path, invalid)
        assert sections.get_store(tmp_path) == "sams"
    for corrupt in ('{"store":"unknown"}', "null", '{"store":[]}', "{", "x" * 512):
        path.write_text(corrupt)
        assert sections.get_store(tmp_path) == "walmart"


@pytest.mark.parametrize(("item", "section"), [
    ("1 ½ lb of boneless skinless chicken thighs", "Meat & poultry"),
    ("2 lb fresh salmon fillets", "Seafood"),
    ("2 cans of tuna", "Pantry"),
    ("1 (14.5-oz) can diced tomatoes", "Pantry"),
    ("1/2 cup low-sodium chicken broth", "Pantry"),
    ("Boar’s Head oven-roasted turkey", "Publix Deli"),
    ("Publix rotisserie chicken", "Publix Deli"),
    ("Chicken salad", "Publix Deli"),
    ("frozen chicken breasts", "Frozen foods"),
    ("Birds Eye broccoli florets", "Frozen foods"),
    ("Ben & Jerry's vanilla ice cream", "Frozen foods"),
    ("3 cups fresh blueberries", "Produce"),
    ("Optional: 3 jalapeños, minced", "Produce"),
    ("1 tsp garlic powder", "Pantry"),
    ("4 garlic cloves, minced", "Produce"),
    ("16 slider rolls", "Publix Bakery & bread"),
    ("Great Value flour tortillas", "Publix Bakery & bread"),
    ("Purina chicken dog food", "Pets"),
    ("tortilla chips", "Snacks & candy"),
    ("1 pkg chocolate chips", "Pantry"),
    ("Chobani strawberry yogurt", "Dairy, eggs & refrigerated"),
    ("2% milk", "Dairy, eggs & refrigerated"),
    ("1 cup unsalted butter", "Dairy, eggs & refrigerated"),
    ("1 cup peanut butter", "Pantry"),
    ("12 cans of Coca-Cola", "Beverages"),
    ("Bounty paper towels", "Household & cleaning"),
    ("Dawn lemon dish soap", "Household & cleaning"),
    ("baby wipes", "Baby"),
    ("baby spinach", "Produce"),
    ("Crest toothpaste", "Health & personal care"),
    ("hambone widget", "Other"),
])
def test_sections_for_quantities_phrases_and_brands(item, section):
    row = {"id": "a", "name": item, "source": "alexa"}
    assert sections.group_items([row], "publix") == [{"name": section, "items": [row]}]


def test_grouping_stable_in_department_preserves_duplicate_ids_and_source_metadata():
    rows = [{"name": name, "id": i, "checked": False}
            for i, name in enumerate(("paper towels", "shrimp", "apples", "ham",
                                      "apples", "milk", "pub sub", "novelty item"))]
    original = [dict(row) for row in rows]
    results = {store: sections.group_items(rows, store) for store in sections.STORES}
    assert [results[k][0]["name"] for k in ("walmart", "publix", "sams")] == [
        "Produce", "Publix Deli", "Paper goods & household"]
    for groups in results.values():
        assert all(group["items"] for group in groups)
        assert groups[-1]["name"] == "Other"
        assert len({group["name"] for group in groups}) == len(groups)
        flat = [row for group in groups for row in group["items"]]
        assert sorted(flat, key=lambda row: row["id"]) == original
        assert [row["id"] for row in flat if row["name"] == "apples"] == [2, 4]
    assert rows == original
    assert sections.group_items(rows, "unknown") == results["walmart"]
    assert sections.group_items([], "sams") == []


def test_offline_cookbook_ingredients_are_covered():
    rows = [{"name": name} for name in {line for meal in (*_MAINS, *DESSERTS)
                                         for line in meal.ingredients}]
    groups = sections.group_items(rows, "walmart")
    assert sum(len(group["items"]) for group in groups) == len(rows)
    assert not [row["name"] for group in groups if group["name"] == "Other" for row in group["items"]]


def test_ticker_native_priority_local_fallback_permissions_and_cache(tmp_path, monkeypatch):
    now = datetime.now(timezone.utc)
    snapshot = Mock(return_value=(now, ["Ham", "Apples"], True))
    read_store = Mock(wraps=sections.get_store)
    group = Mock(wraps=sections.group_items)
    monkeypatch.setattr(echo_shopping, "_snapshot", snapshot)
    monkeypatch.setattr(sections, "get_store", read_store)
    monkeypatch.setattr(sections, "group_items", group)
    ticker = echo_shopping.EchoShopping(tmp_path)
    local = [{"name": "paper towels", "id": 1}, {"name": "HAM"}, {"name": "pears", "id": 2}]

    def frame(tick, permitted=True):
        state = {"shopping_list": {"items": local, "enabled": True, "visible": True}}
        ticker.add_to_ticker(state, tick, now + timedelta(seconds=tick), permitted=permitted)
        return state

    assert shopping_ticker_names(frame(0)) == ["APPLES", "PEARS", "HAM", "PAPER TOWELS"]
    local[0] = {"name": "paper towels", "id": 99}
    sections.set_store(tmp_path, "sams")
    assert frame(0.5)["shopping_list"]["items"][-1] == local[0]
    assert snapshot.call_count == read_store.call_count == group.call_count == 1
    assert shopping_ticker_names(frame(1)) == ["PAPER TOWELS", "APPLES", "PEARS", "HAM"]
    assert snapshot.call_count == read_store.call_count == group.call_count == 2
    assert frame(1.1, permitted=False)["shopping_list"]["items"] is local
    assert ticker.sample is None and ticker._ticker_key is None
    snapshot.return_value = None
    assert shopping_ticker_names(frame(1.2)) == ["PAPER TOWELS", "PEARS", "HAM"]
    snapshot.return_value = now, ["old carrots"], False
    assert shopping_ticker_names(frame(129.5))[1] == "OLD CARROTS"
    assert shopping_ticker_names(frame(130)) == ["PAPER TOWELS", "PEARS", "HAM"]
    assert [row["name"] for row in local] == ["paper towels", "HAM", "pears"]


def test_ticker_keep_existing_native_cutoff_when_grouping(tmp_path, monkeypatch):
    now = datetime.now(timezone.utc)
    native = [f"Rice {i}" for i in range(100)]
    monkeypatch.setattr(echo_shopping, "_snapshot", lambda *args: (now, native, False))
    state = {"shopping_list": {"items": [{"name": "Apples"}]}}
    echo_shopping.EchoShopping(tmp_path).add_to_ticker(state, 0, now, permitted=True)
    assert shopping_ticker_names(state) == [name.upper() for name in native]
    assert len(state["shopping_list"]["items"]) == 101
