"""Synthetic uploads only. No paired devices, personal videos or provider requests."""
from http.client import HTTPConnection
import io
import json
import os
from types import SimpleNamespace

import pytest

from flightwall import family_media as media
from flightwall.remote import RemoteServer
from test_family_companion import change, join, phone
from test_onboarding import Handler, ORIGIN


@pytest.fixture
def library(phone, tmp_path, monkeypatch):
    (tmp_path / "couple-photos").mkdir(mode=0o700)
    phone.runtime.config.update({"couple_photos_enabled": True})
    join(phone, person="lisa", device="tablet")
    monkeypatch.setattr(media, "_available", lambda: True)
    monkeypatch.setattr(media.shutil, "disk_usage", lambda p: SimpleNamespace(free=40 * 1024**3))

    def synthetic(source, output):
        source.seek(0)
        raw = source.read()
        if not raw.startswith(b"fake"):
            raise ValueError
        output.write(b"converted" + raw[4:].split(b"/")[0])
        return 64.5, True

    monkeypatch.setattr(media, "_normalize", synthetic)
    return tmp_path


def upload(phone, data=b"fake1", **headers):
    h = Handler(None, {"Cookie": phone.cookie, "X-Flight-Wall": "family",
                       "Content-Type": "application/octet-stream", **headers})
    h.headers.replace_header("Content-Length", str(len(data)))
    h.rfile = io.BytesIO(data)
    assert phone.router.handle(h, "POST", "/companion/video")
    return h


def test_companion_video_upload_retry_no_public_reads(phone, library):
    server = RemoteServer(library, phone.runtime.config.get, phone.router.callbacks, port=0).start()

    def send(method, path, data=None):
        connection = HTTPConnection(*server.address, timeout=4)
        try:
            connection.request(method, path, data, {"Host": "board.example.test", "Origin": ORIGIN,
                               "X-Flight-Wall": "family", "Content-Type": "application/octet-stream",
                               "Cookie": phone.cookie})
            response = connection.getresponse()
            assert response.getheader("Cache-Control") == "no-store"
            return response.status, response.read()
        finally:
            connection.close()

    try:
        data = b"fake1/" + b"x" * 300000
        for sample in (data, data, b"fake1/changed-metadata"):
            code, raw = send("POST", "/companion/video", sample)
            assert code == 200 and json.loads(raw)["media"]["count"] == 1
        assert media.videos(library) == ()
        video, = media.videos(library, True)
        assert video.duration == 64.5 and video.has_audio and video.path.read_bytes() == b"converted1"
        assert video.path.parent.name == "lisa" and video.key.encode() not in raw
        for endpoint in ("video", video.path.name, "family-videos/lisa/" + video.path.name):
            code, raw = send("GET", "/companion/" + endpoint)
            assert code == 403 and b"converted" not in raw
        assert len(list((library / "family-videos").rglob("*.mp4"))) == 1
    finally:
        server.stop()


def test_settings_are_shared_but_removal_is_owner_only(phone, library):
    assert media.settings(library) == {"seconds": 30, "muted": True, "volume": 30}
    first = upload(phone).value()["media"]["uploads"][0]
    assert first["hasAudio"] and first["duration"] == 64.5 and len(first["key"]) == 32
    for prefs in [dict(seconds=0, muted=False, volume=81), dict(seconds=10, muted=True, volume=0)]:
        assert phone("apply", change("video_settings", **prefs)).status == 200
        assert media.settings(library) == prefs
    join(phone, "chris")
    state = phone("state").value()["media"]
    assert state["uploads"] == [] and state["count"] == 1 and state["seconds"] == 10
    assert phone("apply", change("remove_video", key=first["key"])).status == 400
    assert phone("apply", change("remove_video", owner="lisa", key=first["key"])).status == 400
    join(phone, "lisa")
    video, = media.videos(library, True)
    result = phone("apply", change("remove_video", key=first["key"]))
    assert result.status == 200 and result.value()["media"]["count"] == 0
    assert not video.path.exists() and not media.videos(library, True)


@pytest.mark.parametrize("fields", [dict(seconds=17), dict(seconds=True), dict(seconds=610),
                                    dict(volume=101), dict(volume=False), dict(muted=0),
                                    dict(owner="chris"), dict(confirm=False)])
def test_video_settings_are_bounded_and_confirmed(phone, library, fields):
    prefs = dict(seconds=30, muted=True, volume=30)
    assert phone("apply", change("video_settings", **prefs) | fields).status == 400
    assert media.settings(library) == prefs


@pytest.mark.parametrize("headers,expected", [
    ({"Cookie": ""}, 401), ({"Origin": "https://bad.example"}, 403), ({"X-Flight-Wall": None}, 403),
    ({"Transfer-Encoding": "chunked"}, 400), ({"Content-Encoding": "gzip"}, 400),
    ({"Content-Type": "text/json"}, 400), ({"Content-Length": "5"}, 400),
])
def test_headers_checked_before_body(phone, library, headers, expected):
    response = upload(phone, **headers)
    assert response.status == expected and response.close_connection and response.rfile.tell() == 0
    assert not (library / "family-videos").exists()


