"""Private shared recipe snapshots for Companion favorites and a rolling week."""
from copy import deepcopy
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import threading

from .config import private_json
from .dinner_options import MAX_THUMB_URI, _plain, _thumbnail


MAX_FAVORITES = 32
_DAYS = 7
_BUCKETS = ("week", "sweets", "desserts")
_MAX_RECIPES = MAX_FAVORITES + _DAYS * len(_BUCKETS)
_MAX_REQUESTS = 256
# Each recipe also has at most 6,680 text characters, escaped JSON and field names.
_MAX_BYTES = _MAX_RECIPES * (MAX_THUMB_URI + 90_000) + 256 * _MAX_REQUESTS
_KEY = re.compile(r"[0-9a-f]{24}")
_SUMMARY = ("number", "title", "sides", "servings", "minutes")
_FIELDS = {*_SUMMARY, "ingredients", "steps"}
_LOCK = threading.Lock()


def _content(recipe):
    """Use the dinner generator's bounds for both cookbook and generated meals."""
    if isinstance(recipe, dict) and recipe.get("number") in (3, 5, 6) and "generation" in recipe:
        _key(recipe["generation"])
        recipe = {k: v for k, v in recipe.items() if k != "generation"}
    if not isinstance(recipe, dict) or set(recipe) - {"image_data", "dessert"} != _FIELDS:
        raise ValueError("Invalid recipe fields")
    for field, low, high in (("number", 1, 6), ("servings", 1, 20), ("minutes", 20, 60)):
        if type(recipe[field]) is not int or not low <= recipe[field] <= high:
            raise ValueError("Invalid recipe number, time or portions")
    result = {"title": _plain(recipe["title"], 80), "sides": _plain(recipe["sides"], 120, empty=True),
              "servings": recipe["servings"], "minutes": recipe["minutes"]}
    if "dessert" in recipe:
        if recipe["dessert"] is not True or recipe["number"] not in (4, 5):
            raise ValueError("Invalid dessert option")
        result["dessert"] = True
    for field, count, width in (("ingredients", 20, 180), ("steps", 12, 240)):
        lines = recipe[field]
        if not isinstance(lines, list) or not 1 <= len(lines) <= count:
            raise ValueError("Invalid recipe length")
        result[field] = [_plain(line, width) for line in lines]
    return result


