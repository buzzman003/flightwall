"""Cross-check an approved caption against an independent receiver."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
import re

from .airframes import AirframesClient, channel_label
from .airframes_listen import _permitted
from .broadcastify_api import CHANNELS
from .broadcastify_match import instruction
from .flight_radio import RadioCache
from .radio_provider import RadioProvider


@dataclass(frozen=True, repr=False)
class Cue:
    group: str
    heard: int
    text: str = field(compare=False)
    uid: str = field(default="", compare=False)
    duration_ms: int = field(default=0, compare=False)

    @property
    def lookback(self):
        return 42 if self.duration_ms else 30

    def near(self, start, duration):
        if self.duration_ms:
            # Enhanced Radar timestamps the END of a call. Atlanta Calls
            # receivers also reported starts up to 26s after that timestamp.
            latest = start if self.group in CHANNELS else start + duration
            allowance = 30 if self.group in CHANNELS else 21
            return (self.heard - 21 <= start + duration and latest <= self.heard + allowance
                    and abs(duration - self.duration_ms / 1000) <= 2)
        return -2 <= self.heard - start <= duration + 5

    def overlaps(self, row):
        # Heard time is near the end of speech. Receivers start squelch
        # independently. Never substitute another channel or nearest flight.
        return row.group == self.group and self.near(row.ts, row.duration)

    def agrees(self, words, ident):
        # Deliberately conservative. A matching flight number alone cannot
        # distinguish a clearance from a readback seconds later.
        phrase = _phrase(self.text, ident) if self.duration_ms else instruction(self.text, ident)
        heard = _phrase(words, ident) if self.duration_ms else instruction(words, ident)
        return len(phrase) >= 3 and phrase == heard


_TEENS = dict(zip("ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(),
                  map(str, range(10, 20))))


def _phrase(text, ident):
    """Compare common radio spellings without changing numbers, sides or negation."""
    if not instruction(text, ident):
        return ()
    text = re.sub(r"\b([0-3]?\d)([LRC])\b",
                  lambda m: m[1]+" "+{"L":"left", "R":"right", "C":"center"}[m[2]], text)
    text = re.sub(r"\btake[ -]off\b", "takeoff", text, flags=re.I)
    text = re.sub(r"(?<=\d)\.(?=\d)", " point ", text)
    text = re.sub(r"\bdecimal\b", "point", text, flags=re.I)
    words = instruction(text, ident)
    result = []
    for i, word in enumerate(words):
        if word in ("uh", "um"):
            continue
        if word == "thousand" and i and (words[i-1].isdigit() or words[i-1] in _TEENS):
            result.extend("000")
        elif word in _TEENS and words[i+1:i+2] == ("thousand",):
            result.extend(_TEENS[word])
        else:
            result.append(word)
    return tuple(result)


def enhanced_enabled(root):
    source = RadioProvider(root)
    return source.primary and source.audio_per_flight == 0


def enhanced_channels(row, ident):
    """Only complete, single-flight, text-only references with a resolved channel."""
    duration = row.get("duration_ms")
    frequency = row.get("frequency")
    others = row.get("other_channels", [])
    if (row.get("source") != "Enhanced Radar" or row.get("audio") is not False
            or row.get("single_callsign") is not True or not channel_label(frequency)
            or type(duration) is not int or not 0 < duration <= 20000
            or not isinstance(others, list) or len(others) > 3
            or len(instruction(row.get("text"), ident)) < 3):
        return ()
    return (frequency,) + tuple(f for f in others if channel_label(f)
                                and f.rsplit(":", 1)[0] == frequency.rsplit(":", 1)[0])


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
        air = AirframesClient(root).enabled
        enhanced = enhanced_enabled(root)
        result = {}
        for row in RadioCache(root).rows(key, when):
            heard = int(datetime.fromisoformat(row["at"]).timestamp())
            if not earliest <= heard <= latest:
                continue
            if (air and row.get("source") == "Airframes.io" and row.get("single_callsign") is True
                    and len(instruction(row["text"], ident)) >= 3):
                channels, ms = (row.get("frequency"),), 0
            elif enhanced:
                channels, ms = enhanced_channels(row, ident), row.get("duration_ms")
            else:
                continue
            for frequency in channels:
                group = _group(frequency)
                if not group:
                    continue
                cue = Cue(group, heard, row["text"], row["id"], ms)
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


def candidates(cue, rows):
    """A coarse clock may span several calls. Each still needs blind verification."""
    if not cue.duration_ms:
        row = unique_candidate(cue, rows)
        return [row] if row else []
    options = {(r.ts, r.duration): r for r in rows if cue.overlaps(r)}
    return sorted(options.values(), key=lambda r: abs(cue.heard - r.ts - r.duration))[:4]
