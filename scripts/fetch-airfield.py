"""Developer-only inputs for build-airfield.py. Python 3.11+ and Pillow.

Example: python scripts/fetch-airfield.py artifacts/terrain ATL north-america/us/georgia --snapshot 261213
Then:    python scripts/build-airfield.py artifacts/terrain ATL

Use a fresh folder for each update. Geofabrik dates use YYMMDD. A dated
snapshot never falls back to 'latest'. Retain the inputs for exact rebuilds
because the public Terrarium tiles are unversioned.
"""
import argparse
from datetime import datetime
import hashlib
from http.client import HTTPException
import json
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

from PIL import Image


AIRPORTS = Path(__file__).resolve().parents[1]/"assets"/"maps"/"airports.json"
PBF = "https://download.geofabrik.de/"
DEM = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/12/"
SOURCES = {code: "north-america/us/" + region for code, region in {
    "ATL": "georgia", "CHS": "south-carolina", "GRR": "michigan", "DTW": "michigan",
    "IND": "indiana", "MSP": "minnesota", "LAX": "california/socal",
    "SFO": "california/norcal", "SLC": "utah", "RDU": "north-carolina",
    "SEA": "washington", "RSW": "florida",
}.items()}
SOURCES["NAS"] = "central-america/bahamas"


class _SameSite(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or target.netloc != urlsplit(req.full_url).netloc:
            raise ValueError("Unexpected data provider redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def sources(airport, region, snapshot):
    if not re.fullmatch(r"[A-Z]{3}", airport):
        raise ValueError("Use an uppercase three-letter IATA code")
    if not re.fullmatch(r"[a-z0-9-]+(?:/[a-z0-9-]+){1,4}", region):
        raise ValueError("Supply a Geofabrik region path without URL, extension or date")
    if SOURCES.get(airport, region) != region:
        raise ValueError(f"Expected {SOURCES[airport]} for {airport}")
    point = json.loads(AIRPORTS.read_text("utf-8")).get(airport)
    if not point:
        raise ValueError("Airport is missing from the bundled map")
    if snapshot == "latest":
        filename = region+"-latest.osm.pbf"
    else:
        if not re.fullmatch(r"[0-9]{6}", snapshot):
            raise ValueError("Use YYMMDD or latest")
        datetime.strptime(snapshot, "%y%m%d")
        filename = f"{region}/{region.split('/')[-1]}-{snapshot}.osm.pbf"
    # Same origin, Mercator projection and filenames as build-airfield.py.
    cx = math.floor((point["lon"]+180)/360*4096)
    cy = math.floor((1-math.asinh(math.tan(math.radians(point["lat"])))/math.pi)*2048)
    if not (1 <= cx <= 4094 and 1 <= cy <= 4094):
        raise ValueError("Airport outside 3 by 3 tile coverage")
    tiles = {f"e-{x}-{y}.png": f"{DEM}{x}/{y}.png"
             for x in range(cx-1, cx+2) for y in range(cy-1, cy+2)}
    return PBF+filename, tiles


def download(opener, url, path, limit):
    with opener.open(url, timeout=90) as response, path.open("xb") as dest:
        size = int(response.headers.get("Content-Length", 0))
        if response.status != 200 or not 0 <= size <= limit:
            raise ValueError(f"Unexpected response for {path.name}")
        while chunk := response.read(1024*1024):
            if dest.tell()+len(chunk) > limit:
                raise ValueError(f"Oversized {path.name}")
            dest.write(chunk)
        if not dest.tell() or (size and dest.tell() != size):
            raise ValueError(f"Incomplete {path.name}")


def validate_tile(path):
    with Image.open(path, formats=("PNG",)) as im:
        if im.size != (256, 256) or im.mode != "RGB":
            raise ValueError(f"Invalid Terrarium tile {path.name}")
        im.verify()
    with Image.open(path) as im:
        im.load()


def fetch(folder, airport, region, snapshot):
    url, tiles = sources(airport, region, snapshot)
    if (folder/(airport+".vectors")).exists():
        raise ValueError("Builder would reuse cached vectors. Choose a fresh directory.")
    folder.mkdir(parents=True, exist_ok=True)
    opener = build_opener(_SameSite())
    with TemporaryDirectory(dir=folder) as scratch:
        stage = Path(scratch)
        pbf = stage/(airport+".osm.pbf")
        sidecar = stage/"digest.md5"
        download(opener, url+".md5", sidecar, 4096)
        checksum = sidecar.read_text("ascii").strip().split(maxsplit=1)
        if not checksum or not re.fullmatch(r"[a-fA-F0-9]{32}", checksum[0]):
            raise ValueError("Invalid Geofabrik MD5 file")
        for name, tile_url in tiles.items():
            download(opener, tile_url, stage/name, 1024*1024)
            validate_tile(stage/name)
        download(opener, url, pbf, 8*1024**3)
        with pbf.open("rb") as stream:
            digest = hashlib.file_digest(stream, "md5").hexdigest()
        if digest != checksum[0].lower():
            raise ValueError("Geofabrik checksum failed")
        for name in (*tiles, pbf.name):
            (stage/name).replace(folder/name)
    print(airport, url, digest, len(tiles), "verified elevation tiles")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("airport")
    parser.add_argument("region")
    parser.add_argument("--snapshot", required=True)
    args = parser.parse_args()
    try:
        fetch(args.folder, args.airport, args.region, args.snapshot)
    except (OSError, ValueError, SyntaxError, HTTPException) as exc:
        parser.error(str(exc))
