"""Cross-check a live Airframes caption against independent Atlanta audio."""
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .airframes import AirframesClient, channel_label
from .airframes_listen import _permitted
from .broadcastify_api import CHANNELS
from .broadcastify_match import instruction
from .flight_radio import RadioCache


@dataclass(frozen=True, repr=False)
class Cue:
    group: str
    heard: int
    text: str = field(compare=False)
    uid: str = field(default="", compare=False)

    def overlaps(self, row):
        # Heard time is near the end of speech. Receivers start squelch
        # independently. Never substitute another channel or nearest flight.
        return row.group == self.group and -2 <= self.heard - row.ts <= row.duration + 5

    def agrees(self, words, ident):
        # Deliberately conservative. A matching flight number alone cannot
        # distinguish a clearance from a readback seconds later.
        phrase = instruction(self.text, ident)
        return len(phrase) >= 3 and phrase == instruction(words, ident)


def _group(frequency):
    if not channel_label(frequency):
        return None
    scope, facility, role, khz = frequency.split(":")
    if (scope, facility) not in (("airport", "KATL"), ("tracon", "A80")):
        return None
    if scope == "tracon" and role not in ("APP", "DEP"):
        return None
    role = "CLD" if role == "DEL" else role
    return next((g for g, channel in CHANNELS.items() if channel == (role, int(khz))), None)


def cues(root, key, ident, departure, token, now, earliest):
    """Use the same leg's existing caption cache. Never poll either API here."""
    try:
        when = datetime.fromtimestamp(now, timezone.utc)
        if not _permitted(root, departure, when, token):
            return ()
        return stored_cues(root, key, ident, when, earliest, now)[-24:]
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return ()


def stored_cues(root, key, ident, when, earliest, latest):
    """Local text only. Check retention against the wall clock, even in replay."""
    try:
        if not AirframesClient(root).enabled:
            return ()
        result = {}
        for row in RadioCache(root).rows(key, when):
            if (row.get("source") != "Airframes.io" or row.get("single_callsign") is not True
                    or len(instruction(row["text"], ident)) < 3):
                continue
            group = _group(row.get("frequency"))
            heard = int(datetime.fromisoformat(row["at"]).timestamp())
            if group and earliest <= heard <= latest:
                cue = Cue(group, heard, row["text"], row["id"])
                # Two captions on the same channel/second cannot disambiguate audio.
                result[cue] = cue if cue not in result else None
        return tuple(sorted((c for c in result.values() if c), key=lambda c: c.heard))
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return ()


def unique_candidate(cue, rows):
    # A changed signed URL is still the same group/second. Ambiguous
    # recordings get no special treatment. Ordinary listening is unaffected.
    choices = {(r.group, r.ts, r.duration): r for r in rows if cue.overlaps(r)}
    return next(iter(choices.values())) if len(choices) == 1 else None
