"""Pixel-exact LED composition with OpenGL and software presentation."""
from __future__ import annotations

import os
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

from datetime import datetime, timezone
from functools import lru_cache
import base64
import errno
import hashlib
import io
import json
import math
from pathlib import Path
import random
import socket
import threading
import textwrap
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageOps

from .render import (BASE_SIZE, PANEL, SHOPPING_PIXELS_PER_SECOND, SHOPPING_TEXT_X, SHOPPING_TICKER_TOP, _deck_progress, _text,
                     compose_display_overlays, render_frame, shopping_ticker_names, visible_timers)
from .rotation_tiles import deck_groups, icon_tray
from .rotation_icons import present_icons
from .feeds import parse_time
from .household_policy import (HOME_BRIEFING_VIEWS, build_rotation, card_visible, family_focus_active, filter_personal_items,
                               home_briefing_sections, household_context, visible_civic_alerts)
from .card_preferences import card_enabled
from .couple_photos import (LocalPhotoDeck, VIEW as COUPLE_PHOTOS,
                            display_ready as couple_photos_display_ready, eligible as couple_photos_eligible)
from .family_playback import FamilyVideos
from .note_player import NotePlayer, VIEW as FAMILY_NOTE
from .echo_timers import EchoTimers
from .echo_alerts import EchoAlerts
from .echo_shopping import EchoShopping
from . import camera_rotation
from .camera_highlights import CameraHighlights, THUMB_BOX, VIDEO_BOX, VIEW as CAMERA_HIGHLIGHTS
from .taxi_display import TaxiReplay, taxi_enabled
from .tv_options import GROUPS, PAST_GROUP, draw_options, next_value


def fresh_household_status(status, config, now=None, *, backend_available=True):
    """Recheck cached presence every frame; cached booleans are insufficient."""
    now = now or datetime.now(timezone.utc)
    backend_available = backend_available and status.get("backend_available", True) is not False
    result = dict(status)
    result["backend_available"] = bool(backend_available)
    source_presence = status.get("presence") or {}
    presence = {}
    for profile in ("chris", "lisa"):
        record = source_presence.get(profile) if isinstance(source_presence, dict) else None
        valid = False
        if backend_available and config.get("presence_enabled") is True and isinstance(record, dict) and record.get("stale") is False:
            try:
                observed = parse_time(record.get("last_seen") or record.get("observed_at"))
                age = (now - observed).total_seconds()
                valid = -300 <= age < config.get("presence_ttl_minutes", 90) * 60 and record.get("state") in {"home", "away"}
            except (ValueError, TypeError, KeyError, OverflowError):
                pass
        presence[profile] = dict(record) if valid else {"state": "unknown", "stale": True, "last_seen": None}
    result["presence"] = presence
    kids = status.get("kids")
    valid = False
    if backend_available and isinstance(kids, dict) and kids.get("stale") is False:
        try:
            age = (now - parse_time(kids.get("last_sync"))).total_seconds()
            until = parse_time(kids.get("until"))
            valid = (-300 <= age <= config.get("kids_stale_minutes", 30) * 60 and now < until
                     and kids.get("state") in {"home", "away"})
        except (ValueError, TypeError, KeyError, OverflowError):
            pass
    result["kids"] = dict(kids) if valid else {"state": "unknown", "stale": True, "last_sync": None, "until": None}
    outlook = status.get("custody_outlook")
    if isinstance(outlook, dict):
        try:
            age = (now - parse_time(outlook.get("last_sync"))).total_seconds()
            fresh = backend_available and -300 <= age <= config.get("kids_stale_minutes", 30) * 60
        except (ValueError, TypeError, KeyError, OverflowError):
            fresh = False
        result["custody_outlook"] = dict(outlook, stale=outlook.get("stale") is not False or not fresh)
        if result["custody_outlook"]["stale"] or config.get("guest_mode") or config.get("demo") or status.get("demo"):
            result["custody_outlook"].pop("custody_trip_days", None)
    if not backend_available:
        result["live"], result["nearby"], result["nearby_outer"] = None, [], []
        result["personal_tracking"] = []
        result["operating_live"] = None
        result["nearby_status"] = "stale" if status.get("nearby_status") in {"ready", "stale"} else "unavailable"
    from .flight_alerts import fresh_status
    result["operating_status"] = fresh_status(status.get("operating_status"), now, backend_available=backend_available)
    if (not backend_available or config.get("demo") is not False or config.get("guest_mode") is not False
            or result["operating_status"].get("status") != "fresh"):
        result.pop("operating_brief", None)
    if (not backend_available or not taxi_enabled(config) or (status.get("snapshot") or {}).get("demo") is not False
            or result["operating_status"].get("status") != "fresh"):
        result.pop("operating_taxi", None)
        result.pop("operating_datalink", None)
    if config.get("datalink_enabled") is not True:
        result.pop("operating_datalink", None)
    if not backend_available:
        weather = status.get("weather")
        if isinstance(weather, dict):
            weather = dict(weather, status="stale")
            for key in ("today", "tomorrow", "overnight"):
                section = weather.get(key)
                if isinstance(section, dict):
                    weather[key] = dict(section, stale=True)
            result["weather"] = weather
        watches = status.get("flight_watches")
        if isinstance(watches, list):
            result["flight_watches"] = [dict(row, live=None, status="stale" if isinstance(row.get("flight"), dict) else "unavailable")
                                        for row in watches if isinstance(row, dict)]
    result["household_context"] = household_context(result, config, now)
    from .chris_agenda import permitted
    if not backend_available or not permitted(config, result["household_context"]):
        result.pop("chris_agenda", None)
    if "visit_activity" in result:
        from .visit_activity import permitted as visit_permitted, visible_activity
        if (not backend_available or not visit_permitted(config, result["household_context"])
                or not visible_activity(result["visit_activity"], now, config.get("timezone", "UTC"))):
            result.pop("visit_activity")
    if "home_briefing" in result:
        sections = home_briefing_sections(result, config, now)
        if sections:
            result["home_briefing"] = sections
        else:
            result.pop("home_briefing")
    if "guest_ops" not in (result.get("home_briefing") or {}):
        result.pop("guest_ops_focus", None)
    return result


def decode_artwork(data_url):
    """Decode the local service's bounded PNG payload; never open a path."""
    if not isinstance(data_url, str) or len(data_url) > 1_100_000 or not data_url.startswith("data:image/png;base64,"):
        return None
    return _decode_artwork_png(data_url)


@lru_cache(maxsize=8)
def _decode_artwork_png(data_url):
    try:
        raw = base64.b64decode(data_url.split(",", 1)[1], validate=True)
        if len(raw) > 1_200_000:
            return None
        with Image.open(io.BytesIO(raw)) as image:
            if image.format != "PNG" or not 1 <= image.width <= 512 or not 1 <= image.height <= 512:
                return None
            return image.convert("RGB")
    except Exception:
        return None


def entry_render_state(status, config, entry, now=None):
    """Compose only the selected slot; the renderer receives no file paths."""
    now = now or datetime.now(timezone.utc)
    status = fresh_household_status(status, config, now)
    view = entry["view"]
    selected = entry.get("selected_flight") or status.get("selected_flight")
    live = status.get("live")
    if not isinstance(live, dict) or not isinstance(selected, dict) or not selected.get("id") or live.get("flight_id") != selected["id"]:
        live = None
    if live:
        try:
            if abs((now - parse_time(live.get("observed_at"))).total_seconds()) > 300:
                live = None
        except (ValueError, TypeError, OverflowError):
            live = None
    item = dict(entry["item"]) if isinstance(entry.get("item"), dict) else None
    image_data = item.pop("image_data", None) if item else None
    context = household_context(status, config, now)
    state = {**status.get("snapshot", {}), "now": now.isoformat(), "view": view,
             "selected_flight": selected, "live": live, "nearby": status.get("nearby", []),
             "nearby_outer": status.get("nearby_outer", []),
             "nearby_status": status.get("nearby_status"),
             "household_context": context,
             "presence": status.get("presence", {}),
             "kids": status.get("kids", {}),
             "dinner_options": status.get("dinner_options", {}),
             "dinner_page": entry.get("dinner_page", 0),
             "dinner_today_selected": status.get("dinner_today_selected", False),
             "timers": status.get("timers", []), "custody_outlook": status.get("custody_outlook", {}),
             "agenda_page": entry.get("agenda_page", 0),
             "chris_agenda": status.get("chris_agenda", {}) if view == "chris_agenda" else {},
             "visit_activity": status.get("visit_activity") if view == "visit_activity" else None,
             "shopping_list": status.get("shopping_list", {}),
             "flight_watches": status.get("flight_watches", []),
             "personal_tracking": status.get("personal_tracking", []),
             "weather": status.get("weather", {}),
             "operating_status": status.get("operating_status", {}),
             "operating_flight": status.get("operating_flight"),
             "operating_live": status.get("operating_live"),
             "operating_taxi": status.get("operating_taxi") if view == "flight_scene" else None,
             "operating_datalink": status.get("operating_datalink") if view == "flight_scene" else None,
             "operating_brief": status.get("operating_brief") if view == "flight_scene" else None,
             "backend_available": status.get("backend_available", True),
             "trip_weather": status.get("trip_weather", {}),
             "national_radar": status.get("national_radar", {}),
             "airport_alerts": status.get("airport_alerts", {}),
             "selected_weather_airport": item if view in {"trip_weather", "airport_today"} else None,
             "weather_page": entry.get("weather_page", 0),
             "trip_preview": entry.get("trip_preview", status.get("trip_preview", {})), "trip_page": entry.get("trip_page", 0),
             "personal_items": filter_personal_items(status.get("personal_items"), status, config, now),
             "selected_personal_item": item if view == "personal" else None,
             "selected_card": item if view in {"message", "inspiration", "health", "layover", "local_visit", "flight_watch", "personal_travel", "personal_tracking"} else None,
             "selected_layover": item if view == "layover" else None,
             "setup": (item or status.get("setup") or {}) if view == "setup" else None}
    if view == "buzz_board":
        state["active_layovers"] = status.get("layovers", [])
        state["recent_vps_arrival"] = status.get("recent_vps_arrival")
    if view == "civic_alert" and item:
        state["civic_alert"] = next((row for row in visible_civic_alerts(status, config, now)
                                     if row["id"] == item.get("id")), None)
    if view == "flight_brief":
        from .flight_context import build_flight_context
        state["flight_context"] = build_flight_context(status, config, now)
        state["brief_focus"] = status.get("brief_focus")
    if view == "home":
        from .home_actions import visible_actions

        state["home_actions"] = visible_actions(status, config, now)
    if view in HOME_BRIEFING_VIEWS or view == "guest_summary":
        for deadline in ("host_checkin_until", "public_briefing_fallback_until"):
            if deadline in status:
                state[deadline] = status[deadline]
    if view in HOME_BRIEFING_VIEWS:
        section = HOME_BRIEFING_VIEWS[view][0]
        briefing = status.get("home_briefing", {})
        state["home_briefing"] = {section: briefing[section]} if section in briefing else {}
        state["briefing_page"] = entry.get("briefing_page", 0)
    elif view == "guest_summary":
        briefing = home_briefing_sections(status, config, now)
        state["home_briefing"] = {section: briefing[section]
                                  for section in ("guest_ops", "guest_messages") if section in briefing}
        state["guest_ops_focus"] = status.get("guest_ops_focus")
    if view in {"personal", "message", "inspiration", "health", "layover", "local_visit", "flight_watch", "flight_status", "flight_brief", "trip_summary", "trip_map", "home", "setup", "custody_outlook", "today_activities", "operating_map", "trip_weather", "national_radar", "airport_alerts", "dinner_options"}:
        state["demo"] = False
    if view == "inspiration" and image_data and card_visible(view, item, context, config, now):
        artwork = decode_artwork(image_data)
        if artwork is not None:
            state["artwork_image"] = artwork
    if view == "personal" and item and item.get("kind") == "dinner" and image_data:
        artwork = decode_artwork(image_data)
        if artwork is not None:
            state["dinner_image"] = artwork
    return state


