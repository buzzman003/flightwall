"""Decode a phone HEIC on Batocera without loading native codecs into the service."""
from __future__ import annotations

import struct
import subprocess

from PIL import Image

MAX_HEIC = 64 * 1024 ** 2

# Batocera ships Python and libheif, but no heif-convert. Only the primary
# still passes through this disposable worker, never depth maps or metadata.
# Use the OS linker path, not PyInstaller's private copy of libstdc++.
_WORKER = r"""
import ctypes as c
import os
import resource
import struct
import sys

resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
resource.setrlimit(resource.RLIMIT_CPU, (45, 45))
resource.setrlimit(resource.RLIMIT_AS, (1536 << 20, 1536 << 20))
if os.getuid() == 0:
    os.setgroups([])
    os.setgid(65534)
    os.setuid(65534)
os.nice(8)

P, I = c.c_void_p, c.c_int
class Error(c.Structure):
    _fields_ = [("code", I), ("subcode", I), ("message", c.c_char_p)]

lib = c.CDLL("libheif.so.1")
def bind(name, result, *args):
    fn = getattr(lib, "heif_" + name)
    fn.restype, fn.argtypes = result, args
    return fn

def check(ok):
    if not ok:
        sys.exit(1)

data = sys.stdin.buffer.read()
ctx = bind("context_alloc", P)()
check(ctx)
read = bind("context_read_from_memory_without_copy", Error, P, P, c.c_size_t, P)
check(read(ctx, data, len(data), None).code == 0)
handle, image = P(), P()
primary = bind("context_get_primary_image_handle", Error, P, c.POINTER(P))
check(primary(ctx, c.byref(handle)).code == 0 and handle)
w = bind("image_handle_get_width", I, P)(handle)
h = bind("image_handle_get_height", I, P)(handle)
check(0 < w <= 12000 and 0 < h <= 12000 and w*h <= 65000000)
# libheif applies HEIF rotation, mirror and crop by default. Request RGB8.
decode = bind("decode_image", Error, P, c.POINTER(P), I, I, P)
check(decode(handle, c.byref(image), 1, 10, None).code == 0 and image)
width = bind("image_get_width", I, P, I)
height = bind("image_get_height", I, P, I)
check((width(image, 10), height(image, 10)) == (w, h))
scale = min(1, 3840/max(w,h), 2160/min(w,h))
if scale < 1:
    w, h = max(1, int(w*scale)), max(1, int(h*scale))
    resized = P()
    resize = bind("image_scale_image", Error, P, c.POINTER(P), I, I, P)
    check(resize(image, c.byref(resized), w, h, None).code == 0 and resized)
    image = resized
    check((width(image, 10), height(image, 10)) == (w,h))
stride = I()
plane = bind("image_get_plane_readonly", P, P, I, c.POINTER(I))(image, 10, c.byref(stride))
check(plane and width(image, 10) == w and stride.value >= w*3)
out = sys.stdout.buffer
out.write(struct.pack(">II", w, h))
for y in range(h):
    out.write(c.string_at(plane + y*stride.value, w*3))
"""


def decode(raw):
    if (not isinstance(raw, bytes) or not 16 <= len(raw) <= MAX_HEIC
            or raw[4:8] != b"ftyp" or raw[8:12] not in
            (b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1")):
        raise ValueError("Invalid HEIC file.")
    try:
        result = subprocess.run(
            ["/usr/bin/python3", "-I", "-S", "-c", _WORKER], input=raw,
            cwd="/", env={"PATH": "/usr/bin:/bin", "LANG": "C"},
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=55, check=True)
    except (OSError, subprocess.SubprocessError):
        raise ValueError("HEIC decoding failed.") from None
    rgb = result.stdout
    if len(rgb) >= 8:
        width, height = struct.unpack_from(">II", rgb)
        if (0 < min(width, height) <= 2160 and max(width, height) <= 3840
                and len(rgb) == 8 + width * height * 3):
            return Image.frombytes("RGB", (width, height), rgb[8:])
    raise ValueError("Invalid HEIC output.")
