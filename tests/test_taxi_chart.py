"""Offline observations only. No receiver, calendar or network access."""
from datetime import datetime, timedelta, timezone
import math
from unittest.mock import patch

from PIL import Image, ImageDraw
import pytest

from flightwall import flight_surface as chart, render
from flightwall.flight_hud import hud
from flightwall.flight_scene import _heading, _pavement
from flightwall.operating_map import _airports
from flightwall.taxi_chart import (Fix, draw_track, likely_strip, project, replay_clock,
                                   replay_hint, segments)


WHEN = datetime(2026, 12, 18, 20, 2, tzinfo=timezone.utc)


def _scene(code="ATL"):
    field = chart.airfield(code)
    lon, lat = field["origin"] if field else _airports()[code]
    samples = []
    for i, x in enumerate((1150, 970, 804, 645)):
        samples.append(dict(latitude=lat+1123/111195, longitude=lon+x/(111195*math.cos(math.radians(lat))),
                            observed_at=(WHEN+timedelta(seconds=i*5)).isoformat(), ground=True,
                            heading=270, groundspeed=63, break_before=False))
    return dict(phase="taxi_in", taxi_replay=True, replay_progress=.75, replay_seconds=15., replay_duration=20.,
                taxi_points=samples, taxi_coverage=dict(hits=4, samples=5), taxi_replays=["taxi_in","taxi_out"],
                position_source="ADSB.lol", position_age_seconds=0, observed_at=samples[-1]["observed_at"],
                longitude=samples[-1]["longitude"], latitude=samples[-1]["latitude"], altitude_feet=None,
                origin="NAS", destination=code, origin_lonlat=_airports()["NAS"], destination_lonlat=_airports()[code],
                number="DL 123", heading_degrees=270, groundspeed_knots=63, weather=None, weather_station=None)


def test_ground_track_does_not_draw_across_a_drop_or_airborne_sample():
    scene = _scene()
    points = scene["taxi_points"]
    centre = chart.airfield("ATL")["origin"]
    paths = segments(points, centre)
    assert len(paths) == 1 and paths[0][0].xy == pytest.approx((1150,-1123))
    points[2]["break_before"] = True
    paths = segments(points, centre)
    assert [len(section) for section in paths] == [2, 2]
    line = Image.new("RGB", (1200,40))
    draw_track(ImageDraw.Draw(line), paths, lambda p:(round(p[0]),20), 1)
    assert line.getpixel((1030,20)) == line.getpixel((700,20)) == (66,255,219)
    assert line.getpixel((880,20)) == (0,0,0)
    for bad in ({"ground":False}, {"observed_at":"?"}, {"latitude":float("nan")}):
        invalid = [*points[:2], points[2] | bad, points[3]]
        assert [len(section) for section in segments(invalid, centre)] == [2,1]


def test_collector_can_thin_slow_sequences_but_never_join_old_untagged_fixes():
    p = _scene()["taxi_points"][0]
    q = p | {"observed_at": (WHEN+timedelta(seconds=45)).isoformat()}
    centre = chart.airfield("ATL")["origin"]
    assert len(segments([p, q], centre)) == 1
    del q["break_before"]
    assert len(segments([p, q], centre)) == 2
    assert project(-179.999, 0, (179.999,0)) == pytest.approx((222.39,0))


def test_runway_highlight_requires_unambiguous_continuous_fast_alignment():
    runway = ("09/27", [(0,0),(1200,0)])
    path = [Fix((x,0),i*4,65) for i,x in enumerate((90,241,366))]
    assert likely_strip([path], [runway]) == runway
    assert not likely_strip([path], [runway, ("other",[(0,15),(1200,15)])])
    assert not likely_strip([path[:2],path[2:]], [runway])
    assert not likely_strip([[f._replace(knots=24) for f in path]], [runway])
    assert not likely_strip([[f._replace(xy=(f.xy[0],45)) for f in path]], [runway])
    assert not likely_strip([[f._replace(xy=(143,f.xy[0]-241)) for f in path]], [runway])


def test_replay_uses_stable_chart_bounds_and_never_draws_the_sample_route():
    scene = _scene()
    points = scene["taxi_points"]
    x, y = zip(*((p["longitude"],p["latitude"]) for p in points))
    scene.update(taxi_bounds=(min(x),min(y),max(x),max(y)), preview=True)
    first = scene | dict(taxi_points=points[:1], latitude=y[0], longitude=x[0])
    chart._replay_pavement.cache_clear()
    with patch.object(chart,"_sample_path", side_effect=AssertionError), patch.object(chart,"_plane") as plane:
        before = chart.surface_map(first, "destination", 548,344)
        after = chart.surface_map(scene, "destination", 548,344)
    assert chart._replay_pavement.cache_info().hits == 1
    assert before.tobytes() != after.tobytes()
    assert plane.call_args_list[0].args[1] > plane.call_args_list[1].args[1]


@pytest.mark.parametrize("code", ["ATL","VPS"])
def test_both_detailed_and_runway_only_replays_have_attribution_and_a_clock(code,monkeypatch):
    scene = _scene(code)
    labels = []
    original = ImageDraw.ImageDraw.text
    def record(self, xy, text, *args, **kwargs):
        labels.append(text)
        return original(self, xy, text, *args, **kwargs)
    monkeypatch.setattr(ImageDraw.ImageDraw,"text",record)
    hud(scene,(1440,730),False,False)
    assert {"ARRIVAL REPLAY", code+"   /   RECORDED TRACK", "0:15  /  0:20", "T    /    NEXT TAXI"} <= set(labels)
    assert any("ADSB.lol" in s and "4 OF 5" in s for s in labels)
    assert any("ADSB.lol" in s and "ODbL 1.0" in s for s in labels)
    assert not any("JUST NOW" in s for s in labels)
    assert ("© OpenStreetMap contributors" in labels) == (code=="ATL")
    if code=="ATL":
        assert "POSSIBLE RWY 08R/26L" in labels
    labels.clear()
    unknown = scene | {"taxi_gap":True, "heading_degrees":None, "groundspeed_knots":None}
    hud(unknown,(960,487),False,False)
    assert any("SIGNAL GAP" in s for s in labels)
    assert _pavement(unknown,1.) == 0
    bearing = unknown | {"taxi_gap":False,"taxi_bearing":90}
    assert _heading(bearing) == pytest.approx(math.pi/2)
    assert _heading(bearing | {"heading_degrees":0}) == 0
    assert _heading(bearing | {"taxi_gap":True}) == 0


def test_small_board_shows_recording_and_preserves_footer():
    scene = _scene()
    assert replay_clock(scene) == "0:15  /  0:20"
    assert replay_hint(scene) == "NEXT TAXI"
    assert replay_hint(scene | {"phase":"taxi_out"}) == "EXIT REPLAY"
    assert replay_hint(scene | {"taxi_replay":False}) == "TAXI REPLAY"
    board = Image.new("RGB",render.BASE_SIZE,(32,41,54))
    bottom = (0,231,512,256)
    old = board.crop(bottom).tobytes()
    with patch.object(render,"_text",wraps=render._text) as text:
        render._flight_scene_board(ImageDraw.Draw(board),{},WHEN,scene,board)
    labels = {call.args[2] for call in text.call_args_list}
    assert {"T / NEXT TAXI","ADSB.LOL / TAXI REPLAY","REPLAY   0:15  /  0:20"} <= labels
    assert render.CYAN in set(board.crop((203,127,496,206)).getdata())
    assert board.crop(bottom).tobytes() == old
