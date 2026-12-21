"""Opt-in, date-limited highlight reel. Never contacts a provider or creates a live leg."""
from bisect import bisect_right
from datetime import date, datetime, timedelta
from math import isfinite
from pathlib import Path
import time
from zoneinfo import ZoneInfo

from .config import private_json
from .echo_timers import read_private_exchange
from .flight_alerts import stamp
from .flight_history import FlightHistory, Recording, _Frame, _utc, _ms
from .operating_map import route_endpoints
from .past_flights import _allowed
from .rotation_grants import highlight_permitted, index_highlights, leg_id

KEY = "day_reel"
_INDEX = "early-replay-index.json"
_ERRORS = (ValueError, AttributeError, TypeError, KeyError, OverflowError, OSError, RecursionError)


class MorningIndex:
    """Index existing history only after an actual gate-in. Never write text or radio audio."""
    def __init__(self, root):
        self.root = Path(root)
        self.key = self.done = None
        self.hits = set()
        self.check_at = 0.

    def observe(self, feeds, config, leg, status, scene, key, now):
        if not key or not scene or scene.get("schedule_only") or not _allowed(config):
            return
        tick = time.monotonic()
        complete = scene["phase"] == "gate_in" and scene.get("ground_event_kind") == "actual_in"
        if self.done == key or (not complete and tick < self.check_at):
            return
        self.check_at = tick + 10
        try:
            if not index_highlights(self.root, config, leg, now):
                return
            if key != self.key:
                self.key, self.hits = key, set()
            if not complete:
                if config.get("datalink_enabled") is True and len(self.hits) < 999:
                    seconds = feeds.datalink_for_replay(config, leg, status, now)
                    self.hits.update(sorted(seconds - self.hits)[:999 - len(self.hits)])
                return
            zone = ZoneInfo(config["timezone"])
            today = now.astimezone(zone).date().isoformat()
            try:
                data = read_private_exchange(self.root, _INDEX, 65536)
            except FileNotFoundError:
                data = {}
            rows = data.get("legs", {}) if data.get("day") == today else {}
            rows[key] = dict(start=leg["start"], link=sorted(self.hits))
            private_json(self.root/_INDEX, dict(day=today, legs=dict(list(rows.items())[-2:])))
            self.done = key
        except _ERRORS:
            return


def highlights_ready(root, config, now):
    """A paired phone only needs to know whether the TV has chapters today."""
    if not _allowed(config) or not config.get("motion_effects", True):
        return False
    try:
        day = now.astimezone(ZoneInfo(config["timezone"])).date()
        return bool(_morning(root, config, now, day, prune=False))
    except _ERRORS:
        return False


def _morning(root, config, now, local_day, *, prune=True):
    from .flight_radio import callsign
    data = read_private_exchange(root, _INDEX, 65536)
    if data["day"] != local_day.isoformat():
        if prune and date.fromisoformat(data["day"]) < local_day:
            (root/_INDEX).unlink(missing_ok=True)
        return []
    if config.get("flightaware_enabled") is not True:
        return []
    results = []
    for flight in reversed(FlightHistory(root).flights(now)):
        index = data["legs"].get(flight.key)
        if not index or flight._samples[-1].phase != "gate_in":
            continue
        start = index["start"]
        token = leg_id(callsign(flight.number), flight.origin, flight.destination, start)
        if (not highlight_permitted(root, token, start, now, config["timezone"])
                or flight.end < stamp(start)-timedelta(hours=1)
                or flight.end.astimezone(ZoneInfo(config["timezone"])).date() != local_day):
            continue
        # Keep gaps explicit. If a phase was never observed, skip that chapter.
        phases = {}
        for point in flight._samples:
            phases.setdefault(point.phase, (point.at-_ms(flight.start))/1000)
        if "airborne" not in phases or flight.duration < 60:
            continue
        air = phases["airborne"]
        down = phases.get("rollout", phases.get("taxi_in", phases["gate_in"]))
        if down <= air:
            continue
        approach = min(240., (down-air)/4)
        cuts = sorted({0., phases.get("taxi_out", air), air, air+approach,
                       down-approach, phases["gate_in"], flight.duration})
        hits = sorted({t for t in index["link"] if type(t) is int
                       and flight.start.timestamp() <= t <= flight.end.timestamp()})
        results.append((flight, cuts, hits))
    return results


