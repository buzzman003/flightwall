from datetime import datetime, timedelta, timezone
from math import cos, radians

import pytest

from flightwall.atl_radio import listening_hint


NOW = datetime(2026, 12, 17, 14, tzinfo=timezone.utc)


def _scene(y, speed=12, phase="taxi_out"):
    # East and south offsets in metres from the origin of the bundled ATL diagram.
    lon, lat = -84.4281, 33.6367
    points = [dict(ground=True, groundspeed=speed, latitude=lat-y/111195,
                   longitude=lon-age*speed*.51444/(111195*cos(radians(lat))),
                   observed_at=(NOW-timedelta(seconds=age)).isoformat(), break_before=False)
              for age in (10, 5, 0)]
    origin, dest = ("ATL", "NAS") if phase == "taxi_out" else ("NAS", "ATL")
    return dict(phase=phase, origin=origin, destination=dest, position_source="ADSB.lol",
                now=NOW.isoformat(), observed_at=NOW.isoformat(), taxi_points=points,
                longitude=lon, latitude=points[-1]["latitude"])


@pytest.mark.parametrize("y, freq", [(-1245, "121.900"), (343, "121.750"), (1641, "121.650")])
def test_parallel_taxiway(y, freq):
    for phase in ("taxi_out", "taxi_in"):
        assert listening_hint(_scene(y, phase=phase)) == "ATL GND " + freq


@pytest.mark.parametrize("y, freq", [(-1428, "119.100"), (-1122, "125.325"), (221, "123.850"),
                                     (542, "119.300"), (1825, "119.500")])
def test_brisk_runway_track_only(y, freq):
    scene = _scene(y, 70, "rollout")
    assert listening_hint(scene, NOW) == "ATL TWR " + freq
    scene["taxi_points"].pop(0)
    assert listening_hint(scene) is None
    assert listening_hint(_scene(y)) is None


@pytest.mark.parametrize("change", [dict(origin="NAS"), dict(phase="airborne"), dict(phase="gate_out"),
                                    dict(phase="gate_in"), dict(position_source="FlightAware"),
                                    dict(illustrative_ground=True), dict(preview=True), dict(taxi_gap=True),
                                    dict(taxi_replay=True), dict(observed_at=None), dict(longitude=0)])
def test_abstains(change):
    assert listening_hint({**_scene(343), **change}) is None


def test_reject_stale_discontinuous_or_unmatched_fixes_and_ramp():
    assert listening_hint(_scene(-440)) is None
    assert listening_hint(_scene(343), NOW+timedelta(seconds=31)) is None
    assert listening_hint(_scene(343), NOW-timedelta(seconds=1)) is None
    for change in (dict(break_before=True), dict(ground=False), dict(groundspeed=None),
                   dict(observed_at=(NOW-timedelta(seconds=1)).isoformat())):
        scene = _scene(343)
        scene["taxi_points"][-1].update(change)
        assert listening_hint(scene) is None
