"""Private, per-leg radio cache. The TV never receives a provider key over HTTP."""
import base64
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import threading
import time

from PIL import Image

from .config import private_json
from .flight_history import FlightHistory, flight_key
from .radio_provider import RadioProvider
from .airframes import AirframesClient, channel_label

KEY = re.compile("[a-f0-9]{32}")
MAX_WAV = 12_000_000
MAX_INDEX = 2_000_000
LIFE = timedelta(days=28)


def callsign(number):
    match = re.fullmatch(r"(?:DL|DAL)0*([1-9][0-9]{0,3})", str(number).upper().replace(" ", ""))
    return "DAL" + match[1] if match else None


def logo(root):
    """Use the owner's white PNG from the provider's attribution kit."""
    path = root / "enhanced-radar-white.png"
    try:
        if path.is_symlink() or path.stat().st_size > 2_000_000:
            return None
        with Image.open(path, formats=("PNG",)) as source:
            if source.width * source.height <= 6_000_000:
                return source.convert("RGBA")
    except (OSError, ValueError, Image.DecompressionBombError):
        pass
    return None


def _load(path, limit):
    if not path.is_symlink() and path.is_file() and path.stat().st_size <= limit:
        return json.loads(path.read_bytes())
    return None


class RadioCache:
    """One tiny timeline per flight, separate individually playable sound files."""
    def __init__(self, root):
        self.path = Path(root) / "radio-cache"

    def rows(self, key, now):
        if not KEY.fullmatch(key) or self.path.is_symlink():
            return []
        try:
            raw = _load(self.path / (key+".json"), MAX_INDEX) or []
            return [row for row in raw if isinstance(row, dict) and KEY.fullmatch(row["id"])
                    and isinstance(row["text"], str) and 0 <= len(row["text"]) <= 240
                    and type(row["audio"]) is bool
                    and ((row.get("source") == "Airframes.io" and row["controller"] is None and not row["audio"])
                         or (row.get("source", "Enhanced Radar") == "Enhanced Radar"
                             and type(row["controller"]) is bool))
                    and now-LIFE < datetime.fromisoformat(row["at"]) <= now]
        except (OSError, TypeError, KeyError, ValueError, RecursionError, OverflowError):
            return []

    def append(self, key, ident, clips, now, *, airframes=False):
        if not KEY.fullmatch(key) or self.path.is_symlink():
            return
        rows = self.rows(key, now)
        before = len(rows)
        seen = {r["id"] for r in rows}
        for clip in clips:
            uid = sha256(clip.id.encode()).hexdigest()[:32]
            if (uid in seen or clip.callsign != ident or len(rows) >= 850 or
                    not now-LIFE < clip.received_at <= now):
                continue
            has_audio = not airframes and bool(clip.wav) and len(clip.wav) <= MAX_WAV
            if has_audio:
                private_json(self.path / f"{key}-{uid}.audio", base64.b64encode(clip.wav).decode("ascii"))
            seen.add(uid)
            rows.append(dict(id=uid, at=clip.received_at.astimezone(timezone.utc).isoformat(),
                             source="Airframes.io" if airframes else "Enhanced Radar",
                             audio=has_audio, controller=None if airframes else bool(clip.controller),
                             text=" ".join(clip.text.split())[:240]))
            if not has_audio and channel_label(clip.frequency):
                rows[-1]["frequency"] = clip.frequency
                if clip.single_callsign:
                    rows[-1]["single_callsign"] = True
                    if not airframes and 0 < clip.duration_ms <= 20000:
                        rows[-1]["duration_ms"] = clip.duration_ms
                        rows[-1]["other_channels"] = list(clip.other_channels[:3])
        # Overlapping searches often return only prior calls. Pruning runs
        # separately, so do not rewrite an unchanged index on each poll.
        if len(rows) > before:
            private_json(self.path / (key+".json"), sorted(rows, key=lambda row: row["at"]))

    def sound(self, key, row):
        if (not row["audio"] or not KEY.fullmatch(key) or not KEY.fullmatch(row["id"])
                or self.path.is_symlink()):
            return None
        try:
            value = _load(self.path / (key+"-"+row["id"]+".audio"), MAX_WAV*2)
            data = base64.b64decode(value, validate=True)
            if len(data) <= MAX_WAV and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
                return data
        except (OSError, TypeError, ValueError, RecursionError):
            pass
        return None

    def prune(self, retained, now):
        if self.path.is_symlink() or not self.path.is_dir():
            return
        keep = set()
        for key in retained:
            if not KEY.fullmatch(key):
                continue
            path = self.path / (key+".json")
            rows = self.rows(key, now)
            if rows:
                if _load(path, MAX_INDEX) != rows:
                    private_json(path, rows)
                keep.add(path.name)
                keep.update(key+"-"+r["id"]+".audio" for r in rows if r["audio"])
        for file in self.path.iterdir():
            if (file.name not in keep and not file.is_symlink()
                    and re.fullmatch(r"[a-f0-9]{32}(?:\.json|-[a-f0-9]{32}\.audio)", file.name)):
                file.unlink(missing_ok=True)


