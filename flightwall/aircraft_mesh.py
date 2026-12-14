"""Original long narrow-body illustration for the flight scene.

Local metres, right-handed: starboard +X, sky +Y, nose -Z. Each independent
triangle carries position, normal and sRGB in that order. Bake once per GL
context. The gear, flaps and light housings are optional draw batches.
"""
from math import cos, hypot, sin, tau


_WHITE = (.974, .982, 1.)
_NAVY = (.035, .092, .226)
_BLUE = (.055, .146, .307)
_SCARLET = (.95, .048, .141)
_RUBY = (.666, .011, .136)
_GLASS = (.047, .109, .195)
_SILVER = (.768, .817, .862)
_STEEL = (.386, .449, .537)
_DARK = (.105, .129, .181)
_BLACK = (.048, .055, .071)
_UP = (0, 1, 0)
_DOWN = (0, -1, 0)


def _sub(a, b):
    return a[0] - b[0], a[1] - b[1], a[2] - b[2]


def _cross(a, b):
    x, y, z = a
    u, v, w = b
    return y*w-z*v, z*u-x*w, x*v-y*u


def _unit(v):
    size = hypot(*v)
    return v[0]/size, v[1]/size, v[2]/size


def _vertex(position, normal, color):
    return (*position, *normal, *color)


def _panel(out, color, direction, *points):
    """Triangulate a convex panel outward on either mirrored half."""
    a = points[0]
    for b, c in zip(points[1:], points[2:]):
        raw = _cross(_sub(b, a), _sub(c, a))
        if hypot(*raw) < 1e-9:
            continue
        if sum(i*j for i, j in zip(raw, direction)) < 0:
            b, c = c, b
            raw = tuple(-v for v in raw)
        n = _unit(raw)
        out.extend((_vertex(a, n, color), _vertex(b, n, color), _vertex(c, n, color)))


def _rod(out, color, a, b, radius, end=None, sides=10):
    """Struts, axle housings, landing lights and short tapered solids."""
    axis = _unit(_sub(b, a))
    u = _unit(_cross(axis, _UP if abs(axis[1]) < .9 else (1, 0, 0)))
    v = _cross(axis, u)
    end = end if end is not None else radius
    rims = []
    for j in range(sides):
        t = tau*j/sides
        radial = tuple(cos(t)*r + sin(t)*s for r, s in zip(u, v))
        rims.append(tuple(tuple(x + r*d for x, d in zip(p, radial))
                          for p, r in ((a, radius), (b, end))))
    for (p, q), (r, s) in zip(rims, rims[1:] + rims[:1]):
        _panel(out, color, _sub(p, a), p, r, s, q)
        _panel(out, color, _sub(a, b), a, r, p)
        _panel(out, color, axis, b, q, s)


# Longitudinal sections: station, half width, half height, centreline height.
# The low radome rolls up into a distinct raked windshield and a high tailcone.
_BODY = (
    (-21.05, .02, .02, -.44), (-21., .29, .27, -.44),
    (-20.8, .61, .52, -.44), (-20.48, .90, .77, -.421),
    (-20.02, 1.19, 1.02, -.354), (-19.65, 1.36, 1.22, -.246),
    (-19.16, 1.54, 1.53, -.08), (-18.65, 1.69, 1.737, -.02),
    (-18., 1.80, 1.882, 0.), (-17.3, 1.858, 1.955, 0.),
    (-16.35, 1.88, 1.985, 0.), (-12., 1.88, 1.985, 0.),
    (-6., 1.88, 1.985, 0.), (2., 1.88, 1.985, 0.),
    (8., 1.88, 1.985, 0.), (12., 1.88, 1.985, 0.),
    (13.65, 1.875, 1.98, .005), (14.9, 1.83, 1.91, .06),
    (15.8, 1.715, 1.74, .186), (17., 1.48, 1.466, .389),
    (18., 1.224, 1.17, .586), (19., .93, .858, .789),
    (20., .604, .556, .959), (20.74, .343, .304, 1.04),
    (21.05, .224, .207, 1.06),
)


