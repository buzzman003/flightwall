"""Condense public OSM footprints for a fast, offline, illustrated skyline.

Requires the developer-only shapely package and build-airfield.py intermediates.
No embedded calendar, route, household information or network dependencies.
"""
import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
import re

from shapely.geometry import Polygon

ROOT = Path(__file__).resolve().parents[1] / "assets" / "maps" / "city"


def compact(line):
    if not 4 <= len(line) <= 1500 or line[0] != line[-1]:
        return None
    p = Polygon(line)
    if not p.is_valid or p.area < 75 or p.area > 160000:
        return None
    # Retain outlines and corners on approach. Keep triangulation cheap.
    footprint = p.simplify(2.5, preserve_topology=True)
    if len(footprint.exterior.coords) > 17:
        footprint = p.simplify(5., preserve_topology=True)
    if len(footprint.exterior.coords) > 17:
        return None
    points = [(round(x), round(z)) for x, z in footprint.exterior.coords[:-1]]
    if len(set(points)) != len(points) or any(max(map(abs, p)) > 20000 for p in points):
        return None
    return points + points[:1]


def skyline(folder, code):
    data = json.loads((folder / (code + ".vectors")).read_bytes())
    source = folder / (code + ".city.json")
    towers = json.loads(source.read_bytes()) if source.exists() else []
    ranks, covered = [], set()
    # Match a ring regardless of its winding order or starting corner.
    def add(height, line):
        if len(line) < 4 or len(line) > 1500 or line[0] != line[-1]:
            return
        x, z = zip(*line)
        width, depth = max(x)-min(x), max(z)-min(z)
        if min(width, depth) < 6 or max(width, depth) > 500:
            return
        key = (min(x), min(z), max(x), max(z))
        if key in covered:
            return
        covered.add(key)
        distance = math.hypot(x[0], z[0])
        if not height:
            # No height tag. Give nearby, mapped roofs just a shallow extrusion.
            if distance > data["radius"] or width*depth < 290:
                return
            height = 5 if width*depth < 1800 else 8
        if not 3 <= height <= 650:
            return
        score = (height ** 1.65) * min(80., math.sqrt(width * depth)) / (3000. + distance)
        ranks.append((score, round(height), line))

    for h, points in towers:
        add(h, points)
    for _, line in data["ways"].get("roof", ()):
        add(None, line)
    # Keep the tallest buildings plus some near-field context on each side.
    rows, cells = [], defaultdict(int)
    for limit, far in ((540, True), (920, False)):
        for score, h, line in sorted(ranks, key=lambda item: -item[0]):
            if len(rows) >= limit:
                break
            if (h > 8) != far:
                continue
            x, z = line[0]
            cell = (x//350, z//350)
            if cells[cell] >= (26 if far else 6):
                continue
            poly = compact(line)
            if poly:
                rows.append([h, poly])
                cells[cell] += 1
    if not rows:
        raise ValueError("No mapped buildings for " + code)
    output = {"origin": data["origin"], "buildings": rows,
              "attribution": "© OpenStreetMap contributors, ODbL 1.0"}
    ROOT.mkdir(exist_ok=True)
    dest = ROOT / (code + ".json")
    dest.write_text(json.dumps(output, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")
    print(code, len(rows), "buildings,", len(towers), "source heights,", dest.stat().st_size, "bytes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("fields", nargs="+")
    args = parser.parse_args()
    for airport in args.fields:
        if not re.fullmatch("[A-Z]{3}", airport):
            parser.error("Expected uppercase IATA airport codes")
        skyline(args.folder, airport)
