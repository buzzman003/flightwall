"""Keep due Echo alarms and reminders on the native TV until acknowledged."""
from datetime import timedelta
import hashlib
import os
from pathlib import Path
import re
import stat
import unicodedata

from .config import private_json
from .echo_timers import CLOCK_SKEW, FOLDER, MAX_AGE, MAX_DURATION, _private, _utc_stamp, read_private_exchange


_FILE = "echo-alerts.json"
_OCCURRENCE = re.compile(r"[0-9]{20}-[a-f0-9]{64}\.json")


def _row(item):
    if not isinstance(item, dict) or set(item) != {"kind", "label", "due_at"}:
        raise ValueError("Invalid Echo alert")
    kind, label = item["kind"], item["label"]
    if (kind not in ("Alarm", "Reminder") or not isinstance(label, str) or not 1 <= len(label) <= 140
            or label != " ".join(label.split()) or any(unicodedata.category(c).startswith("C") for c in label)):
        raise ValueError("Invalid Echo alert label")
    return _utc_stamp(item["due_at"]), kind, label


def _sample(exchange, now):
    data = read_private_exchange(exchange, _FILE, 40 * 1024)
    if (not isinstance(data, dict) or set(data) != {"schema", "sampled_at", "alerts"}
            or type(data["schema"]) is not int or data["schema"] != 1
            or not isinstance(data["alerts"], list) or len(data["alerts"]) > 32):
        raise ValueError("Invalid Echo alert snapshot")
    stamp = _utc_stamp(data["sampled_at"])
    rows = frozenset(_row(item) for item in data["alerts"])
    if (not -CLOCK_SKEW <= now - stamp < MAX_AGE
            or any(not timedelta(0) < due - stamp <= MAX_DURATION for due, _, _ in rows)):
        raise ValueError("Stale or invalid Echo alert schedule")
    return stamp, rows


def _filename(row):
    due, kind, label = row
    digest = hashlib.sha256((kind + "\0" + label).encode("utf-8")).hexdigest()
    return due.strftime("%Y%m%d%H%M%S%f") + "-" + digest + ".json"


class EchoAlerts:
    def __init__(self, data_dir):
        root = Path(data_dir) if isinstance(data_dir, (str, os.PathLike)) else None
        self.exchange = root / FOLDER if root is not None else None
        self.inbox = root / "echo-alert-inbox" if root is not None else None
        self.next_poll = float("-inf")
        self.latest = self.armed_sample = None
        self.armed = frozenset()
        self.expires_tick = float("-inf")
        self.invalidated = False
        self.head = None
        self.loaded = False
        self.enabled = False

    def _private_inbox(self):
        info = self.inbox.lstat()
        if not stat.S_ISDIR(info.st_mode) or not _private(info):
            raise ValueError("Invalid Echo alert inbox")

    def _load_head(self):
        self.head = None
        if self.inbox.exists():
            self._private_inbox()
            names = sorted(entry.name for entry in self.inbox.iterdir() if _OCCURRENCE.fullmatch(entry.name))
            if names:
                row = _row(read_private_exchange(self.inbox, names[0], 2048))
                if _filename(row) != names[0]:
                    raise ValueError("Mismatched Echo alert")
                self.head = (names[0], row[1], row[2], len(names), row[0])
        self.loaded = True

    def _enqueue(self, rows):
        self.inbox.mkdir(mode=0o700, exist_ok=True)
        self._private_inbox()
        for row in rows:
            due, kind, label = row
            private_json(self.inbox / _filename(row), {"due_at": due.isoformat(), "kind": kind, "label": label})
        self.loaded = False

    def visible(self, tick, now, *, permitted):
        if not permitted or self.exchange is None:
            self.armed = frozenset()
            self.armed_sample = None
            self.next_poll = float("-inf")
            return None
        if tick >= self.next_poll:
            self.next_poll = tick + 1
            try:
                marker = (self.exchange / "alerts-enabled").lstat()
                self.enabled = stat.S_ISREG(marker.st_mode) and _private(marker)
            except OSError:
                self.enabled = False
            if not self.enabled:
                self.armed_sample = None
                self.armed = frozenset()
                self.invalidated = True
                return None
            try:
                sample = _sample(self.exchange, now)
                stamp, rows = sample
                if self.latest is not None and (
                        stamp < self.latest[0] or stamp == self.latest[0] and (sample != self.latest or self.invalidated)):
                    raise ValueError("Replayed Echo schedule")
                # A newer snapshot can remove a canceled alert right before its
                # deadline. If the provider has rolled to the next occurrence
                # after the deadline, the previously observed schedule was due.
                if (self.armed_sample is not None and tick < self.expires_tick
                        and now - self.armed_sample < MAX_AGE):
                    due = [row for row in self.armed if row[0] <= now and (row in rows or stamp >= row[0])]
                    if due:
                        self._enqueue(due)
                if self.latest is None or stamp > self.latest[0]:
                    self.latest = sample
                    self.expires_tick = tick + (MAX_AGE - (now - stamp)).total_seconds()
                self.invalidated = False
                self.armed_sample = stamp
                self.armed = frozenset(row for row in rows if row[0] > now)
            except (OSError, ValueError, OverflowError, RecursionError):
                self.armed_sample = None
                self.armed = frozenset()
                self.invalidated = True
            if not self.loaded:
                try:
                    self._load_head()
                except (OSError, ValueError, OverflowError, RecursionError):
                    self.head = None
        return self.head if self.enabled else None

    def dismiss(self, displayed):
        """Acknowledge precisely the occurrence last shown on the local TV."""
        if displayed is None or self.head != displayed:
            return
        try:
            self._private_inbox()
            (self.inbox / displayed[0]).unlink(missing_ok=True)
            self.loaded = False
            self._load_head()
        except (OSError, ValueError):
            self.loaded = False
