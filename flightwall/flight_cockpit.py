"""First-officer viewpoint and north-up map art for the moving Flight Wall sky.

Draw at presentation resolution and cache in the scene renderer. All marks
are decorative. No instrument reads out numbers or purports to show controls.
"""
from functools import lru_cache
from math import ceil, cos, floor, radians, sin

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

from .operating_map import ASSETS, _world


class _Glass:
    """Illustrate in a common 1920 by 1080 coordinate space."""

    def __init__(self, size, night):
        self.image = Image.new("RGBA", size)
        self.ink = ImageDraw.Draw(self.image)
        self.sx, self.sy = size[0] / 1920, size[1] / 1080
        self.night = night
        self.edge = "#433e3e" if night else "#586777"
        self.trim = "#211e24" if night else "#303944"
        self.metal = "#726459" if night else "#84909b"
        self.enamel = "#13131a" if night else "#1b222c"
        self.letter = "#ffc06c" if night else "#c3cbc9"
        self.lamp = "#86f8be" if night else "#a5d9b9"

    def pt(self, x, y):
        return round(x*self.sx), round(y*self.sy)

    def width(self, logical):
        return max(1, round(logical*min(self.sx, self.sy)))

    def polygon(self, color, *points):
        self.ink.polygon([self.pt(*p) for p in points], fill=color)

    def line(self, color, width, *points):
        self.ink.line([self.pt(*p) for p in points], fill=color, width=self.width(width), joint="curve")

    def box(self, color, x, y, w, h, r=0):
        self.ink.rounded_rectangle([self.pt(x, y), self.pt(x+w, y+h)], radius=round(r*min(self.sx, self.sy)), fill=color)

    def disk(self, color, x, y, r):
        self.ink.ellipse([self.pt(x-r, y-r), self.pt(x+r, y+r)], fill=color)

    def bolt(self, x, y):
        self.disk("#060b12", x, y, 5)
        self.disk(self.edge, x, y-1, 4)
        self.line("#12171d", 2, (x-2, y-3), (x+2, y+1))

    def dial(self, x, y, radius, start, end, step, color, stroke=2):
        """A curved scale with alternating long and short index marks."""
        def point(t, r):
            return x+r*sin(radians(t)), y-r*cos(radians(t))
        self.line(color, stroke, *(point(t, radius) for t in range(start, end+1)))
        for t in range(start, end+1, step):
            length = 11 if t % (step*3) == 0 else 5
            self.line(color, stroke, point(t, radius), point(t, radius-length))

    def glazing(self):
        # Looking straight ahead from the right seat. The captain's pane
        # is foreshortened on the left. The sliding side light and handgrip
        # sit beyond the starboard pillar. Keep the central sightline clear.
        self.polygon((160, 192, 221, 9), (0, 124), (399, 47), (541, 817), (0, 801))
        self.polygon((129, 180, 223, 27), (1551, 0), (1920, 0), (1920, 791), (1370, 830))
        self.polygon((183, 210, 240, 13), (497, 70), (1042, 56), (669, 575))
        self.polygon((173, 215, 243, 9), (1168, 84), (1250, 94), (879, 645))
        self.polygon((180, 209, 238, 19), (1500, 801), (1920, 392), (1920, 590))
        glow = (244, 172, 100, 20) if self.night else (202, 219, 244, 10)
        for x in (774, 847, 988):
            self.disk(glow, x, 709, 14)
        for x in (862, 1195):
            self.dial(x, 588, 97, 126, 234, 9, glow, 2)

        # The two front windshield seals follow a shallow V. The outside
        # frame opens into a narrower side window with a recessed channel.
        for x, y, a, b, cap, base in ((398, 73, 523, 830, 58, 48),
                                      (1530, 116, 1408, 811, 82, 59)):
            for inset, color in ((-20, (10, 19, 31, 50)), (-6, "#080c10"), (0, self.metal),
                                 (5, self.enamel), (15, self.trim), (25, self.edge),
                                 (30, self.trim)):
                p, q = cap-inset, base-inset
                self.polygon(color, (x-p,y), (x+p,y), (a+q,b), (a-q,b))
            for f in (.114, .28, .72, .93):
                self.bolt(x+(a-x)*f, y+(b-y)*f)
            self.line("#090e15", 7, (x-cap+21, y), (a-base+18, b))
            self.line(self.metal, 3, (x+cap-14, y), (a+base-14, b))
        # Window release handle and slide rail on the starboard pane.
        self.line("#080f18", 31, (1540, 364), (1571, 382), (1531, 629), (1497, 637))
        self.line(self.edge, 21, (1540, 362), (1568, 379), (1528, 625), (1497, 634))
        self.line(self.enamel, 15, (1563, 415), (1536, 589))
        for x, y in ((1534, 365), (1487, 636)):
            self.disk(self.enamel, x, y, 22)
            self.disk(self.edge, x, y, 16)
            self.bolt(x, y)
        self.polygon("#0e131b", (1465, 792), (1920, 584), (1920, 1080), (1439, 1080))
        for offset, color, width in ((0, self.edge, 6), (9, self.trim, 12), (16, self.metal, 3)):
            self.line(color, width, (1465, 792+offset), (1920, 584+offset))

        # Recessed brow, cladding, visor rails and centre post compass hood.
        rim = [(0, 165), (304, 91), (383, 88), (478, 87), (1308, 118),
               (1452, 134), (1514, 181), (1656, 177), (1920, 213)]
        for offset, color in ((32, (9, 19, 29, 48)), (17, "#090e14"),
                              (8, self.edge), (2, self.trim), (-22, self.enamel), (-29, "#0e131a")):
            self.polygon(color, (0, 0), *((x, y+offset) for x, y in rim), (1920, 0))
        self.line(self.edge, 5, (590, 59), (1428, 89), (1584, 138), (1920, 174))
        for x in (625, 893, 1193, 1427):
            self.bolt(x, 74+(x-590)*.036)
        for x in (661, 1146):
            y = 39+(x-590)*.036
            self.box("#070b12", x, y, 184, 22, 8)
            self.box(self.trim, x+8, y+2, 168, 12, 5)
            for u in (x+19, x+159):
                self.bolt(u, y+8)
        self.polygon(self.enamel, (222, 0), (502, 0), (486, 148), (404, 185), (321, 181))
        self.box("#050911", 290, 127, 180, 129, 17)
        self.box(self.trim, 295, 131, 170, 116, 14)
        self.box(self.enamel, 306, 142, 148, 96, 10)
        self.box("#080c15", 319, 155, 122, 71, 8)
        for i in range(-6, 7):
            x = 380+i*9.
            self.line(self.letter, 2, (x, 182), (x, 191+(10 if i%3 == 0 else 0)))
        self.line("#d9553a", 3, (380, 160), (380, 221))
        for x in (303, 457):
            self.bolt(x, 143)
            self.bolt(x, 233)

    def wiper(self):
        # Park the right wiper along the sill. The blade, articulated arms
        # and pivot are seen against the moving terrain through the glass.
        self.line("#121b24", 9, (535, 810), (727, 795), (996, 791), (1288, 785))
        self.line(self.edge, 2, (536, 805), (727, 790), (996, 786), (1288, 780))
        self.line("#0d141c", 7, (635, 803), (738, 782), (902, 775), (1093, 774), (1198, 788))
        self.line("#10171e", 12, (908, 776), (1112, 801), (1448, 829))
        self.line(self.edge, 3, (907, 773), (1112, 796), (1448, 824))
        self.line("#0d141c", 8, (919, 784), (1200, 829))
        self.disk("#0e151c", 907, 776, 14)
        self.bolt(907, 776)

    def knob(self, x, y, radius, angle):
        self.disk("#080c12", x+3, y+6, radius+3)
        self.disk(self.metal, x, y-1, radius)
        self.disk(self.edge, x, y+2, radius-1)
        for t in range(0, 360, 15):
            a, b = sin(radians(t)), cos(radians(t))
            self.line(self.trim, 2, (x+(radius-6)*a, y+(radius-6)*b), (x+radius*a, y+radius*b))
        self.disk(self.trim, x, y+1, radius-6)
        self.disk(self.edge, x, y-1, radius-8)
        self.line(self.letter, 3, (x, y), (x+(radius-6)*sin(angle), y-(radius-6)*cos(angle)))

    def mode_panel(self):
        self.box("#080b12", -33, 886, 667, 153, 16)
        self.box(self.edge, -32, 891, 658, 134, 11)
        self.box(self.trim, -38, 894, 658, 126, 9)
        for x in (28, 158, 287, 452, 588):
            self.bolt(x, 903)
            self.bolt(x, 1012)
        for x, angle in ((90, .3), (219, -1.25), (385, .67), (520, -.44)):
            self.box("#11141a", x-45, 901, 90, 23, 4)
            self.line(self.letter, 2, (x-26, 912), (x+26, 912))
            self.dial(x, 975, 43, -76, 76, 8, self.letter, 1)
            self.knob(x, 973, 30, angle)
        for x in (147, 275, 451, 579):
            self.box("#090f15", x-12, 945, 24, 44, 4)
            self.box(self.edge, x-9, 948, 18, 32, 3)
            self.box(self.lamp, x-7, 951, 14, 4, 1)

    def displays(self):
        # Unnumbered navigation rings and attitude artwork. Offset right
        # as seen from the first officer's seat, below the glare shield.
        for x in (684, 1066):
            self.box("#0a0e14", x, 905, 366, 360, 19)
            self.box(self.trim, x+5, 911, 356, 346, 18)
            self.box("#10151c", x+14, 920, 338, 334, 16)
            self.box("#03090d", x+23, 929, 320, 311, 10)
            self.bolt(x+21, 919)
            self.bolt(x+345, 919)
            for i in range(4):
                self.box(self.lamp, x+47+i*71, 941, 38, 3, 1)
        white = "#c3edff"
        self.dial(867, 1117, 154, -72, 72, 6, white)
        self.dial(867, 1117, 85, -72, 72, 9, "#7eb6d1", 1)
        self.line("#ef5ddb", 3, (867, 1117), (845, 1041), (922, 986), (927, 976))
        for x, y in ((845, 1041), (922, 986), (765, 1026), (809, 995), (991, 1061)):
            self.line("#73f8fd", 2, (x, y-5), (x+5, y), (x, y+5), (x-5, y), (x, y-5))
        self.box("#0e679e" if self.night else "#2285c1", 1151, 958, 196, 180, 9)
        self.polygon("#9d5b27", (1151, 1051), (1346, 1051), (1346, 1080), (1151, 1080))
        self.line(white, 2, (1151, 1051), (1346, 1051))
        self.dial(1249, 1051, 87, -54, 54, 9, white)
        self.polygon(white, (1249, 968), (1242, 980), (1256, 980))
        for y, width in ((994, 29), (1007, 13), (1020, 38), (1033, 13), (1065, 13)):
            self.line(white, 2, (1249-width, y), (1249+width, y))
        for x, sign in ((1142, -1), (1355, 1)):
            self.box("#233544", min(x, x+sign*37), 958, 37, 161, 2)
            for y in range(965, 1080, 9):
                self.line(white, 1, (x, y), (x+sign*(13 if y % 2 else 6), y))
            self.line("#13171d", 7, (1249+sign*78, 1051), (1249+sign*43, 1051), (1249+sign*43, 1061))
        self.box("#ffe469", 1245, 1047, 8, 8)

    def panel(self):
        self.wiper()
        cap = [(0, 802), (324, 813), (458, 827), (1240, 819), (1490, 799),
               (1580, 803), (1700, 830), (1920, 768)]
        for offset, color in ((-6, self.edge), (0, self.trim), (8, self.enamel),
                              (36, self.edge), (40, "#0b1119"), (82, self.enamel)):
            self.polygon(color, (0, 1080), *((x, y+offset) for x, y in cap), (1920, 1080))
        self.line(self.edge, 4, (14, 839), (349, 853), (547, 862), (1150, 854), (1555, 835))
        for x in (40, 296, 543, 912, 1277, 1538):
            self.bolt(x, 850 if x < 1300 else 831)
        self.mode_panel()
        self.displays()
        self.box("#0a0f14", 1467, 888, 158, 208, 8)
        self.box(self.trim, 1474, 895, 142, 194, 5)
        for x, color in ((1490, self.lamp), (1550, self.letter)):
            self.box("#11151d", x, 913, 51, 36, 4)
            self.box(color, x+9, 924, 33, 3)
            self.box(color, x+12, 932, 27, 3)
        self.knob(1545, 1015, 37, -.56)
        self.polygon(self.trim, (1640, 911), (1920, 835), (1920, 1080), (1640, 1080))
        for i in range(11):
            x = 1680 + i*17
            y = 960 - i*4
            self.line("#0a1119", 9, (x, y), (x+4, y+76))
            self.line(self.edge, 2, (x+6, y), (x+10, y+76))


