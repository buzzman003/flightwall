"""Shared food estimates. Never retain a shopping list, quantities or free text."""
from collections import Counter
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import re
import stat
import threading
import unicodedata

from .config import private_json
from .echo_timers import _private
from .family_cookbook import DESSERTS, _MAINS

_LOCK = threading.RLock()
# Bounded opaque IDs only, irrespective of where the purchase was made.
_MAX_RECEIPTS = 512
# Conservative full-name matching. Never turn "garlic powder" into garlic,
# "coconut milk" into milk, or "peanut butter" into butter.
_ALIASES = {
    "garlic cloves": "garlic", "garlic clove": "garlic", "cloves garlic": "garlic",
    "chicken breasts": "chicken breast", "chicken thighs": "chicken thigh",
    "chicken stock": "chicken broth", "black bean": "black beans",
    "ground cumin": "cumin", "ground cinnamon": "cinnamon", "ground black pepper": "black pepper",
    "sea salt": "salt", "table salt": "salt", "all-purpose flour": "flour",
    "granulated sugar": "sugar", "white sugar": "sugar", "egg": "eggs",
    "low-sodium soy sauce": "soy sauce", "extra virgin olive oil": "olive oil",
    "parmesan cheese": "parmesan", "cheddar cheese": "cheddar",
    "mozzarella cheese": "mozzarella", "plain greek yogurt": "greek yogurt",
    "apple cider vinegar": "cider vinegar", "chili flakes": "red pepper flakes",
    "crushed red pepper": "red pepper flakes", "bacon strips": "bacon",
    "green onions": "scallions", "half-and-half": "half and half",
    "half & half": "half and half", "half n half": "half and half",
    "half-and-half cream": "half and half", "half and half cream": "half and half",
    "popcorn": "plain popped popcorn", "popped popcorn": "plain popped popcorn",
    "basil leaves": "basil", "english cucumbers": "cucumbers",
    "english cucumber": "cucumbers", "jalapeno": "jalapenos",
    "tomato": "tomatoes", "potato": "potatoes", "cherry tomato": "cherry tomatoes",
    "bell pepper": "bell peppers", "red onion": "red onions", "banana": "bananas",
    "apple": "apples", "lemon": "lemons", "lime": "limes", "avocado": "avocados",
    "onion": "onions", "carrot": "carrots", "cucumber": "cucumbers",
    "baby spinach": "spinach", "slider roll": "slider rolls", "tortilla": "tortillas",
    "milk 2%": "milk", "whole milk": "milk", "salted butter": "butter",
    "lean ground beef": "ground beef", "extra lean ground beef": "ground beef",
    "extra-lean ground beef": "ground beef", "pound ground beef": "ground beef",
    "ground chuck": "ground beef", "ground hamburger meat": "ground beef",
    "hamburger meat": "ground beef",
    "boneless chicken breasts": "chicken breast", "skinless chicken breasts": "chicken breast",
    "green bean": "green beans", "yellow onions": "onions", "yellow onion": "onions",
    "strawberry": "strawberries", "blueberry": "blueberries", "sweet potato": "sweet potatoes",
    "steaks": "steak", "grape": "grapes", "orange": "oranges", "mushroom": "mushrooms",
    "boneless skinless chicken breast": "chicken breast", "boneless chicken breast": "chicken breast",
    "greek yoghurt": "greek yogurt", "yoghurt": "yogurt", "plain yoghurt": "plain yogurt",
    "macaroni and cheese": "mac and cheese", "mac & cheese": "mac and cheese",
    "orange bell pepper": "orange bell peppers", "yellow bell pepper": "yellow bell peppers",
    "red bell pepper": "red bell peppers", "green bell pepper": "green bell peppers",
    "lemon cut into wedges": "lemons", "lime cut into wedges": "limes",
    "limes cut into wedges": "limes", "limes in wedges": "limes", "cracked black pepper": "black pepper",
    "boneless skinless chicken breasts": "chicken breast", "chicken breast halves": "chicken breast",
    "minced garlic cloves": "garlic", "minced garlic clove": "garlic", "minced ginger": "ginger",
    "packed brown sugar": "brown sugar", "melted butter": "butter", "fine salt": "salt",
    "crisp cooked bacon strips": "bacon", "deveined shrimp": "shrimp",
}
# Order matters. Remove quantities, packaging and preparation, not varieties.
_QUANTITY = re.compile(r"^(?:[\d./⁄ -]+|(?:ounces?|oz|pounds?|lbs?|tbsp|tsp|teaspoons?|tablespoons?|"
                       r"cups?|pints?|quarts?|gallons?|packages?|packs?|bags?|box(?:es)?|blocks?|jars?|cans?|"
                       r"cartons?|dozen|sheets?|slices?)\b\.?\s*)+")
