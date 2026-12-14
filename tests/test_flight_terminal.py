"""A mapped footprint may add buildings to taxi views, never to flight data."""
import os

import pytest

from flightwall import flight_terminal as structures


L_SHAPE = [[0, 0], [40, 0], [40, 10], [10, 10], [10, 40], [0, 40], [0, 0]]


@pytest.mark.parametrize("line", [L_SHAPE, L_SHAPE[::-1], L_SHAPE[:1]+L_SHAPE])
def test_concave_roof_leaves_the_apron_open(line):
    points, triangles = structures._roof(line)
    assert len(points) == 6 and len(triangles) == 4
    assert sum(abs(structures._turn(*tri)) for tri in triangles)/2 == 700
    mesh = structures._mesh({"terminal": [["", line]]})
    assert len(mesh) == 9 * (4*3 + 6*6)
    assert set(mesh[1::9]) == {0., 14.}
    assert set(zip(mesh[::9], mesh[2::9])) == set(points)


def test_only_closed_mapped_buildings_are_used(monkeypatch):
    assert not structures._mesh({"terminal": [["", L_SHAPE[:-1]]],
                                 "hangar": [["", [[0,0],[1,0],[2,0],[0,0]]]],
                                 "apron": [["", L_SHAPE]]})
    terminals = structures.Terminals()
    terminals.draw(None, {"phase":"airborne"}, None, None, 1.)
    scene = dict(phase="taxi_out", origin="ZZZ", longitude=10, latitude=10)
    for field in (None, {"ways": {"apron": [["", L_SHAPE]]}},
                  {"origin": [0,0], "radius": 4000, "ways": {"hangar": [["", L_SHAPE]]}}):
        monkeypatch.setattr(structures, "airfield", lambda code: field)
        terminals.draw(None, scene, None, None, 1.)
    assert terminals.program is None


def test_taxi_buildings_render_by_day_and_night_and_restore_state(monkeypatch):
    if os.environ.get("SDL_VIDEODRIVER") == "dummy":
        pytest.skip("Dummy SDL driver has no GL context")
    if not os.environ.get("SDL_VIDEODRIVER") and os.name != "nt":
        monkeypatch.setenv("SDL_VIDEODRIVER", "offscreen")
    import pygame
    from OpenGL import GL as gl
    field = {"origin": [0,0], "radius": 4000, "ways": {"terminal": [["", L_SHAPE]]}}
    monkeypatch.setattr(structures, "airfield", lambda code: field)
    scene = dict(phase="taxi_out", origin="ZZZ", longitude=20/111195., latitude=-60/111195.)
    camera = dict(eye=(0.,0.,0.), lookV=(0.,0.,-1.), upV=(0.,1.,0.), rightV=(1.,0.,0.),
                  fov=(.75,.45), altitude=3.45)
    pygame.display.quit()
    try:
        pygame.display.init()
        pygame.display.gl_set_attribute(pygame.GL_DEPTH_SIZE, 24)
        pygame.display.set_mode((160,90), pygame.HIDDEN | pygame.OPENGL | pygame.DOUBLEBUF)
        terminals = structures.Terminals()
        colors = []
        for sun in ((0., .8, .6), (0., -1., 0.)):
            gl.glClear(gl.GL_COLOR_BUFFER_BIT)
            terminals.draw(gl, scene, camera, sun, 1.)
            assert not gl.glIsEnabled(gl.GL_DEPTH_TEST)
            assert int(gl.glGetIntegerv(gl.GL_CURRENT_PROGRAM)) == 0
            assert int(gl.glGetIntegerv(gl.GL_ARRAY_BUFFER_BINDING)) == 0
            assert gl.glGetError() == gl.GL_NO_ERROR
            colors.append(gl.glReadPixels(0,0,160,90,gl.GL_RGB,gl.GL_UNSIGNED_BYTE))
        assert colors[0] != colors[1] and all(any(rgb) for rgb in colors)
    finally:
        pygame.display.quit()
