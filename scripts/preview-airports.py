"""Render illustrative airport-pair sheets using only bundled public map data.

Run from the project root with the build environment's Python interpreter.
Provide one or more ORG-DST pairs of IATA airport codes. Outputs are private
by default in the ignored artifacts/route-previews folder. No roster, API
key, network request, or live flight position is used.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from flightwall.flight_cockpit import _night_chart, _relief_patch
from flightwall.flight_hud import PLACES, _place
from flightwall.flight_scene import FlightSceneRenderer
from flightwall.flight_surface import airfield, _elevations, _sample_path
from flightwall.operating_map import ASSETS, _airports, _along, _world, _wrap, distance_miles
from flightwall.render import great_circle

UHD = 3840, 2160
PANE = 1848, 884
NAVY = (4, 15, 27)
ICE = (237, 248, 255)
TEAL = (98, 238, 218)
GOLD = (255, 197, 103)
MUTED = (145, 177, 200)


def pair(value):
    value = value.strip().upper()
    if not re.fullmatch("[A-Z]{3}-[A-Z]{3}", value):
        raise argparse.ArgumentTypeError("Use two three-letter IATA codes separated by a hyphen.")
    a, b = value.split("-")
    points = _airports()
    if a not in points or b not in points:
        raise argparse.ArgumentTypeError("Airport is missing from the bundled public map.")
    if distance_miles(points[a], points[b]) < 1.:
        raise argparse.ArgumentTypeError("Choose distinct airports at least one mile apart.")
    return a, b


def bearing(a, b):
    lat, dest = math.radians(a[1]), math.radians(b[1])
    lon = math.radians(_wrap(b[0]-a[0]))
    return math.degrees(math.atan2(math.sin(lon)*math.cos(dest),
                                  math.cos(lat)*math.sin(dest) -
                                  math.sin(lat)*math.cos(dest)*math.cos(lon))) % 360


def landmarks_on_arc(a, b):
    """Nearby reference sights in along-track order, for offline previews only.

    Use the same ranges as the live postcard. Do not predict a clearance,
    visibility, equipment, an actual overflight or the flight's weather.
    """
    steps = max(48, min(480, math.ceil(distance_miles(a, b) / 7.)))
    nearest = {}
    for i in range(1, steps):
        fraction = i / steps
        point = _along(a, b, fraction)
        for name, _, x, y, radius in PLACES:
            if abs(y-point[1]) > radius/68:
                continue
            miles = distance_miles(point, (x, y))
            if miles <= radius and (name not in nearest or nearest[name][0] > miles):
                nearest[name] = (miles, fraction)
    return sorted((f, name, miles) for name, (miles, f) in nearest.items())


def postcard_fraction(a, b):
    """Find a reproducible mid-flight view with a useful off-wing angle."""
    candidates = []
    for i in range(10, 91):
        f = i / 100
        place = _place(_along(a, b, f))
        if place and 5 <= place.miles <= 65:
            candidates.append((abs(.5-f)*60 + abs(26-place.miles), f))
    return min(candidates)[1] if candidates else None


def scenes(origin, destination, postcards=False):
    """Distinct synthetic samples along a direct arc, with ample daylight."""
    a, b = _airports()[origin], _airports()[destination]
    length = distance_miles(a, b)
    march = datetime(2026, 3, 20, tzinfo=timezone.utc)
    for label, fraction, local_hour, feet, speed, second in (
        ("Departure", min(.17, 2.4/length), 9.2, _elevations().get(origin, 0) + 1100, 160, 4.2),
        ("Cruise", .5, 17.32, min(35000, max(3000, round(length/6)*1000)), 443, 1.32),
        ("Approach", max(.78, 1-4.2/length), 14.6, _elevations().get(destination, 0) + 1450, 149, 2.0),
        ("Right seat", .58, 11.2, min(35000, max(3000, round(length/6)*1000)), 443, 10.3),
    ):
        if postcards and label == "Cruise":
            focus = postcard_fraction(a, b)
            if focus is not None:
                fraction, second, local_hour = focus, 5.8, 12.8
        lon, lat = _along(a, b, fraction)
        moment = (march + timedelta(hours=local_hour-lon/15)).isoformat()
        yield label, second, {
            "preview": True, "phase": "airborne", "number": label,
            "origin": origin, "destination": destination,
            "origin_lonlat": a, "destination_lonlat": b,
            "longitude": lon, "latitude": lat, "heading_degrees": bearing((lon, lat), b),
            "altitude_feet": feet, "groundspeed_knots": speed,
            "remaining_miles": distance_miles((lon, lat), b),
            "now": moment, "observed_at": moment, "position_age_seconds": 0.,
            "weather": None, "weather_station": None,
        }
    taxi = example_taxi(origin, destination)
    if taxi:
        yield "Taxi", 2.2, taxi


def example_taxi(origin, destination):
    """Use mapped pavement and a nearby example stand for offline art only."""
    site = airfield(origin)
    if not site:
        return None
    taxi = site["ways"]["taxiway"]
    labels = [ref for ref, _, _ in site["gates"]]
    # A deterministic selection keeps a monthly contact sheet reproducible.
    gates = sorted(site["gates"], key=lambda g: (g[0] != "B18", not re.fullmatch(r"[A-Z]\d+",g[0]),
                                                 len(g[0]), g[0]))
    for ref, gx, gy in gates:
        if labels.count(ref) != 1:
            continue
        candidates = sorted((abs(math.hypot(x-gx,y-gy)-170), x, y)
                            for _, line in taxi for x,y in line
                            if 110 <= math.hypot(x-gx,y-gy) <= 240)
        if not candidates:
            continue
        _, x, y = candidates[0]
        if not _sample_path(taxi, (x,y)):
            continue
        lon, lat = site["origin"]
        point = lon+x/(111195*math.cos(math.radians(lat))), lat-y/111195
        moment = (datetime(2026,3,20,tzinfo=timezone.utc)+timedelta(hours=8.5-lon/15)).isoformat()
        return dict(preview=True, phase="taxi_out", number="Taxi", origin=origin,
                    destination=destination, origin_lonlat=_airports()[origin],
                    destination_lonlat=_airports()[destination], longitude=point[0],
                    latitude=point[1], heading_degrees=math.degrees(math.atan2(gx-x, y-gy))%360,
                    altitude_feet=None, groundspeed_knots=10, gate_origin=ref,
                    remaining_miles=distance_miles(point, _airports()[destination]),
                    now=moment, observed_at=moment, position_age_seconds=0.,
                    weather=None, weather_station=None)
    return None


@lru_cache(maxsize=32)
def _font(size):
    return ImageFont.load_default(size=size)


def label(draw, x, y, value, size, color=ICE, anchor="lm", bold=False):
    draw.text((x, y), value, anchor=anchor, font=_font(size), fill=color,
              stroke_width=max(1, size//36) if bold else 0, stroke_fill=color)


def chart(origin, destination):
    """North-up relief and great-circle line. Unwrap around the route centre."""
    w, h = PANE
    a, b = _airports()[origin], _airports()[destination]
    route = great_circle(a, b, points=161)
    mid = route[len(route)//2][0]
    offsets = [_wrap(x-mid) for x, _ in route]
    ys = [y for _, y in route]
    lon = _wrap(mid+(min(offsets)+max(offsets))/2)
    lat = (min(ys)+max(ys))/2
    cosine = max(.1, math.cos(math.radians(lat)))
    radius = max(.14, (max(ys)-min(ys))*.831,
                 (max(offsets)-min(offsets))*.705*cosine*h/w)
    dx = min(180., radius*w/(h*cosine))
    dy = radius
    image = _night_chart(_relief_patch(lon, lat, dx, dy, w).resize(PANE, Image.Resampling.LANCZOS))
    d = ImageDraw.Draw(image, "RGBA")

    def xy(p):
        return (1+_wrap(p[0]-lon)/dx)*w*.5, (1+(lat-p[1])/dy)*h*.5

    for line in (_world() or {}).get("states", ()):
        points = list(map(xy, line))
        for start, end in zip(points, points[1:]):
            if abs(end[0]-start[0]) < 90*w/dx:
                d.line([start, end], fill=(205, 238, 241, 104), width=2)
    for x in range(w//2 % 132, w, 132):
        for y in range(h//2 % 132, h, 132):
            d.line((x-6, y, x+6, y), fill=(*ICE, 46), width=2)
            d.line((x, y-6, x, y+6), fill=(*ICE, 46), width=2)
    path = list(map(xy, route))
    for width, color in ((24, (*NAVY, 100)), (14, NAVY), (7, TEAL)):
        d.line(path, fill=color, width=width, joint="curve")

    # Directional aircraft glyph, oriented along the projected arc.
    idx = len(path)//2
    x, y = path[idx]
    angle = math.atan2(y-path[idx-1][1], x-path[idx-1][0])
    for scale, color in ((1.24, NAVY), (1., ICE)):
        d.polygon([(x+scale*(i*math.cos(angle)-j*math.sin(angle)),
                    y+scale*(j*math.cos(angle)+i*math.sin(angle)))
                   for i, j in ((44, 0), (35, 6), (12, 7), (-13, 43), (-20, 43), (-7, 6),
                                (-31, 4), (-40, 15), (-44, 15), (-41, 0), (-44, -15),
                                (-40, -15), (-31, -4), (-7, -6), (-20, -43), (-13, -43),
                                (12, -7), (35, -6))], fill=color)
    for (x, y), code, color in ((path[0], origin, TEAL), (path[-1], destination, GOLD)):
        for r, fill in ((36, (*color, 72)), (22, NAVY), (16, color), (8, NAVY)):
            d.ellipse((x-r, y-r, x+r, y+r), fill=fill)
        towards = 1 if x >= w/2 else -1
        tx = x+118*towards
        if not 85 <= tx <= w-85:
            tx = x-118*towards
        d.rounded_rectangle((tx-76, y-40, tx+76, y+40), radius=13, fill=NAVY, outline=color, width=2)
        label(d, tx, y, code, 44, color, "mm", True)
    d.rounded_rectangle((35, 31, 358, 100), 12, fill=(*NAVY, 232))
    label(d, 58, 66, "GREAT CIRCLE", 32, TEAL, bold=True)
    d.line((w-78, 110, w-78, 53), fill=ICE, width=4)
    d.polygon(((w-78, 32), (w-62, 68), (w-78, 60), (w-94, 68)), fill=ICE)
    label(d, w-78, 137, "N", 26, ICE, "mm", True)
    return image


def frame(gl, renderer, state, elapsed, size):
    width, height = size
    gl.glPixelStorei(gl.GL_PACK_ALIGNMENT, 1)
    gl.glClear(gl.GL_COLOR_BUFFER_BIT)
    renderer.draw(gl, state, (0, 0, width, height), elapsed, 1.)
    rgb = gl.glReadPixels(0, 0, width, height, gl.GL_RGB, gl.GL_UNSIGNED_BYTE)
    return Image.frombytes("RGB", size, rgb).transpose(Image.Transpose.FLIP_TOP_BOTTOM)


def save(image, destination):
    # Atomic refresh leaves a previous preview intact if the disk fills.
    with NamedTemporaryFile(dir=destination.parent, delete=False, suffix=".tmp") as f:
        path = Path(f.name)
    try:
        image.save(path, "JPEG", quality=95, subsampling=0)
        path.replace(destination)
    finally:
        path.unlink(missing_ok=True)


def sheet(origin, destination, cities, draw_scene, folder, frames, postcards=False):
    a, b = _airports()[origin], _airports()[destination]
    distance = distance_miles(a, b)
    board = Image.new("RGB", UHD, NAVY)
    d = ImageDraw.Draw(board)
    d.rounded_rectangle((54, 47, 65, 174), 5, fill=TEAL)
    label(d, 98, 63, "FLIGHT WALL     /     BUZZ IN 3D", 36, TEAL, bold=True)
    label(d, 96, 145, origin, 80, ICE, bold=True)
    d.line((314, 145, 408, 145), fill=TEAL, width=6)
    d.line([(382, 124), (410, 145), (382, 166)], fill=TEAL, width=6)
    label(d, 452, 145, destination, 80, ICE, bold=True)
    names = "   /   ".join(cities[code].get("city") or code for code in (origin, destination))
    label(d, 730, 144, names[:60], 51, MUTED)
    label(d, 3786, 69, "ILLUSTRATED PREVIEW", 42, GOLD, "rm", True)
    label(d, 3786, 145, f"{distance/1.150779:,.0f} NM    /    {distance:,.0f} MI", 53, ICE, "rm", True)
    slots = ((54, 232), (1938, 232), (54, 1152), (1938, 1152))

    def pane(index, image):
        x, y = slots[index]
        d.rectangle((x-2, y-2, x+PANE[0]+1, y+PANE[1]+1), outline=(42, 75, 96), width=2)
        board.paste(image, (x, y))

    pane(0, chart(origin, destination))
    for index, (name, elapsed, state) in enumerate(scenes(origin, destination, postcards), 1):
        if index > 3 and not frames:
            break
        image = draw_scene(state, elapsed, UHD if frames else PANE)
        if frames:
            save(image, folder / f"{origin}-{destination}-{name.lower().replace(' ', '-')}.jpg")
        if index <= 3:
            if frames:
                # Reframe in GL instead of distorting the 16:9 standalone view.
                image = draw_scene(state, elapsed, PANE)
            pane(index, image)
    label(d, 54, 2097, "737-900ER   /   SAMPLE SCENES   /   NOT FOR NAVIGATION", 34, GOLD, bold=True)
    label(d, 3786, 2097, "Natural Earth    /    USGS    /    OurAirports    /    © OpenStreetMap contributors", 31, MUTED, "rm")
    save(board, folder / f"{origin}-{destination}.jpg")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("routes", nargs="+", type=pair, metavar="ORG-DST")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "route-previews")
    parser.add_argument("--frames", action="store_true", help="Also export each shot and right-seat view at 4K.")
    parser.add_argument("--postcards", action="store_true",
                        help="Look for nearby sights and frame one in the cruise preview where available.")
    args = parser.parse_args(argv)
    folder = args.output.expanduser()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    cities = json.loads((ASSETS / "airports.json").read_text(encoding="utf-8"))
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    if os.name != "nt" and not os.environ.get("DISPLAY"):
        os.environ.setdefault("SDL_VIDEODRIVER", "offscreen")
    import pygame
    from OpenGL import GL

    pygame.display.init()
    try:
        pygame.display.gl_set_attribute(pygame.GL_DEPTH_SIZE, 24)
        pygame.display.set_mode(UHD if args.frames else PANE, pygame.HIDDEN | pygame.OPENGL | pygame.DOUBLEBUF)
        renderer = FlightSceneRenderer()

        def draw_scene(state, elapsed, size):
            return frame(GL, renderer, state, elapsed, size)

        routes = list(dict.fromkeys(args.routes))
        for origin, destination in routes:
            sheet(origin, destination, cities, draw_scene, folder, args.frames, args.postcards)
        print(f"Rendered {len(routes)} private 4K route previews.")
    finally:
        pygame.display.quit()


if __name__ == "__main__":
    main()
