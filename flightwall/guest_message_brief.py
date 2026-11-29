"""Give private host cards a short, bounded summary of an inbound message.

Only fixed topic and action codes leave the device. The guest's own words,
any supplied clock time and all reservation identifiers remain local.
"""
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import unicodedata
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .config import private_json
from .dinner_options import request_json


MAX_DAILY_REQUESTS = 4
MAX_TOPICS = 4
MAX_BODY_LENGTH = 4800
_TIME = re.compile(r"\bat\s+(1[0-2]|[1-9])(?::([0-5][0-9]))?\s*([ap])m\b")
_QUESTION = re.compile(r"\?|\b(?:can|could|may|should) (?:i|we|you)\b|\b(?:do|will|would) (?:you|we)\b|"
                       r"(?:^|[,])\s*(?:how|what time|when|which|where|is there)\b|\bplease (?:send|bring|confirm|let)\b")
_PROBLEM = re.compile(r"\b(?:leak(?:s|ing)?|broken|clogged|flood(?:ed|ing)?|missing|blocked|locked out|won't|"
                      r"can't|cannot|no hot water|no power|not (?:working|clean|opening|heating|cooling))\b")
_NEGATED_PROBLEM = re.compile(r"\b(?:no|not|never)\s+(?:a\s+)?(?:longer\s+)?(?:leak(?:s|ing)?|broken|clogged|missing|blocked)\b")
_CHECK_TIME = re.compile(r"\b(?:we|i)\s+(?:will|plan to|expect to|are(?: going to)?)\b|\bi am\b|\b(?:we'll|i'll|we're)\b")
_CHECKED_OUT = re.compile(r"\b(?:we|i)(?: have|'ve)? (?:already )?(?:checked out|left the (?:house|property|unit))\b")
_ACK = r"(?:great|perfect|okay|ok|sounds good|got it|understood|will do|that works(?: for (?:me|us))?)"
_THANKS_FOR = (
    r"(?:(?:the|your) (?:update|info(?:rmation)?|help|(?:quick )?(?:reply|response))"
    r"|letting (?:me|us) know|getting back to (?:me|us)|confirming|following up)"
)
_THANKS = re.compile(
    rf"(?:(?:hi|hello|hey)[!., ]+)?(?:{_ACK}[!., ]+)?"
    rf"(?:thank(?: you|s)(?: (?:so much|very much|again))?(?: for {_THANKS_FOR})?"
    rf"|(?:(?:i|we) )?(?:really )?appreciate (?:it|that|{_THANKS_FOR})|{_ACK})"
    r"(?:[!., ]+(?:you too|have a (?:good|great|nice|wonderful|lovely) (?:day|night|evening|weekend)))?"
    r"[!., ]*"
)
_LINK_OR_EMAIL = re.compile(r"(?i)\b(?:https?://|www\.)\S+|\b[^\s@]+@[^\s@]+")
_PATTERNS = {
    "pool": r"\b(?:pool|hot tub|spa)\b",
    "entry": r"\b(?:lock|locked out|door code|entry code|access code|key|unlock|access instructions)\b",
    "water": r"\b(?:water|toilet|tap|sink|shower|faucet|plumbing)\b",
    "climate": r"\b(?:a/c|\ba[.]c\b|air condition(?:er|ing)|thermostat|heater|heating)\b",
    "power": r"\b(?:electric(?:al|ity)?|power|outlet|breaker)\b",
    "internet": r"\b(?:wi[ -]?fi|internet|router|networks?)\b",
    "parking": r"\b(?:parking|driveway|park(?=\s*(?:[?!.,]|$)|\s+(?:at|in|near|on|our|my|the|a)\b))\b",
    "cleaning": r"\b(?:clean(?:ing)?|dirty|housekeeping|garbage|trash)\b",
    "supplies": r"\b(?:towels?|linens?|bedding|sheets?|blankets?|toilet paper|soap)\b",
    "noise": r"\b(?:loud|nois(?:e|y))\b",
    "payment": r"\b(?:payment|deposit|charg(?:e|ed)|refund|receipt|invoice)\b",
    "booking": r"\b(?:reservation|booking|chang(?:e|ing) (?:the |our )?dates|cancel(?:lation)?)\b",
}
_MATCHERS = {topic: re.compile(pattern) for topic, pattern in _PATTERNS.items()}
_LABELS = {
    "early_arrival": "early check-in", "late_departure": "late checkout", "checkin_time": "check-in timing",
    "checkout_time": "checkout timing", "checked_out": "checkout", "entry": "property access", "water": "plumbing",
    "pool": "the pool or hot tub", "pool_leak": "a pool or hot tub leak", "water_leak": "a plumbing leak",
    "lockout": "being locked out", "no_hot_water": "no hot water", "no_power": "a power outage",
    "climate": "heating or air conditioning", "power": "power",
    "internet": "Wi-Fi", "parking": "parking", "cleaning": "cleaning",
    "supplies": "guest supplies", "noise": "noise", "payment": "a payment",
    "booking": "the reservation", "question": "a question", "thanks": "an acknowledgment",
}
_ACTION_LABELS = {
    "notice": "FYI / NO REPLY INDICATED", "reply": "REPLY IN HOSPITABLE",
    "investigate": "CHECK THE ISSUE AND FOLLOW UP", "review": "REVIEW IN HOSPITABLE",
}
_PRIORITY = {"investigate": 0, "reply": 1, "review": 2, "notice": 3}
_SCHEDULE = {"early_arrival", "late_departure", "checkin_time", "checkout_time", "checked_out"}
_ISSUE_LABELS = {
    "pool_leak": "GUEST REPORTS A POOL OR HOT TUB LEAK", "water_leak": "GUEST REPORTS A PLUMBING LEAK",
    "lockout": "GUEST REPORTS BEING LOCKED OUT", "no_hot_water": "GUEST REPORTS NO HOT WATER",
    "no_power": "GUEST REPORTS A POWER OUTAGE",
}


