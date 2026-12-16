"""Offline photo references. The lookup is fixed, independent of schedule text."""
from functools import lru_cache
from pathlib import Path

from PIL import Image

from .space_coast import SPACE_COAST_FILES
from .flight_landmarks import SIGHTS


ROOT = Path(__file__).resolve().parents[1] / "assets" / "maps" / "landmarks"
FILES = {
    **{name: filename for name, *_, filename in SIGHTS},
    **SPACE_COAST_FILES,
    "Centennial Olympic Park": "atlanta.jpg",
    "New Providence": "new-providence.jpg",
    "Blue Bridge": "blue-bridge.jpg",
    "Ravenel Bridge": "ravenel.jpg",
    "Gateway Arch": "arch.jpg",
    "Grand Canyon": "canyon.jpg",
    "Las Vegas": "vegas.jpg",
    "Grand Bahama": "grand-bahama.jpg",
    "Andros Island": "andros.jpg",
    "Bimini": "bimini.jpg",
    "Emerald Coast": "destin.jpg",
    "Cape Canaveral": "canaveral.jpg",
    "San Juan": "san-juan.jpg",
    "Miami Beach": "miami.jpg",
    "Lake Michigan": "michigan.jpg",
    "Manhattan": "manhattan.jpg",
    "New Orleans": "new-orleans.jpg",
}


@lru_cache(maxsize=3)
def picture(name: str) -> Image.Image | None:
    """A missing optional photograph must not take down the flight view."""
    filename = FILES.get(name)
    if filename:
        try:
            with Image.open(ROOT / filename, formats=("JPEG",)) as photo:
                if photo.width == 960 and 300 <= photo.height <= 1200:
                    return photo.convert("RGB")
        except (OSError, ValueError, Image.DecompressionBombError):
            pass
    return None