def _leg(row, index, now):
    number, origin, dest = row["number"], row["origin"], row["destination"]
    if (not isinstance(number, str) or not number.startswith("DL") or not number.isascii()
            or not number[2:].isdigit() or len(number) > 6 or origin == dest
            or not route_endpoints({"origin": origin, "destination": dest})
            or not isinstance(row["frames"], list) or not 6 <= len(row["frames"]) <= 2048):
        raise ValueError
    samples = [_Frame(*item) for item in row["frames"]]
    if (not all(p.valid() for p in samples) or any(a.at >= b.at for a,b in zip(samples,samples[1:]))
            or not now-timedelta(days=2) <= _utc(samples[0].at) < _utc(samples[-1].at) <= now):
        raise ValueError
    flight = Recording(f"reel-{index}", number, origin, dest, samples)
    first = {}
    for p in samples:
        first.setdefault(p.phase, (p.at-samples[0].at)/1000)
    air, landing = first["airborne"], first["rollout"]
    # Six 30-second chapters. Let the turnarounds breathe and skip quickly over cruise.
    cuts = (0., first["taxi_out"], air, air+min(240., (landing-air)/4),
            landing-min(240., (landing-air)/4), first["gate_in"], flight.duration)
    if not all(a < b for a,b in zip(cuts,cuts[1:])):
        raise ValueError
    hits = row["link"]
    if (not isinstance(hits, list) or len(hits)>999 or hits != sorted(set(hits))
            or not all(type(t) is int and samples[0].at <= t*1000 <= samples[-1].at for t in hits)):
        raise ValueError
    return flight, cuts, hits


class DayReel:
    def __init__(self, root):
        self.root = Path(root) if root else None
        self.day = self.anchor = None
        self.legs = []
        self.chapter = -1
        self.check_at = 0.
        self.manual = False
        self.zone = ZoneInfo("UTC")

    def available(self, config, now, local_day):
        if not self.root or not _allowed(config) or not config.get("motion_effects", True):
            return False
        if self.day != local_day:
            self.day, self.legs, self.chapter, self.anchor = local_day, [], -1, None
            self.manual, self.check_at = False, 0.
            self.zone = ZoneInfo(config.get("timezone","UTC"))
            try:
                data = read_private_exchange(self.root, "day-reel.json", 2_000_000)
                day = date.fromisoformat(data["day"])
                if day < local_day:
                    (self.root/"day-reel.json").unlink(missing_ok=True)
                elif day == local_day and isinstance(data["legs"], list) and 1 <= len(data["legs"]) <= 6:
                    self.legs = [_leg(row, i, now) for i,row in enumerate(data["legs"])]
                    self.manual = True
            except (ValueError, AttributeError, TypeError, KeyError, OverflowError, OSError, RecursionError):
                pass
        if not self.manual and time.monotonic() >= self.check_at:
            self.check_at = time.monotonic()+30
            try:
                current = _morning(self.root, config, now, local_day)
            except _ERRORS:
                current = []
            previous = [row[0].key for row in self.legs]
            if [row[0].key for row in current] != previous:
                self.anchor, self.chapter = None, -1
                # On the return, lead with the newly completed leg rather than
                # replaying the entire outbound leg before the first new clip.
                if previous and current and current[-1][0].key not in previous:
                    self.chapter += sum(len(row[1])-1 for row in current[:-1])
            # A later gate-in sample may extend the final chapter.
            self.legs = current
        return bool(self.legs)

    def scene(self, start, elapsed, config):
        if not self.legs or not _allowed(config) or not isfinite(elapsed):
            return None
        chapters = [(i, j) for i, (_, cuts, _) in enumerate(self.legs) for j in range(len(cuts)-1)]
        # Space holds the card. The 30-second chapters keep playing on it.
        turn, elapsed = divmod(max(0., elapsed), 30.)
        if self.anchor != (start, turn) or self.chapter < 0:
            self.anchor = (start, turn)
            self.chapter = (self.chapter+1) % len(chapters)
        index, part = chapters[self.chapter]
        flight, cuts, hits = self.legs[index]
        speed = (cuts[part+1]-cuts[part])/30
        offset = cuts[part]+min(29.999, max(0., elapsed))*speed
        scene = flight.scene_at(offset)
        scene.update(day_reel=True, history_label=flight.label, history_elapsed=offset,
                     cameo=2*index+int(part==len(cuts)-2),
                     history_duration=flight.duration, history_paused=False, history_speed=round(speed,1),
                     chapter=f"LEG {index+1}/{len(self.legs)}    PART {part+1}/{len(cuts)-1}",
                     reel_clock=datetime.fromisoformat(scene["now"]).astimezone(self.zone).strftime("%I:%M %p %Z").lstrip("0"))
        if not self.manual:
            scene.update(reel_start=flight.start.timestamp()+cuts[part],
                         reel_end=flight.start.timestamp()+cuts[part+1], reel_elapsed=elapsed)
        at = (_ms(flight.start)+round(offset*1000))//1000
        count = bisect_right(hits, at)
        recent = count-bisect_right(hits, at-900)
        if recent and scene["phase"]=="airborne" and config.get("datalink_enabled") is True:
            scene["datalink"] = dict(protocol="VDL2", label="", count=recent, source="Airframes.io",
                                     age_minutes=(at-hits[count-1])//60)
        return scene
