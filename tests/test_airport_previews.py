"""Synthetic private-preview examples, independent of the actual roster."""
import argparse
from pathlib import Path
import runpy

from PIL import Image
import pytest

from flightwall.operating_map import distance_miles
from flightwall.flight_surface import field_height


PREVIEW = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "preview-airports.py"))


def test_preview_selection_only_accepts_distinct_public_airports():
    pair = PREVIEW["pair"]
    assert pair(" sfo-jfk ") == ("SFO", "JFK")
    for invalid in ("SFO", "SFO-SFO", "SFO-../JFK", "SFO-JFK-SEA", "SFO-123", ""):
        with pytest.raises(argparse.ArgumentTypeError):
            pair(invalid)


def test_preview_scenes_are_synthetic_direct_references():
    for codes in (("SEA", "SFO"), ("NRT", "HNL")):
        shots = list(PREVIEW["scenes"](*codes))
        assert [n for n, _, _ in shots] == ["Departure", "Cruise", "Approach", "Right seat"]
        for name, _, state in shots:
            assert state["preview"] is True and state["number"] == name
            assert state["weather"] is None and state["weather_station"] is None
            assert "flight_id" not in state and "provider_flight_id" not in state
            point = state["longitude"], state["latitude"]
            a, b = state["origin_lonlat"], state["destination_lonlat"]
            assert distance_miles(a, point)+state["remaining_miles"] == pytest.approx(
                distance_miles(a, b), abs=.15)
        assert PREVIEW["chart"](*codes).size == PREVIEW["PANE"]


def test_preview_arrival_uses_field_height_at_high_airports():
    shots = list(PREVIEW["scenes"]("SEA", "DEN"))
    _, elapsed, approach = shots[2]
    assert field_height(approach) == ("destination", 1450)
    assert 0 < elapsed < 8.25


@pytest.mark.parametrize("field", ["ATL", "GRR", "CHS", "NAS"])
def test_mapped_taxi_example_is_explicitly_a_preview(field):
    taxi = PREVIEW["example_taxi"](field, "VPS")
    assert taxi["preview"] is True and taxi["phase"] == "taxi_out"
    assert taxi["gate_origin"] and taxi["altitude_feet"] is None
    assert 0 <= taxi["heading_degrees"] < 360
    assert taxi["origin"] == field


def test_preview_sheet_and_opt_in_frames_are_separate(tmp_path):
    calls = []

    def render(scene, t, size):
        calls.append((scene["number"], size))
        return Image.new("RGB", size, "#287B93")

    PREVIEW["sheet"]("SFO", "JFK", {"SFO": {}, "JFK": {}}, render, tmp_path, False)
    assert [p.name for p in tmp_path.iterdir()] == ["SFO-JFK.jpg"]
    with Image.open(tmp_path / "SFO-JFK.jpg") as preview:
        assert preview.size == (3840, 2160) and preview.mode == "RGB"
    assert calls == [(view, PREVIEW["PANE"]) for view in ("Departure", "Cruise", "Approach")]
