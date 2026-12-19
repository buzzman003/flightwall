"""Local, opt-in Atlanta radio for one operating day. No media or text on disk."""
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
import threading
import time
from zoneinfo import ZoneInfo

from . import broadcastify_api as api, broadcastify_audio as audio
from .airframes_listen import _generation, live_leg
from .airframes_output import play_hdmi
from .broadcastify_match import matches
from .config import private_json
from .echo_timers import read_private_exchange, read_private_exchange_bytes
from .flight_alerts import stamp
from .flight_history import flight_key
from .flight_radio import callsign
from .flight_scene_data import flight_scene
from .operating_map import distance_miles
from .shopping import _file_lock
from .rotation_grants import leg_id, permits, legs as rotation_legs, MAX_BYTES


GRANT = "broadcastify-listen.json"
KEY = "broadcastify-calls.key"
USAGE = "broadcastify-usage.json"
_FILES = (GRANT, KEY, "openai.key")
_LOCK = threading.Lock()
_AGE = 900
_LIMITS = {"polls": 700, "clips": 900, "seconds": 3600}


def granted(root, token, departure, now):
    grant = read_private_exchange(root, GRANT, MAX_BYTES)
    if isinstance(grant, dict) and grant.get("schema") == 2:
        return permits(grant, token, departure, now)
    if (not isinstance(grant, dict) or set(grant) != {"schema", "timezone", "operating_day", "legs"}
            or type(grant["schema"]) is not int or grant["schema"] != 1
            or not isinstance(grant["legs"], list) or not 1 <= len(grant["legs"]) <= 12
            or token not in grant["legs"] or now.utcoffset() is None):
        return False
    zone = ZoneInfo(grant["timezone"])
    return (now.astimezone(zone).date().isoformat() == grant["operating_day"]
            == stamp(departure).astimezone(zone).date().isoformat())


def _reserve(root, token, **charges):
    """Reserve before spending. The developer account's dollar cap also applies."""
    with _file_lock(root, ".broadcastify.lock", _LOCK):
        try:
            usage = read_private_exchange(root, USAGE, 8192)
        except FileNotFoundError:
            usage = {}
        if not isinstance(usage, dict):
            return False
        counts = usage.get(token, dict.fromkeys(_LIMITS, 0))
        if not isinstance(counts, dict) or counts.keys() != _LIMITS.keys():
            return False
        for name, limit in _LIMITS.items():
            if type(counts[name]) is not int or not 0 <= counts[name] <= limit:
                return False
            counts[name] += charges.get(name, 0)
            if counts[name] > limit:
                return False
        usage[token] = counts
        # A replacement grant can drop the previous day's opaque counters.
        grant = read_private_exchange(root, GRANT, MAX_BYTES)
        legs = rotation_legs(grant) if grant.get("schema") == 2 else grant["legs"]
        if token not in legs:
            return False
        private_json(root / USAGE, {k: v for k, v in usage.items() if k in legs})
        return True


def channels(scene, now):
    """Use the airport side of the current leg, never infer a tuned frequency."""
    phase = scene["phase"]
    if phase == "airborne":
        if (scene["origin"] == "ATL" and
                distance_miles((scene["longitude"], scene["latitude"]), scene["origin_lonlat"]) <= 65):
            roles = ("DEP", "TWR")
        elif scene["destination"] == "ATL" and scene["remaining_miles"] <= 100:
            roles = ("APP", "TWR", "GND") if scene["remaining_miles"] <= 12 else ("APP", "TWR")
        else:
            return ()
    elif scene["origin"] == "ATL" and phase in ("gate_out", "taxi_out"):
        if phase == "gate_out" and (stamp(scene["ground_event_at"]) - now).total_seconds() > 900:
            roles = ("CLD",)
        else:
            roles = ("GND", "TWR", "CLD") if phase == "gate_out" else ("GND", "TWR", "DEP")
    elif scene["destination"] == "ATL" and phase in ("rollout", "taxi_in", "gate_in"):
        roles = ("GND", "TWR")
    else:
        return ()
    return tuple(g for role in roles for g, channel in api.CHANNELS.items() if role == channel[0])


