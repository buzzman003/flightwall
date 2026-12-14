"""Exercise real GL drawing, the offline assets and the LEDs immediately after it."""
from datetime import datetime, timezone
import math
import os

from PIL import Image
import pytest

from flightwall.flight_scene import FlightSceneRenderer, _camera, _runway_vectors, _sun
from flightwall.flight_hud import _place, hud
from flightwall.operating_map import _airports, distance_miles


def sample():
    now = datetime(2026, 12, 14, 22, 22, tzinfo=timezone.utc)
    return dict(number="DL 123", origin="ATL", destination="VPS", phase="airborne",
                observed_at=now.isoformat(), position_age_seconds=31, now=now.isoformat(),
                latitude=30.54, longitude=-86.59, altitude_feet=1900, heading_degrees=143,
                groundspeed_knots=141, weather="rain", weather_station="KVPS",
                origin_lonlat=_airports()["ATL"], destination_lonlat=_airports()["VPS"],
                remaining_miles=distance_miles((-86.59, 30.54), _airports()["VPS"]))


def test_crew_view_near_destination_and_cruise_have_distinct_artwork():
    scene = sample()
    planes = _runway_vectors(scene, (1/98344, -1/111195))
    assert len(planes) == 2
    camera, inside, gear, _ = _camera(scene, (1280, 650), 0.)
    assert not inside and gear
    assert _camera(scene, (1280, 650), 10.)[1]
    assert _camera(scene | {"phase":"taxi_out"}, (960,500), 4.)[0]["altitude"] == 3.45
    assert abs(math.hypot(*camera["lookV"])-1) < 1e-6
    for angle in range(0,360,30):
        info, *_ = _camera(scene | {"heading_degrees":angle}, (1920,975), angle/24)
        assert info["planeZ"][0] == pytest.approx(-math.sin(math.radians(angle)))
    unknown = scene | {"altitude_feet":None,"heading_degrees":None,"groundspeed_knots":None,
                       "weather":None,"weather_station":None}
    assert not _camera(unknown, (960,500), 0.)[2]
    assert hud(unknown, (1280,650), False, False).mode == "RGBA"
    assert _place((-90.185, 38.624))[1] == "Gateway Arch"
    assert _place((-112.11, 36.06))[1] == "Grand Canyon"
    assert _place((-77.4, 25.0))[1] == "New Providence"
    assert _place((0.,0.)) is None
    assert _sun(0,0,"2026-03-21T12:00:00+00:00")[1] > .95
    assert _sun(0,0,"2026-03-21T00:00:00+00:00")[1] < -.95


def test_real_gl_renders_two_views_and_preserves_the_next_board(monkeypatch):
    if os.environ.get("SDL_VIDEODRIVER") == "dummy":
        pytest.skip("Dummy SDL driver has no GL context")
    if not os.environ.get("SDL_VIDEODRIVER") and os.name != "nt":
        monkeypatch.setenv("SDL_VIDEODRIVER","offscreen")
    import pygame
    from OpenGL import GL
    pygame.display.quit()
    try:
        pygame.display.init()
        pygame.display.gl_set_attribute(pygame.GL_DEPTH_SIZE,24)
        pygame.display.set_mode((512,288), pygame.HIDDEN | pygame.OPENGL | pygame.DOUBLEBUF)
        renderer = FlightSceneRenderer()
        GL.glViewport(1, 2, 509, 280)
        GL.glClearColor(0,0,0,1)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        before = tuple(GL.glGetIntegerv(GL.GL_VIEWPORT))
        images = []
        for second in (1., 9.5, 14.):
            renderer.draw(GL, sample(), (0,28,512,260), second, 1.)
            assert tuple(GL.glGetIntegerv(GL.GL_VIEWPORT)) == before
            assert int(GL.glGetIntegerv(GL.GL_CURRENT_PROGRAM)) == 0
            assert not GL.glIsEnabled(GL.GL_DEPTH_TEST)
            assert not GL.glIsEnabled(GL.GL_SCISSOR_TEST)
            assert GL.glGetError() == GL.GL_NO_ERROR
            assert not any(GL.glReadPixels(0,0,512,28,GL.GL_RGB,GL.GL_UNSIGNED_BYTE))
            images.append(GL.glReadPixels(0,28,512,260,GL.GL_RGB,GL.GL_UNSIGNED_BYTE))
        assert len(set(images)) == 3
        assert all(len(set(data)) > 80 for data in images)
        # The ordinary board's immediate-mode textured quad must still work.
        from flightwall.display import DisplayScreen
        regular = DisplayScreen.__new__(DisplayScreen)
        regular.gl, regular.texture = GL, GL.glGenTextures(1)
        GL.glBindTexture(GL.GL_TEXTURE_2D, regular.texture)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
        regular._blit_gl(Image.new("RGB", (512,288), (14,175,201)), 0, 0)
        assert GL.glReadPixels(100,100,1,1,GL.GL_RGB,GL.GL_UNSIGNED_BYTE) == bytes((14,175,201))
    finally:
        pygame.display.quit()
