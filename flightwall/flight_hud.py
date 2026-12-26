"""High-resolution title and data rail for the flight illustration."""
import math
import re
from functools import lru_cache
from typing import NamedTuple
from PIL import Image, ImageDraw, ImageFont, ImageOps

from .flight_cockpit import cruise_disk
from .flight_place_images import picture
from .flight_landmarks import SIGHTS
from .space_coast import SPACE_COAST_PLACES, choose_landmark
from .flight_surface import (GROUND_TITLES, TAXI_PHASES, _airport_clock, field_height, field_side, ground_event,
                             nearest_field, surface_map, touchdown_clock, unpositioned)
from .operating_map import _runways, distance_miles
from .taxi_chart import replay_clock, replay_hint

ICE = (228, 245, 255)
AQUA = (112, 245, 232)
GOLD = (255, 204, 113)
INK = (5, 18, 34, 219)
# Broad geographic points of interest, not line-of-sight claims.
PLACES = (
    *((name, area, lon, lat, limit) for name, area, lon, lat, limit, _ in SIGHTS),
    ("Gateway Arch", "ST. LOUIS", -90.1848, 38.6247, 52),
    ("Grand Canyon", "MATHER POINT", -112.1078, 36.0595, 70),
    ("Las Vegas", "NEVADA", -115.17, 36.11, 50),
    ("New Providence", "THE BAHAMAS", -77.38, 25.03, 52),
    ("Grand Bahama", "THE BAHAMAS", -78.54, 26.56, 46),
    ("Andros Island", "THE BAHAMAS", -77.99, 24.66, 53),
    ("Bimini", "THE BAHAMAS", -79.30, 25.73, 38),
    ("Emerald Coast", "DESTIN", -86.49, 30.39, 48),
    ("Cape Canaveral", "SPACE COAST", -80.60, 28.46, 45),
    *SPACE_COAST_PLACES,
    ("Centennial Olympic Park", "ATLANTA", -84.3932, 33.7600, 48),
    ("Blue Bridge", "GRAND RAPIDS", -85.6762, 42.9654, 48),
    ("Ravenel Bridge", "CHARLESTON", -79.9197, 32.8037, 48),
    ("San Juan", "PUERTO RICO", -66.11, 18.46, 54),
    ("Miami Beach", "FLORIDA", -80.13, 25.79, 33),
    ("Lake Michigan", "CHICAGO", -87.61, 41.89, 50),
    ("Manhattan", "NEW YORK", -73.98, 40.76, 45),
    ("New Orleans", "LOUISIANA", -90.07, 29.95, 44),
)


class Landmark(NamedTuple):
    miles: float
    name: str
    area: str
    lon: float
    lat: float


def _place(point, observed_at=None):
    candidates = []
    for name, where, lon, lat, limit in PLACES:
        # An inexpensive latitude bound avoids a spherical-distance
        # calculation for every distant postcard on every animation frame.
        if abs(point[1] - lat) * 68 > limit:
            continue
        miles = distance_miles(point, (lon,lat))
        if miles <= limit:
            candidates.append(Landmark(miles, name, where, lon, lat))
    return choose_landmark(candidates, observed_at)


def _relation(scene, place):
    """Direction from this fix. Never claim actual visibility through a window."""
    if place.miles < .25:
        return "NEARBY"
    x = ((place.lon-scene["longitude"]+180) % 360-180)*math.cos(math.radians(scene["latitude"]))
    y = place.lat-scene["latitude"]
    bearing = math.degrees(math.atan2(x, y)) % 360
    heading = scene.get("heading_degrees")
    if heading is None:
        return ("N", "NE", "E", "SE", "S", "SW", "W", "NW")[round(bearing/45) % 8]
    angle = (bearing-heading+180) % 360-180
    return "AHEAD" if abs(angle) < 15 else "BEHIND" if abs(angle) > 165 else (
        str(round(abs(angle)))+"° "+("RIGHT" if angle > 0 else "LEFT"))


