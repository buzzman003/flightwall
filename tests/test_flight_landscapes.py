"""Public geography, synthetic markers and graceful fallbacks."""
import json

from PIL import ImageDraw
import pytest

from flightwall import flight_terminal
from flightwall.flight_cockpit import cruise_disk
from flightwall.flight_hud import hud, Landmark, PLACES
from flightwall.flight_place_images import FILES
from flightwall.flight_scene import _runway_vectors
from flightwall.flight_surface import airfield
from flightwall.operating_map import _airports, _runways, ASSETS


def test_each_postcard_has_one_offline_reference():
    names = [row[0] for row in PLACES]
    assert len(set(names)) == len(names)
    assert set(names) == set(FILES)
    assert len(set(FILES.values())) == len(FILES)
    for _, _, lon, lat, radius in PLACES:
        assert -180 < lon < 180 and -90 < lat < 90 and 0 < radius <= 90


def test_six_runway_field_has_no_artificial_five_strip_limit():
    point = _airports()["DTW"]
    scene = dict(phase="taxi_out", origin="DTW", longitude=point[0], latitude=point[1],
                 origin_lonlat=point)
    assert len(_runway_vectors(scene, (.000012, -.000009))) == len(_runways()["DTW"]) == 6


def test_zoom_keeps_plane_centered_and_postcard_on_correct_side():
    position = {"longitude": -90., "latitude": 0., "heading_degrees": 315.}
    original = cruise_disk(position, 256)
    for sign in (1, -1):
        sight = Landmark(34.55, "Test", "AREA", -90.+.5*sign, 0.)
        inset = cruise_disk(position, 256, sight=sight)
        assert inset.getpixel((128,128)) == original.getpixel((128,128))
        assert inset.getpixel((128+sign*63,128))[1] > 200
        assert inset.getpixel((128+sign*63,128))[1] > inset.getpixel((128-sign*63,128))[1]
    assert original.tobytes() == cruise_disk(position, 256).tobytes()


@pytest.mark.parametrize("code", "ATL CHS DTW GRR IND LAX MSP NAS RDU RSW SEA SFO SLC".split())
def test_skyline_uses_exact_mapped_origin_and_bounded_geometry(code):
    data = airfield(code)
    rows = flight_terminal._skyline(code, tuple(data["origin"]))
    assert 100 <= len(rows) <= 1000
    assert flight_terminal._skyline(code, (0, 0)) == ()
    assert all(3 <= h <= 650 and len(line) <= 17 for h, line in rows)
    assert max(row[0] for row in rows) > 8
    assert (ASSETS / "city" / (code + ".json")).stat().st_size < 350000


def test_skyline_does_not_reposition_gates_or_terminals():
    data = airfield("ATL")
    rows = flight_terminal._skyline("ATL", tuple(data["origin"]))
    assert any(300 <= h <= 320 for h, _ in rows)
    ways = dict(data["ways"], city=rows)
    mesh = flight_terminal._mesh(ways)
    base = flight_terminal._mesh(data["ways"])
    assert mesh[:len(base)] == base and len(mesh) > len(base)
    assert max(mesh[1::9]) >= 300


def test_malformed_optional_building_never_hides_an_airfield(tmp_path, monkeypatch):
    (tmp_path / "city").mkdir()
    monkeypatch.setattr(flight_terminal, "ASSETS", tmp_path)
    for bad in ([None], [[300, [[0,0]]*18]], [["22", [[1,1]]*4]], [[700, [[1,1]]*4]],
                [[22, [None]*4]], [[8, [[0,0],[1,2],[3,4],[2,1]]]]):
        flight_terminal._skyline.cache_clear()
        (tmp_path / "city/ZZZ.json").write_text(json.dumps({"origin":[1,2],"buildings":bad}))
        assert not flight_terminal._skyline("ZZZ", (1,2))
    assert not flight_terminal._skyline("../ZZZ", (1,2))


def test_sample_weather_cannot_be_mistaken_for_an_airport_observation(monkeypatch):
    a, b = _airports()["PDX"], _airports()["LAX"]
    scene = dict(origin="PDX", destination="LAX", origin_lonlat=a, destination_lonlat=b,
                 phase="airborne", number="TEST", latitude=40, longitude=-120, altitude_feet=31000,
                 remaining_miles=415, heading_degrees=166, groundspeed_knots=432, preview=True,
                 weather="snow", weather_station=None, position_age_seconds=0)
    labels = []
    original = ImageDraw.ImageDraw.text

    def record(self, xy, text, *args, **kwargs):
        labels.append(text)
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", record)
    hud(scene, (1440,730), False, False)
    assert "SAMPLE SKY" in labels and not any("METAR" in label for label in labels)
