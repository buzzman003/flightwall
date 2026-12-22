"""Small family-only surface. Separate from Setup, MCP, Alexa and phone location."""
from collections import deque
from datetime import date, datetime, timedelta, timezone
from http.cookies import SimpleCookie
import hashlib
import hmac
import json
import re
import secrets
import subprocess
import threading
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from . import camera_rotation, family_media, family_notes
from .buzz_board import buzz_summary
from .companion_usage import CompanionUsage
from .companion_voice import PhoneAI, MAX_PCM, PCM_RATE
from .config import private_json
from .desktop_wake import DesktopWake
from .family_cookbook import PHOTOS
from .family_pantry import Pantry
from .family_planner import FamilyPlanner, recipe_key
from .onboarding import BROWSER_ICONS, SetupError
from .personal import dinner_daily_window, dinner_meal_date
from .quick_share import QuickShare

TTL = 365 * 86400
LEGACY_TTL = 90 * 86400
COOKIE = "FlightWallFamily"
ASSETS = {"": ("family.html", "text/html"), "family.css": ("family.css", "text/css"),
          "inspiration-nudge.js": ("inspiration-nudge.js", "text/javascript"),
          "photo-upload.js": ("photo-upload.js", "text/javascript"),
          "share-tv.js": ("share-tv.js", "text/javascript"),
          "call-audio.js": ("call-audio.js", "text/javascript"),
          "family-notes.js": ("family-notes.js", "text/javascript"),
          "family.js": ("family.js", "text/javascript"), "recorder.js": ("recorder.js", "text/javascript")}
ASSETS.update({path: (path, "image/png") for path in PHOTOS.values()})
ASSETS.update({name: (name, "image/png") for name in BROWSER_ICONS})
PEOPLE = ("chris", "lisa")
BROWSER_OWNERS = {person + suffix: person for person in PEOPLE for suffix in ("", "-tablet", "-desktop")}
RESULTS = {"queued", "accepted", "unconfirmed", "expired", "unavailable"}


def _hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _line(value, limit=160):
    if not isinstance(value, str) or not value.strip() or not value.isprintable() or len(value) > limit:
        raise ValueError
    return value.strip()


def _minutes(value, maximum):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError
    return value


def _week_day(value, today):
    day = date.fromisoformat(value)
    if str(day) != value or not 0 <= (day - today).days < 7:
        raise ValueError
    return day


def _photo(row):
    path = PHOTOS.get(row["title"])
    return "/companion/" + path if path else None


def _menu_rows(menu):
    """Return each recipe with its own version, even if the first four don't change."""
    if menu.get("status") != "ready":
        return
    for row in menu["options"][:4]:
        yield row, row.get("generation", menu["generation"])
    for row in menu.get("extras", []):
        if row["number"] in (5, 6):
            yield row, row["generation"]


def _tile(choice, images):
    item = {k: choice[k] for k in ("number", "title", "minutes", "sides", "servings")}
    item.update(key=recipe_key(choice), cover=_photo(choice))
    if "generation" in choice:
        item["generation"] = choice["generation"]
    if choice.get("dessert") is True:
        item["dessert"] = True
    if images:
        item["image"] = choice.get("image_data")
    return item


def _featured_picks(menu, images):
    picks = {"favoritePick": None, "leftoverPick": None}
    for row, generation in _menu_rows(menu):
        if row["number"] in (5, 6):
            name = "favoritePick" if row["number"] == 5 else "leftoverPick"
            picks[name] = _tile(row, images) | {"generation": generation}
    return picks