def recipe_key(recipe):
    """Identity follows the recipe across changes of menu position and artwork."""
    canonical = json.dumps(_content(recipe), sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()[:24]


def _snapshot(recipe):
    content = _content(recipe)
    try:
        image = _thumbnail(recipe.get("image_data"))
    except (OSError, SyntaxError, EOFError) as error:
        raise ValueError("Invalid recipe image") from error
    # Extra slots are display positions. Keep snapshots readable by prior releases.
    number = recipe["number"]
    if number in (5, 6):
        number = 4 if content.get("dessert") else 1
    return {**content, "number": number, "image_data": image}


def _key(value):
    if not isinstance(value, str) or not _KEY.fullmatch(value):
        raise ValueError("Invalid saved recipe key")
    return value


def _check_day(day, today):
    if type(today) is not date or type(day) is not date or not 0 <= (day - today).days < _DAYS:
        raise ValueError("Choose today or one of the next six days")


def _unique(pairs):
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise ValueError("Duplicate planner field")
    return obj


def _validate(document):
    if not isinstance(document, dict) or type(document.get("schema")) is not int:
        raise ValueError("Invalid family planner")
    if document["schema"] == 1 and set(document) == {"schema", "favorites", "week", "recipes"}:
        # Preserve earlier menus, including main dishes in slot four.
        document.update(schema=2, sweets={}, desserts={}, requests={})
    if document["schema"] != 2 or set(document) != {"schema", "favorites", "recipes", "requests", *_BUCKETS}:
        raise ValueError("Invalid family planner")
    favorites, recipes, requests = document["favorites"], document["recipes"], document["requests"]
    if (not isinstance(favorites, list) or len(favorites) > MAX_FAVORITES
            or not isinstance(requests, dict) or len(requests) > _MAX_REQUESTS
            or not isinstance(recipes, dict) or len(recipes) > _MAX_RECIPES):
        raise ValueError("Invalid planner size")
    referenced = {_key(key) for key in favorites}
    if len(referenced) != len(favorites):
        raise ValueError("Duplicate favorite")
    for bucket in _BUCKETS:
        entries = document[bucket]
        if not isinstance(entries, dict) or len(entries) > _DAYS:
            raise ValueError("Invalid planner week")
        for day, key in entries.items():
            if date.fromisoformat(day).isoformat() != day:
                raise ValueError("Invalid planned date")
            recipe = recipes.get(_key(key))
            if not isinstance(recipe, dict) or (recipe.get("dessert") is True) != (bucket != "week"):
                raise ValueError("Invalid planner course")
            referenced.add(key)
    for token, receipt in requests.items():
        if (not re.fullmatch(r"[0-9a-f]{64}", token) or not isinstance(receipt, dict)
                or set(receipt) != {"date", "key"} or not isinstance(receipt["date"], str)
                or date.fromisoformat(receipt["date"]).isoformat() != receipt["date"]):
            raise ValueError("Invalid dessert receipt")
        _key(receipt["key"])
    if referenced != set(recipes):
        raise ValueError("Invalid planner references")
    for key, recipe in recipes.items():
        saved = _snapshot(recipe)
        if recipe_key(saved) != key:
            raise ValueError("Saved recipe changed")
        recipes[key] = saved
    return document


def _prune(document):
    used = set(document["favorites"])
    for bucket in _BUCKETS:
        used.update(document[bucket].values())
    document["recipes"] = {key: recipe for key, recipe in document["recipes"].items() if key in used}


def _summary(key, row):
    return {"key": key, **{field: row[field] for field in (*_SUMMARY, "dessert") if field in row}}


def _remember(document, key, row):
    previous = document["recipes"].get(key)
    if previous and row["image_data"] is None:
        row["image_data"] = previous["image_data"]
    document["recipes"][key] = row


def _identity(info):
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > _MAX_BYTES
            or os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077)):
        raise ValueError("Invalid private planner file")
    # Windows lstat and fstat can disagree on whether ctime means creation or change.
    changed = info.st_ctime_ns if os.name == "posix" else None
    return info.st_dev, info.st_ino, info.st_mtime_ns, changed, info.st_size


