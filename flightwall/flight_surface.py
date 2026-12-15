"""Small, offline surface diagrams for illustrated family views.

Only an exact matching provider gate is highlighted on a live diagram.
A sample taxi path is restricted to explicitly synthetic previews.
"""
from datetime import datetime, timezone
from functools import lru_cache
import heapq
import json
import math
import re
from PIL import Image, ImageDraw, ImageFont

from .operating_map import ASSETS, distance_miles
from .mycrew import airport_zone
from .time_format import format_time


GATE_PHASES = ("gate_out", "gate_in")
TAXI_PHASES = ("taxi_out", "taxi_in")
GROUND_TITLES = {"gate_out": "BEFORE DEPARTURE", "taxi_out": "TAXI OUT",
                 "taxi_in": "TAXI IN", "gate_in": "AT ARRIVAL GATE"}


def unpositioned(scene):
    """Only a surface fix can put a plane on a diagram. Never use a field centre."""
    return (scene.get("phase") in GATE_PHASES or scene.get("illustrative_ground")
            or scene.get("illustrative_rollout") or False)


def _airport_clock(stamp, code):
    try:
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if moment.utcoffset() is not None:
            local = moment.astimezone(airport_zone(code) or timezone.utc)
            return format_time(local, include_zone=True)
    except (AttributeError, TypeError, ValueError, OverflowError):
        pass
    return "--"


def touchdown_clock(scene):
    """Provider landing event, localized to the destination, never the schedule."""
    return _airport_clock(scene.get("touchdown_at"), scene["destination"])


def ground_event(scene):
    kind = {"scheduled_out": "SCHEDULED OUT", "estimated_out": "ESTIMATED OUT",
            "actual_out": "LEFT GATE", "actual_on": "TOUCHDOWN", "actual_in": "AT GATE"}
    return (kind.get(scene.get("ground_event_kind"), "EVENT TIME"),
            _airport_clock(scene.get("ground_event_at"), scene[field_side(scene)]))


def field_side(scene):
    """A verified arrival always uses the destination, even for a short hop."""
    if scene.get("phase") in ("gate_out", "taxi_out"):
        return "origin"
    if scene.get("phase") in ("rollout", "taxi_in", "gate_in") or scene.get("arrival_stage") == "approach":
        return "destination"
    here = scene["longitude"], scene["latitude"]
    return min(("origin", "destination"), key=lambda k: distance_miles(here, scene[k+"_lonlat"]))


@lru_cache(maxsize=1)
def _elevations():
    """Public reference elevations in feet. Never substitute sea level."""
    try:
        path = ASSETS / "airport-elevations.json"
        if path.stat().st_size <= 350_000:
            rows = json.loads(path.read_bytes())
            if isinstance(rows, dict) and len(rows) <= 20_000:
                return {k: v for k, v in rows.items() if re.fullmatch("[A-Z]{3}", k)
                        and type(v) is int and -2000 <= v <= 20000}
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def field_height(scene):
    """Visual reference above the nearby field, not radar or terrain AGL."""
    altitude = scene.get("altitude_feet")
    if altitude is None or "origin_lonlat" not in scene or "destination_lonlat" not in scene:
        return None, None
    here = scene["longitude"], scene["latitude"]
    side = field_side(scene)
    elevation = _elevations().get(scene[side])
    limit = 35 if scene.get("arrival_stage") == "approach" else 24
    if elevation is None or distance_miles(here, scene[side+"_lonlat"]) > limit:
        return None, None
    return side, altitude-elevation


@lru_cache(maxsize=8)
def airfield(code):
    if not isinstance(code, str) or not re.fullmatch("[A-Z]{3}", code):
        return None
    try:
        folder = ASSETS / "field"
        path = folder / (code + ".json")
        tile = folder / (code + ".jpg")
        if path.stat().st_size > 2_000_000 or not tile.is_file():
            return None
        data = json.loads(path.read_text("utf-8"))
        lon, lat = data["origin"]
        if (not -180 <= lon <= 180 or not -85 < lat < 85 or not 2000 <= data["radius"] <= 20000
                or not data["ways"].get("runway") or not data["ways"].get("taxiway")
                or not isinstance(data["gates"], list)):
            return None
        return data
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None


def nearest_field(scene):
    ll = scene["longitude"], scene["latitude"]
    which = field_side(scene)
    if distance_miles(ll, scene[which+"_lonlat"]) > 24:
        return None
    code = scene[which]
    return code if airfield(code) else None


def field_texture(code):
    """An RGB relief tile, plus the geographic texture transform."""
    data = airfield(code)
    if not data:
        return None
    lon, lat = data["origin"]
    dy = data["radius"]/111195.
    dx = dy/math.cos(math.radians(lat))
    try:
        with Image.open(ASSETS / "field" / (code + ".jpg")) as im:
            if im.size != (4096, 4096) or im.format != "JPEG":
                return None
            return im.convert("RGB"), (lon-dx, lat+dy, .5/dx, -.5/dy)
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def _sample_path(taxi, point):
    """Illustrate one connected stretch of mapped pavement. No runway assignment."""
    edges = {}
    for _, line in taxi:
        for p, q in zip(line, line[1:]):
            p, q = tuple(p), tuple(q)
            if p != q:
                edges.setdefault(p, set()).add(q)
                edges.setdefault(q, set()).add(p)
    if not edges:
        return []
    start = min(edges, key=lambda p: math.dist(p, point))
    if math.dist(start, point) > 350:
        return []
    queue = [(0., start)]
    best = {start: 0.}
    parent = {}
    stop = start
    while queue:
        d, p = heapq.heappop(queue)
        if d != best[p] or d > 1700:
            continue
        if math.dist(p, start) > math.dist(stop, start):
            stop = p
        for q in edges[p]:
            delta = d + math.dist(p, q)
            if delta < best.get(q, math.inf):
                best[q] = delta
                parent[q] = p
                heapq.heappush(queue, (delta, q))
    path = [stop]
    while path[-1] != start:
        path.append(parent[path[-1]])
    return path[::-1] if len(path) > 1 else []


