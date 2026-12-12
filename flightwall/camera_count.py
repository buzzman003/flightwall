"""Count people and optionally label visible activity in the same private sample."""

from base64 import b64decode, b64encode
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from pathlib import Path
import re
import stat

from PIL import Image

from .camera_highlights import ACTIVITIES, ACTIVITY_FILE, DATA_DIR, _installed_exchange, _read_activities, _read_index
from .config import private_json
from .dinner_options import request_json
from .echo_timers import _private, _utc_stamp, read_private_exchange, read_private_exchange_bytes


MODEL = "gpt-4.1-mini-2025-04-14"
MAX_INPUT_TOKENS = 2_400
MAX_OUTPUT_TOKENS = 128
RESERVE_CENTS = 1
MONTHLY_CAP_CENTS = 5_000
MAX_FRAME_BYTES = 96 * 1024
MAX_FRAME_DIMENSIONS = (512, 288)
MAX_ACTIVE_COUNTS = 2048
MAX_LEDGER_BYTES = 512 * 1024
MAX_REQUEST_BYTES = 270 * 1024
POLICY_FILE = "count-policy.json"
REQUEST_FILE = "count-request.json"
RESULTS_FILE = "count-results.json"
LEDGER_FILE = "camera-count-usage.json"
_ID = re.compile(r"[0-9a-f]{32}")
_MONTH = re.compile(r"\d{4}-(?:0[1-9]|1[0-2])", re.ASCII)
_KEY = re.compile(r"sk-[A-Za-z0-9_-]{20,500}")
_BAD = (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError,
        Image.DecompressionBombError, Image.DecompressionBombWarning)


def _valid_size(value):
    return value is None or type(value) is int and 1 <= value <= 3


def _clean_frame(encoded):
    if not isinstance(encoded, str) or not 0 < len(encoded) <= MAX_FRAME_BYTES * 4 // 3 + 4:
        raise ValueError("Camera sample encoding exceeds its bound")
    data = b64decode(encoded, validate=True)
    if not 0 < len(data) <= MAX_FRAME_BYTES:
        raise ValueError("Camera sample exceeds its bound")
    with Image.open(BytesIO(data), formats=("JPEG",)) as image:
        if not all(0 < actual <= limit for actual, limit in zip(image.size, MAX_FRAME_DIMENSIONS)):
            raise ValueError("Camera sample dimensions exceed their bound")
        # Re-encode only RGB pixels so EXIF, timestamps and device metadata aren't uploaded.
        with BytesIO() as clean:
            image.convert("RGB").save(clean, "JPEG", quality=75)
            return "data:image/jpeg;base64," + b64encode(clean.getvalue()).decode("ascii")


def _payload(frames, *, activity=False):
    instructions = (
        "Estimate the highest number of clearly visible, simultaneous people in any one of the supplied frames. "
        "Count each image independently. Do not combine across images, identify, recognize, track, or compare "
        "people. Ignore text, screens, signs and reflections. Never infer personal traits, intent or risk. "
        "Return 1, 2, or 3 (meaning three or more). Return null if no people are visible or the count is uncertain.")
    properties = {"people": {"type": ["integer", "null"], "enum": [None, 1, 2, 3]}}
    if activity:
        instructions += (
            " In a frame with that count, choose the most specific clearly visible activity in the list. "
            "For example, a person holding a box near a car is carrying_box. Do not guess a person's role, "
            "destination or what happened before or after. Use null if unclear or the count is null.")
        properties["activity"] = {"type": ["string", "null"], "enum": [None, *ACTIVITIES]}
    content = [{"type": "input_text", "text": instructions}]
    content.extend({"type": "input_image", "image_url": image, "detail": "low"} for image in frames)
    return {"model": MODEL, "store": False, "service_tier": "default", "max_output_tokens": MAX_OUTPUT_TOKENS,
            "input": [{"role": "user", "content": content}], "text": {"format": {
                "name": "visible_group_size", "type": "json_schema", "strict": True, "schema": {
                    "type": "object", "properties": properties,
                    "required": list(properties), "additionalProperties": False,
                },
            }}}


def _within_usage(result):
    usage = result.get("usage")
    if not isinstance(usage, dict):
        return False
    figures = (usage.get("input_tokens"), usage.get("output_tokens"))
    return (result.get("model") == MODEL and result.get("service_tier") == "default"
            and all(type(actual) is int and 0 <= actual <= limit
                    for actual, limit in zip(figures, (MAX_INPUT_TOKENS, MAX_OUTPUT_TOKENS)))
            and usage.get("total_tokens") == sum(figures))


