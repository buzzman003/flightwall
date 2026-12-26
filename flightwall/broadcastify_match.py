"""Conservative, offline matching of short ATC transmissions to Delta flights."""

import re


_ONES = dict(zip("zero one two three four five six seven eight nine".split(), "0123456789"))
_ONES.update(oh="0", tree="3", fife="5", niner="9")
_TEENS = dict(zip("ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(),
                  map(str, range(10, 20))))
_TENS = dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), "23456789"))
_NUMBER = r"(?:[0-9]+|" + "|".join((*_ONES, *_TEENS, *_TENS)) + r")"
_PREFIX = re.compile(r"\b(?:delta(?:\s+air\s*lines)?(?:\s+flight)?|dal|dl)(?=[\s,:0-9-])[\s,:-]*"
                     rf"(?={_NUMBER})")
_DIGITS = re.compile(rf"{_NUMBER}\b(?:[\s-]+{_NUMBER}\b)*")
_OTHER = re.compile(
    r"\b(?:american|united|southwest|frontier|spirit|jet\s*blue|sky\s*west|air canada|alaska|"
    r"allegiant|breeze|endeavor|brickyard|republic|envoy|speedbird|fedex|ups|cessna|november|"
    r"aal|ual|swa|fft|jbu|sky|skw|edv|rpa|fdx|nks|asa|aay|aca|baw|aa|ua|wn|b6)"
    r"(?:\s+flight)?[\s,:-]*" + _NUMBER + r"\b"
    r"|\b(?!dal|dl)[a-z]{2,3}[0-9]{1,4}\b|\bn[0-9]{1,5}[a-z]{0,2}\b"
)
_GROUND = re.compile(r"\b(?:taxi(?:way)?|via|onto|on|at|exit|turn|left|right|hold short of|"
                     r"gate|runway|rwy|november|alpha|bravo|charlie|echo)\s+$")
_RUNWAY_SIDE = re.compile(
    r"\b(?:runway|rwy|cleared to land|cleared for take[ -]?off)\s+"
    rf"({_NUMBER}(?:[\s-]+{_NUMBER})?)\s+(?:left|right)\s+$"
)
_INVALID_END = re.compile(
    r"[\s-]*(?:hundred|thousand|point|decimal|double|triple|alpha|bravo|charlie|[a-z])\b"
    r"|\s*(?:[/_-]|[.:]\s*\d|\.{2}|…|\d|,\d)"
    r"|[\s,]+(?:and|or|correction)\s+" + _NUMBER + r"\b"
    r"|,\s*" + _NUMBER + r"\b[.!?]?$"
)


def _digits(tokens: list[str]) -> str:
    """Join spoken digits and pairs without trying to repair missing digits."""
    result = ""
    i = 0
    while i < len(tokens):
        word = tokens[i]
        i += 1
        if word in _TENS:
            unit = _ONES.get(tokens[i]) if i < len(tokens) else None
            if unit and unit != "0":
                # "twenty five eight" could mean 25 8 or 20 5 8.
                if not result and len(tokens) == 3 and tokens[2] in _ONES:
                    return ""
                i += 1
            result += _TENS[word] + (unit or "0")
        else:
            result += _ONES.get(word, _TEENS.get(word, word))
    return result


def delta_callsign(text: str) -> str | None:
    """Return the single identifiable Delta callsign, independent of any target."""
    if not isinstance(text, str) or not 1 <= len(text) <= 600:
        return None
    text = text.lower().replace("‑", "-").replace("–", "-")
    if _OTHER.search(text):
        return None
    found = set()
    for prefix in _PREFIX.finditer(text):
        number = _DIGITS.match(text, prefix.end())
        if not number or _INVALID_END.match(text, number.end()):
            return None
        # Keep punctuation between the number and the next ATC instruction.
        # Never accept only a matching prefix of a longer number.
        digits = _digits(re.split(r"[\s-]+", number.group()))
        if not digits.strip("0") or len(digits) > 4:
            return None
        before = text[:prefix.start()]
        if _GROUND.search(before):
            # A readback can end "runway two six right Delta 2453"
            # without a comma. Do not interpret "turn right Delta 3"
            # or a trailing taxi instruction as a flight number.
            side = _RUNWAY_SIDE.search(before)
            if (not side or len(digits.lstrip("0")) < 3
                    or text[number.end():].strip(" .!?")):
                return None
            runway = _digits(re.split(r"[\s-]+", side[1]))
            if not runway or len(runway) > 2 or not 1 <= int(runway) <= 36:
                return None
        found.add("DAL" + digits.lstrip("0"))
    return found.pop() if len(found) == 1 else None


def unresolved(text: str) -> bool:
    """Never shop for a different result after identifying another flight."""
    if not isinstance(text, str) or not text.strip() or len(text) > 600:
        return False
    normalized = text.lower().replace("‑", "-").replace("–", "-")
    return (not _OTHER.search(normalized) and len(_PREFIX.findall(normalized)) <= 1
            and delta_callsign(normalized) is None)


def matches(text: str, target: str) -> bool:
    """Only accept a canonical, exact target. Missing input never matches."""
    return isinstance(target, str) and delta_callsign(text) == target


def instruction(text: str, target: str) -> tuple:
    """Comparable words from one exact call. Keep directions, numbers and negations."""
    if not matches(text, target):
        return ()
    line = text.lower().replace("‑", "-").replace("–", "-")
    prefix = _PREFIX.search(line)
    number = _DIGITS.match(line, prefix.end())
    if _PREFIX.search(line, number.end()):
        return ()
    body = line[:prefix.start()] + " " + line[number.end():]
    # Treat e.g. "two six" and "26" alike. Do not approximate radio
    # numbers, map synonyms or drop contradictory short words.
    words = re.findall(r"[a-z]+|[0-9]+", body)
    normalized = []
    for word in words:
        if word in _ONES or word.isdigit():
            normalized.extend(_ONES.get(word, word))
        else:
            normalized.append(word)
    return tuple(normalized)
