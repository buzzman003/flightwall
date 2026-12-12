"""Local-only rolling camera highlights and on-demand HomeBase clip requests."""
from collections import deque
from datetime import timedelta
import io
import os
from pathlib import Path
import re
import secrets
import stat
import unicodedata

from PIL import Image

from .config import private_json
from .echo_timers import _private, _utc_stamp, read_private_exchange, read_private_exchange_bytes
from .highlight_player import EXCHANGE, EXCERPT_SECONDS, HA_BASE, MAIN_EXCHANGE, PLAY_SECONDS, HighlightPlayer


VIEW = "camera_highlights"
DATA_DIR = Path("/userdata/system/configs/flightwall")
MAX_ROWS = 400
MAX_AGE = timedelta(minutes=15)
EVENT_WINDOW = timedelta(hours=48)
REEL_WINDOW = timedelta(hours=24)
REEL_LIMIT = 12
ACTIVITY_FILE = "camera-activities.json"
# Only these codes may cross from the model into the private event store.
# Display words always come from this local vocabulary.
ACTIVITIES = {
    "carrying_box": "CARRYING A BOX",
    "carrying_bag": "CARRYING A BAG",
    "bending_down": "BENDING DOWN",
    "with_bicycle": "WITH BICYCLE",
    "with_dog": "WITH DOG",
    "near_vehicle": "NEAR VEHICLE",
    "at_door": "AT DOOR",
    "walking": "WALKING",
    "standing": "STANDING",
}
PAGE_SIZE = 5
REQUEST_TIMEOUT = 65
VIDEO_BOX = (23, 59, 466, 163)
THUMB_BOX = (277, 67, 214, 121)
THUMB_REQUEST = "thumbnail-request.json"
THUMB_TIMEOUT = 22
THUMB_BYTES = 256 * 1024
_ID = re.compile(r"[0-9a-f]{32}")
_BAD_SAMPLE = (OSError, ValueError, OverflowError, RecursionError)
_BAD_IMAGE = _BAD_SAMPLE + (Image.DecompressionBombError, Image.DecompressionBombWarning)


def _read_activities(directory):
    """Optional local sidecar keeps the established count and HA index protocols intact."""
    if directory is None:
        return {}
    try:
        document = read_private_exchange(directory, ACTIVITY_FILE, 512 * 1024)
        if (not isinstance(document, dict) or set(document) != {"schema", "events"}
                or type(document["schema"]) is not int or document["schema"] != 1
                or not isinstance(document["events"], dict) or len(document["events"]) > 2048):
            return {}
        for identifier, item in document["events"].items():
            if (not _ID.fullmatch(identifier) or not isinstance(item, dict) or set(item) != {"at", "activity"}
                    or not isinstance(item["activity"], str) or item["activity"] not in ACTIVITIES):
                return {}
            _utc_stamp(item["at"])
        return document["events"]
    except _BAD_SAMPLE:
        return {}