@pytest.mark.parametrize("case", ["guest_mode", "demo", "couple_photos_enabled", "revoked"])
def test_upload_rechecks_permissions_after_encoding(phone, library, monkeypatch, case):
    convert = media._normalize

    def delayed(source, output):
        if case == "revoked":
            phone.router.companion.admin({"person": "lisa", "device": "tablet", "action": "revoke"})
        else:
            phone.runtime.config.update({case: case != "couple_photos_enabled"})
        return convert(source, output)

    monkeypatch.setattr(media, "_normalize", delayed)
    assert upload(phone).status == 403
    assert not list((library / "family-videos" / "lisa").iterdir())
    assert not (library / "family-videos.json").exists()


def test_quota_rollback_and_corruption(phone, library, monkeypatch):
    monkeypatch.setattr(media, "MAX_SLOTS", 2)
    assert upload(phone, b"fakeA").status == 200
    assert upload(phone, b"fakeB").status == 200
    assert upload(phone, b"invalid").status == 400
    assert [v.path.read_bytes() for v in media.videos(library, True)] == [b"convertedB", b"convertedA"]
    with monkeypatch.context() as mp:
        def unavailable(*_):
            raise OSError

        mp.setattr(media, "private_json", unavailable)
        assert upload(phone, b"fakeC").status == 503
        assert len(list((library / "family-videos").rglob("*.mp4"))) == 2
    assert upload(phone, b"fakeC").status == 200
    assert [v.path.read_bytes() for v in media.videos(library, True)] == [b"convertedC", b"convertedB"]
    assert len(list((library / "family-videos").rglob("*.mp4"))) == 2
    (library / "family-videos.json").write_text("malformed")
    assert not media.videos(library, True)
    assert phone("state").value()["media"]["videoEnabled"] is False
    assert upload(phone).status == 400


def test_busy_short_or_oversized_upload_never_consumes_a_slot(phone, library, monkeypatch):
    with media._UPLOAD:
        assert upload(phone).status == 409
    with pytest.raises(ValueError):
        with media.prepare(library, "chris", io.BytesIO(b"fake"), 256):
            pass
    monkeypatch.setattr(media, "MAX_UPLOAD", 3)
    assert upload(phone).status == 400
    monkeypatch.setattr(media, "MAX_UPLOAD", 256)
    monkeypatch.setattr(media.shutil, "disk_usage", lambda p: SimpleNamespace(free=512))
    assert upload(phone).status == 503
    assert not media.videos(library, True)


def test_access_expires_mid_transfer_before_encoding(phone, library, monkeypatch):
    def revoked():
        raise media.Unavailable

    monkeypatch.setattr(media, "_normalize", lambda *_: pytest.fail("Unpaired transfer reached the encoder"))
    with pytest.raises(media.Unavailable):
        with media.prepare(library, "chris", io.BytesIO(b"fake"), 4, check_access=revoked):
            pass
    assert not media.videos(library, True)


@pytest.mark.parametrize("codec,width,height,length", [
    ("hevc", 3840, 2160, 605), ("h264", 4096, 4096, 10), ("h264", 8000, 100, 15),
    ("unknown", 1920, 1080, 32), ("hevc", 1280, 720, "nan"), ("hevc", 1280, 720, 0)
])
def test_probe_rejects_oversize_or_invalid_video(monkeypatch, tmp_path, codec, width, height, length):
    def fake_probe(args, **kwargs):
        assert args[args.index("-protocol_whitelist") + 1] == "fd"
        assert args[args.index("-i") + 1] == "fd:"
        assert args[args.index("-f") + 1] == "mov"
        assert args[args.index("-enable_drefs") + 1] == args[args.index("-use_absolute_path") + 1] == "0"
        assert len(kwargs["pass_fds"]) == 1 and kwargs["timeout"] == 15
        stream = dict(codec_type="video", codec_name=codec, width=width, height=height)
        return SimpleNamespace(stdout=json.dumps(dict(streams=[stream], format=dict(duration=length))))

    monkeypatch.setattr(media.subprocess, "run", fake_probe)
    with (tmp_path / "synthetic").open("w+b") as stream, pytest.raises(ValueError):
        media._probe(stream)


def test_upload_cleans_only_leftover_video_scratch(phone, library):
    folder = media._folder(library, "chris", create=True)
    stale = folder / ".family-video-ab_00000"
    stale.touch(mode=0o600)
    other = folder / ".family-video-unrelated"
    other.touch(mode=0o600)
    assert upload(phone).status == 200
    assert not stale.exists() and other.exists()


@pytest.mark.skipif(os.name != "posix", reason="TV requires Linux descriptors")
def test_reject_changed_files_and_links(phone, library):
    assert upload(phone).status == 200
    video, = media.videos(library, True)
    with os.fdopen(media.open_video(video), "rb") as file:
        assert file.read() == b"converted1"
    backup = video.path.with_suffix(".test")
    video.path.rename(backup)
    video.path.symlink_to(backup)
    assert not media.videos(library, True)
    with pytest.raises((ValueError, OSError)):
        media.open_video(video)
    video.path.unlink()
    video.path.write_bytes(b"unexpected")
    video.path.chmod(0o600)
    with pytest.raises(ValueError):
        media.open_video(video)
