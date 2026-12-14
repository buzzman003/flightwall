"""Shared, per-recipe checklist and narrow handoff to the local Alexa adapter."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import secrets
import stat
import threading

from .config import private_json
from .echo_shopping import read_shopping_items
from .echo_timers import CLOCK_SKEW, FOLDER, _private, _utc_stamp, read_private_exchange


class RecipeShopping:
    """Keep receipt states on the board, never expose Alexa's list to phones."""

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
        if not stat.S_ISREG(info.st_mode) or not _private(info) or info.st_size > 512 * 1024:
            raise ValueError
        rows = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(rows, dict) or len(rows) > 32:
            raise ValueError
        return rows

    def checklist(self, menu, ingredients, action=None, index=None):
        # Only Companion can call this, after reloading the exact menu version.
        key = f"{menu['date']}/{menu['generation']}/{menu['option']}"
        now = datetime.now(timezone.utc)
        with self.lock:
            rows = self._load()
            row = rows.get(key, {"gathered": False, "items": {}, "started": now.isoformat()})
            ready = self._ready(now)
            if action:
                if key not in rows and len(rows) >= 32:
                    raise ValueError
                rows[key] = row
                if action in ("gathered", "reopen"):
                    row["gathered"] = action == "gathered"
                    private_json(self.path, rows)
                elif action == "ingredient":
                    if type(index) is not int or not 0 <= index < len(ingredients):
                        raise ValueError
                    previous = row["items"].get(str(index), {})
                    if ready and not row["gathered"] and previous.get("status") in (None, "unavailable"):
                        item = " ".join(ingredients[index].split())
                        if not item.isprintable() or not 0 < len(item) <= 180:
                            raise ValueError
                        token = secrets.token_hex(16)
                        row["items"][str(index)] = {"id": token, "status": "pending", "at": now.isoformat()}
                        # Persist the duplicate guard before the adapter can see the job.
                        private_json(self.path, rows)
                        private_json(self.exchange / f"recipe-add-{token}.json",
                                     {"schema": 1, "id": token, "requested_at": now.isoformat(), "item": item})
                else:
                    raise ValueError
            entries = row["items"]
            return {"ready": ready, "gathered": row["gathered"],
                    "items": [entries.get(str(i), {}).get("status") for i in range(len(ingredients))],
                    "mailUnavailable": any(item.get("mail") is False for item in entries.values())}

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
            for key, row in list(rows.items()):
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
                if now - _utc_stamp(row["started"]) >= timedelta(days=3):
                    del rows[key]
                    changed = True
            if changed:
                private_json(self.path, rows)
                for name in cleanup:
                    (self.exchange / name).unlink(missing_ok=True)
