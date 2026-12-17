import math

import pytest

from flightwall import gate_friends as friends
from flightwall.aircraft_mesh import FORWARD_PLUG
from flightwall.gate_show import CAMEOS


@pytest.mark.parametrize("variant", ["B738", "B739"])
def test_toy_meshes_and_frame(variant):
    shapes = friends.parts(variant)
    assert sum(map(len, shapes.values())) < 55_000
    for key, mesh in shapes.items():
        assert key.startswith("friend_") and mesh and len(mesh) % 3 == 0
        for v in mesh:
            assert len(v) == 9 and all(map(math.isfinite, v))
            assert math.isclose(math.hypot(*v[3:6]), 1., abs_tol=1e-6)
    used = set()
    for name in CAMEOS:
        for t in (0., 2.25, 4.49):
            eye, target, fov = friends.camera(name, t, FORWARD_PLUG if variant == "B738" else 0.)
            draws = list(friends.poses(name,t,variant))
            assert 0 < fov < 1 and math.dist(eye,target) > 1.
            assert draws
            for mesh, offset in draws:
                used.add(mesh)
                assert math.dist(target, offset) < 1.
    assert used == set(shapes)


def test_cargo_bay_toy_follows_forward_fuselage_plug():
    long = dict(friends.poses("Stowaway", 0, "B739"))
    short = dict(friends.poses("Stowaway", 0, "B738"))
    for key in ("friend_cat", "friend_paws"):
        assert short[key][2]-long[key][2] == pytest.approx(FORWARD_PLUG)
