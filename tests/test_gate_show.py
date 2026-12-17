"""Check the full illustrated turnaround separately from measured taxi data."""
from datetime import timedelta
import math

import pytest

from flightwall import gate_show as show, gate_cabin, gate_ramp, gate_friends
from test_gate_graphics import _scene, NOW


def test_confirmed_pushback_once_even_when_out_is_late_and_never_on_a_fix():
    cue = show.TowCue()
    scene = _scene("taxi_out")
    def sample(age, **changes):
        return show.plan(dict(scene, now=(NOW+timedelta(seconds=age)).isoformat(), **changes), 3., cue)
    assert sample(94).push == 0
    assert 0 < sample(110).push < 10
    assert sample(112, illustrative_ground=False) is None
    assert sample(113) is None
    assert show.plan(scene | {"ground_event_kind":"estimated_out"}, 0) is None
    assert show.plan(scene | {"taxi_points":[{}]}, 0) is None
    assert show.plan(scene | {"now":(NOW+timedelta(seconds=170)).isoformat()}, 0, show.TowCue()) is None


def test_still_and_replayed_views_have_no_turnaround():
    for phase in ("gate_out", "gate_in", "taxi_out"):
        assert show.plan(_scene(phase) | {"motion_disabled":True}, 6) is None
        assert show.plan(_scene(phase) | {"taxi_replay":True}, 9) is None
    assert show.plan(_scene("taxi_in"), 0) is None


@pytest.mark.parametrize("variant", ["B738", "B739"])
def test_director_positions_and_choreography(variant):
    meshes = gate_cabin.parts(variant) | gate_ramp.parts(variant) | gate_friends.parts(variant)
    seen = set()
    for delta in (3560, 3000, 1720, 560, 230, 152, 65, -10, -28, -112, -260):
        for i in range(9):
            for t in (1., 5., 8., 12., 15., 20.):
                now = NOW+timedelta(minutes=i, seconds=t)
                scene = dict(_scene("gate_out" if delta > 0 else "gate_in"), now=now.isoformat(),
                             aircraft_type=variant, ground_event_at=(now+timedelta(seconds=delta)).isoformat())
                gate = show.plan(scene, t)
                seen.add(gate.shot)
                eye, aim, width = show.lens(gate)
                assert math.dist(eye, aim) > 0 and 0 < width < 2
                assert 0 <= gate.bridge <= 1 and gate.push == 0
                posed = dict(show.poses(gate))
                assert posed and posed.keys() <= meshes.keys()
                if gate.shot in show.CABIN:
                    assert all(key.startswith("cabin_") for key in posed)
                if gate.shot == "Stowaway":
                    assert "ramp_bays" in posed and not any(k.startswith("ramp_bag") for k in posed)
    assert seen >= show.CLOSEUPS - {"Pushback"}