def _plane(d, x, y, size, heading):
    gold, ink = (255, 203, 106), (5, 20, 33)
    d.ellipse((x-size,y-size,x+size,y+size),fill=ink,outline=gold,width=max(1,round(size*.12)))
    if heading is None:
        d.ellipse((x-size*.32,y-size*.32,x+size*.32,y+size*.32), fill=gold)
        return
    s, c = math.sin(math.radians(heading)), math.cos(math.radians(heading))
    outline = [(0,-9),(1,-7),(1,-2),(7,2),(7,3),(1,1),(1,5),(3,7),(3,8),(0,7),
               (-3,8),(-3,7),(-1,5),(-1,1),(-7,3),(-7,2),(-1,-2),(-1,-7)]
    d.polygon([(x+size*.093*(a*c-b*s), y+size*.093*(a*s+b*c)) for a,b in outline], fill=gold)


def surface_map(scene, side, width, height):
    """North up. The marker never snaps to a taxiway, stand or runway."""
    code = scene[side]
    data = airfield(code)
    if not data:
        return None
    taxi = scene["phase"] in TAXI_PHASES and not unpositioned(scene)
    cx, cy = data["origin"]
    px = (scene["longitude"]-cx)*111195*math.cos(math.radians(cy))
    py = (cy-scene["latitude"])*111195
    preview = bool(scene.get("preview"))
    ways = data["ways"]
    path = _sample_path(ways["taxiway"], (px,py)) if preview and taxi else []
    gate = scene.get("gate_"+side)
    marks = {(x,y) for ref,x,y in data["gates"] if gate and ref == gate}
    w, h = 2*width, 2*height
    u = w/480
    aqua, muted, gold = (112,245,232), (160,193,210), (255,204,113)
    result = Image.new("RGBA",(w,h),(4,19,32,242))
    d = ImageDraw.Draw(result)
    def text(x,y,value,size,fill,anchor="lm"):
        d.text((x,y),value,font=ImageFont.load_default(size=round(size*u)),fill=fill,anchor=anchor)
    # Fit the terminal complex, every runway, and the exact position.
    pts = [(px,py)]+[p for _, line in ways["runway"] for p in line]
    xx, yy = zip(*pts)
    center = ((max(xx)+min(xx))*.5, (max(yy)+min(yy))*.5)
    factor = min((w-52*u)/max(200,max(xx)-min(xx)),(h-122*u)/max(200,max(yy)-min(yy)))
    def at(p):
        return (round(w/2+(p[0]-center[0])*factor), round(h*.512+(p[1]-center[1])*factor))
    for key,color in (("apron",(32,62,79)),("terminal",(175,212,219)),("hangar",(85,115,135))):
        for _,line in ways.get(key,[]):
            if len(line)>2:
                d.polygon([at(p) for p in line], fill=color)
    for key, color, thick in (("parking_position",(51,105,121),.85),("taxiway",(51,140,161),1.4),
                              ("runway",(196,220,229),4.4)):
        for _,line in ways.get(key, []):
            if len(line)>1:
                d.line([at(p) for p in line],fill=color,width=max(1,round(u*thick)))
    if path:
        d.line([at(p) for p in path],fill=aqua,width=max(2,round(3*u)),joint="curve")
    if len(marks)==1:
        x,y=at(next(iter(marks)))
        d.ellipse((x-6*u,y-6*u,x+6*u,y+6*u),fill=aqua,outline=(4,19,32),width=2)
    if not unpositioned(scene):
        _plane(d,*at((px,py)),16*u,scene.get("heading_degrees"))
    d.rectangle((0,0,w,42*u),fill=(8,33,50))
    text(16*u,22*u,code+"   /   SURFACE",18,aqua)
    text(w-30*u,22*u,("GATE "+gate+"     " if gate else "")+"N",16,gold,"rm")
    d.polygon([(w-19*u,12*u),(w-13*u,29*u),(w-19*u,25*u),(w-25*u,29*u)],fill=gold)
    d.rectangle((0,h-35*u,w,h),fill=(8,33,50))
    text(15*u,h-18*u,"EXAMPLE TAXI" if path else "AIRPORT AREA",14,muted)
    text(w-14*u,h-18*u,"© OpenStreetMap contributors",13,muted,"rm")
    d.rounded_rectangle((0,0,w-1,h-1),radius=round(12*u),outline=(71,122,144),width=max(1,round(1.3*u)))
    mask=Image.new("L",(w,h))
    ImageDraw.Draw(mask).rounded_rectangle((0,0,w-1,h-1),radius=round(12*u),fill=255)
    result.putalpha(mask)
    return result.resize((width,height),Image.Resampling.LANCZOS)
