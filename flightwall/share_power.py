"""Temporary boost for visible 3D scenes and live sharing on a quiet Batocera display."""

import os
from pathlib import Path
import subprocess
import sys
import time


# The frozen GUI has no Python source tree on the device. Have Batocera's
# isolated interpreter own the whole transition, including restoring on
# pipe EOF (even SIGKILL of the GUI) and loss of the rendering heartbeat.
# This is a fixed program. No remote settings or shell arguments are used.
_GUARD = r"""
import os, select, time
from pathlib import Path

base = Path('/sys/devices/system/cpu/cpufreq')
paths = sorted(base.glob('policy[0-9]*/scaling_governor'))

def read(path):
    return path.read_text().strip()

def heartbeat():
    return bool(select.select([0], [], [], 3)[0] and os.read(0, 128))

if not paths or not heartbeat():
    raise SystemExit
if not all(read(p.parent / 'scaling_driver') == 'acpi-cpufreq' and
           read(p) == 'powersave' and
           'performance' in read(p.parent / 'scaling_available_governors').split()
           for p in paths):
    raise SystemExit

owned = []
try:
    for p in paths:
        if read(p) != 'powersave':
            raise SystemExit
        owned.append(p)
        p.write_text('performance')
    while heartbeat():
        if any(read(p) != 'performance' for p in owned):
            break
finally:
    for p in owned:
        for attempt in range(3):
            try:
                if read(p) == 'performance':
                    p.write_text('powersave')
                break
            except OSError:
                time.sleep(.03)
"""


def _open_guard():
    if (sys.platform != 'linux' or os.geteuid() != 0
            or not Path('/usr/bin/batocera-version').is_file()):
        return None
    return subprocess.Popen(
        ['/usr/bin/python3', '-I', '-S', '-B', '-c', _GUARD],
        env={'PATH': '/usr/bin:/bin'}, start_new_session=True,
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        bufsize=0, close_fds=True)


class LivePower:
    """One bounded helper per visible live session, idle elsewhere."""

    def __init__(self):
        self._active = False
        self._guard = None
        self._next = 0.

    def update(self, active):
        if not active:
            if self._active:
                self.close()
            return
        try:
            if not self._active:
                self._active = True
                self._guard = _open_guard()
                if self._guard:
                    os.set_blocking(self._guard.stdin.fileno(), False)
            if self._guard and time.monotonic() >= self._next:
                if self._guard.poll() is not None or self._guard.stdin.write(b'.') != 1:
                    self._release()
                self._next = time.monotonic() + .5
        except (OSError, ValueError, subprocess.SubprocessError):
            self._release()

    def _release(self):
        process, self._guard = self._guard, None
        if process:
            try:
                process.stdin.close()
                process.wait(timeout=.35)
            except (OSError, subprocess.TimeoutExpired):
                # Never terminate a process that may be restoring the CPU.
                pass

    def close(self):
        self._active = False
        self._next = 0.
        self._release()
