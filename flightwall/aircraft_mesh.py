"""Original 737-800 and 737-900ER illustrations for the flight scene.

Local metres, right-handed: starboard +X, sky +Y, nose -Z. Each independent
triangle carries position, normal and sRGB in that order. Bake once per GL
context. Overall dimensions and station positions guided by Boeing
D6-58325-7, sections 2.2.5 and 2.2.8. All panels are original geometry.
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
# Difference in wheelbases (17.17 - 15.60 m) and the balance of the
# length difference (42.10 - 39.47 m) in the aft cabin.
FORWARD_PLUG = 1.57
_AFT_PLUG = 1.06
_FAN_CENTER = (4.67, -1.91, -6.27)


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
    (7., 1.88, 1.985, 0.), (10., 1.88, 1.96, .025),
    (11.7, 1.85, 1.81, .175), (12.65, 1.79, 1.70, .285),
    (13.9, 1.624, 1.546, .439), (15., 1.423, 1.353, .632),
    (16.6, 1.121, 1.091, .894), (18.1, .708, .84, 1.145),
    (19.47, .354, .584, 1.459), (19.61, .293, .464, 1.585),
)


def _trim(points, distance):
    """Cut a panel against a paint boundary, retaining smooth normals."""
    result = []
    for last, point in zip(points[-1:]+points[:-1], points):
        u, v = distance(last), distance(point)
        if u*v < 0:
            result.append(tuple(k+u/(u-v)*(l-k) for k, l in zip(last, point)))
        if v >= 0:
            result.append(point)
    return result


def _belly(out, quad):
    # A continuous paint edge sweeps up the tailcone. Slice across each
    # station instead of jumping from one radial band to the next.
    def waterline(p):
        return p[1]+.938-.103*max(0., p[2]-10.)
    for sign, rgb in ((1., _WHITE), (-1., _NAVY)):
        patch = _trim(quad, lambda p: sign*waterline(p))
        if len(patch) >= 3:
            a, *rest = [_vertex(p[:3], _unit(p[3:6]), rgb) for p in patch]
            for b, c in zip(rest, rest[1:]):
                out.extend((a, b, c))


def _skin(out, sections, offset, color=None, sides=48, flat=False):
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
            panel = (front[j], front[k], back[k], back[j])
            if color is None:
                _belly(out, [point+normal for point, normal in panel])
            else:
                rgb = color(i)
                a, b, c, d = (_vertex(*p, rgb) for p in panel)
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


def _windows(short):
    exits = (-2.92, -1.91) if short else (-2.92, -1.91, 9.19)
    for j in range(55):
        z = -15.05+j*.505
        if short and j in (15, 16, 17, 45, 46):
            continue
        if min(abs(z-door) for door in exits) < .48:
            continue
        yield z


def _cabin(out, sign, short):
    _lettering(out, sign)
    for z in _windows(short):
        _hatch(out, sign, _SILVER, z, .272, .288, .402, .009)
        _hatch(out, sign, _GLASS, z, .272, .242, .35, .019)
        _hatch(out, sign, (.31, .435, .576), z, .37, .176, .069, .029, .032)
    for z, height, width in ((-16.08, 1.82, .92), (-2.92, 1.08, .71),
                              (-1.91, 1.08, .71), (9.19, 1.63, .79), (13.43, 1.82, .91)):
        if short and z == 9.19:
            continue
        mid = .91-height/2
        if z > 13:
            mid += .32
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
    """Separate dorsal fairing, swept vertical stabilizer, hinge and rudder."""
    side = (sign, 0, 0)
    # Waterline, leading edge, trailing edge, half-thickness. The leading
    # edge rounds into the cap. The rudder's trailing edge has one sweep.
    rows = ((1.84, 13.15, 18.50, .343), (2.23, 13.44, 18.59, .334),
            (3.48, 14.38, 18.87, .30), (4.3, 14.99, 19.05, .27),
            (6.5, 16.64, 19.56, .19), (8.52, 18.15, 20.02, .118),
            (8.78, 18.39, 20.08, .104), (8.97, 18.68, 20.12, .093),
            (9.06, 18.99, 20.14, .088), (9.1, 19.34, 20.15, .079))

    def position(row, t, thickness):
        y, lead, aft, width = row
        return sign*width*thickness, y, lead+t*(aft-lead)

    # Intersect the two painted ribbons with each individual surface in
    # side elevation so neither paint nor leading edge cross the rudder gap.
    marks = (
        (_SCARLET, ((14.11, 3.10), (17.82, 8.08), (20.08, 6.25))),
        (_RUBY, ((14.11, 3.10), (20.08, 6.25), (20.08, 4.9))),
        (_SCARLET, ((13.89, 2.85), (20., 4.51), (20., 2.92))),
        (_RUBY, ((13.89, 2.85), (20., 2.92), (20., 1.11))))
    profile = ((0., 0.), (.021, .37), (.067, .70), (.21, .94), (.32, 1.),
               (.676, .622), (.687, .576), (.697, .617), (.986, .055), (1., .024))
    for row, nxt in zip(rows, rows[1:]):
        for i, (a, b) in enumerate(zip(profile, profile[1:])):
            hinge = i in (5, 6) and row[0] < 8.78
            skin = [position(row, *a), position(row, *b), position(nxt, *b), position(nxt, *a)]
            _panel(out, _DARK if hinge else _SILVER if i == 0 else _NAVY, side, *skin)
            if hinge or row[0] >= 8.52 or i == 0:
                continue
            for color, path in marks:
                patch = skin
                for (z1, y1), (z2, y2) in zip(path, path[1:]+path[:1]):
                    def offset(p):
                        return (p[2]-z1)*(y2-y1) - (p[1]-y1)*(z2-z1)
                    patch = _trim(patch, offset)
                if len(patch) >= 3:
                    _panel(out, color, side, *((x+.014*sign, y, z) for x, y, z in patch))
        _panel(out, _NAVY, (0, 0, 1), position(row, *profile[-1]), position(nxt, *profile[-1]),
               position(nxt, 1, 0), position(row, 1, 0))
    _panel(out, _NAVY, _UP, *(position(rows[-1], *p) for p in profile), position(rows[-1], 1., 0))
    # Shallow white dorsal extension blends into the upper fuselage.
    fillet = ((10.38, 1.96, .045), (12., 2.51, .14), (13.98, 3.22, .15),
              (14.57, 3.43, .23))
    for (a, b, c), (end, h, w) in zip(fillet, fillet[1:]):
        _panel(out, _WHITE, side, (sign*c, 1.90, a), (0, b, a),
               (0, h, end), (sign*w, 1.90, end))


def _foil(out, a, b, sign, profile):
    """Loft a closed section. The third field colors the following facet."""
    def point(row, t, camber, _):
        x, y, z, chord, thickness = row
        return sign*x, y+camber*thickness, z+t*chord
    for p, q in zip(profile, profile[1:]+profile[:1]):
        _panel(out, p[2], (0, q[0]-p[0], p[1]-q[1]),
               point(a, *p), point(b, *p), point(b, *q), point(a, *q))
    for section, normal in ((a, -sign), (b, sign)):
        _panel(out, _STEEL, (normal, 0, 0), *(point(section, *p) for p in profile))


def _tailplane(out, sign):
    stations = ((.41, .98, 14.90, 3.86, .205), (6.39, 1.924, 19.18, 1.63, .10),
                (6.76, 1.99, 19.52, 1.4, .09), (7., 2.04, 19.86, 1.14, .083),
                (7.175, 2.08, 20.3, .75, .07))
    profile = ((0, 0, _SILVER), (.04, .61, _WHITE), (.31, 1., _WHITE), (.70, .56, _STEEL),
               (.719, .496, _WHITE), (1., 0, _SILVER), (.719, -.40, _STEEL),
               (.70, -.413, _SILVER), (.31, -.71, _SILVER), (.04, -.37, _SILVER))
    for a, b in zip(stations, stations[1:]):
        _foil(out, a, b, sign, profile)


# Each section gives span station, dihedral, leading edge, chord and
# half-depth. The trailing edge stays straight inboard of the break.
_WING = ((1.26, -1.13, -4.84, 6.81, .52), (2.14, -1.06, -4.25, 6.22, .475),
         (4.22, -.88, -2.82, 4.79, .37), (5.64, -.73, -1.90, 3.87, .32),
         (7.2, -.56, -1.083, 3.50, .26), (9.25, -.305, 0., 3., .226),
         (11.14, -.07, 1., 2.55, .185), (12.18, .069, 1.55, 2.30, .158),
         (14.62, .372, 2.84, 1.71, .129), (16.02, .558, 3.58, 1.37, .092),
         (16.59, .64, 3.88, 1.25, .078))


def _wing(parts, sign):
    out = parts["body"]
    aluminum = (.877, .892, .93)
    mid = (.695, .735, .793)
    fixed = ((.15, .84, aluminum), (.32, 1., aluminum), (.538, .828, _STEEL),
             (.55, .815, mid), (.685, .644, _STEEL), (.699, .60, _DARK),
             (.7, -.33, mid), (.29, -.59, mid), (.15, -.55, _DARK))
    nose = ((0, 0, _SILVER), (.032, .56, _SILVER), (.139, .837, _STEEL),
            (.15, .84, _DARK), (.15, -.55, mid), (.041, -.373, _SILVER))
    trailing = ((.70, .59, aluminum), (.86, .28, _STEEL), (.87, .266, aluminum),
                (1., 0, mid), (.7, -.33, _DARK))
    aileron = ((.704, .48, _STEEL), (.732, .6, _SILVER), (.956, .17, _WHITE),
               (1., 0, mid), (.704, -.31, _DARK))
    # Fowler flaps move aft and down, exposing the secondary leaf and the
    # slot ahead of it. The leading-edge slats travel forward and down.
    main_flap = ((.709, .023, _SILVER), (.764, .049, aluminum), (.94, -1.024, _STEEL),
                 (.912, -1.2, mid), (.732, -.44, _DARK))
    aft_flap = ((.92, -1.346, aluminum), (.96, -1.30, aluminum), (1.076, -2.39, _SILVER),
                (.969, -1.65, _STEEL), (.924, -1.57, _DARK))
    departure = ((.705, .298, aluminum), (.764, .337, aluminum), (.939, -.174, _STEEL),
                 (.953, -.27, aluminum), (1.044, -.586, _SILVER), (.74, -.25, _DARK))
    slat = ((-.06, -.86, _SILVER), (-.036, -.19, _SILVER), (.067, .59, _SILVER),
            (.123, .705, _DARK), (.012, -.385, mid), (-.045, -1.11, _SILVER))
    for a, b in zip(_WING, _WING[1:]):
        flapped = 2.14 <= a[0] < 12.18
        slatted = 5.64 <= a[0] < 16.02
        _foil(out, a, b, sign, fixed)
        if flapped:
            _foil(parts["stowed"], a, b, sign, trailing)
            _foil(parts["departure"], a, b, sign, departure)
            _foil(parts["flaps"], a, b, sign, main_flap)
            _foil(parts["flaps"], a, b, sign, aft_flap)
        else:
            _foil(out, a, b, sign, aileron if 12.18 <= a[0] < 16.02 else trailing)
        if slatted:
            _foil(parts["stowed"], a, b, sign, nose)
            _foil(parts["slats"], a, b, sign, slat)
            for row, offset in ((a, .135), (b, -.135)):
                x, y, z, chord, h = row
                p = sign*(x+offset)
                _rod(parts["slats"], _STEEL, (p, y, z+.17*chord), (p, y-.19*h, z+.03*chord), .035, sides=5)
        else:
            _foil(out, a, b, sign, nose)
        # Panel divisions make the spoiler, slat segments and outer
        # ailerons readable from the orbit even with oblique lighting.
        for group, start, end in ((out, .54, .69), (parts["stowed"] if slatted else out, .025, .139),
                                  (parts["stowed"] if flapped else out, .70, 1.)):
            def surface(t, delta):
                x, y, z, chord, h = a
                v = (.54 + (t-.025)*2.75 if t < .14 else
                     .83 - (t-.54)*1.26 if t < .7 else .60*(1.-t)/.30)
                return sign*(x+delta), y+v*h+.014, z+t*chord
            _panel(group, _STEEL, _UP, surface(start, 0), surface(start, .042),
                   surface(end, .042), surface(end, 0))

    # Boat-tail fairings under the flap tracks, with a metallic actuator
    # exposed only when the high-lift assembly is extended.
    for x, y, z, length in ((3.08, -1.27, 1.94, 1.77), (6.22, -.926, 2.12, 1.59),
                            (9.07, -.584, 2.89, 1.35), (11.93, -.177, 3.79, 1.23)):
        pos = sign*x
        _rod(out, _SILVER, (pos, y, z-length*.84), (pos, y-.07, z-.21), .10, .164)
        for mode, drop in (("stowed", .066), ("departure", .16), ("flaps", .392)):
            _rod(parts[mode], _WHITE, (pos, y-.07, z-.21),
                 (pos, y-drop*length, z+length*.32), .164, .032)

    # Split scimitar winglets. The tip blades sweep aft instead of ending
    # in a rectangular cap. A thin metallic edge closes both surfaces.
    upper = ((16.56, .637, 3.86, 1.28), (16.926, .73, 4.16, 1.14),
             (17.16, .97, 4.45, 1.002), (17.62, 2.41, 5.31, .685),
             (17.82, 3.036, 5.714, .524), (17.903, 3.237, 6.246, .172),
             (17.941, 3.225, 6.50, .036))
    lower = ((17.12, .971, 4.69, .78), (17.40, .55, 5.069, .624),
             (17.797, -.104, 5.79, .446), (17.913, -.176, 6.30, .041))
    for blade in (upper, lower):
        for i, (a, b) in enumerate(zip(blade, blade[1:])):
            def w(row, t, face):
                x, y, z, width = row
                return sign*(x+.031*face*width), y, z+width*t
            for face in (-1, 1):
                _panel(out, _SCARLET if i == len(blade)-2 else _NAVY, (sign*face, 0, 0),
                       w(a, 0, face), w(a, 1, face), w(b, 1, face), w(b, 0, face))
            for t, color in ((0, _SILVER), (1, _BLUE)):
                _panel(out, color, (0, 0, 2*t-1), w(a, t, 1), w(b, t, 1), w(b, t, -1), w(a, t, -1))
    # Split forward and aft lenses so the steady color stays visible in
    # profile and never disappears behind the flashing white tip light.
    x = sign*16.96
    nav = parts["red" if sign < 0 else "green"]
    color = (1., .035, .02) if sign < 0 else (.015, 1., .235)
    _rod(nav, color, (x, .755, 4.01), (x, .755, 4.36), .148, .16)
    _rod(nav, _WHITE, (x, .755, 4.003), (x, .755, 4.014), .055)
    _rod(parts["strobe"], _WHITE, (x, .755, 5.11), (x, .755, 5.44), .16, .18)
    _rod(parts["landing"], (1., .948, .797), (sign*2.63, -.97, -4.063), (sign*2.63, -.97, -3.79), .15)


def _nacelle(out, x, y):
    stations = ((-5.97, 1.136), (-5.39, 1.143), (-4.22, 1.062), (-4.17, 1.063),
                (-3.73, 1.007), (-3.10, .863), (-2.97, .81))
    _skin(out, [(z, r, r, y) for z, r in stations], x,
          lambda i: _STEEL if i in (2, 5) else _BLUE, flat=True)
    def hub(z):
        return x, y, z
    _rod(out, _STEEL, hub(-3.17), hub(-2.23), .69, .52, 24)
    _rod(out, _BLACK, hub(-2.29), hub(-2.18), .49, .46, 24)
    _rod(out, _STEEL, hub(-2.27), hub(-1.53), .34, .054, 18)
    # A rolled inlet connects the flat chin to a circular duct. Recess the
    # rotor behind the lip so the near side occludes it in profile.
    _rod(out, _BLACK, hub(-6.01), hub(-5.98), .882, sides=48)
    rim = ((-5.97, 1.136, 1., _BLUE), (-6.31, 1.081, 1., _SILVER),
           (-6.48, 1.014, .78, _WHITE), (-6.523, .933, .42, _SILVER),
           (-6.493, .865, .07, _STEEL), (-6.41, .851, 0., _DARK),
           (-6.0, .873, 0., _BLACK))
    def lip(row, k):
        z, r, flat, _ = row
        c, s = cos(tau*k/48), sin(tau*k/48)
        return x+r*c, y+r*(s-.69*flat*min(0., s+.78)), z
    for j in range(48):
        for a, b in zip(rim, rim[1:]):
            dr, dz = b[1]-a[1], b[0]-a[0]
            normal = -dz*cos(tau*j/48), -dz*sin(tau*j/48), dr
            _panel(out, a[3], normal, lip(a, j), lip(a, j+1), lip(b, j+1), lip(b, j))
    # Sculpted pylon rises from the rear of the nacelle into the wing.
    for side in (-1, 1):
        p = x+side*.177
        _panel(out, _SILVER, (side, 0, 0), (p, -.896, -5.42), (p, -.476, -3.50),
               (p, -.67, -.52), (p, -1.40, -2.4), (p, -1.37, -5.12))
    _panel(out, _WHITE, _UP, (x-.177, -.896, -5.42), (x+.177, -.896, -5.42),
           (x+.177, -.476, -3.50), (x-.177, -.476, -3.50))


def _rotor():
    """One local mesh shared by both engines, spinning about the Z axis."""
    out = []
    front = (0., 0., -1.)
    # Twist and sweep each blade from its broad root to a thinner tip.
    # The polished leading edge picks up a moving highlight as it turns.
    radii = (.21, .355, .535, .70, .83)
    for j in range(22):
        def blade(r, chord):
            fraction = (r-.21)/.62
            angle = tau*(j+.72*fraction**2+chord*(.93-.21*fraction))/22
            return r*cos(angle), r*sin(angle), (chord-.35)*(.128-.061*fraction)
        for r, tip in zip(radii, radii[1:]):
            for a, b, color in ((0., .106, _SILVER), (.106, .54, _STEEL), (.54, 1., _DARK)):
                _panel(out, color, front, blade(r, a), blade(r, b), blade(tip, b), blade(tip, a))
    _rod(out, _BLACK, (0., 0., .06), (0., 0., -.195), .26, .056, 36)
    # White paint follows the cone all the way to the spinner's nose.
    def spiral(t, edge):
        r = .056+.172*t+edge*(.016+.015*t)
        angle = 1.24*tau*t
        return r*cos(angle), r*sin(angle), -.202+1.25*max(0., r-.056)
    for j in range(56):
        a, b = j/56, (j+1)/56
        _panel(out, _WHITE, front, spiral(a, -1), spiral(a, 1), spiral(b, 1), spiral(b, -1))
    _rod(out, _WHITE, (0., 0., -.209), (0., 0., -.193), .051, sides=16)
    return out


def _undercarriage(out):
    for x, z, radius in ((-2.86, .21, .555), (2.86, .21, .555), (0, -16.96, .372)):
        y = -3.45+radius
        h = -1.14 if x else -1.84
        _rod(out, _SILVER, (x, h, z), (x, y, z), .14, .096)
        _rod(out, _STEEL, (x, h, z), (x, y+.46, z), .177, .155)
        _rod(out, _STEEL, (x*.60, h-.208, z-.95), (x, y+.27, z), .074)
        if x:
            sign = 1 if x > 0 else -1
            outer = x+sign*.218
            _panel(out, _SILVER, (sign, 0, 0), (outer, -1.2, z-.36), (outer, -1.2, z+.42),
                   (outer, -2.26, z+.16), (outer, -2.24, z-.197))
        else:
            for sign in (-1, 1):
                edge = sign*.256
                _panel(out, _NAVY, (sign, 0, 0), (edge, -1.865, z-.73), (edge, -1.89, z+.25),
                       (edge, -2.25, z+.21), (edge, -2.19, z-.66))
        _rod(out, _SILVER, (x-radius*.87, y, z), (x+radius*.87, y, z), radius*.18)
        for side in (-1, 1):
            def axle(t):
                return x+side*t*radius, y, z
            _rod(out, _BLACK, axle(.27), axle(.97), radius, sides=24)
            _rod(out, _STEEL, axle(.954), axle(1.01), radius*.59, sides=20)
            _rod(out, _SILVER, axle(1.), axle(1.049), radius*.43, sides=18)
            _rod(out, _DARK, axle(1.04), axle(1.072), radius*.195)


def _shorten(vertices):
    # Remove straight cabin sections between windows. Keep cockpit,
    # tail, doors, windows, overwing exits and gear at original scale.
    for i, (x, y, z, *attributes) in enumerate(vertices):
        if z < -7.5 or z > 7.5:
            vertices[i] = (x, y, z + (FORWARD_PLUG if z < 0 else -_AFT_PLUG), *attributes)


_HOLIDAY_COLORS = ((1., .023, .047), (1., .55, .019), (.008, .922, .235),
                   (.015, .412, 1.), (.89, .071, .64))
_HOLIDAY_GROUPS = tuple(f"holiday_{j}" for j in range(12))
_FAN_RATES = {"gate_in": .31, "gate_out": .31, "taxi_in": 1.66, "taxi_out": 1.66,
              "rollout": 2.35}


def moving_parts(variant):
    """Bake a reusable fan and paired runs of lights for each side of the jet."""
    short = variant == "B738"
    groups = [[] for _ in _HOLIDAY_GROUPS]
    windows = tuple(_windows(short))
    for j, z in enumerate(windows):
        group = groups[j*len(groups)//len(windows)]
        color = _HOLIDAY_COLORS[j % len(_HOLIDAY_COLORS)]
        for sign in (-1, 1):
            # Light the glass inside its existing metallic seal. A small
            # glint at the crown keeps the windows distinct in close-ups.
            _hatch(group, sign, color, z, .272, .232, .339, .043)
            _hatch(group, sign, _WHITE, z, .376, .105, .042, .052, .019)
    if short:
        for group in groups:
            _shorten(group)

    # Follow the wing's sweep and dihedral out to the last slat. Keep the
    # tips clear for the separate red and green navigation lights.
    wing = _WING[1:-1]
    wing_groups = groups[-(len(wing)-1):]
    for j, (group, a, b) in enumerate(zip(wing_groups, wing, wing[1:])):
        for k in range(3):
            t = (k+.5)/3
            x, y, z, chord, h = (u+t*(v-u) for u, v in zip(a, b))
            color = _HOLIDAY_COLORS[(3*j+k) % len(_HOLIDAY_COLORS)]
            for sign in (-1, 1):
                p = sign*x, y+.77*h, z+.17*chord
                neck = p[0], p[1]+.123, p[2]
                _rod(group, color, p, neck, .116, .108, 8)
                _rod(group, color, neck, (p[0], p[1]+.182, p[2]), .108, .044, 8)
    return {"fan": _rotor(), **dict(zip(_HOLIDAY_GROUPS, groups))}


def motion_poses(variant, elapsed, phase, night, holiday_progress):
    """Yield mesh, local translation, Z rotation (radians) and emission.

    The variant changes the baked window positions only. Speeds are for
    legible animation at TV frame rates, independent of actual engine data.
    """
    rate = _FAN_RATES.get(phase, 3.32)
    x, y, z = _FAN_CENTER
    for sign in (-1, 1):
        angle = (rate*elapsed + sign*.84) % tau
        yield "fan", (sign*x, y, z), angle, .37 if night else .07
    for j, name in enumerate(_HOLIDAY_GROUPS):
        if holiday_progress*len(_HOLIDAY_GROUPS) <= j:
            break
        glow = (1.08 if night else .63) + .115*sin(2.1*elapsed-j*.73)
        yield name, (0., 0., 0.), 0., glow


def aircraft_parts(aircraft_type="B739", *, moving=False) -> dict[str, list[tuple[float, ...]]]:
    """Build once. Omit the baked rotors when drawing the moving parts."""
    batches = {name: [] for name in ("body", "gear", "stowed", "flaps", "departure", "slats", "red", "green",
                                      "beacon", "strobe", "landing")}
    body = batches["body"]
    short = aircraft_type == "B738"
    _skin(body, _BODY, 0., sides=72)
    _rod(body, _STEEL, (0, 1.56, 19.48), (0, 1.56, 19.68), .294, .249, 24)
    _rod(body, _BLACK, (0, 1.56, 19.68), (0, 1.56, 19.70), .202, .202, 24)
    for sign in (-1, 1):
        _cabin(body, sign, short)
        _tailplane(body, sign)
        _fin(body, sign)
        _rod(batches["beacon"], (1, .055, .03), (0, sign*1.95, -2.32),
             (0, sign*2.156, -2.32), .173, .128)
    _undercarriage(batches["gear"])
    if short:
        _shorten(body)
        _shorten(batches["gear"])
    rotor = () if moving else _rotor()
    x, y, z = _FAN_CENTER
    for sign in (-1, 1):
        _wing(batches, sign)
        _nacelle(body, sign*x, y)
        body.extend((sign*x+u, y+v, z+w, *attributes) for u, v, w, *attributes in rotor)
    return batches
