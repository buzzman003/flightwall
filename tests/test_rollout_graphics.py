"""Synthetic final approach and touchdown views. No network or live roster."""
from datetime import datetime, timezone
import os
from unittest.mock import patch

from PIL import Image, ImageDraw
import pytest

from flightwall import flight_surface, render
from flightwall.flight_hud import hud
from flightwall.flight_scene import FlightSceneRenderer, _camera, _pin
from flightwall.operating_map import _airports, distance_miles


SIZE = (1440, 730)
NOW = datetime(2026, 12, 18, 20, 2, 20, tzinfo=timezone.utc)


def _ground(code="ATL", overview=False):
    destination = _airports()[code]
    lon, lat = destination
    if not overview:
        lon -= .003
    return dict(phase="rollout", arrival_stage="rollout", illustrative_rollout=overview,
                number="DL123", origin="NAS", destination=code, origin_lonlat=_airports()["NAS"],
                destination_lonlat=destination, longitude=lon, latitude=lat,
                altitude_feet=None, heading_degrees=None if overview else 90,
                groundspeed_knots=None if overview else 85, aircraft_type="B738",
                now=NOW.isoformat(), observed_at=None if overview else "2026-12-18T20:02:17Z",
                position_age_seconds=None if overview else 3, touchdown_at="2026-12-18T20:02:02Z",
                weather=None, weather_station=None, remaining_miles=distance_miles((lon,lat), destination))


def test_final_approach_frames_destination_in_upper_band():
    scene = _ground()
    scene.update(phase="airborne", arrival_stage="approach", altitude_feet=5926,
                 longitude=scene["longitude"]-.50)
    scene["remaining_miles"] = distance_miles((scene["longitude"],scene["latitude"]), scene["destination_lonlat"])
    assert 24 < scene["remaining_miles"] < 35
    assert flight_surface.field_height(scene) == ("destination", 4900)
    cam, inside, gear, _ = _camera(scene, SIZE, 2.)
    assert not gear and not inside and cam["shot"] == "airport"
    assert cam["altitude"] == pytest.approx(4900*.3048)
    assert _pin(cam, SIZE)
    assert _camera(scene | {"arrival_stage":None}, SIZE, 2.)[0]["shot"] != "airport"


@pytest.mark.parametrize("overview", [False, True])
def test_rollout_camera_moves_but_never_taxis_or_banks_the_plane(overview):
    scene = _ground(overview=overview)
    eyes = set()
    for t in (0., 4., 8.25, 10., 12.4, 16., 20.):
        camera, inside, gear, fade = _camera(scene, SIZE, t)
        assert not inside and gear and fade == 1.
        assert camera["drift"] == (0., 0.)
        assert camera["planeY"] == (0., 1., 0.)
        assert camera["altitude"] == 3.45
        assert camera["eye"][1] + camera["altitude"] > 1.5
        assert _pin(camera, SIZE) is None
        eyes.add(camera["eye"])
    assert len(eyes) == 6


@pytest.mark.parametrize("airport", ["ATL", "VPS"])
@pytest.mark.parametrize("overview", [False, True])
def test_rollout_chart_and_labels_follow_ground_fix_only(monkeypatch, airport, overview):
    scene = _ground(airport, overview)
    labels = []
    original = ImageDraw.ImageDraw.text

    def record(self, xy, text, *args, **kwargs):
        labels.append(text)
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", record)
    with patch.object(flight_surface, "_plane", wraps=flight_surface._plane) as marker:
        image = hud(scene, SIZE, False, False)
    assert marker.call_count == int(not overview and airport == "ATL")
    expected_time = "3:02 PM EST" if airport == "ATL" else "2:02 PM CST"
    assert expected_time in labels and "ILLUSTRATED ROLLOUT" in labels
    assert ("NO GROUND POSITION" in labels) == overview
    assert not any("TAXI" in label or label.startswith("TO ") for label in labels)
    if overview:
        assert not {"GROUND SPEED", "HEADING", "ALTITUDE"}.intersection(labels)
        if airport == "VPS":
            # No runway-area plane marker on the basic inset either.
            assert (255,204,113,255) not in set(image.crop((1190,395,1440,626)).getdata())
    else:
        assert {"85 KT", "90°"}.issubset(labels)


def test_rollout_fallback_is_a_landing_event_and_never_taxi_out():
    for overview in (False, True):
        draw = ImageDraw.Draw(Image.new("RGB", render.BASE_SIZE))
        with patch.object(render, "_text", wraps=render._text) as text:
            render._flight_scene_board(draw, {}, NOW, _ground(overview=overview))
        labels = {call.args[2] for call in text.call_args_list}
        assert {"LANDED", "TOUCHDOWN 3:02 PM EST"} <= labels
        assert "TAXI OUT" not in labels and "0 MI TO ATL" not in labels
        assert ("NO GROUND POSITION" in labels) == overview
        assert ("85 KT" in labels) != overview


def test_gl_rollout_switches_between_illustration_and_ground_fix(monkeypatch):
    if os.environ.get("SDL_VIDEODRIVER") == "dummy":
        pytest.skip("Dummy SDL driver has no GL context")
    if not os.environ.get("SDL_VIDEODRIVER") and os.name != "nt":
        monkeypatch.setenv("SDL_VIDEODRIVER", "offscreen")
    import pygame
    from OpenGL import GL as gl
    pygame.display.quit()
    try:
        pygame.display.init()
        pygame.display.gl_set_attribute(pygame.GL_DEPTH_SIZE, 24)
        pygame.display.set_mode((512, 288), pygame.HIDDEN | pygame.OPENGL | pygame.DOUBLEBUF)
        renderer = FlightSceneRenderer()
        for overview in (True, False, True):
            renderer.draw(gl, _ground(overview=overview), (0, 28, 512, 260), 9., .7)
            assert gl.glGetError() == gl.GL_NO_ERROR
            assert int(gl.glGetIntegerv(gl.GL_CURRENT_PROGRAM)) == 0
            if not overview:
                assert renderer.local_field == "ATL" and renderer.terminals.site == "ATL"
    finally:
        pygame.display.quit()
