"""Check the numbered family picks through the authenticated, local phone API."""
from datetime import date
import json

import pytest

from flightwall.config import private_json
from flightwall.family_cookbook import family_recipes
from test_family_companion import change, groceries, join, phone


def reference(board, field):
    row = board[field]
    return dict(option=row["number"], generation=row["generation"], date=board["menuDate"])


def test_leftover_pick_is_shared_dated_and_bound_to_the_exact_recipe(phone, groceries, monkeypatch):
    # Keep the turkey recipe out of slots 1–3 regardless of the calendar day.
    monkeypatch.setattr("flightwall.dinner_options.family_recipes", lambda _: family_recipes(date(2026, 12, 16)))
    exchange, _ = groceries
    initial = phone("state", {"menu": "tomorrow"}).value()
    assert len(initial["options"]) == 4 and initial["favoritePick"] is None
    assert initial["leftoverPick"]["number"] == 6
    pantry = phone.router.companion.pantry
    today = date.fromisoformat(initial["today"])
    pantry.made("d" * 24, ["2 cups turkey"], today, True)
    board = phone("state", {"menu": "tomorrow", "images": True}).value()
    tile = board["leftoverPick"]
    assert "turkey" in tile["title"].lower()
    assert not {"ingredients", "steps"} & tile.keys()
    body = reference(board, "leftoverPick")
    assert body["generation"] != board["generation"]
    recipe = phone("recipe", body).value()
    assert recipe["key"] == tile["key"] and recipe["ingredients"] and recipe["steps"]
    assert not phone.runtime.personal.list_items()
    for invalid in (body | {"option": 5}, body | {"generation": board["generation"]},
                    body | {"date": board["dates"][2]}, body | {"generation": "a" * 24},
                    body | {"steps": []}):
        assert phone("recipe", invalid).status == 400
        assert phone("apply", change("ingredient", **invalid, index=0)).status == 400
    assert not list(exchange.glob("recipe-add-*.json"))
    assert phone("apply", change("plan", **body, expected=None, target=body["date"])).status == 200
    assert phone("apply", change("gathered", **body)).value()["shopping"]["gathered"]
    join(phone, "chris", device="tablet")
    other = phone("state", {"menu": "tomorrow"}).value()
    assert reference(other, "leftoverPick") == body
    assert other["library"]["week"][body["date"]]["key"] == recipe["key"]
    saved = dict(saved=recipe["key"], date=body["date"])
    assert phone("recipe", saved).value()["shopping"]["gathered"]
    pantry.made("e" * 24, ["1 lb chicken"], today, True)
    assert phone("recipe", body).status == 400
    assert phone("apply", change("option", **body)).status == 400
    assert phone("recipe", saved).value()["steps"] == recipe["steps"]
    assert not phone.runtime.recipe_mail.outbox.exists()


@pytest.mark.parametrize("number", [1, 4])
def test_favorite_pick_can_be_a_main_or_a_dessert_and_expires_on_removal(phone, groceries, number):
    _, source = groceries
    phone("apply", change("favorite", **(source | {"option": number}), value=True))
    join(phone, "chris", device="tablet")
    state = phone("state", {"menu": "tomorrow"}).value()
    menu = phone("state", {"menu": state["dates"][3]}).value()
    pick = menu["favoritePick"]
    assert pick["number"] == 5
    assert bool(pick.get("dessert")) == (number == 4)
    body = reference(menu, "favoritePick")
    assert phone("recipe", body).value()["key"] == pick["key"]
    assert phone("recipe", body | {"generation": menu["generation"]}).status == 400
    plan = phone("apply", change("plan", **body, expected=None, target=body["date"])).value()
    assert plan["library"]["sweets" if number == 4 else "week"][body["date"]]["key"] == pick["key"]
    response = phone("apply", change("favorite", **body, value=False)).value()
    assert response["favoritePick"] is None
    assert phone("recipe", body).status == 400
    assert phone("apply", change("option", **body)).status == 400
    assert not phone.runtime.personal.list_items() and not phone.runtime.recipe_mail.outbox.exists()


def test_daily_pick_and_favorite_use_one_checklist_and_one_receipt(phone, groceries):
    _, daily = groceries
    board = phone.runtime
    private_json(board.recipe_mail.credentials, {"sender": "sender@gmail.com", "recipient": "recipient@example.test",
                                                 "app_password": "syntheticonlyabc"})
    phone("apply", change("favorite", **daily, value=True))
    menu = phone("state", {"menu": daily["date"]}).value()
    body = reference(menu, "favoritePick")
    assert body["option"] == 5
    saved = {"saved": menu["favoritePick"]["key"], "date": daily["date"]}
    assert phone("apply", change("gathered", **body)).value()["shopping"]["gathered"]
    assert phone("recipe", daily).value()["shopping"]["gathered"]
    assert phone("recipe", saved).value()["shopping"]["gathered"]
    for i, ref in enumerate([body, daily, saved]):
        assert phone("apply", change("option", **ref, id=str(i) * 32)).value()["recipe"] == "queued"
    assert len(json.loads(board.recipe_mail.outbox.read_text())) == 1


def test_number_six_confirms_and_reports_one_email_receipt(phone, groceries):
    board = phone.runtime
    private_json(board.recipe_mail.credentials, {"sender": "sender@gmail.com", "recipient": "recipient@example.test",
                                                 "app_password": "syntheticonlyabc"})
    menu = phone("state", {"menu": "tomorrow"}).value()
    body = reference(menu, "leftoverPick")
    assert not board.recipe_mail.outbox.exists()
    for _ in range(2):
        assert phone("apply", change("option", **body)).value()["recipe"] == "queued"
    assert len(json.loads(board.recipe_mail.outbox.read_text())) == 1
    result = phone("state", {"menu": "tomorrow"}).value()
    assert result["recipe"] == "queued"
    assert result["meals"][body["date"]]["title"] == menu["leftoverPick"]["title"]
