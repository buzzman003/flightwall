"""High-resolution title and data rail for the flight illustration."""
import math
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFont

from .flight_cockpit import cruise_disk
from .flight_surface import nearest_field, surface_map
from .operating_map import _runways, distance_miles

ICE = (228, 245, 255)
AQUA = (112, 245, 232)
GOLD = (255, 204, 113)
INK = (5, 18, 34, 219)
# Broad geographic points of interest, not line-of-sight claims.
PLACES = (
    ("Gateway Arch", "ST. LOUIS", -90.1848, 38.6247, 52),
    ("Grand Canyon", "MATHER POINT", -112.1078, 36.0595, 70),
    ("Las Vegas", "NEVADA", -115.17, 36.11, 50),
    ("New Providence", "THE BAHAMAS", -77.38, 25.03, 52),
    ("Grand Bahama", "THE BAHAMAS", -78.54, 26.56, 46),
    ("Andros Island", "THE BAHAMAS", -77.99, 24.66, 53),
    ("Bimini", "THE BAHAMAS", -79.30, 25.73, 38),
    ("Emerald Coast", "DESTIN", -86.49, 30.39, 48),
    ("Cape Canaveral", "SPACE COAST", -80.60, 28.46, 45),
    ("Centennial Olympic Park", "ATLANTA", -84.3932, 33.7600, 48),
    ("Blue Bridge", "GRAND RAPIDS", -85.6762, 42.9654, 48),
    ("Ravenel Bridge", "CHARLESTON", -79.9197, 32.8037, 48),
    ("San Juan", "PUERTO RICO", -66.11, 18.46, 54),
    ("Miami Beach", "FLORIDA", -80.13, 25.79, 33),
    ("Lake Michigan", "CHICAGO", -87.61, 41.89, 50),
    ("Manhattan", "NEW YORK", -73.98, 40.76, 45),
    ("New Orleans", "LOUISIANA", -90.07, 29.95, 44),
)


def _place(point):
    candidates = []
    for name, where, lon, lat, limit in PLACES:
        miles = distance_miles(point, (lon,lat))
        if miles <= limit:
            candidates.append((miles, name, where))
    return min(candidates, default=None)


@lru_cache(maxsize=24)
def _font(size):
    return ImageFont.load_default(size=size)


def _inset(draw, scene, airport, x, y, r, s):
    """North-up diagram. No guessed taxiway, glide path or assigned runway."""
    def u(v):
        return round(v*s)
    def label(p, text, size, color):
        draw.text(p, text, font=_font(u(size)), fill=color, anchor="mm")
    ll = scene[airport+"_lonlat"]
    def project(p):
        return ((p[0]-ll[0])*math.cos(math.radians(ll[1]))*69.1,(ll[1]-p[1])*69.1)
    plane = project((scene["longitude"], scene["latitude"]))
    strips = [(project(a),project(b)) for a,b,_ in _runways().get(scene[airport],())]
    scale = r*.75/max(1.4, math.hypot(*plane), *(math.hypot(*v) for line in strips for v in line))
    def xy(v):
        return x+v[0]*scale,y+v[1]*scale
    for n in (1.,.64,.33):
        a = r*n
        draw.ellipse((x-a,y-a,x+a,y+a), fill=INK if n == 1 else None,
                     outline=(118,173,197,199) if n == 1 else (54,92,118),width=max(1,u(1.3)))
    label((x,y-r*.875),"N",11,AQUA)
    for a,b in strips:
        draw.line([xy(a),xy(b)], fill=(176,205,219), width=max(2,u(4)))
    if not strips:
        draw.ellipse((x-u(4),y-u(4),x+u(4),y+u(4)),fill=ICE)
    px,py = xy(plane)
    if scene["heading_degrees"] is not None:
        a = math.radians(scene["heading_degrees"])
        draw.polygon([(px+u(k)*math.sin(a)+u(j)*math.cos(a),
                       py-u(k)*math.cos(a)+u(j)*math.sin(a)) for k,j in
                      ((13,0),(-9,8),(-5,0),(-9,-8))],fill=GOLD,outline=INK)
    else:
        draw.ellipse((px-u(6),py-u(6),px+u(6),py+u(6)),fill=GOLD)
    label((x,y+r*.84),scene[airport],14,ICE)


