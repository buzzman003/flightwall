"""Local, opt-in Atlanta radio for one operating day. No media or text on disk."""
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from math import isfinite
import threading
import time
from zoneinfo import ZoneInfo

from . import broadcastify_api as api, broadcastify_audio as audio
from .airframes import handoff_khz
from .atl_radio import listening_hint
from .airframes_listen import _generation, live_leg
from .airframes_output import hdmi_playback_budget, play_hdmi
from .broadcastify_match import matches, unresolved
from .config import private_json
from .echo_timers import read_private_exchange, read_private_exchange_bytes
from .flight_alerts import stamp
from .flight_history import flight_key
from .flight_radio import callsign
from .flight_scene_data import flight_scene
from .operating_map import distance_miles
from .shopping import _file_lock
from .rotation_grants import (EARLY_TRACKING_FILE, HIGHLIGHTS_FILE, highlight_permitted,
                              leg_id, permits, legs as rotation_legs, MAX_BYTES)


GRANT = "broadcastify-listen.json"
KEY = "broadcastify-calls.key"
USAGE = "broadcastify-usage.json"
_FILES = (GRANT, KEY, "openai.key")
_LOCK = threading.Lock()
_AGE = 900
_LIMITS = {"polls": 700, "clips": 900, "seconds": 3600}
# Records read from an archive can be billable even when already seen.
# Replace a few normal poll slots, never issue a second request in a slot.
# The archive clamps its upper bound to ten minutes ago. Allow a little
# clock skew, keeping the entire interval inside the 15-minute live queue.
_ARCHIVE_DELAY = 610
_CATCHUP_SECONDS = 180
_CATCHUP_INTERVAL = 360
_CATCHUPS_PER_CHANNEL = 3
_TARGET_INTERVAL = 165
_HDMI_BYTES_PER_SECOND = 48_000 * 2 * 2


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


def _reserve(root, token, *, alternate=False, live_scan=False, **charges):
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
        # Near exhaustion keep one on-demand review per saved match
        # (plus two retries) within, never on top of, the existing cap.
        if live_scan and any(k in charges and counts[k] > _LIMITS[k]-26 for k in ("polls", "clips")):
            from .radio_review import review_allowance
            keep = review_allowance(root, token, datetime.now(timezone.utc))
            if any(k in charges and counts[k] > _LIMITS[k]-keep for k in ("polls", "clips")):
                return False
        # Leave the final third of the leg's speech allowance for new calls.
        if alternate and counts["seconds"] > _LIMITS["seconds"] * 2 // 3:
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


def priority_channels(scene, now):
    """Hints affect scan order only. Never accept audio based on location."""
    if any(scene.get(k) for k in ("preview", "history_replay", "taxi_replay", "taxi_gap")):
        return ()
    khz = set()
    link = scene.get("datalink")
    if (isinstance(link, dict) and link.get("direction") == "uplink"
            and type(link.get("age_minutes")) is int and 0 <= link["age_minutes"] < 15
            and "Airframes.io" in str(link.get("source"))):
        khz.add(handoff_khz(link.get("excerpt")))
    hint = listening_hint(scene, now, include_threshold=True)
    if hint:
        khz.add(int(hint.split()[-1].replace(".", "")))
    return tuple(g for g, (_, frequency) in api.CHANNELS.items() if frequency in khz)


def _surface_channels(scene, groups):
    """Cover final, rollout, taxi and initial climb even without a runway fix."""
    phase = scene["phase"]
    if phase in ("taxi_in", "taxi_out", "rollout"):
        roles = ("TWR", "GND")
    elif phase == "airborne" and scene["destination"] == "ATL" and scene["remaining_miles"] <= 20:
        roles = ("APP", "TWR")
    elif phase == "airborne" and scene["origin"] == "ATL" and distance_miles(
            (scene["longitude"], scene["latitude"]), scene["origin_lonlat"]) <= 20:
        roles = ("DEP", "TWR")
    else:
        return ()
    return tuple(g for g in groups if api.CHANNELS[g][0] in roles)


def _next_group(groups, priority, attempts, now):
    # Every group gets a first pass. Then weight by time since last visit.
    return max(groups, key=lambda g: (g not in attempts,
                                      (now-attempts.get(g, now-1)) * (3 if g in priority else 1)))


