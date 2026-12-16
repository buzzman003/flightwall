"""Paired list view and bounded, version-specific check-offs via Home Assistant."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import secrets
import stat
import threading

from .config import private_json
from .echo_shopping import _snapshot
from .echo_timers import FOLDER, _private, _utc_stamp, read_private_exchange
from .grocery_sections import STORES, get_store, group_items, set_store


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _versions(exchange, sample):
    """The projection is usable for writes only alongside its exact complete read."""
    if not sample or not sample[2]:
        return None
    try:
        flag = (exchange / "shopping-complete-enabled").lstat()
        if (not stat.S_ISREG(flag.st_mode) or not _private(flag) or flag.st_size or flag.st_nlink != 1
                or stat.S_IMODE(flag.st_mode) & 0o700 != 0o600):
            return None
        data = read_private_exchange(exchange, "shopping-ready.json", 16384)
        tokens = data["tokens"]
        if (data["schema"] != 1 or _utc_stamp(data["sampled_at"]) != sample[0]
                or not isinstance(tokens, list) or len(tokens) != len(sample[1])
                or any(t is not None and not re.fullmatch("[a-f0-9]{64}", t) for t in tokens)):
            return None
        return tokens
    except (OSError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        return None


def pantry_snapshot(root, now):
    """Use only opt-in, fresh, aligned evidence. Missing items alone are ambiguous."""
    sample = _snapshot(root, now)
    if not sample or not sample[2]:
        return None, []
    stamp, names, _ = sample
    exchange = Path(root) / FOLDER
    if _versions(exchange, sample) is None:
        return names, []
    try:
        data = read_private_exchange(exchange, "shopping-purchases.json", 384 * 1024)
        if (not isinstance(data, dict) or set(data) != {"schema", "sampled_at", "items"}
                or type(data["schema"]) is not int or data["schema"] != 1
                or _utc_stamp(data["sampled_at"]) != stamp
                or not isinstance(data["items"], list) or len(data["items"]) > 100):
            return names, []
        keys = set()
        for row in data["items"]:
            if (not isinstance(row, dict) or set(row) != {"id", "name"}
                    or not isinstance(row["name"], str) or not 0 < len(row["name"]) <= 256
                    or not row["name"].isprintable() or not isinstance(row["id"], str)
                    or not re.fullmatch("[0-9a-f]{32}", row["id"]) or row["id"] in keys):
                return names, []
            keys.add(row["id"])
        return names, data["items"]
    except (OSError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        return names, []


class FamilyGroceries:
    """Only the HA process sees real Amazon identifiers. Never complete by name."""

    def __init__(self, data_dir, enabled, local, remove):
        self.root = Path(data_dir)
        self.exchange = self.root / FOLDER
        self.path = self.root / "grocery-checks.json"
        self.enabled = enabled
        self.local = local
        self.remove = remove
        self.lock = threading.Lock()

    def _load(self):
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return {}
        if (not stat.S_ISREG(info.st_mode) or not _private(info) or info.st_nlink != 1
                or info.st_size > 128 * 1024):
            raise ValueError
        rows = json.loads(self.path.read_bytes())
        if not isinstance(rows, dict) or len(rows) > 200:
            raise ValueError
        for key, row in rows.items():
            if (not re.fullmatch("[a-f0-9]{64}", key) or not isinstance(row, dict)
                    or not re.fullmatch("[a-f0-9]{32}", row["id"])
                    or not re.fullmatch("(?:[a-f0-9]{24})?", row["local"])
                    or row["state"] not in ("pending", "completed", "unavailable", "stale", "unconfirmed")):
                raise ValueError
            _utc_stamp(row["at"])
        return rows

    @staticmethod
    def _files(ident):
        return (f"shopping-complete-{ident}.json", f"shopping-result-{ident}.json",
                f"shopping-claim-{ident}")

    def _resolve(self, rows, now):
        dirty = False
        cleanup = []
        for key, row in list(rows.items()):
            age = now - _utc_stamp(row["at"])
            if row["state"] != "pending":
                if age > timedelta(minutes=5) or age < -timedelta(seconds=5):
                    del rows[key]
                    dirty = True
                continue
            ident = row["id"]
            job, receipt, claim = self._files(ident)
            try:
                result = read_private_exchange(self.exchange, receipt, 1024)
                status = result.get("status")
                if (result.get("schema") != 1 or result.get("id") != ident
                        or status not in ("completed", "unavailable", "unconfirmed", "stale")):
                    status = "unconfirmed"
            except (OSError, ValueError, TypeError, AttributeError, RecursionError):
                if timedelta(seconds=-5) <= age < timedelta(minutes=3):
                    continue
                status = "unconfirmed"
            if status == "completed" and row["local"] and self.enabled():
                # Even if a household member re-adds the same name, never remove a new row.
                self.remove({"id": row["local"]})
            row["state"] = status
            cleanup.extend((job, receipt, claim))
            dirty = True
        if dirty:
            private_json(self.path, rows)
            for filename in cleanup:
                (self.exchange / filename).unlink(missing_ok=True)

    def poll(self):
        if self.path.exists():
            with self.lock:
                self._resolve(self._load(), datetime.now(timezone.utc))

    def _queue(self, rows, token, local, now):
        if not self.enabled() or len(rows) >= 200:
            raise ValueError
        key = _digest(token)
        if key in rows and rows[key]["state"] in ("pending", "completed"):
            return
        ident = secrets.token_hex(16)
        stamp = now.isoformat()
        rows[key] = {"id": ident, "local": local, "at": stamp, "state": "pending"}
        private_json(self.path, rows)
        private_json(self.exchange / self._files(ident)[0],
                     {"schema": 1, "id": ident, "requested_at": stamp, "token": token})

    def unpack(self, body, today):
        """Reparse the review and revalidate list identities on confirmation."""
        from .unpack import parse
        if (set(body) not in ({"text"}, {"text", "items", "save", "checks"})
                or not isinstance(body["text"], str) or not 1 <= len(body["text"]) <= 500):
            raise ValueError
        if "save" in body:
            if body["save"] is not True:
                raise ValueError
            for field in ("items", "checks"):
                values = body[field]
                if (not isinstance(values, list) or len(values) > 10
                        or not all(isinstance(v, str) and v for v in values)
                        or len(set(values)) != len(values)):
                    raise ValueError
        names, unknown = parse(body["text"], bare=True)
        if len(names) > 10:
            raise ValueError
        return self._view({}, (names, unknown, body, today))

    def _review(self, intake, rows, handles, jobs, now, message):
        from .family_pantry import Pantry
        from .unpack import match
        names, unknown, body, day = intake
        choices = []
        ambiguous = False
        for name in names:
            matches = [row for row in rows if match(name, row["name"])]
            selected = matches[0] if len(matches) == 1 and not matches[0]["pending"] else None
            if matches and (not selected or not selected["id"]):
                ambiguous = True
            choices.append({"name": name, "check": selected["id"] if selected else "",
                            "label": selected["name"] if selected else "",
                            "source": selected["source"] if selected else ""})
        if ambiguous:
            message = "Some matches need review in the shopping list. Only unique matches can be checked off."
        if not body.get("save"):
            if not choices:
                message = "No food matched. Try a short list, like chicken, Greek yogurt and grapes."
            return {"items": choices, "unknown": unknown, "message": message}
        accepted, checks = set(body["items"]), set(body["checks"])
        allowed = {item["check"] for item in choices if item["name"] in accepted and item["check"]}
        if not accepted or not accepted.issubset(names) or not checks.issubset(allowed):
            raise ValueError
        Pantry(self.root).unpack(accepted, day)
        queued = local = missed = 0
        for key in checks:
            token, other = handles[key]
            try:
                if token:
                    self._queue(jobs, token, other, now)
                    queued += 1
                elif self.remove({"id": other})["changed"]:
                    local += 1
                else:
                    missed += 1
            except (ValueError, OSError):
                missed += 1
        details = ["Pantry updated."]
        if queued:
            details.append(f"Syncing {queued} with Alexa. Check the shopping list for confirmation.")
        if local:
            details.append(f"Checked off {local} on Flight Wall.")
        if missed:
            details.append(f"Review {missed} in the shopping list.")
        if accepted - {item["name"] for item in choices if item["check"] in checks} and message:
            details.append(message)
        return {"saved": True, "queued": queued, "local": local, "missed": missed, "message": " ".join(details)}

    def view(self, body):
        return self._view(body)

    def _view(self, body, intake=None):
        fields = set(body)
        if (fields not in (set(), {"store"}, {"store", "save"}, {"store", "check"})
                or "save" in body and body["save"] is not True
                or "check" in body and (not isinstance(body["check"], str)
                                         or not re.fullmatch("[0-9a-f]{64}", body["check"]))):
            raise ValueError
        with self.lock:
            store = body.get("store", get_store(self.root))
            if not isinstance(store, str) or store not in STORES:
                raise ValueError
            if body.get("save"):
                set_store(self.root, store)
            now = datetime.now(timezone.utc)
            jobs = self._load()
            self._resolve(jobs, now)
            sample = _snapshot(self.root, now) if self.enabled() else None
            versions = _versions(self.exchange, sample)
            local = {row["name"].casefold(): row for row in self.local.snapshot()["items"]}
            wanted = body.get("check")
            results = []
            handles = {}
            matched = False
            message = ""
            if not sample:
                message = "Alexa is offline. Only Flight Wall items are available."
            elif not sample[2]:
                message = "Alexa supplied only part of the list. Use Alexa to check off those items."
            elif versions is None:
                message = "Alexa check-off is unavailable. The list is read-only for now."
            for i, name in enumerate(sample[1] if sample else []):
                other = local.pop(name.casefold(), {}).get("id", "")
                token = versions[i] if versions else None
                if token and versions.count(token) != 1:
                    token = None
                key = _digest(token) if token else ""
                ident = _digest("alexa:" + key + ":" + other) if key else ""
                if intake and ident:
                    handles[ident] = (token, other)
                if wanted and ident == wanted:
                    self._queue(jobs, token, other, now)
                    matched = True
                state = jobs.get(key, {}).get("state")
                if state in ("stale", "unavailable", "unconfirmed"):
                    message = "Alexa didn’t confirm a check-off. Check the current list before trying again."
                elif not key and versions is not None:
                    message = "Some entries need to be checked off in Alexa."
                results.append({"name": name, "id": ident, "source": "both" if other else "alexa",
                                "pending": state in ("pending", "completed")})
            for item in local.values():
                ident = _digest("local:" + item["id"])
                if intake:
                    handles[ident] = (None, item["id"])
                if wanted and ident == wanted:
                    if not self.remove({"id": item["id"]})["changed"]:
                        raise ValueError
                    matched = True
                    continue
                results.append({"name": item["name"], "id": ident, "source": "local", "pending": False})
            if wanted and not matched:
                raise ValueError
            if intake:
                return self._review(intake, results, handles, jobs, now, message)
            return {"store": store, "sections": group_items(results, store), "connected": sample is not None,
                    "complete": bool(sample and sample[2]), "message": message}
