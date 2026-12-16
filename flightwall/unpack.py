"""Offline grocery dictation. Only exact, individual pantry foods are actionable."""

import re

from .family_pantry import foods


_PURCHASE = (r"(?:(?:i|we)(?:'ve| have)?\s+)?(?:just\s+)?"
             r"(?:bought|got|picked up|purchased|brought home)\b")
_ADD = re.compile(r"(?:add|put)\s+(.+?)\s+(?:to|in|into)\s+(?:(?:the|our|my) )?pantry")
_ACTION = re.compile(_PURCHASE + r"[\s:]+")
_CLAUSE = re.compile(r"(?<!\d)[.!]+|[;\n]+|(?:,\s*|\s+(?:and|then)\s+)"
                     r"(?=(?:please )?(?:add\b|put\b|" + _PURCHASE + r"))")
_UNSAFE = re.compile(
    r"\?|\b(?:no|not|never|except|without|instead|minus|skip|but|or|forgot|forget|avoid|"
    r"cancel|clear|remove|delete|stop|need|want|wish|if|when|shopping list|grocery list|"
    r"calendar|timer|alarm|reminder|appointment|message|email|prescription|"
    r"don'?t|didn'?t|haven'?t|hasn'?t|can'?t|couldn'?t|won'?t|wouldn'?t)\b")
_COMPOUND = re.compile(r"\b(?:half and half|1/2 and 1/2|mixed peas and carrots|"
                       r"mac(?:aroni)? and cheese)\b")
_COUNT = re.compile(r"^(?:a couple of|a|an|some|one|two|three|four|five|six|seven|eight|nine|ten|"
                    r"eleven|twelve)\s+")
_PREP = re.compile(r"(?:finely |thinly |roughly )?(?:chopped|diced|minced|sliced|peeled|"
                   r"drained|grated|shredded|divided|softened)")


def _single(line):
    """Don't let a second item or a private qualifier disappear in recipe cleanup."""
    if not isinstance(line, str) or not 0 < len(line) <= 256:
        return None
    line = " ".join(line.casefold().split()).strip(". ")
    # A preparation note can follow a recipe quantity. Arbitrary text cannot.
    line, comma, note = line.partition(",")
    if comma and not _PREP.fullmatch(note.strip()):
        return None
    line = re.sub(r"\(\d+(?:\.\d+)?[ -]?(?:oz|lb|ounce|pound|g)s?\)", " ", line)
    if "(" in line or ")" in line:
        return None
    line = _COUNT.sub("", line.strip())
    found = foods([line], shopping=True)
    return next(iter(found)) if len(found) == 1 else None


def match(name, shopping_line):
    """Match a single equivalent food, never a fragment of another item."""
    key = _single(name)
    return key is not None and key == _single(shopping_line)


def parse(text, *, bare=False):
    """Return unique pantry names and unmatched phrases for transient review.

    Only the dedicated unpack entry accepts a bare list. Decline ambiguous,
    negated or mixed commands as a whole. No input is persisted here.
    """
    if not isinstance(text, str) or len(text) > 1024 or any(
            not c.isprintable() and not c.isspace() for c in text):
        raise ValueError("Use a short grocery list.")
    text = text.casefold().replace("’", "'").replace("&", " and ")
    text = " ".join(text.replace("\n", " ; ").split()).strip(" ,;.!").removeprefix("please ")
    text = re.sub(r"^(?:hey )?flight ?wall[ ,]+", "", text)
    text = re.sub(r"\b(lbs?|oz|tbsp|tsp)\.(?=\s)", r"\1", text)
    if not text or _UNSAFE.search(text):
        return [], []
    recognized, unknown = [], []
    for clause in _CLAUSE.split(text):
        clause = clause.strip(" ,").removeprefix("please ").removesuffix(" please").strip(" ,")
        if not clause:
            continue
        add = _ADD.fullmatch(clause)
        buy = _ACTION.match(clause)
        if add:
            clause = add[1]
        elif buy:
            clause = clause[buy.end():]
        elif not bare or re.match(r"(?:add|put|set|tell|show|send|make|i|we|what|how|do)\b", clause):
            return [], []
        clause = re.sub(r"\b(?:one|1) and a half\b", "1.5", clause)
        # Protect the conjunction only inside a recognized compound.
        clause = _COMPOUND.sub(lambda m: m[0].replace(" and ", "\0"), clause)
        for item in re.split(r",|(?<![\w-])and(?![\w-])", clause):
            item = item.strip().replace("\0", " and ")
            if not item:
                continue
            if len(item) > 256:
                raise ValueError("Use shorter grocery names.")
            key = _single(item)
            if key is not None:
                if key not in recognized:
                    recognized.append(key)
            elif item not in unknown:
                unknown.append(item)
            if len(recognized) + len(unknown) > 10:
                raise ValueError("Unpack up to ten items at a time.")
    return recognized, unknown