@dataclass
class Clip:
    group: str
    ts: int
    text: str = field(repr=False)
    pcm: bytes = field(repr=False)
    digest: str = field(default="", repr=False)

    def caption(self, now):
        role, khz = api.CHANNELS[self.group]
        return dict(id=f"bc-{self.group}-{self.ts}", source="Broadcastify", playing=True, text=self.text[:200],
                    at=datetime.fromtimestamp(self.ts, timezone.utc).isoformat(),
                    age_minutes=int(now.timestamp() - self.ts) // 60,
                    channel=f"ATL {role} {khz / 1000:.3f}")


def recognize(call, key, ident, allowed, reserve, report=lambda event: None):
    """No target or household context goes to the speech service."""
    raw = api.download(call)
    pair = audio.decode(raw)
    if not pair or not allowed():
        report("decode_or_expired")
        return None
    pcm, speech = pair
    if not reserve(seconds=(len(speech) + 31999) // 32000):
        return None
    words = audio.transcribe(key, speech)
    report("transcribed" if words else "no_transcript")
    # No target in either prompt. A missing response, competing flight,
    # or revoked grant must never initiate another paid transcription.
    if unresolved(words) and allowed():
        original = audio.original_speech(raw)
        if original and allowed() and reserve(alternate=True, seconds=(len(original) + 31999) // 32000):
            report("alternate_attempt")
            words = audio.transcribe(key, original, spoken_numbers=True)
            if matches(words, ident) and allowed():
                report("alternate_matched")
    if matches(words, ident) and allowed():
        report("matched")
        # A pilot may read back the clearance before the callsign. The
        # bookmark and highlights both recheck the full in-memory match.
        return Clip(call.group, call.ts, "".join(c for c in words if c.isprintable()), pcm,
                    sha256(raw).hexdigest())
    return None


@dataclass(frozen=True, repr=False)
class _Replay:
    key: str
    ident: str
    departure: str
    token: str
    clip: Clip
    generation: tuple
    zone: ZoneInfo

    def current(self, now, generation):
        return (self.generation == generation and now.utcoffset() is not None
                and self.clip.ts <= now.timestamp()
                and stamp(self.departure).astimezone(self.zone).date() == now.astimezone(self.zone).date())

    def belongs(self, scene):
        return (scene["history_key"] == self.key and callsign(scene["number"]) == self.ident
                and leg_id(self.ident, scene["origin"], scene["destination"], self.departure) == self.token
                and scene["reel_start"] <= self.clip.ts < scene["reel_end"])


class _ReplayStore:
    """One process, at most eight short exact matches across all opted-in legs."""

    def __init__(self, root):
        self.root = root
        self.lock = threading.Lock()
        self.items = deque(maxlen=8)

    def generation(self):
        # Always require the live grant and keys. Both replay files are
        # optional, but editing or removing either drops previously queued audio.
        live = tuple(_generation(self.root / name) for name in _FILES)
        def optional(name):
            try:
                return _generation(self.root / name)
            except FileNotFoundError:
                return None
        return live + (optional(EARLY_TRACKING_FILE), optional(HIGHLIGHTS_FILE))

    def remember(self, job, clip):
        # Only the receiver worker reaches here after successful recognition.
        # An absent replay grant must not disturb normal live listening.
        try:
            gen = self.generation()
            if (gen[:len(_FILES)] != job.generation or not job.allowed() or not matches(clip.text, job.ident)
                    or not job.key or clip.group not in api.CHANNELS
                    or not 0 < len(clip.pcm) <= 20 * _HDMI_BYTES_PER_SECOND):
                return
            live = read_private_exchange(self.root, GRANT, MAX_BYTES)
            now = datetime.now(timezone.utc)
            from .radio_review import remember
            remember(self.root, job, clip, now)
            if not highlight_permitted(self.root, job.token, job.departure, now, live["timezone"]):
                return
            zone = ZoneInfo(live["timezone"])
            start = stamp(job.departure).astimezone(zone)
            if (not 0 <= now.timestamp()-clip.ts < _AGE
                    or clip.ts < start.timestamp()-3600
                    or datetime.fromtimestamp(clip.ts, zone).date() != start.date()
                    or self.generation() != gen):
                return
            item = _Replay(job.key, job.ident, job.departure, job.token, clip, gen, zone)
            with self.lock:
                self.items.append(item)
        except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError):
            return

    def current(self, now, playing=None):
        # Replacing either grant or a credential invalidates all old clips.
        with self.lock:
            if not self.items and not playing:
                return (), False
            try:
                gen = self.generation()
                valid = tuple(r for r in self.items if r.current(now, gen))
                if len(valid) != len(self.items):
                    self.items.clear()
                    self.items.extend(valid)
                return valid, bool(playing and playing.current(now, gen))
            except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError):
                self.items.clear()
                return (), False

    def retry(self, item):
        # Requeue for an interrupted or failed highlight.
        try:
            with self.lock:
                if (item.current(datetime.now(timezone.utc), self.generation())
                        and item not in self.items and len(self.items) < self.items.maxlen):
                    self.items.append(item)
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            pass

    def take(self, item, now):
        """Recheck both private grants just before a one-time playback."""
        with self.lock:
            if (not highlight_permitted(self.root, item.token, item.departure, now, item.zone.key)
                    or not granted(self.root, item.token, item.departure, now)
                    or not item.current(now, self.generation())):
                self.items.clear()
                return False
            self.items.remove(item)
            return True


