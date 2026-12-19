"""A miniature turnaround. All coordinates here belong to a stage, never a map."""
from datetime import datetime
from math import sin, cos, pi
from pathlib import Path
import re
from typing import NamedTuple
from zoneinfo import ZoneInfo
from zlib import crc32

from .aircraft_mesh import FORWARD_PLUG
from .flight_surface import unpositioned
from .gate_performers import SHOTS as PERFORMERS


class Gate(NamedTuple):
    variant: str
    arriving: bool
    seconds: float
    elapsed: float
    shot: str
    shot_time: float
    bridge: float
    push: float


def _ease(x):
    x = max(0., min(x, 1.))
    return x*x*(3.-2.*x)


class TowCue:
    """Play once on receipt of OUT, which can lag by one status poll."""
    event = start = None

    def seconds(self, scene, age):
        key = scene["ground_event_at"]
        if self.event != key:
            self.event, self.start = key, age if 0 <= age <= 125 else None
        if not unpositioned(scene) or scene.get("taxi_points"):
            self.start = None  # Do not rewind to the gate on a coverage gap.
        return age-self.start if self.start is not None else -1


def _season(scene):
    try:
        stamp = datetime.fromisoformat(scene["now"])
        if stamp.tzinfo:
            date = stamp.astimezone(ZoneInfo("America/Chicago"))
            return date.month == 12 or (date.month == 1 and date.day <= 5)
    except (KeyError, TypeError, ValueError, OverflowError):
        pass
    return False


def family_name(root):
    """An optional local-only salutation, never part of a flight record."""
    if root:
        from .echo_timers import read_private_exchange
        try:
            value = read_private_exchange(Path(root), "gate-greeting.json", 512)
            if (isinstance(value, dict) and isinstance(value.get("family"), str)
                    and re.fullmatch(r"[A-Za-z][A-Za-z '-]{0,15}", value["family"])):
                return value["family"].strip()
        except (OSError, ValueError, RecursionError):
            pass
    return ""


def banner(scene, shot):
    family = scene.get("holiday_family")
    if (not family or shot != "At the stand" or not _season(scene)
            or scene.get("preview") or scene.get("taxi_replay")
            or (scene.get("history_replay") and not scene.get("day_reel"))):
        return ""
    try:
        now = datetime.fromisoformat(scene["now"])
        age = (now - datetime.fromisoformat(scene["ground_event_at"])).total_seconds()
    except (KeyError, TypeError, ValueError, OverflowError):
        return ""
    if ((scene["phase"] == "gate_out" and -300 <= age <= 0) or
            (scene["phase"] == "gate_in" and scene.get("ground_event_kind") == "actual_in" and 0 <= age < 300)):
        today = now.astimezone(ZoneInfo("America/Chicago"))
        greeting = "Merry Christmas" if today.month == 12 and today.day <= 25 else "Happy New Year"
        return f"{greeting}, {family} family!"
    return ""


def lighting(scene, gate):
    if not _season(scene):
        return 0.
    if gate and gate.shot == "Light crew":
        return _ease(gate.shot_time / 3.6)
    return 1.


