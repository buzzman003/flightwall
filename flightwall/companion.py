"""Small family-only surface. Separate from Setup, MCP, Alexa and phone location."""
from collections import deque
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .buzz_board import buzz_summary
from .companion_voice import PhoneAI, MAX_PCM, PCM_RATE
from .config import private_json
from .onboarding import SetupError
from .personal import dinner_daily_window, dinner_meal_date

TTL = 365 * 86400
LEGACY_TTL = 90 * 86400
COOKIE = "FlightWallFamily"
ASSETS = {"": ("family.html", "text/html"), "family.css": ("family.css", "text/css"),
          "inspiration-nudge.js": ("inspiration-nudge.js", "text/javascript"),
          "family.js": ("family.js", "text/javascript"), "recorder.js": ("recorder.js", "text/javascript")}
PEOPLE = ("chris", "lisa")
BROWSER_OWNERS = {"chris": "chris", "lisa": "lisa", "chris-tablet": "chris", "lisa-tablet": "lisa"}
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


class Companion:
    def __init__(self, parent):
        self.parent = parent
        self.callbacks = parent.callbacks
        self.path = parent.data_dir / "family-devices.json"
        self.codes = {}
        self.failures = deque(maxlen=12)
        self.recent = {}
        self.lock = threading.RLock()
        self.ai = PhoneAI(parent.data_dir, self.callbacks.get("companion_key"))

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
        if set(data) - {"person", "action", "device"} or person not in PEOPLE or device not in ("phone", "tablet"):
            raise SetupError("Choose a family member and a phone or tablet.")
        # Keep the original phone keys so already-paired browsers survive the update.
        slot = person if device == "phone" else f"{person}-tablet"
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
            return {"device": "tablet" if slot.endswith("-tablet") else "phone",
                    "expires": saved["expires"], "remaining": remaining}

    def _recipe(self, body, now):
        if (set(body) != {"option", "date", "generation"} or type(body["option"]) is not int
                or not 1 <= body["option"] <= 4 or not isinstance(body["generation"], str)
                or not re.fullmatch("[a-f0-9]{24}", body["generation"])):
            raise ValueError
        day = now.date()
        if body["date"] == str(day + timedelta(days=1)):
            day += timedelta(days=1)
        if body["date"] != str(day):
            raise ValueError
        menu = self.callbacks["companion_dinner_options"](now, day, preview=True)
        if (menu["status"] == "ready" and menu["date"] == body["date"]
                and menu["generation"] == body["generation"]):
            for row in menu["options"]:
                if row["number"] == body["option"]:
                    return {k: row[k] for k in ("ingredients", "steps", "servings", "minutes")}
        raise SetupError("The menu changed. Refresh before choosing a recipe.")

    def _state(self, person, config, now, include_images, menu_day=None):
        board = self.callbacks["get_display_status"]()
        if board.get("snapshot", {}).get("demo") is not False:
            raise ValueError
        day = now.date()
        window = dinner_daily_window(config, now)
        closed = not window or now.astimezone(timezone.utc) >= window[1]
        target = day + timedelta(days=1) if menu_day == "tomorrow" or (menu_day is None and closed) else day
        ideas = self.callbacks["companion_dinner_options"](now, target, preview=True)
        options = []
        if ideas.get("status") == "ready" and ideas.get("date") == str(target):
            for choice in ideas.get("options", [])[:4]:
                option = {k: choice.get(k) for k in ("number", "title", "minutes", "sides", "servings")}
                if include_images:
                    option["image"] = choice.get("image_data")
                options.append(option)
        meals = {}
        if config.get("personal_enabled"):
            for item in self.callbacks["companion_meals"]():
                if item.get("kind") == "dinner" and not item.get("cancelled"):
                    when = dinner_meal_date(item, config)
                    if when in (day, day + timedelta(days=1)):
                        meals[str(when)] = {k: item.get(k) for k in ("title", "sides", "ready_at")}
        recipe = None
        meal = meals.get(str(target), {})
        selected = [o for o in ideas.get("options", []) if meal.get("title") == o.get("title")
                    and (meal.get("sides") or "") == (o.get("sides") or "")]
        if (len(selected) == 1 and ideas.get("date") == str(target) and ideas.get("generation")
                and callable(self.callbacks.get("companion_recipe"))):
            recipe = self.callbacks["companion_recipe"](selected[0]["number"], str(target), ideas["generation"])
        focus = board.get("photo_focus")
        if focus and datetime.fromisoformat(focus["until"]) <= now:
            focus = None
        return {"person": person, "today": str(day), "tomorrow": str(day + timedelta(days=1)),
                "menuDate": str(target), "todayClosed": closed, "menuSource": ideas.get("source"),
                "inspirationOffer": person == "lisa" and config.get("inspiration_enabled") is False,
                "timezone": config["timezone"], "photos": focus, "buzz": buzz_summary(board, config, now),
                "meals": meals, "options": options, "generation": ideas.get("generation") if options else None,
                "recipe": recipe if recipe in RESULTS else None,
                "ideas": ideas.get("status"), "voice": callable(self.callbacks.get("companion_key"))}

    def _change(self, person, body, now):
        if body.get("confirm") is not True or not re.fullmatch(r"[a-f0-9]{32}", str(body.get("id", ""))):
            raise ValueError
        request = "family-" + person + "-" + body["id"]
        action = body.get("action")
        fields = {k: v for k, v in body.items() if k not in ("id", "confirm", "action")}
        args = {"request_id": request}
        if action in ("ingredient", "gathered", "reopen"):
            index = fields.pop("index") if action == "ingredient" else None
            recipe = self._recipe(fields, now)
            return {"shopping": self.callbacks["companion_checklist"](fields, recipe["ingredients"], action, index)}
        if action == "option" and set(fields) == {"option", "date", "generation"}:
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
                return reply(200, (self.parent.asset_dir / name).read_bytes(), content_type=mime + "; charset=utf-8")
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
                recent = self.recent.setdefault(person, deque(maxlen=60))
                if len(recent) == recent.maxlen and time.monotonic() - recent[0] < 60:
                    return reply(429, {"error": "Wait a minute and try again."})
                recent.append(time.monotonic())
            if endpoint == "audio":
                audio = self._audio(handler)
                if self._browser_slot(handler) != slot:
                    return reply(401, {"error": "Pair again."})
                return reply(200, self.ai.run("audio", audio, now))
            body = self.parent._body(handler, 4096)
            if endpoint == "renew":
                with self.lock:
                    if self._browser_slot(handler) != slot:
                        return reply(401, {"error": "Pair this browser again."})
                    token = self._pair(body, expected_slot=slot)
                if not token:
                    raise SetupError("Use a fresh code for this person and device type.")
                return reply(200, {"paired": True}, cookie=COOKIE + "=" + token + cookie + str(TTL))
            if endpoint == "state" and set(body) <= {"images", "menu"}:
                if body.get("menu") not in (None, "today", "tomorrow"):
                    raise ValueError
                state = self._state(person, config, now, body.get("images") is True, body.get("menu"))
                session = self._session(handler, slot)
                # Reissue the cookie with the remaining absolute lifetime, including
                # when the first response after a legacy migration was interrupted.
                token = SimpleCookie(handler.headers["Cookie"])[COOKIE].value
                return reply(200, state | {"session": session},
                             cookie=COOKIE + "=" + token + cookie + str(session["remaining"]))
            if endpoint == "recipe":
                recipe = self._recipe(body, now)
                if callable(self.callbacks.get("companion_checklist")):
                    try:
                        recipe["shopping"] = self.callbacks["companion_checklist"](body, recipe["ingredients"])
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
                    result = self._change(person, body, now)
                return reply(200, result)
            return reply(404, {"error": "Unsupported family action."})
        except SetupError as exc:
            return reply(400, {"error": str(exc)})
        except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
            return reply(400, {"error": "Check your selection, local date and time. Refresh if the menu changed."})
        except Exception:
            return reply(503, {"error": "Couldn’t reach the board. Refresh before trying again."})
