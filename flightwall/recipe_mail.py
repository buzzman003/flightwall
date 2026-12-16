"""Private, bounded delivery of a selected recipe, off until SMTP setup."""
from datetime import datetime, timezone, timedelta
from email.message import EmailMessage
import hashlib
import json
from pathlib import Path
import re
import smtplib
import ssl
import time
import unicodedata

from .config import private_json
from .grocery_sections import STORES, get_store, group_items

_ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9.-]{1,180}\.[A-Za-z]{2,32}")
_MAX_ROWS = 48
_MAX_BODY = 12000
# JSON may encode one supplementary Unicode character as 12 ASCII bytes.
_MAX_OUTBOX_BYTES = _MAX_ROWS * (12 * _MAX_BODY + 2500)


def _by_department(directory, names):
    store = get_store(directory)
    lines = [STORES[store]]
    for section in group_items([{"name": name} for name in names], store):
        lines.extend(["", section["name"]])
        lines.extend("- " + row["name"] for row in section["items"])
    return "\n".join(lines)


def validate_mail_settings(settings):
    if not isinstance(settings, dict) or set(settings) != {"sender", "recipient", "app_password"}:
        raise ValueError("Invalid recipe mail settings")
    sender, recipient, password = (settings[key] for key in ("sender", "recipient", "app_password"))
    if (not all(isinstance(x, str) and _ADDRESS.fullmatch(x) for x in (sender, recipient))
            or not sender.casefold().endswith("@gmail.com")
            or not isinstance(password, str) or not re.fullmatch(r"[A-Za-z0-9]{16}", password)):
        raise ValueError("Use a Gmail sender, a complete recipient address, and a separate app password")
    return settings


