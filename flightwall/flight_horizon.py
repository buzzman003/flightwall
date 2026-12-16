"""Small field-centred terrain silhouettes for the illustrated sky only.

One atlas covers all bearings, four distance bands and 16 viewing heights.
It stays independent of the aircraft track and runway geometry. Never use
the artwork to estimate actual terrain clearance or visibility.
"""
from functools import lru_cache

from PIL import Image

from .flight_surface import field_side
from .operating_map import ASSETS, distance_miles

FIELDS = ("LAX", "SEA", "SFO", "SLC")
BEARINGS = 1024
HEIGHTS = 16
ROWS = HEIGHTS * len(FIELDS)
ATLAS = ASSETS / "horizon" / "ridges.png"


@lru_cache(maxsize=1)
def ridge_atlas():
    """A missing optional texture must leave the normal horizon intact."""
    try:
        if ATLAS.stat().st_size <= 300_000:
            with Image.open(ATLAS) as image:
                if image.size == (BEARINGS, ROWS) and image.format == "PNG" and image.mode == "RGBA":
                    return image.copy()
    except (OSError, ValueError, Image.DecompressionBombError):
        pass
    return Image.new("RGBA", (1, 1))


def ridge_band(scene):
    """Texture coordinate of first row, step per metre and proximity fade."""
    side = field_side(scene)
    code = scene[side]
    if code not in FIELDS:
        return 0., 0., 0.
    point = scene["longitude"], scene["latitude"]
    miles = distance_miles(point, scene[side + "_lonlat"])
    # It's an airport panorama, so fade it before leaving the field area.
    fade = min(1., max(0., (13. - miles) / 9.))
    row = FIELDS.index(code) * HEIGHTS
    return (row+.5) / ROWS, 1. / (100 * ROWS), fade