def _range(scene, place):
    return (f"{place.miles:.1f}" if place.miles < 10 else f"{place.miles:.0f}")+" MI   /   "+_relation(scene, place)


def _postcard(base, scene, place, u, text, *, compact=False):
    """The matching pin and its leader move in GL. Rasterize the card once."""
    art = picture(place.name)
    x, bottom, width = u(44), base.height-u(112), u(310)
    y = bottom-u(89)
    top = y
    if art is not None:
        if compact:
            thumb = u(127)
            width += thumb
        else:
            top -= min(u(228), round(width*art.height/art.width))
    box = (x, top, x+width, bottom)
    draw = ImageDraw.Draw(base)
    draw.rounded_rectangle(box, u(13), fill=(4, 19, 32, 242))
    if art is not None:
        photo_size = (thumb, bottom-top) if compact else (width, y-top)
        crop = ImageOps.fit(art, photo_size, method=Image.Resampling.LANCZOS)
        mask = Image.new("L", crop.size)
        m = ImageDraw.Draw(mask)
        m.rounded_rectangle((0, 0, width-1, crop.height-1), u(13), fill=255)
        if compact:
            m.rectangle((u(13), 0, thumb, crop.height), fill=255)
        else:
            m.rectangle((0, u(13), width, crop.height), fill=255)
        base.paste(crop, (x, top), mask)
        if compact:
            x += thumb
    draw.rounded_rectangle(box, u(13), outline=(109, 220, 224), width=max(1, u(1.5)))
    text(x+u(16), y+u(17), place.area+"    /    FILE PHOTO" if art else place.area, 13, AQUA)
    size = 23
    while size > 15 and _font(u(size)).getlength(place.name) > u(273):
        size -= 1
    text(x+u(16), y+u(43), place.name, size, ICE, bold=True)
    text(x+u(16), y+u(70), _range(scene, place), 16, GOLD)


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
    if unpositioned(scene):
        label((x,y+r*.84),scene[airport],14,ICE)
        return
    px,py = xy(plane)
    if scene["heading_degrees"] is not None:
        a = math.radians(scene["heading_degrees"])
        draw.polygon([(px+u(k)*math.sin(a)+u(j)*math.cos(a),
                       py-u(k)*math.cos(a)+u(j)*math.sin(a)) for k,j in
                      ((13,0),(-9,8),(-5,0),(-9,-8))],fill=GOLD,outline=INK)
    else:
        draw.ellipse((px-u(6),py-u(6),px+u(6),py+u(6)),fill=GOLD)
    label((x,y+r*.84),scene[airport],14,ICE)


def _journey(draw, scene, right, y, u, text):
    """Highlight one phase, without implying progress along a real taxi path."""
    nodes = [(scene["origin"], "gate_out"), ("TAXI OUT", "taxi_out"), ("FLIGHT", "airborne"),
             ("TAXI IN", "taxi_in"), (scene["destination"], "gate_in")]
    left = right-u(450)
    draw.rounded_rectangle((left,y-u(22),right,y+u(38)),u(12),fill=INK)
    draw.line((left+u(43),y,right-u(43),y),fill=(74,114,132),width=max(1,u(2)))
    for i, (label, phase) in enumerate(nodes):
        x = left+u(43+i*91)
        active = scene["phase"] == phase
        color = GOLD if active else (173,207,218)
        radius = u(6 if active else 4)
        if active:
            ring = u(11)
            draw.ellipse((x-ring,y-ring,x+ring,y+ring),fill=INK,outline=GOLD,width=max(1,u(1.5)))
        draw.ellipse((x-radius,y-radius,x+radius,y+radius),fill=color)
        text(x,y+u(23),label,14,color,"mm")


