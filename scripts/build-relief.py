"""Offline developer tool. Convert the pinned public GIS relief raster into display textures."""
import hashlib
import shutil
import tempfile
import sys
import zipfile
from pathlib import Path

from PIL import Image

source = Path(sys.argv[1])
with source.open("rb") as f:
    if hashlib.file_digest(f, "sha256").hexdigest() != "8841d08155415f0556462846dcb845a4ccb8f12390b0e0ba36ffde55efadeb56":
        raise ValueError("Expected the reviewed Natural Earth I raster")
out = Path(__file__).resolve().parent.parent / "assets" / "maps"
Image.MAX_IMAGE_PIXELS = 234_000_000
with zipfile.ZipFile(source) as archive, archive.open("NE1_HR_LC_SR_W_DR.tif") as stream, tempfile.TemporaryFile() as raw:
    shutil.copyfileobj(stream, raw)
    raw.seek(0)
    dataset = Image.open(raw)
    if dataset.size != (21600, 10800):
        raise ValueError("Unexpected grid")
    # 60 samples per degree. Keep original detail from the Pacific to the Caribbean.
    dataset.crop((50 * 60, 32 * 60, 120 * 60, 76 * 60)).convert("RGB").resize(
        (4096, 2576), Image.Resampling.LANCZOS).save(out / "north-america-relief.jpg", quality=94, subsampling=0)
    dataset.thumbnail((4096, 2048), Image.Resampling.LANCZOS)
    dataset.convert("RGB").save(out / "world-relief.jpg", quality=89, subsampling=0)
