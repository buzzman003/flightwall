"""Exact eufy archive joins and the private highlights file exchange."""

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from io import BytesIO
import os
import re
import sys
from types import SimpleNamespace as Value
from zoneinfo import ZoneInfo

from PIL import Image
import pytest

from integrations.home_assistant.custom_components import flightwall_highlights as highlights


ZONE = ZoneInfo("America/Chicago")
NOW = datetime(2026, 12, 5, 18, 0, tzinfo=timezone.utc)
CLIP_AT = NOW - timedelta(days=1)
CAMERA = Value(station=Value(serial="Station"), device_sn="Driveway")


def _event(name="PERSON", authenticated=True, serial="Driveway", record_id=57, path="/archive/example"):
    return Value(
        station_sn="Station", device_sn=serial, record_id=record_id,
        detection=Value(name=name), authenticated=authenticated,
        event_time_ms=int(CLIP_AT.timestamp() * 1000), video_path=path,
        person_name="private upstream name",
    )


def _row(start=CLIP_AT - timedelta(seconds=3), serial="Driveway"):
    return Value(
        station_sn="Station", device_sn=serial, record_id=57,
        video_path="/archive/example", size_bytes=2400,
        times_near=lambda near, zone: (start, start + timedelta(seconds=12)),
        msg_type=1,
    )


def test_only_verified_person_detection_can_label_same_camera_record():
    pairs = {("Station", "Driveway"), ("Station", "Porch")}
    day = CLIP_AT.astimezone(ZONE).date()

    for event in (_event("MOTION"), _event(authenticated=False), _event(serial="Porch")):
        evidence = highlights._person_evidence(event, pairs, NOW, ZONE)
        assert highlights._match(CAMERA, "Driveway", _row(), day, ZONE, evidence) is None

    evidence = highlights._person_evidence(_event("IDENTITY_PERSON"), pairs, NOW, ZONE)
    assert len(evidence) == 2
    assert all(re.fullmatch("[0-9a-f]{32}", key) for key in evidence)
    matched = highlights._match(CAMERA, "Driveway", _row(), day, ZONE, evidence)
    assert (matched.camera, matched.at) == ("Driveway", CLIP_AT)
    assert highlights._match(CAMERA, "Driveway", _row(serial="Porch"), day, ZONE, evidence) is None
    assert highlights._match(CAMERA, "Driveway", _row(CLIP_AT + timedelta(hours=1)), day, ZONE, evidence) is None
    assert highlights._match(CAMERA, "Driveway", _row(), day + timedelta(days=1), ZONE, evidence) is None

    # Some pushes only name the exact recording path.
    no_id = highlights._person_evidence(_event("PERSON", record_id=None), pairs, NOW, ZONE)
    assert highlights._match(CAMERA, "Driveway", _row(), day, ZONE, no_id).id == matched.id


def test_sliding_retention_drops_older_person_metadata():
    first_mobile_midnight = datetime(2026, 12, 5, 6, tzinfo=timezone.utc)
    tags = {
        "old": first_mobile_midnight - timedelta(days=1, seconds=1),
        "yesterday": first_mobile_midnight - timedelta(days=1),
        "today": first_mobile_midnight,
    }
    assert list(highlights._keep_tags(tags, NOW, ZONE)) == ["yesterday", "today"]


def test_playback_request_requires_fresh_day_bound_id_and_nonce():
    base = {"schema": 1, "id": "a" * 32, "nonce": "b" * 32, "requested_at": NOW.isoformat()}
    request = highlights._Request.fresh(base, NOW)
    assert request.reply("ready") == {k: v for k, v in base.items() if k != "requested_at"} | {"status": "ready"}
    for invalid in (
        {"id": "../example.mp4"},
        {"nonce": "c/" * 16},
        {"schema": True},
        {"requested_at": (NOW - timedelta(minutes=1)).isoformat()},
        {"requested_at": NOW.replace(tzinfo=None).isoformat()},
    ):
        assert highlights._Request.fresh(base | invalid, NOW) is None


