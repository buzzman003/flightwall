from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import importlib.util
import json

import pytest

from flightwall.display import _echo_alert_tile
from flightwall.echo_alerts import EchoAlerts
from flightwall.echo_timers import FOLDER


NOW = datetime(2026, 12, 12, 14, tzinfo=timezone.utc)


def at(seconds):
    return NOW + timedelta(seconds=seconds)


def alert(label="Check oven", seconds=5, kind="Reminder"):
    return {"label": label, "kind": kind, "due_at": at(seconds).isoformat()}


@pytest.fixture
def directory(tmp_path):
    folder = tmp_path / FOLDER
    folder.mkdir(mode=0o700)
    (folder / "alerts-enabled").touch(mode=0o600)
    return folder


def publish(directory, seconds, rows):
    file = directory / "echo-alerts.json"
    file.write_text(json.dumps({"schema": 1, "sampled_at": at(seconds).isoformat(), "alerts": rows}), encoding="utf-8")
    file.chmod(0o600)


def test_due_occurrence_survives_provider_rollover_and_restart_until_cleared(directory):
    display = EchoAlerts(directory.parent)
    publish(directory, 0, [alert(), alert("Wake up", kind="Alarm")])
    assert display.visible(0, at(0), permitted=True) is None
    assert display.visible(4, at(4), permitted=True) is None
    publish(directory, 5, [])
    first = display.visible(5, at(5), permitted=True)
    assert first and first[3] == 2
    (directory / "echo-alerts.json").unlink()
    display = EchoAlerts(directory.parent)
    assert display.visible(0, at(5000), permitted=False) is None
    assert display.visible(1, at(5001), permitted=True) == first
    assert display.visible(1.1, at(5001), permitted=False) is None
    display.dismiss(first)
    second = display.visible(2, at(5002), permitted=True)
    assert second and second[3] == 1 and second[2] != first[2]
    display.dismiss(first)
    assert display.visible(3, at(5003), permitted=True) == second
    box, tile = _echo_alert_tile(second, 34, timezone.utc)
    assert box[:2] == (32, 34) and box[2:] == tile.size
    display.dismiss(second)
    assert EchoAlerts(directory.parent).visible(0, at(6000), permitted=True) is None


def test_cancel_stale_unavailable_and_unobserved_cannot_latch(directory):
    display = EchoAlerts(directory.parent)
    publish(directory, 0, [alert()])
    assert display.visible(0, at(0), permitted=True) is None
    publish(directory, 4, [])
    assert display.visible(5, at(5), permitted=True) is None
    publish(directory, 6, [alert(seconds=120)])
    assert display.visible(6, at(6), permitted=True) is None
    assert display.visible(120, at(120), permitted=True) is None
    publish(directory, 125, [alert(seconds=130)])
    assert display.visible(125, at(125), permitted=False) is None
    assert display.visible(131, at(131), permitted=True) is None
    publish(directory, 140, [alert(seconds=141)])
    assert display.visible(140, at(140), permitted=True) is None
    (directory / "echo-alerts.json").unlink()
    assert display.visible(141, at(141), permitted=True) is None


def test_owner_opt_in_is_required_to_generate_or_show_alerts(directory):
    (directory / "alerts-enabled").unlink()
    publish(directory, 0, [alert()])
    display = EchoAlerts(directory.parent)
    assert display.visible(0, at(0), permitted=True) is None
    assert display.visible(5, at(5), permitted=True) is None
    assert not (directory.parent / "echo-alert-inbox").exists()


def test_restoring_same_source_file_after_failure_cannot_fire_disappeared_alert(directory):
    display = EchoAlerts(directory.parent)
    publish(directory, 0, [alert()])
    assert display.visible(0, at(0), permitted=True) is None
    (directory / "echo-alerts.json").unlink()
    assert display.visible(1, at(1), permitted=True) is None
    publish(directory, 0, [alert()])
    assert display.visible(2, at(2), permitted=True) is None
    assert display.visible(5, at(5), permitted=True) is None


def test_adapter_only_exports_active_future_alarms_and_reminders_on_supported_online_devices():
    file = Path(__file__).resolve().parents[1] / "integrations/home_assistant/custom_components/flightwall_echo/__init__.py"
    spec = importlib.util.spec_from_file_location("echo_alert_fixture", file)
    adapter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(adapter)
    def event(name, seconds, status="ON"):
        return SimpleNamespace(label=name, next_occurrence=at(seconds), status=status)
    devices = {key: SimpleNamespace(online=key != "offline", notifications_supported=True)
               for key in ("speaker", "broadcast", "offline")}
    schedules = {"speaker": {"Reminder": event("  Check\n oven ", 5), "Alarm": event(None, 10)},
                 "offline": {"Alarm": event("Private", 12)},
                 "broadcast": {"Reminder": event("Check oven", 5), "Alarm": event("Cancelled", 3, "OFF")}}
    result = adapter._project_alerts(devices, schedules, NOW)
    assert result["alerts"] == [alert(), alert("Alarm", 10, "Alarm")]
