"""Synthetic radio text only. No feed credentials, recordings, or roster data."""

import pytest

from flightwall.broadcastify_match import delta_callsign, matches


@pytest.mark.parametrize(("text", "expected"), [
    ("Delta 1", "DAL1"),
    ("Delta Flight 0007, taxi via Bravo.", "DAL7"),
    ("DAL007", "DAL7"),
    ("Delta Air Lines flight 7", "DAL7"),
    ("Ground, Delta oh five.", "DAL5"),
    ("DL-0123", "DAL123"),
    ("Delta 20 46", "DAL2046"),
    ("Delta 2 0 4 6", "DAL2046"),
    ("Delta two zero forty six, 27 right", "DAL2046"),
    ("Delta two oh four six, runway 27R, cleared to land.", "DAL2046"),
    ("Tower, Delta twenty forty-six.", "DAL2046"),
    ("Delta twenty seven sixty five.", "DAL2765"),
    ("DAL: twenty-seven sixty‑five", "DAL2765"),
    ("DELTA, twenty seven six five", "DAL2765"),
    ("Delta eleven nineteen", "DAL1119"),
    ("Delta two fourteen", "DAL214"),
    ("Delta tree fife niner", "DAL359"),
    ("Delta niner niner niner niner", "DAL9999"),
    ("Delta490, contact departure 123.45, good day.", "DAL490"),
    ("DAL346, maintain 2500. Roger Delta three four six.", "DAL346"),
    ("Descending to 2500, heading 340, Delta 346.", "DAL346"),
    ("Cleared to land runway two six right Delta twenty-four fifty-three.", "DAL2453"),
    ("Cleared for takeoff 08 left Delta 123", "DAL123"),
    ("Runway twenty seven right DAL2046", "DAL2046"),
])
def test_exact_callsign(text, expected):
    assert delta_callsign(text) == expected
    assert matches(text, expected)
    assert not matches(text, "DAL999")


@pytest.mark.parametrize("text", [
    "", None, b"Delta 346", "Delta 346" + " " * 600,
    "346", "three four six", "runway 34", "D 346", "notdelta 346",
    "Deltathree four six", "Delta", "Delta zero", "DAL0000", "Delta 00346",
    "Delta 346B", "Delta 346-A", "Delta 346 Bravo", "Delta 34.6",
    "Delta 34:06", "Delta 346/1", "Delta 34 6B", "Delta 346…", "Delta 3,460, good evening",
    "Delta 346, Delta 77A", "Delta 346, DAL00X",
    "Delta three point four six", "Delta three hundred forty-six",
    "Delta twenty four six", "Delta 34, 6", "Delta three four six-",
    "Delta 3461 two", "Delta 34611", "Delta 346, correction 347",
    "Delta 346 and 347", "Delta 346, Delta 347", "Delta 346, DL347",
    "Delta 346, American 346", "Delta 346, United two oh seven",
    "SWa22, Delta 346", "Delta 346, UAL 22", "Delta 346 and N123AB",
    "November Delta 346", "Southwest 346", "runway Delta 34",
    "Taxi via Delta 3, hold short", "exit at Delta two", "taxiway Delta 5",
    "Runway 26 right Delta 3", "Left Delta 346", "Turn right Delta 346.",
    "Runway 37 right Delta 346", "Runway 26 left Delta 346 hold short",
    "Runway 26 right Delta 346 American 987",
])
def test_unknown_or_ambiguous(text):
    assert delta_callsign(text) is None
    assert not matches(text, "DAL346")


@pytest.mark.parametrize("target", [None, 346, "", "346", "dl346", "DAL0346", "DAL34", "DAL3461", "UAL346"])
def test_canonical_target_required(target):
    assert not matches("Delta three four six", target)
    assert not matches(None, target)


@pytest.mark.parametrize("text", [
    "Delta three four", "Delta 3461", "Delta 347, squawk 0346",
    "Delta 3, runway 46", "Delta two four six",
])
def test_no_partial_target_or_runway_join(text):
    assert not matches(text, "DAL346")