class RotationCursor:
    """Retain a stable slot key while eligible cards are inserted or removed."""
    def __init__(self, entries, now):
        self.index, self.key, self.started_at = 0, None, now
        self.hold_until = 0
        self.stopped_at = None
        self.following_arrival = False
        self._event_offset = 0
        self._event_exit = None
        self._preferred_column = None
        self.reconcile(entries, now)

    @staticmethod
    def _automatic_index(entries, start):
        for offset in range(len(entries)):
            index = (start + offset) % len(entries)
            if not entries[index].get("manual_only"):
                return index
        return 0

    def reconcile(self, entries, now, *, automatic=True):
        keys = [entry["key"] for entry in entries]
        if "home_events:1" not in keys:
            self._event_offset = 0
            self._event_exit = None
        if self.key in keys:
            self.index = keys.index(self.key)
        else:
            self._preferred_column = None
            self.index = self._automatic_index(entries, 0) if automatic else 0
            # A family watching a pinned replay can stay on the flight when
            # the next leg opens, and follow it back to eligible highlights.
            if not automatic and self.key in ("flight_scene", "day_reel"):
                replacement = "flight_scene" if self.key == "day_reel" else "day_reel"
                self.index = next((i for i, slot in enumerate(entries)
                                   if slot["key"] == replacement and not slot.get("manual_only")), self.index)
            self.started_at = now
            self.stopped_at = now if self.stopped_at is not None else None
            self.key = keys[self.index] if keys else None

    def select(self, entries, index, now):
        if entries:
            self._preferred_column = None
            self.index = index % len(entries)
            self.key, self.started_at = entries[self.index]["key"], now
            self.stopped_at = now if self.stopped_at is not None else None

    def find_buzz(self, entries, now):
        """Navigate within the current deck without enabling hidden cards or restarting a scene."""
        from .day_reel import KEY
        for key in ("flight_scene", KEY, "buzz_board"):
            for index, slot in enumerate(entries):
                if slot["key"] == key and not slot.get("manual_only"):
                    if self.key != key:
                        self.select(entries, index, now)
                    return True
        return False

    def _step(self, entries, index, now, *, back=False, timed=False):
        if not entries:
            return
        if self.key == "home_events:1" and not back:
            self._event_exit = "auto" if timed else "manual"
        self.select(entries, index, now)
        target = entries[self.index]
        if "event_slot" in target:
            # A normal lap advances by two. Back after a timed exit recalls
            # the exact last page. A manual Next/Back browses one more page.
            if self._event_exit:
                increment = int(self._event_exit == "manual") if back else 2
                self._event_offset = (self._event_offset + increment) % target["event_pages"]
            self._event_exit = None

    def advance(self, entries, now):
        self._step(entries, self.index + 1, now)

    def retreat(self, entries, now):
        self._step(entries, self.index - 1, now, back=True)

    def visible_deck(self, entries):
        """Use the same eligible slots for row navigation and the on-screen icons."""
        if not entries or self.stopped_at is not None or entries[self.index].get("manual_only"):
            return entries
        return [slot for slot in entries if not slot.get("manual_only")]

    def jump_row(self, entries, direction, now):
        deck = self.visible_deck(entries)
        if len(deck) < 2:
            return
        tray = icon_tray(len(deck), deck.index(entries[self.index]), deck_groups(deck))
        count = len(tray.starts)
        current, columns = tray.selected, tray.columns
        rows = (count + columns - 1) // columns
        if rows == 1:
            target = (current + direction) % count
            column = None
        else:
            row, column = divmod(current, columns)
            # Clamp to the last available slot on a short row, then recover
            # the intended column when navigating back to a longer row.
            if current == count - 1 and self._preferred_column is not None:
                column = self._preferred_column
            target = ((row + direction) % rows) * columns + column
            if target < count:
                column = None
            else:
                target = count - 1
        slot = tray.starts[target]
        if rows == 1 and direction < 0:
            # Previous on a single row enters the last card of a folded run.
            slot += tray.counts[target] - 1
        self._step(entries, entries.index(deck[slot]), now, back=direction < 0)
        self._preferred_column = column

    def tick(self, entries, now, automatic=True):
        stopped = not automatic or now < self.hold_until
        following = self.following_arrival and self.key == "flight_scene"
        self.reconcile(entries, now, automatic=not stopped)
        if stopped and self.stopped_at is None:
            self.stopped_at = now
        elif not stopped and self.stopped_at is not None:
            self.started_at += now - self.stopped_at
            self.stopped_at = None
        # Follow only a scene that survived this frame's eligibility checks.
        # Leave the animation clock running and the rest of the deck accessible.
        # A manual step away gets its full turn. Pause, delay and explicit
        # camera playback retain control until automatic rotation resumes.
        arrival = next((i for i, slot in enumerate(entries) if slot.get("arrival_hold")
                        and slot["key"] == "flight_scene"), None)
        expired = bool(entries) and now - self.started_at >= entries[self.index]["duration_seconds"]
        if arrival is None:
            self.following_arrival = False
            if following and not stopped:
                buzz = next((i for i, slot in enumerate(entries) if slot["key"] == "buzz_board"), None)
                if buzz is not None:
                    self.select(entries, buzz, now)
                    return entries[buzz]
        elif not stopped and (not self.following_arrival or following or expired):
            self.following_arrival = True
            if self.index != arrival:
                self.select(entries, arrival, now)
            return entries[arrival]
        if not stopped and expired:
            self._step(entries, self._automatic_index(entries, self.index + 1), now, timed=True)
        return self.current_entry(entries)

    def current_entry(self, entries):
        """Map a stable Local Events slot to its page on this pass."""
        if not entries:
            return None
        entry = entries[self.index]
        if "event_slot" in entry:
            page = (self._event_offset + entry["event_slot"]) % entry["event_pages"]
            return dict(entry, briefing_page=page)
        return entry

    def remaining(self, entry, now):
        if entry.get("arrival_hold"):
            return 1.0  # This turn ends on a flight event, not a timer.
        elapsed = max(0, (self.stopped_at if self.stopped_at is not None else now) - self.started_at)
        return max(0, min(1, 1 - elapsed / entry["duration_seconds"]))