_PREP = re.compile(r"^(?:(?:cold|chilled|hot|warm|thinly|finely|roughly|freshly|toasted|beaten|"
                   r"firm|halved|cubed|diced|sliced|grated|torn|drained|trimmed|crushed|chopped|"
                   r"thawed|shredded|cooked|peeled|crumbled|softened|large|medium|small|fresh)\s+)+")
_STAPLES = {"milk", "yogurt", "half and half", "lettuce", "cheese", "ground beef", "chicken",
            "chicken breast", "steak", "fish", "salmon", "pork", "roast turkey", "turkey", "bread",
            "bananas", "lemons", "limes", "flour tortillas", "tortillas", "pasta", "rice", "corn",
            "coffee", "tea", "honey", "oats", "sugar", "olive oil", "butter", "garlic", "eggs",
            "grapes", "green grapes", "oranges", "broccoli", "celery", "salad", "pepper",
            "peanut butter", "jelly", "ketchup", "cereal", "beans", "chicken wings", "pork chops",
            "salt", "black pepper", "cumin", "paprika", "ground turkey", "beef", "tomatoes"}
_DRY = {"salt", "pepper", "black pepper", "cumin", "paprika", "smoked paprika", "cinnamon",
        "flour", "sugar", "brown sugar", "baking powder", "baking soda", "chili powder",
        "garlic powder", "onion powder", "italian seasoning", "rice", "oats", "cornstarch",
        "red pepper flakes", "olive oil", "vegetable oil", "cider vinegar", "white vinegar",
        "soy sauce", "vanilla extract", "sesame oil", "honey", "dried oregano", "cayenne"}
_SOURCES = {"have", "need", "skip", "list", "removed", "used", "unknown"}
_IDEAS = {
    "steak": "Slice extra steak for fajita quesadillas with peppers and cheese.",
    "beef": "Try the extra beef in rice bowls with cucumber and a splash of soy sauce.",
    "turkey": "Turn extra turkey into sandwiches with cranberry sauce and greens.",
    "chicken": "Shred the extra chicken for tacos with lime and slaw.",
    "pork": "Tuck extra pork into toasted slider rolls with pickles and mustard.",
    "shrimp": "Try the extra shrimp in a lime and avocado salad.",
    "salmon": "Flake extra salmon into rice bowls with cucumber and scallions.",
    "guacamole": "Try the extra guacamole on breakfast tacos with scrambled eggs.",
    "vegetables": "Fold extra vegetables into an omelet or a tortilla wrap.",
}

# Whole dishes stay intact. Even a confirmed main says nothing about sides.
_DISH_IDEAS = {
    "enchiladas": "Make enchilada rice bowls. Keep mild and spicy portions separate and let everyone pick their toppings.",
    "meal": "Stretch the extra portions with a fresh side, or pack them for lunch.",
}


def _dinner_kind(title, names):
    if re.search(r"\benchiladas\b", title, re.I):
        return "enchiladas"
    # A custom title can be a whole, unambiguous food ("Roast turkey").
    # Never use its words as a list of pantry items to subtract.
    return _suggestion(names or foods([title], shopping=True)) or "meal"


def _receipt(category, key, day):
    # Dated receipts use the existing private 64-hex cooking ledger. They
    # never appear among today's recipe keys or in the shopping receipts.
    return hashlib.sha256(f"{category}/{day}/{key}".encode("ascii")).hexdigest()


def _review_status(book, selected, day):
    stamp = str(day)
    history = book["made"]
    for choice in ("skipped", "finished", "extras"):
        if history.get(_receipt(choice, selected["id"], day)) == stamp:
            return choice
    key = selected["key"]
    if key:
        if history.get(key) == stamp or history.get(_receipt("cooked", key, day)) == stamp:
            return "recorded"
    elif stamp in history.values():
        # Older and custom cards have no recipe identity. Avoid a second
        # prompt when the household already logged cooking that evening.
        return "recorded"
    return None


def _recent_cooking(book, today):
    yesterday = str(today - timedelta(days=1))
    return {key: stamp for key, stamp in book["made"].items() if stamp in (str(today), yesterday)}