class RecipeMail:
    max_outbox_bytes = _MAX_OUTBOX_BYTES
    _delays = {"queued": timedelta()}

    def __init__(self, data_dir, lock, *, enabled=lambda: True, smtp_factory=smtplib.SMTP_SSL):
        self.directory = Path(data_dir)
        self.credentials = self.directory / "recipe-mail.json"
        self.outbox = self.directory / "recipe-outbox.json"
        self.lock = lock
        self.enabled = enabled
        self.smtp_factory = smtp_factory
        self.next_connection = 0.0

    @staticmethod
    def _read(path, maximum):
        if path.is_symlink() or path.stat().st_size > maximum:
            raise ValueError("Invalid private recipe mail file")
        return json.loads(path.read_text(encoding="utf-8"))

    def _config(self):
        return validate_mail_settings(self._read(self.credentials, 4096))

    @staticmethod
    def _binding(settings):
        return hashlib.sha256((settings["sender"].lower() + "\0" + settings["recipient"].lower()).encode()).hexdigest()

    def _rows(self, now):
        try:
            rows = self._read(self.outbox, self.max_outbox_bytes)
        except FileNotFoundError:
            return {}, False
        if not isinstance(rows, dict) or len(rows) > _MAX_ROWS:
            raise ValueError("Invalid recipe outbox")
        current = {}
        cleaned = False
        for key, row in rows.items():
            if not isinstance(row, dict):
                continue
            created = datetime.fromisoformat(row["created_at"])
            if not timedelta() <= now - created < timedelta(days=7):
                continue
            delay = self._delays.get(row.get("status"))
            if delay is not None and now - created > delay + timedelta(hours=1):
                row = self._receipt(row, "expired")
                cleaned = True
            current[key] = row
        return current, cleaned or len(current) != len(rows)

    @staticmethod
    def _receipt(row, status):
        """Keep only the deduplication receipt once a send is reserved or expired."""
        return {"binding": row["binding"], "created_at": row["created_at"], "status": status}

    def status(self):
        """Local terminal only: never return addresses, recipes, or credentials."""
        try:
            settings = self._config()
        except FileNotFoundError:
            return {"configured": False, "status": "not_configured"}
        except (OSError, ValueError, TypeError, KeyError):
            return {"configured": False, "status": "invalid_settings"}
        try:
            with self.lock():
                rows, _ = self._rows(datetime.now(timezone.utc))
                binding = self._binding(settings)
                counts = {status: 0 for status in (*self._delays, "accepted", "unconfirmed", "expired")}
                for row in rows.values():
                    if row.get("binding") == binding and row.get("status") in counts:
                        counts[row["status"]] += 1
            return {"configured": True, "enabled": self.enabled(), "recent": counts}
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            return {"configured": True, "status": "outbox_unavailable"}

    def selection_status(self, number, day, generation):
        """Only expose the decision for this exact selection, never the message."""
        try:
            binding = self._binding(self._config())
            key = hashlib.sha256(f"{day}|{generation}|{number}|{binding}".encode()).hexdigest()
            with self.lock():
                rows, _ = self._rows(datetime.now(timezone.utc))
                return rows.get(key, {}).get("status")
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            return None

    def queue(self, option, day, generation, *, create=True, groceries=()):
        """Report the existing reservation on a replay, without creating or resending mail."""
        settings = self._config()
        binding = self._binding(settings)
        key = hashlib.sha256(f"{day}|{generation}|{option['number']}|{binding}".encode()).hexdigest()
        now = datetime.now(timezone.utc)
        with self.lock():
            rows, cleaned = self._rows(now)
            if key in rows or not create or len(rows) >= _MAX_ROWS:
                if cleaned:
                    private_json(self.outbox, rows)
                if key in rows:
                    status = rows[key].get("status")
                    return status if status in ("queued", "accepted", "expired", "unconfirmed") else "unconfirmed"
                return "full" if create else "unconfirmed"
            course = "Dessert" if option.get("dessert") else "Dinner"
            lines = [option['title'], f"{course} for {day}",
                     f"Serves {option['servings']} · about {option['minutes']} minutes"]
            if option.get('sides'):
                lines.append(('Serve with ' if option.get("dessert") else 'Sides: ') + option['sides'])
            if groceries:
                lines.extend(["", "Shopping for this recipe", _by_department(self.directory, groceries)])
            lines.extend(['', 'Ingredients', *('- ' + line for line in option['ingredients']), '', 'Directions',
                          *(f'{i}. {line}' for i, line in enumerate(option['steps'], 1))])
            body = '\n'.join(lines)
            if len(body) > _MAX_BODY:
                raise ValueError("Recipe message exceeds its limit")
            rows[key] = {"binding": binding, "created_at": now.isoformat(), "status": "queued",
                         "subject": "Flight Wall recipe: " + option['title'], "body": body}
            private_json(self.outbox, rows)
            return "queued"

    def _content(self, row):
        return row["subject"], row["body"]

    def _due_content(self, row, binding, now):
        delay = self._delays.get(row.get("status"))
        if (delay is not None and row.get("binding") == binding
                and now >= datetime.fromisoformat(row["created_at"]) + delay):
            return self._content(row)
        return None

    def poll(self):
        """Retry connection failures; reserve immediately before submitting a message."""
        if time.monotonic() < self.next_connection or not self.enabled():
            return
        settings = self._config()
        binding = self._binding(settings)
        with self.lock():
            now = datetime.now(timezone.utc)
            rows, cleaned = self._rows(now)
            for key, row in rows.items():
                content = self._due_content(row, binding, now)
                if content is not None:
                    break
            else:
                if cleaned:
                    private_json(self.outbox, rows)
                return
            subject, body = content
        message = EmailMessage()
        message['From'], message['To'], message['Subject'] = settings['sender'], settings['recipient'], subject
        message['Message-ID'] = f'<{key}@flightwall.local>'
        message.set_content(body)
        if not self.enabled() or self._config() != settings:
            return
        try:
            with self.smtp_factory('smtp.gmail.com', 465, timeout=8, context=ssl.create_default_context()) as smtp:
                smtp.login(settings['sender'], settings['app_password'])
                with self.lock():
                    now = datetime.now(timezone.utc)
                    rows, cleaned = self._rows(now)
                    row = rows.get(key, {})
                    if (not self.enabled() or self._config() != settings
                            or self._due_content(row, binding, now) != content):
                        if cleaned:
                            private_json(self.outbox, rows)
                        return
                    rows[key] = self._receipt(row, "unconfirmed")
                    private_json(self.outbox, rows)
                if not smtp.send_message(message):
                    with self.lock():
                        rows, _ = self._rows(datetime.now(timezone.utc))
                        if key in rows:
                            rows[key]['status'] = 'accepted'
                            private_json(self.outbox, rows)
        except OSError:
            self.next_connection = time.monotonic() + 60
            raise


