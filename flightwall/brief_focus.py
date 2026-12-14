"""Bounded optional prioritization of verified display facts."""
from __future__ import annotations

import json

from .config import DEFAULT_TEXT_MODEL, private_json
from .dinner_options import request_json
from .home_actions import HOME_FOCUS_CODES, enabled as home_actions_enabled
from .household_policy import both_adults_away


FOCUS_CODES = frozenset({"airport_delay", "arrival_change", "arrival_estimate", "arrival_estimate_change",
                         "departure_change", "gate_change", "weather", "leave_time"})
DAILY_LIMIT = 4


def _payload(codes, name, instructions):
    schema = {"type": "object", "additionalProperties": False, "required": ["focus"],
              "properties": {"focus": {"type": "string", "enum": list(codes)}}}
    return {
        "model": DEFAULT_TEXT_MODEL, "store": False, "max_output_tokens": 256,
        "reasoning": {"effort": "none"},
        "instructions": instructions + " Return only one of the supplied categories. Do not produce advice or text.",
        "input": json.dumps({"available_categories": codes}),
        "text": {"format": {"type": "json_schema", "name": name, "strict": True, "schema": schema}},
    }


def _parse(response, codes):
    if (not isinstance(response, dict) or response.get("status") != "completed"
            or response.get("error") or response.get("incomplete_details")):
        return None
    output = response.get("output")
    if not isinstance(output, list) or len(output) > 4 or not all(isinstance(item, dict) for item in output):
        return None
    messages = [item for item in output if isinstance(item, dict) and item.get("type") != "reasoning"]
    if len(messages) != 1 or (messages[0].get("type"), messages[0].get("role")) != ("message", "assistant"):
        return None
    parts = messages[0].get("content")
    if not isinstance(parts, list) or len(parts) != 1 or not isinstance(parts[0], dict):
        return None
    text = parts[0].get("text")
    if parts[0].get("type") != "output_text" or not isinstance(text, str) or len(text) > 100:
        return None
    selected = json.loads(text)
    if isinstance(selected, dict) and set(selected) == {"focus"} and selected["focus"] in codes:
        return selected["focus"]
    return None


class BriefFocus:
    category_codes = FOCUS_CODES
    usage_file = "brief-focus-usage.json"
    schema_name = "flight_brief_focus"
    instructions = ("Choose the one household travel update worth reading first. "
                    "Prioritize a substantial change to when the family should expect someone home, a gate change, "
                    "or a fresh arrival estimate. Airport advisories and weather observations provide context.")

    def __init__(self, data_dir, config_getter, private_lock, read_key, *, presence_getter=None):
        self.path = data_dir / self.usage_file
        self.config_getter = config_getter
        self.private_lock = private_lock
        self.read_key = read_key
        self.presence_getter = presence_getter
        self._decisions = {}

    def enabled(self):
        config = self.config_getter()
        return (config.get("brief_focus_enabled") is True and config.get("demo") is False
                and config.get("guest_mode") is False and config.get("flight_cards_visible") is True)

    def selection(self, codes, day):
        return self._decisions.get((day, self._candidates(codes))) if self.enabled() else None

    def _candidates(self, codes):
        return tuple(sorted(self.category_codes.intersection(codes)))

    def _presence_allows_request(self):
        return not (self.presence_getter and both_adults_away(self.presence_getter()))

    def _reserve(self, day, codes):
        with self.private_lock():
            try:
                if self.path.is_symlink() or self.path.stat().st_size > 2048:
                    return False
                attempts = json.loads(self.path.read_text(encoding="ascii"))
            except FileNotFoundError:
                attempts = {"day": day, "categories": []}
            if (not isinstance(attempts, dict) or set(attempts) != {"day", "categories"}
                    or not isinstance(attempts["day"], str) or attempts["day"] > day
                    or not isinstance(attempts["categories"], list) or len(attempts["categories"]) > DAILY_LIMIT
                    or any(not isinstance(row, list) or not all(isinstance(item, str) for item in row)
                           or not 2 <= len(row) <= len(self.category_codes) or list(self._candidates(row)) != row
                           for row in attempts["categories"])):
                return False
            if attempts["day"] < day:
                attempts = {"day": day, "categories": []}
            rows = attempts["categories"]
            if list(codes) in rows or len(rows) >= DAILY_LIMIT:
                return False
            rows.append(list(codes))
            private_json(self.path, attempts)
            return True

    def poll(self, codes, day):
        codes = self._candidates(codes)
        if len(codes) < 2 or not self.enabled():
            return
        self._decisions = {key: choice for key, choice in self._decisions.items() if key[0] == day}
        try:
            key = self.read_key()
            if not self._presence_allows_request():
                return
            if not self._reserve(day, codes) or not self.enabled() or not self._presence_allows_request():
                return
            payload = _payload(codes, self.schema_name, self.instructions)
            choice = _parse(request_json("/v1/responses", key, payload), codes)
        except (OSError, ValueError, TypeError):
            return  # Local ordering stays available, even on refusal or failure.
        if choice and self.enabled() and self._presence_allows_request():
            self._decisions[day, codes] = choice


class HomeActionFocus(BriefFocus):
    category_codes = frozenset(HOME_FOCUS_CODES.values())
    usage_file = "home-action-focus-usage.json"
    schema_name = "home_board_focus"
    instructions = ("Choose the household board item to show first after separately ranked urgent items. "
                    "An upcoming appointment or guest waiting for an answer can take precedence over pending "
                    "verification or an opaque inbox counter. Treat inbox counters equally.")

    def enabled(self):
        config = self.config_getter()
        return config.get("home_action_focus_enabled") is True and home_actions_enabled(config)

    def _presence_allows_request(self):
        chris = self.presence_getter().get("chris", {}) if self.presence_getter else {}
        return chris.get("state") == "home" and chris.get("stale") is False