def _encode_dish(book):
    """Older versions reject the entire pantry on an unfamiliar ingredient.

    Store whole-dish suggestions as a dated cooking receipt. Older readers
    see no leftover ingredient and can still use all their normal food data.
    """
    if len(book["made"]) > 128:
        raise ValueError
    if not book["leftovers"] or book["leftovers"][0] not in _DISH_IDEAS:
        return book
    kind, stamp = book["leftovers"]
    if len(book["made"]) >= 128:
        raise ValueError
    marker = _receipt("dish", kind, stamp)
    return book | {"leftovers": None, "made": book["made"] | {marker: stamp}}


def _decode_dish(book):
    for key, stamp in list(book["made"].items()):
        if len(key) == 64:
            for kind in _DISH_IDEAS:
                if key == _receipt("dish", kind, stamp):
                    del book["made"][key]
                    if book["leftovers"] is None:
                        book["leftovers"] = [kind, stamp]
                    break


def _plain(line):
    s = unicodedata.normalize("NFKD", line.casefold()).replace("\u0303", "")
    s = re.sub(r"\([^)]*\)", " ", s.split(",")[0].removeprefix("optional:"))
    s = " ".join(s.split())
    s = re.sub(r"(?:1[/⁄]2|half)\s*(?:&|and)\s*(?:1[/⁄]2|half)\b", "half and half", s)
    s = re.sub(r"\b(?:1|2)%\s*milk\b", "milk", s)
    s = re.sub(r"\b\d{2}%\s*(?=lean ground beef\b)", "", s)
    s, had_quantity = _QUANTITY.subn("", s)
    if had_quantity:
        s = s.removeprefix("of ")
    s = _PREP.sub("", s)
    return _ALIASES.get(s, s)


def _names(line):
    if "optional" in line.casefold():
        return ()
    term = _plain(line)
    if term in {"", "water"}:
        return ()
    if term == "each ground cumin and paprika":
        return "cumin", "paprika"
    if term in {"blueberries and raspberries", "peas and carrots"}:
        return tuple(term.split(" and "))
    return (term,)


# Only names from the packaged cookbook and a short list of additional staples
# can ever pass from a recipe or Alexa into the pantry.
_FREQUENCY = Counter(k for meal in (*_MAINS, *DESSERTS) for line in meal.ingredients for k in _names(line))
_FOODS = frozenset(_FREQUENCY) | _STAPLES | set(_ALIASES.values())
_OLD_ICE_CREAM = "quart vanilla ice cream"
_STORED_FOODS = _FOODS | {_OLD_ICE_CREAM}


def foods(lines, *, shopping=False):
    keys = set()
    for line in lines:
        if not isinstance(line, str) or not 0 < len(line) <= 256:
            continue
        # Do not interpret unrelated text after a comma as a grocery.
        if shopping and "," in line and not line.lstrip()[:1].isdigit():
            continue
        keys.update(k for k in _names(line) if k in _FOODS)
    return keys


def _status(row, day):
    if not row:
        return "unknown"
    source, stamp = row
    age = (day - date.fromisoformat(stamp)).days
    if age < 0:
        return "unknown"
    return source


def _have(items, day):
    # Recheck intervals for planning, never expiration dates or safety advice.
    return {k for k, row in items.items() if _status(row, day) in {"have", "skip"}
            and (day - date.fromisoformat(row[1])).days < (28 if k in _DRY else 3)}


def _listed(book):
    # Alexa and Flight Wall are independent. Clearing one must not silently
    # clear a replenishment request on the other.
    return set(book["listed"]) | set(book["local"])


def _new_confirmations(book, names, today):
    """Compare before editing. An unpack and its matching receipt count once,
    even if the first write just completed a batch."""
    already = {name for name, row in book["items"].items() if row == ["have", str(today)]}
    return set(names) - (already - _listed(book))


def _pending(book, available):
    # A recipe skip can guide a meal, but only confirmed food advances a refresh.
    return [name for name in book["pending"]
            if name in available and book["items"][name][0] == "have"]


def _suggestion(names):
    for kind in _IDEAS:
        if any(kind in name.split() and not name.endswith(("broth", "sauce")) for name in names):
            return kind
    return "vegetables" if names.intersection({"carrots", "broccoli", "spinach", "bell peppers"}) else None


def _empty():
    return {"schema": 1, "items": {}, "listed": [], "local": [], "verified": {}, "revision": 0,
            "made": {}, "leftovers": None, "receipts": [], "batch": 0, "pending": []}