@dataclass
class Clip:
    group: str
    ts: int
    text: str = field(repr=False)
    pcm: bytes = field(repr=False)

    def caption(self, now):
        role, khz = api.CHANNELS[self.group]
        return dict(id=f"bc-{self.group}-{self.ts}", source="Broadcastify", playing=True, text=self.text,
                    at=datetime.fromtimestamp(self.ts, timezone.utc).isoformat(),
                    age_minutes=int(now.timestamp() - self.ts) // 60,
                    channel=f"ATL {role} {khz / 1000:.3f}")


def recognize(call, key, ident, allowed, reserve, report=lambda event: None):
    """No target or household context goes to the speech service."""
    pair = audio.decode(api.download(call))
    if not pair or not allowed():
        report("decode_or_expired")
        return None
    pcm, speech = pair
    if not reserve(seconds=(len(speech) + 31999) // 32000):
        return None
    words = audio.transcribe(key, speech)
    report("transcribed" if words else "no_transcript")
    if matches(words, ident) and allowed():
        report("matched")
        return Clip(call.group, call.ts, "".join(c for c in words if c.isprintable())[:200], pcm)
    return None


class _Receiver:
    """One worker for a live leg. The display renews a short lease while rotating."""

    def __init__(self, root, key, ident, departure, token, groups, recent):
        self.root, self.key, self.ident = root, key, ident
        self.departure, self.token, self.groups = departure, token, groups
        self.generation = self._files()
        self.deadline = time.monotonic() + 4
        self.cancel = threading.Event()
        self.ready = deque(maxlen=8)
        self.recent = recent
        self.worker = threading.Thread(target=self._run, name="flightwall-atl-receiver", daemon=True)

    def _files(self):
        return tuple(_generation(self.root / name) for name in _FILES)

    def report(self, event):
        # Separate from billing. Counters only, never text, URLs, audio or IDs
        # supplied by the radio provider. No synchronous I/O on the render thread.
        try:
            with _file_lock(self.root, ".broadcastify.lock", _LOCK):
                name = "broadcastify-results.json"
                try:
                    stats = read_private_exchange(self.root, name, 16384)
                except FileNotFoundError:
                    stats = {}
                row = stats.setdefault(self.token, {})
                row[event] = int(row.get(event, 0))+1
                row["updated"] = int(time.time())
                recent = sorted(stats, key=lambda k: stats[k]["updated"])[-12:]
                private_json(self.root/name, {k:stats[k] for k in recent})
        except (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError, RecursionError):
            pass

    def output(self, pcm, cancel):
        played = play_hdmi(pcm, cancel)
        self.report("output_complete" if played else "interrupted" if cancel.is_set() else "output_failed")

    def allowed(self):
        try:
            return (not self.cancel.is_set() and time.monotonic() < self.deadline
                    and self.generation == self._files()
                    and granted(self.root, self.token, self.departure, datetime.now(timezone.utc)))
        except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError):
            return False

    def reserve(self, **charges):
        if not self.allowed() or not _reserve(self.root, self.token, **charges):
            self.cancel.set()
            return False
        return True

    def _run(self):
        try:
            self._receive()
        except Exception:
            # No exception details from a provider, URL, key or transcript in logs.
            self.cancel.set()

    def _receive(self):
        credentials = read_private_exchange(self.root, KEY, 4096)
        secret = read_private_exchange_bytes(self.root, "openai.key", 1024).decode("ascii").strip()
        attempts, polls, seen, waiting = {}, {}, {}, deque(maxlen=100)
        next_poll = 0.
        while self.allowed():
            now = int(time.time())
            groups = self.groups
            if groups and time.monotonic() >= next_poll:
                group = min(groups, key=lambda g: attempts.get(g, 0))
                if not self.reserve(polls=1):
                    return
                attempts[group] = now
                # Overlap for delayed receiver uploads. Dedup before decoding.
                since = max(now - 300, polls.get(group, now - 65) - 20)
                try:
                    rows = api.live(credentials, group, since, now)
                except api.Backoff:
                    next_poll = time.monotonic() + 300
                except api.Unavailable:
                    next_poll = time.monotonic() + 20
                else:
                    next_poll = time.monotonic() + max(5., 36 / len(groups))
                    polls[group] = now
                    seen = {k: t for k, t in seen.items() if now - t < _AGE}
                    for row in rows:
                        uid = (row.group, row.ts)
                        if uid not in seen:
                            seen[uid] = row.ts
                            waiting.append(row)
            if not waiting:
                self.cancel.wait(.4)
                continue
            row = waiting.popleft()
            signature = (row.group, row.ts)
            if not 0 <= time.time() - row.ts < _AGE or signature in self.recent:
                continue
            if not self.reserve(clips=1):
                return
            self.recent.append(signature)
            clip = recognize(row, secret, self.ident, self.allowed, self.reserve, self.report)
            if clip:
                self.ready.append(clip)
            del clip, row


