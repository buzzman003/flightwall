from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

from flightwall import ha_session


def test_optional_supervisor_uses_the_fixed_private_runner(monkeypatch, tmp_path):
    config = {"demo": False, "timers_enabled": True}
    data = tmp_path / "private"
    directory = tmp_path / "home-assistant"
    directory.mkdir()
    runner = directory / "runtime.py"
    marker = directory / "runtime-enabled"
    checks = []

    def private(path, mode, *, directory=False):
        checks.append((path, mode, directory))
        return path.exists()

    process = Mock()
    launch = Mock(return_value=process)
    monkeypatch.setattr(ha_session, "DATA_DIR", data)
    monkeypatch.setattr(ha_session, "HA_DIR", directory)
    monkeypatch.setattr(ha_session, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(ha_session, "os", SimpleNamespace(geteuid=lambda: 0, getpid=lambda: 412))
    monkeypatch.setattr(ha_session, "_private", private)
    monkeypatch.setattr(ha_session.subprocess, "Popen", launch)
    read = Path.read_text

    def read_stat(path):
        if path == Path("/proc/self/stat"):
            return "412 (FlightWall) " + " ".join(["0"] * 19 + ["6123"])
        return read(path)

    monkeypatch.setattr(Path, "read_text", read_stat)
    runner.touch()
    assert ha_session.start_home_assistant(data, config) is None
    marker.touch()
    assert ha_session.start_home_assistant(data, config | {"demo": True}) is None
    assert ha_session.start_home_assistant(data.parent, config) is None
    launch.assert_not_called()
    assert ha_session.start_home_assistant(data, config) is process
    assert checks[-3:] == [(directory, 0o700, True), (marker, 0o600, False), (runner, 0o700, False)]
    assert launch.call_args.args[0] == ["/usr/bin/python3", str(runner), "run", "412", "6123"]
    assert launch.call_args.kwargs["start_new_session"]
    disabled = config | {"timers_enabled": False}
    assert ha_session.start_home_assistant(data, disabled) is None
    exchange = data / "echo-timer-import"
    exchange.mkdir(parents=True)
    assert ha_session.start_home_assistant(data, disabled) is None
    for feature in ("shopping-enabled", "alerts-enabled"):
        flag = exchange / feature
        flag.touch()
        assert ha_session.start_home_assistant(data, disabled) is process
        flag.unlink()


def test_stop_signals_only_the_owned_supervisor():
    process = Mock()
    process.poll.return_value = None
    process.wait.side_effect = subprocess.TimeoutExpired("runtime", ha_session.STOP_TIMEOUT)
    ha_session.stop_home_assistant(process)
    process.terminate.assert_called_once_with()
    process.wait.assert_called_once_with(timeout=ha_session.STOP_TIMEOUT)
    process.kill.assert_not_called()