def _featured_photos(entries, focus, wall_now):
    """Only rearrange already eligible slots. Keep the original deck for decode errors."""
    if not isinstance(focus, dict) or focus.get("mode") not in ("more", "only"):
        return entries
    try:
        if not 0 < (parse_time(focus["until"]) - wall_now).total_seconds() <= 86400:
            return entries
    except (KeyError, ValueError, TypeError, OverflowError, AttributeError):
        return entries
    album = [entry for entry in entries if entry["view"] == COUPLE_PHOTOS]
    if not album:
        return entries
    rest = [entry for entry in entries if entry["view"] != COUPLE_PHOTOS]
    if focus["mode"] == "only":
        return [dict(album[idx % len(album)], key=f"album-{idx}") for idx in range(2)]
    def block(slot):
        view = slot["view"]
        if view in {"buzz_board", "flight_scene"}:
            return "buzz"
        if view in {"home_headlines", "home_events"}:
            return "news"
        if (view in {"custody_outlook", "today_activities", "dinner_options"}
                or (view == "personal" and slot.get("item", {}).get("kind") == "dinner")):
            return "family"
        return None

    deck = []
    start = 0
    for i in range(0, len(rest), 3):
        # Move the photo ahead of a related run, never between its cards.
        cut = i
        current = block(rest[i])
        while current and cut > start and block(rest[cut - 1]) == current:
            cut -= 1
        if cut == start and deck:
            continue
        deck.extend(rest[start:cut])
        deck.append(dict(album[(i // 3) % len(album)], key=f"featured-{i}"))
        start = cut
    deck.extend(rest[start:])
    return deck or entries


def _select_rotation_entry(entries, cursor, photos, now, automatic, *, fallback=None, movies=None):
    # Decoder progress owns the end of a video turn. Wall-clock rotation
    # would cut off the last frames on slow starts and after a pause.
    if movies is not None and movies.active is not None and cursor.stopped_at is None:
        if any(e.get("family_video") and e["key"] == cursor.key for e in entries):
            cursor.started_at = now
    entry = cursor.tick(entries, now, automatic)
    if movies is not None:
        playing = movies.update(now, bool(entry.get("family_video")), cursor.stopped_at is not None)
        if entry.get("family_video"):
            photos.select(False)
            cursor.photo_key = None
            if playing:
                return entries, entry
            cursor.advance(entries, now)
            entry = cursor.current_entry(entries)
            if entry.get("family_video"):  # Only movie slots remain. Rebuild before choosing again.
                entries = [e for e in (fallback or entries) if not e.get("family_video")]
                entry = cursor.tick(entries, now, automatic)
    showing_photo = entry["view"] == COUPLE_PHOTOS
    if showing_photo and getattr(cursor, "photo_key", None) != entry["key"]:
        photos.select(False)
    cursor.photo_key = entry["key"] if showing_photo else None
    if photos.select(showing_photo) is None and showing_photo:
        entries = [slot for slot in (fallback or entries) if slot["view"] != COUPLE_PHOTOS]
        entry = cursor.tick(entries, now, automatic)
    return entries, entry


class AnalogNavigation:
    """One navigation step per horizontal stick excursion, per controller."""
    def __init__(self):
        self.held = {}

    def direction(self, instance, value):
        if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
            return 0
        if abs(value) <= .3:
            self.held.pop(instance, None)
            return 0
        if instance in self.held or abs(value) < .6:
            return 0
        direction = 1 if value > 0 else -1
        self.held[instance] = direction
        return direction

    def remove(self, instance):
        self.held.pop(instance, None)


ANIMATED_VIEWS = frozenset({
    "details", "map", "schedule", "trip_summary", "trip_map", "home",
    "flight_status", "personal", "local_visit",
})
CARD_EFFECTS = ("wipe_left", "wipe_right", "wipe_up", "wipe_down")
WEATHER_MOTION_VIEWS = frozenset({"weather", "airport_today", "trip_weather", "buzz_board"})
HEADER_MOTION_VIEWS = WEATHER_MOTION_VIEWS | {"home", "details", "schedule", "map", "trip_summary", "trip_map"}


def transition_signature(status, config, entries, backend_available, now=None):
    """Hash eligibility and card contents, retaining no private text or images.

    The signature is independent of the selected slot and moving clock/timer
    labels. Changes to settings, fresh presence, expired/changed cards or the
    eligible deck invalidate every old pixel, including same-key replacements.
    """
    def bounded(value):
        if isinstance(value, dict):
            return {key: (hashlib.sha256(item.encode()).hexdigest()
                          if key == "image_data" and isinstance(item, str) else bounded(item))
                    for key, item in value.items()}
        if isinstance(value, list):
            return [bounded(item) for item in value]
        return value
    safe = {key: value for key, value in status.items() if key not in {"timers", "shopping_list", "now", "home_actions"}}
    try:
        now = now or datetime.now(timezone.utc)
        from .home_actions import visible_actions
        from .render import _tz
        safe["home_actions"] = visible_actions(status, config, now) if backend_available else []
        local = now.astimezone(_tz(config))
        live = status.get("live")
        live_fresh = False
        if isinstance(live, dict):
            try:
                age = (now - parse_time(live.get("observed_at"))).total_seconds()
                live_fresh = 0 <= age <= 300
            except (ValueError, TypeError, OverflowError):
                pass
        # Weather/nearby/watch views never enter the frame cache. A live route
        # marker and dinner's snack phase still have exact per-frame cutoffs.
        temporal = (local.date().isoformat(), local.hour >= 17, live_fresh)
        payload = json.dumps(bounded([safe, config, entries, bool(backend_available), temporal]), sort_keys=True,
                             separators=(",", ":"), ensure_ascii=True, allow_nan=False)
        return hashlib.sha256(payload.encode()).digest() if len(payload) <= 8_000_000 else None
    except (ValueError, TypeError, RecursionError):
        return None


class CardTransition:
    """Short public/household card transitions with an explicit privacy guard.

    Messages, artwork, health, hotel, weather and nearby/watch cards never enter
    this cache. Their eligibility/freshness is handled by the current renderer.
    Every guard/eligibility change immediately forgets all prior image objects.
    Live timer/ticker layers are composed by the GUI after this class returns.
    """
    def __init__(self, duration=.25, chooser=None):
        self.duration = duration if isinstance(duration, (int, float)) and .05 <= duration <= 1 else .25
        self._choose = chooser or random.SystemRandom().choice
        self._seed = 0
        self.cancel()

    @property
    def active(self):
        return self._previous is not None

    def cancel(self):
        self._previous = self._last = None
        self._guard = self._key = self._effect = self._started = None

    @staticmethod
    def _copy(frame):
        image = frame.copy()
        image.info.clear()
        return image

    def render(self, frame, key, guard, now, *, view, enabled=True):
        from .transitions import compose
        if (not enabled or view not in ANIMATED_VIEWS or guard is None
                or isinstance(now, bool) or not isinstance(now, (int, float)) or not math.isfinite(now)):
            self.cancel()
            return frame
        if guard != self._guard:
            self.cancel()
            self._guard, self._key, self._last = guard, key, self._copy(frame)
            return frame
        if key != self._key:
            self._previous = self._last
            self._key, self._started = key, now
            choices = tuple(effect for effect in CARD_EFFECTS if effect != self._effect)
            self._effect, self._seed = self._choose(choices), self._seed + 1
        if self._previous is not None:
            elapsed = now - self._started
            if elapsed < 0:
                self.cancel()
                return frame
            duration = 2.0 if self._effect == "split_flap" else self.duration
            if elapsed >= duration:
                self._previous = None
            else:
                frame = compose(self._previous, frame, elapsed / duration, self._effect, seed=self._seed)
        self._last = self._copy(frame)
        return frame


def active_personal_items(status, config, now=None):
    """Filter again between polls so a card disappears at its exact end time."""
    if not config.get("personal_enabled", True):
        return []
    now = now or datetime.now(timezone.utc)
    from .personal import personal_card_visible
    result = []
    for item in status.get("personal_items", []):
        try:
            if item.get("cancelled") or item.get("kind") not in {"appointment", "dinner"}:
                continue
            if card_enabled("personal", config, item) and personal_card_visible(item, config, now):
                result.append(item)
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return result


def rotation_views(status, config, now=None):
    views = ["nearby", "schedule", "map", "details"] if config.get("nearby_enabled") and not (status.get("snapshot") or {}).get("demo") else ["details", "map", "schedule"]
    if active_personal_items(status, config, now):
        views.append("personal")
    return [view for view in views if card_enabled(view, config)]


def _sleep_window(config, now=None):
    """Identify this occurrence by local start day, even across midnight or DST."""
    if not config.get("sleep_enabled"):
        return None
    zone = ZoneInfo(config.get("timezone", "UTC"))
    now = (now or datetime.now(timezone.utc)).astimezone(zone)
    current = now.strftime("%H:%M")
    start, end = config["sleep_start"], config["sleep_end"]
    sleeping = start <= current < end if start <= end else current >= start or current < end
    if not sleeping:
        return None
    start_day = now.toordinal() - int(current < start)
    return (zone.key, start, end, start_day)


def is_sleeping(config, now=None):
    return _sleep_window(config, now) is not None


def _led_axis(cells, pixels, gap):
    pitch = pixels / cells
    if not gap or pitch < 2:
        return b"\xff" * pixels
    space = min(int(pitch) - 1, max(1, math.floor(pitch * gap + .5)))
    before, after = (space + 1) // 2, space // 2
    mask = bytearray(pixels)
    start = 0
    for index in range(1, cells + 1):
        # The nearest-neighbor boundary is ceil(index * pitch - 0.5).
        end = (2 * index * pixels + cells - 1) // (2 * cells)
        lit = end - start - space
        mask[start + before:end - after] = b"\xff" * lit
        start = end
    return bytes(mask)


@lru_cache(maxsize=4)
def _led_mask(frame_size, size, gap):
    columns = _led_axis(frame_size[0], size[0], gap)
    dark = bytes(size[0])
    rows = _led_axis(frame_size[1], size[1], gap)
    return Image.frombytes("L", size, b"".join(columns if row else dark for row in rows))


def led_image(frame, config, scale=4):
    """Export the same logical pixel layout with a portable LED treatment."""
    scale = max(1, min(int(scale), 8))
    return _present_frame(frame, config, (frame.width * scale, frame.height * scale))


def _render_led(frame, config, size):
    rgb = frame if frame.mode == "RGB" else frame.convert("RGB")
    out = rgb.resize(size, Image.Resampling.NEAREST)
    pitch = min(size[0] / frame.width, size[1] / frame.height)
    if config.get("led_effect", True) and pitch >= 2:
        gap = max(0, min(float(config.get("dot_gap", .22)), .65))
        if gap:
            mask = _led_mask(frame.size, size, round(gap, 4))
            out = Image.composite(out, Image.new("RGB", size), mask)
    return out


def backend_connection_refused(error):
    """Only a refused local connection proves that a backend needs starting."""
    if isinstance(error, urllib.error.HTTPError):
        return False
    if isinstance(error, urllib.error.URLError):
        error = error.reason
    return (isinstance(error, ConnectionRefusedError)
            or isinstance(error, OSError) and (error.errno == errno.ECONNREFUSED
                                               or getattr(error, "winerror", None) == 10061))


def transient_backend_error(error):
    # Authentication, HTTP failures and invalid JSON/data are not readiness
    # delays. Retrying them would conceal a setup or application error.
    if isinstance(error, urllib.error.HTTPError):
        return False
    if isinstance(error, urllib.error.URLError):
        error = error.reason
    return (isinstance(error, (TimeoutError, ConnectionError))
            or isinstance(error, OSError) and error.errno in {
                errno.ECONNREFUSED, errno.ETIMEDOUT, errno.ECONNRESET,
                errno.ECONNABORTED, errno.EPIPE})


def validate_startup_status(status):
    """Reject malformed local responses without printing their contents."""
    from . import __version__
    from .config import DEFAULTS, validate

    if (not isinstance(status, dict) or not isinstance(status.get("config"), dict)
            or not isinstance(status.get("snapshot"), dict)
            or not isinstance(status["snapshot"].get("flights"), list)):
        raise ValueError("The local display service returned invalid startup data.")
    config = status["config"]
    if not {"demo", "timezone", "card_seconds"} <= config.keys():
        raise ValueError("The local display service returned invalid startup settings.")
    try:
        for key, value in config.items():
            if key in DEFAULTS:
                validate(key, value)
    except (ValueError, TypeError, KeyError, OverflowError):
        raise ValueError("The local display service returned invalid startup settings.") from None
    if "version" in status and status["version"] != __version__:
        raise ValueError("The local display service is running a different release. Launch Flight Wall from Ports again.")
    return status


class BackendConnection:
    def __init__(self, data_dir, config):
        self.data_dir = Path(data_dir)
        self.port = config["control_port"]
        self.base = f"http://127.0.0.1:{self.port}"
        self.board_sleeping = None  # No heartbeat until the native board has drawn a frame.

    def uninitialized_without_backend(self, error):
        """A fresh install has no owner token until its first Runtime starts.

        Only that exact missing file plus an unused loopback port permits
        bootstrap. A missing token beside an existing listener needs repair;
        it must not regenerate authentication or start a competing backend.
        """
        token_path = self.data_dir / "control-token.txt"
        if (not isinstance(error, FileNotFoundError) or error.filename is None
                or Path(error.filename) != token_path or token_path.is_symlink()):
            return False
        try:
            # Do not listen or enable address reuse. This reserves then releases
            # the local endpoint without sending credentials or regenerating a
            # token while another service owns it. A subsequent bind race still
            # fails normally inside Runtime; no existing owner is stopped.
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                probe.bind(("127.0.0.1", self.port))
            return True
        except OSError:
            return False

    def request(self, path, patch=None, *, idle=False):
        token = (self.data_dir / "control-token.txt").read_text().strip()
        req = urllib.request.Request(self.base + "/api/v1/" + path,
                                     data=None if patch is None else json.dumps(patch).encode(),
                                     headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        if path == "display" and patch is None and type(self.board_sleeping) is bool:
            req.add_header("X-Flight-Wall-Board", "sleeping" if self.board_sleeping else "awake")
            if idle and self.board_sleeping:
                req.add_header("X-Flight-Wall-Idle", "1")
        # Never send a local control token to a proxy or a redirect.
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        with opener.open(req, timeout=2) as response:
            return json.load(response)

    def status(self):
        return self.request("display")

    def idle_status(self):
        return self.request("display", idle=True)

    def settings(self, patch):
        return self.request("settings", patch)

    def local_map_config(self):
        """Read only the native GUI's own private map point, never a web payload.

        Do not add the home pin to display/status/MCP JSON. Rendered map pixels
        are local presentation data and are not written back to disk.
        """
        from .config import validate
        try:
            saved = json.loads((self.data_dir / "config.json").read_text())
            return {key: validate(key, saved.get(key)) for key in ("home_latitude", "home_longitude")}
        except (OSError, ValueError, TypeError, AttributeError):
            return {}

    def local_radar_image(self, expected_sha256):
        """Read one fixed local public-radar cache, never a server-supplied path."""
        import re
        if not isinstance(expected_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
            return None
        try:
            path = self.data_dir / "national-radar.png"
            if path.is_symlink():
                return None
            with path.open("rb") as stream:
                raw = stream.read(4_000_001)
            if len(raw) > 4_000_000 or hashlib.sha256(raw).hexdigest() != expected_sha256:
                return None
            with Image.open(io.BytesIO(raw)) as source:
                if source.format != "PNG" or not 1 <= source.width <= 2048 or not 1 <= source.height <= 1024:
                    return None
                image = source.convert("RGB")
                image.info.clear()
                return image
        except (OSError, ValueError, TypeError, Image.DecompressionBombError):
            return None

    def local_radar_frame(self, expected_sha256, elapsed_seconds):
        """Read a bounded fixed APNG generation; never a remotely supplied path.

        Decoded public frames are cached only for this file generation. Atomic
        cache replacement invalidates the stat identity before another frame.
        """
        import re
        from .radar import MAX_ANIMATION_BYTES, decode_cached, frame_index
        if not isinstance(expected_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
            return None
        try:
            path = self.data_dir / "national-radar-loop.png"
            if path.is_symlink():
                return None
            def identity():
                stat = path.stat()
                return stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino, stat.st_size
            current = identity()
            if not 0 < current[-1] <= MAX_ANIMATION_BYTES:
                return None
            cached = getattr(self, "_radar_animation_cache", None)
            if cached is None or cached[:2] != (expected_sha256, current):
                with path.open("rb") as stream:
                    raw = stream.read(MAX_ANIMATION_BYTES + 1)
                if (len(raw) > MAX_ANIMATION_BYTES or hashlib.sha256(raw).hexdigest() != expected_sha256
                        or identity() != current or path.is_symlink()):
                    self._radar_animation_cache = None
                    return None
                frames, durations = decode_cached(raw)
                metadata = {"sha256": expected_sha256, "frame_count": len(frames), "durations_ms": durations,
                            "total_duration_ms": sum(durations), "observed_at": [None] * len(frames)}
                cached = self._radar_animation_cache = (expected_sha256, current, frames, metadata)
            index = frame_index(cached[3], elapsed_seconds)
            image = cached[2][index].copy()
            image.info.clear()
            return image, index, len(cached[2])
        except (OSError, ValueError, TypeError, KeyError, OverflowError, Image.DecompressionBombError, Image.DecompressionBombWarning):
            self._radar_animation_cache = None
            return None


def display_viewport(screen_size, frame_size=(512, 256), mode="fit"):
    """Map the complete logical canvas to the display without cropping."""
    width, height = screen_size
    if mode == "fill":
        return 0, 0, width, height
    frame_width, frame_height = frame_size
    common = math.gcd(frame_width, frame_height)
    unit_width, unit_height = frame_width // common, frame_height // common
    integer_scale = min(width // frame_width, height // frame_height)
    if mode == "integer" and integer_scale >= 1:
        dest_width, dest_height = frame_width * integer_scale, frame_height * integer_scale
    else:
        units = max(0, min(width // unit_width, height // unit_height))
        dest_width, dest_height = unit_width * units, unit_height * units
    return (width - dest_width) // 2, (height - dest_height) // 2, dest_width, dest_height


def _screen_viewport(screen_size, frame, config):
    if "quick_share" in frame.info:
        # Use the physical display, even when the 2:1 LED board is inset.
        return 0, 0, *screen_size
    mode = "fill" if config.get("display_fill_enabled") is True else config.get("display_scale_mode", "fit")
    return display_viewport(screen_size, frame.size, mode)


class TimerStripTransition:
    """A reversible ease driven by monotonic time, independent of timer expiry."""
    def __init__(self, active=False, duration=.4):
        self.origin = self.target = float(bool(active))
        self.started_at = None
        self.duration = duration

    def value(self, now, active):
        elapsed = self.duration if self.started_at is None else max(0.0, now - self.started_at)
        fraction = min(1.0, elapsed / self.duration)
        eased = fraction * fraction * (3 - 2 * fraction)
        current = self.origin + (self.target - self.origin) * eased
        target = float(bool(active))
        if target != self.target:
            self.origin, self.target, self.started_at = current, target, now
        return current


def attach_nearby_map(frame, state, config, connection, screen_size, now):
    """Attach a bounded presentation layer while keeping the board at 512x256.

    The map is drawn after the board LED pass.
    Private coordinates are read locally and never attached to frame metadata.
    """
    if (state.get("view") != "nearby" or not card_enabled("nearby", config)
            or config.get("demo") is True or state.get("demo", False) is not False
            or config.get("nearby_enabled") is not True):
        return frame
    box = (14, 56, 297, 149)
    image = None
    if config.get("nearby_detailed_map", True) is True:
        try:
            point = connection.local_map_config()
            from .nearby_map import render_map
            _, _, dest_w, dest_h = _screen_viewport(screen_size, frame, config)
            size = (max(256, min(2048, round(297 * dest_w / 512))),
                    max(128, min(1024, round(149 * dest_h / 256))))
            image = render_map({**config, **point}, size, rows=state.get("nearby", []), now=now)
        except (OSError, ValueError, TypeError, AttributeError, ImportError):
            pass
    if not isinstance(image, Image.Image):
        # Preserve the clear schematic while geography or its local point is unavailable.
        image = frame.crop((14, 56, 311, 205))
    frame.info["geographic_patch"] = (box, image)
    return frame


def attach_flight_context(frame, state, config, connection, screen_size, now):
    """Present public geography and radar in their logical card boxes."""
    if (state.get("view") not in {"operating_map", "national_radar"}
            or not card_enabled(state.get("view"), config)):
        return frame
    if (state.get("backend_available", True) is not True or config.get("demo") is True
            or state.get("demo", False) is not False):
        return frame
    try:
        radar = state["view"] == "national_radar"
        box = (14, 56, 484, 169) if radar else (14, 56, 297, 149)
        _, _, dest_w, dest_h = _screen_viewport(screen_size, frame, config)
        size = (max(256, min(2048, round(box[2] * dest_w / 512))),
                max(128, min(1024, round(box[3] * dest_h / 256))))
        if radar:
            from .flight_context_views import radar_ready
            meta = state.get("national_radar", {})
            image, index, count = None, None, None
            if radar_ready(state, config, now):
                animation = meta.get("animation")
                reader = getattr(connection, "local_radar_frame", None)
                if isinstance(animation, dict) and callable(reader):
                    value = reader(animation.get("sha256"), time.monotonic())
                    if (isinstance(value, tuple) and len(value) == 3 and isinstance(value[0], Image.Image)
                            and type(value[1]) is int and value[2] == animation.get("frame_count") and 0 <= value[1] < value[2]):
                        image, index, count = value
                if image is None:
                    image = connection.local_radar_image(meta.get("image_sha256"))
            if image is not None:
                if meta.get("home_marker_eligible") is True:
                    from .radar import mark_home
                    point = connection.local_map_config()
                    image = mark_home(image, meta.get("scope"), point.get("home_latitude"), point.get("home_longitude"))
                from PIL import ImageOps
                image = ImageOps.contain(image, size, Image.Resampling.LANCZOS)
                panel = Image.new("RGB", size, (5, 15, 21))
                panel.paste(image, ((size[0] - image.width) // 2, (size[1] - image.height) // 2))
                from .render import MUTED, WHITE, _text
                draw = ImageDraw.Draw(panel)
                scale = max(1, min(2, size[1] // 180))
                _text(draw, (8, 8), f"OBS {index + 1}/{count}" if index is not None and count > 1 else "STATIC NOAA", WHITE, scale)
                _text(draw, (8, 8 + 12 * scale), "UTC IN IMAGE", MUTED, scale)
                times = (meta.get("animation") or {}).get("observed_at", [])
                observed = times[index if index is not None else -1] if isinstance(times, list) and times else None
                if observed is not None:
                    from .radar import stamp
                    from .render import _tz
                    from .time_format import format_time
                    local = stamp(observed).astimezone(_tz(config))
                    _text(draw, (8, 8 + 28 * scale), "OBS " + local.strftime("%m/%d"), MUTED, scale)
                    _text(draw, (8, 8 + 40 * scale), format_time(local, include_zone=True), WHITE, scale)
                image = panel
        else:
            from .operating_map import render_map
            image = render_map(state.get("operating_flight"), state.get("operating_status"),
                               state.get("operating_live"), size, now,
                               enabled=config.get("flightaware_enabled") is True,
                               demo=False, backend_available=True)
        if isinstance(image, Image.Image):
            frame.info["geographic_patch"] = (box, image)
    except (OSError, ValueError, TypeError, AttributeError, ImportError):
        pass
    return frame


def geographic_patch(frame, viewport):
    """Translate a trusted local image patch into display pixels, with bounds."""
    return _presentation_layer(frame, viewport, "geographic_patch")


def attach_nearby_photos(frame, state, config, screen_size, now):
    """Keep aircraft photos aligned to the rows after LED composition."""
    frame.info.pop("aircraft_patches", None)
    if (state.get("view") != "nearby" or not card_enabled("nearby", config)
            or config.get("demo") is True or state.get("demo") is True
            or state.get("backend_available", True) is not True):
        return
    from .aircraft_icons import photo_panel, representative_photo
    from .extra_views import _aircraft_thumbnail_box, _aircraft_type, _nearby_outer_rows, _nearby_rows
    from .render import PANEL
    rows, radius = _nearby_rows(state, config, now)
    outer = _nearby_outer_rows(state, config, now, radius) if not rows else []
    if not (rows or outer):
        return
    _, _, target_w, target_h = _screen_viewport(screen_size, frame, config)
    viewport = (0, 0, target_w, target_h)
    patches = []
    for index, (_, row) in enumerate(outer or rows[:3]):
        code = _aircraft_type(row)
        photo = representative_photo(code)
        if photo is None:
            continue
        box = _aircraft_thumbnail_box(index, len(outer))
        projected = _project_layer(frame, viewport, (box, photo))
        if projected:
            _, (_, _, w, h) = projected
            size = (min(w, 480), min(h, 380))
            patches.append((box, photo_panel(code, size, PANEL)))
    if patches:
        frame.info["aircraft_patches"] = patches


def attach_dinner_photos(frame, state, config, screen_size, now):
    """Place bounded meal photography after the LED composition."""
    from PIL import ImageOps
    from .household_policy import dinner_options_visible
    from .render import _dinner_kids_allowed, _dinner_tiles, _selected_personal
    photos = []
    view = state.get("view")
    if view == "dinner_options" and dinner_options_visible(state, config, now):
        for _, box, option in _dinner_tiles(state):
            if option:
                photos.append((box, decode_artwork(option.get("image_data"))))
    elif view == "personal" and card_enabled(view, config, state.get("selected_personal_item")):
        item = _selected_personal(state, now, config)
        if (item and item.get("kind") == "dinner" and item.get("dinner_pending") is not True
                and _dinner_kids_allowed(state, config, now)):
            photos.append(((400, 81, 88, 88), state.get("dinner_image")))
    if not photos:
        return frame
    _, _, target_w, target_h = _screen_viewport(screen_size, frame, config)
    patches = []
    for box, photo in photos:
        if not isinstance(photo, Image.Image):
            continue
        size = (max(1, min(2048, round(box[2] * target_w / 512))),
                max(1, min(1024, round(box[3] * target_h / 256))))
        patches.append((box, ImageOps.fit(photo.convert("RGB"), size, method=Image.Resampling.LANCZOS)))
    frame.info["meal_patches"] = patches
    return frame


def attach_couple_photo(frame, state, config, deck, screen_size):
    """Fit the whole private picture into its card, after LEDs."""
    _, _, target_w, target_h = _screen_viewport(screen_size, frame, config)
    inset = (14, 54, 484, 170)
    pixel_w, pixel_h = (inset[2] * target_w / 512, inset[3] * target_h / 256)
    picture = deck.fit((max(1, min(3840, round(pixel_w))), max(1, min(2160, round(pixel_h)))))
    if picture is not None and pixel_w > 0 and pixel_h > 0:
        w = inset[2] * min(1, picture.width / pixel_w)
        h = inset[3] * min(1, picture.height / pixel_h)
        frame.info["couple_photo"] = ((inset[0] + (inset[2] - w) / 2, inset[1] + (inset[3] - h) / 2, w, h), picture)


def _presentation_layer(frame, viewport, name):
    return _project_layer(frame, viewport, frame.info.get(name))


def attach_guest_calendar(frame, state, config, screen_size, now):
    frame.info.pop("guest_calendar_patch", None)
    if state.get("view") != "guest_calendar":
        return
    from .host_calendar_view import BOOKING_GRID_BOX, calendar_page, draw_booking_grid

    selected = calendar_page(state, config, now)
    if selected is None:
        return
    day, rows, _, _ = selected
    box = BOOKING_GRID_BOX
    _, _, w, h = box
    _, _, dest_w, dest_h = _screen_viewport(screen_size, frame, config)
    if not dest_w or not dest_h:
        return
    size = (max(w, min(2048, round(box[2] * dest_w / 512))),
            max(h, min(1024, round(box[3] * dest_h / 256))))
    frame.info["guest_calendar_patch"] = (box, draw_booking_grid(day, rows, size))


def _project_layer(frame, viewport, value, max_size=(2048, 1024)):
    try:
        box, image = value
        left, top, width, height = box
        if (not isinstance(image, Image.Image) or image.mode != "RGB"
                or not 1 <= image.width <= max_size[0] or not 1 <= image.height <= max_size[1]
                or not all(isinstance(v, (float, int)) and math.isfinite(v) for v in box)
                or left < 0 or top < 0 or width <= 0 or height <= 0
                or left + width > frame.width or top + height > frame.height):
            return None
        vx, vy, vw, vh = viewport
        x1, y1 = round(vx + left / frame.width * vw), round(vy + top / frame.height * vh)
        x2, y2 = round(vx + (left + width) / frame.width * vw), round(vy + (top + height) / frame.height * vh)
        return (image, (x1, y1, x2 - x1, y2 - y1)) if x2 > x1 and y2 > y1 else None
    except (KeyError, ValueError, TypeError, AttributeError):
        return None


@lru_cache(maxsize=128)
def _shopping_glyph(char, stride, height, led, gap):
    glyph = Image.new("RGB", (6, 11), PANEL)
    _text(ImageDraw.Draw(glyph), (0, 2), char)
    return _render_led(glyph, {"led_effect": led, "dot_gap": gap}, (stride, height))


def _present_shopping_scroll(output, frame, config, *, ticker_top=SHOPPING_TICKER_TOP):
    scroll = frame.info.get("shopping_scroll")
    if scroll is None:
        return
    right, cycle, offset = scroll
    scale_x, scale_y = output.width / frame.width, output.height / frame.height
    left = round((15 + SHOPPING_TEXT_X) * scale_x)
    top = round(ticker_top * scale_y)
    width = round(right * scale_x) - left
    height = round((ticker_top + 11) * scale_y) - top
    if width <= 0 or height <= 0:
        return
    stride = max(1, round(6 * scale_x))
    # Move by physical pixels, keeping the shape and spacing of each dot fixed.
    step = int(offset * stride / 6) % (len(cycle) * stride)
    index, shift = divmod(step, stride)
    led, gap = config.get("led_effect", True), config.get("dot_gap", .22)
    strip = Image.new("RGB", (width, height), PANEL)
    for x in range(-shift, width, stride):
        glyph = _shopping_glyph(cycle[index], stride, height, led, gap)
        strip.paste(glyph, (x, 0))
        index = (index + 1) % len(cycle)
    output.paste(strip, (left, top))


def _share_rect(source, size):
    """Fit without cropping. Coordinates use the top left, including odd margins."""
    scale = min(size[0] / source.width, size[1] / source.height)
    width, height = (max(1, round(n * scale)) for n in source.size)
    return (size[0] - width) // 2, (size[1] - height) // 2, width, height


def _present_frame(frame, config, size):
    """Fit a temporary share to the TV, or draw the normal pixel-exact card."""
    viewport = (0, 0, *size)
    if "quick_share" in frame.info:
        output = Image.new("RGB", size)
        source = frame.info["quick_share"]
        if isinstance(source, Image.Image) and source.mode == "RGB" and min(source.size) > 0:
            left, top, width, height = _share_rect(source, size)
            if source.size != (width, height):
                quality = Image.Resampling.LANCZOS if frame.info.get("share_still") else Image.Resampling.BILINEAR
                source = source.resize((width, height), quality)
            output.paste(source, (left, top))
    else:
        output = _present_card(frame, config, size, viewport)
        present_icons(output, frame, size)
    for image, (x, y) in _alert_tiles(frame, config, viewport):
        output.paste(image, (x, y))
    if "quick_share" not in frame.info:
        _present_shopping_scroll(output, frame, config)
    return _dimmed(output, config)


def _present_card(frame, config, size, viewport):
    output = _render_led(frame, config, size)
    patch = geographic_patch(frame, viewport)
    if patch:
        image, (x, y, width, height) = patch
        output.paste(image.resize((width, height), Image.Resampling.NEAREST), (x, y))
    for value in frame.info.get("aircraft_patches", [])[:10]:
        patch = _project_layer(frame, viewport, value)
        if patch:
            image, (x, y, width, height) = patch
            if image.size != (width, height):
                image = image.resize((width, height), Image.Resampling.LANCZOS)
            output.paste(image, (x, y))
    for value in frame.info.get("meal_patches", [])[:4]:
        patch = _project_layer(frame, viewport, value)
        if patch:
            image, (x, y, width, height) = patch
            output.paste(image.resize((width, height), Image.Resampling.LANCZOS), (x, y))
    calendar = _presentation_layer(frame, viewport, "guest_calendar_patch")
    if calendar:
        image, (x, y, width, height) = calendar
        if image.size != (width, height):
            image = image.resize((width, height), Image.Resampling.LANCZOS)
        output.paste(image, (x, y))
    photo = _project_layer(frame, viewport, frame.info.get("couple_photo"), max_size=(3840, 2160))
    if photo:
        image, (x, y, width, height) = photo
        if image.size != (width, height):
            image = image.resize((width, height), Image.Resampling.LANCZOS)
        output.paste(image, (x, y))
    camera_media = (_presentation_layer(frame, viewport, "camera_highlight_video")
                    or _presentation_layer(frame, viewport, "camera_highlight_thumbnail"))
    if camera_media:
        image, (x, y, width, height) = camera_media
        media_tile = ImageOps.pad(image, (width, height), method=Image.Resampling.BILINEAR, color=(0, 0, 0))
        output.paste(media_tile, (x, y))
    return output


def _alert_tiles(frame, config, viewport):
    overlays = list(frame.info.get("timer_tiles", [])[:5])
    if "echo_alert" in frame.info:
        overlays.append(frame.info["echo_alert"])
    if "call_badge" in frame.info:
        overlays.append(frame.info["call_badge"])
    for value in overlays:
        tile = _project_layer(frame, viewport, value)
        if tile:
            image, (x, y, width, height) = tile
            yield _render_led(image, config, (width, height)), (x, y)


def _dimmed(output, config):
    brightness = config.get("brightness", .7)
    return output if brightness == 1 else output.point([int(value * brightness) for value in range(256)] * 3)


def _scene_footer(frame, config, size, scene_height):
    """Render just the exposed LED band at the original full-board pixel pitch."""
    width, height = size
    if height % 8:
        # An irregular window size may split the crop on a physical pixel.
        return _present_frame(frame, config, size).crop((0, scene_height, width, height))
    # The last eighth starts on a whole pixel at 720p, 1080p and 2160p.
    top = frame.height * 7 // 8
    strip = frame.crop((0, top, frame.width, frame.height))
    output = _render_led(strip, config, (width, height // 8))
    present_icons(output, frame, size, crop_top=height * 7 // 8)
    _present_shopping_scroll(output, strip, config, ticker_top=SHOPPING_TICKER_TOP - top)
    return _dimmed(output.crop((0, scene_height - height * 7 // 8, width, output.height)), config)


class DisplayScreen:
    _share_texture = _uploaded = _last_motion = None
    _share_gl_failed = False

    def __init__(self, pygame, size, fullscreen):
        self.pygame = pygame
        self.gl = None
        self.flight_renderer = None
        self.scene_unavailable = False
        self._shared_still = None
        flags = pygame.FULLSCREEN if fullscreen else pygame.RESIZABLE
        try:
            from OpenGL import GL
            pygame.display.gl_set_attribute(pygame.GL_CONTEXT_MAJOR_VERSION, 2)
            pygame.display.gl_set_attribute(pygame.GL_CONTEXT_MINOR_VERSION, 1)
            pygame.display.gl_set_attribute(pygame.GL_DEPTH_SIZE, 24)
            self.screen = pygame.display.set_mode(size, flags | pygame.OPENGL | pygame.DOUBLEBUF)
            self.texture = GL.glGenTextures(1)
            GL.glBindTexture(GL.GL_TEXTURE_2D, self.texture)
            for axis in (GL.GL_TEXTURE_WRAP_S, GL.GL_TEXTURE_WRAP_T):
                GL.glTexParameteri(GL.GL_TEXTURE_2D, axis, GL.GL_CLAMP_TO_EDGE)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)
            self.gl = GL
        except Exception:
            self.screen = pygame.display.set_mode(size, flags)
        pygame.display.set_caption("Flight Wall")
        pygame.mouse.set_visible(False)

    def _blit_gl(self, output, left, bottom):
        """Copy a completed LED image to an exact physical pixel rectangle."""
        GL = self.gl
        GL.glViewport(left, bottom, *output.size)
        GL.glEnable(GL.GL_TEXTURE_2D)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self.texture)
        GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1)
        GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGB, *output.size, 0,
                        GL.GL_RGB, GL.GL_UNSIGNED_BYTE, output.tobytes())
        self._textured_quad()
        GL.glDisable(GL.GL_TEXTURE_2D)

    def _textured_quad(self):
        GL = self.gl
        GL.glBegin(GL.GL_QUADS)
        for uv, point in (((0, 1), (-1, -1)), ((1, 1), (1, -1)), ((1, 0), (1, 1)), ((0, 0), (-1, 1))):
            GL.glTexCoord2f(*uv)
            GL.glVertex2f(*point)
        GL.glEnd()

    def _forget_motion(self):
        texture, self._share_texture = self._share_texture, None
        self._uploaded = self._last_motion = None
        if texture is not None:
            self.gl.glDeleteTextures([texture])

    def blank(self):
        """Clear the full output directly, without expanding/uploading an LED frame."""
        self._forget_motion()
        self._shared_still = None
        if self.gl:
            self.gl.glClearColor(0, 0, 0, 1)
            self.gl.glClear(self.gl.GL_COLOR_BUFFER_BIT)
        else:
            self.screen.fill((0, 0, 0))
        self.pygame.display.flip()

    def _draw_motion(self, frame, config, size):
        """Scale moving RGB frames on the GPU. Never change the board's texture."""
        GL = self.gl
        source = frame.info["quick_share"]
        left, top, width, height = _share_rect(source, size)
        GL.glViewport(left, size[1] - top - height, width, height)
        GL.glEnable(GL.GL_TEXTURE_2D)
        try:
            if self._share_texture is None:
                self._share_texture = GL.glGenTextures(1)
                GL.glBindTexture(GL.GL_TEXTURE_2D, self._share_texture)
                for axis in (GL.GL_TEXTURE_WRAP_S, GL.GL_TEXTURE_WRAP_T):
                    GL.glTexParameteri(GL.GL_TEXTURE_2D, axis, GL.GL_CLAMP_TO_EDGE)
                for param in (GL.GL_TEXTURE_MIN_FILTER, GL.GL_TEXTURE_MAG_FILTER):
                    GL.glTexParameteri(GL.GL_TEXTURE_2D, param, GL.GL_LINEAR)
            else:
                GL.glBindTexture(GL.GL_TEXTURE_2D, self._share_texture)
            if source is not self._uploaded:
                GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1)
                if self._uploaded is None or self._uploaded.size != source.size:
                    GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGB, *source.size, 0,
                                    GL.GL_RGB, GL.GL_UNSIGNED_BYTE, source.tobytes())
                else:
                    GL.glTexSubImage2D(GL.GL_TEXTURE_2D, 0, 0, 0, *source.size,
                                       GL.GL_RGB, GL.GL_UNSIGNED_BYTE, source.tobytes())
                self._uploaded = source
            level = config.get("brightness", .7)
            GL.glColor3f(level, level, level)
            self._textured_quad()
        finally:
            GL.glColor3f(1., 1., 1.)
            GL.glDisable(GL.GL_TEXTURE_2D)
            GL.glBindTexture(GL.GL_TEXTURE_2D, self.texture)
        for image, (x, y) in _alert_tiles(frame, config, (0, 0, *size)):
            self._blit_gl(_dimmed(image, config), x, size[1] - y - image.height)

    def _draw_scene(self, frame, config, viewport):
        """Only this active slot may draw native geometry under the LED overlays."""
        x, bottom, width, height = viewport
        footer_top = 231
        scene_height = round(footer_top * height / frame.height)
        if (self.scene_unavailable or scene_height <= 0 or scene_height >= height
                or config.get("guest_mode") is not False or config.get("demo") is not False
                or (config.get("flightaware_enabled") is not True
                    and not frame.info["flight_scene"][0].get("history_replay"))
                or not all(card_enabled(view, config) for view in ("flight_scene", "buzz_board", "details"))):
            return False
        scene, elapsed = frame.info["flight_scene"]
        # Reserve the whole timer row during its reveal so the HUD doesn't
        # move every frame. The camera itself keeps the full viewport.
        reserve = 32 if frame.info.get("timer_tiles") else 0
        if "echo_alert" in frame.info:
            tile = _project_layer(frame, (0, 0, *frame.size), frame.info["echo_alert"])
            if tile:
                _, (_, top, _, tile_height) = tile
                reserve = max(reserve, top + tile_height)
        scene = dict(scene, top_reserved_fraction=reserve / footer_top)
        try:
            if self.flight_renderer is None:
                from .flight_scene import FlightSceneRenderer
                self.flight_renderer = FlightSceneRenderer()
            rect = (x, bottom + height - scene_height, width, scene_height)
            self.flight_renderer.draw(self.gl, scene, rect, elapsed, config.get("brightness", .7))
        except Exception:
            # Older drivers can reject scene programs. The renderer restores GL
            # state on failure. Show this frame's telemetry and skip future tries.
            self.scene_unavailable = True
            return False
        self._blit_gl(_scene_footer(frame, config, (width, height), scene_height), x, bottom)
        for image, (left, top) in _alert_tiles(frame, config, (0, 0, width, height)):
            self._blit_gl(_dimmed(image, config), x + left, bottom + height - top - image.height)
        return True

    def draw(self, frame, config):
        pygame = self.pygame
        width, height = self.screen.get_size()
        x, y, dest_w, dest_h = _screen_viewport((width, height), frame, config)
        # The receiver publishes immutable images. Avoid repeating even a
        # buffer swap for a stalled stream, but still honor an alert, resize
        # or dimmer change immediately and repaint exposed windows regularly.
        source = frame.info.get("quick_share")
        moving = (isinstance(source, Image.Image) and not frame.info.get("share_still")
                  and source.mode == "RGB" and min(*source.size, dest_w, dest_h) > 0)
        if moving:
            now = time.monotonic()
            state = (width, height, bool(self.gl), config.get("brightness"), config.get("led_effect"),
                     config.get("dot_gap"), frame.info.get("timer_tiles"), frame.info.get("echo_alert"),
                     frame.info.get("call_badge"))
            last = self._last_motion
            if last and last[0] is source and last[1] == state and now - last[2] < .5:
                return
            self._last_motion = source, state, now
        elif getattr(self, "_last_motion", None) is not None:
            self._forget_motion()
        # A photo can stay up indefinitely. Reuse precisely one completed
        # still, only while the very same pixels remain on screen. A new
        # slide, resize, dimmer change or alert invalidates it immediately.
        still = frame.info.get("quick_share") if frame.info.get("share_still") else None
        if still is None or not dest_w or not dest_h or frame.info.get("timer_tiles") or "echo_alert" in frame.info:
            self._shared_still = None
        else:
            cached = getattr(self, "_shared_still", None)
            if (cached is None or cached[0] is not still or cached[1] != config.get("brightness")
                    or cached[2].size != (dest_w, dest_h)):
                self._shared_still = (still, config.get("brightness"), _present_frame(frame, config, (dest_w, dest_h)))
        output = self._shared_still[2] if self._shared_still else None
        if self.gl:
            GL = self.gl
            GL.glClearColor(0, 0, 0, 1)
            GL.glClear(GL.GL_COLOR_BUFFER_BIT)
            if dest_w and dest_h:
                bottom = height - y - dest_h
                drawn = False
                if moving and not self._share_gl_failed:
                    try:
                        self._draw_motion(frame, config, (dest_w, dest_h))
                        drawn = True
                    except Exception:
                        # Keep the normal GL presenter and CPU composition on
                        # drivers unable to update a separate media texture.
                        self._share_gl_failed = True
                        self._forget_motion()
                elif "flight_scene" in frame.info:
                    drawn = self._draw_scene(frame, config, (x, bottom, dest_w, dest_h))
                if not drawn:
                    self._blit_gl(output or _present_frame(frame, config, (dest_w, dest_h)), x, bottom)
        else:
            self.screen.fill((0, 0, 0))
            if dest_w and dest_h:
                output = output or _present_frame(frame, config, (dest_w, dest_h))
                surface = pygame.image.frombytes(output.tobytes(), output.size, "RGB")
                self.screen.blit(surface, (x, y))
        pygame.display.flip()


def wait_for_startup_status(connection, pygame, screen, config, *, initial_status=None, timeout=15):
    """Wait for local data without freezing SDL or showing cached private cards.

    A cold service can be busy beyond one HTTP request's two-second limit.
    Keep only one request in flight, with a bounded overall wait. The daemon
    request may finish after Escape; its result is never presented afterward.
    """
    from .render import _text, CYAN, MUTED, PANEL

    if initial_status is not None:
        return validate_startup_status(initial_status)
    deadline = time.monotonic() + timeout
    retry_at = time.monotonic()
    pending = None
    clock = pygame.time.Clock()
    frame = Image.new("RGB", (512, 256), PANEL)
    draw = ImageDraw.Draw(frame)
    _text(draw, (32, 84), "STARTING FLIGHT WALL", CYAN)
    _text(draw, (32, 116), "WAITING FOR LOCAL SERVICE", MUTED)
    _text(draw, (32, 180), "ESC EXIT", MUTED)

    def request_status():
        ready, result = threading.Event(), []

        def read():
            try:
                result.append((True, connection.status()))
            except Exception as exc:
                result.append((False, exc))
            finally:
                ready.set()

        threading.Thread(target=read, name="flightwall-startup-status", daemon=True).start()
        return ready, result

    while True:
        now = time.monotonic()
        if now >= deadline:
            raise TimeoutError("The local display service did not become ready.")
        if pending is None and now >= retry_at:
            pending = request_status()
        # Fast ready responses do not consume the first display input event or
        # add a loading frame to the normal presentation/health sequence.
        if pending is not None and pending[0].wait(.01):
            succeeded, value = pending[1][0]
            if succeeded:
                return validate_startup_status(value)
            if not transient_backend_error(value):
                raise value
            pending = None
            retry_at = time.monotonic() + .1
        for event in pygame.event.get():
            if event.type == pygame.QUIT or event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                return None
        screen.draw(frame, config)
        clock.tick(30)


def report_display_activity(connection, view):
    """Best-effort local admin lease; no display data, settings or paid request."""
    try:
        connection.request("display-activity", {"view": view})
    except Exception:
        pass  # Missing activity expires closed at the backend.


def _echo_alert_tile(alert, timer_height, tz):
    from .render import AMBER, CYAN, PANEL, WHITE, _text

    _, kind, label, count, due = alert
    lines = textwrap.wrap(label, width=70) if label.casefold() != kind.casefold() else []
    width = 448
    tile = Image.new("RGB", (width, 23 + 12 * len(lines)), PANEL)
    draw = ImageDraw.Draw(tile)
    accent = AMBER if kind == "Alarm" else CYAN
    draw.rectangle((0, 0, width - 1, tile.height - 1), outline=accent)
    local = due.astimezone(tz)
    clock = local.strftime("%I:%M %p").lstrip("0")
    _text(draw, (10, 5), f"ALEXA {kind} / {local:%b %d} {clock}", accent)
    prompt = f"{count} PENDING / " if count > 1 else ""
    _text(draw, (width - 10, 5), prompt + "ENTER OR A TO CLEAR", WHITE, align="right")
    for index, line in enumerate(lines):
        _text(draw, (10, 19 + 12 * index), line, WHITE)
    return ((32, timer_height, width, tile.height), tile)


@lru_cache(maxsize=32)
def _call_badge(caller, incoming, state, playback_ok):
    """A bottom-edge LED tile, separate from the picture and top alert row."""
    from .render import AMBER, CYAN, GREEN, LINE, WHITE, _width

    waiting = state == "waiting"
    accent = (255, 102, 103) if state == "connected" else AMBER if waiting or state == "starting" else CYAN
    label = caller.upper() + (" CALLING" if incoming else " LIVE")
    if not playback_ok:
        label += " / NO AUDIO"
    status = {"connected": "TV CAMERA + MIC LIVE", "starting": "TV CAMERA + MIC STARTING",
              "unavailable": "TV CAMERA + MIC UNAVAILABLE", "declined": "TV CAMERA + MIC DECLINED"}.get(
                  state, "TV CAMERA + MIC OFF")
    width = max(358 if waiting else 0, 110 + _width(label) + _width(status))
    height = 36 if waiting else 17
    tile = Image.new("RGB", (width, height), PANEL)
    draw = ImageDraw.Draw(tile)
    draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=3, outline=accent)
    # A pixel camera glyph, then the two independent call directions.
    draw.rectangle((6, 5, 13, 11), fill=CYAN)
    draw.polygon([(15, 7), (18, 5), (18, 11), (15, 9)], fill=CYAN)
    _text(draw, (24, 5), label, WHITE)
    left = 31 + _width(label)
    draw.line((left, 4, left, 12), fill=LINE)
    if state == "connected":
        draw.ellipse((left + 6, 5, left + 12, 11), fill=accent)
        left += 10
    _text(draw, (left + 7, 5), status, accent)
    _text(draw, (width - 7, 5), "ESC END", WHITE, align="right")
    if waiting:
        draw.line((6, 16, width - 7, 16), fill=LINE)
        _text(draw, (7, 22), f"SHARE TV CAMERA + MIC WITH {caller.upper()}?", AMBER)
        for key, action, x, color in (("Y", "ALLOW", width - 132, GREEN), ("N", "DECLINE", width - 74, WHITE)):
            draw.rounded_rectangle((x, 19, x + 12, 31), radius=2, outline=color)
            _text(draw, (x + 4, 22), key, color)
            _text(draw, (x + 17, 22), action, color)
    return (((BASE_SIZE[0] - width) // 2, BASE_SIZE[1] - height - 8, width, height), tile)


def _answer_keys_clear(pygame):
    """Arm only after the question reached the TV and no older press is queued."""
    try:
        if pygame.event.peek(pygame.KEYDOWN, pump=True):
            return False
        held = pygame.key.get_pressed()
        return not (held[pygame.K_y] or held[pygame.K_n])
    except pygame.error:
        return False


def run_gui(connection, *, windowed=False, max_frames=None, on_healthy=None,
            initial_status=None, startup_config=None):
    import pygame
    from .render import _text, PANEL, CYAN, WHITE, AMBER, MUTED
    from .share_power import LivePower
    from .share_viewer import ShareViewer

    pygame.display.init()
    pygame.joystick.init()
    # Keep handles alive; their destruction can close SDL's joystick device.
    joysticks = {}
    for i in range(pygame.joystick.get_count()):
        joystick = pygame.joystick.Joystick(i)
        joystick.init()
        joysticks[joystick.get_instance_id()] = joystick
    try:
        from .config import DEFAULTS
        screen = DisplayScreen(pygame, (1280, 720) if windowed else (0, 0), not windowed)
        status = wait_for_startup_status(connection, pygame, screen, startup_config or DEFAULTS,
                                         initial_status=initial_status)
        if status is None:
            pygame.quit()
            return {"frames": 0, "opengl": bool(screen.gl), "shader": False}
    except BaseException:
        pygame.quit()
        raise
    config = dict(status["config"])
    initial_now = datetime.now(timezone.utc)
    from .rotation_grants import FlightWake
    wake_root = getattr(connection, "data_dir", None)
    early = FlightWake(Path(wake_root) if isinstance(wake_root, (str, Path)) else None)
    status["_family_rotation"] = camera_rotation.load(wake_root)
    if is_sleeping(config, initial_now) and not early.active(status, config, initial_now):
        initial_status, entries = {}, []
    else:
        initial_status = fresh_household_status(status, config, initial_now)
        entries = build_rotation(initial_status, config, initial_now)
    cursor = RotationCursor(entries, time.monotonic())
    card_transition = CardTransition()
    logo_key, logo_started = None, 0.0
    deck_top = 0
    analog_navigation = AnalogNavigation()
    couple_photos = LocalPhotoDeck(getattr(connection, "data_dir", None))
    movies = FamilyVideos(getattr(connection, "data_dir", None))
    notes = NotePlayer(getattr(connection, "data_dir", None))
    dismiss_held = False
    dismiss_ready = None
    highlights = CameraHighlights(getattr(connection, "data_dir", None))
    manual_camera = False
    echo_timers = EchoTimers(getattr(connection, "data_dir", None))
    echo_alerts = EchoAlerts(getattr(connection, "data_dir", None))
    displayed_alert = None
    echo_shopping = EchoShopping(getattr(connection, "data_dir", None))
    automatic, settings_open, settings_row, help_open = True, False, 0, False
    settings_group = 0
    settings_rows = GROUPS[settings_group][1]
    last_fetch, frames = time.monotonic(), 0
    display_started_at = last_fetch
    activity_view, last_activity = "other", last_fetch
    last_agenda_ids, last_agenda_report = (), float("-inf")
    clock = pygame.time.Clock()
    running, error, backend_available = True, None, True
    guest_hide_latch = False
    timer_transition = TimerStripTransition(bool(visible_timers(initial_status, datetime.now(timezone.utc))))
    ticker_started_at = last_fetch
    ticker_names = tuple(shopping_ticker_names(initial_status))
    del initial_status
    camera_card_active = False
    taxi_replay = TaxiReplay()
    from .past_flights import PastFlights
    from .radio_playback import RadioPlayback
    from .airframes_listen import live_leg
    from .flight_history import flight_key
    replay_dir = getattr(connection, "data_dir", None)
    if not isinstance(replay_dir, (str, Path)):
        replay_dir = None
    past = PastFlights(replay_dir)
    from .day_reel import DayReel, KEY as reel_key
    reel = DayReel(replay_dir)
    radio = RadioPlayback(replay_dir)
    from .gate_show import family_name
    greeting_name = family_name(replay_dir)
    replay_tick = replay_seconds = 0.
    wake_window = None
    share = ShareViewer(connection)
    live_power = LivePower()
    shared_since = None
    active_call = False
    awake_call_id = None
    prompt = answered = None
    held_answers = set()
    parked = black = False
    repaint_events = (pygame.WINDOWEXPOSED, pygame.WINDOWSHOWN, pygame.WINDOWRESTORED,
                      pygame.WINDOWFOCUSGAINED, pygame.WINDOWSIZECHANGED, pygame.VIDEOEXPOSE)

    def window_focused():
        try:
            return bool(pygame.display.get_active() and pygame.key.get_focused())
        except Exception:
            return False

    def save_setting(name, value):
        nonlocal error, guest_hide_latch
        if name == "guest_mode" and value is True:
            # The physical hide button works even during a network failure.
            guest_hide_latch = True
            config[name] = True
            radio.stop()
        try:
            connection.settings({name: value})
            config[name] = value
            if name == "guest_mode" and value is False:
                guest_hide_latch = False
            error = None
        except Exception:
            error = "GUEST MODE ON / SETTING NOT SAVED" if name == "guest_mode" and value is True else "SETTING NOT SAVED / CONNECTION LOST"

    def change_setting(direction):
        nonlocal config, error
        if not settings_rows:
            return
        name = settings_rows[settings_row]
        value = next_value(config, name, direction)
        save_setting("card_seconds" if name.startswith("timing:") else name, value)

    def change_group(direction=1):
        nonlocal settings_group, settings_rows, settings_row
        settings_group = (settings_group + direction) % len(GROUPS)
        settings_rows, settings_row = GROUPS[settings_group][1], 0

    def draw_controls(frame):
        if error or config.get("guest_mode") is True:
            frame.info.pop("rotation_strip", None)
            frame.info.pop("rotation_counts", None)
        if settings_open or help_open:
            draw = ImageDraw.Draw(frame)
            draw.rectangle((36, 28, 476, 229), fill=PANEL, outline=CYAN)
            _text(draw, (52, 41), "FLIGHT WALL / " + ("SETTINGS" if settings_open else "CONTROLS"), CYAN)
            if settings_open:
                draw_options(draw, config, settings_group, settings_row, frame=frame, past=past)
            else:
                for i, line in enumerate((
                    "LEFT/RIGHT BACK/NEXT / TAB NEXT", "SPACE PAUSE / P HOLD 45 SEC",
                    "S SETTINGS / L LED EFFECT ON-OFF", "G HIDE MESSAGES & PRIVATE CARDS",
                    "R REFRESH CALENDAR / ESC EXIT", "GAMEPAD: D-PAD/STICK BACK/NEXT",
                    "A NEXT / B SETTINGS / SELECT EXIT", "C CAMERA / V ONE / A FROM HERE / B LIST",
                    "F FIND BUZZ / T TAXI REPLAY / W WAKE",
                )):
                    _text(draw, (52, 64 + 19 * i), line, CYAN if i == 8 else WHITE if i < 6 else MUTED)
        if error:
            draw = ImageDraw.Draw(frame)
            draw.rectangle((0, 233, 511, 255), fill=PANEL)
            _text(draw, (8, 241), error, AMBER, max_width=496)
        elif config.get("guest_mode") is True:
            draw = ImageDraw.Draw(frame)
            draw.rectangle((0, 233, 511, 255), fill=PANEL)
            _text(draw, (8, 241), "GUEST MODE / MESSAGES & PRIVATE CARDS HIDDEN", AMBER, max_width=496)

    def add_overlays(frame, state, now, wall_now, *, permitted):
        nonlocal displayed_alert
        mirrored_timers = echo_timers.visible(
            now, wall_now, permitted=permitted and config.get("timers_enabled") is True)
        if mirrored_timers:
            local_timers = state.get("timers")
            state["timers"] = [*(local_timers if isinstance(local_timers, list) else ()), *mirrored_timers]
        progress = timer_transition.value(now, bool(visible_timers(state, wall_now)))
        frame = compose_display_overlays(frame, state, wall_now, progress, presentation=True)
        pending = echo_alerts.visible(now, wall_now, permitted=permitted)
        displayed_alert = pending if not (settings_open or help_open or error) else None
        if displayed_alert:
            frame.info["echo_alert"] = _echo_alert_tile(
                displayed_alert, 34 if frame.info.get("timer_tiles") else 0, ZoneInfo(config.get("timezone", "UTC")))
        return frame, progress

    def frame_complete():
        nonlocal frames
        if hasattr(connection, "board_sleeping"):
            # Report the board underneath a call, including the local W override.
            # The next ordinary status poll carries this value without extra I/O.
            connection.board_sleeping = sleeping
        if frames == 0 and on_healthy:
            on_healthy()
        frames += 1
        return max_frames and frames >= max_frames

    def vertical_step(direction):
        if help_open:
            return
        if cursor.key == CAMERA_HIGHLIGHTS:
            if camera_card_active:
                camera_actions.append(pygame.K_DOWN if direction > 0 else pygame.K_UP)
        else:
            cursor.jump_row(entries, direction, time.monotonic())

    try:
        while running:
            camera_actions = []
            find_buzz = False
            find_camera = status.pop("watch_camera", False) is True
            taxi_requested = False
            wake_requested = False
            reply = None
            dismiss_note = None
            lost_focus = False
            for event in pygame.event.get():
                if event.type in repaint_events:
                    black = False
                if event.type in (pygame.WINDOWFOCUSLOST, pygame.WINDOWHIDDEN, pygame.WINDOWMINIMIZED):
                    lost_focus = True
                    held_answers.clear()  # The key-up may go to another window.
                    dismiss_held = False
                    dismiss_ready = None
                if notes.key and (lost_focus or event.type == pygame.QUIT
                                  or event.type == pygame.KEYDOWN and event.key in (
                                      pygame.K_ESCAPE, pygame.K_g, pygame.K_s, pygame.K_h, pygame.K_F1)
                                  or event.type == pygame.JOYBUTTONDOWN and event.button in {1, 2, 6, 8}):
                    notes.stop()
                if event.type in (pygame.KEYDOWN, pygame.KEYUP) and event.key == pygame.K_d:
                    # Delete only the exact note shown on the previous frame.
                    if (event.type == pygame.KEYDOWN and not dismiss_held and not getattr(event, "repeat", False)
                            and not getattr(event, "mod", 0) & (pygame.KMOD_CTRL | pygame.KMOD_ALT | pygame.KMOD_GUI)
                            and notes.key and notes.key == dismiss_ready == cursor.key and window_focused()):
                        dismiss_note = notes.key
                    dismiss_held = event.type == pygame.KEYDOWN
                    continue
                if active_call and (lost_focus or event.type == pygame.QUIT
                                    or event.type == pygame.KEYDOWN and event.key in (
                                        pygame.K_g, pygame.K_s, pygame.K_h, pygame.K_F1)
                                    or event.type == pygame.JOYBUTTONDOWN and event.button in {1, 2}):
                    # Release capture before potentially blocking settings or status I/O.
                    share.dismiss()
                    active_call = False
                    prompt = None
                if event.type in (pygame.KEYDOWN, pygame.KEYUP) and event.key in (pygame.K_y, pygame.K_n):
                    if event.type == pygame.KEYUP:
                        held_answers.discard(event.key)
                    else:
                        if reply is not None and (event.key == pygame.K_y) != reply:
                            prompt = reply = None  # Conflicting keys are not consent.
                        elif (prompt and not held_answers and not getattr(event, "repeat", False)
                              and not getattr(event, "mod", 0) & (pygame.KMOD_CTRL | pygame.KMOD_ALT | pygame.KMOD_GUI)):
                            reply = event.key == pygame.K_y
                        held_answers.add(event.key)
                    continue
                if (shared_since is None and not help_open and
                        (past.active or settings_open and settings_group == PAST_GROUP)
                        and not (event.type == pygame.KEYDOWN and event.key == pygame.K_g)
                        and past.handle(event, config, datetime.now(timezone.utc), time.monotonic())):
                    settings_open = not past.active
                    continue
                if event.type == pygame.QUIT:
                    running = False
                elif event.type == pygame.JOYDEVICEADDED:
                    joystick = pygame.joystick.Joystick(event.device_index)
                    joystick.init()
                    joysticks[joystick.get_instance_id()] = joystick
                elif event.type == pygame.JOYDEVICEREMOVED:
                    joystick = joysticks.pop(event.instance_id, None)
                    analog_navigation.remove(event.instance_id)
                    if joystick:
                        joystick.quit()
                elif event.type == pygame.JOYBUTTONDOWN:
                    if event.button in {6, 8}:
                        if shared_since is not None:
                            share.dismiss()
                        else:
                            running = False
                    elif event.button == 0 and displayed_alert and not (settings_open or help_open or config.get("guest_mode")):
                        echo_alerts.dismiss(displayed_alert)
                        displayed_alert = None
                    elif event.button in {1, 2}:
                        settings_open = not settings_open
                    elif shared_since is not None:
                        continue
                    elif settings_open:
                        change_group(-1 if event.button == 4 else 1)
                    else:
                        cursor.advance(entries, time.monotonic())
                elif event.type == pygame.JOYHATMOTION:
                    if shared_since is not None:
                        continue
                    if settings_open:
                        if event.value[1] and settings_rows:
                            settings_row = (settings_row - event.value[1]) % len(settings_rows)
                        if event.value[0]:
                            change_setting(event.value[0])
                    elif event.value[0]:
                        (cursor.advance if event.value[0] > 0 else cursor.retreat)(entries, time.monotonic())
                    elif event.value[1]:
                        vertical_step(-event.value[1])
                elif event.type == pygame.JOYAXISMOTION and event.axis == 0:
                    direction = analog_navigation.direction(getattr(event, "instance_id", getattr(event, "joy", 0)), event.value)
                    if direction and not settings_open and shared_since is None:
                        (cursor.advance if direction > 0 else cursor.retreat)(entries, time.monotonic())
                elif event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_ESCAPE:
                        if shared_since is not None:
                            share.dismiss()
                        elif settings_open or help_open:
                            settings_open = help_open = False
                        elif camera_card_active and highlights.active:
                            highlights.stop()
                        else:
                            running = False
                    elif event.key == pygame.K_RETURN and displayed_alert and not (settings_open or help_open or config.get("guest_mode")):
                        echo_alerts.dismiss(displayed_alert)
                        displayed_alert = None
                    elif event.key == pygame.K_s:
                        settings_open = not settings_open
                    elif event.key in {pygame.K_h, pygame.K_F1}:
                        help_open = not help_open
                    elif event.key == pygame.K_g:
                        save_setting("guest_mode", not config.get("guest_mode", False))
                    elif shared_since is not None:
                        continue  # Do not navigate or change playback on the hidden board.
                    elif event.key == pygame.K_w and not (settings_open or help_open):
                        wake_requested = True
                    elif event.key == pygame.K_f and not (settings_open or help_open or getattr(event, "repeat", False)):
                        find_buzz = True
                    elif event.key == pygame.K_c and not (settings_open or help_open or getattr(event, "repeat", False)):
                        find_camera = True
                    elif event.key == pygame.K_t and cursor.key == "flight_scene" and not (settings_open or help_open):
                        taxi_requested = True
                    elif event.key == pygame.K_SPACE:
                        automatic = not automatic
                        cursor.started_at = time.monotonic()
                        cursor.hold_until = 0
                        cursor.stopped_at = None
                    elif settings_open and event.key == pygame.K_p:
                        settings_group, settings_rows, settings_row = PAST_GROUP, (), 0
                    elif event.key == pygame.K_p:
                        automatic = True
                        cursor.hold_until = time.monotonic() + 45
                    elif event.key == pygame.K_TAB:
                        if settings_open:
                            change_group(-1 if getattr(event, "mod", 0) & pygame.KMOD_SHIFT else 1)
                        else:
                            cursor.advance(entries, time.monotonic())
                    elif pygame.K_1 <= event.key <= pygame.K_5:
                        chosen = event.key - pygame.K_1
                        if chosen < len(entries):
                            cursor.select(entries, chosen, time.monotonic())
                            automatic = False
                    elif settings_open and event.key in {pygame.K_UP, pygame.K_DOWN}:
                        if settings_rows:
                            settings_row = (settings_row + (1 if event.key == pygame.K_DOWN else -1)) % len(settings_rows)
                    elif settings_open and event.key in {pygame.K_LEFT, pygame.K_RIGHT, pygame.K_RETURN}:
                        change_setting(-1 if event.key == pygame.K_LEFT else 1)
                    elif event.key in {pygame.K_UP, pygame.K_DOWN}:
                        vertical_step(1 if event.key == pygame.K_DOWN else -1)
                    elif (camera_card_active and not (settings_open or help_open)
                          and event.key in {pygame.K_PAGEUP, pygame.K_PAGEDOWN,
                                            pygame.K_v, pygame.K_a, pygame.K_b, pygame.K_r}):
                        camera_actions.append(event.key)
                    elif event.key in {pygame.K_LEFT, pygame.K_RIGHT}:
                        (cursor.advance if event.key == pygame.K_RIGHT else cursor.retreat)(entries, time.monotonic())
                    elif event.key == pygame.K_l:
                        save_setting("led_effect", not config["led_effect"])
                    elif event.key == pygame.K_r:
                        try:
                            connection.request("calendar/refresh", {})
                        except Exception:
                            error = "REFRESH NOT QUEUED / CONNECTION LOST"
            now = time.monotonic()
            playing_reel = cursor.key == reel_key and radio.broadcast.replaying is not None
            if (radio.listen or radio.broadcast.playing) and (not running or lost_focus or not window_focused() or settings_open
                                 or help_open or (cursor.key != "flight_scene" and not playing_reel) or guest_hide_latch):
                radio.stop()
            if notes.key and (cursor.key != notes.key or not window_focused()):
                notes.stop()  # Stop before a potentially blocking status request.
            poll_now = datetime.now(timezone.utc)
            idle_poll = (parked and not (active_call or wake_requested or wake_window or help_open or settings_open)
                         and is_sleeping(config, poll_now) and not early.due(config, poll_now))
            # A quiet heartbeat contains no cards. Never paint it or reuse a
            # pre-sleep snapshot on a local or scheduled wake.
            waking = status.get("idle_only") and not idle_poll
            if now - last_fetch >= 2 or (waking and backend_available):
                if active_call and not window_focused():
                    lost_focus = True
                    share.dismiss()
                try:
                    check = getattr(connection, "idle_status", None) if idle_poll else None
                    updated = (check or connection.status)()
                    if updated.get("idle_only"):
                        config.update(updated["config"])
                        if not is_sleeping(config, datetime.now(timezone.utc)):
                            updated = connection.status()
                    if not updated.get("idle_only"):
                        config = dict(updated["config"])
                        find_buzz |= updated.pop("watch_buzz", False) is True
                        find_camera |= updated.pop("watch_camera", False) is True
                        updated["_family_rotation"] = camera_rotation.load(wake_root)
                    status, error = updated, None
                    backend_available = True
                    if guest_hide_latch:
                        if config.get("guest_mode") is True:
                            guest_hide_latch = False
                        else:
                            config["guest_mode"] = True
                except Exception:
                    backend_available = False
                    error = "BACKEND OFFLINE / PRIVATE CARDS HIDDEN"
                last_fetch = now
            wall_now = datetime.now(timezone.utc)
            # This session can skip one active window. Never arm a future
            # night, persist the override, or change service polling policies.
            sleeping = is_sleeping(config, wall_now) and not (
                backend_available and early.active(status, config, wall_now))
            if not sleeping:
                wake_window = None
            elif wake_requested or wake_window is not None:
                sleep_window = _sleep_window(config, wall_now)
                if wake_requested or wake_window != sleep_window:
                    wake_window = sleep_window if wake_requested else None
                sleeping = wake_window is None
            if not sleeping and status.get("idle_only"):
                # A failed wake read retries at normal cadence and stays
                # black. A clock boundary during a poll is retried next tick.
                sleeping = True
            if sleeping:
                if not parked:
                    # Release all media, including paused decoders, before a
                    # possible overnight call. Never keep a transition frame.
                    card_transition.cancel()
                    notes.slots(now, wall_now, False)
                    highlights.update(now, wall_now, timezone.utc, permitted=False)
                    movies.slot(now, False, None, False)
                    couple_photos.refresh(now, False, None)
                    echo_shopping.add_to_ticker({}, now, wall_now, permitted=False)
                    echo_timers.visible(now, wall_now, permitted=False)
                    echo_alerts.visible(now, wall_now, permitted=False)
                    _decode_artwork_png.cache_clear()
                    camera_card_active = False
                    dismiss_ready = displayed_alert = logo_key = None
                    ticker_names = last_agenda_ids = ()
                    timer_transition = TimerStripTransition()
                    entries = []
                    cursor.reconcile(entries, now)
                    frame = state = entry = deck = original_entries = video = thumbnail = None
                # Only session metadata and the live privacy gates are needed.
                # Build the household context again before any card can return.
                current_status = {"quick_share": status.get("quick_share"), "demo": status.get("demo"),
                                  "snapshot": status.get("snapshot"),
                                  "backend_available": backend_available and status.get("backend_available", True) is True}
            else:
                black = False
                current_status = fresh_household_status(status, config, wall_now, backend_available=backend_available)
                if parked:
                    timer_transition = TimerStripTransition(bool(visible_timers(current_status, wall_now)))
            parked = sleeping
            private_display_ready = couple_photos_display_ready(current_status, config)
            if not private_display_ready or sleeping or error or not running:
                past.clear()
                radio.stop()
            elif settings_open and settings_group == PAST_GROUP:
                past.refresh(config, wall_now, now)
                past.radio_status = radio.status(now)
                past.radio_summary = (radio.summary(past.flights[past.selected].key, wall_now, now)
                                      if past.flights else "")
            if settings_open or help_open or lost_focus or not running:
                radio.stop()
                past.stop()
            share_allowed = private_display_ready and not (help_open or settings_open or error
                                                           or current_status.get("demo"))
            info = current_status.get("quick_share")
            info = info if isinstance(info, dict) else {}
            kind = info.get("kind")
            call = info.get("call") is True
            if call:
                # A new foreground call may interrupt a black screen. Never
                # carry a daytime call (or its consent) into scheduled sleep.
                share_allowed = (share_allowed and running and not lost_focus and kind == "live"
                                 and info.get("caller") in ("Chris", "Lisa") and type(info.get("talkback")) is bool
                                 and not info.get("preview") and (not sleeping or info.get("id") != awake_call_id)
                                 and window_focused())
            elif sleeping:
                share_allowed = False
            picture = share.frame(current_status, config, now, wall_now, allowed=share_allowed)
            radio_allowed = (running and max_frames is None and private_display_ready and backend_available
                             and not (sleeping or lost_focus or guest_hide_latch or settings_open or help_open
                                      or error or past.active or share.active or getattr(screen, "scene_unavailable", False))
                             and screen.gl and window_focused())
            if past.show_calls:
                if not (running and private_display_ready and backend_available and screen.gl
                        and max_frames is None and window_focused() and not (error or sleeping or lost_focus
                        or guest_hide_latch or help_open or share.active or getattr(screen, "scene_unavailable", False))):
                    past.stop()
            elif (settings_open and settings_group == PAST_GROUP and past.flights and running
                    and not (error or sleeping or lost_focus or guest_hide_latch or help_open or share.active)
                    and private_display_ready and backend_available and max_frames is None and window_focused()):
                past.review.check(past.flights[past.selected], wall_now)
            else:
                past.review.close()
            if not radio_allowed:
                radio.broadcast.close()
            active_call = call and share_allowed and share.active
            if active_call and not sleeping:
                awake_call_id = info["id"]
            if not active_call:
                prompt = answered = None
            if share_allowed and share.active:
                radio.stop()
                past.stop()
                black = False
                # This is an interruption, never a new slot. Skip deck rendering,
                # decoder activity, agenda receipts and nearby polling entirely.
                if shared_since is None:
                    notes.slots(now, wall_now, False)
                    dismiss_ready = None
                    shared_since = now
                    card_transition.cancel()
                    highlights.stop()
                    highlights.clear_thumbnail()
                    camera_card_active = False
                    if movies.active is not None:
                        movies.update(now, True, True)
                    if max_frames is None and activity_view != "other":
                        report_display_activity(connection, "other")
                    activity_view = "other"
                frame = Image.new("RGB", BASE_SIZE)
                if picture is None:
                    label = "CONNECTING TO " + info["caller"] if call else "OPENING QUICK SHARE"
                    _text(ImageDraw.Draw(frame), (256, 121), label, CYAN, 2, align="center")
                else:
                    frame.info.update(quick_share=picture, share_still=kind == "photo")
                if sleeping:
                    # A temporary call displays only its own media and badge.
                    displayed_alert, progress = None, 0
                else:
                    state = {"timers": current_status.get("timers", [])}
                    frame, progress = add_overlays(frame, state, now, wall_now, permitted=True)
                if active_call:
                    identity = info["id"], info["caller"]
                    waiting = (info.get("talkback") is True and picture is not None
                               and share.return_state == "waiting" and answered != identity)
                    # A local press belongs only to the prompt actually on-screen
                    # last frame. Never carry it across a pause or session swap.
                    if (waiting and reply is not None and prompt and prompt[0] == identity
                            and 0 <= time.monotonic() - prompt[1] < .75 and window_focused()):
                        share.answer(reply)
                        waiting = share.return_state == "waiting"
                        if not waiting:
                            answered = identity
                    mode = share.return_state
                    if mode == "waiting" and not waiting:
                        mode = "off"
                    frame.info["call_badge"] = _call_badge(info["caller"], picture is None, mode, share.playback_ok)
                screen.draw(frame, config)
                if active_call:
                    if (waiting and not held_answers
                            and (prompt and prompt[0] == identity or _answer_keys_clear(pygame))):
                        prompt = identity, time.monotonic()
                    else:
                        prompt = None
                live_power.update(running and kind == "live" and picture is not None and window_focused())
                if frame_complete():
                    break
                revealing = 0 < progress < 1 or progress != timer_transition.target
                # A fresh live frame wakes us immediately. Never add a full
                # tick after a vsync wait, or sleep through a new arrival.
                wait = getattr(share, "wait_for_frame", None)
                if kind == "live" and wait is not None:
                    wait(picture, max(0., 1 / 30 - (time.monotonic() - now)))
                else:
                    rate = 20 if kind == "video" else 12 if picture is None else 4
                    clock.tick(30 if revealing or kind == "live" else rate)
                continue
            if shared_since is not None:
                elapsed = now - shared_since
                cursor.started_at += elapsed
                if cursor.stopped_at is not None:
                    cursor.stopped_at += elapsed
                if cursor.hold_until > shared_since:
                    cursor.hold_until += elapsed
                if taxi_replay.started is not None:
                    taxi_replay.started += elapsed
                logo_started += elapsed
                ticker_started_at += elapsed
                shared_since = None
            if sleeping:
                live_power.update(False)
                if settings_open or help_open:
                    black = False
                    frame = Image.new("RGB", BASE_SIZE)
                    draw_controls(frame)
                    screen.draw(frame, config)
                elif not black:
                    if hasattr(screen, "blank"):
                        screen.blank()
                    else:
                        screen.draw(Image.new("RGB", BASE_SIZE), config)
                    frame = None
                    black = True
                if max_frames is None and activity_view != "other":
                    report_display_activity(connection, "other")
                activity_view = "other"
                if frame_complete():
                    break
                # Poll SDL and the two-second status heartbeat without
                # rebuilding the deck or swapping identical black buffers.
                clock.tick(8)
                continue
            if past.active and not window_focused():
                past.stop()
                radio.stop()
            if past.active:
                if radio.holding:
                    past.hold(now)
                recorded = past.scene(config, wall_now, now)
                if recorded:
                    # Replay is a local viewer, never a synthetic backend response.
                    # The household clock, sleep checks and alerts remain live.
                    if not replay_tick:
                        card_transition.cancel()
                        notes.stop()
                        highlights.stop()
                        highlights.clear_thumbnail()
                        movies.slot(now, False, None, False)
                        camera_card_active = False
                    elif not past.paused:
                        replay_seconds += max(0., now-replay_tick)
                    replay_tick = now
                    state = entry_render_state(current_status, config, {"view":"flight_scene"}, wall_now)
                    state.update(defer_display_overlays=True, scene_elapsed=replay_seconds)
                    if not config.get("motion_effects", True):
                        recorded["motion_disabled"] = True
                        state["scene_elapsed"] = 0.
                    if past.show_calls:
                        radio.stop()  # Only the explicit archive player owns HDMI.
                    elif screen.gl and not getattr(screen, "scene_unavailable", False):
                        radio.update(recorded, recorded["history_key"], wall_now, now, past.seek_serial)
                    else:
                        radio.stop()
                    recorded["camera_visit"] = past.seek_serial
                    frame = render_frame(state, config, replay_scene=recorded)
                    frame, _ = add_overlays(frame, state, now, wall_now, permitted=True)
                    live_power.update(bool(screen.gl and not past.paused and not recorded.get("motion_disabled")
                                           and "flight_scene" in frame.info and not getattr(screen, "scene_unavailable", False)))
                    screen.draw(frame, config)
                    if frame_complete():
                        break
                    clock.tick(30 if screen.gl and not past.paused else 8)
                    continue
                settings_open = True
            if replay_tick:
                radio.stop()
                replay_tick = replay_seconds = 0.
                cursor.started_at = now
                logo_key = None
            static_hours = config.get("static_card_hours", 0)
            note_allowed = share_allowed and not sleeping and running and not lost_focus and window_focused()
            if note_allowed and dismiss_note and dismiss_note == notes.key == cursor.key:
                if automatic and cursor.stopped_at is None:
                    cursor.select(entries, cursor._automatic_index(entries, cursor.index + 1), now)
                else:
                    cursor.advance(entries, now)
                notes.dismiss()
            entries = build_rotation(current_status, config, wall_now,
                                     static_cards_open=not static_hours or now - display_started_at < static_hours * 3600)
            if cursor.key != reel_key or not radio_allowed or any(e["view"] == "flight_scene" for e in entries):
                radio.broadcast.observe(current_status, config, wall_now, now,
                                        radio_allowed and any(e["key"] == "flight_scene" for e in entries))
            note_slots = notes.slots(now, wall_now, note_allowed)
            if note_slots:
                # Leave priority aircraft, paired scenes and the home summary together.
                leading = {"setup", "details", "map", "operating_map", "schedule", "home", "buzz_board",
                           "flight_scene"}
                insert = next((i for i, slot in enumerate(entries) if slot["view"] not in leading), len(entries))
                entries = entries[:insert] + note_slots + entries[insert:]
            photos_permitted = not (settings_open or help_open or sleeping) and private_display_ready
            zone = ZoneInfo(config.get("timezone", "UTC"))
            photo_day = wall_now.astimezone(zone).date() if photos_permitted else None
            if (radio_allowed and photo_day and (current_status.get("snapshot") or {}).get("demo") is False
                    and not any(slot["view"] == "flight_scene" for slot in entries)
                    and reel.available(config, wall_now, photo_day)):
                # Keep highlights next to the family flight card, even in the afternoon deck.
                insert = next((i+1 for i, slot in enumerate(entries) if slot["key"] == "buzz_board"), 1)
                entries = [*entries[:insert], {"view":"flight_scene", "key":reel_key, "duration_seconds":30},
                           *entries[insert:]]
            album_presence = couple_photos_eligible(current_status, config)
            if couple_photos.refresh(now, photos_permitted, photo_day, presence_eligible=album_presence):
                entries = [*entries, {"key": COUPLE_PHOTOS, "view": COUPLE_PHOTOS,
                                      "duration_seconds": config.get("rotation_seconds", 15)}]
            movie = movies.slot(now, photos_permitted and not error, photo_day, album_presence)
            if movie:
                entries = [*entries, movie]
            # The visible selection may change if the index refreshes before A is handled.
            playlist_start_id = None
            if camera_actions and camera_actions[0] == pygame.K_a and highlights.rows:
                playlist_start_id = highlights.rows[highlights.selected][2]
            # A deliberate visit lasts only while this card stays selected. A
            # regular turn already playing at the afternoon boundary still closes.
            find_camera = bool(find_camera and note_allowed and not notes.job and not info)
            manual_camera = find_camera or (manual_camera and camera_card_active and cursor.key == CAMERA_HIGHLIGHTS)
            family_hours = family_focus_active(current_status, config, wall_now)
            skip_camera = family_hours and not camera_rotation.includes(
                current_status.get("_family_rotation"), wall_now.astimezone(zone).date().isoformat(), cameras=True)
            camera_allowed = (private_display_ready and not sleeping and not error
                              and (not skip_camera or manual_camera))
            if highlights.update(now, wall_now, zone, permitted=camera_allowed,
                                 activity_enabled=(config.get("camera_activity_enabled") is True and
                                                   config.get("camera_group_count_enabled") is True)):
                entries = [*entries, {"key": CAMERA_HIGHLIGHTS, "view": CAMERA_HIGHLIGHTS,
                                      "manual_only": skip_camera,
                                      "duration_seconds": 45 if manual_camera else config.get("rotation_seconds", 15)}]
            else:
                manual_camera = False
            original_entries = entries
            if photos_permitted and not highlights.active and not manual_camera:
                entries = _featured_photos(entries, current_status.get("photo_focus"), wall_now)
            if find_camera and manual_camera:
                cursor.select(entries, len(entries) - 1, now)
            camera_controls = (camera_allowed and cursor.key == CAMERA_HIGHLIGHTS
                               and not (settings_open or help_open))
            if camera_controls and highlights.sample is not None:
                for action in camera_actions:
                    if action == pygame.K_v:
                        highlights.toggle_playback(now, wall_now)
                    elif action == pygame.K_a:
                        highlights.toggle_playlist(now, wall_now, selected_id=playlist_start_id)
                        playlist_start_id = None
                    else:
                        if action == pygame.K_r:
                            highlights.toggle_reel(wall_now)
                        elif action == pygame.K_b:
                            highlights.toggle_all(wall_now)
                        elif action in {pygame.K_PAGEUP, pygame.K_PAGEDOWN}:
                            highlights.move_page(1 if action == pygame.K_PAGEDOWN else -1)
                        else:
                            highlights.move(1 if action == pygame.K_DOWN else -1)
                        if automatic:
                            cursor.hold_until = now + 45
            else:
                highlights.stop()
            if notes.job and cursor.key == notes.key and cursor.stopped_at is None:
                # Decoder completion, not a slow process start, ends this turn.
                # Keep automatic arrival priority and manual controls intact.
                cursor.started_at = now
            finishing_clip = ((cursor.key == "flight_scene" and radio.holding)
                              or (cursor.key == reel_key and radio.broadcast.replaying is not None))
            if (find_buzz and note_allowed and private_display_ready and not error
                    and not (settings_open or help_open or highlights.active or notes.job or finishing_clip)):
                cursor.find_buzz(entries, now)
            entries, entry = _select_rotation_entry(entries, cursor, couple_photos, now,
                                                    automatic and not highlights.active and not finishing_clip,
                                                    fallback=original_entries,
                                                    movies=movies)
            notes.update(entry, cursor.stopped_at is not None)
            if notes.key and notes.status in ("failed", "finished") and cursor.stopped_at is None:
                hold = 3 if notes.status == "failed" else .8
                cursor.started_at = min(cursor.started_at, now - entry["duration_seconds"] + hold)
            showing_movie = entry.get("family_video", False)
            show_couple_photo = entry["view"] == COUPLE_PHOTOS and not showing_movie
            camera_card_active = entry["view"] == CAMERA_HIGHLIGHTS
            video = highlights.video_frame(now, wall_now) if camera_card_active and camera_controls else None
            thumbnail = highlights.thumbnail_frame(now, wall_now, visible=camera_card_active and photos_permitted and not error)
            state = entry_render_state(current_status, config, entry, wall_now)
            if entry["view"] == "buzz_board":
                state["buzz_shortcut"] = ("F  WATCH IN 3D" if any(e["key"] == "flight_scene" for e in entries)
                                          else "F  WATCH REPLAY" if any(e["key"] == reel_key for e in entries)
                                          else None)
            if camera_card_active:
                state["camera_highlights"] = highlights.view(zone) | {"playing": video is not None}
            # Entries have already passed per-frame presence/privacy gates.
            # Priority repeats and individual trip pages are real deck slots.
            deck = cursor.visible_deck(entries)
            state["deck_count"] = len(deck)
            state["deck_index"] = next(i for i, slot in enumerate(deck) if slot["key"] == entry["key"])
            state["deck_groups"] = deck_groups(deck)
            tray = icon_tray(len(deck), state["deck_index"], state["deck_groups"])
            deck_top = tray.top_row(deck_top)
            state["deck_top"] = deck_top
            state["card_remaining"] = cursor.remaining(entry, now)
            if showing_movie:
                state["family_video"] = movies.label()
                if movies.picture is None:
                    state["movie_wait"] = "PAUSED" if cursor.stopped_at is not None else "LOADING VIDEO"
                state["card_remaining"] = (movies.end - movies.position) / (movies.end - movies.start)
            state["rotation_paused"] = not automatic
            state["rotation_hold_seconds"] = max(0, math.ceil(cursor.hold_until - now))
            state["defer_display_overlays"] = True
            animations_allowed = (config.get("motion_effects", True) is True
                                  and not (settings_open or help_open or sleeping or error
                                           or config.get("guest_mode") is True or not backend_available))
            taxi_replay.update(state, entry, now, requested=taxi_requested,
                               visible=animations_allowed, automatic=automatic and now >= cursor.hold_until)
            weather_motion = animations_allowed and state["view"] in WEATHER_MOTION_VIEWS
            state["deck_phase"] = int(now * 8) % 24 if animations_allowed else None
            if weather_motion:
                state["weather_motion_tick"] = int(now * 8)
            if not animations_allowed:
                logo_key = None
            elif entry["key"] != logo_key:
                logo_key, logo_started = entry["key"], now
            entry_sweep = animations_allowed and 0 <= now - logo_started < .5
            if entry_sweep:
                state["deck_step"] = int((now - logo_started) * 10)
                if state["view"] in HEADER_MOTION_VIEWS:
                    state["card_entry_logo_step"] = state["deck_step"]
            if (state["view"] == "flight_scene" and screen.gl and backend_available
                    and not (settings_open or help_open or sleeping or error or config.get("guest_mode"))):
                state["scene_elapsed"] = max(0., now - logo_started) if animations_allowed else 0.
            if entry["key"] == reel_key:
                recorded = reel.scene(logo_started, now-logo_started, config)
                if recorded and greeting_name:
                    recorded["holiday_family"] = greeting_name
                frame = render_frame(state, config, replay_scene=recorded)
            else:
                frame = notes.render(state, wall_now, zone) if entry["view"] == FAMILY_NOTE else render_frame(state, config)
            if "flight_scene" in frame.info:
                frame.info["flight_scene"][0]["camera_visit"] = int(logo_started*1000)
            if showing_movie and movies.picture is not None:
                # Same aspect-preserving full-resolution presentation in GL and software.
                frame.info["camera_highlight_video"] = ((14, 54, 484, 170), movies.picture)
            elif video is not None:
                frame.info["camera_highlight_video"] = (VIDEO_BOX, video)
            elif thumbnail is not None:
                frame.info["camera_highlight_thumbnail"] = (THUMB_BOX, thumbnail)
            agenda_shown_ids = tuple(frame.info.pop("agenda_shown_ids", ()))
            focused = window_focused()
            visible_nearby = (state["view"] == "nearby" and focused and backend_available
                              and not (settings_open or help_open or sleeping or error)
                              and config.get("nearby_enabled") is True and card_enabled("nearby", config))
            desired_activity = "other"
            if visible_nearby:
                desired_activity = "nearby-paused" if not automatic or now < cursor.hold_until else "nearby"
            if max_frames is None and (
                    desired_activity != activity_view or (desired_activity != "other" and now - last_activity >= 2)):
                report_display_activity(connection, desired_activity)
                last_activity = now
            activity_view = desired_activity
            guard = (transition_signature(current_status, config, entries, backend_available, wall_now)
                     if animations_allowed and state["view"] in ANIMATED_VIEWS else None)
            frame = card_transition.render(frame, entry["key"], guard, now, view=state["view"], enabled=animations_allowed)
            if (entry["key"] == reel_key and radio_allowed and focused and not card_transition.active
                    and "flight_scene" in frame.info and "reel_start" in frame.info["flight_scene"][0]):
                radio.broadcast.replay(frame.info["flight_scene"][0], wall_now)
            elif (entry["key"] != reel_key and "flight_scene" in frame.info and screen.gl and focused and private_display_ready
                    and running and backend_available
                    and not (sleeping or lost_focus or guest_hide_latch or settings_open or help_open or error or card_transition.active
                             or getattr(screen, "scene_unavailable", False))):
                scene = frame.info["flight_scene"][0]
                departure = live_leg(state, scene, config) if cursor.key == "flight_scene" and max_frames is None else None
                if departure and greeting_name and scene.get("phase") in ("gate_out", "gate_in"):
                    scene["holiday_family"] = greeting_name
                else:
                    scene.pop("holiday_family", None)
                radio.update(scene, flight_key(state), wall_now, now, live_departure=departure)
            else:
                radio.stop()
            live_power.update(bool("flight_scene" in frame.info and screen.gl and focused and animations_allowed
                                   and not (card_transition.active or sleeping or settings_open or help_open
                                            or getattr(screen, "scene_unavailable", False))))
            if card_transition.active:
                # Do not wipe one cursor into another or leave half a page behind.
                _deck_progress(ImageDraw.Draw(frame), state, frame)
            draw_controls(frame)
            echo_shopping.add_to_ticker(
                state, now, wall_now, permitted=private_display_ready and not sleeping
                and config.get("shopping_ticker_visible") is True and config.get("shopping_ticker_enabled") is True)
            if error or sleeping or config.get("guest_mode") is True:
                state.pop("shopping_list", None)
            current_names = tuple(shopping_ticker_names(state))
            if current_names != ticker_names:
                ticker_names, ticker_started_at = current_names, now
            state["shopping_ticker_paged"] = config.get("shopping_ticker_paged", False)
            state["shopping_ticker_offset"] = max(0, now - ticker_started_at) * SHOPPING_PIXELS_PER_SECOND
            frame, timer_progress = add_overlays(frame, state, now, wall_now, permitted=private_display_ready and not sleeping)
            if not settings_open and not help_open and not sleeping and not card_transition.active:
                display_surface = getattr(screen, "screen", None)
                if display_surface is not None:
                    attach_nearby_map(frame, state, config, connection, display_surface.get_size(),
                                      wall_now)
                    attach_nearby_photos(frame, state, config, display_surface.get_size(),
                                         wall_now)
                    attach_flight_context(frame, state, config, connection, display_surface.get_size(),
                                          wall_now)
                    attach_dinner_photos(frame, state, config, display_surface.get_size(),
                                         wall_now)
                    attach_guest_calendar(frame, state, config, display_surface.get_size(),
                                          wall_now)
                    if show_couple_photo:
                        attach_couple_photo(frame, state, config, couple_photos, display_surface.get_size())
            screen.draw(frame, config)
            if not notes.key or dismiss_held:
                dismiss_ready = None
            elif dismiss_ready != notes.key:
                # A queued key from the preceding card must not delete a note.
                dismiss_ready = None
                try:
                    if not pygame.event.peek(pygame.KEYDOWN, pump=True) and not pygame.key.get_pressed()[pygame.K_d]:
                        dismiss_ready = notes.key
                except pygame.error:
                    pass
            if (agenda_shown_ids and focused and backend_available and not (settings_open or help_open or sleeping or error)
                    and (last_agenda_ids != agenda_shown_ids or now - last_agenda_report >= 2)):
                last_agenda_ids, last_agenda_report = agenda_shown_ids, now
                try:
                    connection.request("agenda-displayed", {"ids": agenda_shown_ids, "shown_at": wall_now.isoformat()})
                except (OSError, ValueError):
                    pass  # The next eligible frame can retry the same IDs.
            if frame_complete():
                break
            transitioning = (0 < timer_progress < 1 or timer_progress != timer_transition.target
                             or card_transition.active)
            animated_radar = (state.get("view") == "national_radar"
                              and card_enabled("national_radar", config)
                              and isinstance(state.get("national_radar", {}).get("animation"), dict))
            if notes.job and notes.rows[notes.key]["kind"] == "video":
                clock.tick(30)
            elif (showing_movie and movies.job is not None) or video is not None or ("flight_scene" in frame.info and animations_allowed
                                     and not getattr(screen, "scene_unavailable", False)):
                clock.tick(30)
            elif current_names and not state["shopping_ticker_paged"]:
                clock.tick(30 if screen.gl else 24)
            else:
                clock.tick((30 if screen.gl else 12) if transitioning else
                           (12 if screen.gl or animated_radar or entry_sweep or notes.job else 8 if weather_motion else 4))
    finally:
        if hasattr(connection, "board_sleeping"):
            connection.board_sleeping = None
        radio.stop()
        radio.broadcast.close()
        notes.stop()
        if active_call:
            share.dismiss()
        past.review.close()
        live_power.close()
        if getattr(screen, "_share_texture", None) is not None:
            screen._forget_motion()
        share.close()
        movies.close()
        highlights.stop()
        highlights.clear_thumbnail()
        if max_frames is None and activity_view != "other":
            report_display_activity(connection, "other")
        pygame.quit()
    return {"frames": frames, "opengl": bool(screen.gl), "shader": False}
