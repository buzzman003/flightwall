"""Synthetic groceries only. No external services."""
import pytest

from flightwall.family_pantry import foods
from flightwall.unpack import match, parse


@pytest.mark.parametrize("text, expected", [
    ("I bought steak, chicken, grapes and mushrooms.", ["steak", "chicken", "grapes", "mushrooms"]),
    ("Add chicken and steak to the pantry. Add Greek yogurt to the pantry.",
     ["chicken", "steak", "greek yogurt"]),
    ("Add mushrooms to the pantry.", ["mushrooms"]),
    ("We just got a dozen eggs, 2% milk, and an apple", ["eggs", "milk", "apples"]),
    ("I got half and half and butter and half & half", ["half and half", "butter"]),
    ("We bought ground beef and eggs and a dozen eggs", ["ground beef", "eggs"]),
    ("I picked up one and a half pounds of steak and some grapes", ["steak", "grapes"]),
    ("We brought home 1 lb. of chicken and a gallon of milk", ["chicken", "milk"]),
    ("I've purchased 2.5 lb ground beef and 3 mushrooms", ["ground beef", "mushrooms"]),
    ("We picked up mac and cheese and mixed peas and carrots", ["mac and cheese", "mixed peas and carrots"]),
    ("Please add rice to my pantry and add Greek yoghurt to our pantry.", ["rice", "greek yogurt"]),
    ("Bought popcorn and a pint of half-and-half", ["plain popped popcorn", "half and half"]),
])
def test_explicit_spoken_list_normalized_and_roundtrips(text, expected):
    names, unknown = parse(text)
    assert names == expected and not unknown
    for name in names:
        assert foods([name], shopping=True) == {name}


def test_bare_only_accepted_at_unpack_entry_and_unknowns_for_transient_review():
    text = "steak, milk, toilet paper, ibuprofen and eggs"
    assert parse(text) == ([], [])
    assert parse(text, bare=True) == (["steak", "milk", "eggs"], ["toilet paper", "ibuprofen"])
    assert parse("I got bleach and chicken seasoning") == ([], ["bleach", "chicken seasoning"])
    assert parse("Grapes\nMushrooms\nChicken stock", bare=True) == (["grapes", "mushrooms", "chicken broth"], [])


@pytest.mark.parametrize("text", [
    "I didn't buy eggs and milk", "I got rice but not chicken", "We bought bananas, no milk",
    "I bought eggs and forgot the steak", "I got milk and eggs?", "Set a timer and add milk",
    "Add eggs and milk to the shopping list", "Add chicken to my calendar and eggs",
    "Remove milk and eggs from the pantry", "I bought eggs. Delete the shopping list",
    "Add cheese and eggs", "We need chicken and rice", "Don't add steak to the pantry.",
])
def test_never_unpack_ambiguous_negatives_or_unrelated_commands(text):
    assert parse(text) == parse(text, bare=True) == ([], [])


@pytest.mark.parametrize("name, line", [
    ("chicken", "1 lb chicken"), ("ground beef", "2 pounds of lean ground beef"),
    ("milk", "one gallon of whole milk"), ("eggs", "a dozen eggs"),
    ("grapes", "2 bags of grapes"), ("mushrooms", "1 cup mushrooms, sliced"),
    ("half and half", "1 pint half & half"), ("chicken broth", "16 oz chicken stock"),
])
def test_exact_item_alias_with_quantity(name, line):
    assert match(name, line)


@pytest.mark.parametrize("name, line", [
    ("chicken", "chicken stock"), ("steak", "ground beef"), ("milk", "coconut milk"),
    ("butter", "peanut butter"), ("eggs", "1 dozen eggs, milk"), ("milk", "milk (for dog)"),
    ("chicken", "chicken breast"), ("milk", "1 gallon milk, confidential"),
    ("ibuprofen", "ibuprofen"), ("unrelated", "unrelated"), ("eggs", None),
])
def test_never_match_unknown_overlap_or_ambiguous_items(name, line):
    assert not match(name, line)


def test_no_truncation_or_partial_results_on_oversize_input():
    with pytest.raises(ValueError):
        parse("I bought eggs, milk, rice, steak, chicken, mushrooms, grapes, apples, bananas, salt and sugar")
    with pytest.raises(ValueError):
        parse("I bought milk and " + "x" * 1024)
    with pytest.raises(ValueError):
        parse("I got apples \x00 and eggs")
