"""Private native-display mirror of timers reported by Home Assistant."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import stat

from .timers import _label


FOLDER = "echo-timer-import"
FILE = "echo-timers.json"
MAX_BYTES = 12 * 1024
MAX_ROWS = 10
MAX_AGE = timedelta(seconds=90)
MAX_DURATION = timedelta(days=7)
CLOCK_SKEW = timedelta(seconds=5)
_ID = re.compile(r"echo-[0-9a-f]{32}")
_UTC_ISO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:\+00:00|Z)", re.ASCII)


def _utc_stamp(value):
    if not isinstance(value, str) or not _UTC_ISO.fullmatch(value):
        raise ValueError("Expected an Echo timer UTC timestamp")
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _unique_fields(fields):
    record = dict(fields)
    if len(record) != len(fields):
        raise ValueError("Duplicate Echo timer fields")
    return record


def _private(info):
    return os.name != "posix" or (info.st_uid == os.geteuid() and not info.st_mode & 0o077)


def read_private_exchange_bytes(directory, filename, max_bytes, *, modified_since_ns=None):
    """Read one bounded root-private regular file from the local HA mount."""
    directory_info = directory.lstat()
    if not stat.S_ISDIR(directory_info.st_mode) or not _private(directory_info):
        raise ValueError("Echo timer directory is not private")
    path = directory / filename
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    if os.open in os.supports_dir_fd:
        parent = os.open(directory, flags | os.O_DIRECTORY)
        try:
            if not os.path.samestat(directory_info, os.fstat(parent)):
                raise ValueError("Echo timer directory changed during read")
            descriptor = os.open(filename, flags, dir_fd=parent)
        finally:
            os.close(parent)
    else:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("Echo timer snapshot is not a regular file")
        descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or not _private(info)
                or info.st_nlink != 1 or not 0 < info.st_size <= max_bytes
                or modified_since_ns is not None and info.st_mtime_ns < modified_since_ns):
            raise ValueError("Echo timer snapshot is not a private bounded file")
        raw = stream.read(max_bytes + 1)
        if len(raw) != info.st_size or os.fstat(stream.fileno()).st_mtime_ns != info.st_mtime_ns:
            raise ValueError("Echo timer snapshot changed during read")
    return raw


def read_private_exchange(directory, filename, max_bytes):
    raw = read_private_exchange_bytes(directory, filename, max_bytes)
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)


def _read_snapshot(directory):
    sample = read_private_exchange(directory, FILE, MAX_BYTES)
    if (not isinstance(sample, dict) or set(sample) != {"schema", "sampled_at", "timers"}
            or type(sample["schema"]) is not int or sample["schema"] != 1
            or not isinstance(sample["timers"], list) or len(sample["timers"]) > MAX_ROWS):
        raise ValueError("Unrecognized Echo timer snapshot")
    sampled_at = _utc_stamp(sample["sampled_at"])
    rows = {}
    for item in sample["timers"]:
        if not isinstance(item, dict) or set(item) != {"id", "label", "ends_at"}:
            raise ValueError("Unrecognized Echo timer row")
        identifier, label = item["id"], item["label"]
        if (not isinstance(identifier, str) or not _ID.fullmatch(identifier) or identifier in rows
                or _label(label) != label or len(label) > 64):
            raise ValueError("Unrecognized Echo timer identity")
        end = _utc_stamp(item["ends_at"])
        if not timedelta(0) < end - sampled_at <= MAX_DURATION:
            raise ValueError("Invalid Echo timer deadline")
        rows[identifier] = (end, identifier, label)
    return sampled_at, tuple(sorted(rows.values()))


class EchoTimers:
    """Poll an opt-in exchange file and expire its data on the physical GUI."""

    def __init__(self, data_dir):
        self.directory = Path(data_dir) / FOLDER if isinstance(data_dir, (str, os.PathLike)) else None
        self._next_poll = float("-inf")
        self._expires_tick = float("-inf")
        self._latest_sample = self._current_sample = None
        self._lost_sample = False

    def visible(self, tick, now, *, permitted):
        if not permitted:
            self._next_poll = float("-inf")
            self._current_sample = None
        elif self.directory is not None and tick >= self._next_poll:
            self._next_poll = tick + 1
            try:
                sample = _read_snapshot(self.directory)
                previous = self._latest_sample
                if (not -CLOCK_SKEW <= now - sample[0] < MAX_AGE
                        or previous is not None and (sample[0] < previous[0]
                                                      or sample[0] == previous[0]
                                                      and (sample != previous or self._lost_sample))):
                    raise ValueError("Stale or replayed Echo timer snapshot")
                if previous is None or sample[0] > previous[0]:
                    self._expires_tick = tick + (MAX_AGE - (now - sample[0])).total_seconds()
                self._latest_sample = self._current_sample = sample
                self._lost_sample = False
            except (OSError, ValueError, OverflowError, RecursionError):
                self._current_sample = None
                self._lost_sample = True
        if (self._current_sample is None or tick >= self._expires_tick
                or not -CLOCK_SKEW <= now - self._current_sample[0] < MAX_AGE):
            return []
        return [{"id": identifier, "label": label, "ends_at": end.isoformat()}
                for end, identifier, label in self._current_sample[1] if end > now]
