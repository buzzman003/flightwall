"""A miniature turnaround. All coordinates here belong to a stage, never a map."""
from datetime import datetime
from math import sin, cos, pi
from typing import NamedTuple

from .aircraft_mesh import FORWARD_PLUG
from .flight_surface import unpositioned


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


def plan(scene, elapsed, cue=None):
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
    # Pick a different insert on successive returns to the card. At five
    # minutes the normal rotation gives way to a continuous gate sequence.
    anchor = (datetime.fromisoformat(scene["ground_event_at"]).timestamp()
              if scene.get("history_replay") else datetime.fromisoformat(scene["now"]).timestamp()-elapsed)
    cycle = int(elapsed//23) + int(anchor)//60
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
        shot = "Service lane" if cycle % 2 else "Jet bridge"
    else:
        start = 18.5
        shot = "At the stand"
    # Optional tiny festival cameos, never during pushback or a taxi replay.
    # Vary them on successive normal visits as well as during the long hold.
    if (7.5 <= t < 10.3 and cycle % 6 == 0 and not arriving and sec > 480) or (
            18.5 <= t < 23 and cycle % 3 == 1):
        if not arriving and 21*60 <= sec <= 45*60:
            shot = "Light dancer"
        else:
            shot = ("Stowaway", "Bob on the wing", "Sky circus")[(cycle//3) % 3]
    return Gate(variant, arriving, sec, elapsed, shot, t-start, bridge, 0.)


CABIN = {"Welcome aboard", "Welcome home", "Cabin", "Boarding", "Deplaning"}
CAMEOS = {"Stowaway", "Bob on the wing", "Sky circus", "Light dancer"}
CLOSEUPS = CABIN | CAMEOS | {"Jet bridge", "Bags on", "Bags off", "Galley service",
                           "Service lane", "Tow team", "Pushback"}


def lens(gate):
    """Return eye and aim in model coordinates and tangent of half horizontal FOV."""
    from . import gate_cabin, gate_friends
    name, t = gate.shot, gate.shot_time
    f = FORWARD_PLUG if gate.variant == "B738" else 0.
    if name in CABIN:
        return gate_cabin.camera(gate.variant, gate.arriving, gate.seconds, t)
    if name in CAMEOS:
        return gate_friends.camera(name, t, f)
    if name in ("Bags on", "Bags off"):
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
    if gate.shot in CABIN:
        yield from gate_cabin.poses(gate.variant, gate.arriving, gate.seconds, gate.shot_time)
        return
    open_bay = False
    for name, (x, y, z) in gate_ramp.poses(gate.variant, gate.arriving, gate.seconds, gate.elapsed):
        if name.startswith("ramp_bag") and gate.shot == "Stowaway":
            continue
        open_bay |= name == "ramp_bays"
        yield name, (x, y, z + (gate.push if name == "ramp_push" else 0.))
    if gate.shot in CAMEOS:
        if gate.shot == "Stowaway" and not open_bay:
            yield "ramp_bays", (0., 0., 0.)
        yield from gate_friends.poses(gate.shot, gate.shot_time, gate.variant)