def plan(scene, elapsed, cue=None, *, night=False):
    phase = scene["phase"]
    if (scene.get("taxi_replay") or scene.get("motion_disabled")
            or phase not in ("gate_out", "gate_in", "taxi_out")):
        return None
    try:
        age = (datetime.fromisoformat(scene["now"]) - datetime.fromisoformat(scene["ground_event_at"])).total_seconds()
    except (ValueError, TypeError, KeyError):
        return None
    variant = "B738" if scene.get("aircraft_type") == "B738" else "B739"
    if phase == "taxi_out":
        # Illustration only after a confirmed OUT. Yield immediately to a fix.
        progress = cue.seconds(scene, age) if cue else age
        if (not unpositioned(scene) or scene.get("taxi_points") or scene.get("ground_event_kind") != "actual_out"
                or not 0 <= progress < 35):
            return None
        return Gate(variant, False, 0., elapsed, "Pushback", progress, 1., 10.*_ease(progress/35))
    arriving = phase == "gate_in"
    sec = max(0., age if arriving else -age)
    # Pivot around the terminal end. Arrival and departure use different clocks.
    bridge = 1.-_ease((sec-7)/30) if arriving else _ease((210-sec)/100)
    t = elapsed % 23
    # Vary the insert across both continuous cycles and returns to the card.
    anchor = (datetime.fromisoformat(scene["ground_event_at"]).timestamp()
              if scene.get("history_replay") else datetime.fromisoformat(scene["now"]).timestamp()-elapsed)
    cycle = int(elapsed//23) + round(anchor)//60
    if t < 4:
        shot, start = "At the stand", 0
    elif t < 7.5:
        start = 4
        if (arriving and sec < 40) or (not arriving and 105 < sec <= 230):
            shot = "Jet bridge"
        elif not arriving and sec <= 480:
            shot = "Tow team"
        elif not arriving and sec > 44*60:
            shot = "Galley service" if sec < 56*60 else "Service lane"
        else:
            shot = "Bags off" if arriving else "Bags on"
    elif t < 14.5:
        start = 7.5
        shot = (("Welcome home" if arriving else "Welcome aboard") if t < 10.3 else
                "Deplaning" if arriving and sec >= 40 else
                "Boarding" if not arriving and 480 < sec <= 2400 else "Cabin")
    elif t < 18.5:
        start = 14.5
        shot = ("Jet bridge", "Service lane", "Fan detail")[cycle % 3]
    else:
        start = 18.5
        shot = "At the stand"
    # One 4.5-second insert at most. Salt the order per leg, without ever
    # rolling dice per frame. Leave every fourth circuit uninterrupted.
    if t >= 18.5 and cycle % 4:
        options = SURPRISES if _season(scene) else SURPRISES - {"Light crew"}
        order = sorted(options)
        if night:
            order.append("Light dancer")
            if "Light crew" in options:
                order.insert(2, "Light crew")
        seed = crc32(str((scene.get("number"), scene.get("origin"), phase)).encode())
        shot = order[(seed + cycle - cycle//4) % len(order)]
    if scene.get("day_reel") and t >= 18.5:
        # A short reel may have just one visit per gate. Vary the inserts
        # over the six gates even for a same-number out-and-back.
        cast = ("Balance beam", "Pilot cuddle", "Mat practice",
                "Stitch by stitch", "Story time", "Lunch break")
        shot = cast[scene["cameo"] % len(cast)]
    return Gate(variant, arriving, sec, elapsed, shot, t-start, bridge, 0.)


GUESTS = {"Pilot cuddle", "Seat inspector", "Pickle parade", "Space cadet", "Lunch break"}
CABIN = {"Welcome aboard", "Welcome home", "Cabin", "Boarding", "Deplaning"} | GUESTS
CAMEOS = {"Stowaway", "Bob on the wing", "Sky circus", "Light dancer"}
SURPRISES = CAMEOS | GUESTS | PERFORMERS
CLOSEUPS = CABIN | SURPRISES | {"Fan detail", "Jet bridge", "Bags on", "Bags off", "Galley service",
                           "Service lane", "Tow team", "Pushback"}


def lens(gate):
    """Return eye and aim in model coordinates and tangent of half horizontal FOV."""
    from . import gate_cabin, gate_friends
    name, t = gate.shot, gate.shot_time
    f = FORWARD_PLUG if gate.variant == "B738" else 0.
    if name in PERFORMERS:
        from . import gate_performers
        return gate_performers.camera(name, t, f)
    if name in GUESTS:
        return gate_cabin.guest_camera(name, gate.variant, gate.arriving, gate.seconds, t)
    if name == "Fan detail":
        return (5.75-.35*t, -1.23-.14*t, -11.65+.39*t), (4.67, -1.87, -6.32), .63
    if name in CABIN:
        return gate_cabin.camera(gate.variant, gate.arriving, gate.seconds, t)
    if name in CAMEOS:
        return gate_friends.camera(name, t, f)
    if name in ("Bags on", "Bags off"):
        if gate.arriving:
            a = .75-.56*t
            return (5.8+5.7*cos(a), .64+.44*t, -11.6+f+5.7*sin(a)), (5.,-1.71,-11.6+f), .87
        return (11.8-t*.46, 2.91-.24*t, -14.16+f), (5., -1.58, -11.6+f), .8
    if name == "Jet bridge":
        return (-19.+1.25*t, 5.9-t*.6, -10+f), (-5.5, -.15, -16.08+f), .73
    if name == "Galley service":
        return (19.-t*1.3, 2.6-t*.4, -25+f), (4., -.65, -16+f), .65
    if name == "Service lane":
        return (-27.+t, 4.+t*1.5, 23.-t*3), (-3., -1., 4.), .70
    if name == "Tow team":
        return (14.-t, 1.-t*.5, -32+f), (.5, -1., -19+f), .6
    if name == "Pushback":
        return (20.+t*.32, 3.+.2*t, -33), (0., -1., -15+f+gate.push), .61
    a = .99 + .41*sin(gate.elapsed * 2*pi/23)
    # Frame the entire jet in the left two thirds beside the airport inset.
    return (55*sin(a), 13+5*cos(a*3), -55*cos(a)), (-13*cos(a), .15, -13*sin(a)), .68


def poses(gate):
    from . import gate_cabin, gate_friends, gate_ramp
    if gate.shot in GUESTS:
        yield from gate_cabin.guest_poses(gate.shot, gate.variant, gate.arriving, gate.seconds, gate.shot_time)
        return
    if gate.shot in CABIN:
        yield from gate_cabin.poses(gate.variant, gate.arriving, gate.seconds, gate.shot_time)
        return
    open_bay = False
    for name, (x, y, z) in gate_ramp.poses(gate.variant, gate.arriving, gate.seconds, gate.elapsed):
        if gate.shot == "Fan detail" and z < 0 and (name == "ramp_loader" or name.startswith("ramp_bag")):
            continue
        if name.startswith("ramp_bag") and gate.shot == "Stowaway":
            continue
        open_bay |= name == "ramp_bays"
        yield name, (x, y, z + (gate.push if name == "ramp_push" else 0.))
    if gate.shot in PERFORMERS:
        from . import gate_performers
        yield from gate_performers.poses(gate.shot, gate.shot_time, gate.variant)
    elif gate.shot in CAMEOS:
        if gate.shot == "Stowaway" and not open_bay:
            yield "ramp_bays", (0., 0., 0.)
        yield from gate_friends.poses(gate.shot, gate.shot_time, gate.variant)
