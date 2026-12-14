"""Optional editorial focus for the host board. Only counts leave Flight Wall."""
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .config import DEFAULT_TEXT_MODEL, private_json
from .dinner_options import request_json
from .guest_message_brief import actionable_message_brief
from .home_briefing import permitted, visible_sections


_DAYS = ("today", "tomorrow")
_IDLE = "none"
_ACTIONS = {
    "possible_turnovers": "VERIFY {n} POSSIBLE SAME-LISTING TURNOVER{plural}",
    "pending_messages": "REVIEW {n} PENDING GUEST MESSAGE{plural}",
    "support_followups": "REVIEW {n} SUPPORT FOLLOW-UP{plural}",
    "arrivals": "PREPARE FOR {n} CHECK-IN{plural}",
    "departures": "COORDINATE {n} CHECKOUT{plural}",
}


def _project(sections, now, timezone_name):
    """Use only currently valid host data, with dates governed by the display zone."""
    if not isinstance(now, datetime) or now.utcoffset() is None:
        return None
    try:
        today = now.astimezone(ZoneInfo(timezone_name)).date()
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        return None
    sections = visible_sections(sections, now, timezone_name)
    operations = sections.get("guest_ops")
    if operations is None:
        return None
    facts, turnover_listings = {}, {}
    for offset, label in enumerate(_DAYS):
        civil_day = (today + timedelta(days=offset)).isoformat()
        rows = [row for row in operations["rows"] if row["date"] == civil_day]
        if operations.get("detail") is True:
            arrivals = [row for row in rows if row["kind"] == "arrival"]
            departures = [row for row in rows if row["kind"] == "departure"]
            fact = {"arrivals": len(arrivals), "departures": len(departures)}
            # Matching labels can be ambiguous. Keep a potential turnover as
            # something to verify, and send only its count to the model.
            arriving = Counter(row["listing"].casefold() for row in arrivals if row.get("listing"))
            departing = Counter(row["listing"].casefold() for row in departures if row.get("listing"))
            matches = arriving & departing
            if matches:
                fact["possible_turnovers"] = sum(matches.values())
                labels = {row["listing"].casefold(): row["listing"]
                          for row in arrivals if row.get("listing")}
                turnover_listings[label] = [labels[key] for key in sorted(matches)]
        else:
            fact = {kind: rows[0][kind] for kind in ("arrivals", "departures")}
        if offset == 0 and "guest_messages" in sections:
            messages = sections["guest_messages"]["rows"]
            fact["pending_messages"] = sum(actionable_message_brief(row) is not None for row in messages)
            fact["support_followups"] = sum(row["kind"] == "support" for row in messages)
        facts[label] = fact
    return today, facts, turnover_listings


