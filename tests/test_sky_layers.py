"""Synthetic AWC reports and fixed UTC times, with no polling."""
import json

import pytest

from flightwall.flight_scene import _sun
from flightwall.flight_scene_data import flight_scene
from flightwall.flight_sky import sky_uniforms
from test_flight_scene_data import NOW, sample


def scene_for(wx="", layers=(), **changes):
    state = sample(wx=wx)
    report = state["trip_weather"]["airports"][0]["metar"]
    report.update(clouds=[{"cover": c, "base_ft": h} for c, h in layers], **changes)
    return flight_scene(state, NOW)


def test_layers_use_the_station_bases_and_bound_the_combined_render_work():
    scene = scene_for(layers=[("BKN", 4800), ("FEW", 800), ("SCT", 2100), ("OVC", 8600)])
    assert scene["weather_station"] == "KVPS" and scene["weather"] == "clouds"
    shading = sky_uniforms(scene)
    decks = [shading[f"deck{i}"] for i in range(3)]
    assert [d[0] for d in decks] == pytest.approx([h*.3048 for h in (800, 2100, 8600)])
    assert decks[0][2] < decks[1][2] < decks[2][2]
    assert all(a[0]+a[1] < b[0] for a, b in zip(decks, decks[1:]))
    assert sum(d[3] for d in decks) == 15


def test_coverage_and_height_are_independent_and_clear_skips_the_ray_march():
    covers = ["FEW", "SCT", "BKN", "OVC"]
    decks = [sky_uniforms(scene_for(layers=[(c, 900)]))["deck0"] for c in covers]
    assert all(d[0] == pytest.approx(900*.3048) and d[3] == 15 for d in decks)
    assert all(a[2] < b[2] for a, b in zip(decks, decks[1:]))
    assert sky_uniforms(scene_for(layers=[("SCT", 900), ("BKN", 900)]))["deck0"] == decks[2]
    clear = sky_uniforms(scene_for(layers=[("CLR", None)]))
    assert not any(value for group in clear.values() for value in group)


def test_mixed_effects_and_intensity_do_not_replace_each_other():
    scene = scene_for("-TSSNRA BR", [("BKN", 1700)])
    sky = sky_uniforms(scene)
    assert scene["weather"] == "storm" and scene["cloud_layers"] == [("BKN", 1700)]
    assert sky["storm"] == (1.,)
    assert 0 < sky["snow"][0] < sky_uniforms(scene_for("+SN"))["snow"][0]
    assert 0 < sky["rain"][0] < sky_uniforms(scene_for("RA"))["rain"][0]
    assert 0 < sky["fog"][0] < sky_uniforms(scene_for("FG"))["fog"][0]
    assert sky_uniforms(scene_for("TSSN"))["rain"] == (0.,)
    assert sky_uniforms(scene_for("VCSH", [("SCT", 800)]))["rain"] == (0.,)
    nearby = scene_for("VCTS")
    assert nearby["weather"] == "nearby storm"
    assert sky_uniforms(nearby)["rain"] == (0.,)


def test_cloud_tops_missing_bases_and_obscuration_stay_out_of_scene():
    scene = scene_for("FG", [("VV", 200), ("FEW", None), ("SCT", False),
                             ("BKN", float("nan")), ("OVC", 100001)])
    assert scene["cloud_layers"] == []
    before = json.dumps(scene, allow_nan=False)
    sky_uniforms(scene)
    assert json.dumps(scene) == before


@pytest.mark.parametrize("change", [{"stale": True}, {"icao": "KATL"}, {"unknown_weather": True},
                                    {"weather_codes": ["invalid"]}, {"checked_at": None}])
def test_weather_failure_removes_every_observed_layer_without_hiding_the_plane(change):
    scene = scene_for("+SN", [("BKN", 2800)], **change)
    assert scene["altitude_feet"] == 1200 and scene["weather_station"] is None
    assert "cloud_layers" not in scene and "surface_effects" not in scene
    sky = sky_uniforms(scene)
    assert sky["snow"] == sky["rain"] == sky["fog"] == sky["storm"] == (0.,)


def test_civil_twilight_faces_east_at_dawn_and_west_at_dusk():
    dawn = _sun(30.54, -86.59, "2026-12-14T12:21:00Z")
    dusk = _sun(30.54, -86.59, "2026-12-14T22:57:00Z")
    assert dawn[0] > 0 > dusk[0]
    assert all(-.104528 < vec[1] < -.01454 for vec in (dawn, dusk))
