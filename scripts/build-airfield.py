"""Offline art builder. Usage and source credits are in assets/maps/README.txt.

Inputs are a local Geofabrik pbf extract and Mapzen Terrarium z12 tiles.
Derived OSM geometry is published under ODbL. No route or calendar inputs.
"""
from collections import defaultdict
import argparse
from itertools import groupby
import json
import math
from pathlib import Path
import re

import numpy as np
import osmium
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent / "assets" / "maps"
SIZE = 4096
FIELD = {"taxilane", "runway", "taxiway", "parking_position", "terminal", "apron", "hangar"}
PLACES = {"ATL": 6200, "GRR": 5800, "CHS": 7200, "NAS": 6300}


def code_label(value):
    return value if re.fullmatch(r"[0-9A-Z][0-9A-Z /.-]{0,14}", value) else ""


def roof_ring(line):
    """Remove adjacent duplicates from rounded roof outlines, including the closing point."""
    from shapely.geometry import Polygon
    points = [p for p, _ in groupby(line)]
    if len(points) >= 4 and points[0] == points[-1]:
        polygon = Polygon(points)
        # A sub-metre notch can collapse onto its other edge when rounded.
        # Repair only when the footprint remains one ring with the same area.
        if not polygon.is_valid:
            clean = polygon.buffer(0)
            if clean.geom_type == "Polygon" and not clean.is_empty:
                fixed = [list(map(round, p)) for p in clean.exterior.coords]
                ring = Polygon(fixed)
                if ring.is_valid and abs(ring.area - polygon.area) < 1:
                    return fixed
    return points


def field_ways(ways, name):
    result = {key: lines for key, lines in ways.items() if key in FIELD}
    if name == "LAX":
        # The edge of the 13 km illustration also includes Hawthorne airport.
        # Keep its pavement on the illustration but off the LAX taxi diagram.
        result = {key: [[ref, line] for ref, line in lines
                        if any(max(abs(x), abs(y)) < 4000 for x, y in line)]
                  for key, lines in result.items()}
    for kind in ("terminal", "hangar"):
        if kind in result:
            result[kind] = [[ref, roof_ring(line)] for ref, line in result[kind]]
    return result


def gate_markers(path, rows):
    """Prefer the terminal gate node over a same-named ramp stand or lead-in line.

    A number may correspond to multiple terminal nodes. Keep all such nodes
    so the chart can omit an ambiguous marker instead of picking one at random.
    """
    lon, lat = rows["origin"]
    sx = 111195*math.cos(math.radians(lat))
    gates = defaultdict(set)
    stream = osmium.FileProcessor(path, osmium.osm.NODE)
    stream.with_filter(osmium.filter.TagFilter(("aeroway", "gate")))
    for node in stream:
        ref = code_label(node.tags.get("ref", ""))
        x = round((node.location.lon-lon)*sx)
        y = round((lat-node.location.lat)*111195)
        if ref and max(abs(x), abs(y)) < rows["radius"]:
            gates[ref].add((x, y))
    stands = defaultdict(set)
    for ref, x, y in rows["gates"]:
        if ref not in gates:
            stands[ref].add((x, y))
    return [[label, x, y] for label, points in sorted((stands | gates).items())
            for x, y in sorted(points)]


def roof_height(tags):
    """Approximate metres above ground for the skyline, never an airport elevation."""
    value = tags.get("height", "").strip().lower()
    units = re.fullmatch(r"([0-9]{1,3}(?:\.[0-9]+)?) *(m|ft|feet|')?", value)
    if units:
        height = float(units[1]) * (.3048 if units[2] in ("ft", "feet", "'") else 1)
    else:
        levels = tags.get("building:levels", "")
        if not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]+)?", levels):
            return None
        height = float(levels) * 3
    return round(height, 1) if 8 <= height <= 800 else None