def _skin(out, sections, offset, color, sides=48, flat=False):
    """Smooth elliptical loft along Z. The underwing fans have flat chins."""
    rings = []
    for i, (z, width, height, center) in enumerate(sections):
        ring = []
        before = sections[max(i-1, 0)]
        after = sections[min(i+1, len(sections)-1)]
        for j in range(sides):
            t = tau*j/sides
            c, s = cos(t), sin(t)
            nx, ny = c/width, s/height
            if flat and s < -.78:
                s = -.78 + (s+.78)*.31
                nx *= .31
            nz = (nx*c*(before[1]-after[1]) + ny*(s*(before[2]-after[2]) +
                  before[3]-after[3])) / (after[0]-before[0])
            ring.append(((offset+width*c, center+height*s, z), _unit((nx, ny, nz))))
        rings.append(ring)
    for i, (front, back) in enumerate(zip(rings, rings[1:])):
        for j in range(sides):
            k = (j+1) % sides
            rgb = color(i, sin(tau*(j+.5)/sides))
            a, b, c, d = (_vertex(*p, rgb) for p in (front[j], front[k], back[k], back[j]))
            out.extend((a, b, c, a, c, d))
    for ring, direction in ((rings[0], (0, 0, -1)), (rings[-1], (0, 0, 1))):
        _panel(out, _DARK, direction, *(p for p, _ in ring))


def _section(z):
    for a, b in zip(_BODY, _BODY[1:]):
        if z <= b[0]:
            t = (z-a[0])/(b[0]-a[0])
            return tuple(x+(v-x)*t for x, v in zip(a[1:], b[1:]))
    raise ValueError("Panel is outside the fuselage")


def _side(sign, z, y, margin):
    w, h, c = _section(z)
    return sign*(w*max(0., 1-((y-c)/h)**2)**.5+margin), y, z


def _clip(outline, level, above):
    """Split cabin markings into narrow strips so long strokes hug the hull."""
    kept = []
    for (z, y), (q, r) in zip(outline, outline[1:]+outline[:1]):
        if (y >= level) == above:
            kept.append((z, y))
        if (y >= level) != (r >= level):
            kept.append((z+(q-z)*(level-y)/(r-y), level))
    return kept


def _mark(out, sign, color, outline, margin=.014):
    level = min(y for z, y in outline)
    while outline:
        level += .15
        stripe = _clip(outline, level, False)
        if len(stripe) > 2:
            _panel(out, color, (sign, 0, 0), *(_side(sign, z, y, margin) for z, y in stripe))
        outline = _clip(outline, level, True)


def _hatch(out, sign, color, z, y, w, h, depth, radius=.085):
    # Rounded corners with short bevels and separate trim for the window seals.
    points = [(z+x*(w/2-radius)+radius*cos(t), y+u*(h/2-radius)+radius*sin(t))
              for i, (x, u) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1)))
              for t in (i*tau/4, (i+.5)*tau/4, (i+1)*tau/4)]
    _mark(out, sign, color, points, depth)


def _lettering(out, sign):
    # Write the wordmark left-to-right on both sides. Short strokes conform
    # to the curvature of the cabin roof more closely than one long decal.
    def shape(color, *outline):
        z = -14.72 if sign < 0 else -9.02
        _mark(out, sign, color, [(z-sign*x, .68+.79*y) for x, y in outline], .025)

    shape(_SCARLET, (0, .10), (.56, 1.13), (.56, .43))
    shape(_RUBY, (.56, .43), (.56, 1.13), (1.12, .10))
    shape(_RUBY, (0, .04), (.56, .34), (.56, -.06))
    shape(_SCARLET, (.56, .34), (1.12, .04), (.56, -.06))
    for x, y, w, h in ((1.42, 0, .16, 1), (1.42, 0, .47, .17), (1.42, .83, .47, .17),
                       (1.96, .19, .18, .62), (2.37, 0, .17, 1), (2.37, 0, .62, .17),
                       (2.37, .43, .5, .15), (2.37, .83, .62, .17), (3.21, 0, .17, 1),
                       (3.21, 0, .61, .17), (3.83, .83, .76, .17), (4.12, 0, .18, .95),
                       (4.88, .22, .42, .16)):
        shape(_NAVY, (x, y), (x+w, y), (x+w, y+h), (x, y+h))
    shape(_NAVY, (1.83, .83), (1.89, 1), (2.14, .81), (1.96, .7))
    shape(_NAVY, (1.83, .17), (1.89, 0), (2.14, .19), (1.96, .3))
    shape(_NAVY, (4.60, 0), (5., 1), (5.17, 1), (4.80, 0))
    shape(_NAVY, (5., 1), (5.17, 1), (5.57, 0), (5.37, 0))


