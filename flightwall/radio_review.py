"""On-demand, TV-only exact call replay. Only opaque bookmarks survive a restart."""
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import re
import threading
import time
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from . import broadcastify_api as api, broadcastify_audio as audio
from .airframes_listen import _generation, OPT_IN as AIRFRAMES_LISTEN
from .airframes_output import play_hdmi
from .broadcastify_match import matches
from .config import private_json
from .echo_timers import read_private_exchange, read_private_exchange_bytes
from .flight_alerts import stamp
from .flight_history import RETENTION
from .flight_radio import callsign
from .radio_cues import candidates, stored_cues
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
    # Opening the list never initiates polling, transcription or waking.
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


def _speech_key_version(root):
    # The transcription key is optional. Its removal must not suppress
    # playback of audio verified against the original bookmark.
    try:
        return _generation(root / "openai.key")
    except OSError:
        return None


def _lookup_version(root, key):
    from .broadcastify_radio import GRANT as LISTEN, KEY
    if not re.fullmatch("[a-f0-9]{32}", key):
        raise ValueError
    files = (LISTEN, GRANT, KEY, "openai.key", "airframes.key", AIRFRAMES_LISTEN,
             "radio-cache/" + key + ".json")
    return tuple(_generation(root / name) for name in files) + tuple(
        _generation(root / name) if (root / name).is_file() else None
        for name in ("radio-provider.json", "enhanced-radar.key"))