def extract(path, lon, lat, extent, city=None):
    def xy(x, y):
        return [round((x-lon)*sx), round((lat-y)*111195)]
    sx = 111195*math.cos(math.radians(lat))
    kinds = defaultdict(list)
    gates = []
    # State extracts can contain tens of millions of nodes. Keep the large
    # coordinate index in a temporary disk-backed file on the build machine.
    index = "sparse_file_array" if Path(path).stat().st_size > 384 * 1024**2 else "sparse_mem_array"
    stream = osmium.FileProcessor(path).with_locations(index)
    stream.with_filter(osmium.filter.KeyFilter("aeroway", "building", "natural", "waterway", "highway", "landuse"))
    for item in stream:
        if item.is_relation():
            continue
        if item.is_node():
            if item.tags.get("aeroway") not in {"gate", "parking_position"}:
                continue
            p = xy(item.location.lon, item.location.lat)
            label = code_label(item.tags.get("ref",""))
            if max(map(abs,p)) < extent and label:
                gates.append([label, *p])
            continue
        if not item.is_way() or len(item.nodes) < 2:
            continue
        first = item.nodes[0].location
        if not first.valid():
            continue
        x0, y0 = xy(first.lon, first.lat)
        if max(abs(x0), abs(y0)) > 24000:
            continue
        tags = item.tags
        name = tags.get("aeroway")
        if name in FIELD:
            if name == "taxilane":
                name = "taxiway"
        elif tags.get("natural") == "coastline":
            name = "shore"
        elif tags.get("natural") in {"water","wetland","bay"} or tags.get("waterway") == "riverbank":
            name = "water"
        elif tags.get("natural") in {"wood","scrub"} or tags.get("landuse") == "forest":
            name = "trees"
        elif tags.get("highway") in {"motorway","trunk","primary","secondary","tertiary","residential","motorway_link"}:
            name = "road"
        elif tags.get("building"):
            name = "roof"
        elif tags.get("landuse") in {"industrial","residential","commercial","retail"}:
            name = "urban"
        elif tags.get("waterway") in {"river","canal","stream"}:
            name = "river"
        else:
            continue
        height = None
        if (city is not None and name == "roof" and tags.get("building") not in {"no", "hangar", "terminal"}
                and x0*x0+y0*y0 <= 20000**2):
            height = roof_height(tags)
        if name == "roof" and not height and max(abs(x0), abs(y0)) > extent+1500:
            continue
        p = [xy(n.location.lon,n.location.lat) for n in item.nodes if n.location.valid()]
        if height and len(p) >= 4 and p[0] == p[-1] and len(p) == len(item.nodes):
            city.append([height, p])
        if len(p) < 2:
            continue
        x,y=zip(*p)
        if min(x)>extent or max(x)<-extent or min(y)>extent or max(y)<-extent:
            continue
        if name in {"runway","taxiway"} and tags.get("area") == "yes":
            name = "apron"
        ref = code_label(tags.get("ref","")) if name in FIELD else ""
        kinds[name].append([ref, p])
        if name == "parking_position" and ref:
            gates.append([ref,*p[-1]])
    if not kinds["taxiway"] or not kinds["runway"]:
        raise ValueError("No airport geometry")
    return {"origin":[lon, lat], "radius":extent, "gates":gates, "ways":dict(kinds)}


def terrain(directory, lon, lat, radius):
    # True public DEM hillshade at native ~30 m, with east/south camera frame.
    n=4096
    xx=np.linspace(lon-radius/(111195*math.cos(math.radians(lat))),
                   lon+radius/(111195*math.cos(math.radians(lat))),SIZE)
    yy=np.linspace(lat+radius/111195,lat-radius/111195,SIZE)
    xx=(xx+180)/360*n
    yy=(1-np.arcsinh(np.tan(np.radians(yy)))/math.pi)*n/2
    x0,y0=int(xx[0]),int(yy[0])
    z=np.zeros(((int(yy[-1])-y0+1)*256,(int(xx[-1])-x0+1)*256),dtype=np.float32)
    for x in range(x0,int(xx[-1])+1):
        for y in range(y0,int(yy[-1])+1):
            with Image.open(directory/f"e-{x}-{y}.png") as im:
                v=np.asarray(im.convert("RGB"),np.float32)
            z[256*(y-y0):256*(y-y0+1),256*(x-x0):256*(x-x0+1)] = v[:,:,0]*256+v[:,:,1]+v[:,:,2]/256-32768
    dy,dx=np.gradient(z)
    light=np.clip(128+(dx+dy)*3.5,78,184)
    def crop(channel):
        return Image.fromarray(channel.astype("uint8")).transform((SIZE,SIZE), Image.Transform.EXTENT,
            ((xx[0]-x0)*256,(yy[0]-y0)*256,(xx[-1]-x0)*256,(yy[-1]-y0)*256),Image.Resampling.BILINEAR)
    return crop(light),crop(np.where(z<=0,255,0))