class _Receiver:
    """One worker for a live leg. The display renews a short lease while rotating."""

    def __init__(self, root, key, ident, departure, token, groups, recent, catchups, replays):
        self.root, self.key, self.ident = root, key, ident
        self.departure, self.token, self.groups = departure, token, groups
        self.priority = ()
        self.targets = {}
        self.surface = {}
        self.generation = self._files()
        self.deadline = time.monotonic() + 4
        self.cancel = threading.Event()
        self.ready = deque(maxlen=8)
        self.recent = recent
        self.catchups = catchups
        self.replays = replays
        self.worker = threading.Thread(target=self._run, name="flightwall-atl-receiver", daemon=True)

    def tune(self, groups, priority, now, surface=()):
        self.priority = priority if groups else ()
        self.groups = tuple(dict.fromkeys(self.priority + groups))
        # Keep recent ground/tower targets for delayed uploads after handoff.
        self.targets = {g:t for g,t in self.targets.items() if now-t < _AGE}
        self.targets.update(dict.fromkeys(self.priority, now))
        # Don't consume all the archive checks on preflight / distant
        # approach. Only supplement when the archive reaches these times.
        windows = {g:w for g,w in self.surface.items() if now-w[1] < _AGE}
        for group in surface:
            windows[group] = (windows.get(group, (now, now))[0], now)
        self.surface = windows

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
                recent = sorted(stats, key=lambda k: stats[k]["updated"])[-8:]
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

    def reserve(self, *, alternate=False, **charges):
        if not self.allowed() or not _reserve(self.root, self.token, alternate=alternate, live_scan=True, **charges):
            if not alternate:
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
        grant = read_private_exchange(self.root, GRANT, MAX_BYTES)
        start = stamp(self.departure).astimezone(ZoneInfo(grant["timezone"]))
        # Never backfill before the grant's local day or the preflight hour.
        midnight = start.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
        earliest = max(int(midnight.timestamp()), int(start.timestamp()) - 3600)
        attempts, polls, seen, waiting = {}, {}, {}, deque(maxlen=100)
        next_poll = 0.
        last_was_archive = False
        focused, retries = set(), set()
        while self.allowed():
            now = int(time.time())
            groups = self.groups
            targets = self.targets.copy()
            priority = self.priority
            # Keep the last 15 minutes searchable when leaving the ATL area.
            # A delayed check replaces a poll. Never overlap paid requests.
            delayed_start = now - _ARCHIVE_DELAY - _CATCHUP_SECONDS
            for g, (start, end) in self.surface.items():
                # Wait for the archive to reach the first actual observation.
                # Stop as soon as a scan has covered the handoff.
                if (start < now-_ARCHIVE_DELAY and now-end < _AGE
                        and self.catchups.get(g, (0, 0))[1]-_ARCHIVE_DELAY <= end):
                    targets[g] = max(end, targets.get(g, 0))
            allow_archive = not groups or not last_was_archive
            overdue = [g for g, t in targets.items() if g not in groups and g in polls
                       and allow_archive and now - self.catchups.get(g, (0, 0))[1] >= _TARGET_INTERVAL
                       and earliest <= delayed_start and now-t < _AGE]
            if (groups or overdue) and now >= earliest and time.monotonic() >= next_poll:
                group = (min(overdue, key=lambda g: self.catchups.get(g, (0, 0))[1])
                         if overdue else _next_group(groups, priority, attempts, now))
                # Start live. Occasionally use the group's recent archive
                # instead, to recover late uploads and calls before startup.
                since = max(earliest, now - 300, polls.get(group, now - 65) - 20)
                first_focus = group in priority and group not in focused
                if first_focus:
                    since = max(earliest, now-300)
                count, last = self.catchups.get(group, (0, 0))
                archive_end = now - _ARCHIVE_DELAY
                archive_start = archive_end - _CATCHUP_SECONDS
                targeted = group in targets
                # Overlap successive targeted windows, capped at 15 minutes of age.
                if targeted:
                    previous = last-_ARCHIVE_DELAY if last else archive_start
                    archive_start = max(earliest, now-_AGE+1, min(archive_start, previous, targets[group]-1))
                catchup = (allow_archive and not first_focus and group in polls and delayed_start >= earliest
                           and since > archive_end and
                           (targeted and now-last >= _TARGET_INTERVAL or
                            count < _CATCHUPS_PER_CHANNEL and now-last >= _CATCHUP_INTERVAL))
                if overdue and not catchup:
                    self.cancel.wait(.4)
                    continue
                if not self.reserve(polls=1):
                    return
                last_was_archive = catchup
                attempts[group] = now
                try:
                    if catchup:
                        self.catchups[group] = count + 1, now
                        rows = api.archive(credentials, group, archive_start, archive_end)
                    else:
                        rows = api.live(credentials, group, since, now)
                except api.Backoff:
                    self.report("archive_backoff" if catchup else "live_backoff")
                    next_poll = time.monotonic() + 300
                except api.Unavailable:
                    self.report("archive_unavailable" if catchup else "live_unavailable")
                    next_poll = time.monotonic() + 20
                else:
                    if catchup:
                        self.report("archive_ok")
                    else:
                        # An archive read says nothing about new live calls.
                        polls[group] = now
                        self.report("live_ok")
                        if first_focus:
                            focused.add(group)
                    if rows:
                        self.report(f"hits_{api.CHANNELS[group][1]}")
                    next_poll = time.monotonic() + max(5., 36 / max(1, len(groups)))
                    seen = {k: t for k, t in seen.items() if now - t < _AGE}
                    retries.intersection_update(seen)
                    for row in rows:
                        uid = (row.group, row.ts)
                        if uid not in seen or (catchup and uid in retries):
                            retries.discard(uid)
                            if len(waiting) == waiting.maxlen:
                                evicted, _ = waiting.popleft()
                                seen.pop((evicted.group, evicted.ts), None)
                                self.report("queue_full")
                            seen[uid] = row.ts
                            waiting.append((row, catchup))
            if not waiting:
                self.cancel.wait(.4)
                continue
            row, archived = waiting.popleft()
            signature = (row.group, row.ts)
            if not 0 <= time.time() - row.ts < _AGE:
                self.report("queue_expired")
                continue
            if signature in self.recent:
                continue
            if not self.reserve(clips=1):
                return
            def outcome(event):
                if not archived and event == "decode_or_expired":
                    retries.add(signature)
                self.report(event)
            clip = recognize(row, secret, self.ident, self.allowed, self.reserve, outcome)
            if signature not in retries:
                self.recent.append(signature)
            if clip:
                self.report(("recovered_" if archived else "live_") + str(api.CHANNELS[row.group][1]))
                self.ready.append(clip)
                self.replays.remember(self, clip)
            del clip, row


