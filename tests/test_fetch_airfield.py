"""Exercise the maintenance fetcher without downloading public extracts."""
import hashlib
from io import BytesIO
from pathlib import Path
import runpy
from types import SimpleNamespace

from PIL import Image
import pytest


fetcher = runpy.run_path(str(Path(__file__).resolve().parents[1]/"scripts"/"fetch-airfield.py"))
sources, fetch = fetcher["sources"], fetcher["fetch"]
ATL = ("ATL", "north-america/us/georgia", "261213")


def test_sources_pin_the_snapshot_and_match_the_builder_origin():
    url, tiles = sources(*ATL)
    assert url.endswith("/north-america/us/georgia/georgia-261213.osm.pbf")
    assert len(tiles) == 9 and tiles["e-1087-1641.png"].endswith("/12/1087/1641.png")
    assert sources("NAS", "central-america/bahamas", "latest")[0].endswith("/bahamas-latest.osm.pbf")
    for args in (("../", ATL[1], ATL[2]), ("ATL", "central-america/bahamas", ATL[2]),
                 ("NAS", "https://example.org", "latest"), ("NAS", "../a", "latest"),
                 ("ATL", ATL[1], "260231")):
        with pytest.raises(ValueError):
            sources(*args)


@pytest.mark.parametrize("error", ["checksum", "bad_tile", "truncated", None])
def test_fetch_stages_all_inputs_before_publishing(tmp_path, monkeypatch, error):
    pbf = b"test-protobuf"
    buf = BytesIO()
    Image.new("RGB", (256, 256)).save(buf, "PNG")
    url, tiles = sources(*ATL)
    dest = tmp_path/"ATL.osm.pbf"
    dest.write_bytes(b"previous")

    def reply(address, timeout):
        if address == url+".md5":
            data = hashlib.md5(pbf).hexdigest().encode()+b"  georgia.osm.pbf\n"
        elif address == url:
            data = b"changed" if error == "checksum" else pbf
        else:
            assert address in tiles.values()
            data = buf.getvalue()[:35] if error == "bad_tile" else buf.getvalue()
        stream = BytesIO(data)
        stream.headers = {"Content-Length": str(len(data)+int(error == "truncated"))}
        stream.status = 200
        return stream

    monkeypatch.setitem(fetch.__globals__, "build_opener", lambda _: SimpleNamespace(open=reply))
    if error:
        with pytest.raises((ValueError, OSError, SyntaxError)):
            fetch(tmp_path, *ATL)
        assert list(tmp_path.iterdir()) == [dest]
        assert dest.read_bytes() == b"previous"
    else:
        fetch(tmp_path, *ATL)
        assert dest.read_bytes() == pbf
        assert all((tmp_path/name).read_bytes() == buf.getvalue() for name in tiles)
