"""On-demand, TV-only exact call replay. Only opaque bookmarks survive a restart."""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import sha256
import re
import threading
import time

from . import broadcastify_api as api, broadcastify_audio as audio
from .airframes_listen import _generation
from .airframes_output import play_hdmi
from .config import private_json
from .echo_timers import read_private_exchange
from .flight_alerts import stamp
from .flight_history import RETENTION
from .flight_radio import callsign
from .rotation_grants import MAX_BYTES, leg_id, legs

GRANT = "broadcastify-review.json"
BOOK = "radio-bookmarks.json"
_LOCK = threading.Lock()
_ERRORS = (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError, RecursionError)


@dataclass(frozen=True, repr=False)
class Marker:
    key: str
    token: str
    start: int
    group: str
    ts: int
    digest: str

    def valid(self, now):
        return (type(self.start) is int and type(self.ts) is int and self.group in api.CHANNELS
                and self.start - 3600 <= self.ts <= self.start + 48*3600
                and 0 <= now.timestamp() - self.ts < RETENTION.total_seconds()
                and re.fullmatch("[0-9a-f]{32}", self.key)
                and re.fullmatch("[0-9a-f]{64}", self.token)
                and re.fullmatch("[0-9a-f]{64}", self.digest))

    def belongs(self, flight):
        departure = datetime.fromtimestamp(self.start, timezone.utc).isoformat()
        return (self.key == flight.key and self.token == leg_id(
            callsign(flight.number), flight.origin, flight.destination, departure)
            and flight.start.timestamp()-3600 <= self.ts <= flight.end.timestamp()+900)

    def channel(self):
        role, khz = api.CHANNELS[self.group]
        return f"ATL {role}  {khz/1000:.3f} MHz"

    def label(self):
        at = datetime.fromtimestamp(self.ts, timezone.utc)
        return f"{at:%H:%M:%S} UTC   {self.channel()}"


def _authority(root):
    # The manual opt-in never enables live polling, transcription or waking.
    from .broadcastify_radio import GRANT as LISTEN, KEY
    live = read_private_exchange(root, LISTEN, MAX_BYTES)
    review = read_private_exchange(root, GRANT, MAX_BYTES)
    allowed = legs(live)
    if not allowed or live["timezone"] != review["timezone"]:
        return {}
    _generation(root / KEY)
    return {k: v for k, v in legs(review).items() if allowed.get(k) == v}


def _read(root, now, allowed):
    try:
        rows = read_private_exchange(root, BOOK, 16384)
    except FileNotFoundError:
        return []
    if not isinstance(rows, list) or len(rows) > 48:
        return []
    result = []
    for row in rows:
        m = Marker(**row)
        if allowed.get(m.token) == m.start and m.valid(now):
            result.append(m)
    return result


def remember(root, job, clip, now):
    """Run only from the successful callsign matcher, never from the UI."""
    try:
        with _LOCK:
            allowed = _authority(root)
            item = Marker(job.key, job.token, int(stamp(job.departure).timestamp()),
                          clip.group, clip.ts, clip.digest)
            if allowed.get(item.token) != item.start or not item.valid(now) or not job.allowed():
                return
            rows = _read(root, now, allowed)
            rows = [r for r in rows if (r.key, r.group, r.ts) != (item.key, item.group, item.ts)]
            rows.append(item)
            keys = list(dict.fromkeys(r.key for r in sorted(rows, key=lambda r: -r.start)))[:2]
            keep = [r for key in keys for r in sorted(
                (r for r in rows if r.key == key), key=lambda r: r.ts)[-24:]]
            private_json(root / BOOK, [asdict(r) for r in keep])
    except _ERRORS:
        pass  # Bookmark failure must never block a live call.


def review_allowance(root, token, now):
    try:
        count = sum(item.token == token for item in _read(root, now, _authority(root)))
        return min(count, 24) + 2 if count else 0
    except _ERRORS:
        return 0


def markers(root, flight, now):
    if not root:
        return ()
    try:
        return tuple(m for m in _read(root, now, _authority(root)) if m.belongs(flight))
    except _ERRORS:
        return ()


def _version(root):
    from .broadcastify_radio import GRANT as LISTEN, KEY
    return tuple(_generation(root / f) for f in (LISTEN, GRANT, KEY, BOOK))


