"""Shared, per-recipe checklist and narrow handoff to the local Alexa adapter."""
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
import secrets
import stat
import threading
import unicodedata

from .config import private_json
from .echo_shopping import read_shopping_items
from .echo_timers import CLOCK_SKEW, FOLDER, _private, _utc_stamp, read_private_exchange


_MAX_RECIPES = 128
_MAX_INGREDIENTS = 20
_RETENTION = timedelta(days=10)


def _prune(rows, now):
    """Keep a full rolling week of planning, including future-dated favorites."""
    expired = []
    for key, row in rows.items():
        if (now - _utc_stamp(row.get("updated", row["started"])) >= _RETENTION
                and (now.date() - date.fromisoformat(key.partition("/")[0])).days > 2
                and all(entry["status"] != "pending" for entry in row["items"].values())):
            expired.append(key)
    for key in expired:
        del rows[key]
    return bool(expired)


def _ingredient_slots(ingredients, entries):
    """Equivalent lines in one recipe share a receipt, including older checklists."""
    keys = []
    slots = {}
    for index, name in enumerate(ingredients):
        if not isinstance(name, str):
            raise ValueError
        key = " ".join(unicodedata.normalize("NFKC", name).casefold().split())
        keys.append(key)
        slot = str(index)
        slots.setdefault(key, slot)
        if (slot in entries and entries.get(slots[key], {}).get("status") in (None, "unavailable")):
            slots[key] = slot
    return [slots[key] for key in keys]


def _selection(action, index, ingredients, slots):
    indices = [index] if action == "ingredient" else index
    if (not isinstance(indices, list) or not 1 <= len(indices) <= _MAX_INGREDIENTS
            or any(type(i) is not int or not 0 <= i < len(ingredients) for i in indices)
            or len(set(indices)) != len(indices)):
        raise ValueError
    selected = {}
    for i in indices:
        item = " ".join(ingredients[i].split())
        if not item.isprintable() or not 0 < len(item) <= 180:
            raise ValueError
        selected.setdefault(slots[i], item)
    return selected