class Pantry:
    def __init__(self, data_dir):
        self.path = Path(data_dir) / "family-pantry.json"

    def _load(self):
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return _empty()
        if (not stat.S_ISREG(info.st_mode) or not _private(info) or info.st_nlink != 1
                or info.st_size > 100_000):
            raise ValueError
        try:
            book = json.loads(self.path.read_bytes())
            if isinstance(book, dict):
                book.setdefault("local", [])
                book.setdefault("receipts", [])
                # Upgrades start counting at the next new confirmation. Never
                # backfill from older estimates, or save on a read.
                if "batch" not in book and "pending" not in book:
                    book.update(batch=0, pending=[])
            if (not isinstance(book, dict) or book.keys() != _empty().keys() or book["schema"] != 1
                    or type(book["revision"]) is not int or book["revision"] < 0
                    or type(book["batch"]) is not int or book["batch"] < 0
                    or not isinstance(book["pending"], list) or len(book["pending"]) >= 10
                    or len(set(book["pending"])) != len(book["pending"])
                    or not set(book["pending"]) <= _FOODS
                    or any(not isinstance(book[k], list) or not set(book[k]) <= _STORED_FOODS
                           for k in ("listed", "local"))
                    or not isinstance(book["receipts"], list) or len(book["receipts"]) > _MAX_RECEIPTS
                    or any(not re.fullmatch("[a-f0-9]{32}", key) for key in book["receipts"])
                    or not isinstance(book["items"], dict) or not isinstance(book["verified"], dict)
                    or not isinstance(book["made"], dict) or len(book["made"]) > 128):
                raise ValueError
            for name, (source, stamp) in book["items"].items():
                if name not in _STORED_FOODS or source not in _SOURCES or str(date.fromisoformat(stamp)) != stamp:
                    raise ValueError
            for name, stamp in book["verified"].items():
                if name not in _STORED_FOODS or str(date.fromisoformat(stamp)) != stamp:
                    raise ValueError
            for key, stamp in book["made"].items():
                if not re.fullmatch(r"[a-f0-9]{24,64}", key) or str(date.fromisoformat(stamp)) != stamp:
                    raise ValueError
            if book["leftovers"] is not None:
                kind, stamp = book["leftovers"]
                if kind not in _IDEAS or str(date.fromisoformat(stamp)) != stamp:
                    raise ValueError
            _decode_dish(book)
            # Older builds counted "quart" as part of the ingredient. Migrate
            # only validated data, and leave browsing strictly read-only.
            new = "vanilla ice cream"
            for field in ("listed", "local"):
                if _OLD_ICE_CREAM in book[field]:
                    book[field] = sorted((set(book[field]) - {_OLD_ICE_CREAM}) | {new})
            old = book["items"].pop(_OLD_ICE_CREAM, None)
            if old and (new not in book["items"] or old[1] > book["items"][new][1]):
                book["items"][new] = old
            stamp = book["verified"].pop(_OLD_ICE_CREAM, None)
            if stamp:
                book["verified"][new] = max(stamp, book["verified"].get(new, ""))
            return book
        except (TypeError, KeyError, RecursionError) as exc:
            raise ValueError from exc

    def _save(self, book, today=None, confirmed=()):
        if today is not None:
            available = _have(book["items"], today) - _listed(book)
            queue = _pending(book, available)
            queue.extend(sorted((set(confirmed) & available) - set(queue)))
            completed = len(queue) // 10
            book["batch"] += completed
            book["pending"] = queue[10 * completed:]
        book["revision"] += 1
        private_json(self.path, _encode_dish(book))

    def refresh_batch(self, today):
        """One consistent, read-only menu snapshot, including active progress."""
        with _LOCK:
            book = self._load()
            available = _have(book["items"], today) - _listed(book)
            return book["batch"], tuple(sorted(available)), len(_pending(book, available))

    def on_hand(self, today):
        with _LOCK:
            book = self._load()
            return tuple(sorted(_have(book["items"], today) - _listed(book)))

    def line_estimates(self, lines, today):
        available = set(self.on_hand(today))
        return [bool(terms) and terms <= available for terms in (foods([s]) for s in lines)]

    def observe(self, lines, today, *, local=False, purchases=()):
        """Observe a complete list and its confirmed checkoffs in one write.

        The caller validates the source and freshness of matching snapshots.
        A missing item alone is never a purchase. Replaying a receipt cannot
        refresh a stale estimate or undo a later use or manual correction.
        """
        if lines is None:
            return
        source = "local" if local else "listed"
        names = foods(lines, shopping=True)
        with _LOCK:
            book = self._load()
            seen = set(book["receipts"])
            bought = set()
            for row in purchases:
                if not isinstance(row, dict):
                    continue
                key = row.get("id")
                if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key) or key in seen:
                    continue
                recognized = foods([row.get("name")], shopping=True)
                if recognized:
                    seen.add(key)
                    book["receipts"].append(key)
                    bought.update(recognized)
            if not bought and names == set(book[source]):
                return
            book["receipts"] = book["receipts"][-_MAX_RECEIPTS:]
            confirmed = _new_confirmations(book, bought, today)
            previous = _listed(book)
            book[source] = sorted(names)
            listed = _listed(book)
            for name in previous - listed:
                row = book["items"].get(name)
                if row and row[0] == "list":
                    book["items"][name] = ["removed", str(today)]
            for name in listed - previous:
                book["items"][name] = ["list", str(today)]
            # An unchecked duplicate (including on the other list) wins.
            # Don't count an estimated purchase as a manual weekly check.
            for name in bought - listed:
                book["items"][name] = ["have", str(today)]
            self._save(book, today, confirmed)

    def shopping(self, lines, result, today, selected=(), *, reviewed=False):
        """A deliberate bulk submit confirms skips. Browsing and cancelling do nothing."""
        statuses = result["items"]
        need = foods(lines[i] for i in selected if statuses[i] in {"pending", "added", "existing", "unconfirmed"})
        skip = foods(line for i, line in enumerate(lines) if not statuses[i]) if reviewed else set()
        with _LOCK:
            book = self._load()
            items = book["items"]
            before = items.copy()
            available = _have(before, today)
            for name in skip - need - _listed(book):
                if result.get("gathered"):
                    items[name] = ["have", str(today)]
                elif items.get(name, [None])[0] not in ("need", "list", "unknown") and name not in available:
                    items[name] = ["skip", str(today)]
            for name in need:
                items[name] = ["list", str(today)]
            if items != before:
                self._save(book, today)

    def unpack(self, names, today):
        """A reviewed grocery delivery is independent of the weekly quiz."""
        if not 1 <= len(names) <= 10 or not set(names) <= _FOODS:
            raise ValueError
        with _LOCK:
            book = self._load()
            value = ["have", str(today)]
            if any(book["items"].get(name) != value for name in names):
                confirmed = _new_confirmations(book, names, today)
                for name in names:
                    book["items"][name] = value
                self._save(book, today, confirmed)

    def verify(self, checks, revision, today, *, skipped=()):
        if (not isinstance(checks, list) or len(checks) > 10
                or not isinstance(skipped, (list, tuple)) or len(skipped) > 10
                or not (checks or skipped)
                or any(not isinstance(name, str) or name not in _FOODS for name in skipped)
                or any(not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str) or pair[0] not in _FOODS
                       or type(pair[1]) is not bool for pair in checks)
                or len(set(skipped) | {pair[0] for pair in checks}) != len(skipped) + len(checks)):
            raise ValueError
        with _LOCK:
            book = self._load()
            if type(revision) is not int or book["revision"] != revision:
                raise ValueError("Pantry changed")
            confirmed = _new_confirmations(book, (name for name, present in checks if present), today)
            for name, present in checks:
                book["items"][name] = ["have" if present else "need", str(today)]
                book["verified"][name] = str(today)
            for name in skipped:
                book["items"][name] = ["unknown", str(today)]
                book["verified"].pop(name, None)
            self._save(book, today, confirmed)

    def needs_review(self, selected, today):
        with _LOCK:
            return _review_status(self._load(), selected, today - timedelta(days=1)) is None

    def review_dinner(self, selected, today, made, leftovers):
        """Answer once per actual selection. Never replay shopping, mail or dinner actions."""
        if type(made) is not bool or type(leftovers) is not bool or (leftovers and not made):
            raise ValueError
        day = today - timedelta(days=1)
        stamp = str(day)
        answer = "extras" if leftovers else "finished" if made else "skipped"
        with _LOCK:
            book = self._load()
            previous = _review_status(book, selected, day)
            if previous:
                return previous == answer  # A lost response can be retried safely.
            history = book["made"] = _recent_cooking(book, today)
            if len(history) >= 128:
                raise ValueError
            history[_receipt(answer, selected["id"], day)] = stamp
            if made:
                key = selected["key"]
                if key and history.get(key) != str(today):
                    history[key] = stamp
                names = set(selected["foods"])
                if not names <= _FOODS:
                    raise ValueError
                for name in names - _DRY - _listed(book):
                    # A purchase, check or skip since the meal takes precedence.
                    if book["items"].get(name, [None, ""])[1] <= stamp:
                        book["items"][name] = ["used", stamp]
                # A late answer must never supersede today's cooking decision.
                if leftovers and str(today) not in history.values():
                    book["leftovers"] = [_dinner_kind(selected["title"], names), stamp]
            self._save(book, today if made else None)
            return True

    def made(self, key, lines, today, leftovers, *, title=""):
        if type(leftovers) is not bool or not re.fullmatch("[a-f0-9]{24,64}", key):
            raise ValueError
        names = foods(lines)
        with _LOCK:
            book = self._load()
            if book["made"].get(key) == str(today):
                return
            book["made"] = _recent_cooking(book, today)
            # The same recipe may legitimately be cooked on consecutive days.
            if key in book["made"]:
                day = today - timedelta(days=1)
                book["made"][_receipt("cooked", key, day)] = book["made"].pop(key)
            if len(book["made"]) >= 128:
                raise ValueError
            book["made"][key] = str(today)
            for name in names - _DRY - _listed(book):
                book["items"][name] = ["used", str(today)]
            kind = _dinner_kind(title, names) if title else _suggestion(names)
            book["leftovers"] = [kind, str(today)] if leftovers and kind else None
            self._save(book, today)

    def clear_idea(self, revision):
        with _LOCK:
            book = self._load()
            if type(revision) is not int or revision != book["revision"]:
                raise ValueError
            book["leftovers"] = None
            self._save(book)

    def leftover_kind(self, today, target):
        """An explicitly saved leftover can guide the next meal through the following day."""
        with _LOCK:
            reminder = self._load()["leftovers"]
        if reminder:
            kind, stamp = reminder
            made = date.fromisoformat(stamp)
            if made <= today <= target <= made + timedelta(days=1):
                return kind
        return None

    def summary(self, today, choices, *, menu_day=None):
        """Prioritize unresolved shopping and cooking changes, then useful staples."""
        with _LOCK:
            book = self._load()
        items = book["items"]
        listed = _listed(book)
        available = _have(items, today) - listed
        # Weekly checks always belong to this week, even when browsing next
        # week's dinner. Recheck perishable estimates for the actual meal date.
        for_meal = available & _have(items, menu_day) if menu_day else available
        start = today - timedelta(days=today.weekday())
        seen = {name for name, stamp in book["verified"].items() if start <= date.fromisoformat(stamp) <= today}
        demand = Counter()
        matches = []
        for key, meal in choices:
            if meal.get("dessert"):
                continue
            lines = [s for s in meal["ingredients"] if _names(s)]
            names = foods(lines)
            demand.update(names)
            matched = names & for_meal
            unmapped = sum(not foods([line]) for line in lines)
            total = len(names) + unmapped
            if len(matched) >= 2 and len(matched) * 3 >= total:
                matches.append({"key": key, "hits": len(matched), "total": total,
                                "check": sorted(names - for_meal), "unknown": unmapped})
        matches.sort(key=lambda m: (-m["hits"]/m["total"], -m["hits"]))
        # A weekly rollover must not shorten the two local-calendar-day delay.
        skipped = {name: stamp for name, (source, stamp) in items.items() if source == "unknown"}
        deferred = {name for name, stamp in skipped.items() if (today - date.fromisoformat(stamp)).days < 2}
        due = sorted(_FOODS - seen - deferred, key=lambda k: (
            k in skipped, skipped.get(k, ""),
            0 if items.get(k, [None])[0] in {"removed", "used"} else 1,
            k in available, -demand[k], -_FREQUENCY[k], k))
        reminder = book["leftovers"]
        idea = None
        if reminder and 0 <= (today - date.fromisoformat(reminder[1])).days <= 1:
            idea = _IDEAS.get(reminder[0]) or _DISH_IDEAS[reminder[0]]
        estimates = {name: _status(row, today) for name, row in items.items()}
        for name, state in estimates.items():
            if name in listed:
                estimates[name] = "list"
            elif state in {"have", "skip"} and name not in available:
                estimates[name] = "recheck"
        return {"revision": book["revision"], "week": str(start), "checked": len(seen),
                "due": due, "items": estimates,
                "matches": matches[:3], "idea": idea,
                "made": [key for key, stamp in book["made"].items() if len(key) == 24 and stamp == str(today)]}
