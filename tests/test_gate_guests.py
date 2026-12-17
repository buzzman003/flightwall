"""Synthetic, bounded guest inserts in the existing 737 cabin."""
from math import dist, isfinite

import pytest

from flightwall import gate_cabin as cabin


GUESTS = {"Pilot cuddle": "cabin_cat_head", "Seat inspector": "cabin_cat_head",
          "Pickle parade": "cabin_pickle", "Space cadet": "cabin_helmet"}


@pytest.mark.parametrize("variant", ["B738", "B739"])
def test_inserts_animate_in_a_clear_aisle_and_leave_regular_shots_alone(variant):
    meshes = cabin.parts(variant)
    for arriving, seconds in ((True, 130.), (False, 1300.)):
        plain = dict(cabin.poses(variant, arriving, seconds, 1.))
        assert set(GUESTS.values()).isdisjoint(plain)
        assert "cabin_pilot_arms" in plain
        for shot, hero in GUESTS.items():
            positions = set()
            for n in range(46):
                args = shot, variant, arriving, seconds, n/10
                frame = dict(cabin.guest_poses(*args))
                eye, aim, width = cabin.guest_camera(*args)
                assert frame.keys() <= meshes.keys()
                assert {"cabin_shell", "cabin_glow", hero} <= frame.keys()
                assert not any(k.startswith(("cabin_legs_", "cabin_wave_", "cabin_board_",
                                             "cabin_exit_")) for k in frame)
                assert .4 < width < 1.2 and dist(eye, aim) > .6
                assert all(map(isfinite, eye+aim+frame[hero]))
                assert dist(frame[hero], aim) < .36
                positions.add(frame[hero])
            assert len(positions) == 46


def test_cat_peeks_and_blinks_with_paws_on_the_headrest():
    def frame(t):
        return dict(cabin.guest_poses("Seat inspector", "B739", True, 0., t))

    first, raised, blink, last = map(frame, (0., 1.4, 2.21, 4.5))
    assert first["cabin_cat_head"][1] < 1.318 < raised["cabin_cat_head"][1]
    assert last["cabin_cat_head"][1] < 1.318
    assert first["cabin_cat_paws"] == raised["cabin_cat_paws"] == last["cabin_cat_paws"]
    assert "cabin_cat_eyes" in raised and "cabin_cat_eyes" not in blink
    assert blink["cabin_cat_blink"] == blink["cabin_cat_head"]
    assert "cabin_cradle" not in first
    pilot = dict(cabin.guest_poses("Pilot cuddle", "B739", False, 0., 2.))
    assert pilot["cabin_cradle"] == pilot["cabin_pilot"]
    assert "cabin_pilot_arms" not in pilot


def test_parade_keeps_one_foot_planted_and_roller_on_the_carpet():
    def boots(t):
        frame = list(cabin.guest_poses("Pickle parade", "B738", False, 1600., t))
        roller = dict(frame)["cabin_roller"]
        assert roller[1] == 0.
        assert roller[2]-dict(frame)["cabin_pickle"][2] == pytest.approx(.093)
        result = {}
        for name, position in frame:
            if name.endswith("_boot"):
                result.setdefault(name, []).append(position)
        assert len(result) == 2
        for pair in result.values():
            assert len(pair) == 2
            assert min(p[1] for p in pair) == pytest.approx(.005)
        return result

    early, later = boots(.02), boots(.14)
    for key in early:
        assert early[key][1] == pytest.approx(later[key][1])
        assert early[key][0] != later[key][0]
