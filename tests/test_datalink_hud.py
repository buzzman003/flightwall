"""Synthetic digital radio activity on the same cockpit/aircraft HUD."""
from PIL import ImageChops, ImageDraw
import pytest

from flightwall.flight_hud import ICE, hud
from flightwall.operating_map import _airports, distance_miles


LINK = dict(protocol="ACARS", label="H1", count=6, age_minutes=3)
SIZE = 1440, 730


def _scene(**updates):
    atl, nas = _airports()["ATL"], _airports()["NAS"]
    here = (-78.32, 26.22)
    stamp = "2026-12-20T19:20:00Z"
    return dict(number="DL123", phase="airborne", origin="ATL", destination="NAS",
                origin_lonlat=atl, destination_lonlat=nas, latitude=here[1], longitude=here[0],
                remaining_miles=distance_miles(here, nas), altitude_feet=30000, heading_degrees=135,
                groundspeed_knots=430, weather=None, aircraft_type="B739", position_age_seconds=30,
                now=stamp, observed_at=stamp) | updates


@pytest.fixture
def captions(monkeypatch):
    labels = []
    original = ImageDraw.ImageDraw.text

    def record(self, xy, text, *args, **kwargs):
        labels.append(text)
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", record)
    return labels


def test_cdu_projects_only_label_derived_activity_and_has_six_keys_per_side(captions):
    scene = _scene(datalink=LINK | dict(text="PRIVATE", topic="PRIVATE", sender="ATC"))
    image = hud(scene, SIZE, False, False)
    assert {"Aircraft systems", "ACARS", "LABEL H1", "3 MIN AGO", "6 MESSAGES IN 15 MIN"} <= set(captions)
    assert not any("PRIVATE" in s or "ATC" in s or "RECEIVED" in s for s in captions)
    assert sum("ADSB.lol" in s and "ODbL 1.0" in s for s in captions) == 1
    for col in (20, 338):
        for row in range(31, 172, 28):
            assert image.getpixel((1440-44-358+col, 96+row))[:3] == ICE


def test_rotation_hold_shows_latest_even_during_partial_expiry(captions):
    hud(_scene(paused=True, datalink=LINK | dict(count_incomplete=True)), SIZE, False, False)
    assert {"ROTATION PAUSED", "LATEST MESSAGE", "Aircraft systems", "3 MIN AGO"} <= set(captions)
    assert not any("MESSAGES IN" in s for s in captions)


def test_generic_activity_is_neutral_and_carries_one_attribution(captions):
    scene = _scene(datalink=dict(protocol="VDL2", label="", count=1, age_minutes=0),
                   phase="taxi_out", longitude=-84.42, latitude=33.64, position_source="ADSB.lol",
                   groundspeed_knots=15, altitude_feet=None)
    hud(scene, SIZE, False, True)
    assert {"Digital message", "VDL2", "JUST NOW", "1 MESSAGE IN 15 MIN", "SENDER UNKNOWN"} <= set(captions)
    assert sum("ADSB.lol" in s and "ODbL 1.0" in s for s in captions) == 1


@pytest.mark.parametrize("inside,shot,size", [
    (False, "landmark", (960, 487)), (False, "airport", (1440, 640)), (True, None, (1920, 975)),
])
def test_inset_clears_photo_chart_caption_and_metrics(inside, shot, size):
    scene = _scene()
    if shot == "airport":
        scene.update(latitude=25.06, longitude=-77.47, altitude_feet=1100, arrival_stage="approach")
    original = hud(scene, size, inside, False, shot=shot)
    marked = hud(scene | {"datalink": LINK}, size, inside, False, shot=shot)
    bounds = ImageChops.difference(marked, original).getbbox(alpha_only=False)
    assert bounds
    x0, y0, x1, y1 = bounds
    assert x0 > .70*size[0] and x1 < size[0] and y0 > .11*size[1] and y1 < .48*size[1]


def test_inset_suppressed_on_replay_or_bad_metadata(captions):
    for change in (dict(age_minutes=15), dict(age_minutes=-1), dict(count=0), dict(count=True),
                   dict(protocol="PRIVATE"), dict(label="PRIVATE")):
        hud(_scene(datalink=LINK | change), SIZE, False, False)
    hud(_scene(phase="taxi_in", taxi_replay=True, datalink=LINK), SIZE, False, False)
    assert "LAST SEEN" not in captions
    assert not any("PRIVATE" in s for s in captions)