class Companion:
    def __init__(self, parent):
        self.parent = parent
        self.callbacks = parent.callbacks
        self.path = parent.data_dir / "family-devices.json"
        self.planner = FamilyPlanner(parent.data_dir)
        self.pantry = Pantry(parent.data_dir)
        self.usage = CompanionUsage(parent.data_dir)
        self.desktop_wake = DesktopWake(parent.data_dir)
        self.codes = {}
        self.failures = deque(maxlen=12)
        self.recent = {}
        self.photo_lock = threading.Lock()
        self.lock = threading.RLock()
        self.share = QuickShare(parent.data_dir, self._sharing_allowed)
        self._tv_request = None
        self.ai = PhoneAI(parent.data_dir, self.callbacks.get("companion_key"))

    def take_tv_request(self):
        """Only the last paired tap can navigate the awake board."""
        if self._tv_request is None:
            return None
        with self.lock:
            pending, self._tv_request = self._tv_request, None
            try:
                if pending and time.monotonic() < pending[0] and self._sharing_allowed(pending[1]):
                    return pending[2]
            except (OSError, ValueError, TypeError, KeyError):
                pass
            return None

    def _sharing_allowed(self, owner):
        config = self.parent.config_getter()
        if (config.get("demo") is not False or config.get("guest_mode") is not False
                or config.get("public_url", "").rstrip("/") != owner[0]):
            return False
        if owner[1] == "tray":
            return self.share.tray_matches(owner[2])
        return hmac.compare_digest(self._devices().get(owner[1], {}).get("digest", ""), owner[2])

    def _devices(self):
        if not self.path.exists():
            return {}
        if self.path.is_symlink() or self.path.stat().st_size > 4096:
            raise ValueError
        state = json.loads(self.path.read_text(encoding="utf-8"))
        return {slot: item for slot, item in state.items()
                if slot in BROWSER_OWNERS and 0 < item["expires"] - time.time() <= TTL}

    def admin(self, data):
        # Called only inside the existing authenticated, CSRF-checked setup POST.
        person, device = data.get("person"), data.get("device", "phone")
        if set(data) - {"person", "action", "device"} or person not in PEOPLE or device not in ("phone", "tablet", "desktop"):
            raise SetupError("Choose a family member and a phone, tablet or desktop.")
        # Keep the original phone keys so already-paired browsers survive the update.
        slot = person if device == "phone" else f"{person}-{device}"
        with self.lock:
            if data.get("action") == "revoke":
                self.codes.pop(slot, None)
                devices = self._devices()
                devices.pop(slot, None)
                private_json(self.path, devices)
                return {"revoked": True}
            if data.get("action") != "invite":
                raise SetupError("Use pair or disconnect.")
            cfg = self.parent.config_getter()
            root = cfg.get("public_url", "").rstrip("/")
            if cfg.get("demo") is not False or cfg.get("guest_mode") or not root.startswith("https://"):
                raise SetupError("Use the live board with HTTPS and Guest mode off.")
            code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(12))
            self.codes[slot] = (_hash(code), time.monotonic() + 600)
            self.failures.clear()
            return {"code": code, "url": root + "/companion", "expires_in": 600}

    def _pair(self, body, *, expected_slot=None):
        if set(body) != {"code"} or not isinstance(body["code"], str):
            raise ValueError
        candidate = _hash(body["code"].replace(" ", "").replace("-", "").upper())
        with self.lock:
            now = time.monotonic()
            if len(self.failures) >= self.failures.maxlen and now - self.failures[0] < 600:
                return None
            for slot, (target, end) in self.codes.items():
                if (now < end and expected_slot in (None, slot)
                        and hmac.compare_digest(candidate, target)):
                    token = secrets.token_urlsafe(32)
                    devices = self._devices()
                    devices[slot] = {"digest": _hash(token), "expires": int(time.time()) + TTL, "term": TTL}
                    private_json(self.path, devices)
                    del self.codes[slot]
                    return token
            self.failures.append(now)
        return None

    def _browser_slot(self, handler):
        cookie = SimpleCookie(handler.headers.get("Cookie", "")).get(COOKIE)
        if not cookie or not re.fullmatch(r"[A-Za-z0-9_-]{43}", cookie.value):
            return None
        digest = _hash(cookie.value)
        return next((slot for slot, item in self._devices().items()
                     if hmac.compare_digest(digest, item["digest"])), None)

    def _session(self, handler, slot):
        """Upgrade a still-valid old browser once. Never renew on routine use."""
        with self.lock:
            if self._browser_slot(handler) != slot:
                raise SetupError("This device has been disconnected.")
            devices = self._devices()
            saved = devices[slot]
            stamp = int(time.time())
            if "term" not in saved and 0 < saved["expires"] - stamp <= LEGACY_TTL:
                saved.update(expires=saved["expires"] + TTL - LEGACY_TTL, term=TTL)
                private_json(self.path, devices)
            remaining = saved["expires"] - stamp
            if not 0 < remaining <= TTL or saved.get("term") != TTL:
                raise ValueError
            return {"device": slot.partition("-")[2] or "phone",
                    "expires": saved["expires"], "remaining": remaining}

    def _library(self, today):
        library = self.planner.summary(today)
        for row in [*library["favorites"], *library["week"].values(), *library["sweets"].values(),
                    *library["desserts"].values()]:
            row["cover"] = _photo(row)
        return library

    def _resolve_recipe(self, body, now):
        day = _week_day(body["date"], now.date())
        menu = self.callbacks["companion_dinner_options"](now, day, preview=True)
        if menu["status"] != "ready" or menu["date"] != body["date"]:
            raise SetupError("Open a current recipe with dinner ideas enabled.")
        if set(body) == {"saved", "date"}:
            recipe = self.planner.get(body["saved"], now.date())
            if not recipe:
                raise SetupError("That recipe is no longer saved. Refresh your planner.")
        else:
            if (set(body) != {"option", "date", "generation"} or type(body["option"]) is not int
                    or not 1 <= body["option"] <= 6 or not isinstance(body["generation"], str)
                    or not re.fullmatch("[a-f0-9]{24}", body["generation"])):
                raise ValueError
            recipe = next((row for row, generation in _menu_rows(menu)
                           if row["number"] == body["option"] and generation == body["generation"]), None)
            if not recipe:
                raise SetupError("The menu changed. Refresh before choosing a recipe.")
            if body["option"] <= 4:
                return recipe, body
        # A favorite can repeat a daily pick. Share the ingredient checklist
        # with that pick and with the same recipe opened through the planner.
        key = recipe_key(recipe)
        match, generation = next(((row, token) for row, token in _menu_rows(menu)
                                  if recipe_key(row) == key), (recipe, key))
        return recipe, {"date": body["date"], "option": match["number"], "generation": generation}

    def _selected_yesterday(self, config, today):
        selected = self.callbacks.get("companion_selected_dinner")
        if (not callable(selected) or config.get("personal_enabled") is not True
                or config.get("dinner_options_enabled") is not True):
            return None
        return selected(today - timedelta(days=1))

    def _state(self, person, config, now, include_images, menu_day=None):
        board = self.callbacks["get_display_status"]()
        if board.get("snapshot", {}).get("demo") is not False:
            raise ValueError
        day = now.date()
        window = dinner_daily_window(config, now)
        closed = not window or now.astimezone(timezone.utc) >= window[1]
        if menu_day in (None, "today", "tomorrow"):
            target = day + timedelta(days=1) if menu_day == "tomorrow" or (menu_day is None and closed) else day
        else:
            target = _week_day(menu_day, day)
        ideas = self.callbacks["companion_dinner_options"](now, target, preview=True)
        options = []
        picks = {"favoritePick": None, "leftoverPick": None}
        if ideas.get("status") == "ready" and ideas.get("date") == str(target):
            options = [_tile(choice, include_images) for choice in ideas["options"][:4]]
            picks = _featured_picks(ideas, include_images)
        meals = {}
        if config.get("personal_enabled"):
            for item in self.callbacks["companion_meals"]():
                if item.get("kind") == "dinner" and not item.get("cancelled"):
                    when = dinner_meal_date(item, config)
                    if when and 0 <= (when - day).days < 7:
                        meals[str(when)] = {k: item.get(k) for k in ("title", "sides", "ready_at")}
        recipe = None
        meal = meals.get(str(target), {})
        if meal and options and callable(self.callbacks.get("companion_recipe")):
            matches = [(row, generation) for row, generation in _menu_rows(ideas)
                       if not row.get("dessert") and meal.get("title") == row["title"]
                       and (meal.get("sides") or "") == (row.get("sides") or "")]
            if len({recipe_key(row) for row, _ in matches}) == 1:
                for row, generation in matches:
                    recipe = self.callbacks["companion_recipe"](row["number"], str(target), generation)
                    if recipe in RESULTS:
                        break
        from . import fireplace
        focus = board.get("photo_focus")
        if focus and datetime.fromisoformat(focus["until"]) <= now:
            focus = None
        library = None
        if options:
            try:
                library = self._library(day)
            except (ValueError, OSError, TypeError, KeyError):
                pass  # Keep dinner selections available if the planner needs repair.
        pantry = None
        if config.get("dinner_options_enabled") is True:
            try:
                choices = {recipe_key(row): row for row, _ in _menu_rows(ideas)} if options else {}
                for entry in (library or {}).get("favorites", []):
                    if entry["key"] not in choices:
                        saved = self.planner.get(entry["key"], day)
                        if saved:
                            choices[entry["key"]] = saved
                pantry = self.pantry.summary(day, choices.items(), menu_day=target)
            except (ValueError, TypeError, KeyError, OSError, OverflowError):
                pass  # Estimates are optional, including when the private file needs repair.
        pantry_pick = None
        yesterday = None
        if pantry is not None:
            try:
                selected = self._selected_yesterday(config, day)
                if selected and self.pantry.needs_review(selected, day):
                    yesterday = {"date": str(day - timedelta(days=1)),
                                 "id": selected["id"], "title": selected["title"]}
            except (OSError, ValueError, TypeError, KeyError, OverflowError):
                pass  # An unavailable history should not hide today's menu.
            from .pantry_pick import PantryPick
            try:
                batch, _, progress = self.pantry.refresh_batch(day)
                pantry_pick = {"progress": progress, "active": ideas.get("pantry_active") is True,
                               "pending": PantryPick(self.parent.data_dir).pending(batch)}
            except (OSError, ValueError, TypeError, KeyError, RecursionError):
                pass
        alexa_items = None
        if (config.get("alexa_enabled") is True and config.get("demo") is False
                and config.get("guest_mode") is False):
            from .echo_shopping import read_shopping_items
            alexa_items = read_shopping_items(self.parent.data_dir)
        report = self.callbacks.get("companion_flight_report")
        try:
            flights = report(person, board, config, now) if callable(report) else None
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            flights = None
        from .day_reel import highlights_ready
        return {"person": person, "today": str(day), "tomorrow": str(day + timedelta(days=1)),
                "highlightsReady": highlights_ready(self.parent.data_dir, config, now),
                "flightReport": flights,
                "alexaShoppingCount": len(alexa_items) if alexa_items is not None else None,
                "pantryPick": pantry_pick,
                "pantry": pantry, "yesterdayDinner": yesterday,
                "media": family_media.summary(self.parent.data_dir, person, config.get("couple_photos_enabled") is True),
                **picks, "desserts": library["desserts"] if library else {},
                "dates": [str(day + timedelta(days=i)) for i in range(7)], "library": library,
                "menuDate": str(target), "todayClosed": closed, "menuSource": ideas.get("source"),
                "inspirationOffer": person == "lisa" and config.get("inspiration_enabled") is False,
                "cameraRotation": camera_rotation.options(self.parent.data_dir, day),
                "fireplace": fireplace.available(now),
                "timezone": config["timezone"], "photos": focus, "buzz": buzz_summary(board, config, now),
                "meals": meals, "options": options, "generation": ideas.get("generation") if options else None,
                "recipe": recipe if recipe in RESULTS else None,
                "ideas": ideas.get("status"), "voice": callable(self.callbacks.get("companion_key"))}

    def _change(self, person, body, now, *, slot=None):
        if body.get("confirm") is not True or not re.fullmatch(r"[a-f0-9]{32}", str(body.get("id", ""))):
            raise ValueError
        request = "family-" + person + "-" + body["id"]
        action = body.get("action")
        fields = {k: v for k, v in body.items() if k not in ("id", "confirm", "action")}
        args = {"request_id": request}
        if (action in ("camera_rotation", "family_hours") and set(fields) == {"resume"}
                and BROWSER_OWNERS.get(slot) == person):
            scope = "all" if action == "family_hours" else "camera"
            camera_rotation.set_resume(self.parent.data_dir, now.date(), fields["resume"], scope=scope)
            return camera_rotation.options(self.parent.data_dir, now.date())
        if action in ("watch_buzz", "watch_camera") and not fields and BROWSER_OWNERS.get(slot) == person:
            from .past_flights import _allowed
            config = self.parent.config_getter()
            state = self.share.family_state()
            if action == "watch_buzz" and not _allowed(config):
                raise SetupError("The flight cards are turned off.")
            if state["boardState"] != "awake" or state["share"]:
                raise SetupError("Open Flight Wall on the TV and end any active share first.")
            owner = (config["public_url"].rstrip("/"), slot, self._devices()[slot]["digest"])
            self._tv_request = time.monotonic() + 8, owner, action
            return {"queued": True}
        if action == "fireplace" and set(fields) == {"start"} and type(fields["start"]) is bool:
            from . import fireplace
            config = self.parent.config_getter()
            if config.get("demo") is not False or config.get("guest_mode") is not False:
                raise ValueError
            try:
                fireplace.control(fields["start"], now.astimezone(ZoneInfo(config["timezone"])))
            except Exception as exc:
                raise SetupError("Open Flight Wall on the TV and try again.") from exc
            return {"saved": True}
        if action in ("video_settings", "remove_video"):
            if self.parent.config_getter().get("couple_photos_enabled") is not True:
                raise SetupError("Family media is unavailable.")
            family_media.change(self.parent.data_dir, person, action, fields)
            return {"saved": True, "media": family_media.summary(self.parent.data_dir, person, True)}
        if action in ("pantry", "clear_idea"):
            # Inventory is shared across menus, including after today's dinner closes.
            if self.parent.config_getter().get("dinner_options_enabled") is not True:
                raise SetupError("Enable dinner ideas to save your pantry checks.")
            if action == "pantry" and set(fields) in ({"checks", "revision"}, {"checks", "revision", "skipped"}):
                try:
                    self.pantry.verify(fields["checks"], fields["revision"], now.date(),
                                       skipped=fields.get("skipped", ()))
                except ValueError as exc:
                    if str(exc) == "Pantry changed":
                        raise SetupError("The shared pantry changed. Review your answers and save again.") from exc
                    raise SetupError("Choose up to ten different pantry items to save together.") from exc
            elif action == "clear_idea" and set(fields) == {"revision"}:
                self.pantry.clear_idea(fields["revision"])
            else:
                raise ValueError
            return {"saved": True}
        if action == "yesterday_dinner":
            if (set(fields) != {"date", "dinner", "made", "leftovers"}
                    or type(fields["made"]) is not bool or type(fields["leftovers"]) is not bool
                    or (fields["leftovers"] and not fields["made"])):
                raise ValueError
            config = self.parent.config_getter()
            today = datetime.now(ZoneInfo(config["timezone"])).date()
            selected = self._selected_yesterday(config, today)
            if (not selected or fields["date"] != str(today - timedelta(days=1))
                    or fields["dinner"] != selected["id"]):
                raise SetupError("Yesterday’s dinner changed. Refresh to see the latest meal.")
            if not self.pantry.review_dinner(selected, today, fields["made"], fields["leftovers"]):
                raise SetupError("This dinner was already answered. Refresh to see the latest plan.")
            return {"saved": True}
        if action == "made":
            leftovers = fields.pop("leftovers")
            recipe, _ = self._resolve_recipe(fields, now)
            if fields["date"] != str(now.date()) or recipe.get("dessert"):
                raise ValueError
            self.pantry.made(recipe_key(recipe), recipe["ingredients"], now.date(), leftovers,
                             title=recipe["title"])
            return {"saved": True}
        if action in ("ingredient", "ingredients", "gathered", "reopen"):
            index = fields.pop("index") if action in ("ingredient", "ingredients") else None
            recipe, checklist = self._resolve_recipe(fields, now)
            result = self.callbacks["companion_checklist"](checklist, recipe["ingredients"], action, index)
            if action == "gathered" or (action != "reopen" and result["ready"] and not result["gathered"]):
                try:
                    selected = [index] if action == "ingredient" else index or []
                    self.pantry.shopping(recipe["ingredients"], result, now.date(), selected,
                                         reviewed=action in ("ingredients", "gathered"))
                except (OSError, TypeError, KeyError, ValueError, OverflowError):
                    # Do not ask for a second shopping write if only estimates failed.
                    result = result | {"pantryUnavailable": True}
            return {"shopping": result}
        if action in ("favorite", "plan", "unplan"):
            today = now.date()
            if action == "favorite":
                value = fields.pop("value")
                if type(value) is not bool:
                    raise ValueError
                recipe, _ = self._resolve_recipe(fields, now)
                try:
                    self.planner.save(recipe, today, favorite=value)
                except ValueError as exc:
                    raise SetupError("Couldn’t update Favorites. You can save up to 32 recipes.") from exc
            elif action == "plan":
                target = _week_day(fields.pop("target"), today)
                expected = fields.pop("expected")
                recipe, _ = self._resolve_recipe(fields, now)
                bucket = "sweets" if recipe.get("dessert") else "week"
                current = self.planner.summary(today)[bucket].get(str(target), {}).get("key")
                if current != expected and current != recipe_key(recipe):
                    raise SetupError("That day changed on another device. Refresh before replacing it.")
                window = dinner_daily_window(self.parent.config_getter(), now)
                if target == today and (not window or now.astimezone(timezone.utc) >= window[1]):
                    raise SetupError("Today’s dinner window has ended. Plan another day.")
                self.planner.save(recipe, today, day=target)
            elif set(fields) == {"saved", "date"}:
                target = _week_day(fields["date"], today)
                if self.callbacks["companion_dinner_options"](now, target, preview=True)["status"] != "ready":
                    raise ValueError
                self.planner.clear(target, today, fields["saved"])
            else:
                raise ValueError
            library = self._library(today)
            if action == "favorite":
                target = _week_day(fields["date"], today)
                menu = self.callbacks["companion_dinner_options"](now, target, preview=True)
                return {"library": library, **_featured_picks(menu, True)}
            return {"library": library}
        if action == "option" and set(fields) in ({"option", "date", "generation"}, {"saved", "date"}):
            result = self.callbacks["companion_select_option"](args | fields)
            status = result.get("recipe_status")
            return {"saved": True, "recipe": status if status in RESULTS else "unconfirmed",
                    "display": bool(result.get("display_enabled"))}
        if action in ("dinner", "appointment"):
            allowed = {"title", "date"} | ({"sides", "ready_time"} if action == "dinner" else {"time", "duration_minutes"})
            if set(fields) - allowed:
                raise ValueError
            day = datetime.strptime(fields["date"], "%Y-%m-%d").date()
            if not 0 <= (day - now.date()).days <= (1 if action == "dinner" else 90):
                raise ValueError
            args.update(fields, kind=action, title=_line(fields["title"]))
            if action == "dinner" and day == now.date():
                if now.strftime("%H:%M") >= self.parent.config_getter()["dinner_end"]:
                    raise SetupError("Today’s dinner window has ended. You can choose tomorrow.")
            result = self.callbacks["create_personal_item"](args)
            return {"saved": True, "display": bool(result.get("display_enabled"))}
        if action == "timer" and set(fields) == {"title", "minutes"}:
            self.callbacks["start_timer"](args | {"label": _line(fields["title"], 40),
                                                 "duration_seconds": _minutes(fields["minutes"], 1440) * 60})
        elif action == "shopping" and set(fields) == {"title"}:
            self.callbacks["add_shopping_item"](args | {"item": _line(fields["title"], 80)})
        elif action in ("only", "more", "normal") and set(fields) == {"minutes"}:
            duration = fields["minutes"]
            if action == "normal":
                until = None
            elif action == "more" and type(duration) is int and duration == 0:
                until = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
            else:
                until = (now.astimezone(timezone.utc) + timedelta(minutes=_minutes(duration, 240))).isoformat()
            self.callbacks["companion_photo_focus"](action, until)
        else:
            raise ValueError
        return {"saved": True}

    def _audio(self, handler):
        headers = handler.headers
        if (headers.get("Transfer-Encoding") is not None or len(headers.get_all("Content-Length", [])) != 1
                or headers.get("Content-Type") != "application/octet-stream"):
            raise ValueError
        size = int(headers["Content-Length"])
        if not PCM_RATE // 2 <= size <= MAX_PCM or size % 2:
            raise ValueError
        value = handler.rfile.read(size)
        if len(value) != size:
            raise ValueError
        return value

    def _upload_photo(self, handler, slot, origin):
        from .couple_photos import MAX_UPLOAD, matching_upload, prepare_upload, save_prepared
        from .heic import MAX_HEIC

        def allowed():
            current = self.parent.config_getter()
            return (self._browser_slot(handler) == slot and self.parent._origin(handler) == (origin, True)
                    and current.get("demo") is False and current.get("guest_mode") is False
                    and current.get("couple_photos_enabled") is True)

        headers = handler.headers
        lengths = headers.get_all("Content-Length", [])
        kind = headers.get("Content-Type")
        limit = {"image/jpeg": MAX_UPLOAD, "image/heic": MAX_HEIC, "image/heif": MAX_HEIC}.get(kind, 0)
        if (headers.get("Transfer-Encoding") is not None or headers.get("Content-Encoding") is not None
                or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,8}", lengths[0])
                or not 1 <= int(lengths[0]) <= limit or headers.get_all("Content-Type", []) != [kind]):
            return 400, {"error": "Choose a JPEG up to 12 MiB or HEIC up to 64 MiB."}
        blocked = 403, {"error": "Family photos are unavailable."}
        if (headers.get_all("Origin") != [origin] or headers.get_all("X-Flight-Wall") != ["family"]
                or len(headers.get_all("Cookie", [])) != 1 or headers.get_all("Authorization") or not allowed()):
            return blocked
        # Keep a single bounded decoder outside the shared family lock.
        if not self.photo_lock.acquire(blocking=False):
            return 409, {"error": "A photo is being processed. Try again shortly."}
        try:
            size = int(lengths[0])
            raw = handler.rfile.read(size)
            if len(raw) != size:
                return 400, {"error": "Incomplete photo. Send it again."}
            if not allowed():
                return blocked
            data = prepare_upload(raw, kind)
            if not allowed():
                return blocked
            match = matching_upload(self.parent.data_dir, data)
            with self.lock:
                if not allowed():
                    return blocked
                save_prepared(self.parent.data_dir, data, match=match)
            return 200, {"saved": True}
        except ValueError:
            return 400, {"error": "Couldn’t decode this photo. Try exporting the still image from your gallery."}
        except OSError:
            return 503, {"error": "Couldn’t save the photo. Check TV storage. Existing photos are kept."}
        finally:
            self.photo_lock.release()

    def _video(self, handler, slot, origin):
        headers = handler.headers
        if (headers.get_all("Origin") != [origin] or headers.get_all("X-Flight-Wall") != ["family"]
                or len(headers.get_all("Cookie", [])) != 1 or len(headers.get_all("Host", [])) != 1
                or headers.get_all("Authorization")):
            return 403, {"error": "Use your paired family browser."}
        lengths = headers.get_all("Content-Length", [])
        if (headers.get("Transfer-Encoding") is not None or headers.get("Content-Encoding") is not None
                or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,10}", lengths[0])
                or not 1 <= int(lengths[0]) <= family_media.MAX_UPLOAD
                or headers.get_all("Content-Type", []) != ["application/octet-stream"]):
            return 400, {"error": "Choose a video up to 2 GiB."}
        person = BROWSER_OWNERS[slot]

        def check_access():
            config = self.parent.config_getter()
            if (self._browser_slot(handler) != slot or self.parent._origin(handler) != (origin, True)
                    or config.get("demo") is not False or config.get("guest_mode") is not False
                    or config.get("couple_photos_enabled") is not True):
                raise family_media.Unavailable

        try:
            # Large uploads and conversion must not hold the family mutation lock.
            check_access()
            with family_media.prepare(self.parent.data_dir, person, handler.rfile, int(lengths[0]),
                                      check_access=check_access) as save:
                with self.lock:
                    check_access()
                    save()
            return 200, {"saved": True, "media": family_media.summary(self.parent.data_dir, person, True)}
        except family_media.Busy:
            return 409, {"error": "Another video is being prepared. Try again in a few minutes."}
        except family_media.Unavailable:
            return 403, {"error": "Video uploads are unavailable on this board."}
        except family_media.LibraryFull:
            return 503, {"error": "Video library full. Remove a video in My videos to make room."}
        except family_media.InsufficientSpace:
            return 503, {"error": "The mini PC needs room for this file plus 4.5 GiB. Existing videos are safe."}
        except subprocess.TimeoutExpired:
            return 503, {"error": "The TV took too long to prepare this video. Try a shorter clip."}
        except (ValueError, KeyError, TypeError, subprocess.SubprocessError):
            return 400, {"error": "Choose a playable H.264 or HEVC MP4 or MOV up to 20 minutes and 2 GiB."}
        except OSError:
            return 503, {"error": "Couldn’t save this video. Check the connection and available disk space."}

    def _note_request(self, handler, slot, origin, endpoint):
        headers = handler.headers
        denied = 403, {"error": "Use your paired family browser with Guest and Demo mode off."}
        if (not origin.startswith("https://") or headers.get_all("Origin") != [origin]
                or headers.get_all("X-Flight-Wall") != ["family"] or "Authorization" in headers
                or len(headers.get_all("Host", [])) != 1 or len(headers.get_all("Cookie", [])) != 1):
            return denied
        lengths = headers.get_all("Content-Length", [])
        if ("Transfer-Encoding" in headers or "Content-Encoding" in headers
                or len(headers.get_all("Content-Type", [])) != 1 or len(lengths) != 1
                or not re.fullmatch("[1-9][0-9]{0,7}", lengths[0])):
            return 400, {"error": "Check the note request."}
        caller = BROWSER_OWNERS[slot].title()
        folder = self.parent.data_dir

        def check_access():
            config = self.parent.config_getter()
            if (self._browser_slot(handler) != slot or self.parent._origin(handler) != (origin, True)
                    or config.get("guest_mode") is not False or config.get("demo") is not False):
                raise family_media.Unavailable

        try:
            if endpoint != "note-send":
                body = self.parent._body(handler, 256)
                with self.lock:
                    check_access()
                    if endpoint == "note-state" and not body:
                        return 200, {"notes": [
                            {k: row[k] for k in ("id", "kind", "created", "until")}
                            for row in family_notes.list_notes(folder) if row["caller"] == caller]}
                    if (endpoint == "note-remove" and set(body) == {"id"} and isinstance(body["id"], str)
                            and re.fullmatch(r"[a-f0-9]{32}", body["id"])):
                        # Idempotent. Never disclose another sender's inventory.
                        family_notes.acknowledge(folder, body["id"], caller=caller)
                        return 200, {"ok": True}
                return 400, {"error": "Choose a message from your sent list."}
            kinds, expiry = headers.get_all("X-Note-Kind"), headers.get_all("X-Note-Expiry")
            if (headers["Content-Type"] != "application/octet-stream" or int(lengths[0]) > family_notes.MAX_UPLOAD
                    or kinds not in (["voice"], ["video"]) or expiry not in (["2h"], ["ack"])):
                return 400, {"error": "Choose voice or video, up to two minutes and 64 MiB."}
            check_access()
            with family_notes.prepare(folder, caller, kinds[0], expiry[0], handler.rfile,
                                      int(lengths[0]), check_access) as save:
                with self.lock:
                    save()
            return 200, {"ok": True}
        except family_media.Busy:
            return 409, {"error": "Another message is being prepared. Try again shortly."}
        except family_media.Unavailable:
            return denied
        except family_media.LibraryFull:
            return 409, {"error": "Your sent list is full. Remove a message before sending another."}
        except (OSError, subprocess.TimeoutExpired):
            return 503, {"error": "Flight Wall couldn’t save the message. Check TV storage or try a shorter recording."}
        except (KeyError, TypeError, ValueError, subprocess.SubprocessError):
            return 400, {"error": "Record a WebM or MP4 with sound, up to two minutes."}

    def _share_request(self, handler, origin, endpoint):
        h = handler.headers
        denied = 403, {"error": "Use a paired device with Guest and Demo mode off."}
        if len(h.get_all("Host", [])) != 1 or len(h.get_all("Content-Type", [])) != 1:
            return denied
        if h.get_all("X-Flight-Wall") == ["desktop"]:
            # This separate, write-only credential cannot pair a browser, read
            # application state or run any other family action.
            if (endpoint not in {"share-photo", "share-stop", "share-live", "share-frame"}
                    or "Origin" in h or "Cookie" in h
                    or len(h.get_all("Authorization", [])) != 1
                    or not re.fullmatch(r"Bearer [A-Za-z0-9_-]{43}", h["Authorization"])):
                return denied
            owner = (origin, "tray", _hash(h["Authorization"][7:]))
        else:
            if (h.get_all("X-Flight-Wall") != ["family"] or h.get_all("Origin") != [origin]
                    or len(h.get_all("Cookie", [])) != 1 or "Authorization" in h):
                return denied
            slot = self._browser_slot(handler)
            if not slot:
                return 401, {"error": "Pair this browser with Flight Wall."}
            owner = (origin, slot, _hash(SimpleCookie(h["Cookie"])[COOKIE].value))
        if not self._sharing_allowed(owner):
            return denied
        if endpoint == "share-audio":
            call = self.share.call
            if not call:
                return 409, {"error": "This call ended."}
            return call.upload(self.share, owner, handler)
        if endpoint not in {"share-photo", "share-video", "share-frame", "share-live", "share-state", "share-stop", "share-call"}:
            return 404, {"error": "Unknown sharing action."}
        with self.lock:
            # Stream traffic must never starve the regular Companion controls.
            bucket = (owner[1], endpoint)
            recent = self.recent.setdefault(bucket, deque(maxlen=90))
            if endpoint != "share-frame":
                if len(recent) == recent.maxlen and time.monotonic() - recent[0] < 60:
                    return 429, {"error": "Wait a minute and try again."}
                recent.append(time.monotonic())
        if endpoint in {"share-photo", "share-video", "share-frame"}:
            return self.share.upload(owner, endpoint, handler)
        body = self.parent._body(handler, 256)
        if not self._sharing_allowed(owner):
            return denied
        if endpoint == "share-state" and not body:
            return 200, self.share.family_state()
        if endpoint == "share-stop" and (not body or (set(body) == {"id"} and isinstance(body["id"], str)
                                                     and re.fullmatch("[a-f0-9]{32}", body["id"]))):
            self.share.stop(body.get("id"))
            return 200, {"ok": True}
        if endpoint == "share-live" and set(body) == {"seconds"}:
            return self.share.start(owner, "live", body["seconds"])
        if endpoint == "share-call" and set(body) == {"seconds", "talkback"}:
            return self.share.start_call(owner, BROWSER_OWNERS[slot].title(), body["seconds"], body["talkback"])
        return 400, {"error": "Check the sharing options."}

    def handle(self, handler, method, path):
        def reply(code, data, **kw):
            self.parent._reply(handler, code, data, **kw)
            return True
        try:
            origin, secure = self.parent._origin(handler)
            if not secure or "?" in path or "#" in path:
                return reply(403, {"error": "Use the board’s private pairing instructions and HTTPS address."})
            endpoint = path[len("/companion"):].lstrip("/")
            if method == "GET" and endpoint in ASSETS:
                name, mime = ASSETS[endpoint]
                return reply(200, (self.parent.asset_dir / name).read_bytes(),
                             family_page=endpoint == "",
                             content_type=mime if mime == "image/png" else mime + "; charset=utf-8")
            if method == "POST" and endpoint.startswith("share-"):
                code, result = self._share_request(handler, origin, endpoint)
                # The successful frame handler has consumed exactly Content-Length.
                return reply(code, result, frame_consumed=endpoint in {"share-frame", "share-audio"} and code == 200)
            if (method != "POST" or handler.headers.get("Origin") != origin or
                    handler.headers.get("X-Flight-Wall") != "family" or handler.headers.get("Authorization")):
                return reply(403, {"error": "Open the companion in this browser."})
            cookie = "; Path=/companion; Secure; HttpOnly; SameSite=Strict; Max-Age="
            config = self.parent.config_getter()
            now = datetime.now(ZoneInfo(config["timezone"]))
            if endpoint != "logout" and (config.get("guest_mode") is not False or config.get("demo") is not False):
                return reply(403, {"error": "Family controls are unavailable during Guest or Demo mode."})
            if endpoint == "pair":
                token = self._pair(self.parent._body(handler, 512))
                if not token:
                    return reply(401, {"error": "Check your code or request a new one in Setup."})
                return reply(200, {"paired": True}, cookie=COOKIE + "=" + token + cookie + str(TTL))
            with self.lock:
                slot = self._browser_slot(handler)
                if not slot:
                    return reply(401, {"error": "Pair this browser with Flight Wall."})
                person = BROWSER_OWNERS[slot]
                if endpoint == "logout":
                    devices = self._devices()
                    devices.pop(slot, None)
                    private_json(self.path, devices)
                    return reply(200, {"paired": False}, cookie=COOKIE + "=" + cookie + "0")
                # A large album queue must not throttle dinner or TV controls.
                bucket = (person, "media") if endpoint in {"photo", "video", "note-send"} else person
                if endpoint in {"note-state", "note-remove"}:
                    bucket = (person, "notes")
                if endpoint in ("groceries", "unpack"):
                    bucket = (person, "groceries")
                if endpoint == "usage":
                    bucket = "usage"
                recent = self.recent.setdefault(bucket, deque(maxlen=60))
                if len(recent) == recent.maxlen and time.monotonic() - recent[0] < 60:
                    return reply(429, {"error": "Wait a minute and try again."})
                recent.append(time.monotonic())
            if endpoint in {"note-send", "note-state", "note-remove"}:
                return reply(*self._note_request(handler, slot, origin, endpoint))
            if endpoint == "video":
                return reply(*self._video(handler, slot, origin))
            if endpoint == "photo":
                return reply(*self._upload_photo(handler, slot, origin))
            if endpoint == "audio":
                audio = self._audio(handler)
                if self._browser_slot(handler) != slot:
                    return reply(401, {"error": "Pair again."})
                return reply(200, self.ai.run("audio", audio, now))
            body = self.parent._body(handler, 96 if endpoint == "usage" else 4096)
            if endpoint in ("groceries", "unpack", "wake-desktop", "usage"):
                with self.lock:
                    current = self.parent.config_getter()
                    if (self._browser_slot(handler) != slot or current.get("demo") is not False
                            or current.get("guest_mode") is not False or handler.headers.get_all("Origin") != [origin]
                            or handler.headers.get_all("X-Flight-Wall") != ["family"]
                            or "Authorization" in handler.headers or len(handler.headers.get_all("Cookie", [])) != 1):
                        return reply(403, {"error": "Open your paired family browser."})
                    if endpoint == "usage":
                        if current.get("public_url", "").rstrip("/") != origin or len(handler.headers.get_all("Host", [])) != 1:
                            return reply(403, {"error": "Open your paired family browser."})
                        self.usage.record(body, datetime.now(ZoneInfo(current["timezone"])).date())
                        return reply(200, {})
                    if endpoint == "wake-desktop":
                        if (person != "chris" or current.get("public_url", "").rstrip("/") != origin
                                or len(handler.headers.get_all("Host", [])) != 1):
                            return reply(403, {"error": "This browser cannot wake the desktop."})
                        return reply(*self.desktop_wake.request(body))
                    if endpoint == "unpack":
                        if current.get("dinner_options_enabled") is not True:
                            return reply(400, {"error": "Turn on dinner ideas to use the shared pantry."})
                        try:
                            result = self.callbacks["companion_unpack"](body, datetime.now(ZoneInfo(current["timezone"])).date())
                        except ValueError:
                            return reply(400, {"error": "Review the current list again. Use up to ten foods at a time."})
                        return reply(200, result)
                    try:
                        groceries = self.callbacks["companion_groceries"](body)
                    except ValueError:
                        return reply(400, {"error": "The list changed. Refresh and check the item again."})
                return reply(200, groceries)
            if endpoint == "renew":
                with self.lock:
                    if self._browser_slot(handler) != slot:
                        return reply(401, {"error": "Pair this browser again."})
                    token = self._pair(body, expected_slot=slot)
                if not token:
                    raise SetupError("Use a fresh code for this person and device type.")
                return reply(200, {"paired": True}, cookie=COOKIE + "=" + token + cookie + str(TTL))
            if endpoint == "state" and set(body) <= {"images", "menu"}:
                state = self._state(person, config, now, body.get("images") is True, body.get("menu"))
                session = self._session(handler, slot)
                if person == "chris" and (wake := self.desktop_wake.state()):
                    state["desktopWake"] = wake
                # Reissue the cookie with the remaining absolute lifetime, including
                # when the first response after a legacy migration was interrupted.
                token = SimpleCookie(handler.headers["Cookie"])[COOKIE].value
                return reply(200, state | {"session": session} | self.share.family_state(),
                             cookie=COOKIE + "=" + token + cookie + str(session["remaining"]))
            if endpoint == "recipe":
                row, checklist = self._resolve_recipe(body, now)
                recipe = {k: row[k] for k in ("ingredients", "steps", "servings", "minutes")}
                recipe.update(key=recipe_key(row), cover=_photo(row))
                try:
                    recipe["likely"] = self.pantry.line_estimates(recipe["ingredients"], date.fromisoformat(body["date"]))
                except (OSError, ValueError, TypeError, KeyError, OverflowError):
                    pass
                if row.get("dessert"):
                    recipe["dessert"] = True
                if "saved" in body:
                    recipe["image"] = row.get("image_data")
                if callable(self.callbacks.get("companion_checklist")):
                    try:
                        recipe["shopping"] = self.callbacks["companion_checklist"](checklist, recipe["ingredients"])
                    except (OSError, ValueError, KeyError, TypeError, RecursionError):
                        pass  # A checklist failure should never hide a recipe.
                return reply(200, recipe)
            if endpoint == "interpret" and set(body) == {"text"}:
                return reply(200, self.ai.run("text", _line(body["text"], 600), now))
            if endpoint == "apply":
                with self.lock:
                    current = self.parent.config_getter()
                    if (self._browser_slot(handler) != slot or current.get("demo") is not False
                            or current.get("guest_mode") is not False or current["timezone"] != config["timezone"]):
                        raise ValueError
                    result = self._change(person, body, now, slot=slot)
                return reply(200, result)
            return reply(404, {"error": "Unsupported family action."})
        except SetupError as exc:
            return reply(400, {"error": str(exc)})
        except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
            return reply(400, {"error": "Check your selection, local date and time. Refresh if the menu changed."})
        except Exception:
            return reply(503, {"error": "Couldn’t reach the board. Refresh before trying again."})
