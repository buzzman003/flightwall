"""Airport-centred illustrations, independent of roster and map downloads."""
from pathlib import Path
import runpy

from PIL import Image
import pytest

from flightwall import flight_horizon as horizon
from flightwall.operating_map import _airports


def band(code, offset=0.):
    point = _airports()[code]
    return horizon.ridge_band(dict(phase="taxi_out", origin=code, origin_lonlat=point,
                                   latitude=point[1]+offset, longitude=point[0]))


def test_atlas_order_and_fade():
    atlas = horizon.ridge_atlas()
    assert atlas.mode == "RGBA" and atlas.size == (1024, 64)
    assert band("ATL") == (0., 0., 0.)
    for code in horizon.FIELDS:
        row, step, opacity = band(code)
        assert (row * atlas.height - .5) == horizon.FIELDS.index(code)*16
        assert step * atlas.height * 1500 == pytest.approx(15)
        assert opacity == 1. and 0. < band(code, .12)[2] < 1. and band(code, .25)[2] == 0.
        # A higher viewpoint must never raise the apparent terrain.
        y = int(row * atlas.height)
        prev = atlas.crop((0, y, 1024, y+1)).tobytes()
        assert max(prev) > 0
        for offset in range(1, 16):
            line = atlas.crop((0, y+offset, 1024, y+offset+1)).tobytes()
            assert all(b <= a for a, b in zip(prev, line))
            prev = line


def test_atlas_compass_and_channel_order():
    atlas = horizon.ridge_atlas()

    def slope(code, heading):
        return atlas.getpixel((int(heading/360*1024), int(band(code)[0]*64)))

    # Far peak southeast of Seattle. Los Angeles has open water west
    # of the field. Salt Lake City's most prominent ridges are east.
    assert slope("SEA", 148)[3] > 60
    assert max(slope("LAX", 270)) == 0
    assert max(slope("SLC", 90)) > max(slope("SLC", 270))


def test_missing_or_wrong_atlas_has_no_silhouette(tmp_path, monkeypatch):
    path = tmp_path / "ridges.png"
    monkeypatch.setattr(horizon, "ATLAS", path)
    load = horizon.ridge_atlas.__wrapped__
    assert load().getbbox() is None
    Image.new("RGBA", (64, 64), "red").save(path)
    assert load().getbbox() is None
    path.write_bytes(b"bad data")
    assert load().getbbox() is None


def test_raw_tile_decode_and_geodesic_curvature(tmp_path):
    tool = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "build-horizon.py"))
    Image.new("RGB", (256, 256), (128, 10, 128)).save(tmp_path / "9-0-0.png")
    _, samples = tool["tile"](tmp_path, (0, 0), False)
    assert samples[0] == 10.5
    # Flat sea-level terrain must have no ridge in any range band.
    level = {key: [0.] * 65536 for key in tool["tiles"](0., 0.)}
    assert list(tool["profile"](level, 0., 0., 0., 0.)) == [[0]*16]*4
