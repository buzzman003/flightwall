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

from .operating_map import ASSETS, distance_miles, _runways
from .taxi_chart import draw_track, likely_strip, project, segments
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


def _atl_markings(image, data):
    """Bake the chart once per field load. White runway paint is drawn last in GL."""
    factor = image.width / (2*data["radius"])
    center = image.width / 2
    lines = [[(round(center+x*factor), round(center+y*factor)) for x,y in points]
             for _,points in data["ways"]["taxiway"] if len(points) >= 2]
    draw = ImageDraw.Draw(image)
    # All shoulders, then all paving, then lead-ins so junctions stay open.
    for meters, color in ((37, (119,119,111)), (26, (162,160,150)), (2, (238,186,64))):
        for line in lines:
            draw.line(line, fill=color, width=max(1,round(meters*factor)), joint="curve")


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
            image = im.convert("RGB")
            if code == "ATL":
                _atl_markings(image, data)
            return image, (lon-dx, lat+dy, .5/dx, -.5/dy)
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


def _pixels(w, h, center, factor):
    def at(p):
        return round(w/2+(p[0]-center[0])*factor), round(h*.512+(p[1]-center[1])*factor)
    return at


def _pavement(ways, w, h, center, factor, tracked):
    result = Image.new("RGBA",(w,h),(4,19,32,242))
    d = ImageDraw.Draw(result)
    u = w/480
    at = _pixels(w, h, center, factor)
    if tracked:
        # A north-up reference grid also works without a terminal tile.
        step = 250 if factor*250 > 40*u else 500
        x0, y0 = at((0,0))
        pitch = max(1, round(step*factor))
        for x in range(x0 % pitch, w, pitch):
            d.line((x,0,x,h), fill=(14,42,57), width=max(1,round(u)))
        for y in range(y0 % pitch, h, pitch):
            d.line((0,y,w,y), fill=(14,42,57), width=max(1,round(u)))
    for key,color in (("apron",(32,62,79)),("terminal",(175,212,219)),("hangar",(85,115,135))):
        for _,line in ways.get(key,[]):
            if len(line)>2:
                d.polygon([at(p) for p in line], fill=color)
    taxi_color = (51,115,140) if tracked else (51,140,161)
    for key, color, thick in (("parking_position",(51,105,121),.85),("taxiway",taxi_color,1.4),
                              ("runway",(196,220,229),4.4)):
        for _,line in ways.get(key, []):
            if len(line)>1:
                d.line([at(p) for p in line],fill=color,width=max(1,round(u*thick)))
    return result


@lru_cache(maxsize=1)
def _replay_pavement(code, w, h, center, factor):
    # Cache only public airport geometry, never the trail or aircraft.
    return _pavement(airfield(code)["ways"], w, h, center, factor, True)


@lru_cache(maxsize=24)
def _map_font(px):
    return ImageFont.load_default(size=px)


