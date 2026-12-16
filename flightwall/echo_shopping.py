"""Read the native Alexa shopping snapshot for the private TV and fixed-recipient email."""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import stat
import unicodedata

from .echo_timers import CLOCK_SKEW, FOLDER, _private, _utc_stamp, read_private_exchange


MAX_AGE = timedelta(seconds=130)
FILE = "echo-shopping.json"


def _snapshot(data_dir, now):
    if not isinstance(data_dir, (str, os.PathLike)):
        return None
    directory = Path(data_dir) / FOLDER
    try:
        marker = (directory / "shopping-enabled").lstat()
        if not (stat.S_ISREG(marker.st_mode) and _private(marker) and marker.st_size == 0):
            return None
        sample = read_private_exchange(directory, FILE, 320 * 1024)
        if (not isinstance(sample, dict) or set(sample) != {"schema", "sampled_at", "complete", "items"}
                or type(sample["schema"]) is not int or sample["schema"] != 1
                or type(sample["complete"]) is not bool):
            return None
        stamp = _utc_stamp(sample["sampled_at"])
        names = sample["items"]
        if (not -CLOCK_SKEW <= now - stamp < MAX_AGE or not isinstance(names, list) or len(names) > 100
                or any(not isinstance(name, str) or not 0 < len(name) <= 256 or name != " ".join(name.split())
                       or any(unicodedata.category(c).startswith("C") for c in name) for name in names)):
            return None
        return stamp, names, sample["complete"]
    except (OSError, ValueError, OverflowError, RecursionError):
        return None


def read_shopping_items(data_dir):
    """Return a fresh complete list, including [], or None when unavailable."""
    sample = _snapshot(data_dir, datetime.now(timezone.utc))
    return sample[1] if sample is not None and sample[2] else None


class EchoShopping:
    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.sample = None
        self.next_poll = float("-inf")

    def add_to_ticker(self, state, tick, now, *, permitted):
        """Merge into this frame only. The stored and remotely readable list stays separate."""
        from .grocery_sections import get_store, group_items

        if not permitted:
            self.next_poll = float("-inf")
            self.sample = None
            self._ticker_key = None
            return
        if tick >= self.next_poll:
            self.next_poll = tick + 1
            self.sample = _snapshot(self.data_dir, now)
            self._store = get_store(self.data_dir)
        shopping = state.get("shopping_list")
        if not isinstance(shopping, dict):
            self._ticker_key = None
            return
        rows = []
        if self.sample is not None and -CLOCK_SKEW <= now - self.sample[0] < MAX_AGE:
            rows = [{"name": name} for name in self.sample[1]]
        local = shopping.get("items")
        if isinstance(local, list):
            known = {row["name"].casefold() for row in rows}
            rows.extend(row for row in local if isinstance(row, dict) and isinstance(row.get("name"), str)
                        and row["name"].casefold() not in known)
        # Preserve the ticker's existing 100-item priority. Cache the order,
        # not the item dictionaries, so fresh metadata survives each frame.
        names = tuple(row["name"] for row in rows[:100])
        key = self._store, names
        if getattr(self, "_ticker_key", None) != key:
            indexed = [{"name": name, "index": i} for i, name in enumerate(names)]
            self._ticker_order = [row["index"] for group in group_items(indexed, self._store)
                                  for row in group["items"]]
            self._ticker_key = key
        ordered = [rows[i] for i in self._ticker_order] + rows[100:]
        state["shopping_list"] = {**shopping, "items": ordered}
