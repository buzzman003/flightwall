"""Check the full illustrated turnaround separately from measured taxi data."""
from datetime import timedelta
import math

import pytest

from flightwall import gate_show as show, gate_cabin, gate_ramp, gate_friends, gate_performers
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
    meshes = (gate_cabin.parts(variant) | gate_ramp.parts(variant) |
              gate_friends.parts(variant) | gate_performers.parts(variant))
    seen = set()
    for delta in (3560, 3000, 1720, 560, 230, 152, 65, -10, -28, -112, -260):
        for i in range(24):
            for t in (1., 5., 8., 12., 15., 20.):
                now = NOW+timedelta(minutes=i, seconds=t)
                scene = dict(_scene("gate_out" if delta > 0 else "gate_in"), now=now.isoformat(),
                             aircraft_type=variant, camera_visit=100*delta+i, ground_event_at=(now+timedelta(seconds=delta)).isoformat())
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


def test_varied_surprises_with_quiet_and_double_turns_and_a_clear_fan():
    base = _scene("gate_out")
    found = set()
    counts, times = set(), set()
    for i in range(160):
        shots = set()
        for t in (0, 4.3, 8, 10.5, 12, 15, 18.5, 19, 21, 22.9):
            elapsed = i*23+t
            now = NOW+timedelta(seconds=elapsed)
            scene = dict(base, now=now.isoformat(), ground_event_at=(NOW+timedelta(minutes=34)).isoformat())
            gate = show.plan(scene, elapsed, night=True)
            if gate.shot in show.SURPRISES:
                shots.add(gate.shot)
                assert t >= 4
                times.add(t)
                assert show.plan(scene, elapsed+.01, night=True).shot == gate.shot
            if gate.shot == "Fan detail":
                assert not any(z < 0 and (name == "ramp_loader" or name.startswith("ramp_bag"))
                               for name, (_, _, z) in show.poses(gate))
        counts.add(len(shots))
        found.update(shots)
    assert counts == {0, 1, 2} and found == show.SURPRISES
    assert min(times) < 8 and max(times) > 18.5


def test_seasonal_window_and_private_greeting(tmp_path):
    from flightwall.config import private_json
    assert not show.family_name(tmp_path)
    private_json(tmp_path/"gate-greeting.json", {"family": "Sky"})
    family = show.family_name(tmp_path)
    assert family == "Sky"
    private_json(tmp_path/"gate-greeting.json", {"family": "X"*100})
    assert not show.family_name(tmp_path)
    scene = dict(_scene("gate_out"), holiday_family=family)
    banner = lambda s: show.banner(s, "At the stand")
    assert banner(scene) == "Merry Christmas, Sky family!"
    for key in ("preview", "taxi_replay", "history_replay"):
        assert not banner(dict(scene, **{key: True}))
    assert not show.banner(scene, "Pushback")
    assert not banner(dict(scene, phase="taxi_out"))
    for phase, delta, expected in (("gate_out", -301, False), ("gate_out", -300, True),
                                   ("gate_in", 299, True), ("gate_in", 300, False)):
        instant = NOW + timedelta(seconds=delta)
        assert bool(banner(dict(_scene(phase), holiday_family=family, now=instant.isoformat()))) == expected
    assert show.lighting(scene, None) == 1
    gate = show.plan(scene, 1)._replace(shot="Light crew")
    assert show.lighting(scene, gate._replace(shot_time=0)) < show.lighting(scene, gate) < 1
    for stamp, active in (("2027-01-06T05:59:59+00:00", True), ("2027-01-06T06:00:00+00:00", False),
                          ("2026-12-01T05:59:59+00:00", False), ("invalid", False)):
        sample = dict(scene, now=stamp, ground_event_at=stamp)
        assert bool(show.lighting(sample, None)) == active
        assert bool(banner(sample)) == active