def _cabin(out, sign):
    _lettering(out, sign)
    for j in range(59):
        z = -15.05+j*.505
        if min(abs(z-door) for door in (-1.42, -.41, 8.93)) < .48:
            continue
        _hatch(out, sign, _SILVER, z, .272, .288, .402, .009)
        _hatch(out, sign, _GLASS, z, .272, .242, .35, .019)
        _hatch(out, sign, (.31, .435, .576), z, .37, .176, .069, .029, .032)
    for z, height, width in ((-16.2, 1.82, .92), (-1.42, 1.08, .71),
                              (-.41, 1.08, .71), (8.93, 1.63, .79), (15.24, 1.82, .91)):
        mid = .91-height/2
        _hatch(out, sign, _STEEL, z, mid, width, height, .012, .146)
        _hatch(out, sign, _WHITE, z, mid, width-.052, height-.06, .032, .118)
        _hatch(out, sign, _GLASS, z, .34, .18, .21, .066, .083)
        _hatch(out, sign, _SCARLET, z, .746, .206, .06, .071, .023)
        _hatch(out, sign, _STEEL, z-.087, .046, .24, .036, .073, .016)
    # The frontal panes cross the crown of the loft. Sample their arc using
    # transverse distance rather than extending the side glazing over the nose.
    def pane(u, t):
        x = .045 + u*(1.075-.13*t)
        z = -19.97+.57*t+(.431-.133*t)*u
        w, h, c = _section(z)
        return sign*x, c+h*(1-(x/w)**2)**.5+.022, z
    for j in range(8):
        for k in range(3):
            _panel(out, _GLASS, (sign, 1, -1),
                   pane(j/8, k/3), pane((j+1)/8, k/3),
                   pane((j+1)/8, (k+1)/3), pane(j/8, (k+1)/3))
    for outline in (
        [(-19.437, .53), (-18.76, .485), (-18.65, 1.008), (-19.045, 1.06)],
        [(-18.707, .485), (-18.195, .568), (-18.19, .985), (-18.60, 1.008)],
    ):
        _mark(out, sign, _GLASS, outline, .055)


def _fin(out, sign):
    # Convex swept fin with triangular scarlet and wine facets.
    side = (sign, 0, 0)
    def tip(z, y):
        return sign*(.335-.028*y), y, z
    plan = [(9.1, 1.89), (12.18, 2.62), (17.44, 8.98), (19.27, 8.98),
            (19.05, 5.66), (20.21, 1.25), (15.1, 1.2)]
    for a, b in zip(plan, plan[1:]+plan[:1]):
        _panel(out, _NAVY, side, tip(17.55, 3.21), tip(*a), tip(*b))
        _panel(out, _BLUE, (0, b[0]-a[0], a[1]-b[1]),
               tip(*a), tip(*b), (0, b[1], b[0]), (0, a[1], a[0]))
    def band(color, *points):
        _panel(out, color, side, *((x+.014*sign, y, z) for x, y, z in
                                    (tip(z, y) for z, y in points)))
    band(_SCARLET, (12.18, 2.62), (16.28, 7.59), (19.076, 5.59))
    band(_RUBY, (12.18, 2.62), (19.076, 5.59), (19.34, 4.57))
    band(_SCARLET, (12.6, 2.43), (19.37, 4.28), (19.91, 2.51))
    band(_RUBY, (12.6, 2.43), (19.91, 2.51), (20.08, 1.72))


