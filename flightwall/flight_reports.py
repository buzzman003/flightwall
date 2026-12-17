"""Operating flight reports. Only the backend worker contacts Airframes.

Hold reduced summaries in memory for one leg. Neither refreshing a phone
nor pausing an animation changes the polling rate.
"""
from datetime import datetime, timedelta
from threading import Lock, Thread
from time import monotonic
from typing import NamedTuple

from .airframes import AirframesClient
from .airframes_airport import atis, clean_atis, coverage
from .airframes_routes import route_plan
from .buzz_board import _visible_roster
from .card_preferences import card_enabled
from .flight_alerts import operating_ident, stamp
from .flight_radio import callsign
from .flight_recap import recaps
from .trip_weather import _references


class Leg(NamedTuple):
    number: str
    origin: str
    destination: str
    start: datetime
    end: datetime


def _select(board, config, now):
    if (config.get("flightaware_enabled") is not True or not card_enabled("flight_scene", config)
            or board.get("demo", False) is not False):
        return None
    roster = _visible_roster(board, config, now)
    if not roster:
        return None
    _, zone, legs = roster
    last = now.astimezone(zone).date() + timedelta(days=1)
    provider = board.get("operating_status") or {}
    candidates = []
    for leg in legs:
        if (not callsign(leg.number) or leg.row.get("deadhead") is not False
                or (leg.start > now and not card_enabled("trip_summary", config))
                or leg.start.astimezone(zone).date() > last):
            continue
        target = Leg(leg.number, leg.row["origin"], leg.row["destination"], leg.start, leg.end)
        if provider.get("flight_id") == leg.row["id"]:
            if (any(provider.get(k) for k in ("cancelled", "diverted", "blocked"))
                    or provider.get("phase") in ("cancelled", "blocked", "tracking_ended", "diverted")):
                continue
            if (provider.get("status") == "fresh" and provider.get("provider_flight_id")
                    and all(provider.get(k) == leg.row.get(k) for k in ("origin", "destination", "number"))
                    and leg.start - timedelta(hours=1) <= now < leg.end + timedelta(hours=2)):
                return target
        if leg.end > now:
            candidates.append(target)
    if len(candidates) > 1 and candidates[1].start <= max(now, candidates[0].start):
        return None
    return candidates[0] if candidates else None


def _airports(leg):
    stations = _references()[1]
    return (stations.get(leg.origin), stations.get(leg.destination))


def _interval(leg, now):
    return 300 if leg.start - now <= timedelta(hours=2) else 1800


class FlightReports:
    def __init__(self, root):
        self.root = root
        self.client = AirframesClient(root)
        self.lock = Lock()
        self.target = self.worker = None
        self.cache = {}
        self.next_check = 0.

    def update(self, board, config, now):
        tick = monotonic()
        if tick < self.next_check:
            return
        self.next_check = tick + 6
        leg = _select(board, config, now) if self.client.enabled else None
        with self.lock:
            if leg != self.target:
                self.target, self.cache = leg, {}
            if not leg or (self.worker and self.worker.is_alive()):
                return
            airports = _airports(leg)
            jobs = list(dict.fromkeys(airport for airport in airports if airport))
            if jobs:
                jobs.append("atis")
            if all(airports) and leg.start - now <= timedelta(hours=2):
                jobs.append("plans")
            for job in jobs:
                entry = self.cache.get(job)
                if entry and 0 <= (now-entry[0]).total_seconds() < _interval(leg, now):
                    continue
                self.worker = Thread(target=self._fetch, args=(leg, airports, job, now),
                                     daemon=True, name="flightwall-airport-report")
                self.worker.start()
                break

    def _fetch(self, leg, airports, job, now):
        try:
            if job == "atis":
                result = atis(self.client, [s for s in airports if s], now)
            elif job == "plans":
                result = route_plan(self.client, callsign(leg.number), *airports, leg.start, leg.end, now)
            else:
                result = coverage(self.client, job, now)
            ok = self.client.status == "ready"
        except Exception:
            result, ok = None, False
        with self.lock:
            if leg == self.target:
                self.cache[job] = (now, result, ok)

    def report(self, board, config, now):
        leg = _select(board, config, now)
        if not leg or not self.client.enabled:
            return None
        with self.lock:
            if self.target != leg:
                return None
            cache = self.cache.copy()

        def latest(job):
            if job not in cache:
                return None, "pending"
            checked, result, ok = cache[job]
            if not 0 <= (now-checked).total_seconds() < _interval(leg, now)+120:
                return None, "stale"
            return (result, "ready") if ok else (None, "unknown")

        bulletins, atis_status = latest("atis")
        airports = []
        codes = _airports(leg)
        for code, airport, role in zip((leg.origin, leg.destination), codes, ("departure", "arrival")):
            radio, state = latest(airport)
            report = clean_atis((bulletins or {}).get(airport, {}).get(role), now)
            airports.append(dict(code=code, role=role, radio=radio, atis=report,
                                 state=state if airport else "unknown"))
        plan, plan_status = latest("plans")
        if not all(codes):
            plan_status = "unknown"
        elif leg.start - now > timedelta(hours=2):
            plan_status = "later"
        return dict(number=leg.number, start=leg.start.isoformat(), airports=airports,
                    atis_status=atis_status, plan=plan or None, plan_status=plan_status)

    def companion(self, person, board, config, now):
        if (person not in ("chris", "lisa") or config.get("guest_mode") is not False
                or config.get("demo") is not False or board.get("demo", False) is not False
                or not isinstance(board.get("snapshot"), dict) or board["snapshot"].get("demo") is not False
                or board.get("backend_available", True) is not True):
            return None
        current = self.report(board, config, now)
        past = recaps(self.root, config, now) if person == "chris" else []
        return {"current": current, "past": past} if current or past else None

    def display(self, board, config, now):
        # Only the two coverage states, bulletin letters and plan revision
        # enter the private TV view. Keep flight paths off status surfaces.
        flight = board.get("operating_flight")
        provider = board.get("operating_status") or {}
        if (not isinstance(flight, dict) or not flight.get("id") or not isinstance(provider, dict)
                or provider.get("flight_id") != flight["id"]
                or any(provider.get(k) != flight.get(k) for k in ("number", "origin", "destination"))
                or provider.get("status") != "fresh" or not provider.get("provider_flight_id")):
            return None
        report = self.report(board, config, now)
        if not report:
            return None
        try:
            if (stamp(report["start"]) != stamp(flight["start"])
                    or report["number"] != operating_ident(flight, config.get("airline"))):
                return None
        except (ValueError, KeyError, TypeError, OverflowError):
            return None
        result = {}
        for side, row in zip(("origin", "destination"), report["airports"]):
            if row["code"] != flight.get(side):
                return None
            result[side] = dict(status=(row["radio"] or {}).get("status", "unknown"),
                                letter=(row["atis"] or {}).get("letter", ""))
        if report["plan"] and report["plan"]["changed"]:
            result["revision"] = report["plan"]["version"]
        return result
