"""Keep recipe content usable on the offline board and paired shopping screens."""
from flightwall.cookbook_extra import EXTRA
from flightwall.desserts import DESSERTS
from flightwall.family_cookbook import PHOTOS


def _check_recipe(meal):
    assert 1 <= len(meal.title) <= 80 and 1 <= len(meal.sides) <= 120
    assert 6 <= len(meal.ingredients) <= 20
    assert 3 <= len(meal.steps) <= 12
    for lines, width in ((meal.ingredients, 180), (meal.steps, 240)):
        assert len(set(lines)) == len(lines)
        for line in lines:
            assert 0 < len(line) <= width and line == " ".join(line.split())
            assert line.isprintable() and "|" not in line
    assert all(item[0].isdigit() for item in meal.ingredients)
    assert all(step.endswith(".") for step in meal.steps)


def test_extra_meals_are_complete_distinct_and_map_to_their_photo_slots():
    assert tuple(map(len, EXTRA)) == (17, 16, 17, 17)
    recipes = [meal for group in EXTRA for meal in group]
    assert len({meal.title.casefold() for meal in recipes}) == 67
    assert len({meal.ingredients for meal in recipes}) == len({meal.steps for meal in recipes}) == 67
    for index, meal in enumerate(recipes, 14):
        assert PHOTOS[meal.title] == f"cookbook/{index:02d}.png"
        if index < 64:
            assert 20 <= meal.minutes <= 40
        else:
            assert 45 <= meal.minutes <= 60
        _check_recipe(meal)


def test_desserts_have_measured_ingredients_and_distinct_instructions():
    assert len(DESSERTS) == 24
    assert len({meal.title.casefold() for meal in DESSERTS}) == 24
    assert len({meal.steps for meal in DESSERTS}) == 24
    for index, dessert in enumerate(DESSERTS, 1):
        assert PHOTOS[dessert.title] == f"cookbook/d{index:02d}.png"
        assert 20 <= dessert.minutes <= 60
        _check_recipe(dessert)