def cockpit(size: tuple[int, int], night: bool) -> Image.Image:
    """Return a straight-alpha PIL overlay, with no background baked in."""
    canvas = _Glass(size, night)
    canvas.glazing()
    canvas.panel()
    return canvas.image


@lru_cache(maxsize=1)
def relief_image(region: bool) -> Image.Image:
    """One read-only public raster shared with the scene, never a flight fix."""
    name = "north-america-relief.jpg" if region else "world-relief.jpg"
    with Image.open(ASSETS / name) as raster:
        return raster.convert("RGB")


def _relief_patch(lon, lat, dx, dy, size):
    regional = -130 <= lon-dx and lon+dx <= -60 and 14 <= lat-dy and lat+dy <= 58
    raster = relief_image(regional)
    west, north, width, height = (-130, 58, 70, 44) if regional else (-180, 90, 360, 180)
    x, y = raster.width/width, raster.height/height
    left, top = (lon-dx-west)*x, (north-lat-dy)*y
    right, bottom = left+2*dx*x, top+2*dy*y
    if left < 0 or right > raster.width:
        # Stitch a small strip of either side of the date line without ever
        # wrapping the whole world image or changing the map centre.
        x0, y0 = floor(left), floor(top)
        strip = Image.new("RGB", (ceil(right)-x0, ceil(bottom)-y0))
        start = x0 % raster.width
        seam = raster.width-start
        strip.paste(raster.crop((start, y0, raster.width, ceil(bottom))))
        strip.paste(raster.crop((0, y0, strip.width-seam, ceil(bottom))), (seam, 0))
        left, top, right, bottom = left-x0, top-y0, right-x0, bottom-y0
        raster = strip
    return raster.transform((size, size), Image.Transform.EXTENT, (left, top, right, bottom),
                            resample=Image.Resampling.BICUBIC, fillcolor=(17, 30, 48))


