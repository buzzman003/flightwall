"""Offline imagery and synthetic position fixes, independent of any roster."""
import pytest

from flightwall import flight_hud, space_coast
from flightwall.flight_place_images import ROOT, picture
from flightwall.flight_scene import _camera, _offset
from flightwall.operating_map import _airports, _along, distance_miles
from flightwall.space_coast import SPACE_COAST_FILES, SPACE_COAST_PLACES


def test_cape_texture_matches_every_site_and_clamps_to_region(monkeypatch, tmp_path):
    photo, (west, north, scale_x, scale_y) = space_coast.cape_texture()
    assert photo.mode == "RGB" and photo.size == (4096,4096)
    for _, _, x, y, _ in space_coast.SPACE_COAST_PLACES:
        assert space_coast.near_cape(x,y)
        assert .3 < (x-west)*scale_x < .7 and .3 < (y-north)*scale_y < .7
    assert not space_coast.near_cape(-77.466,25.039)
    monkeypatch.setattr(space_coast, "ASSETS", tmp_path)
    assert space_coast.cape_texture() is None


def test_space_coast_art_matches_its_anchor_and_credit():
    credits = (ROOT / "SPACE-COAST.txt").read_text(encoding="utf-8")
    for name, area, lon, lat, _ in SPACE_COAST_PLACES:
        place = flight_hud._place((lon, lat), "2026-01-01T12:00:00Z")
        assert (place.name, place.area, place.miles) == (name, area, 0)
        assert picture(name).width == 960
        assert SPACE_COAST_FILES[name] in credits


def test_tour_only_uses_in_range_landmarks_and_valid_fixes():
    point = (-80.32, 28.78)
    for stamp in ("", None, "bad", "2026-01-01T12:00:00"):
        assert flight_hud._place(point, stamp) == flight_hud._place(point)
    for minute in range(10):
        stamp = f"2026-01-01T12:{minute:02}:00Z"
        assert flight_hud._place((-77.4, 25.0), stamp).name == "New Providence"
        assert flight_hud._place((0., 0.), stamp) is None
        edge = flight_hud._place((-80.60, 29.32), stamp)
        assert edge.name in {"Launch Pad 39A", "Launch Pad 39B", "Shuttle Landing Facility"}
        assert edge.miles <= 50


def test_nassau_flyby_points_camera_and_postcard_at_same_stop(monkeypatch):
    airports = _airports()
    here = _along(airports["ATL"], airports["NAS"], .57)
    scene = dict(phase="airborne", number="DL123", origin="ATL", destination="NAS",
                 origin_lonlat=airports["ATL"], destination_lonlat=airports["NAS"],
                 longitude=here[0], latitude=here[1], altitude_feet=34000,
                 groundspeed_knots=434, heading_degrees=145, aircraft_type="B739",
                 position_age_seconds=0, weather=None, weather_station=None,
                 remaining_miles=distance_miles(here, airports["NAS"]), preview=True)
    shown = []
    monkeypatch.setattr(flight_hud, "_postcard", lambda base, scene, place, *args: shown.append(place))
    for minute in range(0, 10, 2):
        scene["observed_at"] = scene["now"] = f"2026-01-01T12:{minute:02}:00Z"
        camera, *_ = _camera(scene, (1440, 730), 5.8)
        assert camera["shot"] == "landmark"
        flight_hud.hud(scene, (1440, 730), False, False, shot=camera["shot"])
        offset = _offset(scene, (shown[-1].lon, shown[-1].lat))
        assert (camera["aim"][0], camera["aim"][2]) == pytest.approx(offset)
        assert shown[-1] == flight_hud._place(here, f"2026-01-01T07:{minute:02}:00-05:00")
    assert {place.name for place in shown} == {*SPACE_COAST_FILES, "Cape Canaveral"}