def hud(scene, size, inside, night):
    # Cache the texture for the duration of the shot, not each frame.
    w = min(3840, max(960, size[0]))
    h = round(w*size[1]/size[0])
    s = min(w/1440., h/640.)
    def u(v):
        return round(s*v)
    if inside:
        from .flight_cockpit import cockpit
        base = cockpit((w,h), night).copy()
    else:
        base = Image.new("RGBA",(w,h))
    scrim = Image.new("RGBA",(1,h))
    for y in range(h):
        v = max(0., 1.-y/max(1,u(195)), min(1., (u(130)-(h-1-y))/max(1,u(62))))
        scrim.putpixel((0,y),(3,11,24,int(221*v**1.14)))
    base.alpha_composite(scrim.resize((w,h)))
    d = ImageDraw.Draw(base)
    def text(x, y, value, px, color=ICE, anchor="lm", bold=False):
        stroke = int(bold and px*s >= 22)
        d.text((x,y),value,font=_font(max(9,u(px))),fill=color,stroke_width=stroke,stroke_fill=color,anchor=anchor)

    left, right = u(44), w-u(44)
    d.rounded_rectangle((left,u(27),left+u(5),u(90)),u(2),fill=AQUA)
    text(left+u(20),u(35),"BUZZ   /   FLIGHT VIEW",16,AQUA,bold=True)
    text(left+u(20),u(74),scene['origin'],38,bold=True)
    text(left+u(144),u(74),scene['destination'],38,bold=True)
    d.line((left+u(106),u(74),left+u(131),u(74)),fill=ICE,width=u(2))
    d.line([(left+u(123),u(67)),(left+u(131),u(74)),(left+u(123),u(81))],fill=ICE,width=u(2))
    text(left+u(248),u(75),scene["number"],24,ICE)
    note = "SAMPLE FLIGHT" if scene.get("preview") else "ILLUSTRATED VIEW"
    text(right,u(35),note,17,GOLD,anchor="rm",bold=True)
    view = "RIGHT SEAT" if inside else "EXTERIOR"
    age = int(scene["position_age_seconds"])
    freshness = "JUST NOW" if age<15 else (f"{age//15*15}s+" if age < 60 else f"{age//60} MIN AGO")
    text(right,u(65),view+("   /   SIMULATED" if scene.get("preview") else "   /   FIX "+freshness),16,ICE,"rm")
    if scene.get("paused") or scene.get("hold_seconds"):
        flag = "PAUSED" if scene.get("paused") else "DELAY  %d s" % scene["hold_seconds"]
        pos = u(53) + int(h*scene.get("top_reserved_fraction", 0))
        d.rounded_rectangle((w//2-u(92),pos-u(21),w//2+u(92),pos+u(21)),u(9),fill=INK)
        text(w//2,pos,flag,23,GOLD,"mm",True)
    here = scene["longitude"], scene["latitude"]
    near = min(("destination","origin"),key=lambda k:distance_miles(here, scene[k+"_lonlat"]))
    local = scene["phase"] == "taxi_out" or (distance_miles(here,scene[near+"_lonlat"]) < 19
             and scene.get("altitude_feet") is not None and scene["altitude_feet"] <= 5000)
    detail = None
    if local:
        wide = scene["phase"] == "taxi_out"
        detail = surface_map(scene,near,u(450 if wide else 358),u(286 if wide else 218))
    if detail:
        base.alpha_composite(detail,(right-detail.width,h-u(110)-detail.height))
    elif local:
        _inset(d,scene,near,right-u(96),h-u(222),u(94),s)
    elif not inside:
        chart = cruise_disk(scene,u(194))
        base.alpha_composite(chart,(right-u(194),h-u(319)))
    if not detail and nearest_field(scene):
        text(right,h-u(105),"© OpenStreetMap contributors",13,ICE,"rm")
    # Geographical caption with a little drawn silhouette and range.
    place = _place(here)
    if place and not inside:
        miles, name, where = place
        y = h-u(152)
        boxw = max(u(268), _font(u(24)).getlength(name)+u(112))
        d.rounded_rectangle((left,y-u(38),left+boxw,y+u(38)),u(15),fill=INK,outline=(126,175,189,137),width=1)
        x = left+u(42)
        if name == "Gateway Arch":
            for r in (19,22):
                d.line([(x+u(r*j/24),y+u(43*(math.cosh(1.5*j/24)-1)/(math.cosh(1.5)-1)-22)) for j in range(-24,25)],fill=AQUA,width=max(1,u(2)))
        elif name == "Centennial Olympic Park":
            for j,k in ((-1,0),(0,0),(1,0),(-.5,1),(.5,1)):
                cx,cy = x+u(14*j), y+u(12*k-5)
                d.ellipse((cx-u(8),cy-u(8),cx+u(8),cy+u(8)),outline=AQUA,width=max(1,u(2)))
        elif name in ("Ravenel Bridge","Blue Bridge"):
            for j in (-12,12):
                d.line((x+u(j),y-u(15),x+u(j),y+u(16)),fill=AQUA,width=max(1,u(2)))
                d.line([(x+u(j-12),y+u(7)),(x+u(j),y-u(15)),(x+u(j+12),y+u(7))],
                       fill=AQUA,width=max(1,u(2)))
            d.line((x-u(26),y+u(8),x+u(26),y+u(8)),fill=ICE,width=max(1,u(2)))
        elif name == "Las Vegas":
            for j,z in enumerate((12,26,32,21,40,12)):
                a = x+u(8*j-23)
                d.rectangle((a,y+u(17-z),a+u(6),y+u(17)),fill=AQUA)
        else:
            for j in (-1,0,1):
                d.line([(x+u(i),y+u(10*j+4*math.sin(i/6))) for i in range(-22,23)],fill=AQUA,width=max(1,u(2)))
        text(x+u(38),y-u(13),name,23,ICE,bold=True)
        text(x+u(38),y+u(14),f"{where}   /   {round(miles)} MI",14,AQUA)
    fields = [("ALTITUDE", "altitude_feet", " FT"),("GROUND SPEED","groundspeed_knots"," KT"),
              ("HEADING","heading_degrees","°"),("TO "+scene['destination'],"remaining_miles"," MI")]
    metrics = []
    for name, key, unit in fields:
        val = scene.get(key)
        if key == "altitude_feet" and scene["phase"] == "taxi_out" and val is None:
            metrics.append(("PHASE", "TAXI OUT"))
        else:
            metrics.append((name, f"{val:,.0f}"+unit if val is not None else "--"))
    if scene.get("weather"):
        metrics.append((scene['weather_station']+" METAR",scene['weather'].upper()))
    else:
        metrics.append(("AIRCRAFT MODEL","737-900"))
    d.line((left,h-u(92),right,h-u(92)),fill=(160,210,239,117),width=1)
    for i,(name,value) in enumerate(metrics):
        x = left+round((right-left)*(.205*i))
        text(x,h-u(67),name,17,AQUA)
        text(x,h-u(33),value,25 if i==4 else 31,ICE,bold=True)
    return base