class RecipeShopping:
    """Only offer recipe writes for a specific board-validated checklist."""

    def __init__(self, data_dir, enabled, schedule):
        self.directory = Path(data_dir)
        self.path = self.directory / "recipe-shopping.json"
        self.exchange = self.directory / FOLDER
        self.enabled = enabled
        self.schedule = schedule
        self.lock = threading.Lock()

    def _ready(self, now):
        if not self.enabled():
            return False
        try:
            marker = (self.exchange / "recipe-add-enabled").lstat()
            if (not stat.S_ISREG(marker.st_mode) or marker.st_size or not _private(marker)
                    or stat.S_IMODE(marker.st_mode) & 0o700 != 0o600):
                return False
            sample = read_private_exchange(self.exchange, "recipe-ready.json", 1024)
            return (sample.get("schema") == 1
                    and -CLOCK_SKEW <= now - _utc_stamp(sample["sampled_at"]) < timedelta(seconds=130)
                    and read_shopping_items(self.directory) is not None)
        except (OSError, ValueError, OverflowError, AttributeError, KeyError, RecursionError):
            return False

    def _load(self):
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return {}
        if (not stat.S_ISREG(info.st_mode) or not _private(info) or info.st_nlink != 1
                or info.st_size > 1024 * 1024):
            raise ValueError
        rows = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(rows, dict) or len(rows) > _MAX_RECIPES:
            raise ValueError
        return rows

    def checklist(self, menu, ingredients, action=None, index=None):
        # Only Companion can call this, after reloading the exact menu version.
        key = f"{menu['date']}/{menu['generation']}/{menu['option']}"
        now = datetime.now(timezone.utc)
        with self.lock:
            rows = self._load()
            _prune(rows, now)
            row = rows.get(key, {"gathered": False, "items": {}, "started": now.isoformat()})
            entries = row["items"]
            slots = _ingredient_slots(ingredients, entries)
            ready = self._ready(now)
            if action:
                if key not in rows and len(rows) >= _MAX_RECIPES:
                    raise ValueError
                rows[key] = row
                if action in ("gathered", "reopen"):
                    row["gathered"] = action == "gathered"
                    row["updated"] = now.isoformat()
                    private_json(self.path, rows)
                elif action in ("ingredient", "ingredients"):
                    selected = _selection(action, index, ingredients, slots)
                    if ready and not row["gathered"]:
                        self._enqueue(rows, row, selected, now.isoformat())
                else:
                    raise ValueError
            return {"ready": ready, "gathered": row["gathered"],
                    "items": [entries.get(slot, {}).get("status") for slot in slots],
                    "mailUnavailable": any(item.get("mail") is False for item in entries.values())}

    def selected_items(self, option, day, generation):
        """Read explicit choices for this exact recipe. Pantry checks are not purchases."""
        with self.lock:
            row = self._load().get(f"{day}/{generation}/{option['number']}")
            if not row or row["gathered"]:
                return []
            current = read_shopping_items(self.directory) if self.enabled() else None
            normalize = lambda text: " ".join(unicodedata.normalize("NFKC", text).casefold().split())
            active = {normalize(name) for name in current or []}
            entries = row["items"]
            lines = option["ingredients"]
            result = {}
            for slot, line in zip(_ingredient_slots(lines, entries), lines):
                receipt = entries.get(slot)
                if not receipt:
                    continue
                # A new add can arrive before the mirror refreshes. A previously confirmed
                # purchase absent from a later complete list should stay off the email.
                if (current is not None and receipt["status"] in ("added", "existing")
                        and normalize(line) not in active
                        and datetime.now(timezone.utc) - _utc_stamp(receipt["at"]) > timedelta(seconds=130)):
                    continue
                result.setdefault(slot, line)
            return list(result.values())

    def _enqueue(self, rows, row, selected, stamp):
        jobs = []
        for slot, item in selected.items():
            if row["items"].get(slot, {}).get("status") not in (None, "unavailable"):
                continue
            token = secrets.token_hex(16)
            row["items"][slot] = {"id": token, "status": "pending", "at": stamp}
            jobs.append((token, item))
        if not jobs:
            return
        # Guard the whole selection before publishing even the first ingredient.
        # On interruption, poll() resolves every token independently. Only a
        # request with no claim or a definite failure can become retryable.
        row["updated"] = stamp
        private_json(self.path, rows)
        for token, item in jobs:
            private_json(self.exchange / f"recipe-add-{token}.json",
                         {"schema": 1, "id": token, "requested_at": stamp, "item": item})

    @staticmethod
    def _files(entry):
        token = entry["id"]
        if not isinstance(token, str) or not re.fullmatch("[a-f0-9]{32}", token):
            raise ValueError
        return f"recipe-add-{token}.json", f"recipe-result-{token}.json", f"recipe-claim-{token}"

    def _receipt(self, entry, now):
        request, result, claim = self._files(entry)
        token = entry["id"]
        age = now - _utc_stamp(entry["at"])
        try:
            response = read_private_exchange(self.exchange, result, 1024)
        except FileNotFoundError:
            if timedelta() <= age < timedelta(seconds=180) and self.enabled():
                return
            # A claim can outlive a failed connection. Never retry an uncertain write.
            status = "unconfirmed" if (self.exchange / claim).exists() else "unavailable"
        else:
            status = response.get("status")
            if (response.get("id") != token or response.get("schema") != 1
                    or status not in ("added", "existing", "unavailable", "unconfirmed")):
                status = "unconfirmed"
        if status == "added":
            entry["mail"] = False
            if timedelta() <= age < timedelta(hours=1) and self.enabled():
                job = read_private_exchange(self.exchange, request, 4096)
                if job["id"] == token and job["requested_at"] == entry["at"]:
                    entry["mail"] = self.schedule(job["item"]) == "scheduled"
        entry["status"] = status

    def poll(self):
        """Resolve requests even when the browser has been closed."""
        if not self.path.exists():
            return
        with self.lock:
            rows = self._load()
            now = datetime.now(timezone.utc)
            cleanup = []
            changed = False
            for row in rows.values():
                for entry in row["items"].values():
                    if entry["status"] == "pending":
                        try:
                            self._receipt(entry, now)
                        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
                            try:
                                if timedelta() <= now - _utc_stamp(entry["at"]) < timedelta(seconds=180):
                                    continue
                            except (KeyError, ValueError, TypeError):
                                pass
                            entry["status"] = "unconfirmed"
                        if entry["status"] != "pending":
                            changed = True
                            try:
                                cleanup.extend(self._files(entry))
                            except (ValueError, KeyError):
                                pass
            if _prune(rows, now) or changed:
                private_json(self.path, rows)
                for name in cleanup:
                    (self.exchange / name).unlink(missing_ok=True)