def surface_map(scene, side, width, height):
    """North up. The marker never snaps to a taxiway, stand or runway."""
    code = scene[side]
    data = airfield(code)
    trace = scene.get("taxi_points") if scene.get("phase") in (*GROUND_TITLES, "rollout") else None
    if not data and not trace:
        return None
    centre = data["origin"] if data else scene[side+"_lonlat"]
    paths = segments(trace or (), centre)
    if not data and not paths:
        return None
    # Runway-only reference geometry is available for many more airports
    # than the detailed terminal and taxiway charts.
    if data:
        ways = data["ways"]
    else:
        ways = {"runway": [("", [project(*a, centre), project(*b, centre)])
                           for a, b, _ in _runways().get(code, ())]}
    strip = likely_strip(paths, ways["runway"]) if paths else None
    taxi = scene["phase"] in TAXI_PHASES and not unpositioned(scene)
    px, py = project(scene["longitude"], scene["latitude"], centre)
    preview = bool(scene.get("preview"))
    path = _sample_path(ways["taxiway"], (px,py)) if preview and taxi and not trace else []
    gate = scene.get("gate_"+side)
    marks = {(x,y) for ref,x,y in data["gates"] if gate and ref == gate} if data else set()
    w, h = 2*width, 2*height
    u = w/480
    aqua, muted, gold = (112,245,232), (160,193,210), (255,204,113)
    # Replay uses the whole track's bounds from frame one, so the runway
    # and terminal stay still as the route unfolds. Live tracks auto-fit.
    if paths:
        pts = [fix.xy for group in paths for fix in group]
        if scene.get("taxi_replay") and scene.get("taxi_bounds"):
            west, south, east, north = scene["taxi_bounds"]
            pts.extend((project(west, south, centre), project(east, north, centre)))
        if not unpositioned(scene):
            pts.append((px, py))
        if len(marks) == 1:
            pts.extend(marks)
    else:
        pts = [(px,py)]+[p for _, line in ways["runway"] for p in line]
    xx, yy = zip(*pts)
    center = ((max(xx)+min(xx))*.5, (max(yy)+min(yy))*.5)
    factor = min((w-60*u)/max(1050 if paths else 200,max(xx)-min(xx)),
                 (h-128*u)/max(450 if paths else 200,max(yy)-min(yy)))
    at = _pixels(w, h, center, factor)
    if scene.get("taxi_replay") and paths and data:
        result = _replay_pavement(code, w, h, center, factor).copy()
    else:
        result = _pavement(ways, w, h, center, factor, bool(paths))
    d = ImageDraw.Draw(result)
    def text(x,y,value,size,fill,anchor="lm"):
        d.text((x,y),value,font=_map_font(max(1,round(size*u))),fill=fill,anchor=anchor)
    if path:
        d.line([at(p) for p in path],fill=aqua,width=max(2,round(3*u)),joint="curve")
    if strip:
        line = [at(p) for p in strip[1]]
        d.line(line, fill=(231,177,84), width=round(13*u))
        d.line(line, fill=(73,66,50), width=round(10*u))
    if paths:
        draw_track(d, paths, at, u)
    if len(marks)==1:
        x,y=at(next(iter(marks)))
        d.ellipse((x-6*u,y-6*u,x+6*u,y+6*u),fill=aqua,outline=(4,19,32),width=2)
    if not unpositioned(scene):
        heading = scene.get("heading_degrees")
        if heading is None and not scene.get("taxi_gap"):
            heading = scene.get("taxi_bearing")
        _plane(d,*at((px,py)),16*u,heading)
    d.rectangle((0,0,w,42*u),fill=(8,33,50))
    label = "SURFACE"
    if paths:
        label = "SAMPLE TRACK" if preview else "RECORDED TRACK" if scene.get("taxi_replay") else "GROUND TRACK"
    text(16*u,22*u,code+"   /   "+label,18,aqua)
    text(w-30*u,22*u,("GATE "+gate+"     " if gate else "")+"N",16,gold,"rm")
    d.polygon([(w-19*u,12*u),(w-13*u,29*u),(w-19*u,25*u),(w-25*u,29*u)],fill=gold)
    d.rectangle((0,h-35*u,w,h),fill=(8,33,50))
    if paths:
        if scene.get("taxi_gap"):
            note = "SIGNAL GAP   /   LAST FIX"
        elif strip:
            note = ("POSSIBLE RWY "+strip[0]) if strip[0] else "POSSIBLE RUNWAY"
        elif len(paths)>1:
            note = "PARTIAL TRACK"
        else:
            note = "TAXIWAY VIEW" if data else "RUNWAY VIEW" if ways["runway"] else "TRACK ONLY"
        text(15*u,h-18*u,note,14,gold if strip or scene.get("taxi_gap") else muted)
    else:
        text(15*u,h-18*u,"EXAMPLE TAXI" if path else "AIRPORT AREA",14,muted)
    if data:
        text(w-14*u,h-18*u,"© OpenStreetMap contributors",13,muted,"rm")
    d.rounded_rectangle((0,0,w-1,h-1),radius=round(12*u),outline=(71,122,144),width=max(1,round(1.3*u)))
    mask=Image.new("L",(w,h))
    ImageDraw.Draw(mask).rounded_rectangle((0,0,w-1,h-1),radius=round(12*u),fill=255)
    result.putalpha(mask)
    # Exact 2x supersampling on replay keeps fast-changing track lines
    # and lettering crisp without a full Lanczos filter at every fix.
    return result.reduce(2) if paths else result.resize((width,height),Image.Resampling.LANCZOS)
