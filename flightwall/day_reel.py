"""Opt-in, date-limited highlight reel. Never contacts a provider or creates a live leg."""
from bisect import bisect_right
from datetime import date, timedelta
from math import isfinite
from pathlib import Path

from .echo_timers import read_private_exchange
from .flight_history import Recording, _Frame, _utc, _ms
from .operating_map import route_endpoints
from .past_flights import _allowed

KEY = "day_reel"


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

    def available(self, config, now, local_day):
        if not self.root or not _allowed(config) or not config.get("motion_effects", True):
            return False
        if self.day != local_day:
            self.day, self.legs, self.chapter, self.anchor = local_day, [], -1, None
            try:
                data = read_private_exchange(self.root, "day-reel.json", 2_000_000)
                day = date.fromisoformat(data["day"])
                if day < local_day:
                    (self.root/"day-reel.json").unlink(missing_ok=True)
                elif day == local_day and isinstance(data["legs"], list) and 1 <= len(data["legs"]) <= 6:
                    self.legs = [_leg(row, i, now) for i,row in enumerate(data["legs"])]
            except (ValueError, AttributeError, TypeError, KeyError, OverflowError, OSError, RecursionError):
                return False
        return bool(self.legs)

    def scene(self, start, elapsed, config):
        if not self.legs or not _allowed(config) or not isfinite(elapsed):
            return None
        if self.anchor != start:
            self.anchor = start
            self.chapter = (self.chapter+1) % (6*len(self.legs))
        index, part = divmod(self.chapter, 6)
        flight, cuts, hits = self.legs[index]
        speed = (cuts[part+1]-cuts[part])/30
        offset = cuts[part]+min(29.999, max(0., elapsed))*speed
        scene = flight.scene_at(offset)
        scene.update(day_reel=True, history_label=flight.label, history_elapsed=offset,
                     cameo=2*index+int(part==5),
                     history_duration=flight.duration, history_paused=False, history_speed=round(speed,1),
                     chapter=f"LEG {index+1}/{len(self.legs)}    PART {part+1}/6")
        at = (_ms(flight.start)+round(offset*1000))//1000
        count = bisect_right(hits, at)
        recent = count-bisect_right(hits, at-900)
        if recent and scene["phase"]=="airborne" and config.get("datalink_enabled") is True:
            scene["datalink"] = dict(protocol="VDL2", label="", count=recent, source="Airframes.io",
                                     age_minutes=(at-hits[count-1])//60)
        return scene
