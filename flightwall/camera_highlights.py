"""Local-only yesterday view and on-demand HomeBase clip requests."""
from datetime import timedelta
import os
from pathlib import Path
import re
import secrets
import stat
import unicodedata

from .config import private_json
from .echo_timers import _private, _utc_stamp, read_private_exchange
from .highlight_player import EXCHANGE, HighlightPlayer


VIEW = "camera_highlights"
DATA_DIR = Path("/userdata/system/configs/flightwall")
MAX_ROWS = 100
MAX_AGE = timedelta(minutes=15)
REQUEST_TIMEOUT = 65
VIDEO_BOX = (23, 59, 466, 163)
_ID = re.compile(r"[0-9a-f]{32}")
_BAD_SAMPLE = (OSError, ValueError, OverflowError, RecursionError)


def _read_index(exchange, now, zone):
    yesterday = now.astimezone(zone).date() - timedelta(days=1)
    value = read_private_exchange(exchange, "index.json", 64 * 1024)
    if (not isinstance(value, dict) or set(value) != {"schema", "day", "sampled_at", "events"}
            or type(value["schema"]) is not int or value["schema"] != 1
            or value["day"] != yesterday.isoformat() or not isinstance(value["events"], list)
            or len(value["events"]) > MAX_ROWS):
        raise ValueError("Invalid camera event index")
    stamp = _utc_stamp(value["sampled_at"])
    if not -timedelta(seconds=5) <= now - stamp < MAX_AGE:
        raise ValueError("Expired camera event index")
    rows = {}
    for row in value["events"]:
        if not isinstance(row, dict) or set(row) != {"id", "camera", "at"}:
            raise ValueError("Invalid camera event")
        event_id, name = row["id"], row["camera"]
        time = _utc_stamp(row["at"])
        if (not isinstance(event_id, str) or not _ID.fullmatch(event_id) or event_id in rows
                or not isinstance(name, str) or not 0 < len(name) <= 80 or name != " ".join(name.split())
                or any(unicodedata.category(char).startswith("C") for char in name)
                or time.astimezone(zone).date() != yesterday):
            raise ValueError("Invalid camera event fields")
        rows[event_id] = (time, name, event_id)
    return yesterday, stamp, tuple(sorted(rows.values(), reverse=True))


class CameraHighlights:
    def __init__(self, data_dir=None, *, exchange=None, player=None):
        self.exchange = exchange
        if exchange is None and isinstance(data_dir, (str, os.PathLike)) and Path(data_dir) == DATA_DIR:
            self.exchange = EXCHANGE
        self.player = player if player is not None else HighlightPlayer()
        self.sample = None
        self.next_read = float("-inf")
        self.selected = 0
        self.pending = None
        self.request_nonce = None
        self.message = ""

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

    def _clear(self):
        self.stop()
        self.sample = None
        self.selected = 0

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
                sample = _read_index(self.exchange, now, zone)
                if self.sample is None or sample[2] != self.sample[2]:
                    old_id = self.rows[self.selected][2] if self.rows else None
                    self.selected = next((i for i, row in enumerate(sample[2]) if row[2] == old_id), 0)
                    if old_id is not None and not any(row[2] == old_id for row in sample[2]):
                        self.stop()
                self.sample = sample
            except _BAD_SAMPLE:
                self._clear()
        if self.sample is not None:
            day, stamp, _ = self.sample
            if day != now.astimezone(zone).date() - timedelta(days=1) or now - stamp >= MAX_AGE:
                self._clear()
        return self.sample is not None

    @property
    def rows(self):
        return self.sample[2] if self.sample is not None else ()

    def move(self, direction):
        if self.rows and not self.active:
            self.selected = (self.selected + direction) % len(self.rows)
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
            self.message = "CLIP UNAVAILABLE"
        elif self.player.status == "finished":
            self._discard_request()
            self.message = ""
        return image

    def view(self, zone):
        day = self.sample[0] if self.sample is not None else None
        start = self.selected // 5 * 5
        active_row = self.rows[self.selected] if self.rows else None
        return {"date": day.strftime("%a %m/%d") if day else "",
                "rows": [(instant.astimezone(zone), name) for instant, name, _ in self.rows[start:start + 5]],
                "selected": self.selected - start, "first": start + 1, "count": len(self.rows),
                "message": self.message,
                "clip_label": (format_clip_label(active_row, zone) if active_row else "")}


def format_clip_label(row, zone):
    from .time_format import format_time
    clock, camera, _ = row
    return f"{format_time(clock.astimezone(zone), include_zone=True)} / {camera}"


def draw_highlights(draw, state, now):
    from .render import AMBER, CYAN, LINE, MUTED, PANEL, WHITE, _header, _text
    from .time_format import format_time

    data = state.get("camera_highlights", {})
    rows = data.get("rows", ())
    _header(draw, state, now, "YESTERDAY'S CAMERA HIGHLIGHTS")
    _text(draw, (497, 40), data.get("date", ""), MUTED, align="right")
    if data.get("playing"):
        _text(draw, (15, 234), "V STOP / " + data.get("clip_label", ""), CYAN, max_width=280)
        return
    if not rows:
        _text(draw, (256, 123), "NO PERSON EVENTS CONFIRMED", MUTED, 2, align="center")
    else:
        for index, (clock, name) in enumerate(rows):
            y = 61 + index * 30
            selected = index == data["selected"]
            draw.rectangle((15, y, 496, y + 26), fill=PANEL, outline=CYAN if selected else LINE)
            _text(draw, (29, y + 7), format_time(clock, include_zone=True), CYAN, 2, max_width=143)
            _text(draw, (176, y + 7), name, WHITE, 2, max_width=303)
        first, count = data["first"], data["count"]
        _text(draw, (497, 217), f"{first}-{first + len(rows) - 1} / {count}", MUTED, align="right")
        _text(draw, (15, 217), data.get("message") or "UP/DOWN SELECT / V PLAY OR STOP",
              AMBER if data.get("message") else MUTED, max_width=400)
    draw.line((14, 231, 497, 231), fill=LINE)