class FamilyPlanner:
    """Keep one copy of each saved recipe and share it across paired browsers."""

    def __init__(self, data_dir):
        self.path = Path(data_dir) / "family-planner.json"
        self._cache = None

    def _load(self, today):
        _check_day(today, today)
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            self._cache = None
            return {"schema": 2, "favorites": [], "week": {}, "sweets": {}, "desserts": {},
                    "recipes": {}, "requests": {}}
        # A phone refresh should not decompress the entire cookbook again.
        identity = _identity(info)
        if self._cache is None or self._cache[0] != identity:
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            with os.fdopen(os.open(self.path, flags), "rb") as stream:
                if _identity(os.fstat(stream.fileno())) != identity:
                    raise ValueError("Planner changed while reading")
                raw = stream.read(_MAX_BYTES + 1)
                if len(raw) != info.st_size or _identity(os.fstat(stream.fileno())) != identity:
                    raise ValueError("Planner changed while reading")
            try:
                document = _validate(json.loads(raw.decode("utf-8"), object_pairs_hook=_unique))
            except RecursionError as error:
                raise ValueError("Invalid family planner") from error
            self._cache = identity, document
        # Copy the index for updates. Cached recipes stay immutable, and only
        # a get() call needs a writable copy of one recipe's steps and ingredients.
        document = self._cache[1].copy()
        document["favorites"] = document["favorites"].copy()
        for bucket in _BUCKETS:
            document[bucket] = {day: key for day, key in document[bucket].items()
                                if 0 <= (date.fromisoformat(day) - today).days < _DAYS}
        document["requests"] = {token: receipt for token, receipt in document["requests"].items()
                                if 0 <= (date.fromisoformat(receipt["date"]) - today).days < _DAYS}
        _prune(document)
        return document

    def _store(self, document):
        _prune(document)
        private_json(self.path, document)
        self._cache = None

    def summary(self, today):
        with _LOCK:
            document = self._load(today)
        recipes = document["recipes"]
        result = {"favorites": [_summary(key, recipes[key]) for key in document["favorites"]]}
        for bucket in _BUCKETS:
            result[bucket] = {day: _summary(key, recipes[key]) for day, key in sorted(document[bucket].items())}
        return result

    def get(self, key, today):
        with _LOCK:
            return deepcopy(self._load(today)["recipes"].get(_key(key)))

    def daily_favorite(self, today, target, titles):
        """Use the same rotation as the Companion, from one consistent planner read."""
        _check_day(target, today)
        with _LOCK:
            document = self._load(today)
            keys = document["favorites"]
            if not keys:
                return None
            start = target.toordinal() % len(keys)
            recipes = document["recipes"]
            pick = next((key for key in keys[start:] + keys[:start]
                         if recipes[key]["title"].casefold() not in titles), keys[start])
            return deepcopy(recipes[pick]) | {"number": 5}

    def save(self, recipe, today, *, favorite=None, day=None):
        if ((favorite is not None and type(favorite) is not bool)
                or (favorite is None and day is None)):
            raise ValueError("Choose a favorite status or a dinner date")
        if day is not None:
            _check_day(day, today)
        row = _snapshot(recipe)
        key = recipe_key(row)
        with _LOCK:
            document = self._load(today)
            favorites = document["favorites"]
            if favorite is True and key not in favorites:
                if len(favorites) >= MAX_FAVORITES:
                    raise ValueError("Remove a favorite before adding another")
                favorites.insert(0, key)
            if favorite is False and key in favorites:
                favorites.remove(key)
            if day is not None:
                document["sweets" if row.get("dessert") else "week"][day.isoformat()] = key
            _remember(document, key, row)
            self._store(document)
            return _summary(key, row)

    def select_dessert(self, recipe, today, day, request_id):
        """Persist the chosen dessert independently of both draft plans and the main dish."""
        _check_day(day, today)
        if not isinstance(request_id, str) or not re.fullmatch(r"[!-~]{1,512}", request_id):
            raise ValueError("Invalid dessert request")
        row = _snapshot(recipe)
        if not row.get("dessert"):
            raise ValueError("Choose a dessert")
        token = hashlib.sha256(request_id.encode("ascii")).hexdigest()
        key, target = recipe_key(row), day.isoformat()
        receipt = {"date": target, "key": key}
        with _LOCK:
            document = self._load(today)
            requests = document["requests"]
            if token in requests:
                if requests[token] != receipt:
                    raise ValueError("This dessert request already refers to a different selection")
                return False
            if len(requests) >= _MAX_REQUESTS:
                raise ValueError("Too many dessert requests in this week")
            requests[token] = receipt
            created = document["desserts"].get(target) != key
            document["desserts"][target] = key
            _remember(document, key, row)
            self._store(document)
            return created

    def clear(self, day, today, expected_key):
        """A stale browser cannot clear a different dinner chosen by the family."""
        _check_day(day, today)
        _key(expected_key)
        with _LOCK:
            document = self._load(today)
            row = document["recipes"].get(expected_key)
            if row is None and (day.isoformat() in document["week"] or day.isoformat() in document["sweets"]):
                raise ValueError("This meal changed. Refresh the planner.")
            plans = document["sweets" if row and row.get("dessert") else "week"]
            current = plans.get(day.isoformat())
            if current is None:
                return False
            if current != expected_key:
                raise ValueError("This meal changed. Refresh the planner.")
            del plans[day.isoformat()]
            self._store(document)
            return True