def _replay_panel(draw, scene, right, bottom, u, text):
    """Elapsed recording time, not time remaining to reach a gate."""
    left, top = right-u(548), bottom-u(105)
    draw.rounded_rectangle((left,top,right,bottom), u(13), fill=(4,19,32,243))
    label = "DEPARTURE REPLAY" if scene["phase"] == "taxi_out" else "ARRIVAL REPLAY"
    for x in (left+u(18), left+u(29)):
        draw.polygon([(x,top+u(16)),(x+u(10),top+u(24)),(x,top+u(32))], fill=GOLD)
    text(left+u(52),top+u(25),label,19,GOLD,bold=True)
    text(right-u(17),top+u(25),replay_clock(scene),20,ICE,"rm")
    x1, x2, y = left+u(21), right-u(21), top+u(50)
    x = x1+round((x2-x1)*max(0., min(1., scene.get("replay_progress", 0.))))
    draw.line((x1,y,x2,y),fill=(60,96,116),width=max(1,u(4)))
    draw.line((x1,y,x,y),fill=AQUA,width=max(1,u(4)))
    draw.ellipse((x-u(6),y-u(6),x+u(6),y+u(6)),fill=GOLD)
    coverage = scene.get("taxi_coverage") or {}
    samples, hits = coverage.get("samples"), coverage.get("hits")
    if scene.get("taxi_gap"):
        info = "SIGNAL GAP    /    LAST POSITION"
    elif scene.get("preview"):
        info = "SAMPLE    /    SIMULATED POSITIONS"
    elif samples and hits is not None:
        info = f"ADSB.lol    /    {hits} OF {samples} CHECKS WITH A FIX"
    else:
        info = "ADSB.lol    /    GROUND POSITIONS"
    text(left+u(18),top+u(79),info,15,ICE)
    text(right-u(18),top+u(79),"T    /    "+replay_hint(scene),15,AQUA,"rm")


