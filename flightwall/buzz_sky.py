"""Decorative pixel postcards. No route, position, or weather data drives this art."""
from math import cos, sin, tau

from PIL import Image, ImageDraw


# A different sky, skyline and moving accent each calendar month.
_SKIES = (
    ("peaks", "snow", "#0e314e", "#4795b2", "#cefbff"),
    ("city", "hearts", "#342046", "#b9557e", "#ffabc1"),
    ("peaks", "birds", "#123f47", "#4ca17f", "#d6ffaf"),
    ("coast", "kites", "#103f6b", "#658dcd", "#ffcc77"),
    ("peaks", "balloons", "#4c305e", "#c36e76", "#ffda85"),
    ("coast", "birds", "#105069", "#4eb6bd", "#ffdfa0"),
    ("city", "fireworks", "#191b4b", "#48589f", "#ffb65e"),
    ("coast", "boats", "#333259", "#d77451", "#ffce66"),
    ("city", "balloons", "#2b3554", "#aa7455", "#ffd692"),
    ("peaks", "leaves", "#432c50", "#e57838", "#ffbb57"),
    ("coast", "meteors", "#181e45", "#635c96", "#faaf88"),
    ("city", "snow", "#0a2346", "#336283", "#91ecdf"),
)


def postcard(month, tick):
    scene, accent, top, horizon, glow = _SKIES[month - 1]
    art = Image.new("RGB", (194, 88), top)
    d = ImageDraw.Draw(art)
    night = month in (1, 2, 7, 11, 12)
    # Discrete horizontal LED bands and a striped sunset or crescent.
    for i in range(1, 7):
        color = tuple((int(top[j:j+2], 16) * (7-i) + int(horizon[j:j+2], 16) * i) // 7 for j in (1, 3, 5))
        d.rectangle((0, 11*i, 193, 11*i+10), color)
    if night:
        d.ellipse((152, 6, 168, 22), glow)
        d.ellipse((157, 3, 170, 17), top)
        for i in range(22):
            x, y = (i*79 + month*3) % 193, (i*i*7 + 8) % 47
            d.point((x, y), glow)
            if (tick + 11*i) % 41 < 3:
                d.line((x-1, y, x+1, y), glow)
                d.line((x, y-1, x, y+1), glow)
    else:
        d.ellipse((147, 11, 173, 37), glow)
        for y in range(28, 37, 3):
            d.line((147, y, 173, y), horizon)
    for i in range(4):
        x, y = (67*i - tick//2) % 232 - 35, (15, 45, 9, 49)[i]
        d.rectangle((x, y, x+29, y+1), horizon)
        d.rectangle((x+8, y-2, x+21, y-1), horizon)
        d.rectangle((x+12, y-4, x+16, y-3), horizon)

    if accent in ("snow", "leaves"):
        for i in range(28):
            x = (51*i - tick//2 + round(2*sin(tick/6+i))) % 194
            y = (11*i + tick) % 74
            d.line((x, y, x + (i % 3 if accent == "leaves" else 0), y+1), glow)
    elif accent in ("birds", "balloons", "hearts", "kites"):
        for i in range(3):
            x, y = (i*16 + 15 + tick//3) % 208 - 6, 12 + i*5 + round(3*sin(tick/5+i))
            if accent == "birds":
                h = round(2*sin(tick/2+i))
                d.line((x-4, y-h, x, y+1, x+4, y-h), glow)
            elif accent == "balloons":
                d.ellipse((x-3, y-4, x+3, y+3), glow)
                d.rectangle((x-1, y+5, x+1, y+6), "#fb8d6a")
                d.line((x, y-3, x, y+2), "#f58054")
            elif accent == "kites":
                d.polygon([(x-3, y), (x, y-3), (x+3, y), (x, y+5)], glow)
                d.line((x, y+5, x-1, y+8, x-4, y+10), glow)
            else:
                d.polygon([(x-3, y-2), (x-1, y-2), (x, y-1), (x+1, y-2), (x+3, y-2),
                           (x+3, y), (x, y+3), (x-3, y)], glow)
    elif accent == "meteors":
        for i in range(3):
            x, y = 56+i*67 - (tick+17*i) % 62, (tick+17*i) % 62 // 2
            d.line((x, y, x+8, y-4), glow)
    elif accent == "fireworks":
        for i, x in enumerate((26, 88, 171)):
            radius = (tick + 6*i) % 20
            for j in range(12):
                a = j*tau/12
                d.point((x+round(radius*cos(a)), 18+round(radius*sin(a))), glow if j%2 else "#87e6e5")

    if scene == "coast":
        d.rectangle((0, 65, 193, 87), "#103450")
        for i in range(29):
            x = (i*27 - tick) % 204 - 10
            d.line((x, 66+i%20, x+4+i%6, 66+i%20), glow if 148 < x < 173 else horizon)
        if accent == "boats":
            for i in range(2):
                x = (tick//2 + i*114) % 214 - 8
                d.polygon([(x-6, 68), (x, 57), (x, 68)], "#fff0cb")
                d.line((x-7, 70, x+4, 70), glow, width=2)
    elif scene == "city":
        for i in range(22):
            x = (10*i - tick//3) % 220 - 12
            y = 59 + (i*13+month) % 19
            d.rectangle((x, y, x+9, 87), "#0a1b32" if i%2 else "#102840")
            for j in range(y+3, 85, 5):
                d.line((x+3, j, x+4, j), glow if (j+i)%3 else horizon)
                d.point((x+7, j), horizon)
    else:
        for layer, shade in enumerate(("#23516a", "#102b41")):
            for i in range(6):
                x = (53*i - tick//(4-layer*2) + layer*27) % 318 - 53
                y = 48 + (i*7)%17 + layer*14
                d.polygon([(x-39, 87), (x, y), (x+42, 87)], shade)
                d.polygon([(x-5, y+5), (x, y), (x+6, y+6), (x, y+4)], glow)

    # Side-on airliner. The scene scrolls behind it, never along a map or a timeline.
    x, y = 47 + round(3*sin(tick/14)), 37 + round(2*sin(tick/7))
    def shape(points, color):
        d.polygon([(x+dx, y+dy) for dx, dy in points], color)
    for dy in (2, 5):
        for i in range(6):
            a = x - ((tick*2 + i*7) % 46)
            d.line((a, y+dy, a+3, y+dy), "#91c6db")
    shape([(9, 1), (1, -16), (9, -16), (26, 1)], "#34c8ce")
    shape([(3, -13), (9, -13), (16, -6), (7, -6)], "#ffae43")
    shape([(50, 1), (29, -12), (36, -12), (65, 1)], "#9bc1d4")
    shape([(2, 0), (83, 0), (89, 2), (96, 7), (95, 10), (86, 13), (27, 13), (4, 6)], "#fff4df")
    shape([(10, 7), (94, 7), (90, 11), (82, 14), (30, 14)], "#2586a8")
    shape([(81, 2), (88, 2), (92, 5), (83, 5)], "#102439")
    for i in range(14):
        d.rectangle((x+19+i*4, y+3, x+20+i*4, y+4), "#254765")
    shape([(46, 8), (66, 8), (34, 23), (26, 23)], "#abcedb")
    shape([(47, 8), (61, 8), (33, 21), (29, 21)], "#e5f0ed")
    d.rounded_rectangle((x+52, y+12, x+69, y+18), 2, "#ffc264")
    d.rectangle((x+65, y+13, x+68, y+17), "#20324a")
    if tick % 12 < 3:
        d.rectangle((x+1, y-17, x+3, y-16), "#ff6863")
        d.point((x+26, y+23), "white")
    return art
