"""Build the offline horizon texture. See assets/maps/horizon/CREDITS.txt.

This developer tool downloads only fixed public DEM tiles when --download
is given. It does not read schedules, aircraft positions or user settings.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import math
from pathlib import Path
import subprocess
import sys

from PIL import Image

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flightwall.flight_horizon import ATLAS, BEARINGS, FIELDS, HEIGHTS, ROWS
from flightwall.flight_surface import _elevations
from flightwall.operating_map import _airports

EARTH = 6_371_000.
ZOOM = 9
SIZE = 256 * (1 << ZOOM)
LIMITS = (14_000, 34_000, 64_000, 100_000)
URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium"


def mercator(lon, lat):
    """Longitude, latitude in radians to global fractional pixel indices."""
    return ((.5 + lon/math.tau)*SIZE - .5,
            (.5 - math.asinh(math.tan(lat))/math.tau)*SIZE - .5)


def tiles(lon, lat):
    radius = LIMITS[-1]/EARTH
    dlon = math.asin(math.sin(radius) / math.cos(lat))
    left, top = mercator(lon-dlon, lat+radius)
    right, bottom = mercator(lon+dlon, lat-radius)
    return [(x, y) for x in range(int(left)//256, (int(right)+1)//256+1)
            for y in range(int(top)//256, (int(bottom)+1)//256+1)]


def tile(cache, key, download):
    x, y = key
    dest = cache / f"{ZOOM}-{x}-{y}.png"
    missing = not dest.is_file()
    if missing and download:
        raw = subprocess.check_output([
            "curl", "--fail", "--silent", "--show-error", "--retry", "2",
            "--max-time", "30", "--max-filesize", "600000",
            f"{URL}/{ZOOM}/{x}/{y}.png",
        ])
    else:
        raw = dest.read_bytes()
    with Image.open(BytesIO(raw)) as source:
        if source.format != "PNG" or source.size != (256, 256) or source.mode not in ("RGB", "RGBA"):
            raise ValueError(f"Invalid Terrarium tile {key}")
        pixels = source.convert("RGB").getdata()
        z = [(r * 256 + g + b / 256) - 32768 for r, g, b in pixels]
    if missing:
        dest.write_bytes(raw)
    return key, z


def elevation(terrain, lon, lat):
    x, y = mercator(lon, lat)
    i, j = int(x), int(y)
    dx, dy = x-i, y-j

    def sample(u, v):
        return terrain[u//256, v//256][(v%256)*256 + u%256]

    top = sample(i, j)*(1-dx) + sample(i+1, j)*dx
    bottom = sample(i, j+1)*(1-dx) + sample(i+1, j+1)*dx
    return top*(1-dy) + bottom*dy


def profile(terrain, lon, lat, field_m, direction):
    """Trace one geodesic from the field with curvature, no refraction."""
    east, north = math.sin(direction), math.cos(direction)
    sl, cl = math.sin(lat), math.cos(lat)
    start = 3000
    for end in LIMITS:
        slopes = [0.] * HEIGHTS
        for distance in range(start, end, 200):
            arc = distance/EARTH
            s, c = math.sin(arc), math.cos(arc)
            y = math.asin(sl*c + cl*s*north)
            x = lon + math.atan2(east*s*cl, c-sl*math.sin(y))
            r = EARTH + elevation(terrain, x, y)
            rise = r*c - (EARTH+field_m)
            if rise <= 0:
                continue
            run = r*s
            for i in range(HEIGHTS):
                if rise <= i*100:
                    break
                slopes[i] = max(slopes[i], (rise-i*100) / run)
        # 0.0006 slope per level. Zero is transparent for ocean/flat land.
        yield [min(255, round(v/.0006)) for v in slopes]
        start = end


def build(cache, download):
    cache.mkdir(parents=True, exist_ok=True)
    atlas = Image.new("RGBA", (BEARINGS, ROWS))
    for row, code in enumerate(FIELDS):
        lon, lat = map(math.radians, _airports()[code])
        field_m = _elevations()[code] * .3048
        with ThreadPoolExecutor(max_workers=4) as pool:
            terrain = dict(pool.map(lambda key: tile(cache, key, download), tiles(lon, lat)))
        for x in range(BEARINGS):
            bearing = (x+.5)*math.tau/BEARINGS
            bands = profile(terrain, lon, lat, field_m, bearing)
            for i, values in enumerate(zip(*bands)):
                atlas.putpixel((x, row*HEIGHTS+i), values)
        print(f"{code} sampled from {len(terrain)} public tiles", flush=True)
    return atlas


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path("artifacts/horizon-tiles"))
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    result = build(args.cache, args.download)
    ATLAS.parent.mkdir(parents=True, exist_ok=True)
    result.save(ATLAS)