class BroadcastifyRadio:
    def __init__(self, root):
        self.root = root
        self.receiver = self.playing = self.clip = None
        self.check_at = 0.
        self.cancel = threading.Event()
        self.recent = deque(maxlen=1200)

    def stop(self):
        self.cancel.set()
        self.playing = self.clip = None

    def close(self):
        self.stop()
        if self.receiver:
            self.receiver.cancel.set()
            self.receiver.ready.clear()
            self.receiver = None

    def observe(self, status, config, now, tick, permitted):
        """Only a real, eligible operating scene in the visible deck can listen."""
        if not permitted or not self.root or config.get("guest_mode") is not False or config.get("demo") is not False:
            self.close()
            return
        if self.receiver and self.receiver.key != flight_key(status):
            self.close()
        if tick < self.check_at:
            return
        self.check_at = tick + 1
        try:
            scene = flight_scene(status, now, config)
            state = dict(status, view="flight_scene", demo=status.get("snapshot", {}).get("demo"))
            departure = scene and live_leg(state, scene, config)
            ident = callsign(scene["number"]) if departure else None
            key = flight_key(status)
            if not ident or not key or "ATL" not in (scene["origin"], scene["destination"]):
                self.close()
                return
            token = leg_id(ident, scene["origin"], scene["destination"], departure)
            groups = channels(scene, now)
            job = self.receiver
            if job and job.cancel.is_set() and job.token == token:
                self.close()
                self.check_at = tick + 300
                return
            if job and job.token == token and job.allowed():
                job.groups = groups
                job.deadline = time.monotonic() + 4
                while job.ready and now.timestamp() - job.ready[0].ts >= _AGE:
                    job.ready.popleft()
                if not groups and not job.ready and not self.playing:
                    self.close()
                return
            self.close()
            if groups and granted(self.root, token, departure, now):
                self.receiver = _Receiver(self.root, key, ident, departure, token, groups, self.recent)
                self.receiver.worker.start()
        except (OSError, ValueError, TypeError, KeyError, RecursionError, RuntimeError, OverflowError):
            self.close()
            self.check_at = tick + 30

    def present(self, scene, key, departure, now):
        """Audio starts on a new matching, focused frame, including a pinned card."""
        job = self.receiver
        if (not job or not departure or departure != job.departure or key != job.key
                or callsign(scene.get("number")) != job.ident or job.cancel.is_set()
                or time.monotonic() >= job.deadline or scene.get("history_replay")
                or scene.get("taxi_replay") or scene.get("preview")):
            self.stop()
            return False
        if self.playing and not self.playing.is_alive():
            self.stop()
        while not self.playing and job.ready:
            clip = job.ready.popleft()
            if not 0 <= now.timestamp() - clip.ts < _AGE or not job.allowed():
                continue
            self.clip = clip
            self.cancel = threading.Event()
            self.playing = threading.Thread(target=job.output, args=(clip.pcm, self.cancel),
                                            name="flightwall-atl-hdmi", daemon=True)
            try:
                self.playing.start()
            except RuntimeError:
                self.stop()
                return False
        if self.playing:
            scene["radio"] = self.clip.caption(now)
            return True
        return False
