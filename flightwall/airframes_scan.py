"""Follow one recent handoff on a granted flight. Never retain Airframes audio."""
from array import array
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.client import HTTPException
import time

from . import airframes_listen as listen, broadcastify_audio as speech
from .airframes import AirframesClient, channel_label, _heard
from .broadcastify_match import matches
from .echo_timers import read_private_exchange, read_private_exchange_bytes
from .flight_radio import RadioCache
from .radio_handoff import nearby_airport, spoken, uplink, Target
from .rotation_grants import MAX_BYTES, permits


GRANT = "airframes-transcribe.json"
_FILES = (GRANT, listen.OPT_IN, "airframes.key")
_WINDOW = 300
_RECHECK_AT = 660
_LAST_SEARCH = 860
_MAX_AGE = 900


@dataclass(frozen=True, repr=False)
class Snippet:
    frequency: str
    ts: int
    text: str
    pcm: bytes = field(repr=False)
    generation: tuple
    cue_id: str = ""

    def caption(self, now):
        return dict(id=f"af-live-{self.ts}", source="Airframes.io", playing=True, ai=True,
                    channel=channel_label(self.frequency), text=self.text[:200],
                    at=datetime.fromtimestamp(self.ts, timezone.utc).isoformat(),
                    age_minutes=int(now.timestamp()-self.ts)//60)


def _mono(pcm):
    # decode_ogg returns bounded little-endian 48 kHz stereo. Downmix and
    # average three consecutive frames per 16 kHz speech sample.
    samples = array("h", pcm)
    return array("h", (sum(samples[i:i+6])//6 for i in range(0, len(samples)-5, 6))).tobytes()


def _candidate(row, frequency, now, earliest):
    if (not isinstance(row, dict) or row.get("frequencyId") != frequency
            or row.get("facilityId") != frequency.rsplit(":", 2)[0]
            or row.get("transcript") is not None or "transcript" not in row
            or type(row.get("audioOffsetMs")) is not int or row["audioOffsetMs"] != 0
            or type(row.get("durationMs")) is not int or not 900 <= row["durationMs"] <= 20000):
        return None
    when = _heard(row.get("startedAt"), now)
    if not when or not earliest <= when.timestamp() <= now.timestamp()-row["durationMs"]/1000:
        return None
    path = listen._signed_path(row.get("audioUrl"))
    if path:
        return when.timestamp(), path, row["durationMs"]


def _generation(root):
    return tuple(listen._generation(root/name) for name in _FILES)


class Follow:
    """The owning receiver provides a short display lease and a shared speech budget."""
    def __init__(self, job):
        self.job = job
        self.client = AirframesClient(job.root)
        self.data = self.voice = self.caption = None
        self.surface = self.anchor = None
        self.atl = False
        self.airport = None
        self.cursor = {}
        self.directory = {}
        self.seen = deque(maxlen=300)
        self.retry = deque(maxlen=25)
        self.rechecks = {}
        self.seconds = 0
        self.generation = None
        self.next_audio = 0
        self.ready = deque(maxlen=3)

    def scene(self, scene, now, atl, hint=None):
        self.atl = atl
        self.airport = nearby_airport(scene)
        # The taxi tracker emits this hint only for recent, consistent fixes.
        # Preserve the first timestamp so every frame doesn't start a new search.
        channel = None
        if atl and hint and hint.startswith(("ATL GND ", "ATL TWR ")):
            _, role, mhz = hint.split()
            channel = Target(role, int(mhz.replace(".", "")), "airport:KATL")
        elif self.airport:
            channel = Target(self.airport.role, None, self.airport.facility)
        if channel:
            if not self.surface or self.surface[1] != channel:
                self.surface = now, channel
        else:
            self.surface = None
        link = scene.get("datalink")
        target = uplink(link, atl, self.airport)
        if target:
            # Use the actual observation time when available, never the render time.
            at = now - 60 * link["age_minutes"]
            if "observed_at" in link:
                heard = _heard(link["observed_at"], datetime.fromtimestamp(now+1, timezone.utc))
                if not heard:
                    return
                at = int(heard.timestamp())
            self.data = at, target
        else:
            self.data = None

    def hear(self, words, at):
        hint = spoken(words, self.job.ident, self.atl, self.airport)
        if hint and (not self.voice or at > self.voice[0]):
            self.voice = at, hint

    def current(self, now, lifetime=_WINDOW, *, surface=False):
        # A newer switch supersedes an older instruction. Don't guess on a tie.
        items = [x for x in (self.data, self.voice, self.caption) if x and 0 <= now-x[0] < lifetime]
        position = self.surface if surface else None
        if position and not 0 <= now-position[0] < lifetime:
            position = None
        if not items:
            # A routine readback is weaker evidence than a handoff.
            if surface and not position and self.anchor and 0 <= now-self.anchor[0] < _WINDOW:
                return self.anchor
            return position
        stamp = max(t for t, _ in items)
        choices = {h for t, h in items if t == stamp}
        if len(choices) == 1:
            target = choices.pop()
            if (position and target.khz is None and position[1].role == target.role
                    and position[1].facility == target.facility):
                return stamp, position[1]
            return stamp, target

    def permitted(self, now):
        j = self.job
        return (j.allowed() and listen._permitted(j.root, j.departure, now, j.token)
                and self.client.enabled)

    def allowed(self, generation):
        try:
            j = self.job
            now = datetime.now(timezone.utc)
            return (generation is not None and self.permitted(now)
                    and _generation(j.root) == generation
                    and permits(read_private_exchange(j.root, GRANT, MAX_BYTES), j.token, j.departure, now))
        except (OSError, ValueError, KeyError, TypeError, RecursionError, OverflowError):
            return False

    def _captions(self, now, earliest):
        j = self.job
        self.anchor = None
        for row in reversed(RadioCache(j.root).rows(j.key, now)):
            if (row.get("source") != "Airframes.io" or row.get("single_callsign") is not True
                    or not channel_label(row.get("frequency")) or not matches(row["text"], j.ident)):
                continue
            at = int(datetime.fromisoformat(row["at"]).timestamp())
            if at < earliest:
                continue
            hint = spoken(row["text"], j.ident, self.atl, self.airport)
            if hint:
                self.caption = at, hint
                return
            # A single exact call heard on a Center frequency can seed a scan
            # when coverage switches from a captioned to an audio-only feeder.
            if self.anchor is None and row["frequency"].startswith("artcc:") and now.timestamp()-at < _WINDOW:
                facility, role, khz = row["frequency"].rsplit(":", 2)
                self.anchor = at, Target(role, int(khz), facility)
        self.caption = None

    def _resolve(self, target, now):
        """Choose at most one live feed per slot. Never substitute for an explicit switch."""
        facility = target.facility
        stamp, active = self.directory.get(facility, (0, set()))
        if now.timestamp()-stamp >= 180:
            rows = self.client._rows("frequencies", dict(facility_id=facility, status="active", limit=500), now)
            if self.client.status != "ready":
                return None
            active = {r["id"] for r in rows if r.get("facilityId") == facility
                      and r.get("status") == "active" and channel_label(r.get("id"))
                      and r["id"].rsplit(":", 2)[0] == facility and r.get("service") == r["id"].split(":")[2]
                      and type(r.get("liveFeedCount")) is int and r["liveFeedCount"] > 0}
            self.directory[facility] = now.timestamp(), active
            if not active:
                self.job.report("af_no_receiver")
        if not target.role and target.khz and facility.startswith("airport:"):
            candidates = [Target(role, target.khz, facility) for role in ("TWR", "GND")]
            unique = [item for item in candidates if item.frequency() in active]
            return unique[0] if len(unique) == 1 else None
        if target.khz is not None:
            return target if target.frequency() in active else None
        if target.role not in ("GND", "TWR") or not facility.startswith("airport:"):
            return None
        choices = sorted(f for f in active if f.startswith(f"{facility}:{target.role}:"))
        if not choices:
            return None
        index = self.cursor.get(target, 0)
        self.cursor[target] = index + 1
        return Target(target.role, int(choices[index % len(choices)].rsplit(":", 1)[1]), facility)

    def _recognize(self, candidate, frequency, secret, *, delayed=False):
        j = self.job
        ts, path, duration = candidate
        generation = self.generation
        if not self.allowed(generation) or not 0 <= time.time()-ts < _MAX_AGE:
            return
        try:
            raw = listen._download(path, j.cancel)
        except (OSError, ValueError, HTTPException):
            raw = None
        if not raw:
            # A new signed URL can become available on the delayed page.
            # Don't restart the whole receiver or retry paid speech calls.
            if not delayed:
                self.retry.append((frequency, ts))
            j.report("af_download_failed")
            return
        pcm = listen.decode_ogg(raw, duration)
        if not pcm or not self.allowed(generation):
            j.report("af_decode_failed")
            return
        mono = _mono(pcm)
        seconds = (len(mono)+31999)//32000
        for alternate in (False, True):
            if not self.allowed(generation) or not 0 <= time.time()-ts < _MAX_AGE:
                return
            if (self.seconds + seconds > 300
                    or not j.reserve(alternate=True, seconds=seconds)):
                j.report("af_budget_stop")
                self.next_audio = float("inf")
                return
            # A grant can be revoked while the usage ledger is locked.
            if not self.allowed(generation):
                return
            self.seconds += seconds
            words = speech.transcribe(secret, mono, spoken_numbers=alternate)
            if not words:
                j.report("af_speech_unavailable")
                self.next_audio = time.monotonic()+60
                return
            if not matches(words, j.ident):
                j.report("af_disagreement" if alternate else "af_other")
                return
            if not alternate:
                first = words
        if not self.allowed(generation) or not 0 <= time.time()-ts < _MAX_AGE:
            return
        # Never use a disputed frequency to generate a subsequent search.
        if spoken(first, j.ident, self.atl, self.airport) == spoken(words, j.ident, self.atl, self.airport):
            self.hear(first, int(ts))
        self.ready.append(Snippet(frequency, int(ts), "".join(c for c in first if c.isprintable()), pcm, generation))
        j.report("af_matched")

    def scan(self, now, earliest, secret):
        wall = now.timestamp()
        if not self.allowed(self.generation) or time.monotonic() < self.next_audio:
            return
        # A delayed query replaces one live slot. Even the first report of
        # a switch may arrive after the live window. Never treat it as live.
        self.rechecks = {k:v for k,v in self.rechecks.items() if wall-k[0] < _LAST_SEARCH}
        late = self.current(wall, lifetime=_LAST_SEARCH)
        if (late and late[0] >= earliest and wall-late[0] >= _WINDOW and late[1].khz
                and len(self.rechecks) < 12 and late not in self.rechecks):
            resolved = self._resolve(late[1], now)
            if resolved:
                self.rechecks.setdefault((late[0], resolved), False)
        delayed = next((k for k,done in self.rechecks.items() if not done and wall-k[0] >= _RECHECK_AT), None)
        choice = delayed or self.current(wall, surface=True)
        if not choice:
            return
        at, requested = choice
        if at < earliest:
            return
        target = requested if delayed else self._resolve(requested, now)
        if not target:
            return
        frequency = target.frequency()
        if not frequency or not self.allowed(self.generation):
            return
        upper = datetime.fromtimestamp(at + 120, timezone.utc) if delayed else now
        rows = self.client.transmissions(frequency, upper, now)
        if self.client.status != "ready":
            return
        if delayed:
            self.rechecks[choice] = True
            self.job.report("af_recheck")
        elif len(self.rechecks) < 12:
            self.rechecks.setdefault((at, target), False)
        floor = max(earliest, at-30, wall-(_MAX_AGE if delayed else _WINDOW))
        candidates = [_candidate(r, frequency, now, floor) for r in rows]
        # Skip simultaneous feeds of the same call. Never forward an archive
        # URL, the expected callsign, previous transcripts or flight metadata.
        for candidate in sorted((c for c in candidates if c and c[0] <= upper.timestamp()), reverse=True):
            if not self.allowed(self.generation) or time.monotonic() < self.next_audio:
                return
            ts = candidate[0]
            seen = next((key for key in self.seen if key[0] == frequency and abs(key[1]-ts) < 1), None)
            if seen:
                if not delayed or seen not in self.retry:
                    continue
                self.retry.remove(seen)
            self.seen.append((frequency, ts))
            self._recognize(candidate, frequency, secret, delayed=bool(delayed))
            if not delayed and self.current(time.time(), surface=True) != choice:
                break

    def run(self, earliest):
        j = self.job
        try:
            if not self.permitted(datetime.now(timezone.utc)):
                return
            if (j.root/GRANT).is_file():
                self.generation = _generation(j.root)
            secret = read_private_exchange_bytes(j.root, "openai.key", 1024).decode("ascii").strip()
            while j.allowed():
                now = datetime.now(timezone.utc)
                if not self.permitted(now):
                    self.caption = None
                    return
                if now.timestamp() >= earliest:
                    self._captions(now, max(earliest, now.timestamp()-_LAST_SEARCH))
                    self.scan(now, earliest, secret)
                if j.cancel.wait(20):
                    return
        except Exception:
            j.report("af_scan_unavailable")
        finally:
            self.caption = None