class ShoppingMail(RecipeMail):
    """Deliver a fresh, complete Alexa list to the locally bound recipient."""

    # Each list has up to 100 256-character items, plus bullets and newlines.
    max_outbox_bytes = _MAX_ROWS * (12 * 27000 + 2500)
    _delays = {**RecipeMail._delays, "scheduled": timedelta(minutes=15)}

    def __init__(self, data_dir, lock, **kwargs):
        super().__init__(data_dir, lock, **kwargs)
        self.outbox = self.directory / "shopping-mail-outbox.json"
        self.binding_file = self.directory / "shopping-mail-recipient.json"

    def bind_recipient(self, recipient):
        settings = super()._config()
        if recipient.casefold() != settings["recipient"].casefold():
            raise ValueError("The recipient must match the configured household email recipient")
        private_json(self.binding_file, {"binding": self._binding(settings)})

    def _config(self):
        settings = super()._config()
        if self._read(self.binding_file, 1024) != {"binding": self._binding(settings)}:
            raise ValueError("The shopping email recipient needs local setup")
        return settings

    @staticmethod
    def _ingredient(name):
        key = " ".join(unicodedata.normalize("NFKC", name).casefold().split())
        return hashlib.sha256(key.encode()).hexdigest()

    def schedule_recipe_list(self, name):
        """Coalesce confirmed recipe additions into one durable, recipient-bound reminder."""
        if not isinstance(name, str) or not name.strip() or len(name) > 256:
            raise ValueError("Invalid shopping ingredient")
        ingredient = self._ingredient(name)
        with self.lock():
            if not self.enabled():
                return "disabled"
            try:
                binding = self._binding(self._config())
            except (OSError, ValueError, TypeError, KeyError):
                return "not_configured"
            now = datetime.now(timezone.utc)
            rows, _ = self._rows(now)
            ingredients = []
            for key, row in rows.items():
                if row.get("status") == "scheduled" and row.get("binding") == binding:
                    ingredients = row["ingredients"]
                    if ingredient in ingredients:
                        return "scheduled"
                    del rows[key]
                    break
            if len(rows) >= _MAX_ROWS:
                return "full"
            # Change the key on every extension so an in-flight SMTP login
            # cannot reserve an older version of the batch.
            key = hashlib.sha256(f"recipe-shopping|{binding}|{now.isoformat()}|{ingredient}".encode()).hexdigest()
            rows[key] = {"binding": binding, "created_at": now.isoformat(), "status": "scheduled",
                         "ingredients": [*ingredients[-99:], ingredient]}
            private_json(self.outbox, rows)
            return "scheduled"

    def _content(self, row):
        if row["status"] != "scheduled":
            return super()._content(row)
        from .echo_shopping import read_shopping_items

        # Require the complete current native list, both before connecting and
        # before submitting. Never send an unrelated list after a clear.
        items = read_shopping_items(self.directory)
        if not items or not any(self._ingredient(item) in row["ingredients"] for item in items):
            return None
        return "Alexa shopping list", _by_department(self.directory, items)

    def queue_list(self, request_id, read_items):
        if not isinstance(request_id, str) or not re.fullmatch(r"[!-~]{1,512}", request_id):
            raise ValueError("Invalid shopping email request identifier")
        if not self.enabled():
            return "disabled"
        try:
            settings = self._config()
        except (OSError, ValueError, TypeError, KeyError):
            return "not_configured"
        binding = self._binding(settings)
        key = hashlib.sha256(("shopping-email|" + binding + "|" + request_id).encode()).hexdigest()
        with self.lock():
            now = datetime.now(timezone.utc)
            rows, _ = self._rows(now)
            if key in rows:
                return rows[key]["status"]
            items = read_items()
            if items is None:
                return "unavailable"
            if not items:
                return "empty"
            if len(rows) >= _MAX_ROWS:
                return "full"
            rows[key] = {"binding": binding, "created_at": now.isoformat(), "status": "queued",
                         "subject": "Alexa shopping list", "body": _by_department(self.directory, items)}
            private_json(self.outbox, rows)
        return "queued"
