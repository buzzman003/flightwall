"""Tiny looping illustrations, composed over the LED footer at TV resolution.

Only cache the artwork. No frame, deck, slot or item survives a change of card.
"""
from functools import lru_cache
from math import cos, sin, tau

from PIL import Image, ImageDraw


def _art(group, phase):
    # Draw on a 48-unit grid at 2x. The small TV sprites and the larger
    # Settings samples share one set of silhouettes and highlights.
    image = Image.new("RGBA", (96, 96))
    pen = ImageDraw.Draw(image)
    angle = tau * phase / 24
    wave = sin(angle)

    def scaled(coords):
        return tuple(round(2 * n) for n in coords)

    def box(color, *bounds, r=0):
        pen.rounded_rectangle(scaled(bounds), 2*r, fill=color)

    def disc(color, x, y, radius):
        pen.ellipse(scaled((x-radius, y-radius, x+radius, y+radius)), fill=color)

    def line(color, width, *points):
        pen.line(scaled(points), fill=color, width=round(width*2), joint="curve")

    def shape(color, *points):
        pen.polygon(scaled(points), fill=color)

    snow = "#f6fcff"
    if group == "home":
        box("#14bbb9", 11, 19, 37, 40, r=2)
        shape("#087181", 11, 21, 24, 10, 37, 21, 37, 27, 24, 17, 11, 27)
        box("#ffad32", 31, 10, 35, 17)
        line("#63ffef", 5, 5, 23, 24, 7, 43, 23)
        box("#094567", 16, 26, 24, 40, r=1)
        disc("#ffdf65", 22, 33, 1)
        box("#fff792" if wave >= 0 else "#ffb534", 27, 26, 34, 33)
        line("#88fff0", 2, 9, 40, 39, 40)
        # A wisp above the chimney.
        for i in range(2):
            t = (phase / 12 + i) % 2
            disc("#9adada", 33 + sin(t*3), 7 - 2*t, 1.4 - t*.38)
    elif group == "flight":
        dy = -2.2*wave
        for x in (15, 33):
            line("#337bc4", 2, x, 26+dy, x, 37+dy)
            line("#b2eaff", 2, x, 27+dy, x, 30+phase%6+dy)
            box("#ff4055", x-2, 17+dy, x+2, 25+dy, r=1)
        shape("#244d94", 5, 27+dy, 24, 15+dy, 43, 27+dy, 43, 31+dy, 24, 26+dy, 5, 31+dy)
        shape(snow, 5, 26+dy, 24, 13+dy, 43, 26+dy, 43, 29+dy, 24, 23+dy, 5, 29+dy)
        shape("#ff284d", 5, 25+dy, 10, 22+dy, 10, 28+dy, 5, 30+dy)
        shape("#ff284d", 43, 25+dy, 38, 22+dy, 38, 28+dy, 43, 30+dy)
        box(snow, 20.5, 6+dy, 27.5, 37+dy, r=4)
        line("#153566", 2, 22, 11+dy, 24, 10+dy, 26, 11+dy)
        shape("#ff3047", 14, 40+dy, 24, 27+dy, 34, 40+dy, 24, 37+dy)
        shape("#a60038", 24, 31+dy, 34, 40+dy, 24, 37+dy)
    elif group == "nearby":
        disc("#a2ff5c", 24, 24, 19)
        disc("#073d31", 24, 24, 16.5)
        disc("#4c9150", 24, 24, 10)
        disc("#073d31", 24, 24, 8.5)
        for i, color in enumerate(("#208441", "#4da73e", "#aeff49")):
            a = angle + (i-2)*.26
            line(color, 2.5, 24, 24, 24 + 16*sin(a), 24 - 16*cos(a))
        disc("#dfff85", 24, 24, 2)
        disc("#fff9a1", 33, 15, 2.6)
        disc("#baff75", 15, 29, 2)
    elif group == "weather":
        for x, y, r in ((14, 21, 8), (23, 16, 10), (34, 21, 8)):
            disc("#ff81ed", x, y, r)
        box("#ff81ed", 14, 20, 34, 29)
        line("#ffd6fb", 2.5, 16, 16, 19, 11, 24, 10)
        line("#d538b7", 3, 12, 28, 36, 28)
        for i in range(3):
            f = ((phase + 3*i) % 8) / 8
            x, y = 17 + 9*i - f*3, 32 + f*5
            line("#ff4edd", 3.3, x, y, x-2.5, y+5)
    elif group == "news":
        box("#e88823", 6, 9, 42, 39, r=3)
        box("#ffdb74", 6, 8, 42, 36, r=3)
        box("#974013", 10, 12, 20, 23, r=1)
        for y in (13, 18, 23):
            line("#974013", 2, 24, y, 38, y)
        box("#74300d", 6, 27, 42, 34)
        for i in range(5):
            x = 8 + 10*i - phase*10/24
            if x <= 40 and x+6 >= 8:
                box("#fff6b7", max(8, x), 29, min(40, x+6), 32)
    elif group == "family":
        beat = (.5 + .5*cos(2*angle))**2
        z = .86 + .14*beat
        for y, color in ((1.8, "#a91a52"), (0, (255, 67+round(45*beat), 129+round(24*beat)))):
            disc(color, 24-8*z, 19+y, 10.5*z)
            disc(color, 24+8*z, 19+y, 10.5*z)
            shape(color, 24-16*z, 19+7*z+y, 24, 19+21*z+y,
                  24+16*z, 19+7*z+y, 24, 17+y)
        line("#ffd5e4", 3, 24-14*z, 19, 24-12*z, 16, 24-9*z, 15)
    elif group == "album":
        box("#8f5cff", 5, 8, 43, 40, r=3)
        box("#edd3ff", 5, 7, 43, 37, r=3)
        box("#52208b", 8, 10, 40, 34, r=1)
        z = (1-cos(angle)) / 2
        disc("#ffd563", 16-z, 18-z, 4+z)
        shape("#ac60ec", 8, 30, 18, 22-z, 31, 34, 8, 34)
        shape("#cf96ff", 14, 34, 30, 16-4*z, 40, 27-3*z, 40, 34)
        shape(snow, 24, 23-3*z, 30, 16-4*z, 36, 23-3*z, 31, 21-3*z, 29, 23-3*z)
    elif group == "camera":
        # A slow cross-fade on two small bulbs, never a full-tile flash.
        red = round(165 + 90*wave)
        blue = round(165 - 90*wave)
        box((red, 35, 59), 15, 6, 24, 13, r=2)
        box((32, blue//2, blue), 24, 6, 33, 13, r=2)
        shape("#8ac4ff", 7, 27, 13, 13, 35, 13, 41, 27)
        shape("#143268", 12, 24, 16, 16, 32, 16, 36, 24)
        line("#508ee7", 2, 20, 17, 15, 23)
        for x in (8, 32):
            box("#53658c", x, 30, x+8, 42, r=2)
        box("#4582ed", 5, 24, 43, 37, r=3)
        box("#1b3460", 18, 28, 30, 33, r=1)
        for x in (12, 36):
            disc("#fff8b4", x, 30, 3.5)
        line(snow, 2, 7, 36, 41, 36)
    elif group == "host":
        # A mint heart-shaped key for guest stays.
        y = wave*1.5
        disc("#52ffca", 18, 19+y, 12)
        disc("#075348", 18, 19+y, 8.5)
        for x in (15, 21):
            disc("#a4ffda", x, 18+y, 3.5)
        shape("#a4ffda", 12, 19+y, 24, 19+y, 18, 25+y)
        line("#52ffca", 6, 25, 26+y, 38, 39+y)
        line("#52ffca", 4, 35, 36+y, 41, 30+y)
        line("#52ffca", 4, 30, 31+y, 35, 26+y)
        line(snow, 1.5, 10, 14+y, 14, 10+y, 18, 9+y)
    elif group == "note":
        shape("#ffd1ac", 31, 20, 42, 13, 42, 35, 31, 28)
        box("#f96936", 5, 11, 32, 37, r=5)
        for i in range(5):
            h = 2 + 7 * (.5 + .5*sin(2*angle-i*1.4))
            line("#fff3ce", 2.5, 10+4*i, 24-h, 10+4*i, 24+h)
    else:
        for x in (12, 24, 36):
            disc("#c5def8", x, 24, 4)
    return image


@lru_cache(maxsize=768)
def _sprite(group, size, active, phase):
    icon = _art(group, phase)
    if active:
        base = Image.new("RGBA", icon.size, (0, 0, 0, 0))
        ImageDraw.Draw(base).rounded_rectangle((2, 2, 93, 93), radius=16,
                                               fill="#193750", outline="white", width=5)
        base.alpha_composite(icon)
        icon = base
    return icon.resize((size, size), Image.Resampling.LANCZOS)


@lru_cache(maxsize=128)
def _count_badge(count, size):
    """A fixed corner counter in the board's own block numerals."""
    from .render import _text, _width

    scale = max(1, round(size / 19))
    width = _width(count, scale)
    height = 7 * scale
    digits = Image.new("L", (width, height))
    _text(ImageDraw.Draw(digits), (0, 0), count, 255, scale)
    # Leave a dark keyline and a little breathing room even for 3 digits.
    pad = max(2, round(size / 12))
    if width + 2 * pad > size:
        width = size - 2 * pad
        digits = digits.resize((width, height), Image.Resampling.NEAREST)
    side = min(size, max(width + 2 * pad, height + 2 * pad))
    badge = Image.new("RGBA", (side, height + 2 * pad))
    ink = "#07142a"
    ImageDraw.Draw(badge).rounded_rectangle(
        (0, 0, badge.width - 1, badge.height - 1), radius=2 * scale,
        fill="#ffe78e", outline=ink, width=max(1, round(size / 25)))
    badge.paste(ink, ((side - width) // 2, pad, (side - width) // 2 + width, pad + height), digits)
    return badge


def present_icons(output, frame, size, *, crop_top=0):
    """Only replace the icon cells. Leave the LED ring, ticker and board alone."""
    strip = frame.info.get("rotation_strip")
    legend = frame.info.get("rotation_legend")
    if not (strip or legend):
        return
    width, height = size

    def stamp(group, x, y, span, active=False, phase=0, count=1):
        pixels = min(192, int(min(width / 512, height / 256) * span))
        if pixels < 1:
            return
        left = int((x + span/2) * width / 512 - pixels/2)
        top = int((y + span/2) * height / 256 - pixels/2) - crop_top
        sprite = _sprite(group, pixels, active, phase)
        output.paste(sprite, (left, top), sprite)
        if not active and type(count) is int and 2 <= count <= 255 and pixels >= 11:
            badge = _count_badge(count, pixels)
            output.paste(badge, (left + pixels - badge.width, top + pixels - badge.height), badge)

    if strip:
        left, top, cols, groups, selected, phase = strip
        counts = frame.info.get("rotation_counts", ())
        if not isinstance(counts, tuple) or len(counts) != len(groups):
            counts = (1,) * len(groups)
        bottom = top + (20 if len(groups) > cols else 10)
        output.paste((3, 9, 13), (int(left*width/512), int(top*height/256) - crop_top,
                                  round(497*width/512), round(bottom*height/256) - crop_top))
        for i, group in enumerate(groups):
            row, col = divmod(i, cols)
            # Offset consecutive icons a little so adjacent jets rise in a wave.
            tick = (phase - 2*col) % 24 if phase is not None else 0
            stamp(group, left+10*col, top+10*row, 10, i == selected, tick, counts[i])
    if legend:
        for group, x, y, span in legend:
            stamp(group, x, y, span)