def _minutes(text):
    found = {(int(hour) % 12 + (12 if meridiem == "p" else 0)) * 60 + int(minute or 0)
             for hour, minute, meridiem in _TIME.findall(text)}
    return next(iter(found)) if len(found) == 1 else None


def message_facts(body):
    """Extract fixed facts locally from bounded plain text."""
    if not isinstance(body, str) or not 0 < len(body) <= MAX_BODY_LENGTH:
        return ()
    body = unicodedata.normalize("NFKC", body).casefold().replace("’", "'")
    if _THANKS.fullmatch(" ".join(body.split())):
        return ({"topic": "thanks", "action": "notice"},)
    body = _LINK_OR_EMAIL.sub(" ", body)
    body = re.sub(r"\b([ap])\s*\.\s*m\.?", r"\1m", body)
    facts = []
    for match in re.finditer(r"[^?!.;\n]+[?!.;]?", body):
        line = match[0].strip()
        question = bool(_QUESTION.search(line))
        issue_text = _NEGATED_PROBLEM.sub("", line)
        problem = bool(_PROBLEM.search(issue_text))
        topics = [topic for topic, pattern in _MATCHERS.items() if pattern.search(line)]
        if re.search(r"\b(?:check(?:ing|ed)?[ -]?in|arriv(?:e|al|ing))\b", line):
            topics.insert(0, "early_arrival" if re.search(r"\bearl(?:y|ier)\b", line) and question else "checkin_time")
        if not question and _CHECKED_OUT.search(line):
            topics.insert(0, "checked_out")
        elif re.search(r"\b(?:check(?:ed|ing)?[ -]?out|depart(?:ure|ing)?)\b", line):
            topics.insert(0, "late_departure" if re.search(r"\blat(?:e|er)\b", line) and question else "checkout_time")
        if problem:
            for possible, plain_topic, pattern in (
                ("pool_leak", "pool", r"\bleak(?:ing|s)?\b"),
                ("water_leak", "water", r"\bleak(?:ing|s)?\b"),
                ("lockout", "entry", r"\blocked out\b"),
                ("no_hot_water", "water", r"\bno hot water\b"),
                ("no_power", "power", r"\bno power\b"),
            ):
                if plain_topic in topics and re.search(pattern, issue_text):
                    topics[topics.index(plain_topic)] = possible
                    if possible == "pool_leak" and "water" in topics:
                        topics.remove("water")
        if question and not topics:
            topics = ["question"]
        for topic in topics:
            if problem and topic not in _SCHEDULE:
                action = "investigate"
            elif question:
                action = "reply"
            elif not problem and topic in _SCHEDULE and (_CHECK_TIME.search(line) or _CHECKED_OUT.search(line)):
                action = "notice"
            else:
                action = "review"
            fact = {"topic": topic, "action": action}
            minutes = _minutes(line) if topic in _SCHEDULE else None
            if minutes is not None:
                fact["minutes"] = minutes
            facts.append(fact)
    ordered = sorted(facts, key=lambda fact: _PRIORITY[fact["action"]])
    result = {}
    for fact in ordered:
        result.setdefault(fact["topic"], fact)
    return tuple(result.values())[:MAX_TOPICS]


