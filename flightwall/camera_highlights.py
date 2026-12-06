"""Local-only rolling camera highlights and on-demand HomeBase clip requests."""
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
from .highlight_player import EXCHANGE, HA_BASE, MAIN_EXCHANGE, HighlightPlayer


VIEW = "camera_highlights"
DATA_DIR = Path("/userdata/system/configs/flightwall")
MAX_ROWS = 100
MAX_AGE = timedelta(minutes=15)
EVENT_WINDOW = timedelta(hours=48)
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


def _read_index(exchange, now, zone):
    value = read_private_exchange(exchange, "index.json", 64 * 1024)
    if not isinstance(value, dict) or type(value.get("schema")) is not int:
        raise ValueError("Invalid camera event index")
    fields = {"schema", "sampled_at", "events"}
    legacy_day = None
    if value["schema"] == 1 and set(value) == fields | {"day"}:
        # A running bridge can still be on the previous release during activation.
        legacy_day = now.astimezone(zone).date() - timedelta(days=1)
        if value["day"] != legacy_day.isoformat():
            raise ValueError("Expired legacy camera event index")
    elif value["schema"] not in {2, 3} or set(value) != fields:
        raise ValueError("Invalid camera event index")
    if not isinstance(value["events"], list) or len(value["events"]) > MAX_ROWS:
        raise ValueError("Invalid camera event list")
    stamp = _utc_stamp(value["sampled_at"])
    if not -timedelta(seconds=5) <= now - stamp < MAX_AGE:
        raise ValueError("Expired camera event index")
    cutoff = stamp - EVENT_WINDOW
    grouped = value["schema"] == 3
    event_fields = {"id", "camera", "at", "highlight"} if grouped else {"id", "camera", "at"}
    rows, representatives = {}, set()
    for row in value["events"]:
        if (not isinstance(row, dict) or set(row) != event_fields
                or grouped and type(row["highlight"]) is not bool):
            raise ValueError("Invalid camera event")
        event_id, name = row["id"], row["camera"]
        time = _utc_stamp(row["at"])
        if (not isinstance(event_id, str) or not _ID.fullmatch(event_id) or event_id in rows
                or not isinstance(name, str) or not 0 < len(name) <= 80 or name != " ".join(name.split())
                or any(unicodedata.category(char).startswith("C") for char in name)
                or not cutoff < time <= stamp
                or legacy_day is not None and time.astimezone(zone).date() != legacy_day):
            raise ValueError("Invalid camera event fields")
        rows[event_id] = (time, name, event_id)
        if not grouped or row["highlight"]:
            representatives.add(event_id)
    if rows and not representatives:
        raise ValueError("Camera highlights did not keep any representative clips")
    return stamp, tuple(sorted(rows.values(), reverse=True)), frozenset(representatives)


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
        self.exchange = exchange
        if exchange is None and isinstance(data_dir, (str, os.PathLike)) and Path(data_dir) == DATA_DIR:
            self.exchange = _installed_exchange()
        self.player = player if player is not None else HighlightPlayer()
        self.sample = None
        self._index = None
        self.next_read = float("-inf")
        self.selected = 0
        self.show_all = self.has_groups = False
        self.pending = None
        self.request_nonce = None
        self.message = ""
        self._thumb_event = self._thumb_image = self._thumb_request = self._thumb_deadline = None
        self._thumb_poll = 0

    @property
    def active(self):
        return self.pending is not None or self.player.active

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

    def stop(self):
        self._discard_request()
        self.player.close()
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

    def update(self, tick, now, zone, *, permitted):
        if not permitted or self.exchange is None:
            self._clear()
            self.next_read = float("-inf")
            return False
        if tick >= self.next_read:
            self.next_read = tick + 2
            try:
                if not self._allowed_directory():
                    raise ValueError("Camera exchange is unavailable")
                self._index = _read_index(self.exchange, now, zone)
            except _BAD_SAMPLE:
                self._clear()
                return False
        if self._index is None:
            return False
        stamp, _, _ = self._index
        if not -timedelta(seconds=5) <= now - stamp < MAX_AGE:
            self._clear()
            return False
        self._project_rows(now)
        return True

    def _project_rows(self, now):
        stamp, rows, representatives = self._index
        cutoff = now - EVENT_WINDOW
        eligible = tuple(row for row in rows if cutoff < row[0] <= now)
        self.has_groups = any(row[2] not in representatives for row in eligible)
        if self.has_groups and not self.show_all:
            playing_id = self.rows[self.selected][2] if self.rows and self.active else None
            eligible = tuple(row for row in eligible if row[2] in representatives or row[2] == playing_id)
        if eligible != self.rows:
            self._update_selection(eligible)
        self.sample = stamp, eligible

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
            self.stop()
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
            return
        if not self.rows:
            return
        event_id = self.rows[self.selected][2]
        nonce = secrets.token_hex(16)
        try:
            if not self._allowed_directory():
                raise ValueError("Camera exchange is unavailable")
            private_json(self.exchange / "request.json",
                         {"schema": 1, "id": event_id, "nonce": nonce, "requested_at": now.isoformat()})
        except _BAD_SAMPLE:
            self.message = "CLIP UNAVAILABLE"
            return
        self.pending = event_id, nonce, tick + REQUEST_TIMEOUT
        self.request_nonce = nonce
        self.message = "LOADING FROM HOMEBASE"

    def video_frame(self, tick):
        if self.pending is not None:
            event_id, nonce, deadline = self.pending
            if tick >= deadline:
                self._discard_request()
                self.message = "HOMEBASE DID NOT RESPOND"
                return None
            try:
                reply = read_private_exchange(self.exchange, "playback.json", 2048)
            except _BAD_SAMPLE:
                return None
            if (not isinstance(reply, dict) or set(reply) != {"schema", "id", "nonce", "status"}
                    or type(reply["schema"]) is not int or reply["schema"] != 1
                    or reply["id"] != event_id or reply["nonce"] != nonce):
                return None
            if reply["status"] not in ("ready", "unavailable"):
                return None
            started = reply["status"] == "ready" and self.player.start(self.exchange / ("clip-" + nonce + ".mp4"))
            self.pending = None
            if not started:
                self._discard_request()
            self.message = "STARTING VIDEO" if started else "CLIP UNAVAILABLE"
        image = self.player.frame()
        if self.player.status in {"failed", "unavailable"}:
            self._discard_request()
            self.player.close()
            self.message = "CLIP UNAVAILABLE"
        elif self.player.status == "finished":
            self._discard_request()
            self.player.close()
            self.message = ""
        return image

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
        active_row = self.rows[self.selected] if self.rows else None
        return {"rows": [(instant.astimezone(zone), name) for instant, name, _ in self.rows[start:start + PAGE_SIZE]],
                "selected": self.selected - start, "first": start + 1, "count": len(self.rows),
                "show_all": self.show_all, "has_groups": self.has_groups,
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
    _header(draw, state, now, "CAMERA HIGHLIGHTS / LAST 48 HOURS")
    if data.get("playing"):
        _text(draw, (15, 234), "V STOP / " + data.get("clip_label", ""), CYAN, max_width=280)
        return
    if not rows:
        _text(draw, (256, 123), "NO PERSON EVENTS CONFIRMED", MUTED, 2, align="center")
    else:
        for index, (clock, name) in enumerate(rows):
            y = 61 + index * 30
            selected = index == data["selected"]
            draw.rectangle((15, y, 263, y + 26), fill=PANEL, outline=CYAN if selected else LINE)
            scale = 2 if _width(name, 2) <= 233 else 1
            _text(draw, (23, y + (3 if scale == 2 else 6)), name, WHITE, scale, max_width=233)
            _text(draw, (23, y + 18), format_time(clock, date_format="%a %m/%d", include_zone=True), CYAN, max_width=230)
        draw.rectangle((271, 61, 496, 207), fill=PANEL, outline=LINE)
        if not data.get("thumbnail"):
            prompt = "LOADING PREVIEW" if data.get("thumbnail_loading") else "NO PREVIEW"
            _text(draw, (384, 123), prompt, MUTED, align="center")
        toggle = " / A GROUP" if data.get("show_all") else " / A ALL"
        controls = "V PLAY CLIP" + (toggle if data.get("has_groups") else "")
        _text(draw, (384, 194), controls, CYAN, align="center")
        first, count = data["first"], data["count"]
        _text(draw, (497, 217), f"{first}-{first + len(rows) - 1} / {count}", MUTED, align="right")
        _text(draw, (15, 217), data.get("message") or "UP/DOWN SELECT / PGUP PGDN PAGE",
              AMBER if data.get("message") else MUTED, max_width=400)
    draw.line((14, 231, 497, 231), fill=LINE)
