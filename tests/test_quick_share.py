"""Temporary sharing and authorization across the three separate principals."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import http.client
import io
import time
from unittest.mock import Mock, patch

from PIL import Image
import pytest

from flightwall.display import BackendConnection
from flightwall.quick_share import _next_picture, _picture
from flightwall.remote import RemoteServer
from flightwall.share_viewer import ShareViewer
from test_family_companion import phone, join
from test_onboarding import Handler, ORIGIN, ADMIN


def _image(fmt="PNG", size=(60, 24)):
    out = io.BytesIO()
    exif = Image.Exif()
    exif[270] = "Test only"
    Image.new("RGB", size, (55, 86, 172)).save(out, fmt, exif=exif)
    return out.getvalue()


def send(phone, action="photo", raw=None, **headers):
    data = raw if raw is not None else _image()
    h = Handler(None, {"X-Flight-Wall": "family", "Cookie": phone.cookie, "Content-Type": "application/octet-stream",
                       "X-Share-Seconds": "30" if action != "frame" else None, **headers})
    h.headers.replace_header("Content-Length", str(len(data)))
    h.rfile = io.BytesIO(data)
    assert phone.router.handle(h, "POST", "/companion/share-" + action)
    return h


def test_desktop_pair_does_not_replace_mobile(phone):
    join(phone, "chris")
    mobile = phone.cookie
    join(phone, "chris", device="tablet")
    tablet = phone.cookie
    join(phone, "chris", device="desktop")
    assert phone("state").value()["session"]["device"] == "desktop"
    assert phone("state", Cookie=mobile).value()["session"]["device"] == "phone"
    assert phone("state", Cookie=tablet).value()["session"]["device"] == "tablet"
    res = send(phone)
    assert res.status == 200
    share = phone.router.companion.share
    assert res.value() == share.state() == phone("state", Cookie=mobile).value()["share"]
    assert set(res.value()) == {"id", "kind", "until"}
    assert res.value()["kind"] == "photo"
    seq, jpeg = share.read(res.value()["id"], 0)
    assert seq == 1 and jpeg.startswith(b"\xff\xd8") and b"Exif" not in jpeg
    assert phone("share-stop", Cookie=tablet).status == 200
    assert share.state() is None
    assert not list(phone.router.data_dir.rglob("*.jpg"))


def test_stop_is_bound_to_presentation_not_slot(phone):
    join(phone)
    key = send(phone).value()["id"]
    next_share = send(phone, **{"X-Share-Seconds": "0"}).value()
    assert next_share["until"] is None
    assert phone("share-stop", {"id": key}).status == 200
    assert phone("share-state").value()["share"] == next_share
    assert phone("share-stop", {"id": None}).status == 400
    join(phone)
    assert phone("share-state").value()["share"] is None
    assert phone.router.companion.share.read(key, 0) is None


def test_fail_closed_on_revoke_guest_and_timeout(phone):
    join(phone)
    share = phone.router.companion.share
    send(phone)
    share.deadline = 0
    assert share.state() is None
    send(phone)
    phone.runtime.config.update({"guest_mode": True})
    assert share.state() is None and send(phone).status == 403
    phone.runtime.config.update({"guest_mode": False})
    assert send(phone).status == 200
    phone.router.companion.admin({"person": "lisa", "action": "revoke"})
    assert share.state() is None and send(phone).status == 401


def test_live_limited_to_its_paired_browser_and_latest_frame(phone):
    join(phone)
    other = phone.cookie
    join(phone, device="desktop")
    share = phone.router.companion.share
    for seconds in (3, False, -1, "30", 0.0):
        assert phone("share-live", {"seconds": seconds}).status == 400
    meta = phone("share-live", {"seconds": 120}).value()
    headers = {"X-Share-ID": meta["id"]}
    jpeg = _image("JPEG")
    assert send(phone, "frame", jpeg, Cookie=other, **headers).status == 409
    assert send(phone, "frame", jpeg, **headers).status == 200
    assert share.read(meta["id"], 0)[0] == 1
    share.last_input -= 1
    assert send(phone, "frame", _image("JPEG", (1080, 1920)), **headers).status == 200
    assert share.read(meta["id"], 1)[0] == 2
    share.last_input -= 1
    assert send(phone, "frame", _image("JPEG", (1921, 1080)), **headers).status == 400
    share.fresh_until = 0
    assert send(phone, "frame", jpeg, **headers).status == 409
    assert share.state() is None


def test_tray_key_cannot_pair_peek_upload_video_or_change_settings(phone):
    secret = "z" * 43
    h = {"X-Flight-Wall": "desktop", "Cookie": None, "Origin": None, "Authorization": "Bearer " + secret}
    assert send(phone, **h).status == 403
    digest = phone.router.data_dir / "desktop-share.sha256"
    digest.write_bytes(hashlib.sha256(secret.encode()).hexdigest().encode())
    digest.chmod(0o600)
    assert send(phone, **h).status == 200
    share = phone.router.companion.share
    assert share.state()
    for action in ("pair", "state", "share-state", "apply", "audio", "photo", "share-video"):
        assert phone(action, **h).status == 403
    assert send(phone, **(h | {"Origin": ORIGIN})).status == 403
    assert send(phone, **(h | {"Cookie": "test"})).status == 403
    assert send(phone, **(h | {"Authorization": "Bearer " + ADMIN})).status == 403
    assert phone("share-stop", **h).status == 200
    assert share.state() is None
    send(phone, **h)
    digest.unlink()
    assert share.state() is None


def test_desktop_live_isolated_from_browser_and_previous_stream(phone):
    join(phone)
    secret = "x" * 43
    h = {"X-Flight-Wall": "desktop", "Cookie": None, "Origin": None, "Authorization": "Bearer " + secret}
    digest = phone.router.data_dir / "desktop-share.sha256"
    digest.write_bytes(hashlib.sha256(secret.encode()).hexdigest().encode())
    digest.chmod(0o600)
    for invalid in ({"Origin": ORIGIN}, {"Cookie": phone.cookie}, {"Authorization": "Bearer " + ADMIN}):
        assert phone("share-live", {"seconds": 120}, **(h | invalid)).status == 403
    meta = phone("share-live", {"seconds": 120}, **h).value()
    assert meta["kind"] == "live"
    fields = {"X-Share-ID": meta["id"]}
    jpeg = _image("JPEG")
    assert send(phone, "frame", jpeg, **fields).status == 409
    assert send(phone, "frame", jpeg, **fields, **h).status == 200
    other = phone("share-live", {"seconds": 30}).value()
    assert send(phone, "frame", jpeg, **fields, **h).status == 409
    assert send(phone, "frame", jpeg, **{"X-Share-ID": other["id"]}, **h).status == 409
    assert phone("share-stop", {"id": meta["id"]}, **h).status == 200
    assert phone("share-state").value()["share"] == other
    phone("share-live", {"seconds": 0}, **h)
    digest.unlink()
    assert phone.router.companion.share.state() is None


def test_screen_jpeg_single_decode_and_metadata_fallback():
    buf = io.BytesIO()
    Image.new("RGB", (1920, 1080), "navy").save(buf, "JPEG")
    raw = buf.getvalue()
    assert _picture(raw, True) is raw
    assert b"Exif" not in _picture(_image("JPEG"), True)
    for invalid in (raw[:-2], _image("JPEG", (1081, 1081)), _image("PNG")):
        with pytest.raises((ValueError, OSError)):
            _picture(invalid, True)


def test_live_thirty_fps_jitter_recovery_and_http_reuse(phone):
    join(phone)
    api = RemoteServer(phone.router.data_dir, phone.runtime.config.get, {}, port=0).start()
    api._onboarding = phone.router
    stream = phone.router.companion.share
    buf = io.BytesIO()
    Image.new("RGB", (100, 50), "green").save(buf, "JPEG")
    jpeg = buf.getvalue()
    timestamp = time.monotonic()
    try:
        with patch("flightwall.quick_share.time.monotonic", return_value=timestamp) as clock:
            meta = phone("share-live", {"seconds": 30}).value()
            headers = {"Host": "board.example.test", "Origin": ORIGIN, "Cookie": phone.cookie,
                       "X-Flight-Wall": "family", "Content-Type": "application/octet-stream", "X-Share-ID": meta["id"]}
            with closing(http.client.HTTPConnection("127.0.0.1", api.address[1], timeout=3)) as client:
                client.connect()
                initial = client.sock
                for idx in range(60):
                    clock.return_value = timestamp + idx / 30 + (idx % 2) * .02
                    client.request("POST", "/companion/share-frame", jpeg, headers)
                    with client.getresponse() as response:
                        assert response.status == 200 and client.sock is initial
                        response.read()
                assert stream.read(meta["id"], 0) == (60, jpeg)
                for _ in range(3):
                    result = send(phone, "frame", jpeg, **{"X-Share-ID": meta["id"]})
                assert result.status == 429 and result.close_connection
                clock.return_value += .1
                assert send(phone, "frame", jpeg, **{"X-Share-ID": meta["id"]}).status == 200
                client.request("POST", "/companion/share-frame", jpeg, headers | {"Authorization": "invalid"})
                with client.getresponse() as response:
                    assert response.status == 403 and response.will_close
                    response.read()
    finally:
        api.stop()


@pytest.mark.parametrize("patches", [{"Transfer-Encoding": "chunked"}, {"Content-Encoding": "gzip"},
                                     {"X-Share-Seconds": "1"}, {"Content-Type": "image/png"},
                                     {"X-Share-Seconds": None}, {"X-Share-ID": "x"}])
def test_invalid_media_headers(phone, patches):
    join(phone)
    assert send(phone, **patches).status == 400
    assert send(phone, raw=b"not a picture").status == 400
    assert phone("share-state").value() == {"share": None, "boardState": "unavailable"}


def test_stop_while_photo_is_decoding_does_not_resume(phone):
    join(phone)
    def slow_decode(*args):
        phone("share-stop")
        return b"discarded"
    with patch("flightwall.quick_share._picture", side_effect=slow_decode):
        assert send(phone).status == 409
    assert phone("share-state").value()["share"] is None


def test_movie_multipart_reader():
    frame = _image("JPEG")
    part = b"--ffmpeg\r\nContent-type: image/jpeg\r\nContent-length: %d\r\n\r\n" % len(frame) + frame
    stream = io.BytesIO(part + b"\r\n" + part)
    assert _next_picture(stream) == frame == _next_picture(stream)
    with pytest.raises(ValueError):
        _next_picture(io.BytesIO(part[:-10]))


def test_share_first_seen_asleep_does_not_surface_after_wake():
    connection = Mock()
    viewer = ShareViewer(connection)
    info = {"quick_share": {"id": "a"*32, "kind": "photo", "until": None}}
    config = {"guest_mode": False, "demo": False}
    for allowed in (False, False, True):
        assert viewer.frame(info, config, time.monotonic(), datetime.now(timezone.utc), allowed=allowed) is None
        assert not viewer.active
    for _ in range(50):
        if connection.request.called:
            break
        time.sleep(.01)
    connection.request.assert_called_once_with("quick-share/stop", {"id": "a"*32})


def test_native_loopback_presentation_and_escape(phone):
    join(phone)
    cfg = phone.runtime.config.get()
    api = RemoteServer(phone.router.data_dir, phone.runtime.config.get, {
        "get_display_status": lambda: {"config": cfg}, "get_status": lambda: {"ok": True}}, port=0).start()
    api._onboarding = phone.router
    connection = BackendConnection(phone.router.data_dir, {"control_port": api.address[1]})
    viewer = ShareViewer(connection)
    try:
        key = send(phone).value()["id"]
        assert "quick_share" not in connection.request("status")
        state = connection.status()
        assert state["quick_share"]["id"] == key
        for extras in ({"Origin": ORIGIN}, {"Authorization": "Bearer " + api._alexa_key}, {"Host": "board.example.test"}):
            with closing(http.client.HTTPConnection("127.0.0.1", api.address[1], timeout=2)) as client:
                client.request("GET", f"/api/v1/quick-share/{key}/0",
                               headers={"Authorization": "Bearer " + ADMIN, **extras})
                assert client.getresponse().status in (401, 403)
        for _ in range(100):
            frame = viewer.frame(state, cfg, time.monotonic(), datetime.now(timezone.utc), allowed=True)
            if frame is not None:
                break
            time.sleep(.02)
        assert frame and frame.size == (60, 24) and viewer.active
        viewer.dismiss()
        assert viewer.frame(state, cfg, time.monotonic(), datetime.now(timezone.utc), allowed=True) is None
        assert not viewer.active
        for _ in range(50):
            if not phone.router.companion.share.state():
                break
            time.sleep(.02)
        assert "quick_share" not in connection.status()
    finally:
        viewer.close()
        api.stop()
