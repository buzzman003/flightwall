"""Geometric and timing checks for both illustrated airframes, without GL."""
import math

import pytest

from flightwall.aircraft_mesh import aircraft_parts, motion_poses, moving_parts


@pytest.mark.parametrize("variant", ["B738", "B739"])
def test_rotors_fit_the_ducts_and_replace_the_baked_blades(variant):
    parts = moving_parts(variant)
    shell = aircraft_parts(variant, moving=True)["body"]
    fan = parts["fan"]
    assert len(aircraft_parts(variant)["body"]) == len(shell) + 2*len(fan)
    assert max(math.hypot(x, y) for x, y, *_ in fan) < .85
    for name, (cx, cy, cz), _, _ in motion_poses(variant, 0., "gate_in", False, 0.):
        assert name == "fan"
        # The space behind the inlet lip stays clear for the moving blades.
        assert not any(math.hypot(x-cx, y-cy) < .84 and cz-.26 < z < cz+.10
                       for x, y, z, *_ in shell)
    for mesh in parts.values():
        assert mesh and len(mesh) % 3 == 0
        for vertex in mesh:
            assert len(vertex) == 9 and all(map(math.isfinite, vertex))
            assert math.isclose(math.hypot(*vertex[3:6]), 1., abs_tol=1e-6)
            assert all(0. <= channel <= 1. for channel in vertex[6:])


def test_rotors_turn_together_around_fixed_centers_at_phase_dependent_rates():
    def delta(phase):
        start, end = (list(motion_poses("B739", t, phase, False, 0.)) for t in (0., .5))
        assert len(start) == len(end) == 2
        left, right = (pose[1] for pose in start)
        assert left[0] < 0 < right[0] and left[1:] == right[1:]
        assert [pose[1] for pose in end] == [left, right]
        turns = [(b[2]-a[2]) % math.tau for a, b in zip(start, end)]
        assert turns[0] == pytest.approx(turns[1])
        return turns[0]

    assert 0. < delta("gate_in") < delta("taxi_in") < delta("rollout") < delta("airborne")
    assert delta("gate_out") == delta("gate_in")
    assert delta("taxi_out") == delta("taxi_in")


@pytest.mark.parametrize("variant", ["B738", "B739"])
def test_lights_follow_actual_windows_and_stop_before_wingtip_lenses(variant):
    meshes = moving_parts(variant)
    def lights(progress, night=True):
        return {name: glow for name, _, _, glow in motion_poses(variant, 1., "airborne", night, progress)
                if name != "fan"}

    full = lights(1.)
    assert not lights(0.)
    assert lights(.01).keys() < lights(.5).keys() < full.keys() == meshes.keys()-{"fan"}
    assert min(full.values()) > max(lights(1., night=False).values()) > 0.
    vertices = [v for name in full for v in meshes[name]]
    assert min(v[0] for v in vertices) < -15 and max(v[0] for v in vertices) > 15
    assert max(abs(v[0]) for v in vertices) < 16.5
    # Match the center of every lit window with its dark pane.
    # This catches missing or misapplied fuselage plugs and covered exits.
    body = aircraft_parts(variant, moving=True)["body"]
    def centers(edges):
        ordered = sorted(edges)
        return [(a+b)/2 for a, b in zip(ordered[::2], ordered[1::2])]

    for sign in (-1, 1):
        panes = {round(z, 4) for x, y, z, *_, r, g, b in body
                 if sign*x > 1.7 and abs(y-.182) < 1e-6 and (r, g, b) == (.047, .109, .195)}
        bulbs = {round(z, 4) for x, y, z, *_ in vertices
                 if 1.7 < sign*x < 2. and abs(y-.1875) < 1e-6}
        assert len(panes) == len(bulbs) > 80
        assert centers(panes) == pytest.approx(centers(bulbs))