def message_brief(value):
    """Validate the exact projection allowed into private display rows."""
    if not isinstance(value, dict) or not {"topic", "action"} <= set(value) <= {"topic", "action", "minutes"}:
        return None
    topic, action = value["topic"], value["action"]
    if (not isinstance(topic, str) or topic not in _LABELS
            or not isinstance(action, str) or action not in _ACTION_LABELS
            or (action == "notice" and topic not in _SCHEDULE | {"thanks"})):
        return None
    if "minutes" in value and (topic not in _SCHEDULE or type(value["minutes"]) is not int
                               or not 0 <= value["minutes"] < 1440):
        return None
    return dict(value)


def message_brief_lines(value):
    value = message_brief(value)
    if not value:
        return "GUEST MESSAGE / DETAILS UNAVAILABLE", _ACTION_LABELS["review"]
    topic, action = value["topic"], value["action"]
    clock = ""
    if "minutes" in value:
        hour, minutes = divmod(value["minutes"], 60)
        clock = f" AT {hour % 12 or 12}:{minutes:02d} {'AM' if hour < 12 else 'PM'}"
    if topic == "thanks":
        summary = "GUEST SENT AN ACKNOWLEDGMENT"
    elif action == "notice":
        summary = {"checked_out": "GUEST SAYS THEY CHECKED OUT", "checkout_time": "GUEST SHARED CHECKOUT PLANS"}.get(
            topic, "GUEST SHARED CHECK-IN PLANS") + clock
    elif action == "reply":
        summary = ("GUEST ASKS A QUESTION" if topic == "question" else f"GUEST ASKS ABOUT {_LABELS[topic]}") + clock
    elif action == "investigate":
        summary = _ISSUE_LABELS.get(topic, f"POSSIBLE ISSUE WITH {_LABELS[topic]}") + clock
    else:
        summary = f"GUEST MESSAGE ABOUT {_LABELS[topic]}" + clock
    return summary.upper(), _ACTION_LABELS[action]


def _choice(response, choices):
    if (not isinstance(response, dict) or response.get("status") != "completed"
            or response.get("incomplete_details") or response.get("error")):
        return None
    output = response.get("output")
    if not isinstance(output, list) or len(output) > 4 or not all(isinstance(item, dict) for item in output):
        return None
    messages = [item for item in output if item.get("type") != "reasoning"]
    if len(messages) != 1 or (messages[0].get("type"), messages[0].get("role")) != ("message", "assistant"):
        return None
    content = messages[0].get("content")
    if not (isinstance(content, list) and len(content) == 1 and isinstance(content[0], dict)
            and content[0].get("type") == "output_text"):
        return None
    value = content[0].get("text")
    if not isinstance(value, str) or len(value) > 80:
        return None
    chosen = json.loads(value)
    if (isinstance(chosen, dict) and set(chosen) == {"topic"}
            and isinstance(chosen["topic"], str) and chosen["topic"] in choices):
        return chosen["topic"]
    return None