def _wing(parts, sign, stabilizer=False):
    out = parts["body"]
    # Each station defines x, dihedral height, leading edge, chord and camber.
    stations = ((.76, .72, 14.25, 4.89, .24), (7.08, 1.47, 17.93, 1.13, .08)) if stabilizer else (
        (1.15, -1.07, -5.49, 9.07, .51), (4.9, -.86, -3.42, 6.8, .37),
        (6.8, -.66, -2.36, 5.79, .29), (11.3, -.12, .16, 4.23, .203),
        (15.24, .37, 2.36, 2.89, .144), (16.78, .604, 3.22, 2.34, .112))
    for a, b in zip(stations, stations[1:]):
        def at(section, chord, camber):
            x, y, z, width, height = section
            return sign*x, y+camber*height, z+chord*width
        curve = [(0, 0), (.027, .55), (.134, .884), (.148, .91), (.32, 1),
                 (.646, .671), (.66, .646), (.72, .56), (.735, .54), (.99, .066),
                 (1, 0), (.732, -.255), (.29, -.59), (.043, -.40), (0, 0)]
        for i, (p, q) in enumerate(zip(curve, curve[1:])):
            color = (_STEEL if i in (2, 5, 7, 9) else _SILVER if i in (0, 1, 13)
                     else (.877, .892, .93) if i in (3, 8) else (.695, .735, .793))
            _panel(out, color, _UP if i < 10 else _DOWN,
                   at(a, *p), at(b, *p), at(b, *q), at(a, *q))
        if not stabilizer and a[0] < 11:
            left, right = at(a, .84, -.26), at(b, .84, -.26)
            def flap(p, dist):
                return p[0], p[1]-.47*dist, p[2]+dist
            la, rb = flap(left, a[3]*.32), flap(right, b[3]*.32)
            _panel(parts["flaps"], _SILVER, _UP, left, right, rb, la)
            # Separate both faces for renderers that disable culling.
            underside = [(x, y-.063, z) for x, y, z in (left, right, rb, la)]
            _panel(parts["flaps"], _STEEL, _DOWN, *underside)
            _panel(parts["flaps"], _STEEL, (0, 0, 1), rb, la, underside[3], underside[2])
    _panel(out, _STEEL, (sign, 0, 0), *(at(stations[-1], *p) for p in curve[:-1]))
    if stabilizer:
        return
    for x, y, z in ((3.8, -1., 3.2), (6.6, -.76, 3.32), (10.91, -.20, 4.23)):
        _rod(out, _SILVER, (x*sign, y, z-1.9), (x*sign, y-.12, z+.61), .24, .052)
    # Winglet curves out of the lifting surface, gently swept and canted.
    winglet = ((16.7, .59, 3.2, 2.38), (17.16, .77, 3.48, 2.236),
               (17.45, 1.18, 3.96, 1.94), (17.834, 2.99, 5.19, 1.01),
               (17.89, 3.22, 5.49, .72))
    for i, (a, b) in enumerate(zip(winglet, winglet[1:])):
        for face in (-1, 1):
            def w(s, t):
                x, y, z, width = s
                return sign*(x+.047*face), y, z+width*t
            _panel(out, _SCARLET if i == 3 else _BLUE, (sign*face, 0, 0),
                   w(a, 0), w(a, 1), w(b, 1), w(b, 0))
        _panel(out, _SILVER, (0, 0, -1), w(a, 0), w(b, 0),
               (w(b, 0)[0]-sign*.094, b[1], b[2]), (w(a, 0)[0]-sign*.094, a[1], a[2]))
    x = sign*17.04
    _rod(parts["red" if sign < 0 else "green"], (1, .077, .07) if sign < 0 else (.08, 1, .37),
         (x, .73, 3.3), (x, .73, 3.57), .114)
    _rod(parts["strobe"], _WHITE, (x, .73, 5.44), (x, .73, 5.79), .123)
    _rod(parts["landing"], (1., .948, .797), (sign*2.63, -.97, -4.80), (sign*2.63, -.97, -4.54), .185)