def test_thumbnail_request_requires_exact_fresh_event_id_and_timestamp():
    payload = {"schema": 1, "id": "a" * 32, "requested_at": NOW.isoformat()}
    assert highlights._ThumbnailRequest.fresh(payload, NOW) == highlights._ThumbnailRequest("a" * 32, NOW)
    for invalid in (
        {"schema": True}, {"id": "../clip.jpg"}, {"requested_at": (NOW - timedelta(minutes=1)).isoformat()},
        {"requested_at": NOW.replace(tzinfo=None).isoformat()}, {"nonce": "b" * 32},
    ):
        assert highlights._ThumbnailRequest.fresh(payload | invalid, NOW) is None


def test_thumbnail_cache_reuses_only_the_requested_verified_event(monkeypatch):
    now = datetime.now(timezone.utc)
    yesterday = now.astimezone(ZONE).date() - timedelta(days=1)
    clip_at = datetime(yesterday.year, yesterday.month, yesterday.day, 12, tzinfo=ZONE)
    captures, published = [], []
    event_id = "a" * 32

    async def executor(func, *args):
        return func(*args)

    async def capture(_hass, _exchange, selected):
        captures.append(selected.at)
        return b"verified jpeg bytes"

    @asynccontextmanager
    async def timeout(_seconds):
        yield

    monkeypatch.setattr(highlights, "_capture_thumbnail", capture)
    monkeypatch.setattr(highlights.asyncio, "timeout", timeout)
    exchange = Value(publish_thumbnail=lambda request, data: published.append((request, data)))
    broker = highlights._Broker(Value(async_add_executor_job=executor), exchange, ZONE)
    broker.selected[event_id] = Value(id=event_id, at=clip_at)
    broker.sampled = now

    async def test():
        await broker._thumbnail(highlights._ThumbnailRequest("b" * 32, now), now, yesterday)
        assert not captures and not published
        first = highlights._ThumbnailRequest(event_id, now)
        second = highlights._ThumbnailRequest(event_id, now + timedelta(seconds=1))
        await broker._thumbnail(first, now, yesterday)
        await broker._thumbnail(second, now, yesterday)
        assert captures == [clip_at]
        assert [request for request, _ in published] == [first, second]
        broker.sampled = now - timedelta(minutes=20)
        await broker._thumbnail(first, now, yesterday)
        assert len(published) == 2

    # Stub collaborators finish immediately without a Windows loopback socket.
    with pytest.raises(StopIteration):
        test().send(None)


def test_thumbnail_is_resized_and_stripped_of_camera_metadata():
    with BytesIO() as source:
        Image.new("RGB", (1600, 900), (15, 60, 90)).save(source, "JPEG", exif=b"Exif\x00\x00sensitive")
        jpeg = highlights._jpeg_thumbnail(source.getvalue())
    assert len(jpeg) <= highlights.THUMB_LIMIT
    with Image.open(BytesIO(jpeg)) as decoded:
        assert decoded.size == (640, 360)
        assert "exif" not in decoded.info


def test_thumbnail_prefers_archive_still_and_extracts_near_trigger_when_missing(monkeypatch, tmp_path):
    class EufyError(Exception):
        pass

    @asynccontextmanager
    async def timeout(_seconds):
        yield

    with BytesIO() as source:
        Image.new("RGB", (320, 180), "blue").save(source, "JPEG")
        original = source.getvalue()
    requested = []

    async def executor(func, *args):
        return func(*args)

    async def still(path, **_limits):
        requested.append(path)
        return Value(is_image=True, data=original)

    async def replay(row, write, *, wait, realtime):
        assert row is selected.row and not wait and not realtime
        requested.append("archive")
        await write(b"verified video prefix")

    async def extract(_hass, source, target, position):
        assert source.read_bytes() == b"verified video prefix"
        requested.append(position)
        target.write_bytes(original)

    monkeypatch.setitem(sys.modules, "eufy_home_security.events",
                       Value(is_station_still_path=lambda path: path == "/zx/event.jpg"))
    monkeypatch.setitem(sys.modules, "eufy_home_security.exceptions", Value(EufySecurityError=EufyError))
    monkeypatch.setattr(highlights.asyncio, "timeout", timeout)
    monkeypatch.setattr(highlights, "_extract_frame", extract)
    hass = Value(async_add_executor_job=executor)
    exchange = Value(root=tmp_path, _check=lambda: None)
    selected = Value(station=Value(async_fetch_still=still, async_play_recording=replay),
                     row=Value(thumb_path="/zx/event.jpg"), trigger_offset=2)

    async def test():
        assert await highlights._capture_thumbnail(hass, exchange, selected)
        selected.row.thumb_path = None
        assert await highlights._capture_thumbnail(hass, exchange, selected)

    with pytest.raises(StopIteration):
        test().send(None)
    assert requested == ["/zx/event.jpg", "archive", 2.5]
    assert list(tmp_path.iterdir()) == []