class BroadcastifyRadio:
    def __init__(self, root):
        self.root = root
        self.receiver = self.playing = self.clip = None
        self.check_at = 0.
        self.cancel = threading.Event()
        self.recent = deque(maxlen=1200)
        self.catchup_token = None
        self.catchups = {}
        self.replays = _ReplayStore(root)
        self.visit = self.replaying = None
        self.visit_used = False

    def stop(self):
        self.cancel.set()
        self.playing = self.clip = None
        self.visit = self.replaying = None
        self.visit_used = False

    def close(self, now=None):
        self.stop()
        self.replays.current(now or datetime.now(timezone.utc))
        if self.receiver:
            self.receiver.cancel.set()
            self.receiver.ready.clear()
            self.receiver = None

    def observe(self, status, config, now, tick, permitted):
        """Only a real, eligible operating scene in the visible deck can listen."""
        if not permitted or not self.root or config.get("guest_mode") is not False or config.get("demo") is not False:
            self.close(now)
            return
        if self.receiver and self.receiver.key != flight_key(status):
            self.close()
        if tick < self.check_at:
            return
        self.check_at = tick + 1
        self.replays.current(now)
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
            priority = priority_channels(scene, now) if groups else ()
            surface = _surface_channels(scene, groups) if groups else ()
            job = self.receiver
            if job and job.cancel.is_set() and job.token == token:
                self.close()
                self.check_at = tick + 300
                return
            if job and job.token == token and job.allowed():
                job.tune(groups, priority, int(now.timestamp()), surface)
                job.deadline = time.monotonic() + 4
                while job.ready and now.timestamp() - job.ready[0].ts >= _AGE:
                    job.ready.popleft()
                if not groups and not job.targets and not job.surface and not job.ready and not self.playing:
                    self.close()
                return
            self.close()
            if groups and granted(self.root, token, departure, now):
                # Brief display interruptions must not repeatedly rescan the
                # same billable interval. Keep only the current leg's timers.
                if token != self.catchup_token:
                    self.catchup_token, self.catchups = token, {}
                self.receiver = _Receiver(self.root, key, ident, departure, token, groups,
                                          self.recent, self.catchups, self.replays)
                self.receiver.tune(groups, priority, int(now.timestamp()), surface)
                self.receiver.worker.start()
        except (OSError, ValueError, TypeError, KeyError, RecursionError, RuntimeError, OverflowError):
            self.close()
            self.check_at = tick + 30

    def _play_reel(self, item, cancel):
        try:
            if play_hdmi(item.clip.pcm, cancel) is False:
                self.replays.retry(item)
        except Exception:
            self.replays.retry(item)

    def replay(self, scene, now):
        """One real-time call per visible day-reel visit. Never fetch or synthesize audio."""
        scene.pop("radio", None)
        try:
            start, end, elapsed = scene["reel_start"], scene["reel_end"], scene["reel_elapsed"]
            if (scene.get("day_reel") is not True or scene.get("history_replay") is not True
                    or scene.get("preview") or scene.get("taxi_replay")
                    or not all(type(v) in (float, int) and isfinite(v) for v in (start, end, elapsed))
                    or not 0 < start < end <= now.timestamp()+1 or not 0 <= elapsed < 30
                    or not start-1 <= stamp(scene["now"]).timestamp() < end+1):
                self.stop()
                return False
            visit = (scene["history_key"], start, end)
            if visit != self.visit:
                self.close(now)
                self.visit = visit
            options, valid = self.replays.current(now, self.replaying)
            if self.playing:
                if not valid or not self.replaying.belongs(scene) or not self.playing.is_alive():
                    self.cancel.set()
                    self.playing = self.clip = self.replaying = None
                    return False
            elif not self.visit_used:
                item = min((r for r in options if r.belongs(scene)), key=lambda r: r.clip.ts, default=None)
                if item is None:
                    return False
                # Allow a second of frame jitter on top of the sink check,
                # wake tone, full-speed speech, silent tail and output drain.
                budget = hdmi_playback_budget(item.clip.pcm)
                offset = min(30*(item.clip.ts-start)/(end-start), 29.-budget)
                if elapsed < offset or elapsed + budget > 30:
                    return False
                if not self.replays.take(item, now):
                    return False
                self.visit_used = True
                self.replaying, self.clip = item, item.clip
                self.cancel = threading.Event()
                self.playing = threading.Thread(target=self._play_reel, args=(item, self.cancel),
                                                name="flightwall-reel-hdmi", daemon=True)
                self.playing.start()
            if self.playing:
                scene["radio"] = dict(self.clip.caption(now), age_minutes=None, replay=True)
                return True
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, OverflowError):
            self.stop()
        return False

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
