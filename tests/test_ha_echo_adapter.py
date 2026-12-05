"""Verify the Home Assistant bridge without running a second service in CI."""

import asyncio
from datetime import datetime, timedelta, timezone
import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest


_PATH = (Path(__file__).resolve().parents[1] / "integrations" / "home_assistant" /
         "custom_components" / "flightwall_echo" / "__init__.py")
_SPEC = importlib.util.spec_from_file_location("fixture_flightwall_echo", _PATH)
bridge = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(bridge)

NOW = datetime(2026, 12, 5, 19, 0, tzinfo=timezone.utc)


def _device(online=True):
    return SimpleNamespace(online=online, notifications_supported=True)


def _timer(label, ends, status="ON"):
    return SimpleNamespace(label=label, status=status, next_occurrence=ends)


def test_exports_normalized_active_timers_without_device_serials():
    deadline = (NOW + timedelta(minutes=2)).astimezone(timezone(timedelta(hours=-6)))
    devices = {"private-one": _device(), "private-two": _device(), "private-off": _device(False)}
    schedules = {
        "private-one": {"Timer": _timer("  Pasta\u202e  night\n now  ", deadline)},
        "private-two": {"Alarm": _timer("Unrelated", deadline), "Timer": _timer(None, NOW + timedelta(seconds=30))},
        "private-off": {"Timer": _timer("Offline", deadline)},
        "unknown": {"Timer": _timer("Unknown", deadline)},
    }
    payload = bridge._project(devices, schedules, NOW, b"fixture key")
    assert payload["schema"] == 1 and payload["sampled_at"] == NOW.isoformat()
    assert [(row["label"], row["ends_at"]) for row in payload["timers"]] == [
        ("Alexa timer", (NOW + timedelta(seconds=30)).isoformat()),
        ("Pasta night now", (NOW + timedelta(minutes=2)).isoformat()),
    ]
    assert len({row["id"] for row in payload["timers"]}) == 2
    assert "private-" not in json.dumps(payload)
    assert bridge._project(devices, schedules, NOW, b"fixture key") == payload
    for invalid in (
        _timer("Ended", NOW),
        _timer("Paused", deadline, "PAUSED"),
        _timer("Naive", deadline.replace(tzinfo=None)),
        _timer("Implausible", NOW + timedelta(days=8)),
    ):
        assert not bridge._project(devices, {"private-one": {"Timer": invalid}}, NOW, b"salt")["timers"]


def test_provider_failure_cannot_refresh_cache_and_confirmed_empty_is_emitted(monkeypatch):
    monkeypatch.setattr(bridge, "_CHECK_INTERVAL", .001)
    monkeypatch.setattr(bridge, "_REFRESH_INTERVAL", .02)
    writes = []
    cleared = []
    current = SimpleNamespace()

    class Coordinator:
        last_update_success = True
        data = {"private-serial": _device()}
        notifications = {}
        calls = 0

        async def sync_notifications(self):
            self.calls += 1
            if self.calls == 1:
                ends = datetime.now(timezone.utc) + timedelta(minutes=2)
                self.notifications = {"private-serial": {"Timer": _timer("Pasta", ends)}}
            elif self.calls == 2:
                raise RuntimeError("provider fixture error must stay private")
            else:
                self.notifications = {}

    current.runtime_data = Coordinator()

    async def executor(function, *args):
        return function(*args)

    hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_loaded_entries=lambda name: [current]),
        async_add_executor_job=executor,
    )
    sink = SimpleNamespace(publish=writes.append, clear=lambda close=False: cleared.append(close))

    async def exercise():
        worker = asyncio.create_task(bridge._mirror(hass, sink))
        try:
            while len(writes) < 2:
                await asyncio.sleep(.002)
        finally:
            worker.cancel()
            with pytest.raises(asyncio.CancelledError):
                await worker

    async def main():
        await asyncio.wait_for(exercise(), timeout=2)

    asyncio.run(main())
    assert current.runtime_data.calls >= 3
    assert [row["label"] for row in writes[0]["timers"]] == ["Pasta"]
    assert writes[1]["timers"] == []
    assert datetime.fromisoformat(writes[1]["sampled_at"]) > datetime.fromisoformat(writes[0]["sampled_at"])
    assert cleared[0] is False and cleared[-1] is True


@pytest.mark.skipif(not hasattr(os, "geteuid"), reason="Mount ownership is enforced on Linux")
def test_private_snapshot_atomic_replace_and_shutdown_cleanup(tmp_path):
    tmp_path.chmod(0o700)
    path = tmp_path / "echo-timers.json"
    sink = bridge._Snapshot(path)
    payload = {"schema": 1, "sampled_at": NOW.isoformat(), "timers": []}
    sink.publish(payload)
    assert json.loads(path.read_text()) == payload
    assert path.stat().st_mode & 0o777 == 0o600
    assert list(tmp_path.iterdir()) == [path]
    sink.clear(close=True)
    sink.publish(payload)
    assert not path.exists()
