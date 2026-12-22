"""Private, bounded opt-ins for specific operating legs. No schedule in a release."""
from datetime import timedelta
from hashlib import sha256
import re
import time
from zoneinfo import ZoneInfo

from .buzz_board import _visible_roster
from .echo_timers import read_private_exchange
from .flight_alerts import operating_ident, stamp


WAKE_FILE = "rotation-wake.json"
EARLY_TRACKING_FILE = "early-tracking.json"
HIGHLIGHTS_FILE = "flight-highlights.json"
MAX_BYTES = 4096


def leg_id(ident, origin, destination, departure):
    binding = f"{ident}|{origin}|{destination}|{int(stamp(departure).timestamp())}"
    return sha256(binding.encode("ascii")).hexdigest()


def legs(grant):
    if (not isinstance(grant, dict) or set(grant) != {"schema", "timezone", "legs"}
            or type(grant["schema"]) is not int or grant["schema"] != 2
            or not isinstance(grant["timezone"], str)
            or not re.fullmatch(r"[A-Za-z_]+(?:/[A-Za-z_]+){0,2}", grant["timezone"])
            or not isinstance(grant["legs"], dict) or not 1 <= len(grant["legs"]) <= 32
            or any(not re.fullmatch("[a-f0-9]{64}", k) or type(t) is not int or t <= 0
                   for k, t in grant["legs"].items())):
        return {}
    return grant["legs"]


def permits(grant, token, departure, now):
    start = legs(grant).get(token)
    if not start or now.utcoffset() is None:
        return False
    planned = stamp(departure)
    zone = ZoneInfo(grant["timezone"])
    return (int(planned.timestamp()) == start
            and planned.astimezone(zone).date() == now.astimezone(zone).date())


def early_tracking(root, config, flight, now):
    """Check a separate private grant on each use. The caller checks roster freshness and presence."""
    return _operating_grant(root, config, flight, now, replay=False)


def highlight_permitted(root, token, departure, now, timezone):
    """A replay-only opt-in never authorizes a provider call or quiet-hours override."""
    early = stamp(departure).astimezone(ZoneInfo(timezone)).hour < 9
    for filename in ((EARLY_TRACKING_FILE, HIGHLIGHTS_FILE) if early else (HIGHLIGHTS_FILE,)):
        try:
            grant = read_private_exchange(root, filename, MAX_BYTES)
            if permits(grant, token, departure, now) and grant["timezone"] == timezone:
                return True
        except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError):
            continue
    return False


def index_highlights(root, config, flight, now):
    return _operating_grant(root, config, flight, now, replay=True)


def routine_text(root, config, flight, now):
    """Explicit daytime opt-in does not confer tracking, replay or wake access."""
    return _operating_grant(root, config, flight, now, replay=False, text=True)


def _operating_grant(root, config, flight, now, *, replay, text=False):
    from .flight_radio import callsign
    if (not root or config.get("demo") is not False or config.get("guest_mode") is not False
            or config.get("flightaware_enabled") is not True
            or config.get("flightaware_household_gate_tracking_enabled") is not True
            or not isinstance(flight, dict) or not flight.get("id")
            or flight.get("deadhead") is not False or flight.get("cancelled") or flight.get("diverted")
            or now.utcoffset() is None):
        return False
    try:
        start, end = stamp(flight["start"]), stamp(flight["end"])
        if (not start < end <= start + timedelta(hours=48)
                or not start - timedelta(hours=1) <= now < end + timedelta(hours=1)
                or (not replay and not text and start.astimezone(ZoneInfo(config["timezone"])).hour >= 9)):
            return False
        ident = callsign(operating_ident(flight, config.get("airline")))
        origin, destination = flight["origin"], flight["destination"]
        if (not ident or origin == destination
                or not all(re.fullmatch("[A-Z]{3}", code) for code in (origin, destination))):
            return False
        token = leg_id(ident, origin, destination, flight["start"])
        if text:
            grant = read_private_exchange(root, "flight-uplinks.json", MAX_BYTES)
            return permits(grant, token, flight["start"], now) and grant["timezone"] == config["timezone"]
        if replay:
            return highlight_permitted(root, token, flight["start"], now, config["timezone"])
        grant = read_private_exchange(root, EARLY_TRACKING_FILE, MAX_BYTES)
        return (legs(grant).get(token) == start.timestamp() and grant["timezone"] == config["timezone"])
    except (ValueError, TypeError, OSError, KeyError, RecursionError, OverflowError):
        return False


class FlightWake:
    """Wake only the board. Request a full heartbeat before checking the roster."""
    def __init__(self, root):
        self.root = root
        self.check_at = 0.
        self.zone = None
        self.starts = {}

    def due(self, config, now):
        if (not self.root or config.get("demo") is not False or config.get("guest_mode") is not False
                or not config.get("sleep_enabled") or now.utcoffset() is None):
            return False
        tick = time.monotonic()
        if tick >= self.check_at:
            self.check_at = tick + 10
            self.starts = {}
            try:
                grant = read_private_exchange(self.root, WAKE_FILE, MAX_BYTES)
                if approved := legs(grant):
                    self.zone = grant["timezone"]
                    self.starts = approved
            except (ValueError, TypeError, OSError, RecursionError, OverflowError):
                return False
        if not self.starts or config.get("timezone") != self.zone:
            return False
        local = now.astimezone(ZoneInfo(self.zone))
        return (local.strftime("%H:%M") < config["sleep_end"]
                and any(-3600 <= now.timestamp() - start < 10800 for start in self.starts.values()))

    def active(self, status, config, now):
        if not self.due(config, now):
            return False
        roster = _visible_roster(status, config, now)
        if not roster:
            return False
        from .flight_radio import callsign
        provider = status.get("operating_status") or {}
        for leg in roster[2]:
            row = leg.row
            ident = callsign(leg.number)
            if (not ident or row.get("deadhead") is not False or row.get("cancelled")
                    or not -3600 <= (now - leg.start).total_seconds() < 10800
                    or leg.start.astimezone(roster[1]).date() != now.astimezone(roster[1]).date()
                    or (isinstance(provider, dict) and provider.get("flight_id") == row.get("id")
                        and provider.get("cancelled") is True)):
                continue
            key = leg_id(ident, row["origin"], row["destination"], row["start"])
            if self.starts.get(key) == int(leg.start.timestamp()):
                return True
        return False
