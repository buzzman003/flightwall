"""Synthetic, offline ground-event artwork, including the LED fallback."""
from datetime import datetime, timezone
import os
from unittest.mock import patch

from PIL import Image, ImageDraw
import pytest

from flightwall import flight_surface, render
from flightwall.flight_hud import hud
from flightwall.flight_scene import FlightSceneRenderer, _camera, _pavement
from flightwall.operating_map import _airports


NOW = datetime(2026, 12, 18, 20, 2, tzinfo=timezone.utc)
SIZE = (1440, 730)


def _scene(phase, fix=False):
    a, b = _airports()["ATL"], _airports()["VPS"]
    lon, lat = a if phase.endswith("out") else b
    kind = dict(gate_out="estimated_out", taxi_out="actual_out", taxi_in="actual_on", gate_in="actual_in")
    return dict(phase=phase, illustrative_ground=not fix, number="DL 123", origin="ATL", destination="VPS",
                origin_lonlat=a, destination_lonlat=b, longitude=lon, latitude=lat, altitude_feet=None,
                groundspeed_knots=12 if fix else None, heading_degrees=100 if fix else None,
                position_age_seconds=6 if fix else None, observed_at="2026-12-18T20:01:54Z" if fix else None,
                now=NOW.isoformat(), weather=None, weather_station=None, remaining_miles=0,
                ground_event_kind=kind[phase], ground_event_at="2026-12-18T20:02:00Z",
                gate_origin="B18", gate_destination="C3", aircraft_type="B738")


def test_paused_tracking_labels_the_schedule_on_both_display_paths():
    scene = dict(_scene("gate_out"), schedule_only=True, ground_event_kind="scheduled_out")
    with patch.object(ImageDraw.ImageDraw, "text") as text:
        hud(scene, SIZE, False, False)
        labels = [call.args[1] for call in text.call_args_list]
        assert "SCHEDULED OUT" in labels
        assert "SCHEDULE ONLY   /   LIVE UPDATES PAUSED" in labels
    draw = ImageDraw.Draw(Image.new("RGB", render.BASE_SIZE))
    with patch.object(render, "_text", wraps=render._text) as text:
        render._flight_scene_board(draw, {}, NOW, scene)
        assert "SCHEDULE ONLY / TRACKING PAUSED" in {call.args[2] for call in text.call_args_list}


@pytest.mark.parametrize("phase,label,clock,gate", [
    ("gate_out","ESTIMATED OUT","3:02 PM EST","B18"), ("taxi_out","LEFT GATE","3:02 PM EST","B18"),
    ("taxi_in","TOUCHDOWN","2:02 PM CST","C3"), ("gate_in","AT GATE","2:02 PM CST","C3")])
def test_unpositioned_charts_use_only_the_event_and_correct_end(monkeypatch, phase, label, clock, gate):
    scene = _scene(phase)
    labels = []
    original = ImageDraw.ImageDraw.text

    def record(self, xy, text, *args, **kwargs):
        labels.append(text)
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", record)
    with patch.object(flight_surface, "_plane") as marker, patch.object(flight_surface, "_sample_path") as path:
        image = hud(scene, SIZE, False, False)
        assert not marker.called and not path.called
    assert {label, clock, gate, "NO GROUND POSITION"}.issubset(labels)
    assert any(value.startswith("SIMULATED") for value in labels)
    assert not {"ALTITUDE","GROUND SPEED","HEADING","0 MI"}.intersection(labels)
    if phase.endswith("in"):
        # Even the unmapped field's small inset has no gold position marker.
        assert (255,204,113,255) not in set(image.crop((1190,395,1440,626)).getdata())
    draw = ImageDraw.Draw(Image.new("RGB", render.BASE_SIZE))
    with patch.object(render, "_text", wraps=render._text) as text:
        render._flight_scene_board(draw, {}, NOW, scene)
    led = {call.args[2] for call in text.call_args_list}
    assert {label+" "+clock, "NO GROUND POSITION", flight_surface.GROUND_TITLES[phase]}.issubset(led)
    assert not any("MI TO" in value for value in led)


def test_taxi_animation_does_not_move_the_fix_or_simulate_motion_at_zero_speed():
    for phase in flight_surface.GROUND_TITLES:
        scene = _scene(phase)
        eyes = set()
        for t in (0.,4.,10.,16.,20.):
            camera, inside, gear, fade = _camera(scene, SIZE, t)
            assert gear and camera["drift"] == (0., 0.) and camera["altitude"] == 3.45
            assert camera["eye"][1] + camera["altitude"] > 1.5
            eyes.add(camera["eye"])
            if phase in flight_surface.GATE_PHASES:
                assert not inside and fade == 1. and _pavement(scene, t) == 0.
        assert len(eyes) == 4
        if phase in flight_surface.TAXI_PHASES:
            assert _pavement(scene, 1.) > 0.
            positioned = _scene(phase, True)
            assert _pavement(positioned, 1.) == pytest.approx(12.*.51444)
            assert _pavement(positioned | {"groundspeed_knots": 0}, 1.) == 0.


def test_ground_scene_gl_transition_restores_program_and_never_reuses_field_as_position(monkeypatch):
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
        pygame.display.set_mode((512,288), pygame.HIDDEN | pygame.OPENGL | pygame.DOUBLEBUF)
        # The initial back buffer is undefined on offscreen EGL. Seed a
        # visible ticker band, then compare every byte across scene changes.
        gl.glClearColor(0.10, 0.58, 0.37, 1.0)
        gl.glClear(gl.GL_COLOR_BUFFER_BIT)
        footer = gl.glReadPixels(0,0,512,28,gl.GL_RGB,gl.GL_UNSIGNED_BYTE)
        assert any(footer)
        background = gl.glReadPixels(0,28,512,260,gl.GL_RGB,gl.GL_UNSIGNED_BYTE)
        renderer = FlightSceneRenderer()
        for phase, fix, site, elapsed in (("gate_out",False,"apron",6.),
                                 ("gate_out",False,"apron",8.5), ("gate_out",False,"apron",12.),
                                 ("gate_out",False,"apron",20.), ("taxi_out",True,"ATL",6.),
                                 ("taxi_in",False,"taxi",6.), ("gate_in",False,"apron",6.)):
            # Pin exterior establishing shots on both gate transitions.
            renderer.draw(gl, dict(_scene(phase,fix), camera_visit=0), (0,28,512,260), elapsed, .7)
            assert renderer.terminals.site == site
            assert gl.glGetError() == gl.GL_NO_ERROR
            assert int(gl.glGetIntegerv(gl.GL_CURRENT_PROGRAM)) == 0
            assert not gl.glIsEnabled(gl.GL_DEPTH_TEST)
            assert gl.glReadPixels(0,0,512,28,gl.GL_RGB,gl.GL_UNSIGNED_BYTE) == footer
            assert gl.glReadPixels(0,28,512,260,gl.GL_RGB,gl.GL_UNSIGNED_BYTE) != background
    finally:
        pygame.display.quit()
