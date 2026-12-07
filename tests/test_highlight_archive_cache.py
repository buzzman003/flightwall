"""Keep short local camera copies private and bounded."""

from datetime import datetime, timedelta, timezone
import os
import stat
import sys
from types import SimpleNamespace as Value
from zoneinfo import ZoneInfo

import pytest

from integrations.home_assistant.custom_components import flightwall_highlights as highlights


NOW = datetime(2026, 12, 6, 20, 45, tzinfo=timezone.utc)
requires_posix = pytest.mark.skipif(sys.platform == "win32", reason="The private exchange runs on Linux")


def clip(ident, minutes):
    return Value(id=ident * 32, at=NOW - timedelta(minutes=minutes), row=Value(size_bytes=6))


def enable(exchange):
    marker = exchange.root / "cache-enabled"
    marker.touch(mode=0o600)
    return marker


def store(exchange, row):
    temporary = exchange.root / ".synthetic.mp4"
    temporary.write_bytes(b"sample")
    temporary.chmod(0o600)
    return exchange.store_archive(row, temporary, NOW)


@requires_posix
def test_cache_opt_in_private_copy_and_lease_recheck(tmp_path, monkeypatch):
    exchange = highlights._Exchange(tmp_path / "exchange")
    exchange.prepare()
    monkeypatch.setattr(highlights, "MIN_ARCHIVE_FREE", 1)
    source, other = clip("a", 2), clip("a", 3)
    assert not exchange.cache_enabled()
    assert store(exchange, source) is None
    marker = exchange.root / "cache-enabled"
    marker.symlink_to(".synthetic.mp4")
    assert not exchange.cache_enabled()
    marker.unlink()
    enable(exchange)
    assert exchange.cache_enabled()
    cached = store(exchange, source)
    assert cached == exchange.cached_clip(source, NOW)
    assert exchange.cached_clip(other, NOW) is None
    assert stat.S_IMODE(cached.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(cached.stat().st_mode) == 0o600
    request = highlights._Request(source.id, "b" * 32)
    with pytest.raises(ValueError, match="request ended"):
        exchange.publish_cached(cached, request)
    exchange.write("request.json", request.reply("unused"))
    exchange.publish_cached(cached, request)
    ready = exchange.root / f"clip-{request.nonce}.mp4"
    assert ready.read_bytes() == b"sample" == cached.read_bytes()
    assert ready.stat().st_nlink == cached.stat().st_nlink == 1
    assert ready.stat().st_ino != cached.stat().st_ino
    exchange.clear_media()
    assert cached.is_file() and not ready.exists()


@requires_posix
def test_cache_expiry_uses_event_timestamp_and_protects_newest_on_budget(tmp_path, monkeypatch):
    exchange = highlights._Exchange(tmp_path / "exchange")
    exchange.prepare()
    enable(exchange)
    monkeypatch.setattr(highlights, "MIN_ARCHIVE_FREE", 1)
    monkeypatch.setattr(highlights, "MAX_ARCHIVE_BYTES", 12)
    initial = store(exchange, clip("a", 10))
    late = store(exchange, clip("b", 2))
    assert initial.is_file() and late.is_file()
    assert store(exchange, clip("c", 14)) is None
    newest = store(exchange, clip("d", 1))
    assert not initial.exists() and newest.is_file()
    os.utime(late, (0, 0))
    limit = clip("b", 2).at + timedelta(hours=48)
    assert exchange.cached_clip(clip("b", 2), limit - timedelta(microseconds=1)) == late
    assert exchange.cached_clip(clip("b", 2), limit) is None
    assert exchange.prune_archive(limit) == [(clip("d", 1).at, newest, 6)]
    assert not late.exists()
    cached = exchange._archive_path(clip("f", 0))
    cached.symlink_to(newest)
    assert exchange.cached_clip(clip("f", 0), NOW) is None
    exchange.prune_archive(NOW)
    assert not cached.is_symlink() and newest.read_bytes() == b"sample"


@requires_posix
def test_no_archive_transfer_or_storage_below_disk_reserve(tmp_path, monkeypatch):
    exchange = highlights._Exchange(tmp_path / "exchange")
    exchange.prepare()
    enable(exchange)
    monkeypatch.setattr(highlights.shutil, "disk_usage", lambda _path: Value(free=highlights.MIN_ARCHIVE_FREE - 1))
    source = clip("a", 2)
    assert not exchange.archive_has_room(source, NOW)
    assert store(exchange, source) is None
    assert not exchange.cached_clip(source, NOW)


def test_archive_reserves_upper_bound_when_homebase_omits_size(tmp_path, monkeypatch):
    exchange = highlights._Exchange(tmp_path / "exchange")
    source = clip("a", 2)
    source.row = Value(device_sn="test-camera")
    monkeypatch.setattr(exchange, "_check", lambda: None)
    free = highlights.MIN_ARCHIVE_FREE + highlights.MAX_BYTES * 3
    monkeypatch.setattr(highlights.shutil, "disk_usage", lambda _path: Value(free=free))
    recorded = []
    monkeypatch.setattr(exchange, "_archive_evictions", lambda _row, size, _now: recorded.append(size) or [])
    assert exchange.archive_has_room(source, NOW)
    assert recorded == [highlights.MAX_BYTES]


def test_cached_recording_is_ready_for_private_count_without_homebase_request(monkeypatch):
    source, actions = clip("a", 2), []

    async def executor(operation, *args):
        return operation(*args)

    async def stage(*_args):
        pytest.fail("A cached clip should never be fetched from HomeBase again")

    async def analyze(item, path):
        actions.append((item.id, path))

    exchange = Value(cache_enabled=lambda: True, cached_clip=lambda row, _now: "private.mp4" if row is source else None)
    broker = highlights._Broker(Value(async_add_executor_job=executor), exchange, ZoneInfo("UTC"))
    monkeypatch.setattr(highlights, "_stage_recording", stage)
    monkeypatch.setattr(broker, "_needs_analysis", lambda _row, _now: True, raising=False)
    monkeypatch.setattr(broker, "_analyze_cached", analyze, raising=False)
    with pytest.raises(StopIteration) as result:
        broker._cache_one(source, NOW).send(None)
    assert result.value.value is True
    assert actions == [(source.id, "private.mp4")]
