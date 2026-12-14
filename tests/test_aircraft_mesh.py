"""Check the flight scene's exterior triangle batches and interior overlay."""
import math

import pytest

from flightwall.aircraft_mesh import aircraft_parts
from flightwall.flight_cockpit import cockpit, cruise_disk
from flightwall.flight_scene import _camera


@pytest.fixture(scope="module")
def parts():
    return aircraft_parts()


def test_aircraft_batches_have_well_formed_front_faces(parts):
    assert set(parts) == {"body", "gear", "flaps", "slats", "stowed", "departure", "red", "green",
                          "beacon", "strobe", "landing"}
    assert sum(map(len, parts.values())) <= 300_000
    for vertices in parts.values():
        assert vertices and len(vertices) % 3 == 0
        for vertex in vertices:
            assert len(vertex) == 9
            assert all(math.isfinite(v) for v in vertex)
            assert math.isclose(math.hypot(*vertex[3:6]), 1.0, abs_tol=1e-6)
            assert all(0 <= v <= 1 for v in vertex[6:])
        for i in range(0, len(vertices), 3):
            a, b, c = vertices[i:i+3]
            u, v, w = (b[j]-a[j] for j in range(3))
            p, q, r = (c[j]-a[j] for j in range(3))
            cross = v*r-w*q, w*p-u*r, u*q-v*p
            assert sum(cross[j]*(a[j+3]+b[j+3]+c[j+3]) for j in range(3)) > 0


def test_scene_orientation_and_wheel_contact(parts):
    body = parts["body"]
    assert max(v[0] for v in body) == pytest.approx(17.9, abs=.1)
    assert min(v[0] for v in body) == pytest.approx(-17.9, abs=.1)
    assert max(v[2] for v in body) - min(v[2] for v in body) == pytest.approx(42.1)
    assert max(body, key=lambda v: v[1])[2] > 15
    assert all(v[0] < 0 for v in parts["red"])
    assert all(v[0] > 0 for v in parts["green"])
    assert all(v[2] > 0 for v in parts["flaps"])
    assert min(v[1] for v in body) > -3.45
    wheels = [(x, z) for x, y, z, *_ in parts["gear"] if abs(y+3.45) < .001]
    assert any(z < -14 for x, z in wheels)
    assert any(x < -2 and z > 0 for x, z in wheels)
    assert any(x > 2 and z > 0 for x, z in wheels)


def test_900er_stations_rudder_sweep_and_wing_controls(parts):
    # Public 737-900ERW general dimensions, Boeing D6-58325-7, fig 2.2.8.
    airframe = parts["body"]
    assert max(v[1] for v in airframe) + 3.45 == pytest.approx(12.55)
    wheel_points = [v[:3] for v in parts["gear"] if abs(v[1] + 3.45) < .001]
    assert max(v[2] for v in wheel_points)-min(v[2] for v in wheel_points) == pytest.approx(17.17)
    tail = [v[:3] for v in airframe if v[1] >= 2.23 and abs(v[0]) < .5 and v[2] >= 13]
    rows = sorted({y for x, y, z in tail if abs(x) < 1e-6 and z > 18.5})
    assert len(rows) >= 7
    aft = [max(z for x, h, z in tail if h == y) for y in rows]
    assert aft == sorted(aft)
    assert min(v[2] for v in tail if v[1] == 9.1) > 19
    for sign in (-1, 1):
        slats = [v for v in parts["slats"] if v[0]*sign > 0]
        assert min(abs(v[0]) for v in slats) > 5
        assert max(abs(v[0]) for v in slats) > 16
        flap = [v for v in parts["flaps"] if v[0]*sign > 0]
        assert max(abs(v[0]) for v in flap) < 12.5  # leaves the outboard aileron clear
        assert min(v[1] for v in flap) < min(v[1] for v in parts["departure"])
        tip = [v[1] for v in airframe if v[0]*sign > 17.85]
        assert min(tip) < 0 < 3 < max(tip)  # split scimitar


def test_right_seat_banks_with_the_aircraft_and_taxi_stays_level():
    flight = {"heading_degrees": 0, "phase": "airborne", "altitude_feet": 34000,
              "groundspeed_knots": 450, "remaining_miles": 100}
    def shot(seconds, phase="airborne"):
        axes, inside, _, _ = _camera(flight | {"phase": phase}, (1920, 975), seconds)
        assert inside
        for name in ("rightV", "upV", "lookV"):
            assert math.hypot(*axes[name]) == pytest.approx(1.)
        assert sum(i*j for i, j in zip(axes["rightV"], axes["lookV"])) == pytest.approx(0.)
        return axes["rightV"]

    entry, bank, exit_ = (shot(t) for t in (8.3, 10.3, 12.3))
    assert bank[1] == pytest.approx(-math.sin(math.radians(14)))
    assert bank[1] < entry[1] < 0
    assert entry[1] == pytest.approx(exit_[1])
    assert -.04 < entry[2] < bank[2] < exit_[2] < .04
    assert shot(10.3, "taxi_out") == pytest.approx((1., 0., 0.))
    assert shot(30.3) == pytest.approx(bank)


@pytest.mark.parametrize("size", [(512, 256), (1280, 720), (1920, 1080)])
def test_cockpit_keeps_central_view_clear_in_both_lighting_modes(size):
    day, night = (cockpit(size, dark) for dark in (False, True))
    w, h = size
    for overlay in (day, night):
        assert overlay.mode == "RGBA" and overlay.size == size
        alpha = overlay.getchannel("A")
        assert alpha.crop((w//3, h//4, w*2//3, h*2//3)).getextrema()[1] < 32
        assert alpha.getpixel((w//2, h//20)) == 255
        assert alpha.getpixel((w//2, h*9//10)) == 255
    assert day.getchannel("R").tobytes() != night.getchannel("R").tobytes()


def test_cruise_disk_keeps_north_up_and_does_not_guess_a_heading():
    position = {"latitude": 38.62, "longitude": -90.18}
    dot = cruise_disk(position, 256)
    east = cruise_disk(dict(position, heading_degrees=90), 256)
    assert east.size == (256, 256) and east.mode == "RGBA"
    assert east.getpixel((0, 0))[3] == 0
    assert east.getpixel((128, 128))[3] == 255
    assert dot.crop((0, 0, 256, 92)).tobytes() == east.crop((0, 0, 256, 92)).tobytes()
    assert dot.getpixel((139, 128))[0] < 100
    assert east.getpixel((139, 128))[0] > 200


def test_cruise_disk_date_line_wraps():
    west = cruise_disk({"longitude": -180, "latitude": -17}, 162)
    east = cruise_disk({"longitude": 180, "latitude": -17}, 162)
    assert west.tobytes() == east.tobytes()