def _night_chart(patch):
    """Preserve shaded relief and trace even narrow river channels in aqua."""
    blue = ImageChops.subtract(patch.getchannel("B"), patch.getchannel("R"), offset=128)
    water = blue.point(lambda value: (value-129)*9)
    shade = patch.convert("L")
    land = ImageOps.colorize(shade, (12, 27, 42), (112, 143, 116), (40, 80, 81),
                             blackpoint=106, midpoint=209, whitepoint=255)
    sea = ImageOps.colorize(shade, (2, 14, 39), (15, 86, 112), blackpoint=130, whitepoint=202)
    chart = Image.composite(sea, land, water)
    coast = ImageChops.subtract(water, water.filter(ImageFilter.MinFilter(5)))
    chart.paste((94, 222, 226), mask=coast)
    return chart


def cruise_disk(scene, diameter: int, *, sight=None) -> Image.Image:
    """North up. Zoom on the postcard subject without moving the fix."""
    if not 1 <= diameter <= 1024:
        raise ValueError("Cruise inset is limited to 1024 pixels")
    target = (sight.lon, sight.lat, sight.miles) if sight else None
    return _disk(scene["longitude"], scene["latitude"], scene.get("heading_degrees"), diameter, target).copy()


@lru_cache(maxsize=2)
def _disk(lon, lat, heading, diameter, target):
    # Keep the wide view and the postcard zoom in memory between fixes.
    radius = max(24., target[2]*1.6) if target else 185.
    dy = radius/69.1
    dx = dy/max(.1, cos(radians(lat)))
    size = min(1024, diameter*2)
    r = (size-1)/2
    patch = _relief_patch(lon, lat, dx, dy, size)
    chart = _night_chart(patch)
    draw = ImageDraw.Draw(chart, "RGBA")
    world = _world()
    for line in world["states"] if world else ():
        points = [((1+((x-lon+180) % 360-180)/dx)*r, (1+(lat-y)/dy)*r) for x, y in line]
        for a, b in zip(points, points[1:]):
            if abs(a[0]-b[0]) < 180*r/dx:
                draw.line((a, b), fill=(201, 239, 240, 114), width=max(1, round(.008*r)))

    ink = (3, 15, 30)
    aqua = (112, 245, 232)
    amber = (255, 204, 113)

    def ring(radius, fill, color=None, width=.01):
        d = radius*r
        draw.ellipse((r-d, r-d, r+d, r+d), fill=fill, outline=color, width=max(1, round(width*r)))

    def point(theta, radius, offset=0):
        return (r*(1+sin(theta)*radius+cos(theta)*offset),
                r*(1-cos(theta)*radius+sin(theta)*offset))

    ring(1., None, ink, .081)
    ring(.985, None, (112, 185, 203), .009)
    ring(.923, None, (133, 211, 223, 119))
    ring(.55, None, (206, 242, 244, 72), .005)
    for degree in range(0, 360, 5):
        major = degree % 30 == 0
        theta = radians(degree)
        draw.line((point(theta, .966), point(theta, .93 if major else .951)),
                  fill=aqua if major else (101, 142, 166), width=max(1, round(r*(.014 if major else .006))))
    draw.text(point(0, .815), "N", font=ImageFont.load_default(size=max(8, round(.118*r))),
              anchor="mm", fill=aqua, stroke_width=max(1, round(.012*r)), stroke_fill=ink)
    if target:
        # Same north-up projection and dateline wrapping as the chart.
        x = r*(1+((target[0]-lon+180) % 360-180)/dx)
        y = r*(1+(lat-target[1])/dy)
        if target[2] < .23*radius:
            ring(.195, None, aqua, .025)
        else:
            width = max(1, round(.022*r))
            draw.line((r,r,x,y), fill=ink, width=width*2)
            draw.line((r,r,x,y), fill=aqua, width=width)
            for scale, color in ((.094, ink), (.067, aqua), (.039, ink)):
                d = scale*r
                draw.ellipse((x-d, y-d, x+d, y+d), fill=color)
    ring(.154, (*ink, 136), (192, 236, 242, 140), .007)
    if heading is None:
        ring(.067, amber, ink, .012)
    else:
        angle = radians(heading)
        for factor, color in ((1.22, ink), (1., amber)):
            draw.polygon([point(angle, a*factor, b*factor)
                          for a, b in ((.125, 0), (-.091, .082), (-.051, 0), (-.091, -.082))], fill=color)

    matte = Image.new("L", chart.size)
    ImageDraw.Draw(matte).ellipse((0, 0, size-1, size-1), fill=255)
    chart.putalpha(matte)
    return chart.resize((diameter, diameter), Image.Resampling.LANCZOS)