def _missing(root, flight, now):
    """Match one planned leg, never just a recycled flight number or frequency."""
    from .broadcastify_radio import _ARCHIVE_DELAY
    if (not root or not re.fullmatch("[a-f0-9]{32}", flight.key)
            or "ATL" not in (flight.origin, flight.destination)
            or not now-RETENTION <= flight.start < flight.end <= now):
        return ()
    ident = callsign(flight.number)
    air = read_private_exchange(root, AIRFRAMES_LISTEN, MAX_BYTES)
    grant = read_private_exchange(root, GRANT, MAX_BYTES)
    if not ident or not legs(air) or air["timezone"] != grant["timezone"]:
        return ()
    zone = ZoneInfo(grant["timezone"])
    plans = [(token, start) for token, start in _authority(root).items()
             if legs(air).get(token) == start
             and flight.start.timestamp()-48*3600 <= start <= flight.end.timestamp()+3600
             and token == leg_id(ident, flight.origin, flight.destination,
                                 datetime.fromtimestamp(start, timezone.utc).isoformat())]
    if len(plans) != 1:
        return ()
    token, start = plans[0]
    day = datetime.fromtimestamp(start, zone)
    midnight = day.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
    first = max(start-3600, int(flight.start.timestamp())-3600, int(midnight.timestamp()))
    end = min(int(flight.end.timestamp())+900, int((midnight+timedelta(days=1)).timestamp())-1,
              start+48*3600)
    last = min(end, int(now.timestamp())-_ARCHIVE_DELAY-30)
    saved = markers(root, flight, now)
    result = []
    for hint in stored_cues(root, flight.key, ident, now, first, last):
        if not hint.duration_ms and any(m.group == hint.group and -2 <= hint.heard-m.ts <= 25 for m in saved):
            continue
        result.append((hint, token, start, max(first, hint.heard-hint.lookback), min(end, hint.heard+30)))
    return tuple(result[:24])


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
        self._captions = {}
        self.lookups = ()
        self.pending = None

    def close(self):
        self.opened = False
        self.flight = None
        self.deadline = 0.
        self.cancel.set()
        self.status = ""
        self._captions.clear()
        self._captions = {}
        self.lookups = ()
        self.pending = None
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
        if self.opened and self.root:
            try:
                self.lookup_version = _lookup_version(self.root, flight.key)
                self.lookups = _missing(self.root, flight, now)
            except _ERRORS:
                self.lookups = ()

    @property
    def busy(self):
        return self.worker is not None and self.worker.is_alive()

    @property
    def caption(self):
        if (not self.rows or self.status != "PLAYING ON TV" or self.cancel.is_set()
                or not self.busy or time.monotonic() >= self.deadline):
            return ""
        result = self._captions.get(self.rows[self.index].digest)
        if result and result[0] == _speech_key_version(self.root):
            return result[1]
        return ""

    def check(self, flight, now):
        if self.opened and (not flight or self.flight.key != flight.key):
            self.close()
        if self.opened and self.lookups:
            try:
                if (self.lookup_version != _lookup_version(self.root, flight.key)
                        or not now-RETENTION <= flight.start < flight.end <= now):
                    self.close()
                    return
                self.deadline = time.monotonic() + 3
                if self.pending and not self.busy:
                    cancel, clip, message = self.pending
                    self.pending = None
                    if not cancel.is_set():
                        self._finish_lookup(clip, message, now)
            except _ERRORS:
                self.close()
                return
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

    def _finish_lookup(self, clip, message, now):
        # Only a fresh, focused frame can promote a verified result. Never
        # put a cue, transcript, signed URL or unverified call in the list.
        entry, *rest = self.lookups
        self.lookups = tuple(rest)
        self.status = message
        if not clip or entry not in _missing(self.root, self.flight, now):
            return
        _, token, start, _, _ = entry
        job = SimpleNamespace(key=self.flight.key, token=token,
                              departure=datetime.fromtimestamp(start, timezone.utc).isoformat(),
                              allowed=lambda: not self.cancel.is_set() and self.lookup_version ==
                              _lookup_version(self.root, self.flight.key))
        remember(self.root, job, clip, now)
        self.rows = markers(self.root, self.flight, now)
        for i, marker in enumerate(self.rows):
            if (marker.group, marker.ts, marker.digest) == (clip.group, clip.ts, clip.digest):
                self.index = i
                self.version = _version(self.root)
                self._captions[marker.digest] = (_speech_key_version(self.root), clip.text)
                self.status = "VERIFIED CALL / ENTER TO PLAY"
                return
        self.close()

    def lookup(self):
        if not self.lookups or self.busy or self.pending or time.monotonic() >= self.deadline:
            return
        self.cancel = threading.Event()
        self.status = "CHECKING MATCHING CHANNEL..."
        self.worker = threading.Thread(target=self._lookup, args=(self.lookups[0], self.flight, self.cancel),
                                       name="flightwall-radio-lookup", daemon=True)
        self.worker.start()

    def _lookup(self, entry, flight, cancel):
        from .broadcastify_radio import KEY, _reserve, recognize
        hint, token, _, first, last = entry

        def valid():
            return (not cancel.is_set() and time.monotonic() < self.deadline
                    and self.lookup_version == _lookup_version(self.root, flight.key)
                    and entry in _missing(self.root, flight, datetime.now(timezone.utc)))

        def reserve(**charges):
            return valid() and _reserve(self.root, token, **charges)

        result, message = None, "NO UNIQUE MATCH / SKIPPED"
        try:
            credentials = read_private_exchange(self.root, KEY, 4096)
            secret = read_private_exchange_bytes(self.root, "openai.key", 1024).decode("ascii").strip()
            if not reserve(polls=1):
                message = "REVIEW LIMIT OR ACCESS CHANGED"
                return
            rows = candidates(hint, api.archive(credentials, hint.group, first, last))
            ident = callsign(flight.number)
            verified = {}
            for row in rows:
                if not first <= row.ts <= last or any(
                        m.group == row.group and m.ts == row.ts for m in self.rows):
                    continue
                if not reserve(clips=1):
                    message = "REVIEW LIMIT OR ACCESS CHANGED"
                    return
                clip = recognize(row, secret, ident, valid, reserve)
                if clip and valid() and hint.agrees(clip.text, ident):
                    clip.pcm = b""
                    verified[clip.digest] = clip
                else:
                    message = "COULD NOT CONFIRM THE WORDS"
            if len(verified) == 1:
                result = next(iter(verified.values()))
        except api.Backoff:
            message = "ARCHIVE ACCESS LIMITED / TRY LATER"
        except Exception:
            message = "LOOKUP UNAVAILABLE / RETRY LATER"
        finally:
            if not cancel.is_set():
                self.pending = cancel, result, message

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
        self.worker = threading.Thread(target=self._play, args=(self.rows[self.index], self.cancel, self._captions),
                                       name="flightwall-review", daemon=True)
        self.worker.start()

    def _prepare_caption(self, item, speech, captions, valid, report):
        """One attempt per verified recording, including failed speech requests."""
        from .broadcastify_radio import _reserve

        if item.digest in captions:
            return
        # This dictionary belongs only to the current open Radio Only visit.
        # Closing the list detaches it even if a request is still in flight.
        captions[item.digest] = None
        try:
            version = _speech_key_version(self.root)
            ident = callsign(self.flight.number)
            seconds = (len(speech) + 31999) // 32000  # 16 kHz mono s16le
            if not version or not ident or not 1 <= seconds <= 20:
                return
            key = read_private_exchange_bytes(self.root, "openai.key", 1024).decode("ascii").strip()
            if (not key or not key.isprintable() or " " in key or not valid()
                    or version != _speech_key_version(self.root)
                    or not _reserve(self.root, item.token, seconds=seconds)):
                return
            if not valid() or version != _speech_key_version(self.root):
                return
            report("PREPARING AI CAPTION...")
            words = audio.transcribe(key, speech)
            if (valid() and version == _speech_key_version(self.root) and matches(words, ident)
                    and words.isprintable()):
                captions[item.digest] = (version, words)
        except Exception:
            # No speech error, provider response, text or key in logs.
            # The original recording still has its own independent verification.
            return

    def _play(self, item, cancel, captions):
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
                report("ARCHIVE PENDING / TRY AFTER 11 MIN")
                return
            credentials = read_private_exchange(self.root, KEY, 4096)
            if not valid():
                return
            if not _reserve(self.root, item.token, polls=1):
                report("REVIEW LIMIT REACHED")
                return
            if not valid():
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
                report("REVIEW LIMIT REACHED")
                return
            if not valid():
                return
            raw = api.download(rows[0])
            if not valid():
                return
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
            self._prepare_caption(item, pair[1], captions, valid, report)
            if not valid():
                return
            report("PLAYING ON TV")
            ok = play_hdmi(pair[0], cancel)
            self.completed = bool(ok) and valid()
            report("FINISHED / ENTER TO REPLAY" if self.completed else "OUTPUT INTERRUPTED / RETRY")
        except api.Backoff:
            report("ARCHIVE ACCESS LIMITED / TRY LATER")
        except api.Unavailable:
            report("ARCHIVE UNAVAILABLE / RETRY")
        except Exception:
            report("CALL UNAVAILABLE / RETRY")
