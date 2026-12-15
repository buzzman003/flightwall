"""No real Batocera helper or CPU policy is used by these tests."""

from contextlib import contextmanager
import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from flightwall import share_power


@pytest.fixture
def fake_power(monkeypatch):
    process = Mock()
    process.poll.return_value = None
    process.stdin.fileno.return_value = 42
    process.stdin.write.return_value = 1
    helper = Mock(return_value=process)
    clock = Mock(return_value=10.)
    blocking = Mock()
    monkeypatch.setattr(share_power, "_open_guard", helper)
    monkeypatch.setattr(share_power, "time", SimpleNamespace(monotonic=clock))
    monkeypatch.setattr(share_power, "os", SimpleNamespace(set_blocking=blocking))
    return share_power.LivePower(), process, helper, clock, blocking


def test_live_power_one_helper_per_session_and_throttled_heartbeat(fake_power):
    power, process, helper, clock, blocking = fake_power
    power.update(False)
    helper.assert_not_called()
    power.update(True)
    blocking.assert_called_once_with(42, False)
    process.stdin.write.assert_called_once_with(b".")
    clock.return_value = 10.49
    power.update(True)
    process.stdin.write.assert_called_once_with(b".")
    clock.return_value = 10.5
    power.update(True)
    assert process.stdin.write.call_args_list == [call(b"."), call(b".")]
    helper.assert_called_once_with()
    power.update(False)
    power.close()
    process.stdin.close.assert_called_once_with()
    process.wait.assert_called_once_with(timeout=.35)
    power.update(True)
    assert helper.call_count == 2 and process.stdin.write.call_count == 3
    power.close()


@pytest.mark.parametrize("failure", ["unsupported", "startup", "exited", "broken", "full", "timeout"])
def test_live_power_failure_never_spins_or_kills_a_restoring_guard(fake_power, failure):
    power, process, helper, clock, _ = fake_power
    if failure == "unsupported":
        helper.return_value = None
    elif failure == "startup":
        helper.side_effect = OSError()
    elif failure == "exited":
        process.poll.return_value = 1
    elif failure == "broken":
        process.stdin.write.side_effect = BrokenPipeError()
    elif failure == "full":
        process.stdin.write.return_value = None
    else:
        process.wait.side_effect = subprocess.TimeoutExpired("fake", .35)
    power.update(True)
    clock.return_value += 5
    power.update(True)
    power.close()
    helper.assert_called_once_with()
    if failure not in {"startup", "unsupported"}:
        process.stdin.close.assert_called_once_with()
    process.terminate.assert_not_called()
    process.kill.assert_not_called()


@pytest.fixture
def policies(tmp_path):
    if sys.platform != "linux":
        pytest.skip("The isolated pipe guard uses Linux select on standard input")
    paths = []
    for number in range(2):
        directory = tmp_path / ("policy%d" % number)
        directory.mkdir()
        (directory / "scaling_driver").write_text("acpi-cpufreq\n")
        (directory / "scaling_available_governors").write_text("performance powersave\n")
        path = directory / "scaling_governor"
        path.write_text("powersave\n")
        paths.append(path)
    return paths


@contextmanager
def isolated_guard(paths):
    # Fail closed if the production script changes its filesystem root.
    root = paths[0].parent.parent.resolve()
    assert all(path.resolve().parent.parent == root for path in paths)
    script = share_power._GUARD.replace("Path('/sys/devices/system/cpu/cpufreq')", "Path(" + repr(str(root)) + ")")
    if script == share_power._GUARD or "/sys/" in script:
        pytest.fail("Refusing to execute a guard that is not isolated from sysfs")
    script = script.replace("select.select([0], [], [], 3)", "select.select([0], [], [], .65)")
    with subprocess.Popen([sys.executable, "-I", "-S", "-B", "-c", script],
                          cwd=root, stdin=subprocess.PIPE, bufsize=0) as child:
        try:
            yield child
        finally:
            child.stdin.close()
            assert child.wait(timeout=5) == 0


def wait_for_boost(paths, child):
    assert child.stdin.write(b".") == 1
    until = time.monotonic() + 4
    while any(path.read_text() != "performance" for path in paths):
        assert child.poll() is None and time.monotonic() < until
        time.sleep(.005)


def test_guard_never_boosts_if_pipe_closes_before_first_heartbeat(policies):
    with isolated_guard(policies) as child:
        child.stdin.close()
    assert all(path.read_bytes() == b"powersave\n" for path in policies)


@pytest.mark.parametrize("end", ["eof", "timeout", "other_owner"])
def test_guard_restores_only_owned_policies_on_heartbeat_loss(policies, end):
    with isolated_guard(policies) as child:
        wait_for_boost(policies, child)
        if end == "eof":
            # Keep the helper alive longer than one shortened timeout.
            for _ in range(5):
                time.sleep(.15)
                assert child.stdin.write(b".") == 1
            assert all(path.read_text() == "performance" for path in policies)
            child.stdin.close()
        elif end == "other_owner":
            policies[0].write_text("schedutil")
            assert child.stdin.write(b".") == 1
        assert child.wait(timeout=4) == 0
    assert policies[0].read_text() == ("schedutil" if end == "other_owner" else "powersave")
    assert policies[1].read_text() == "powersave"


@pytest.mark.parametrize("name,value", [
    ("scaling_governor", "ondemand"), ("scaling_driver", "amd-pstate"),
    ("scaling_available_governors", "powersave"),
])
def test_guard_rejects_entire_mixed_profile_before_any_write(policies, name, value):
    (policies[-1].parent / name).write_text(value)
    original = [path.read_bytes() for path in policies]
    with isolated_guard(policies) as child:
        assert child.stdin.write(b".") == 1
        assert child.wait(timeout=4) == 0
    # The initial newline would be lost even if a temporary boost were reversed.
    assert [path.read_bytes() for path in policies] == original
