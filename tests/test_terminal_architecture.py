"""Airport scenery is art. Never change the aircraft, chart or recorded fix."""
from math import isfinite

import pytest

from flightwall.flight_surface import airfield
from flightwall.flight_terminal import _backdrop, _mesh, _skyline
from flightwall.terminal_architecture import DESIGNS, accents, city_blocks


def test_all_supported_fields_have_distinct_gate_views():
    views = set()
    for code in DESIGNS:
        geometry = _mesh(_backdrop(True, code)["ways"], code, staged=True)
        assert geometry and all(isfinite(v) for v in geometry)
        assert len(geometry) % 27 == 0
        assert set(geometry[8::9]) <= {0, 1, 3}
        views.add(geometry.tobytes())
    assert len(views) == len(DESIGNS) == 13


def test_special_roofs_replace_only_their_own_city_blocks():
    for code, expected in (("LAX",1), ("ATL",2), ("NAS",0)):
        rows = _skyline(code, tuple(airfield(code)["origin"]))
        filtered = city_blocks(code, rows)
        assert len(filtered) == len(rows)-expected
        assert list(reversed(filtered)) == city_blocks(code, rows[::-1])
        assert city_blocks("GRR", rows) == rows


@pytest.mark.parametrize("code", sorted(DESIGNS))
def test_mapped_buildings_have_shaped_roofs_and_bounded_geometry(code):
    geometry = _mesh({"terminal": airfield(code)["ways"]["terminal"]}, code)
    levels = {round(y, 3) for y,n,k in zip(geometry[1::9],geometry[4::9],geometry[8::9])
              if n > .5 and k == 0}
    assert len(levels) >= 4
    assert all(isfinite(v) for v in geometry)
    assert 0 <= min(geometry[1::9]) < max(geometry[1::9]) <= 44
    assert len(geometry) % 27 == 0 and len(geometry)//9 < 150000


def test_roof_strips_follow_the_concave_ring_without_filling_its_courtyard():
    outline = [(0,0),(112,0),(112,26),(28,26),(28,104),(0,104),(0,0)]
    for code in DESIGNS:
        geo = _mesh({"terminal":[("",outline)]},code,staged=True)
        area = 0.
        for i in range(0,len(geo),27):
            if geo[i+8] == 0 and geo[i+4] > .5:
                x, z = geo[i],geo[i+2]
                area += abs((geo[i+9]-x)*(geo[i+20]-z) - (geo[i+18]-x)*(geo[i+11]-z))*.5
        assert area == pytest.approx(112*26 + 28*78)


def test_mapped_airport_accents_stay_on_their_own_sites():
    for code in DESIGNS:
        verts = []
        accents(verts,code)
        if code == "ATL":
            assert max(verts[::9]) < -1300 and min(verts[1::9]) == 0
            assert {-1,1} == {1 if z > -378 else -1 for z in verts[2::9]}
        elif code == "SEA":
            assert max(verts[1::9]) > 40 and min(verts[1::9]) == 0
        elif code == "LAX":
            assert min(verts[::9]) > 440 and max(verts[::9]) < 570
        else:
            assert not verts