def _fan(out, sign):
    x, y = 5.25*sign, -1.91
    stations = ((-6.48, .985), (-6.45, 1.028), (-6.31, 1.081), (-5.97, 1.136),
                (-5.39, 1.143), (-4.22, 1.062), (-4.17, 1.063), (-3.73, 1.007),
                (-3.10, .863), (-2.97, .81))
    _skin(out, [(z, r, r, y) for z, r in stations], x,
          lambda i, s: (_SILVER if i < 2 else _STEEL if i in (5, 8) else _BLUE), flat=True)
    def hub(z):
        return x, y, z
    _rod(out, _STEEL, hub(-3.17), hub(-2.23), .69, .52, 24)
    _rod(out, _BLACK, hub(-2.29), hub(-2.18), .49, .46, 24)
    _rod(out, _STEEL, hub(-2.27), hub(-1.53), .34, .054, 18)
    _rod(out, _SILVER, hub(-6.536), hub(-6.402), .96, .991, 40)
    _rod(out, _BLACK, hub(-6.552), hub(-6.487), .879, .9, 40)
    for j in range(22):
        def blade(t, r):
            angle = tau*(j+t)/22
            return x+cos(angle)*r, y+sin(angle)*r, -6.57
        _panel(out, (.246, .28, .344), (0, 0, -1), blade(0, .17), blade(.71, .85),
               blade(1.26, .845), blade(.63, .17))
    _rod(out, _DARK, hub(-6.574), hub(-6.76), .215, .065, 18)
    _rod(out, _SILVER, hub(-6.755), hub(-6.781), .065, .047)
    # Sculpted pylon rises from the rear of the nacelle into the wing.
    for side in (-1, 1):
        p = x+side*.177
        _panel(out, _SILVER, (side, 0, 0), (p, -.896, -5.42), (p, -.476, -3.50),
               (p, -.67, -.52), (p, -1.40, -2.4), (p, -1.37, -5.12))
    _panel(out, _WHITE, _UP, (x-.177, -.896, -5.42), (x+.177, -.896, -5.42),
           (x+.177, -.476, -3.50), (x-.177, -.476, -3.50))


def _undercarriage(out):
    for x, z, radius in ((-2.94, 1.47, .555), (2.94, 1.47, .555), (0, -15.78, .372)):
        y = -3.45+radius
        h = -1.14 if x else -1.84
        _rod(out, _SILVER, (x, h, z), (x, y, z), .14, .096)
        _rod(out, _STEEL, (x, h, z), (x, y+.46, z), .177, .155)
        _rod(out, _STEEL, (x*.60, h-.208, z-.95), (x, y+.27, z), .074)
        _rod(out, _SILVER, (x-radius*.87, y, z), (x+radius*.87, y, z), radius*.18)
        for side in (-1, 1):
            def axle(t):
                return x+side*t*radius, y, z
            _rod(out, _BLACK, axle(.27), axle(.97), radius, sides=24)
            _rod(out, _STEEL, axle(.954), axle(1.01), radius*.59, sides=20)
            _rod(out, _SILVER, axle(1.), axle(1.049), radius*.43, sides=18)
            _rod(out, _DARK, axle(1.04), axle(1.072), radius*.195)


def aircraft_parts() -> dict[str, list[tuple[float, ...]]]:
    """Build once. Body includes both wings, engines, tail and all cabin trim."""
    batches = {name: [] for name in ("body", "gear", "flaps", "red", "green",
                                      "beacon", "strobe", "landing")}
    body = batches["body"]
    _skin(body, _BODY, 0., lambda i, s: _NAVY if s < -.54 else _WHITE, 72)
    for sign in (-1, 1):
        _cabin(body, sign)
        _wing(batches, sign)
        _wing(batches, sign, True)
        _fin(body, sign)
        _fan(body, sign)
        _rod(batches["beacon"], (1, .055, .03), (0, sign*1.95, -2.32),
             (0, sign*2.096, -2.32), .125, .088)
    _undercarriage(batches["gear"])
    return batches