def _reel(rows, representatives, counts, activities):
    """Prefer new observations and group sizes, then spread the remaining slots across the day."""
    selected, sizes, scenes, periods = set(), {}, {}, {}
    for at, _, event_id in rows:
        code = activities.get(event_id)
        if code:
            # An activity can change within a single same-size burst.
            scenes.setdefault(code, event_id)
        if event_id in representatives:
            if not selected:
                selected.add(event_id)
            if event_id in counts:
                sizes.setdefault(counts[event_id], event_id)
            periods.setdefault((at.date(), at.hour // 2), event_id)
    for candidates in (sizes.values(), scenes.values(), periods.values(),
                       (row[2] for row in rows if row[2] in representatives)):
        for event_id in candidates:
            if len(selected) >= REEL_LIMIT:
                break
            selected.add(event_id)
    return tuple(row for row in rows if row[2] in selected)


def _read_index(exchange, now, zone):
    value = read_private_exchange(exchange, "index.json", 512 * 1024)
    if not isinstance(value, dict) or type(value.get("schema")) is not int:
        raise ValueError("Invalid camera event index")
    fields = {"schema", "sampled_at", "events"}
    legacy_day = None
    if value["schema"] == 1 and set(value) == fields | {"day"}:
        # A running bridge can still be on the previous release during activation.
        legacy_day = now.astimezone(zone).date() - timedelta(days=1)
        if value["day"] != legacy_day.isoformat():
            raise ValueError("Expired legacy camera event index")
    elif value["schema"] not in {2, 3, 4} or set(value) != fields:
        raise ValueError("Invalid camera event index")
    count_schema = value["schema"] == 4
    maximum = MAX_ROWS if count_schema else 100
    if not isinstance(value["events"], list) or len(value["events"]) > maximum:
        raise ValueError("Invalid camera event list")
    stamp = _utc_stamp(value["sampled_at"])
    if not -timedelta(seconds=5) <= now - stamp < MAX_AGE:
        raise ValueError("Expired camera event index")
    cutoff = stamp - EVENT_WINDOW
    grouped = value["schema"] in {3, 4}
    event_fields = {"id", "camera", "at", "highlight"} if grouped else {"id", "camera", "at"}
    if count_schema:
        event_fields.add("people")
    rows, representatives, counts = {}, set(), {}
    for row in value["events"]:
        if (not isinstance(row, dict) or set(row) != event_fields
                or grouped and type(row["highlight"]) is not bool):
            raise ValueError("Invalid camera event")
        event_id, name = row["id"], row["camera"]
        time = _utc_stamp(row["at"])
        people = row.get("people")
        if (not isinstance(event_id, str) or not _ID.fullmatch(event_id) or event_id in rows
                or not isinstance(name, str) or not 0 < len(name) <= 80 or name != " ".join(name.split())
                or any(unicodedata.category(char).startswith("C") for char in name)
                or people is not None and (type(people) is not int or not 1 <= people <= 3)
                or not cutoff < time <= stamp
                or legacy_day is not None and time.astimezone(zone).date() != legacy_day):
            raise ValueError("Invalid camera event fields")
        rows[event_id] = (time, name, event_id)
        if not grouped or row["highlight"]:
            representatives.add(event_id)
        if people is not None:
            counts[event_id] = people
    if rows and not representatives:
        raise ValueError("Camera highlights did not keep any representative clips")
    return stamp, tuple(sorted(rows.values(), reverse=True)), frozenset(representatives), counts


def _installed_exchange():
    try:
        option = read_private_exchange(HA_BASE, "camera-source.json", 128)
        if isinstance(option, dict) and type(option.get("schema")) is int and option == {"schema": 1, "instance": "main"}:
            return MAIN_EXCHANGE
    except _BAD_SAMPLE:
        pass
    return EXCHANGE


class CameraHighlights:
    def __init__(self, data_dir=None, *, exchange=None, player=None):
        self.data_dir = Path(data_dir) if isinstance(data_dir, (str, os.PathLike)) else None
        self.exchange = exchange
        if exchange is None and self.data_dir == DATA_DIR:
            self.exchange = _installed_exchange()
        self.player = player if player is not None else HighlightPlayer()
        self.sample = None
        self._index = None
        self.next_read = float("-inf")
        self.selected = 0
        self.show_all = self.has_groups = False
        self.show_reel = False
        self._reel_snapshot = None
        self._reel_cache = None
        self._activities = {}
        self._playlist = None
        self._playlist_total = self._playlist_skipped = 0
        self.pending = None
        self.request_nonce = None
        self.message = ""
        self._thumb_event = self._thumb_image = self._thumb_request = self._thumb_deadline = None
        self._thumb_poll = 0

    @property
    def active(self):
        return self._playlist is not None or self.request_nonce is not None

    def _allowed_directory(self):
        if self.exchange is None or self.exchange.resolve(strict=True) != self.exchange:
            return False
        info = self.exchange.lstat()
        return stat.S_ISDIR(info.st_mode) and _private(info)

    def _discard_request(self):
        self.pending = None
        nonce, self.request_nonce = self.request_nonce, None
        if nonce is None:
            return
        try:
            request = read_private_exchange(self.exchange, "request.json", 2048)
            if isinstance(request, dict) and request.get("nonce") == nonce:
                (self.exchange / "request.json").unlink(missing_ok=True)
        except _BAD_SAMPLE:
            pass

    def _close_clip(self):
        self._discard_request()
        self.player.close()

    def stop(self):
        self._playlist = None
        self._reel_snapshot = None
        self._playlist_total = self._playlist_skipped = 0
        self._close_clip()
        self.message = ""

    def _discard_thumb_request(self):
        request, self._thumb_request = self._thumb_request, None
        if request is None:
            return
        try:
            if read_private_exchange(self.exchange, THUMB_REQUEST, 2048) == request:
                (self.exchange / THUMB_REQUEST).unlink(missing_ok=True)
        except _BAD_SAMPLE:
            pass

    def clear_thumbnail(self):
        self._discard_thumb_request()
        self._thumb_event = self._thumb_image = self._thumb_deadline = None
        self._thumb_poll = 0

    def _clear(self):
        self.stop()
        self.clear_thumbnail()
        self.sample = self._index = None
        self.selected = 0
        self.show_all = self.has_groups = False
        self.show_reel = False
        self._activities = {}
        self._reel_cache = None

    def update(self, tick, now, zone, *, permitted, activity_enabled=False):
        if not permitted or self.exchange is None:
            self._clear()
            self.next_read = float("-inf")
            return False
        if activity_enabled is not True and self._activities:
            self._activities = {}
            self._reel_cache = None
            if self.show_reel:
                self.stop()
                self.clear_thumbnail()
        if tick >= self.next_read:
            self.next_read = tick + 2
            try:
                if not self._allowed_directory():
                    raise ValueError("Camera exchange is unavailable")
                self._index = _read_index(self.exchange, now, zone)
                self._reel_cache = None
                if activity_enabled is True:
                    saved = _read_activities(self.data_dir)
                    self._activities = {
                        event_id: saved[event_id]["activity"]
                        for at, _, event_id in self._index[1]
                        if event_id in saved and _utc_stamp(saved[event_id]["at"]) == at
                    }
            except _BAD_SAMPLE:
                self._clear()
                return False
        if self._index is None:
            return False
        stamp = self._index[0]
        if not -timedelta(seconds=5) <= now - stamp < MAX_AGE:
            self._clear()
            return False
        self._project_rows(now)
        return True

    def _eligible_rows(self, now):
        cutoff = now - (REEL_WINDOW if self.show_reel else EVENT_WINDOW)
        rows = tuple(row for row in self._index[1] if cutoff < row[0] <= now)
        if not self.show_reel:
            return rows
        if self._reel_snapshot is not None:
            # Keep the chosen clips in order as new events arrive. Drop expired or withdrawn clips.
            return tuple(row for row in rows if (row[2], row[0]) in self._reel_snapshot)
        if self._reel_cache is None or self._reel_cache[0] != rows:
            self._reel_cache = rows, _reel(rows, self._index[2], self._index[3], self._activities)
        return self._reel_cache[1]

    def _project_rows(self, now):
        stamp, _, representatives, _ = self._index
        eligible = self._eligible_rows(now)
        self.has_groups = not self.show_reel and any(row[2] not in representatives for row in eligible)
        if self.has_groups and not (self.show_all or self._playlist is not None):
            playing_id = self.rows[self.selected][2] if self.rows and self.active else None
            eligible = tuple(row for row in eligible if row[2] in representatives or row[2] == playing_id)
        if eligible != self.rows:
            self._update_selection(eligible)
        self.sample = stamp, eligible

    def toggle_reel(self, now):
        if self._index is not None:
            self.stop()
            self.clear_thumbnail()
            self.show_reel = not self.show_reel
            self.show_all = False
            self.selected = 0
            self._project_rows(now)

    def toggle_all(self, now):
        if self._index is not None and self.has_groups:
            self.stop()
            self.clear_thumbnail()
            self.show_all = not self.show_all
            self._project_rows(now)

    def _update_selection(self, rows):
        if not self.rows or self.selected == 0 and not self.active:
            if self.rows[:1] != rows[:1]:
                self.message = ""
            self.selected = 0
            return
        selected_id = self.rows[self.selected][2]
        position = next((index for index, row in enumerate(rows) if row[2] == selected_id), None)
        if position is None:
            if self._playlist is None:
                self.stop()
            else:
                self._playlist_skipped += 1
                self._close_clip()
        self.selected = position if position is not None else 0

    @property
    def rows(self):
        return self.sample[1] if self.sample is not None else ()

    def move(self, direction):
        if self.rows and not self.active:
            self.selected = (self.selected + direction) % len(self.rows)
            self.message = ""

    def move_page(self, direction):
        if not self.rows or self.active:
            return
        page, offset = divmod(self.selected, PAGE_SIZE)
        last_page = (len(self.rows) - 1) // PAGE_SIZE
        target = min(max(0, page + direction), last_page)
        if target != page:
            self.selected = min(target * PAGE_SIZE + offset, len(self.rows) - 1)
            self.message = ""

    def toggle_playback(self, tick, now):
        if self.active:
            self.stop()
            self._project_rows(now)
            return
        if self.rows:
            if self.show_reel:
                self._reel_snapshot = {(row[2], row[0]) for row in self.rows}
            if not self._request_clip(self.rows[self.selected][2], tick, now):
                self._reel_snapshot = None

    def toggle_playlist(self, tick, now, *, selected_id=None):
        if self._playlist is not None:
            self.stop()
            self._project_rows(now)
            return
        if selected_id is None:
            if not self.rows:
                return
            selected_id = self.rows[self.selected][2]
        eligible = self._eligible_rows(now)
        start = next((index for index, row in enumerate(eligible) if row[2] == selected_id), None)
        self.stop()
        if start is None:
            self._project_rows(now)
            self.message = "SELECTED CLIP UNAVAILABLE"
            return
        self._playlist = deque(row[2] for row in eligible[start:])
        if self.show_reel:
            self._reel_snapshot = {(row[2], row[0]) for row in eligible}
        self._playlist_total = len(self._playlist)
        self._project_rows(now)
        self._start_next_clip(tick, now)

    def _start_next_clip(self, tick, now):
        positions = {row[2]: index for index, row in enumerate(self.rows)}
        while self._playlist:
            event_id = self._playlist.popleft()
            if event_id in positions:
                self.selected = positions[event_id]
                if self._request_clip(event_id, tick, now):
                    return
                self.stop()
                self._project_rows(now)
                self.message = "PLAYLIST UNAVAILABLE"
                return
            self._playlist_skipped += 1
        skipped = self._playlist_skipped
        self.stop()
        self._project_rows(now)
        self.message = f"PLAYLIST COMPLETE / {skipped} SKIPPED" if skipped else "PLAYLIST COMPLETE"

    def _request_clip(self, event_id, tick, now):
        self.clear_thumbnail()
        nonce = secrets.token_hex(16)
        try:
            if not self._allowed_directory():
                raise ValueError("Camera exchange is unavailable")
            request = {"schema": 1, "id": event_id, "nonce": nonce, "requested_at": now.isoformat()}
            if self.show_reel and self._playlist is not None:
                request["excerpt"] = True
            private_json(self.exchange / "request.json", request)
        except _BAD_SAMPLE:
            self.message = "CLIP UNAVAILABLE"
            return False
        self.pending = event_id, nonce, tick + REQUEST_TIMEOUT
        self.request_nonce = nonce
        self.message = "LOADING CLIP"
        return True

    def video_frame(self, tick, now):
        if self.pending is not None:
            event_id, nonce, deadline = self.pending
            if tick >= deadline:
                self._end_clip("HOMEBASE DID NOT RESPOND")
            else:
                try:
                    reply = read_private_exchange(self.exchange, "playback.json", 2048)
                except _BAD_SAMPLE:
                    return None
                fields = {"schema", "id", "nonce", "status"}
                options = {}
                if (isinstance(reply, dict) and "excerpt_start_ms" in reply
                        and self.show_reel and self._playlist is not None and reply.get("status") == "ready"):
                    offset = reply["excerpt_start_ms"]
                    if type(offset) is not int or not 0 <= offset <= (PLAY_SECONDS - EXCERPT_SECONDS) * 1000:
                        return None
                    fields.add("excerpt_start_ms")
                    options["excerpt_start_ms"] = offset
                if (not isinstance(reply, dict) or set(reply) != fields
                        or type(reply["schema"]) is not int or reply["schema"] != 1
                        or reply["id"] != event_id or reply["nonce"] != nonce
                        or reply["status"] not in ("ready", "unavailable")):
                    return None
                if reply["status"] == "ready" and self.player.start(self.exchange / ("clip-" + nonce + ".mp4"), **options):
                    self.pending = None
                    self.message = "STARTING VIDEO"
                elif self.player.status == "busy" and reply["status"] == "ready":
                    return None
                else:
                    self._end_clip("CLIP UNAVAILABLE")
        if self.player.status in {"failed", "unavailable"}:
            self._end_clip("CLIP UNAVAILABLE")
        elif self.player.status == "finished":
            self._end_clip("")
        if self._playlist is not None and not (self.pending is not None or self.player.active):
            self._start_next_clip(tick, now)
        return self.player.frame()

    def _end_clip(self, message):
        self._close_clip()
        if self._playlist is None:
            self._reel_snapshot = None
        if message and self._playlist is not None:
            self._playlist_skipped += 1
        self.message = message

    def thumbnail_frame(self, tick, now, *, visible):
        if not visible or not self.rows:
            self.clear_thumbnail()
            return None
        instant, _, event_id = self.rows[self.selected]
        if (event_id, instant) != self._thumb_event:
            self.clear_thumbnail()
            self._thumb_event = (event_id, instant)
        if self._thumb_image is not None:
            return self._thumb_image
        if self._thumb_deadline is None and not self.active:
            self._thumb_deadline = tick + THUMB_TIMEOUT
            try:
                if not self._allowed_directory():
                    raise ValueError("Camera exchange is unavailable")
                request = {"schema": 1, "id": event_id, "requested_at": now.isoformat()}
                private_json(self.exchange / THUMB_REQUEST, request)
                self._thumb_request = request
            except _BAD_SAMPLE:
                return None
        if self._thumb_request is None:
            return None
        if tick >= self._thumb_deadline:
            self._discard_thumb_request()
        elif tick >= self._thumb_poll:
            self._thumb_poll = tick + .5
            try:
                request_ns = round(_utc_stamp(self._thumb_request["requested_at"]).timestamp() * 1_000_000) * 1000
                raw = read_private_exchange_bytes(self.exchange, f"thumb-{event_id}.jpg", THUMB_BYTES,
                                                  modified_since_ns=request_ns)
                with Image.open(io.BytesIO(raw), formats=("JPEG",)) as picture:
                    if not (1 <= picture.width <= 640 and 1 <= picture.height <= 360):
                        return None
                    self._thumb_image = picture.convert("RGB")
                    self._thumb_image.info.clear()
            except _BAD_IMAGE:
                return None
            self._discard_thumb_request()
        return self._thumb_image

    def view(self, zone):
        start = self.selected // PAGE_SIZE * PAGE_SIZE
        page = self.rows[start:start + PAGE_SIZE]
        active_row = self.rows[self.selected] if self.rows else None
        counts = self._index[3] if self._index is not None else {}
        return {"rows": [(instant.astimezone(zone), name) for instant, name, _ in page],
                "people_counts": [counts.get(event_id) for _, _, event_id in page],
                "activities": [self._activities.get(event_id) for _, _, event_id in page],
                "show_reel": self.show_reel,
                "selected": self.selected - start, "first": start + 1, "count": len(self.rows),
                "show_all": self.show_all, "has_groups": self.has_groups,
                "playlist": (self._playlist_total - len(self._playlist), self._playlist_total)
                    if self._playlist is not None else None,
                "loading_clip": self.request_nonce is not None,
                "message": self.message, "thumbnail": self._thumb_image is not None,
                "thumbnail_loading": self._thumb_request is not None,
                "clip_label": (format_clip_label(active_row, zone) if active_row else "")}


def format_clip_label(row, zone):
    from .time_format import format_time
    clock, camera, _ = row
    return f"{format_time(clock.astimezone(zone), date_format='%a %m/%d', include_zone=True)} / {camera}"


def draw_highlights(draw, state, now):
    from .render import AMBER, CYAN, LINE, MUTED, PANEL, WHITE, _header, _text, _width
    from .time_format import format_time

    data = state.get("camera_highlights", {})
    rows = data.get("rows", ())
    playlist = data.get("playlist")
    reel = data.get("show_reel") is True
    activities = data.get("activities", ())
    _header(draw, state, now, "CAMERA REEL / LAST 24 HOURS" if reel else "CAMERA HIGHLIGHTS / LAST 48 HOURS")
    if data.get("playing"):
        control = f"A STOP / {playlist[0]}/{playlist[1]}" if playlist else "V STOP"
        # Keep the time and camera above playback, clear of the shopping ticker.
        _text(draw, (497, 40), control, AMBER, align="right")
        _text(draw, (15, 50), data.get("clip_label", ""), WHITE, max_width=475)
        return
    _text(draw, (497, 40), "R BACK TO 48H" if reel else "R 24H REEL", AMBER, align="right")
    if not rows:
        _text(draw, (256, 123), "NO HIGHLIGHTS IN LAST 24H" if reel else "NO PERSON EVENTS CONFIRMED",
              MUTED, 2, align="center")
    else:
        counts = data.get("people_counts", ())
        people_labels = {1: "1 PERSON", 2: "2 PEOPLE", 3: "3+ PEOPLE"}
        for index, (clock, name) in enumerate(rows):
            y = 61 + index * 30
            selected = index == data["selected"]
            draw.rectangle((15, y, 263, y + 26), fill=PANEL, outline=CYAN if selected else LINE)
            code = activities[index] if index < len(activities) else None
            label = ACTIVITIES.get(code) if isinstance(code, str) else None
            width = 233
            if label:
                hint = "AI " + label
                _text(draw, (255, y + 5), hint, AMBER, align="right")
                width -= _width(hint) + 8
            scale = 2 if not label and _width(name, 2) <= width else 1
            _text(draw, (23, y + (3 if scale == 2 else 5)), name, WHITE, scale, max_width=width)
            detail = format_time(clock, date_format="%a %m/%d", include_zone=True)
            if index < len(counts) and counts[index] in people_labels:
                detail += " / " + people_labels[counts[index]]
            _text(draw, (23, y + 18), detail, CYAN, max_width=230)
        draw.rectangle((271, 61, 496, 207), fill=PANEL, outline=LINE)
        if not data.get("thumbnail"):
            if data.get("loading_clip"):
                prompt = data.get("message") or "LOADING CLIP"
            else:
                prompt = "LOADING PREVIEW" if data.get("thumbnail_loading") else "NO PREVIEW"
            _text(draw, (384, 123), prompt, MUTED, align="center")
        controls = "V PLAY ONE / A PLAY REEL FROM HERE" if reel else "V PLAY ONE / A PLAY FROM HERE"
        if playlist:
            controls = f"A STOP / {playlist[0]}/{playlist[1]}"
        _text(draw, (384, 194), controls, CYAN, align="center")
        first, count = data["first"], data["count"]
        _text(draw, (497, 217), f"{first}-{first + len(rows) - 1} / {count}", MUTED, align="right")
        browsing = "UP/DOWN SELECT / PGUP PGDN PAGE"
        if data.get("has_groups"):
            browsing += " / B GROUP" if data.get("show_all") else " / B SHOW ALL"
        _text(draw, (15, 217), data.get("message") or browsing,
              AMBER if data.get("message") else MUTED, max_width=400)
    draw.line((14, 231, 497, 231), fill=LINE)
