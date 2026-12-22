from datetime import datetime, timezone

import pytest

from flightwall import flight_history as history
from flightwall.flight_scene import _camera
from flightwall.flight_surface import airfield, field_texture
from flightwall.atl_radio import listening_hint
from test_atl_radio import _scene, NOW


def test_illustration_interpolates_only_contiguous_measurements():
    start = int(datetime(2026, 1, 2, tzinfo=timezone.utc).timestamp()*1000)
    a = history._Frame(start, "airborne", start, -84., 34., 18000, 300, 359,
                       True, False, None, None, "B738", None, None, None)
    b = a._replace(at=start+10_000, observed=start+10_000, lat=34.01, heading=1, altitude=18200)
    recording = history.Recording("sample", "DL123", "ATL", "GRR", [a,b])
    half = recording.scene_at(5)
    assert half["latitude"] == 34 and half["heading_degrees"] == 359
    art = half["_render_pose"]
    assert art["latitude"] == pytest.approx(34.005) and art["heading_degrees"] == 0 and art["altitude_feet"] == 18100
    assert _camera(half | art, (800,450), 3)[0]["drift"] == (0.,0.)
    for bad in (b._replace(broken=True), b._replace(adsb=False), b._replace(phase="rollout"),
                b._replace(observed=start), b._replace(lon=-90), b._replace(at=start+50_000)):
        assert not history._art_pose(a, bad, start+5_000)


def test_mapped_atl_centerline_and_threshold_preference():
    tile, _ = field_texture("ATL")
    data = airfield("ATL")
    x,y = next(line[0] for ref,line in data["ways"]["taxiway"] if ref == "M")
    assert tile.getpixel(tuple(round(2048+p*2048/data["radius"]) for p in (x,y))) == (238,186,64)
    scene = _scene(-1429)
    for pt in scene["taxi_points"]:
        pt["longitude"] -= .0108
    scene["longitude"] = scene["taxi_points"][-1]["longitude"]
    assert not listening_hint(scene, NOW)
    assert listening_hint(scene, NOW, include_threshold=True) == "ATL TWR 119.100"
    scene["taxi_points"][-1]["break_before"] = True
    assert not listening_hint(scene, NOW, include_threshold=True)


def test_late_overlay_cannot_repaint_after_seek_or_radio_change():
    from concurrent.futures import Future
    from unittest.mock import Mock
    from flightwall.flight_scene import FlightSceneRenderer

    renderer = FlightSceneRenderer()
    renderer._overlay_worker = Mock()
    future = Future()
    renderer._overlay_worker.submit.return_value = future
    renderer._upload_labels = Mock()
    renderer._raster = Mock(return_value="now")
    def paint(key, critical, elapsed):
        renderer._labels(None, {"history_replay": True}, key, critical, elapsed, (1920, 974),
                         False, True, "test")
    paint(1, "taxi", 0)
    paint(2, "taxi", .28)
    paint(3, "taxi", .55)
    assert renderer._overlay_worker.submit.call_count == 1
    assert renderer._upload_labels.call_count == 1
    future.set_result("stale")
    paint(4, "radio", .56)
    assert renderer._upload_labels.call_count == 2
    renderer._upload_labels.assert_called_with(None, "now", 4)
    assert renderer._pending is None