class Review:
    """Each button press resolves one fresh URL. Worker has a short display lease."""
    def __init__(self, root):
        self.root = root
        self.rows = ()
        self.index = 0
        self.status = ""
        self.empty = "REVIEW NOT ENABLED"
        self.opened = False
        self.worker = None
        self.completed = False
        self.cancel = threading.Event()
        self.deadline = 0.

    def close(self):
        self.opened = False
        self.flight = None
        self.deadline = 0.
        self.cancel.set()
        self.status = ""
        self.rows = ()
        self.index = 0

    def open(self, flight, now):
        self.close()
        self.opened = True
        self.flight = flight
        self.rows = markers(self.root, flight, now)
        self.empty = "REVIEW NOT ENABLED"
        if self.rows:
            try:
                self.version = _version(self.root)
            except _ERRORS:
                self.close()
        elif self.root:
            # A granted flight with no bookmark differs from a missing
            # opt-in. Neither case needs a provider request.
            try:
                ident = callsign(flight.number)
                for token, start in _authority(self.root).items():
                    departure = datetime.fromtimestamp(start, timezone.utc)
                    if (flight.start.timestamp() - 48*3600 <= start <= flight.end.timestamp() + 3600
                            and token == leg_id(ident, flight.origin, flight.destination, departure.isoformat())):
                        self.empty = "NO SAVED MATCH"
                        break
            except _ERRORS:
                pass

    @property
    def busy(self):
        return self.worker is not None and self.worker.is_alive()

    def check(self, flight, now):
        if self.opened and (not flight or self.flight.key != flight.key):
            self.close()
        if self.opened and self.rows:
            try:
                selected = self.rows[self.index]
                if (flight and selected.belongs(flight) and selected.valid(now)
                        and self.version == _version(self.root)):
                    self.deadline = time.monotonic() + 3
                    return
            except _ERRORS:
                pass
            self.close()

    def select(self, step):
        self.cancel.set()
        self.status = ""
        if self.rows:
            self.index = (self.index+step) % len(self.rows)

    def toggle(self):
        # The first check in the display loop must succeed before any API use.
        if not self.rows or time.monotonic() >= self.deadline:
            return
        if self.busy:
            self.cancel.set()
            self.status = "STOPPED"
            return
        self.cancel = threading.Event()
        self.completed = False
        self.status = "LOOKING UP CALL..."
        self.worker = threading.Thread(target=self._play, args=(self.rows[self.index], self.cancel),
                                       name="flightwall-review", daemon=True)
        self.worker.start()

    def _play(self, item, cancel):
        from .broadcastify_radio import KEY, _ARCHIVE_DELAY, _reserve

        def valid():
            return (not cancel.is_set() and time.monotonic() < self.deadline
                    and self.version == _version(self.root)
                    and item in markers(self.root, self.flight, datetime.now(timezone.utc)))

        def report(message):
            if not cancel.is_set():
                self.status = message

        try:
            if not valid():
                return
            if time.time() < item.ts + 30 + _ARCHIVE_DELAY:
                self.status = "ARCHIVE PENDING / TRY AFTER 11 MIN"
                return
            credentials = read_private_exchange(self.root, KEY, 4096)
            if not valid():
                return
            if not _reserve(self.root, item.token, polls=1):
                self.status = "REVIEW LIMIT REACHED"
                return
            # A tight two-second query can miss a real clip. Allow time on
            # both sides for the recording while accepting only the exact start.
            rows = [r for r in api.archive(credentials, item.group, item.ts-30, item.ts+30)
                    if r.group == item.group and r.ts == item.ts]
            if not valid():
                return
            if len(rows) != 1:
                report("AMBIGUOUS ARCHIVE MATCH" if rows else "CALL MISSING IN ARCHIVE / RETRY")
                return
            if not _reserve(self.root, item.token, clips=1):
                self.status = "REVIEW LIMIT REACHED"
                return
            raw = api.download(rows[0])
            if not raw:
                report("DOWNLOAD FAILED / RETRY")
                return
            if sha256(raw).hexdigest() != item.digest:
                report("RECORDING CHANGED / SKIPPED")
                return
            pair = audio.decode(raw)
            if not pair:
                report("CANNOT DECODE RECORDING")
                return
            if not valid():
                return
            self.status = "PLAYING ON TV"
            ok = play_hdmi(pair[0], cancel)
            if not cancel.is_set():
                self.completed = bool(ok)
                self.status = "FINISHED / ENTER TO REPLAY" if ok else "OUTPUT INTERRUPTED / RETRY"
        except api.Backoff:
            report("ARCHIVE ACCESS LIMITED / TRY LATER")
        except api.Unavailable:
            report("ARCHIVE UNAVAILABLE / RETRY")
        except Exception:
            report("CALL UNAVAILABLE / RETRY")
