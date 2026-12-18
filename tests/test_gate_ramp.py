"""The static ramp batches follow the gate clock, with repeating local motions."""
import math

import pytest

from flightwall.gate_ramp import parts, poses


@pytest.mark.parametrize("variant", ["B738", "B739"])
def test_ramp_meshes_and_instances(variant):
    meshes = parts(variant)
    assert sum(map(len, meshes.values())) < 60_000
    for name, vertices in meshes.items():
        assert name.startswith("ramp_")
        assert vertices and len(vertices) % 3 == 0
        for v in vertices:
            assert len(v) == 9 and all(map(math.isfinite, v))
            assert math.isclose(math.hypot(*v[3:6]), 1., abs_tol=1e-6)
            assert all(0 <= c <= 1 for c in v[6:])
    for arriving, length in [(True, 900), (False, 3600)]:
        for sec in range(0, length+1, 5):
            draws = list(poses(variant, arriving, sec, .27*sec))
            assert 1 <= len(draws) <= 36
            for name, offset in draws:
                assert name in meshes
                assert len(offset) == 3 and all(map(math.isfinite, offset))


def test_service_hoses_only_installed_when_parked():
    moving = dict(poses("B739", True, 55., 0))
    assert "ramp_fuel" in moving and "ramp_fuel_hose" not in moving
    parked = dict(poses("B739", True, 110., 0))
    for name, hose in [("gpu","cable"), ("air","air_hose"), ("fuel","fuel_hose"), ("lav","lav_hose")]:
        assert parked["ramp_"+name] == parked["ramp_"+hose]
    rolling = dict(poses("B739", False, 1205., 0))
    assert "ramp_fuel" in rolling and "ramp_fuel_hose" not in rolling
    assert "ramp_fuel" not in dict(poses("B739", False, 1200., 0))


def test_arrival_services_clear_in_stages_while_unloading_continues():
    midway = dict(poses("B739", True, 450, 1))
    assert "ramp_lav" not in midway and "ramp_catering" in midway
    assert dict(poses("B739", True, 590, 1))["ramp_galley"][1] == 0
    later = dict(poses("B739", True, 720, 1))
    assert "ramp_catering" not in later and "ramp_fuel_hose" in later
    last = dict(poses("B739", True, 840, 1))
    assert "ramp_fuel" not in last and "ramp_bag0" in last
    assert "ramp_cable" in last and "ramp_air_hose" in last


def test_catering_lifts_after_parking_and_lowers_before_leaving():
    for sec, stage in [(70, 0), (89, 4), (120, 8)]:
        state = dict(poses("B738", True, sec, 0))
        assert f"ramp_scissor{stage}" in state
        assert state["ramp_galley"][1] == pytest.approx(stage*1.23/8)
    departing = dict(poses("B738", False, 1575., 0))
    assert departing["ramp_galley"][1] == 0


@pytest.mark.parametrize("arriving,sec", [(True, 100), (False, 44*60)])
def test_two_conveyors_reverse_on_arrival(arriving, sec):
    def bags(frame):
        return [p for n,p in poses("B739", arriving, sec, frame) if n == "ramp_bag0"]
    start, end = bags(1.), bags(2.)
    assert len(start) == 2
    assert start[0][2] < 0 < start[1][2]
    for (x,y,z), (x2,y2,z2) in zip(start, end):
        assert x2 > x and y2 < y if arriving else x2 < x and y2 > y
        assert z == z2


def test_tow_approach_and_final_clearance():
    close = dict(poses("B738", False, 0, 0))
    assert set(close) == {"ramp_push", "ramp_crew", "ramp_guide3"}
    assert dict(poses("B738", False, 470., 0))["ramp_push"][2] < close["ramp_push"][2]
    assert dict(poses("B739", False, 0, 0))["ramp_push"][2] < close["ramp_push"][2]
    assert "ramp_push" not in dict(poses("B738", True, 0, 0))
    assert "ramp_push" not in dict(poses("B738", False, 481., 0))