def _radio_inset(draw, scene, x, y, u, text, *, attributed):
    """A cockpit-style summary. No free text or inferred sender on the TV."""
    from .datalink import PROTOCOLS, WINDOW, topic_for
    from .render import _text, _width

    link = scene["datalink"]
    count, age = link.get("count"), link.get("age_minutes")
    protocol, label = link.get("protocol"), link.get("label", "")
    if (type(count) is not int or not 1 <= count <= 999
            or type(age) is not int or not 0 <= age < WINDOW//60 or protocol not in PROTOCOLS
            or not isinstance(label, str) or (label and not re.fullmatch("[A-Z0-9]{2}", label))):
        return

    def box(x0, y0, x1, y1):
        return x+u(x0), y+u(y0), x+u(x1), y+u(y1)

    # Recessed glass, gray cast surround, six line-select keys on each side.
    for inset, radius, color in ((0, 14, "#101725"), (2, 12, "#9CAAB4"), (3, 11, "#445361")):
        draw.rounded_rectangle(box(inset, inset, 358-inset, 202-inset), u(radius), fill=color)
    for inset, color in ((0, "#758493"), (1, "#182131"), (5, "#030C13")):
        draw.rounded_rectangle(box(37+inset, 7+inset, 321-inset, 195-inset), u(10-inset), fill=color)
    fine, thick = max(1, u(1)), max(1, u(2))
    for cx in (20, 338):
        for cy in (13, 189):
            draw.ellipse(box(cx-4, cy-4, cx+4, cy+4), fill="#8698A8", outline="#121B27")
            draw.line(box(cx-2, cy+2, cx+2, cy-2), fill="#192739", width=fine)
        for cy in range(31, 172, 28):
            draw.rounded_rectangle(box(cx-13, cy-9, cx+13, cy+10), u(4), fill="#10151E")
            draw.rounded_rectangle(box(cx-11, cy-8, cx+11, cy+6), u(3), fill="#2D3946", outline="#768795")
            draw.line(box(cx-6, cy, cx+6, cy), fill=ICE, width=thick)

    mid, left, right = x+u(179), x+u(56), x+u(302)
    heading = "ACARS / DATA" if protocol in ("ACARS", "VDL2") and label else "DIGITAL RADIO"
    start = mid + u(17) - _width(heading, thick)//2
    _text(draw, (start, y+u(31)-7*thick//2), heading, AQUA, thick)
    cx, cy = start-u(22), y+u(31)
    for r in (7, 12):
        bounds = cx-u(r), cy-u(r), cx+u(r), cy+u(r)
        for angle in (0, 180):
            draw.arc(bounds, angle-53, angle+53, fill=AQUA, width=thick)
    draw.ellipse((cx-thick, cy-thick, cx+thick, cy+thick), fill=AQUA)
    for cy in (46, 128):
        draw.line(box(55, cy, 303, cy), fill="#355565", width=fine)
    from .airframes import routine_uplink, systems_header
    excerpt = (routine_uplink(link.get("excerpt")) if link.get("direction") == "uplink"
               and not scene.get("history_replay") and "Airframes.io" in link.get("source", "") else None)
    header = (systems_header(link.get("excerpt")) if link.get("direction") == "downlink" and label == "H1"
              and not scene.get("history_replay") and "Airframes.io" in link.get("source", "") else None)
    kind = ("TO AIRCRAFT" if excerpt else "FROM AIRCRAFT" if header else
            "NO SAVED TEXT" if scene.get("day_reel") else "NO TEXT AVAILABLE")
    text(left, y+u(61), kind, 15, AQUA)
    text(right, y+u(61), f"{age} MIN AGO" if age else "JUST NOW", 17, GOLD, "rm")
    topic = "ACARS activity" if protocol == "VDL2" and scene.get("day_reel") else topic_for(protocol, label)
    total = ("LATEST MESSAGE" if link.get("count_incomplete")
             else f"{count} MESSAGE{'S' if count != 1 else ''} IN {WINDOW//60} MIN")
    if header:
        text(mid, y+u(87), "Systems report / header", 18, ICE, "mm", True)
        text(mid, y+u(112), header, 13, ICE, "mm")
    elif excerpt:
        # Keep the original characters. Wrap the report without splitting off
        # the final weather group or suggesting that an ellipsis is original.
        import textwrap
        lines = textwrap.wrap(excerpt, width=38, break_on_hyphens=False)
        size = 19 if len(lines) < 3 else 15
        while size > 9 and any(_font(max(9,u(size))).getlength(line)>u(318) for line in lines):
            size -= 1
        for i, line in enumerate(lines):
            text(mid, y+u(99+(i-(len(lines)-1)/2)*(16 if len(lines)>2 else 22)), line, size, ICE, "mm")
    else:
        text(mid, y+u(87), topic, 25, ICE, "mm", True)
        text(mid, y+u(113), total, 16, ICE, "mm")
    text(left, y+u(144), protocol, 17, AQUA)
    text(right, y+u(144), "LABEL "+label if label else "UNCLASSIFIED", 15, AQUA, "rm")
    source = link.get("source","ADSB.lol")
    if "Airframes.io" in source:
        text(mid,y+u(162),"Airframes.io and its community of feeders",11,ICE,"mm")
        credit = "ADSB.lol / ODbL 1.0" if "ADSB.lol" in source else "https://airframes.io"
        text(mid,y+u(179),credit,13,AQUA,"mm")
    else:
        credit = "SENDER UNKNOWN" if attributed else "ADSB.lol   /   ODbL 1.0"
        text(mid, y+u(171), credit, 14, (171, 197, 208), "mm")


def _history_bar(draw, scene, x, y, u, text):
    """Daily chapters show original board-local time. Manual playback stays UTC."""
    edge = u(180)
    draw.rounded_rectangle((x-edge,y-u(32),x+edge,y+u(32)),u(11),fill=INK,outline=AQUA)
    mode = ("PAUSED" if scene["history_paused"] else "RADIO" if scene.get("radio")
            else str(scene["history_speed"])+"X")
    text(x-edge+u(16),y-u(11),"REPLAY",16,AQUA,bold=True)
    text(x,y-u(11),scene.get("reel_clock") or scene["now"][11:19]+" UTC",18,ICE,"mm")
    text(x+edge-u(16),y-u(11),mode,16,GOLD,"rm",True)
    fraction = min(1., max(0., scene["history_elapsed"]/max(.001,scene["history_duration"])))
    dx = edge-u(16)
    draw.line((x-dx,y+u(6),x+dx,y+u(6)),fill=(48,77,98),width=u(3))
    pos = x-dx+round(2*dx*fraction)
    draw.line((x-dx,y+u(6),pos,y+u(6)),fill=AQUA,width=u(3))
    draw.ellipse((pos-u(4),y+u(2),pos+u(4),y+u(10)),fill=ICE)
    text(x,y+u(20),scene.get("chapter","UP/DOWN SPEED     LEFT/RIGHT 1 MIN     ESC BACK"),12,ICE,"mm")


def _callsign_panel(base, draw, item, x, y, u, text):
    width = u(706)
    draw.rounded_rectangle((x,y,x+width,y+u(132)),u(14),fill=(4,17,34,245),outline=AQUA)
    x += u(18)
    broadcast = item.get("source") == "Broadcastify"
    matched = broadcast or item.get("source") == "Airframes.io"
    role = "AI CALLSIGN MATCH" if broadcast or item.get("ai") else "CALLSIGN MATCH" if matched else "ATC" if item["controller"] else "AIRCRAFT"
    source = "AUDIO" if item["playing"] else "TEXT"
    heading = f'{source}   /   {role}   /   {item["at"][11:19]} UTC'
    age = item.get("age_minutes")
    if matched and age:
        heading += f"   /   {age} MIN AGO"
    text(x,y+u(21),heading,16,AQUA,bold=True)
    if matched:
        credit = "Broadcastify Calls" if broadcast else "https://airframes.io"
        text(x+width-u(36),y+u(21),credit,16,AQUA,"rm")
        if item.get("channel"):
            draw.rounded_rectangle((x-u(18),y-u(37),x+u(315),y-u(3)),u(10),
                                   fill=(4,17,34,245),outline=AQUA)
            text(x,y-u(20),"HEARD ON   /   "+item["channel"],15,ICE,bold=True)
    else:
        mark = item["logo"].copy()
        mark.thumbnail((u(135),u(25)),Image.Resampling.LANCZOS)
        base.alpha_composite(mark,(x+width-u(36)-mark.width,y+u(21)-mark.height//2))
    font = _font(u(21))
    limit = width-u(36)
    message = item["text"] or "Radio transmission"
    for i in range(2):
        cut = len(message)
        if font.getlength(message) > limit:
            lo, hi = 0, len(message)
            while lo+1 < hi:
                mid = (lo+hi)//2
                if font.getlength(message[:mid]+("..." if i else "")) <= limit:
                    lo = mid
                else:
                    hi = mid
            cut = message.rfind(" ", 0, lo+1)
            cut = lo if cut <= 0 else cut
        line, message = message[:cut], message[cut:].lstrip()
        text(x,y+u(54+i*26),line+("..." if i and message else ""),21)
        if not message:
            break
    credit = ("Audio via Broadcastify" if broadcast else
              "Airframes.io and its community of feeders" if matched else "Data provided by Enhanced Radar.")
    text(x,y+u(111),credit,14,ICE)
    text(x+limit,y+u(111),"Automatic caption may be wrong. For display only.",14,GOLD,"rm")


def hud(scene, size, inside, night, *, shot=None):
    # Cache the texture for the duration of the shot, not each frame.
    w = min(3840, max(960, size[0]))
    h = round(w*size[1]/size[0])
    s = min(w/1440., h/640.)
    def u(v):
        return round(s*v)
    scrim = Image.new("RGBA",(1,h))
    for y in range(h):
        v = max(0., 1.-y/max(1,u(195)), min(1., (u(130)-(h-1-y))/max(1,u(62))))
        scrim.putpixel((0,y),(3,11,24,int(221*v**1.14)))
    # Every column in the scrim is identical. Avoid the expensive full-HD
    # RGBA resample and composite each time a replay receives a new fix.
    veil = scrim.resize((w,h), Image.Resampling.NEAREST)
    if inside:
        from .flight_cockpit import cockpit
        base = cockpit((w,h), night).copy()
        base.alpha_composite(veil)
    else:
        base = veil
    d = ImageDraw.Draw(base)
    def text(x, y, value, px, color=ICE, anchor="lm", bold=False):
        stroke = int(bold and px*s >= 22)
        d.text((x,y),value,font=_font(max(9,u(px))),fill=color,stroke_width=stroke,stroke_fill=color,anchor=anchor)

    left, right = u(44), w-u(44)
    d.rounded_rectangle((left,u(27),left+u(5),u(90)),u(2),fill=AQUA)
    rollout = scene["phase"] == "rollout"
    surface = scene["phase"] in GROUND_TITLES
    replay = bool(scene.get("taxi_replay"))
    history = bool(scene.get("history_replay"))
    radio = scene.get("radio")
    adsb = scene.get("position_source") == "ADSB.lol"
    overview = unpositioned(scene)
    arriving = scene.get("arrival_stage") == "approach"
    title = "TOUCHDOWN REPORTED" if rollout else "APPROACH" if arriving else "FLIGHT VIEW"
    if surface:
        title = GROUND_TITLES[scene["phase"]]
    if replay:
        title += "   /   REPLAY"
    text(left+u(20),u(35),"BUZZ   /   "+title,16,AQUA,bold=True)
    text(left+u(20),u(74),scene['origin'],38,bold=True)
    text(left+u(144),u(74),scene['destination'],38,bold=True)
    d.line((left+u(106),u(74),left+u(131),u(74)),fill=ICE,width=u(2))
    d.line([(left+u(123),u(67)),(left+u(131),u(74)),(left+u(123),u(81))],fill=ICE,width=u(2))
    model = {"B738":"737-800", "B739":"737-900"}.get(scene.get("aircraft_type"))
    aircraft = "   /   "+model if scene.get("weather") and model else ""
    text(left+u(248),u(75),scene["number"]+aircraft,24,ICE)
    note = "SAMPLE FLIGHT" if scene.get("preview") else "ILLUSTRATED ROLLOUT" if rollout else "ILLUSTRATED VIEW"
    if surface:
        note = ("SAMPLE FLIGHT   /   " if scene.get("preview") else "") + (
            "SIMULATED TAXI" if scene["phase"] in TAXI_PHASES else "SIMULATED GATE VIEW")
    text(right,u(35),note,17,GOLD,anchor="rm",bold=True)
    view = {"airport": "AIRPORT VIEW", "spotter": "FROM THE GROUND",
            "landmark": "LANDMARK"}.get(shot, "RIGHT SEAT" if inside else "EXTERIOR")
    if history:
        caption = ("NO GROUND POSITION" if overview and scene.get("observed_at") is None else
                   "GAP   /   LAST SAMPLE" if scene.get("history_gap") else "RECORDED FIX")
        if adsb:
            caption += "   /   ADSB.lol"
    elif replay:
        caption = "SAMPLE TRACK" if scene.get("preview") else "ADSB.lol   /   RECORDED POSITIONS"
    elif scene.get("schedule_only"):
        caption = "SCHEDULE ONLY   /   LIVE UPDATES PAUSED"
    elif overview:
        caption = "NO GROUND POSITION"
    elif scene.get("preview"):
        caption = view+"   /   SIMULATED"
    else:
        age = int(scene["position_age_seconds"])
        freshness = "JUST NOW" if age<15 else (f"{age//15*15}s+" if age < 60 else f"{age//60} MIN AGO")
        caption = ("ADSB.lol" if adsb else "GROUND" if rollout else view)+"   /   FIX "+freshness
    if not replay and not adsb and scene.get("taxi_points") and not scene.get("preview"):
        caption += "   /   ADSB.lol TRACK"
    if "ADSB.lol" in caption:
        caption += "   /   ODbL 1.0"
    if scene.get("day_reel"):
        text(right,u(89),"Airframes.io and its community of feeders  /  https://airframes.io",12,AQUA,"rm")
    text(right,u(65),caption,16,ICE,"rm")
    if (scene.get("brief_label") and not history and not replay and not radio and not scene.get("preview")
            and not scene.get("top_reserved_fraction") and not scene.get("datalink")):
        label = scene["brief_label"]
        width = max(u(252), round(_font(u(15)).getlength(label))+u(26))
        d.rounded_rectangle((left,u(103),left+width,u(154)),u(8),fill=INK)
        text(left+u(12),u(119),label,15,GOLD if "NO GROUND" in label else AQUA)
        text(left+u(12),u(140),"Airframes.io + community feeders",12,ICE)
    if adsb and not replay and not history and (surface or rollout):
        from .atl_radio import listening_hint
        if channel := listening_hint(scene):
            d.rounded_rectangle((right-u(315),u(86),right,u(119)),u(8),fill=INK)
            text(right-u(13),u(103),"POSSIBLE RADIO   /   "+channel,16,AQUA,"rm")
    if not history and not replay and replay_hint(scene):
        d.rounded_rectangle((right-u(169),u(87),right,u(120)),u(8),fill=INK)
        text(right-u(84),u(103),"T   /   "+replay_hint(scene),16,AQUA,"mm")
    if history:
        _history_bar(d, scene, w//2, u(57)+int(h*scene.get("top_reserved_fraction",0)), u, text)
    elif scene.get("paused") or scene.get("hold_seconds"):
        flag = "ROTATION PAUSED" if scene.get("paused") else "DELAY  %d s" % scene["hold_seconds"]
        pos = u(53) + int(h*scene.get("top_reserved_fraction", 0))
        d.rounded_rectangle((w//2-u(122),pos-u(21),w//2+u(122),pos+u(21)),u(9),fill=INK)
        text(w//2,pos,flag,20,GOLD,"mm",True)
    here = scene["longitude"], scene["latitude"]
    near = field_side(scene)
    _, height = field_height(scene)
    height = scene.get("altitude_feet") if height is None else height
    grounded = rollout or surface
    place = None if grounded or arriving else _place(here, scene.get("observed_at"))
    local = grounded or arriving or (distance_miles(here,scene[near+"_lonlat"]) < 19
             and height is not None and height <= 5000)
    from .gate_show import CLOSEUPS, SURPRISES, banner
    greeting = banner(scene, shot)
    if greeting and not radio:
        cx = round(.42*w)
        cy = max(u(132), round(h*scene.get("top_reserved_fraction", 0))+u(55))
        width = round(_font(u(28)).getlength(greeting)/2)+u(30)
        d.rounded_rectangle((cx-width,cy-u(26),cx+width,cy+u(26)),u(21),
                            fill=(6,35,47,232),outline=GOLD,width=max(1,u(2)))
        for sign in (-1,1):
            x = cx+sign*(width-u(15))
            for i, color in enumerate((GOLD, (255,99,101), AQUA)):
                y = cy+u(10*(i-1))
                d.ellipse((x-u(3),y-u(3),x+u(3),y+u(3)),fill=color)
        text(cx,cy,greeting,28,ICE,"mm",True)
    closeup = surface and shot in CLOSEUPS
    detail = None
    if replay:
        detail = surface_map(scene,near,u(548),u(344))
    elif local and not closeup:
        detail = surface_map(scene,near,u(450 if grounded else 358),u(286 if grounded else 218))
    if detail:
        base.alpha_composite(detail,(right-detail.width,h-u(110)-detail.height))
    elif closeup and not radio:
        y = h-u(145)
        color = GOLD if shot in SURPRISES else AQUA
        heading = "RAMP SURPRISE" if shot in SURPRISES else "TURNAROUND"
        width = max(u(228), _font(u(25)).getlength(shot.upper())+u(40))
        d.rounded_rectangle((left,y-u(35),left+width,y+u(35)),u(11),fill=INK,outline=color)
        text(left+u(17),y-u(15),heading,14,color,bold=True)
        text(left+u(17),y+u(11),shot.upper(),25,ICE,bold=True)
    elif local:
        _inset(d,scene,near,right-u(96),h-u(222),u(94),s)
    elif not inside:
        chart = cruise_disk(scene,u(194),sight=place if shot == "landmark" else None)
        base.alpha_composite(chart,(right-u(194),h-u(319)))
    if not closeup and not detail and nearest_field(scene):
        text(right,h-u(105),"© OpenStreetMap contributors",13,ICE,"rm")
    # Geographical caption with a little drawn silhouette and range.
    if radio:
        _callsign_panel(base, d, radio, left, h-u(245), u, text)
    elif replay:
        _replay_panel(d, scene, right, h-u(466), u, text)
    elif surface and not closeup:
        _journey(d, scene, right, h-u(448), u, text)
    elif shot == "airport":
        y = h-u(152)
        d.rounded_rectangle((left,y-u(38),left+u(310),y+u(38)),u(13),fill=INK,outline=AQUA)
        text(left+u(16),y-u(12),scene["destination"]+"   /   AIRPORT AREA",21,ICE,bold=True)
        text(left+u(16),y+u(15),"ILLUSTRATED APPROACH",15,GOLD)
    elif place and shot == "landmark":
        _postcard(base, scene, place, u, text)
    elif place and not inside and local and shot != "spotter":
        # A geographically close place may be behind the plane or beyond
        # the ground observer's horizon. Keep the bearing without a pin.
        _postcard(base, scene, place, u, text, compact=True)
    elif place and not inside and shot != "spotter":
        name = place.name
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
        elif name.endswith(" Bridge"):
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
        text(x+u(38),y+u(14),_range(scene, place),14,AQUA)
    if (isinstance(scene.get("datalink"), dict) and not replay and not radio
            and scene["phase"] in ("airborne", "rollout", "taxi_in", "taxi_out")):
        # Clear the ground journey on the right, the landmark photo on the
        # left, and the timer or alert above. Never cover a map.
        top = max(u(107 if grounded else 96), round(h*scene.get("top_reserved_fraction", 0))+u(10))
        if not grounded and top+u(202) <= h-u(340):
            _radio_inset(d, scene, right-u(358), top, u, text, attributed="ADSB.lol" in caption)
        elif shot not in ("landmark", "airport") and top+u(202) <= h-u(218):
            _radio_inset(d, scene, left, top, u, text, attributed="ADSB.lol" in caption)
    fields = [("ALTITUDE", "altitude_feet", " FT"),("GROUND SPEED","groundspeed_knots"," KT"),
              ("TRACK" if adsb else "HEADING","heading_degrees","°"),("TO "+scene['destination'],"remaining_miles"," MI")]
    metrics = []
    if replay:
        metrics.append(("LAST FIX AT "+scene[near], _airport_clock(scene.get("observed_at"), scene[near])))
        fields = fields[1:3]
    elif rollout:
        metrics.append(("LANDED AT "+scene["destination"], touchdown_clock(scene)))
        fields = [] if overview else fields[1:3]
    elif surface:
        if scene.get("ground_event_kind"):
            metrics.append(ground_event(scene))
        fields = [] if overview else fields[1:3]
    for name, key, unit in fields:
        val = None if scene.get("history_gap") else scene.get(key)
        metrics.append((name, f"{val:,.0f}"+unit if val is not None else "--"))
    if grounded and scene.get("gate_"+near):
        metrics.append(("ARRIVAL GATE" if near=="destination" else "DEPARTURE GATE", scene["gate_"+near]))
    if scene.get("preview") and scene.get("weather"):
        metrics.append(("SAMPLE SKY", scene["weather"].upper()))
    elif scene.get("weather") and scene.get("weather_station"):
        metrics.append((scene['weather_station']+" METAR",scene['weather'].upper()))
    else:
        metrics.append(("AIRCRAFT TYPE", model) if model else ("ILLUSTRATION", "737-900"))
    d.line((left,h-u(92),right,h-u(92)),fill=(160,210,239,117),width=1)
    for i,(name,value) in enumerate(metrics):
        x = left+round((right-left)*(.205*i if len(metrics) == 5 else i/len(metrics)))
        text(x,h-u(67),name,17,AQUA)
        text(x,h-u(33),value,25 if i==4 or grounded and i==0 else 31,ICE,bold=True)
    return base