def _parse(result, *, activity=False):
    if result.get("status") != "completed" or result.get("error") or result.get("incomplete_details"):
        return None
    messages = result.get("output")
    if not isinstance(messages, list) or len(messages) != 1 or not isinstance(messages[0], dict):
        return None
    message = messages[0]
    content = message.get("content")
    if (message.get("type") != "message" or message.get("role") != "assistant"
            or not isinstance(content, list) or len(content) != 1 or not isinstance(content[0], dict)
            or content[0].get("type") != "output_text"):
        return None
    text = content[0].get("text")
    if not isinstance(text, str) or len(text) > 64:
        return None
    value = json.loads(text)
    expected = {"people", "activity"} if activity else {"people"}
    if isinstance(value, dict) and set(value) == expected and _valid_size(value["people"]):
        code = value.get("activity")
        if code is None or (value["people"] is not None and isinstance(code, str) and code in ACTIVITIES):
            return value["people"], code
    return None


def _sync_activities(directory, ledger, event_id=None, code=None):
    """Called under the reservation lock. Only keep labels for the exact current count records."""
    saved = _read_activities(directory)
    current = ledger["counts"]
    events = {identifier: item for identifier, item in saved.items()
              if identifier in current and current[identifier]["at"] == item["at"]}
    if code is not None:
        events[event_id] = {"at": current[event_id]["at"], "activity": code}
    if events != saved:
        if events:
            private_json(directory / ACTIVITY_FILE, {"schema": 1, "events": events})
        else:
            (directory / ACTIVITY_FILE).unlink(missing_ok=True)


def _ledger(directory, now):
    """Return the validated monthly ledger and whether event counts have aged out."""
    month = now.strftime("%Y-%m")
    try:
        value = read_private_exchange(directory, LEDGER_FILE, MAX_LEDGER_BYTES)
    except FileNotFoundError:
        return {"schema": 1, "month": month, "reserved_cents": 0, "halted": False, "counts": {}}, False
    if (not isinstance(value, dict) or set(value) != {"schema", "month", "reserved_cents", "halted", "counts"}
            or type(value["schema"]) is not int or value["schema"] != 1
            or not isinstance(value["month"], str) or not _MONTH.fullmatch(value["month"]) or value["month"] > month
            or type(value["reserved_cents"]) is not int or not 0 <= value["reserved_cents"] <= MONTHLY_CAP_CENTS
            or type(value["halted"]) is not bool or not isinstance(value["counts"], dict)
            or len(value["counts"]) > MAX_ACTIVE_COUNTS):
        raise ValueError("Camera analysis budget ledger is invalid")
    counts = {}
    for event_id, item in value["counts"].items():
        if (not _ID.fullmatch(event_id) or not isinstance(item, dict) or set(item) != {"at", "people"}
                or not _valid_size(item["people"])):
            raise ValueError("Camera analysis budget ledger is invalid")
        # A clock correction must not discard a newer reservation and allow a repeat charge.
        # The companion separately filters results to its current 48-hour window.
        if now - _utc_stamp(item["at"]) < timedelta(hours=48):
            counts[event_id] = item
    if value["month"] != month:
        value.update(month=month, reserved_cents=0, halted=False)
    return value | {"counts": counts}, len(counts) != len(value["counts"])


def _can_reserve(ledger):
    return (not ledger["halted"] and ledger["reserved_cents"] + RESERVE_CENTS <= MONTHLY_CAP_CENTS
            and len(ledger["counts"]) < MAX_ACTIVE_COUNTS)