def paint(rows, source, name):
    from PIL import ImageChops, ImageStat
    radius=rows["radius"]
    light,ocean=terrain(source,*rows["origin"],radius)
    unit=SIZE/(2*radius)
    def project(point):
        return tuple(round(q*unit+SIZE/2) for q in point)
    raster=Image.new("RGB",(SIZE,SIZE),(83,109,71))
    shore = rows["ways"].get("shore", [])
    if shore:
        # Fill the sea from coastline geometry. Zero elevations on their
        # own produce false islands on tidal flats and in shallow water.
        from shapely.geometry import box, LineString, Point
        from shapely.ops import unary_union, polygonize
        bounds = box(-radius,-radius,radius,radius)
        cut = unary_union([bounds.boundary, *(LineString(p).intersection(bounds) for _,p in shore)])
        bodies = Image.new("L",(SIZE,SIZE))
        pen = ImageDraw.Draw(bodies)
        # A single DEM sample can hit a data gap offshore. Evaluate the
        # coverage of large closed bodies using the coast polygon itself.
        water = ocean.resize((128,128), Image.Resampling.BOX)
        def small(ring):
            return [(round(x*64/radius+64),round(y*64/radius+64)) for x,y in ring.coords]
        for poly in polygonize(cut):
            if poly.contains(Point(0,0)):
                continue
            point = project(poly.representative_point().coords[0])
            wet = min(point)>=0 and max(point)<SIZE and ocean.getpixel(point)>128
            if not wet and poly.area > 1_000_000:
                mask = Image.new("L", water.size)
                mask_draw = ImageDraw.Draw(mask)
                mask_draw.polygon(small(poly.exterior), fill=255)
                for hole in poly.interiors:
                    mask_draw.polygon(small(hole), fill=0)
                if mask.getbbox():
                    wet = ImageStat.Stat(water, mask).mean[0] > 96
            if wet:
                pen.polygon([project(p) for p in poly.exterior.coords], fill=255)
                for hole in poly.interiors:
                    pen.polygon([project(p) for p in hole.coords], fill=0)
        raster.paste((24,140,161) if name=="NAS" else (36,88,109),mask=bodies)
    ink=ImageDraw.Draw(raster)
    def lines(kind, width=0, color=None, offset=0):
        for label,shape in rows["ways"].get(kind,[]):
            pts=[project(p) for p in shape]
            if offset:
                pts=[(x+offset,y+offset) for x,y in pts]
            if width:
                ink.line(pts,color,width=max(1,round(width*unit)),joint="curve")
            elif len(pts)>2 and pts[0]==pts[-1]:
                ink.polygon(pts,fill=color)
    lines("trees",color=(37,73,45))
    lines("urban",color=(134,131,120))
    lines("river",14,(35,97,122))
    lines("water",color=(35,97,122))
    lines("shore",12,(165,192,183))
    lines("road",10,(61,61,58))
    lines("road",6,(175,171,160))
    lines("roof",color=(49,52,52),offset=1)
    lines("roof",color=(172,168,161))
    lines("apron",color=(155,151,144))
    lines("taxiway",35,(118,117,113))
    lines("taxiway",23,(154,153,144))
    lines("taxiway",1.5,(232,188,76))
    lines("parking_position",2,(229,184,81))
    lines("runway",60,(141,139,130))
    lines("runway",46,(81,83,84))
    lines("runway",2,(216,212,192))
    for key in ("hangar","terminal"):
        lines(key,color=(55,62,68),offset=4)
        lines(key,color=(205,209,211))
        lines(key,5,(112,122,133))
    return ImageChops.add(raster,light.convert("RGB"),offset=-128)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    parser.add_argument("airport",type=str)
    args=parser.parse_args()
    name=args.airport
    if not re.fullmatch("[A-Z]{3}",name):
        raise ValueError("Use an IATA code")
    airport=json.loads((ROOT/"airports.json").read_text("utf-8"))[name]
    temp=args.folder/(name+".vectors")
    skyline=args.folder/(name+".city.json")
    if temp.exists():
        rows=json.loads(temp.read_text("utf-8"))
    else:
        city=[]
        rows=extract(args.folder/(name+".osm.pbf"),airport["lon"],airport["lat"],PLACES.get(name,6500),city)
        skyline.write_text(json.dumps(city,separators=(",",":"))+"\n","utf-8")
        temp.write_text(json.dumps(rows,separators=(",",":")),"utf-8")
    dest=ROOT/"field"
    dest.mkdir(exist_ok=True)
    rows["gates"] = gate_markers(args.folder/(name+".osm.pbf"), rows)
    raster=paint(rows,args.folder,name)
    raster.save(dest/(name+".jpg"),quality=91,subsampling=0)
    rows["ways"] = field_ways(rows["ways"], name)
    rows["attribution"]="© OpenStreetMap contributors · ODbL 1.0"
    (dest/(name+".json")).write_text(json.dumps(rows,separators=(",",":"))+"\n",encoding="utf-8",newline="\n")
    print(name,len(rows["gates"]),"gate or stand markers",{k:len(v) for k,v in rows["ways"].items()})


if __name__=="__main__":
    main()
