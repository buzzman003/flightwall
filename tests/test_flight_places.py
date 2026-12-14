"""Synthetic examples for the B738 variant and the two ground-relative shots."""
from datetime import datetime, timezone
import math
import os

import pytest

from flightwall.aircraft_mesh import aircraft_parts
from flightwall.flight_alerts import normalize_operating_status
from flightwall.flight_hud import PLACES, _place, _relation, hud
from flightwall.flight_place_images import picture
from flightwall.flight_scene import FlightSceneRenderer, _camera, _pin
from flightwall.flight_surface import _elevations, field_height
from flightwall.operating_map import _airports, distance_miles


SIZE = (1440, 730)


def _sample(lon=-77.475, lat=25.056, altitude=1100, origin="ATL", destination="NAS"):
    airports = _airports()
    stamp = "2026-12-20T19:20:00+00:00"
    return dict(phase="airborne", number="DL123", origin=origin, destination=destination,
                origin_lonlat=airports[origin], destination_lonlat=airports[destination],
                longitude=lon, latitude=lat, altitude_feet=altitude, groundspeed_knots=142,
                heading_degrees=135, aircraft_type="B738", now=stamp, observed_at=stamp,
                weather=None, weather_station=None, position_age_seconds=12,
                remaining_miles=distance_miles((lon, lat), airports[destination]))


def test_800_is_shorter_without_shrinking_the_wings_engines_or_tail():
    parts = aircraft_parts("B738")
    airframe = parts["body"]
    assert max(v[2] for v in airframe)-min(v[2] for v in airframe) == pytest.approx(39.47)
    assert max(v[1] for v in airframe)+3.45 == pytest.approx(12.55)
    assert max(v[0] for v in airframe) == pytest.approx(17.9, abs=.1)
    wheels = [v[2] for v in parts["gear"] if abs(v[1]+3.45) < .001]
    assert max(wheels)-min(wheels) == pytest.approx(15.60)
    assert max(v[0] for v in parts["slats"]) > 16
    assert max(v[2] for v in parts["flaps"]) < 5
    assert all(math.isfinite(n) for vertices in parts.values() for v in vertices for n in v)


@pytest.mark.parametrize(("raw", "expected"), [(" b738 ", "B738"), ("B739", "B739"),
                                               ("B38M", None), ("N123", None), ([], None)])
def test_only_matched_provider_equipment_selects_a_model(raw, expected):
    selected = dict(_sample(), id="demo", start="2026-12-20T17:00:00Z")
    provider = dict(fa_flight_id="demo", aircraft_type=raw)
    status = normalize_operating_status(provider, selected, datetime(2026,12,20,19,tzinfo=timezone.utc))
    assert status.get("aircraft_type") == expected


def test_focus_is_the_actual_geographic_point_and_matches_the_lens():
    scene = _sample(-90.303, 38.576, 32900, destination="MSP") | {"heading_degrees":331}
    previous = scene.copy()
    place = _place((scene["longitude"], scene["latitude"]))
    assert place.name == "Gateway Arch"
    assert _relation(scene, place) == "91° RIGHT"
    assert _relation(scene | {"heading_degrees":None}, place) == "NE"
    for second in (3.6, 5.8, 7.9):
        cam, inside, gear, _ = _camera(scene, SIZE, second)
        assert not inside and not gear and cam["shot"] == "landmark"
        x,y = _pin(cam, SIZE)
        assert .255 < x/SIZE[0] < .405 and .25 < y/SIZE[1] < .4
        dx, dz = cam["drift"]
        lon = scene["longitude"]+(cam["aim"][0]+dx)/(111195*math.cos(math.radians(scene["latitude"])))
        lat = scene["latitude"]-(cam["aim"][2]+dz)/111195
        assert (lon,lat) == pytest.approx((place.lon,place.lat))
    assert scene == previous
    assert _camera(scene, SIZE, 9.)[1]
    assert _camera(scene | {"altitude_feet":None}, SIZE, 5.)[0]["aim"] is None
    assert _camera(scene | {"phase":"taxi_out"}, SIZE, 5.)[0]["aim"] is None


