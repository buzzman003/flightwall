"""Physical contacts and mesh budgets for the six original gate miniatures."""
import math

import pytest

from flightwall import gate_performers as performers
from flightwall.aircraft_mesh import FORWARD_PLUG
from flightwall.gate_ramp import _GROUND


def _point(key, origin, local, t):
    """Rotate in the same order as PLANE_VS, then translate to the apron."""
    x,y,z = local
    angle = performers.spin(key,t)
    yaw,bank = performers.yaw_bank(key,t)
    c,s = math.cos(angle),math.sin(angle)
    x,y = c*x-s*y,s*x+c*y
    c,s = math.cos(bank),math.sin(bank)
    y,z = c*y-s*z,s*y+c*z
    c,s = math.cos(yaw),math.sin(yaw)
    return origin[0]+c*x+s*z, origin[1]+y, origin[2]+c*z-s*x


@pytest.mark.parametrize("variant", ["B738", "B739"])
def test_performers_fit_in_one_static_buffer_and_use_small_draw_lists(variant):
    meshes = performers.parts(variant)
    assert sum(map(len,meshes.values())) < 75_000
    for key,mesh in meshes.items():
        assert key.startswith("performer_") and mesh and len(mesh)%3 == 0
        for v in mesh:
            assert len(v)==9 and all(map(math.isfinite,v))
            assert math.isclose(math.hypot(*v[3:6]),1.,abs_tol=1e-6)
    used = set()
    for name in performers.SHOTS:
        for t in (0.,.72,2.25,3.1,4.49):
            draws = list(performers.poses(name,t,variant))
            eye,aim,width = performers.camera(name,t,FORWARD_PLUG if variant=="B738" else 0.)
            assert 1 < math.dist(eye,aim) < 6 and 0 < width < 1
            assert 1 < len(draws) <= 7
            for key,origin in draws:
                used.add(key)
                assert all(map(math.isfinite, _point(key,origin,(1.,1.,1.),t)))
                assert 3.5 < origin[2] < 7.
    assert used==meshes.keys()


def test_carving_wheel_tracks_ground_speed_and_banks_into_turns():
    def axle(time):
        return dict(performers.poses("Single wheel",time,"B738"))["performer_tire"]

    dt = .001
    for i in range(1,90):
        t = .05*i
        before,after = axle(t-dt),axle(t+dt)
        dx,dz = ((after[j]-before[j])/(2*dt) for j in (0,2))
        yaw,bank = performers.yaw_bank("performer_tire",t)
        speed = (performers.spin("performer_tire",t-dt)
                 - performers.spin("performer_tire",t+dt))*.167/(2*dt)
        assert speed == pytest.approx(math.hypot(dx,dz),abs=.001)
        assert -math.atan2(dz,dx)==pytest.approx(yaw,abs=1e-6)
        assert (before[2]+after[2]-2*axle(t)[2])*bank >= 0
        assert axle(t)[1]-.167*math.cos(bank)-.098*abs(math.sin(bank)) == pytest.approx(_GROUND)


def test_hand_contacts_survive_independent_limb_rotations():
    for i in range(90):
        t = i*.05
        for name in ("Duet","Stitch by stitch"):
            draws = list(performers.poses(name,t,"B739"))
            obj = None
            for key,origin in draws:
                if key.endswith("needle"):
                    obj = _point(key,origin,(-.147,0.,.054),t)
                if key.endswith("bow"):
                    obj = _point(key,origin,(-.305*math.sin(.56),-.204,.305*math.cos(.56)),t)
                if key.startswith("performer_fore"):
                    length = .301 if key.endswith("sew") else .365
                    assert _point(key,origin,(length,0.,0.),t)==pytest.approx(obj)
        bar = dict(performers.poses("High bar",t,"B738"))
        for z in (-.229,.229):
            key = "performer_gymnast"
            hand = _point(key,bar[key],(0.,0.,z),t)
            assert hand == pytest.approx((7.6,_GROUND+2.12,5.65+z))