class FlightRecorder:
    """Capture already matched flight data. Keep optional audio I/O off the feed loop."""
    def __init__(self, root):
        self.root = Path(root)
        self.history = FlightHistory(root)
        from .day_reel import MorningIndex
        self.morning = MorningIndex(root)
        self.provider = RadioProvider(root)
        self.airframes = AirframesClient(root)
        self.cache = RadioCache(root)
        self.worker = None
        self.next_poll = self.next_cleanup = 0.
        self.latest = None
        self._session = None

    def _fetch_airframes(self, session, now):
        """Caption search only. No links, audio retrieval, pilot ID or fallback purchase."""
        try:
            key, ident, start = session
            clips = self.airframes.poll(ident, now)
            # Object identity distinguishes successive sessions of the same
            # leg even if the clock repeats during a guest-mode transition.
            if self.airframes.enabled and self._session is session:
                # The server can return up to an hour of the same flight
                # number. Never cross a leg boundary or a privacy break.
                fresh = [c for c in clips if start <= c.received_at <= now]
                if fresh:
                    self.cache.append(key, ident, fresh, now, airframes=True)
                path = self.root / "airframes-status.json"
                status = str(self.airframes.status)[:42]
                if status != _load(path, 512):
                    private_json(path, status)
        except Exception:
            return

    def _primary(self, session, now, phase):
        key, ident, _ = session
        playable = self._fetch(key, ident, now, phase, session)
        if not playable and self._session is session and self.airframes.enabled:
            self._fetch_airframes(session, now)

    def _fetch(self, key, ident, now, phase, session=None):
        try:
            # Keep some of the allowance for cruise and arrival even when
            # clearance and ground use the callsign several times in a row.
            count = self.provider.audio_per_flight
            ceiling = (count//2 if phase in ("gate_out", "taxi_out") else
                       count*3//4 if phase == "airborne" else count)
            since = now-timedelta(seconds=65)
            if session:
                since = max(since, session[2])
            clips = self.provider.poll(ident, now, since=since,
                                       flight_key=key, audio_ceiling=ceiling)
            if self.latest == key and self.provider.enabled and (session is None or self._session is session):
                if clips:
                    self.cache.append(key, ident, clips, now)
                path = self.root / "radio-status.json"
                status = str(self.provider.status)[:64]
                if status != _load(path, 512):
                    private_json(path, status)
                return any(c.wav for c in clips)
        except Exception:
            # Neither transport errors nor provider payloads belong in logs.
            return

    def update(self, feeds, snapshot, config, selected, provider, now):
        stamp = time.monotonic()
        if self.worker is None or not self.worker.is_alive():
            if stamp >= self.next_cleanup:
                self.next_cleanup = stamp + 900
                self.history.record({}, config, now)
                self.cache.prune(self.history.retained_keys(now), now)
        if (not selected or config.get("demo") is not False or config.get("guest_mode") is not False
                or config.get("flightaware_enabled") is not True):
            self.latest = self._session = None
            return
        state = dict(snapshot=snapshot, operating_flight=selected, operating_status=provider,
                     operating_live=feeds.live, config=config,
                     operating_taxi=feeds.taxi_for_display(config, selected, provider, now))
        scene = self.history.record(state, config, now)
        if scene:
            ident = callsign(scene["number"])
            phase = "arrival" if scene.get("arrival_stage") else scene["phase"]
        else:
            # A gap in positions does not mean the radio fell silent. Only
            # bridge it for a fresh, independently confirmed airborne leg.
            from .buzz_board import operating_scene_leg
            from .card_preferences import card_enabled
            from .flight_scene_data import _scene_event
            leg = operating_scene_leg(state, config, now) if card_enabled("flight_scene", config) else None
            event = _scene_event(provider, now) if leg else None
            ident = (callsign(leg.number) if event and event[0] == "airborne"
                     and (leg.start-event[2]).total_seconds() <= 14400 else None)
            phase = "airborne"
        key = flight_key(state)
        if not key or not ident:
            self.latest = self._session = None
            return
        self.morning.observe(feeds, config, selected, provider, scene, key, now)
        if self._session is None or self._session[:2] != (key, ident):
            self._session = (key, ident, now)
        self.latest = key
        if stamp < self.next_poll or self.worker and self.worker.is_alive():
            return
        self.next_poll = stamp+30
        # Existing dual-key setups retain their original billing choice.
        if self.provider.primary and logo(self.root) is not None:
            self.worker = threading.Thread(target=self._primary, args=(self._session, now, phase),
                                           name="flightwall-primary-radio", daemon=True)
            self.worker.start()
            return
        if (self.root/"airframes.key").is_file() or (self.root/"airframes.key").is_symlink():
            if self.airframes.enabled:
                self.worker = threading.Thread(target=self._fetch_airframes,
                                               args=(self._session, now),
                                               name="flightwall-airframes-radio", daemon=True)
                self.worker.start()
            return
        if not self.provider.enabled or logo(self.root) is None:
            return
        self.worker = threading.Thread(target=self._fetch, args=(key, ident, now, phase),
                                       name="flightwall-flight-radio", daemon=True)
        self.worker.start()
