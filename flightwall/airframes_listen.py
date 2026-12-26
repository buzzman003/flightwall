"""One recent Airframes call, directly from the archive to local HDMI.

Opt-in is private and date limited. Neither the signed link nor the media
ever crosses the display API, enters the replay store or reaches a log.
"""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from http.client import HTTPSConnection
import re
import threading
import time
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from .airframes import AirframesClient, archive_binding, channel_label
from .airframes_output import decode_ogg, play_hdmi
from .echo_timers import read_private_exchange
from .flight_alerts import operating_ident, stamp
from .rotation_grants import permits, MAX_BYTES


OPT_IN = "airframes-live-listen.json"
_HOST = "fsn1.your-objectstorage.com"
_MAX = 1_000_000
_AGE = timedelta(minutes=15)
_PHASES = {"gate_out", "taxi_out", "airborne", "rollout", "taxi_in", "gate_in"}


def live_leg(state, scene, config):
    """Called only by the focused native display after current scene validation."""
    leg = state.get("operating_flight")
    status = state.get("operating_status")
    if (not isinstance(leg, dict) or not isinstance(status, dict)
            or state.get("view") != "flight_scene" or state.get("demo") is not False
            or config.get("demo") is not False or config.get("guest_mode") is not False
            or config.get("flightaware_enabled") is not True
            or leg.get("deadhead") is not False or not leg.get("id") or not status.get("provider_flight_id")
            or status.get("flight_id") != leg["id"] or status.get("status") != "fresh"
            or any(status.get(k) is True for k in ("cancelled", "diverted", "blocked"))
            or status.get("phase") in ("blocked", "tracking_ended")
            or status.get("number") != leg.get("number")
            or any(not leg.get(k) or leg[k] != status.get(k) or leg[k] != scene.get(k)
                   for k in ("origin", "destination"))
            or scene.get("phase") not in _PHASES
            or any(scene.get(k) for k in ("preview", "taxi_replay", "history_replay"))):
        return None
    try:
        if scene.get("number") == operating_ident(leg, config.get("airline")):
            return leg.get("start")
    except ValueError:
        pass
    return None


def _permitted(root, departure, now, token=None):
    if not isinstance(now, datetime):
        return False
    try:
        grant = read_private_exchange(root, OPT_IN, MAX_BYTES)
        if isinstance(grant, dict) and grant.get("schema") == 2:
            return permits(grant, token, departure, now)
        if (not isinstance(grant, dict) or set(grant) != {"schema", "operating_day", "timezone"}
                or type(grant["schema"]) is not int or grant["schema"] != 1
                or not isinstance(grant["timezone"], str)
                or not re.fullmatch(r"[A-Za-z_]+(?:/[A-Za-z_]+){0,2}", grant["timezone"])):
            return False
        zone = ZoneInfo(grant["timezone"])
        return (now.utcoffset() is not None and now.astimezone(zone).date().isoformat()
                == grant["operating_day"] == stamp(departure).astimezone(zone).date().isoformat())
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
        return False


def _signed_path(url):
    if (not isinstance(url, str) or not 1 <= len(url) <= 4096 or not url.isascii()
            or not url.isprintable() or " " in url or "\\" in url or "#" in url):
        return None
    try:
        address = urlsplit(url)
        if (address.scheme != "https" or address.netloc != _HOST
                or not re.fullmatch(r"/airframes-atc-audio/[A-Za-z0-9_./:~%-]+\.opus", address.path)
                or ".." in address.path or re.search(r"%(?:2e|2f|5c|25)", address.path, re.I)):
            return None
        params = parse_qs(address.query, strict_parsing=True, keep_blank_values=True, max_num_fields=16)
        if (params.get("X-Amz-Algorithm") != ["AWS4-HMAC-SHA256"]
                or params.get("X-Amz-SignedHeaders") != ["host"]
                or len(params.get("X-Amz-Signature", [])) != 1
                or not re.fullmatch("[0-9a-f]{64}", params["X-Amz-Signature"][0])):
            return None
        return address.path + "?" + address.query
    except ValueError:
        return None


def _match(rows, caption, callsign, heard):
    """A callsign alone cannot distinguish repeated calls on the same channel."""
    matches = []
    for row in rows:
        if not isinstance(row, dict) or row.get("frequencyId") != caption["frequency"]:
            continue
        words = row.get("transcript")
        duration = row.get("durationMs")
        if (not isinstance(words, dict) or words.get("callsigns") != [callsign]
                or type(duration) is not int or not 0 < duration <= 25000
                or type(row.get("audioOffsetMs")) is not int or row["audioOffsetMs"] != 0):
            continue
        try:
            start = stamp(row.get("startedAt"))
        except (ValueError, TypeError, OverflowError):
            continue
        # Captions follow the spoken call. Allow receiver timestamp jitter.
        lag = (heard - start).total_seconds()
        if not -1 <= lag <= duration / 1000 + 5:
            continue
        token = archive_binding(row.get("feedId"), row["frequencyId"], heard, callsign, words.get("text"))
        if token and sha256(token.encode()).hexdigest()[:32] == caption["id"]:
            matches.append((_signed_path(row.get("audioUrl")), duration))
    return matches[0] if len(matches) == 1 and matches[0][0] else None


