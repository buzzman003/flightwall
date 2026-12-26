"""Private live search hints only. Never infer a clearance or tuned frequency."""
from dataclasses import dataclass
import re

from .airframes import CENTERS, handoff_khz, handoff_role, channel_label
from .broadcastify_api import CHANNELS
from .broadcastify_match import instruction
from .operating_map import distance_miles
from .trip_weather import _references


_ROLES = {"ground": "GND", "tower": "TWR", "approach": "APP",
          "departure": "DEP", "center": "CTR"}
_ATL = {"GND": "airport:KATL", "TWR": "airport:KATL",
        "DEP": "tracon:A80", "APP": "tracon:A80"}


@dataclass(frozen=True)
class Target:
    role: str
    khz: int | None
    facility: str = ""

    def groups(self):
        if self.role == "CTR" or self.facility and self.facility != _ATL.get(self.role):
            return ()
        return tuple(g for g, (role, khz) in CHANNELS.items()
                     if (not self.role or self.role == role) and (not self.khz or self.khz == khz))

    def frequency(self):
        if not self.khz or not self.facility:
            return ""
        value = f"{self.facility}:{self.role}:{self.khz}"
        return value if channel_label(value) else ""


@dataclass(frozen=True)
class Airport:
    facility: str
    city: str
    role: str


def nearby_airport(scene):
    """Use the active endpoint of a verified leg, never the home airport."""
    phase = scene.get("phase")
    if any(scene.get(k) for k in ("preview", "history_replay", "taxi_replay", "taxi_gap", "schedule_only")):
        return None
    if phase in ("taxi_out", "taxi_in", "rollout"):
        side = "origin" if phase == "taxi_out" else "destination"
        role = "TWR" if phase == "rollout" or (scene.get("groundspeed_knots") or 0) >= 40 else "GND"
    elif phase == "airborne":
        point = scene["longitude"], scene["latitude"]
        miles = distance_miles(point, scene["origin_lonlat"])
        if min(miles, scene["remaining_miles"]) > 12:
            return None
        side = "origin" if miles < scene["remaining_miles"] else "destination"
        role = "TWR"
    else:
        return None
    airports, stations = _references()
    code = scene[side]
    icao = stations.get(code)
    if not isinstance(icao, str) or not re.fullmatch("K[A-Z]{3}", icao):
        return None
    city = " ".join(re.findall("[a-z]+", airports.get(code, {}).get("city", "").lower()))
    return Airport("airport:" + icao, city, role)


def _target(role, khz, name, atl, airport):
    if role == "CTR":
        center = CENTERS.get(name)
        if center and khz:
            return Target(role, khz, "artcc:" + center)
        return None
    if airport and role in ("GND", "TWR"):
        if name and name != airport.city:
            return None
        return Target(role, khz, airport.facility)
    if airport and not atl and not role and not name and khz:
        # Resolve a bare frequency only against this airport's live directory.
        return Target("", khz, airport.facility)
    if not atl or name not in ("", "atlanta"):
        return None
    if not role:
        roles = {r for r, f in CHANNELS.values() if f == khz and r in _ATL}
        if len(roles) != 1:
            return None
        role = roles.pop()
    if role in _ATL and (khz or role in ("GND", "TWR")):
        return Target(role, khz, _ATL[role])


def uplink(link, atl, airport=None):
    if (not isinstance(link, dict) or link.get("direction") != "uplink"
            or type(link.get("age_minutes")) is not int or not 0 <= link["age_minutes"] < 15
            or link.get("source") not in ("Airframes.io", "ADSB.lol + Airframes.io")):
        return None
    line = link.get("excerpt")
    if role := handoff_role(line):
        return _target(role, None, "", atl, airport)
    khz = handoff_khz(line)
    if not khz:
        return None
    words = line.lower().split()
    role = words[-2]
    if role.upper() in CENTERS.values():
        return Target("CTR", khz, "artcc:" + role.upper())
    if role in ("atl", "katl", "atlanta"):
        return _target("", khz, "atlanta", atl, airport)
    code = _ROLES.get(role, role.upper() if role.upper() in (*_ATL, "CTR") else "")
    name = " ".join(words[2 if words[0] == "atc" else 1:-2])
    return _target(code, khz, "atlanta" if name in ("atl", "katl") else name, atl, airport)


def spoken(text, ident, atl, airport=None):
    """Single-call commands only. Require a complete frequency, never guess omitted digits."""
    tokens = instruction(text, ident)
    if not tokens or re.search(r"[?/]|(?<!\d)\d{1,2}\.\d|\d\.\d{4}", text):
        return None
    line = " ".join(tokens)
    names = "|".join(CENTERS)
    if airport and airport.city and airport.city not in CENTERS:
        names += "|" + re.escape(airport.city)
    match = re.fullmatch(
        r"(?:contact|monitor|switch to|change to|change frequency to) "
        rf"(?:({names}) )?"
        r"(?:(ground|tower|departure|approach|center)\b *)?"
        r"(?:(?:on |frequency )?(\d \d \d|1 twenty \d|1 thirty \d) (?:point |decimal )?(\d(?: \d){0,2}))?"
        r"(?: (?:good day|so long|thanks|thank you))?", line)
    if not match:
        return None
    name, role, whole, fraction = match.groups()
    khz = None
    if whole:
        number = (whole + "." + fraction).replace("twenty","2").replace("thirty","3").replace(" ", "")
        khz = handoff_khz("CONTACT " + number)
        if not khz:
            return None
    return _target(_ROLES.get(role, ""), khz, name or "", atl, airport)