def test_broker_stages_only_an_explicit_request_for_known_yesterday_clip(monkeypatch):
    staged, replies = [], []
    request = highlights._Request("a" * 32, "b" * 32)
    exchange = Value(
        clear_media=lambda: None,
        respond=lambda submitted, status: replies.append(submitted.reply(status)),
        remove=lambda name: None,
    )

    async def executor(func, *args):
        return func(*args)

    async def stage(_hass, _exchange, submitted, selected, _zone):
        staged.append((submitted, selected))

    monkeypatch.setattr(highlights, "_stage_media", stage)
    broker = highlights._Broker(Value(async_add_executor_job=executor), exchange, ZONE)
    yesterday = CLIP_AT.astimezone(ZONE).date()

    def play():
        # Both collaborators are immediate stubs and need no event loop or socket.
        with pytest.raises(StopIteration):
            broker._play(request, NOW, yesterday).send(None)

    play()
    assert not staged and replies[-1] == request.reply("unavailable")

    chosen = Value(at=CLIP_AT)
    broker.selected[request.id] = chosen
    broker.sampled = NOW - timedelta(minutes=16)
    play()
    assert not staged and replies[-1] == request.reply("unavailable")

    broker.sampled = NOW
    play()
    assert staged == [(request, chosen)]
    assert replies[-1] == request.reply("ready")


@pytest.mark.skipif(sys.platform == "win32", reason="Broker runs in Linux Home Assistant")
def test_exchange_privacy_and_expired_clip_cleanup(tmp_path):
    exchange = highlights._Exchange(tmp_path / "exchange")
    exchange.prepare()
    exchange.write("index.json", {"schema": 1})
    assert exchange.read("index.json", 100) == {"schema": 1}
    assert (exchange.root / "index.json").stat().st_mode & 0o777 == 0o600
    (exchange.root / "request.json").symlink_to("index.json")
    with pytest.raises(OSError):
        exchange.read("request.json", 100)
    exchange.remove("request.json")
    request = highlights._Request("a" * 32, "0" * 32)
    staging = exchange.root / ".highlights-work-test.mp4"
    staging.write_bytes(b"clip")
    with pytest.raises(ValueError, match="request ended"):
        exchange.publish_media(staging, request)
    exchange.write("request.json", request.reply("unused"))
    exchange.publish_media(staging, request)
    clip = exchange.root / ("clip-" + request.nonce + ".mp4")
    exchange.remove("request.json")
    exchange.respond(request, "ready")
    assert not clip.exists()

    clip.touch()
    os.utime(clip, (0, 0))
    exchange.write("playback.json", {"status": "ready"})
    exchange.clear_media(expired_only=True)
    assert not clip.exists()
    assert not (exchange.root / "playback.json").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="Broker runs in Linux Home Assistant")
def test_thumbnail_exchange_rechecks_selection_before_private_publication(tmp_path):
    exchange = highlights._Exchange(tmp_path / "exchange")
    exchange.prepare()
    name = "thumbnail-request.json"
    request = highlights._ThumbnailRequest("a" * 32, NOW)
    file = exchange.root / f"thumb-{request.id}.jpg"
    raw = {"schema": 1, "id": request.id, "requested_at": NOW.isoformat()}
    exchange.write(name, raw | {"requested_at": (NOW + timedelta(seconds=1)).isoformat()})
    exchange.publish_thumbnail(request, b"stale")
    assert not file.exists()
    exchange.write(name, raw)
    exchange.publish_thumbnail(request, b"x" * (highlights.THUMB_LIMIT + 1))
    assert not file.exists()
    exchange.publish_thumbnail(request, b"private jpeg")
    assert file.read_bytes() == b"private jpeg"
    assert file.stat().st_mode & 0o777 == 0o600
    exchange.remove(name)
    exchange.clear_thumbnails()
    assert not file.exists()