def _download(path, cancel):
    """No redirects, bearer, user-controlled host, filenames or subprocess URLs."""
    if cancel.is_set():
        return None
    deadline = time.monotonic() + 5
    conn = HTTPSConnection(_HOST, timeout=3)
    try:
        conn.request("GET", path, headers={"Accept": "audio/ogg, audio/opus, application/octet-stream"})
        with conn.getresponse() as response:
            if (response.status != 200 or response.getheader("Content-Encoding", "identity") != "identity"
                    or not 0 < int(response.getheader("Content-Length", "0")) <= _MAX):
                return None
            expected = int(response.getheader("Content-Length"))
            body = bytearray()
            while not cancel.is_set() and time.monotonic() < deadline and len(body) < expected:
                block = response.read1(min(65536, expected-len(body)))
                if not block:
                    return None
                body.extend(block)
            if not cancel.is_set() and time.monotonic() < deadline and len(body) == expected:
                return bytes(body)
    finally:
        conn.close()


def _generation(path):
    info = path.lstat()
    return (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size, info.st_mode)


class LiveCall:
    """A private worker can prepare a single call. Only a new live frame can start it."""
    def __init__(self, root, departure, callsign, caption, now, token=None):
        self.token = token
        self.cancel = threading.Event()
        self.ready = threading.Event()
        self.start = threading.Event()
        self.playing = threading.Event()
        self.done = threading.Event()
        self.completed = False
        self.archive_pending = False
        self.root = root
        self.departure = departure
        self.ident = callsign
        self.heard = stamp(caption["at"])
        self.generation = self._files()
        self.limit = time.monotonic() + 9
        self.next_check = 0.
        self.worker = threading.Thread(target=self._run, args=(caption, now),
                                       name="flightwall-hdmi-call", daemon=True)

    def _files(self):
        return (_generation(self.root/"airframes.key"), _generation(self.root/OPT_IN))

    def _allowed(self, now):
        try:
            return (not self.cancel.is_set() and self._files() == self.generation
                    and _permitted(self.root, self.departure, now, self.token))
        except OSError:
            return False

    @classmethod
    def begin(cls, root, departure, callsign, caption, now, token=None, *, retry_generation=None):
        try:
            if (not departure or not isinstance(callsign, str) or not re.fullmatch(r"DAL[1-9][0-9]{0,3}", callsign)
                    or caption.get("source") != "Airframes.io" or not channel_label(caption.get("frequency"))
                    or not timedelta(0) <= now - stamp(caption["at"]) < _AGE
                    or not _permitted(root, departure, now, token)):
                return None
            job = cls(root, departure, callsign, caption, now, token)
            if retry_generation is not None and job.generation != retry_generation:
                return None
            job.worker.start()
            return job
        except (KeyError, TypeError, RuntimeError, OSError, ValueError, OverflowError):
            return None

    def _run(self, caption, now):
        try:
            if not self._allowed(now):
                return
            client = AirframesClient(self.root)
            rows = client.transmissions(caption["frequency"], self.heard, now)
            match = _match(rows, caption, self.ident, self.heard)
            # Captions can precede indexing. Retry only a successful lookup
            # missing the call, never ambiguous audio, errors or throttling.
            if not match and client.status == "ready" and not any(
                    isinstance(r.get("transcript"), dict)
                    and self.ident in (r["transcript"].get("callsigns") or ()) for r in rows):
                self.archive_pending = self._allowed(now)
            del rows
            if not match or time.monotonic() >= self.limit or not self._allowed(now):
                return
            path, duration = match
            data = _download(path, self.cancel)
            del path, match
            if not data or self.cancel.is_set():
                return
            pcm = decode_ogg(data, duration)
            del data
            if not pcm or self.cancel.is_set() or time.monotonic() >= self.limit:
                return
            self.ready.set()
            if (self.start.wait(timeout=1.5) and self._allowed(datetime.now(timezone.utc))
                    and not self.cancel.is_set()):
                self.playing.set()
                self.completed = bool(play_hdmi(pcm, self.cancel))
        except Exception:
            # Keep errors, provider payloads and signed links out of tracebacks.
            pass
        finally:
            self.playing.clear()
            self.done.set()

    def advance(self, departure, ident, now):
        """Recheck focus/leg via the caller, plus consent and credentials mid-call."""
        tick = time.monotonic()
        if (self.done.is_set() or self.cancel.is_set() or departure != self.departure or ident != self.ident
                or tick >= self.limit or not timedelta(0) <= now-self.heard < _AGE):
            self.stop()
            return False
        if tick >= self.next_check or (self.ready.is_set() and not self.start.is_set()):
            if not self._allowed(now):
                self.stop()
                return False
            self.next_check = tick + .2
        if self.ready.is_set() and not self.start.is_set():
            self.limit = tick + 31
            self.start.set()
        return True

    def stop(self):
        self.cancel.set()
        self.start.set()