def test_near_field_reference_is_neither_terrain_agl_nor_a_runway_assignment(monkeypatch):
    scene = _sample(-84.55, 33.639, 3400, origin="NAS", destination="ATL")
    assert _elevations()["ATL"] == 1026
    assert field_height(scene) == ("destination", 2374)
    camera, inside, gear, _ = _camera(scene, SIZE, 2.)
    assert camera["shot"] == "airport" and gear and not inside
    assert camera["altitude"] == pytest.approx(2374*.3048)
    assert scene["altitude_feet"] == 3400
    assert _camera(scene | {"altitude_feet":3527}, SIZE, 2.)[0]["shot"] != "airport"
    assert _camera(scene | {"altitude_feet":None}, SIZE, 2.)[0]["shot"] is None
    monkeypatch.setattr("flightwall.flight_surface._elevations", lambda: {})
    assert _camera(_sample(), SIZE, 2.)[0]["shot"] is None


def test_ground_observer_pans_from_a_fixed_position():
    scene = _sample(altitude=205)
    start, end = (_camera(scene, SIZE, t)[0] for t in (4.8,7.8))
    assert start["shot"] == end["shot"] == "spotter"
    assert start["lookV"] != end["lookV"]
    def viewpoint(cam):
        x,y,z = cam["eye"]
        return x+cam["drift"][0],y+cam["altitude"],z+cam["drift"][1]
    assert viewpoint(start) == pytest.approx(viewpoint(end))
    assert viewpoint(start)[1] == pytest.approx(1.75)
    for key in ("heading_degrees","groundspeed_knots","altitude_feet"):
        assert _camera(scene | {key:None},SIZE,5.)[0]["shot"] != "spotter"


def test_still_frames_do_not_freeze_on_a_fade():
    scene = _sample(altitude=205)
    assert _camera(scene, SIZE, 0.)[-1] == 1.
    for t in (4.35, 8.25, 12.4, 20.):
        assert _camera(scene, SIZE, t)[-1] < .1
        assert _camera(scene | {"paused":True}, SIZE, t)[-1] == 1.
        assert _camera(scene | {"hold_seconds":20}, SIZE, t)[-1] == 1.


def test_landmark_photography_has_a_bounded_fallback(monkeypatch):
    for name, *_ in PLACES:
        photo = picture(name)
        assert photo.mode == "RGB" and photo.width == 960
    assert picture("../unlisted") is None
    scene = _sample(-77.83,25.37,15700)
    original = hud(scene, SIZE, False, False, shot="landmark")
    monkeypatch.setattr("flightwall.flight_hud.picture", lambda name:None)
    reduced = hud(scene, SIZE, False, False, shot="landmark")
    assert original.crop((70,380,300,490)).tobytes() != reduced.crop((70,380,300,490)).tobytes()
    assert original.crop((0,640,1440,730)).tobytes() == reduced.crop((0,640,1440,730)).tobytes()


def test_gl_changes_variant_draws_airport_and_landmark_and_restores_state(monkeypatch):
    if os.environ.get("SDL_VIDEODRIVER") == "dummy":
        pytest.skip("Dummy SDL driver has no GL context")
    if not os.environ.get("SDL_VIDEODRIVER") and os.name != "nt":
        monkeypatch.setenv("SDL_VIDEODRIVER","offscreen")
    import pygame
    from OpenGL import GL as gl
    pygame.display.quit()
    try:
        pygame.display.init()
        pygame.display.gl_set_attribute(pygame.GL_DEPTH_SIZE,24)
        pygame.display.set_mode((512,288), pygame.HIDDEN | pygame.OPENGL | pygame.DOUBLEBUF)
        r = FlightSceneRenderer()
        gl.glViewport(4, 5, 420, 256)
        before = tuple(gl.glGetIntegerv(gl.GL_VIEWPORT))
        for scene, second in ((_sample(), 2.), (_sample(altitude=210), 5.),
                              (_sample(-77.83,25.37,15700) | {"aircraft_type":"B739"}, 6.)):
            r.draw(gl, scene, (0, 28, 512, 260), second, .7)
            assert r.variant == scene["aircraft_type"]
            assert gl.glGetError() == gl.GL_NO_ERROR
            assert tuple(gl.glGetIntegerv(gl.GL_VIEWPORT)) == before
            assert int(gl.glGetIntegerv(gl.GL_CURRENT_PROGRAM)) == 0
    finally:
        pygame.display.quit()