def _fingerprint(today, facts):
    projection = json.dumps([today.isoformat(), facts], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(projection.encode("ascii")).hexdigest()


def _codes(facts):
    return {day: tuple(code for code in _ACTIONS if facts[day].get(code, 0) > 0) or (_IDLE,)
            for day in _DAYS}


def operations_summary(sections, now, timezone_name, focus=None):
    """Produce two TV rows with trusted wording and an optional model-selected lead."""
    projected = _project(sections, now, timezone_name)
    if projected is None:
        return {}
    today, facts, turnover_listings = projected
    choices = _codes(facts)
    current = _fingerprint(today, facts)
    ordered = (isinstance(focus, dict) and focus.get("fingerprint") == current
               and all(focus.get(day) in choices[day] for day in _DAYS))
    rows = []
    for offset, label in enumerate(_DAYS):
        fact = facts[label]
        codes = choices[label]
        if ordered:
            first = focus[label]
            codes = (first,) + tuple(code for code in codes if code != first)
        actions = [_ACTIONS[code].format(n=fact[code], plural="" if fact[code] == 1 else "S")
                   for code in codes if code != _IDLE]
        rows.append({"date": (today + timedelta(days=offset)).isoformat(),
                     "arrivals": fact["arrivals"], "departures": fact["departures"],
                     "actions": actions, "turnover_listings": turnover_listings.get(label, [])})
    return {"rows": rows, "ai_ordered": bool(ordered)}


def _payload(facts, choices):
    schema = {"type": "object", "additionalProperties": False, "required": list(_DAYS),
              "properties": {day: {"type": "string", "enum": list(choices[day])} for day in _DAYS}}
    return {
        "model": DEFAULT_TEXT_MODEL, "store": False, "max_output_tokens": 256,
        "reasoning": {"effort": "none"},
        "instructions": (
            "Choose the most useful lead action for the lodging team for each relative day. "
            "A possible same-listing turnover is a coordination risk to check. "
            "Weigh unresolved guest or support follow-ups and scheduled movements. "
            "Choose only from the supplied action codes. Return no advice, dates, or free text."
        ),
        "input": json.dumps({"aggregate_counts": facts, "available_actions": choices}, separators=(",", ":")),
        "text": {"format": {"type": "json_schema", "name": "host_operations_focus", "strict": True, "schema": schema}},
    }


def _parse(response, choices):
    if (not isinstance(response, dict) or response.get("status") != "completed"
            or response.get("error") or response.get("incomplete_details")):
        return None
    output = response.get("output")
    if not isinstance(output, list) or len(output) > 4:
        return None
    messages = [item for item in output if isinstance(item, dict) and item.get("type") != "reasoning"]
    if len(messages) != 1 or (messages[0].get("type"), messages[0].get("role")) != ("message", "assistant"):
        return None
    parts = messages[0].get("content")
    if (not isinstance(parts, list) or len(parts) != 1 or not isinstance(parts[0], dict)
            or parts[0].get("type") != "output_text"):
        return None
    text = parts[0].get("text")
    if not isinstance(text, str) or len(text) > 140:
        return None
    result = json.loads(text)
    if isinstance(result, dict) and set(result) == set(_DAYS) and all(result[day] in choices[day] for day in _DAYS):
        return result
    return None


class OperationsFocus:
    """Reserve one model attempt per local day, including an uncertain failure."""

    def __init__(self, data_dir, config_getter, private_lock, read_key, *, home_check, clock=None):
        self.path = Path(data_dir) / "host-operations-ai-usage.json"
        self.config_getter, self.private_lock = config_getter, private_lock
        self.read_key, self.home_check = read_key, home_check
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._cached = None

    def enabled(self, now):
        config = self.config_getter()
        return (config.get("guest_ops_summary_enabled") is True and config.get("guest_ops_enabled") is True
                and config.get("setup_required") is not True
                and permitted(config, {"chris_home": True}) and self.home_check(now) is True)

    def selection(self, sections, now):
        cached = self._cached
        if cached is None or not self.enabled(now):
            return None
        projected = _project(sections, now, self.config_getter().get("timezone", "UTC"))
        if projected is not None and _fingerprint(*projected[:2]) == cached["fingerprint"]:
            return cached.copy()
        return None

    def _reserve(self, day):
        with self.private_lock():
            if self.path.is_symlink():
                return False
            try:
                with self.path.open("rb") as stream:
                    raw = stream.read(257)
            except FileNotFoundError:
                raw = None
            if raw is not None:
                if len(raw) > 256:
                    return False
                usage = json.loads(raw)
                if not isinstance(usage, dict) or set(usage) != {"day"} or not isinstance(usage["day"], str):
                    return False
                old_day = date.fromisoformat(usage["day"])
                if old_day.isoformat() != usage["day"] or old_day >= day:
                    return False
            private_json(self.path, {"day": day.isoformat()})
            return True

    def poll(self, sections, now):
        try:
            if not self.enabled(now):
                return
            zone_name = self.config_getter().get("timezone", "UTC")
            projected = _project(sections, now, zone_name)
            if projected is None:
                return
            today, facts, _ = projected
            choices = _codes(facts)
            if all(len(codes) <= 1 for codes in choices.values()):
                return
            before = self.clock()
            if not self.enabled(before) or _project(sections, before, zone_name) != projected:
                return
            key = self.read_key()
            if not self._reserve(today):
                return
            dispatch = self.clock()
            if (not self.enabled(dispatch)
                    or _project(sections, dispatch, self.config_getter().get("timezone", "UTC")) != projected):
                return
            choice = _parse(request_json("/v1/responses", key, _payload(facts, choices)), choices)
            finished = self.clock()
            if (choice is not None and self.enabled(finished)
                    and _project(sections, finished, self.config_getter().get("timezone", "UTC")) == projected):
                self._cached = {"fingerprint": _fingerprint(today, facts), **choice}
        except (OSError, TypeError, ValueError, OverflowError, RecursionError):
            # No model reply, credential or reservation metadata goes to logs.
            pass