class GuestMessageSummaries:
    """Choose the lead among locally derived facts using at most four requests per day."""

    def __init__(self, data_dir, config_getter, private_lock, read_key, *, home_check, clock=None):
        self.path = Path(data_dir) / "host-message-ai-usage.json"
        self.config, self.private_lock, self.read_key = config_getter, private_lock, read_key
        self.home_check = home_check
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.cached = {}

    def _eligible_day(self):
        config, now = self.config(), self.clock()
        if (config.get("demo") is not False or config.get("guest_mode") is not False
                or any(config.get(key) is not True for key in (
                    "guest_message_summaries_enabled", "guest_ops_enabled", "guest_ops_details_enabled", "presence_enabled"))
                or self.home_check(now) is not True):
            return None
        return now.astimezone(ZoneInfo(config.get("timezone", "UTC"))).date()

    def _reserve(self, day, digest):
        with self.private_lock():
            if self.path.is_symlink():
                return False
            try:
                with self.path.open("rb") as handle:
                    raw = handle.read(513)
            except FileNotFoundError:
                raw = b""
                attempts = []
            else:
                if not raw or len(raw) > 512:
                    return False
                usage = json.loads(raw)
                if not isinstance(usage, dict) or set(usage) != {"day", "attempts"}:
                    return False
                previous = date.fromisoformat(usage["day"])
                attempts = usage["attempts"]
                if (previous > day or not isinstance(attempts, list) or len(attempts) > MAX_DAILY_REQUESTS
                        or any(not isinstance(item, str) or not re.fullmatch("[0-9a-f]{64}", item) for item in attempts)):
                    return False
                if previous < day:
                    attempts = []
            if digest in attempts or len(attempts) >= MAX_DAILY_REQUESTS:
                return False
            private_json(self.path, {"day": day.isoformat(), "attempts": [*attempts, digest]})
            return True

    def __call__(self, facts):
        facts = [fact for value in facts[:MAX_TOPICS] if (fact := message_brief(value))]
        if not facts:
            return None
        lead_priority = min(_PRIORITY[fact["action"]] for fact in facts)
        facts = [fact for fact in facts if _PRIORITY[fact["action"]] == lead_priority]
        fallback = facts[0]
        if len(facts) == 1:
            return fallback
        try:
            day = self._eligible_day()
            if day is None:
                return fallback
            facts_by_topic = {fact["topic"]: fact for fact in facts}
            # Do not send local clock values, raw messages, identity, or any account metadata.
            candidates = [{"topic": fact["topic"], "action": fact["action"]} for fact in facts]
            payload = json.dumps(candidates, separators=(",", ":"))
            digest = hashlib.sha256(payload.encode("ascii")).hexdigest()
            self.cached = {entry: choice for entry, choice in self.cached.items() if entry[0] == day}
            if (day, digest) in self.cached:
                return facts_by_topic[self.cached[day, digest]]
            key = self.read_key()
            if not self._reserve(day, digest) or self._eligible_day() != day:
                return fallback
            response = request_json("/v1/responses", key, {
                "model": "gpt-5-mini", "store": False, "max_output_tokens": 160,
                "reasoning": {"effort": "minimal"},
                "instructions": ("Choose one lead topic for a host. An issue to investigate is usually more "
                                 "important than a question or a schedule update. Keep the supplied facts. "
                                 "Return only the lead topic code, with no advice or prose."),
                "input": payload,
                "text": {"format": {"type": "json_schema", "name": "host_message_lead", "strict": True,
                                    "schema": {"type": "object", "required": ["topic"],
                                               "additionalProperties": False,
                                               "properties": {"topic": {"type": "string", "enum": list(facts_by_topic)}}}}},
            })
            topic = _choice(response, facts_by_topic)
            if topic and self._eligible_day() == day:
                self.cached[day, digest] = topic
                return facts_by_topic[topic]
        except (OSError, ValueError, TypeError, OverflowError, RecursionError, ZoneInfoNotFoundError):
            pass
        return fallback
