"""North-up, reported surface tracks for the family display.

The chart is deliberately independent of the 3-D illustration. Points are
never snapped onto pavement and a gap never gets a guessed connection.
"""
from datetime import datetime
import math
from typing import NamedTuple


class Fix(NamedTuple):
    xy: tuple[float, float]  # metres east, south from chart origin
    stamp: float
    knots: float | None


def project(lon, lat, centre):
    x, y = centre
    return ((lon-x+180) % 360-180)*111195*math.cos(math.radians(y)), (y-lat)*111195


def segments(points, centre):
    """Return only consecutive, valid ground observations in the airport area."""
    paths = []
    last = None
    for p in points:
        try:
            dt = datetime.fromisoformat(p["observed_at"].replace("Z", "+00:00"))
            lon, lat = p["longitude"], p["latitude"]
            if (p.get("ground") is not True or dt.utcoffset() is None
                    or not -180 <= lon <= 180 or not -90 <= lat <= 90):
                last = None
                continue
            fix = Fix(project(lon, lat, centre), dt.timestamp(), p.get("groundspeed"))
            if math.hypot(*fix.xy) > 14000:
                last = None
                continue
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError):
            last = None
            continue
        # The collector marks all gaps before thinning long tracks. Only
        # apply our own time cutoff if the sample lacks that information.
        if (last is None or fix.stamp <= last.stamp
                or p.get("break_before", fix.stamp-last.stamp > 20)
                or math.dist(fix.xy, last.xy) > 30 + 110*(fix.stamp-last.stamp)):
            paths.append([])
        paths[-1].append(fix)
        last = fix
    return paths


def likely_strip(paths, strips):
    """Highlight a single *possible* runway, never a clearance or direction.

    Require three consecutive, brisk fixes very close to the centreline
    covering significant distance along it. Reject ambiguous geometry.
    """
    hits = []
    for ref, line in strips:
        if len(line) < 2:
            continue
        a, b = line[0], line[-1]
        length = math.dist(a, b)
        if length < 500:
            continue
        dx, dy = (b[0]-a[0])/length, (b[1]-a[1])/length
        for path in paths:
            offsets = []
            for fix in path:
                x, y = fix.xy[0]-a[0], fix.xy[1]-a[1]
                along = x*dx + y*dy
                if (not isinstance(fix.knots, (int, float)) or not 42 <= fix.knots <= 200
                        or abs(x*dy - y*dx) > 20 or not 0 <= along <= length):
                    offsets.clear()
                    continue
                offsets.append(along)
                if (len(offsets) >= 3 and abs(offsets[-1]-offsets[-3]) >= 220
                        and (offsets[-1]-offsets[-2])*(offsets[-2]-offsets[-3]) > 0):
                    hits.append((ref, line))
                    break
            else:
                continue
            break
    return hits[0] if len(hits) == 1 else None


def draw_track(draw, paths, at, u):
    """An outlined aqua stroke, white observation pips and open gap ends."""
    stroke, ink, gold = (66, 255, 219), (1, 22, 34), (255, 190, 94)
    def circle(xy, r, fill, rim):
        x, y = xy
        r *= u
        draw.ellipse((x-r, y-r, x+r, y+r), fill=fill, outline=rim, width=max(1, round(1.5*u)))
    for i, path in enumerate(paths):
        coords = [at(f.xy) for f in path]
        if len(coords) > 1:
            for color, width in ((ink, 8), (stroke, 4.2)):
                draw.line(coords, fill=color, width=max(2, round(width*u)), joint="curve")
        # Avoid turning slow or stationary observations into a white line.
        previous = coords[0]
        for pt in coords[1:-1]:
            if math.dist(previous, pt) >= 16*u:
                circle(pt, 2.7, (236, 255, 255), ink)
                previous = pt
        circle(coords[0], 5, ink, gold if i else stroke)
        if i < len(paths)-1:
            circle(coords[-1], 5, ink, gold)


def replay_clock(scene):
    def mins(seconds):
        m, s = divmod(max(0, int(seconds or 0)), 60)
        return f"{m}:{s:02}"
    return mins(scene.get("replay_seconds")) + "  /  " + mins(scene.get("replay_duration"))


def replay_hint(scene):
    if scene.get("taxi_replay"):
        phases = scene.get("taxi_replays") or ()
        return "NEXT TAXI" if scene.get("phase") in phases[:-1] else "EXIT REPLAY"
    return "TAXI REPLAY" if scene.get("taxi_replays") else ""
