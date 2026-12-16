"""Offline scenery. Never fetch live fixes or generate a clearance."""
import math

import pytest

from flightwall.flight_scene import _runway_vectors
from flightwall import flight_surface as chart
from flightwall.operating_map import _airports


@pytest.mark.parametrize("code", "ATL CHS DTW GRR IND LAX MSP NAS RDU RSW SEA SFO SLC".split())
def test_bundled_charts_and_relief_cover_field(code):
    data = chart.airfield(code)
    assert data and data["ways"]["taxiway"] and data["ways"]["terminal"]
    assert chart.distance_miles(data["origin"], _airports()[code]) < 1.
    image, (lon, lat, dx, dy) = chart.field_texture(code)
    assert image.mode == "RGB" and image.size == (4096, 4096)
    assert (data["origin"][0]-lon)*dx == pytest.approx(.5)
    assert (data["origin"][1]-lat)*dy == pytest.approx(.5)
    assert "OpenStreetMap" in data["attribution"]


def test_live_chart_does_not_guess_taxi_path(monkeypatch):
    field = chart.airfield("ATL")
    x, y = field["ways"]["taxiway"][0][1][0]
    lon, lat = field["origin"]
    ll = lon+x/(111195*math.cos(math.radians(lat))), lat-y/111195
    scene = dict(origin="ATL", destination="GRR", origin_lonlat=(lon, lat),
                 destination_lonlat=_airports()["GRR"], longitude=ll[0], latitude=ll[1],
                 heading_degrees=90, phase="taxi_out")
    assert chart.nearest_field(scene) == "ATL"
    assert len(_runway_vectors(scene, (.000011, -.000009))) == 5
    assert chart.nearest_field(scene | {"longitude": 10.0}) is None
    assert chart._sample_path(field["ways"]["taxiway"], (x,y))
    calls = []
    monkeypatch.setattr(chart, "_sample_path", lambda lines, p: calls.append(p) or [])
    image = chart.surface_map(scene, "origin", 450, 286)
    assert image.size == (450, 286) and image.mode == "RGBA" and not calls
    chart.surface_map(scene | {"preview": True}, "origin", 450, 286)
    assert len(calls) == 1
    assert calls[0] == pytest.approx((x,y))
    chart.surface_map(scene | {"preview": True, "phase":"airborne"}, "origin", 450, 286)
    assert len(calls) == 1


def test_ambiguous_gates_get_no_marker(monkeypatch):
    gates = [["A2",100,30],["A2",-100,0]]
    field = dict(origin=[0,0], gates=gates, ways=dict(
        runway=[["", [[-200,-120],[200,120]]]], taxiway=[]))
    monkeypatch.setattr(chart, "airfield", lambda code: field)
    scene = dict(origin="ZZZ", phase="taxi_out", latitude=0, longitude=0, gate_origin="A2")
    def render():
        return chart.surface_map(scene, "origin", 480, 286).tobytes()
    two = render()
    gates.pop()
    one = render()
    gates.pop()
    assert two == render() and one != two


def test_unmapped_airports_keep_the_existing_view():
    assert chart.airfield("../ATL") is None and chart.field_texture("ZZZ") is None
    assert chart.surface_map({"origin":"ZZZ"}, "origin", 400, 250) is None
    assert not chart._sample_path([["", [[0,0], [60,0]]]], (4000, 3500))
