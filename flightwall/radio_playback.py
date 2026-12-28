"""On-device radio queue. Archive listening is confined to an opted-in live scene."""
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path

from .airframes import channel_label
from .airframes_listen import LiveCall
from .broadcastify_radio import BroadcastifyRadio
from .rotation_grants import leg_id
from .flight_radio import RadioCache, callsign, logo, _load
from .radio_provider import RadioProvider


def _play(wav):
    # Only create an audio device for an actual clip. Captions remain useful
    # on a computer without SDL audio or when another app owns the device.
    import pygame
    try:
        if not pygame.mixer.get_init():
            pygame.mixer.init()
        sound = pygame.mixer.Sound(file=BytesIO(wav))
        sound.set_volume(.65)
        return sound.play(maxtime=60000)
    except (pygame.error, OSError, ValueError, TypeError):
        return None


class RadioPlayback:
    def __init__(self, root):
        self.root = Path(root) if root else None
        self.cache = RadioCache(root) if root else None
        self.live_seen = set()
        self.pending_archive = {}
        self.retrying = False
        self.listen = None
        self.broadcast = BroadcastifyRadio(self.root)
        self.channel = self.row = self.mark = self.session = None
        self.next_check = self.until = self.tick = 0.
        self.enabled = False
        self.airframes = False
        self.primary = False
        self.backup = False
        self.caption = "ATC OFF / SETUP NEEDED"
        self.rows = []
        self.played = set()
        self._counts = {}
        self._count_at = 0.

    def summary(self, key, now, tick):
        """Compare matched transcripts with playable audio without another API call."""
        if not self.enabled or not self.cache:
            return ""
        if tick >= self._count_at:
            self._counts.clear()
            self._count_at = tick + 5.
        if key not in self._counts:
            rows = self._rows(key, now)
            self._counts[key] = (f'MATCHED CAPTIONS  {len(rows)}   /   CAPTION REPLAY ONLY'
                                 if self.airframes else
                                 f'MATCHED TRANSMISSIONS  {len(rows)}   /   SAVED AUDIO  {sum(r["audio"] for r in rows)}')
        return self._counts[key]

    def _rows(self, key, now):
        if self.primary:
            rows = self.cache.rows(key, now)
            preferred = [datetime.fromisoformat(r["at"]) for r in rows if r["audio"]]
            return [r for r in rows if r.get("source") != "Airframes.io" or (
                self.backup and not any(abs((datetime.fromisoformat(r["at"])-t).total_seconds()) < 2
                                        for t in preferred))]
        return [r for r in self.cache.rows(key, now)
                if (r.get("source") == "Airframes.io") == self.airframes]

    def status(self, tick):
        if self.root and tick >= self.next_check:
            self.next_check = tick + 2.
            self.enabled = False
            self.caption = "ATC OFF / SETUP NEEDED"
            try:
                path = self.root/"airframes.key"
                primary = RadioProvider(self.root).primary and logo(self.root) is not None
                selected = not primary and (path.is_file() or path.is_symlink())
                backup = primary and not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= 512
                if (selected, primary, backup) != (self.airframes, self.primary, self.backup):
                    self.stop()
                    self._counts.clear()
                    self.pending_archive.clear()
                    self.airframes = selected
                    self.primary, self.backup = primary, backup
                if selected:
                    self.mark = None
                    self.enabled = not path.is_symlink() and 0 < path.stat().st_size <= 512
                    result = _load(self.root/"airframes-status.json", 512)
                    msg = result[:25].upper() if isinstance(result, str) else "WAITING FOR FLIGHT"
                    self.caption = "AIRFRAMES / "+msg if self.enabled else "AIRFRAMES / CHECK KEY"
                    return self.caption
                cfg = _load(self.root/"radio-provider.json", 2048)
                if (isinstance(cfg, dict) and cfg.get("enabled") is True
                        and cfg.get("family_use_approved") is True
                        and (self.root/"enhanced-radar.key").is_file()):
                    self.mark = logo(self.root)
                    self.enabled = self.mark is not None
                    result = _load(self.root/"radio-status.json", 512)
                    self.caption = (("ENHANCED / " if primary else "ATC / ")+(result[:32].upper() if isinstance(result, str) else "ARMED")
                                    if self.enabled else "ATC OFF / ADD OFFICIAL LOGO")
            except (OSError, ValueError, RecursionError):
                pass
        return self.caption

    def stop(self):
        self.broadcast.stop()
        if self.listen:
            self.listen.stop()
            self.listen = None
        if self.channel is not None:
            self.channel.stop()
        self.channel = self.row = self.session = None
        self.rows = []
        self.played.clear()

    @property
    def holding(self):
        return self.row is not None or self.broadcast.playing is not None

    def update(self, scene, key, now, tick, serial=None, *, live_departure=None):
        """Mutate only the local HUD. Pausing the live rotation still listens."""
        scene.pop("radio", None)
        self.status(tick)
        replay = bool(scene.get("history_replay"))
        # Broadcastify has its own leg grant. It does not require an Airframes
        # subscription and cannot interrupt audio from another provider.
        if (serial is None and not self.row and not self.listen and (not self.primary or self.broadcast.playing)
                and self.broadcast.present(scene, key, live_departure, now)):
            return
        self.broadcast.stop()
        if not self.enabled or not key or scene.get("taxi_replay") or scene.get("preview"):
            self.stop()
            return
        stamp = datetime.fromisoformat(scene["now"]) if replay else now
        lookback = timedelta(minutes=15 if self.airframes or self.backup else 5)
        if self.session != (key, replay, serial):
            self.stop()
            self.session = key, replay, serial
            # At high speed the first rendered frame may already be several
            # seconds into the recording. Include the opening call on restart.
            lead = 1 if replay else lookback.total_seconds()
            if replay and scene.get("history_elapsed", 0) <= 5:
                lead += max(0., scene.get("history_elapsed", 0))
            self.after = stamp-timedelta(seconds=lead)
            self.read_at = -1.
        if tick >= self.read_at:
            self.rows = self._rows(key, now)
            self.read_at = tick + (30 if replay else 2)
        paused = scene.get("history_paused")
        if self.primary and serial is None and not self.row and not self.listen and not replay:
            ready = any(r["audio"] and r["id"] not in self.live_seen and
                        max(self.after, now-lookback) <= datetime.fromisoformat(r["at"]) <= now
                        for r in self.rows)
            if not ready and self.broadcast.present(scene, key, live_departure, now):
                return
        ident = (callsign(scene.get("number")) if (self.airframes or self.backup) and live_departure
                 and serial is None and not replay and not paused else None)
        if self.listen and not self.listen.advance(live_departure, ident, now):
            job = self.listen
            if job.completed and job.ident == ident and job.departure == live_departure:
                self.broadcast.heard.append((key, self.row["id"]))
            if (not self.retrying and job.done.is_set() and job.archive_pending
                    and job.departure == live_departure and job.ident == ident
                    and job.heard <= now < job.heard + lookback - timedelta(seconds=45)):
                # Keep only a few opaque IDs through the next card rotation.
                # A replay, stale leg or changed grant cannot request the retry.
                if len(self.pending_archive) >= 8:
                    self.pending_archive.pop(next(iter(self.pending_archive)))
                self.pending_archive[key, self.row["id"]] = tick + 45, job.generation, job.token
            self.listen = None
        if self.row:
            if paused:
                self.until += max(0., tick-self.tick)
                if self.channel:
                    self.channel.pause()
            else:
                if self.channel:
                    self.channel.unpause()
                if tick >= self.until and not self.listen and not (self.channel and self.channel.get_busy()):
                    self.row = self.channel = None
        self.tick = tick
        if not self.row and not paused:
            for row in self.rows:
                uid = row["id"]
                if ident and (key, uid) in self.broadcast.heard:
                    self.pending_archive.pop((key, uid), None)
                    continue
                retry = self.pending_archive.get((key, uid)) if ident else None
                if not retry and (uid in self.played or (not replay and uid in self.live_seen)):
                    continue
                moment = datetime.fromisoformat(row["at"])
                if not self.after <= moment <= stamp or (not replay and now-moment > lookback):
                    continue
                if retry and tick < retry[0]:
                    continue
                is_airframes = row.get("source") == "Airframes.io"
                data = None if is_airframes else self.cache.sound(key, row)
                self.channel = _play(data) if data else None
                self.until = tick + (2.5 if self.channel else 5.)
                self.row = row
                if is_airframes:
                    self.row = dict(row, channel=channel_label(row.get("frequency")),
                                    age_minutes=None if replay else (now-moment)//timedelta(minutes=1))
                    if ident:
                        try:
                            token = leg_id(ident, scene.get("origin"), scene.get("destination"), live_departure)
                        except (ValueError, TypeError, OverflowError):
                            token = None
                        self.retrying = bool(retry)
                        if retry:
                            self.pending_archive.pop((key, uid))
                        if not retry or token == retry[2]:
                            self.listen = LiveCall.begin(self.root, live_departure, ident, row, now, token,
                                                         retry_generation=retry[1] if retry else None)
                        if retry and not self.listen:
                            self.row = None
                            continue
                self.played.add(uid)
                if not replay:
                    if len(self.live_seen) >= 600:
                        self.live_seen.clear()
                    self.live_seen.add(uid)
                break
        if self.row:
            playing = bool(self.channel or (self.listen and self.listen.playing.is_set()))
            scene["radio"] = dict(self.row, playing=playing,
                                  logo=None if self.row.get("source") == "Airframes.io" else self.mark)