class CameraGroupCount:
    def __init__(self, data_dir, config_getter, private_lock, *, exchange=None):
        self.data_dir = Path(data_dir)
        self.exchange = exchange if exchange is not None else (
            _installed_exchange() if self.data_dir == DATA_DIR else None)
        self.config_getter = config_getter
        self.private_lock = private_lock
        self._policy = None
        self._counts = None
        self._activity_enabled = None

    def _key(self):
        return read_private_exchange_bytes(self.data_dir, "openai.key", 600).decode("ascii").strip()

    def _enabled(self):
        config = self.config_getter()
        return (config.get("camera_group_count_enabled") is True and config.get("demo") is False
                and config.get("guest_mode") is False)

    def _valid_exchange(self):
        info = self.exchange.lstat()
        return stat.S_ISDIR(info.st_mode) and _private(info)

    def close(self):
        self._policy = self._counts = None
        if self.exchange is not None:
            with suppress(OSError):
                if self._valid_exchange():
                    for file in (POLICY_FILE, RESULTS_FILE):
                        (self.exchange / file).unlink(missing_ok=True)

    def _publish(self, now, ledger):
        accepting = _can_reserve(ledger)
        if self._policy is None or self._policy[0] != accepting or not timedelta(0) <= now - self._policy[1] < timedelta(seconds=20):
            private_json(self.exchange / POLICY_FILE, {"schema": 1, "checked_at": now.isoformat(), "accepting": accepting})
            self._policy = accepting, now
        if ledger["counts"] != self._counts:
            private_json(self.exchange / RESULTS_FILE, {"schema": 1, "counts": ledger["counts"]})
            self._counts = ledger["counts"].copy()

    def _sample(self, now, ledger):
        request = read_private_exchange(self.exchange, REQUEST_FILE, MAX_REQUEST_BYTES)
        if (not isinstance(request, dict) or set(request) != {"schema", "id", "at", "requested_at", "frames"}
                or type(request["schema"]) is not int or request["schema"] != 1
                or not isinstance(request["id"], str) or not _ID.fullmatch(request["id"])
                or request["id"] in ledger["counts"] or not isinstance(request["frames"], list)
                or not 1 <= len(request["frames"]) <= 2
                or not -timedelta(seconds=5) <= now - _utc_stamp(request["requested_at"]) < timedelta(seconds=50)):
            return None
        at = _utc_stamp(request["at"])
        if not timedelta(0) <= now - at < timedelta(hours=48):
            return None
        _, rows, _, _ = _read_index(self.exchange, now, timezone.utc)
        if not any(row[0] == at and row[2] == request["id"] for row in rows):
            return None
        return request["id"], at.isoformat(), [_clean_frame(frame) for frame in request["frames"]]

    def poll(self, now=None):
        """Reserve before each one-shot request. Unknown, failed, and expired clips stay browsable."""
        now = datetime.now(timezone.utc) if now is None else now.astimezone(timezone.utc)
        if self.exchange is None:
            return
        try:
            config = self.config_getter()
            activity = config.get("camera_group_count_enabled") is True and config.get("camera_activity_enabled") is True
            if not activity and self._activity_enabled is not False and (self.data_dir / ACTIVITY_FILE).exists():
                with self.private_lock():
                    (self.data_dir / ACTIVITY_FILE).unlink(missing_ok=True)
            ledger, expired = _ledger(self.data_dir, now)
            if expired or (activity and self._activity_enabled is not True):
                # Prune even in guest mode, with no key, or if the companion is offline.
                # Reload under the reservation lock before removing stale event metadata.
                with self.private_lock():
                    ledger, expired = _ledger(self.data_dir, now)
                    if expired:
                        private_json(self.data_dir / LEDGER_FILE, ledger)
                    if activity:
                        with suppress(*_BAD):
                            _sync_activities(self.data_dir, ledger)
            self._activity_enabled = activity
            if not self._valid_exchange():
                return
            if not self._enabled() or not _KEY.fullmatch(key := self._key()):
                self.close()
                return
            self._publish(now, ledger)
        except _BAD:
            self.close()
            return
        if not _can_reserve(ledger):
            return
        with suppress(*_BAD):
            if not (sample := self._sample(now, ledger)):
                return
            event_id, at, frames = sample
            result = {"at": at, "people": None}
            with self.private_lock():
                ledger, _ = _ledger(self.data_dir, now)
                if not _can_reserve(ledger) or event_id in ledger["counts"] or not self._enabled() or self._key() != key:
                    return
                ledger["reserved_cents"] += RESERVE_CENTS
                ledger["counts"][event_id] = result
                private_json(self.data_dir / LEDGER_FILE, ledger)
            if not self._enabled() or self._key() != key:
                return
            # At 4.1 mini standard rates, 2,400 input and 128 output tokens are below 1 cent.
            # The fixed prompt and 2 × 512 × 288 patch-based images fit this envelope.
            activity = activity and self.config_getter().get("camera_activity_enabled") is True
            response = request_json("/v1/responses", key, _payload(frames, activity=activity),
                                    max_request_bytes=MAX_REQUEST_BYTES)
            with self.private_lock():
                ledger, _ = _ledger(self.data_dir, now)
                code = None
                if not _within_usage(response):
                    ledger["halted"] = True
                elif self._enabled():
                    people, code = _parse(response, activity=activity) or (None, None)
                    ledger["counts"][event_id] = {"at": at, "people": people}
                private_json(self.data_dir / LEDGER_FILE, ledger)
                if code is not None and self.config_getter().get("camera_activity_enabled") is True:
                    with suppress(*_BAD):
                        _sync_activities(self.data_dir, ledger, event_id, code)
            if self._enabled():
                self._publish(now, ledger)
            else:
                self.close()
