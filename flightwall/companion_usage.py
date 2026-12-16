"""Household-wide monthly section counts. No event history or browser identifiers."""
from datetime import timedelta
import json
from time import monotonic

from .config import private_json


SECTIONS = frozenset({"shopping", "flight", "share", "notes", "requests",
                      "dinner", "pantry", "favorites", "planner", "album"})
BURST_SECONDS = 30


class CompanionUsage:
    """The Companion lock serializes updates. Burst timing lives only in memory."""

    def __init__(self, data_dir):
        self.path = data_dir / "companion-layout-counts.json"
        self._month = None
        self._last = {}

    def _read(self, today):
        try:
            if self.path.is_symlink() or self.path.stat().st_size > 4096:
                raise ValueError
            saved = json.loads(self.path.read_bytes())
        except FileNotFoundError:
            return {}
        if (not isinstance(saved, dict) or saved.get("schema") != 1
                or not isinstance(saved.get("months"), dict)):
            raise ValueError
        result = {}
        first = today.replace(day=1)
        for _ in range(3):
            month = first.strftime("%Y-%m")
            counts = saved["months"].get(month)
            if isinstance(counts, dict):
                result[month] = {s: n for s, n in counts.items()
                                 if s in SECTIONS and type(n) is int and 0 < n <= 999999}
            first = (first - timedelta(days=1)).replace(day=1)
        return result

    def record(self, body, today):
        if set(body) != {"section"} or not isinstance(body["section"], str) or body["section"] not in SECTIONS:
            raise ValueError
        section = body["section"]
        month = today.strftime("%Y-%m")
        if month != self._month:
            self._last.clear()
            self._month = month
        tick = monotonic()
        if section in self._last and tick - self._last[section] < BURST_SECONDS:
            return
        months = self._read(today)
        counts = months.setdefault(month, {})
        counts[section] = min(999999, counts.get(section, 0) + 1)
        private_json(self.path, {"schema": 1, "months": months})
        self._last[section] = tick
