"""Start the optional, separately installed Home Assistant runtime with the TV."""

import os
from pathlib import Path
import stat
import subprocess
import sys


DATA_DIR = Path("/userdata/system/configs/flightwall")
HA_DIR = Path("/userdata/system/flightwall-home-assistant")
STOP_TIMEOUT = 75


def _private(path, mode, *, directory=False):
    info = path.lstat()
    expected_type = stat.S_ISDIR if directory else stat.S_ISREG
    return expected_type(info.st_mode) and info.st_uid == 0 and stat.S_IMODE(info.st_mode) == mode


def start_home_assistant(data_dir, config):
    """Run the fixed local supervisor after the first healthy Ports frame."""
    if (sys.platform != "linux" or os.geteuid() != 0 or Path(data_dir) != DATA_DIR
            or config.get("demo") is not False):
        return None
    runner = HA_DIR / "runtime.py"
    try:
        if config.get("timers_enabled") is not True:
            exchange = DATA_DIR / "echo-timer-import"
            if (exchange.resolve(strict=True) != exchange or not _private(exchange, 0o700, directory=True)
                    or not any((exchange / name).is_file() and _private(exchange / name, 0o600)
                               for name in ("shopping-enabled", "alerts-enabled"))):
                return None
        if (HA_DIR.resolve(strict=True) != HA_DIR or not _private(HA_DIR, 0o700, directory=True)
                or not _private(HA_DIR / "runtime-enabled", 0o600) or not _private(runner, 0o700)):
            return None
        started = Path("/proc/self/stat").read_text().rsplit(") ", 1)[1].split()[19]
        if not started.isdecimal():
            return None
        return subprocess.Popen(
            ["/usr/bin/python3", str(runner), "run", str(os.getpid()), started],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            cwd=HA_DIR, start_new_session=True,
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"},
        )
    except (OSError, ValueError, IndexError):
        return None


def stop_home_assistant(process):
    """Allow clean shutdown. The separate supervisor also watches for owner exit."""
    if process is None:
        return
    try:
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=STOP_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        # Do not kill a supervisor that may still be cleaning up its own runtime.
        pass
