"""Exercise the private Companion upload route using synthetic JPEGs only."""
from http.client import HTTPConnection
import io
import json
from random import Random

from PIL import Image
import pytest

from flightwall.couple_photos import MAX_UPLOAD
from flightwall.remote import RemoteServer
from test_family_companion import join, phone
from test_onboarding import Handler, ORIGIN


def _jpeg():
    image = Image.frombytes("RGB", (512, 288), Random(197).randbytes(512 * 288 * 3))
    stream = io.BytesIO()
    exif = Image.Exif()
    exif[270] = "PRIVATE TEST CAPTION"
    image.save(stream, "JPEG", quality=92, exif=exif)
    return stream.getvalue()


@pytest.fixture
def gallery(phone, tmp_path):
    folder = tmp_path / "couple-photos"
    folder.mkdir(mode=0o700)
    phone.runtime.config.update({"couple_photos_enabled": True})
    join(phone, person="lisa", device="tablet")
    return folder


def _post(phone, **overrides):
    payload = _jpeg()
    handler = Handler(None, {"Cookie": phone.cookie, "X-Flight-Wall": "family",
                             "Content-Type": "image/jpeg", **overrides})
    handler.headers.replace_header("Content-Length", str(len(payload)))
    handler.rfile = io.BytesIO(payload)
    return handler


def test_paired_photo_upload_over_real_loopback_is_write_only_and_retry_safe(phone, gallery, tmp_path):
    # Exercise the binary upload path beyond the general JSON request limit.
    jpeg = _jpeg()
    assert len(jpeg) > 65536
    server = RemoteServer(tmp_path, phone.runtime.config.get, phone.router.callbacks, port=0).start()

    def request(method, path, data=None):
        conn = HTTPConnection(*server.address, timeout=5)
        try:
            conn.request(method, path, data, {"Host": "board.example.test", "Origin": ORIGIN,
                         "X-Flight-Wall": "family", "Content-Type": "image/jpeg", "Cookie": phone.cookie})
            res = conn.getresponse()
            assert res.getheader("Cache-Control") == "no-store"
            return res.status, res.read()
        finally:
            conn.close()

    try:
        status, script = request("GET", "/companion/photo-upload.js")
        assert status == 200 and b"/companion/photo" in script
        for _ in range(2):
            status, body = request("POST", "/companion/photo", jpeg)
            assert status == 200 and json.loads(body) == {"saved": True}
        assert list(gallery.glob("*.jpg")) == [gallery / "101.jpg"]
        stored = (gallery / "101.jpg").read_bytes()
        assert b"PRIVATE TEST CAPTION" not in stored
        for path in ("/companion/photo", "/companion/photo/101.jpg", "/companion/couple-photos/101.jpg"):
            status, body = request("GET", path)
            assert status == 403 and stored not in body
    finally:
        server.stop()


@pytest.mark.parametrize("headers,expected", [
    ({"Cookie": ""}, 401), ({"Origin": "https://other.example.test"}, 403),
    ({"X-Flight-Wall": None}, 403), ({"Authorization": "Bearer synthetic"}, 403),
    ({"Transfer-Encoding": "chunked"}, 400), ({"Content-Type": "image/png"}, 400),
    ({"Content-Length": "1000"}, 400),
])
def test_unauthorized_or_malformed_photo_rejected_before_body_read(phone, gallery, headers, expected):
    handler = _post(phone, **headers)
    assert phone.router.handle(handler, "POST", "/companion/photo")
    assert handler.status == expected and handler.rfile.tell() == 0 and handler.close_connection
    assert not list(gallery.iterdir())


@pytest.mark.parametrize("case", ["missing", "oversized", "truncated", "duplicate_type", "invalid_jpeg"])
def test_invalid_photo_never_changes_album(phone, gallery, case):
    handler = _post(phone)
    if case == "missing":
        del handler.headers["Content-Length"]
    elif case == "oversized":
        handler.headers.replace_header("Content-Length", str(MAX_UPLOAD + 1))
    elif case == "truncated":
        handler.rfile = io.BytesIO(b"short")
    elif case == "duplicate_type":
        handler.headers["Content-Type"] = "image/jpeg"
    else:
        handler.headers.replace_header("Content-Length", "5")
        handler.rfile = io.BytesIO(b"bogus")
    assert phone.router.handle(handler, "POST", "/companion/photo")
    assert handler.status == 400 and not list(gallery.iterdir())


@pytest.mark.parametrize("change", ["guest_mode", "demo", "couple_photos_enabled", "revoked"])
def test_upload_revalidates_person_and_private_mode_after_body_read(phone, gallery, change):
    handler = _post(phone)

    class DelayedUpload(io.BytesIO):
        def read(self, length):
            if change == "revoked":
                phone.router.companion.admin({"person": "lisa", "device": "tablet", "action": "revoke"})
            else:
                phone.runtime.config.update({change: change != "couple_photos_enabled"})
            return super().read(length)

    handler.rfile = DelayedUpload(handler.rfile.getvalue())
    assert phone.router.handle(handler, "POST", "/companion/photo")
    assert handler.status == 403 and not list(gallery.iterdir())
