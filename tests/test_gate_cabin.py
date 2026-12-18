"""Bounded synthetic 737 interior. No account, passenger or provider data."""
from math import dist, hypot, isfinite

import pytest

from flightwall import gate_cabin as cabin


def _poses(arriving, seconds, t=1.0, model="B739"):
    return list(cabin.poses(model, arriving, seconds, t))


def _seated(arriving, seconds):
    return {pos for name, pos in _poses(arriving, seconds) if name.startswith("cabin_seated_")}


@pytest.mark.parametrize("variant,front_rows,main_rows", [("B738", 4, 24), ("B739", 5, 27)])
def test_shared_cabin_parts_are_complete_and_fit_the_jet_vertex_layout(variant, front_rows, main_rows):
    meshes = cabin.parts(variant)
    assert sum(len(vertices) for vertices in meshes.values()) < 125000
    for name, vertices in meshes.items():
        assert name.startswith("cabin_") and vertices and len(vertices) % 3 == 0
        for point in vertices:
            assert len(point) == 9 and all(map(isfinite, point))
            assert abs(hypot(*point[3:6]) - 1) < 1e-5
            assert 0. <= min(point[6:]) and max(point[6:]) <= 1.
    for arriving, seconds in ((False, 3600), (False, 1812), (False, 0),
                              (True, 0), (True, 150), (True, 300)):
        for step in range(15):
            poses = _poses(arriving, seconds, step/2, variant)
            assert len(poses) < 220
            assert all(name in meshes and len(pos) == 3 and all(map(isfinite, pos))
                       for name, pos in poses)
            assert sum(name == "cabin_first" for name, _ in poses) == front_rows
            assert sum(name == "cabin_main" for name, _ in poses) == main_rows


def test_illustrated_boarding_and_arrivals_have_opposite_progress():
    empty, early, late, full = [_seated(False, minutes*60) for minutes in (60, 34, 15, 8)]
    assert not empty and empty < early < late < full
    assert _seated(False, 0) == full == _seated(True, 0) == _seated(True, 40)
    assert full > _seated(True, 180) > _seated(True, 330) > _seated(True, 600) > _seated(True, 810)
    assert not _seated(True, 900)
    for arriving, seconds in ((False, 3600), (False, 480), (True, 40), (True, 900)):
        assert not any("_legs_" in name or name.endswith("_open") for name, _ in _poses(arriving, seconds))


def test_wave_and_steps_animate_while_occupancy_stays_at_the_gate_clock():
    poses = [_poses(False, 1200, i/10) for i in range(21)]
    assert len({name for frame in poses for name, _ in frame if name.startswith("cabin_wave_")}) > 4
    assert len({name for frame in poses for name, _ in frame if name.startswith("cabin_legs_board_")}) > 6
    assert len({tuple(pos for name, pos in frame if name.startswith("cabin_seated_"))
                for frame in poses}) == 1


@pytest.mark.parametrize("arriving,seconds", [(False, 1190), (True, 145)])
def test_aisle_dolly_moves_with_passengers_and_preserves_clearance(arriving, seconds):
    previous = None
    for step in range(28, 71):
        t = step/10
        eye, target, width = cabin.camera("B739", arriving, seconds, t)
        assert dist(eye, target) > 1 and .5 <= width <= 1.5
        if previous:
            assert (eye[2] < previous[2]) == arriving
        previous = eye
        prefix = "cabin_exit_" if arriving else "cabin_board_"
        walkers = [pos for name, pos in _poses(arriving, seconds, t) if name.startswith(prefix)]
        assert len(walkers) > 1 and all(abs(pos[2]-eye[2]) > .42 for pos in walkers)
