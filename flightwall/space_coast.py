"""Offline Kennedy Space Center references for the family flight illustration."""
from PIL import Image

from .flight_alerts import stamp
from .operating_map import ASSETS


# Geographic anchors for the illustrated postcard and camera aim. Coordinates
# and photo credits are documented in assets/maps/landmarks/SPACE-COAST.txt.
_SITES = (
    ("Shuttle Landing Facility", -80.6944, 28.6149, "ksc-shuttle.jpg"),
    ("Launch Pad 39A", -80.604, 28.608, "ksc-39a.jpg"),
    ("Vehicle Assembly Building", -80.6507, 28.5861, "ksc-vab.jpg"),
    ("Launch Pad 39B", -80.621, 28.627, "ksc-39b.jpg"),
)
SPACE_COAST_PLACES = tuple((name, "KENNEDY SPACE CENTER", lon, lat, 50)
                           for name, lon, lat, _ in _SITES)
SPACE_COAST_FILES = {name: filename for name, _, _, filename in _SITES}
_TOUR = (*SPACE_COAST_FILES, "Cape Canaveral")

# North-up Plate Carrée photograph. Bounds are pixel edges.
REGION = "kennedy-region"
REGION_UV = (-81.28, 29.28, 1 / 1.36, -1 / 1.36)


def near_cape(lon, lat):
    """Include offshore flights with the site off one wing."""
    return abs(lat - 28.6) <= 1.1 and abs(lon + 80.6) <= 1.25


def cape_texture():
    path = ASSETS / "landmarks" / (REGION + ".jpg")
    try:
        if path.stat().st_size < 14_000_000:
            with Image.open(path, formats=("JPEG",)) as image:
                if image.size == (4096, 4096):
                    return image.convert("RGB"), REGION_UV
    except (OSError, ValueError, Image.DecompressionBombError):
        pass
    return None


def choose_landmark(candidates, observed_at=None):
    """Vary the tight cluster without moving the target between position fixes.

    Only consider sites already in range. The camera and caption both use the
    same observed time, even when the animation loops or the display pauses.
    """
    nearest = min(candidates, default=None)
    if not nearest or nearest.name not in _TOUR or nearest.miles < 1 or not observed_at:
        return nearest
    try:
        fix = stamp(observed_at)
    except (ValueError, OverflowError):
        return nearest
    nearby = {place.name: place for place in candidates}
    stops = [nearby[name] for name in _TOUR if name in nearby]
    # One new stop per normal two-minute position interval.
    return stops[(fix.hour * 30 + fix.minute // 2) % len(stops)]
