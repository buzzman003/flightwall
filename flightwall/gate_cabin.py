"""A small illustrated 737 stage for the gate sequence.

Dimensions in metres from the forward entrance, +Z aft and +Y above the
carpet. The seat banks, travellers and walking cycle are shared mesh instances.
All people and seating progress are fictional. No passenger data or photographs
are inputs to the animation.

Visual references: https://news.delta.com/mediakit/boeing-737
and https://www.delta.com/us/en/aircraft/boeing/737-900er
"""
from math import cos, sin, pi, tau

from .aircraft_mesh import _panel, _rod
from .arrival import GATE_IN_DISPLAY_SECONDS


_INK = (.036, .056, .123)
_NAVY = (.075, .145, .285)
_BLUE = (.125, .265, .49)
_SKY = (.46, .77, 1.)
_WHITE = (.971, .977, .995)
_PEARL = (.756, .805, .87)
_STEEL = (.41, .505, .64)
_RED = (.976, .097, .187)
_GOLD = (1., .732, .247)
_LIGHT = (1., .922, .78)
_UP = (0., 1., 0.)
_FRONT = (0., 0., -1.)
_ORIGIN = (0., 0., 0.)
_FIRST_PITCH = .95
_MAIN_PITCH = .80
_ENTRY = 2.45
_WALK_STEPS = 12
_WAVE_STEPS = 9
_WALK_SPEED = .84
_PILOT = (.738, 0., .162)
_SKIN = (1., .756, .579)


def _box(mesh, color, x, y, z, width, height, depth):
    a, b, c = width/2, height/2, depth/2
    for sign in (-1, 1):
        _panel(mesh, color, (sign, 0, 0),
               *((x+sign*a, y+i*b, z+j*c) for i, j in _CORNERS))
        _panel(mesh, color, (0, sign, 0),
               *((x+i*a, y+sign*b, z+j*c) for i, j in _CORNERS))
        _panel(mesh, color, (0, 0, sign),
               *((x+i*a, y+j*b, z+sign*c) for i, j in _CORNERS))


_CORNERS = ((1, 1), (-1, 1), (-1, -1), (1, -1))


def _front(mesh, color, x, y, z, width, height):
    _panel(mesh, color, _FRONT,
           *((x+i*width/2, y+j*height/2, z) for i, j in _CORNERS))


def _oval(mesh, color, x, y, z, a, b, c, sides=8, steps=5):
    """Smooth normals at the face, hair and shoulders of the little figures."""
    last = None
    for band in range(steps+1):
        lat = pi*(band/steps-.5)
        ring = []
        for i in range(sides):
            t = tau*i/sides
            u, v, w = cos(lat)*cos(t), sin(lat), cos(lat)*sin(t)
            length = ((u/a)**2+(v/b)**2+(w/c)**2)**.5
            ring.append((x+a*u, y+b*v, z+c*w, u/a/length, v/b/length, w/c/length, *color))
        if last:
            for i in range(sides):
                if band > 1:
                    mesh.extend((last[i-1], ring[i-1], last[i]))
                if band < steps:
                    mesh.extend((last[i], ring[i-1], ring[i]))
        last = ring


def _insignia(mesh, x, y, z, size):
    _panel(mesh, _RED, _FRONT, (x-size, y, z), (x, y+size*1.75, z), (x, y+size*.56, z))
    _panel(mesh, (.75, .024, .12), _FRONT,
           (x, y+size*.56, z), (x, y+size*1.75, z), (x+size, y, z))
    _panel(mesh, _RED, _FRONT, (x-size, y-.13*size, z),
           (x, y+.37*size, z), (x+size, y-.13*size, z))


def _shell(mesh, glow, end):
    # Continuous curved liners, two coves of blue light and a warm overhead strip.
    for sign in (-1, 1):
        profile = ((0., 2.21, _WHITE), (.32, 2.19, _PEARL), (.43, 2.15, _SKY),
                   (.53, 2.11, (.35, .59, .97)), (.73, 1.98, _PEARL),
                   (1.41, 1.53, _WHITE), (1.65, 1.49, _PEARL), (1.76, 1.30, _WHITE),
                   (1.76, .55, _PEARL), (1.69, .28, _STEEL), (1.58, 0., _NAVY))
        for (x, y, color), (u, v, _) in zip(profile, profile[1:]):
            _panel(mesh, color, (-sign, -1, 0), (x*sign, y, -2), (u*sign, v, -2),
                   (u*sign, v, end), (x*sign, y, end))
        _box(glow, _LIGHT, .315*sign, 2.179, end/2-1, .036, .013, end+2)
        _box(glow, _SKY, .483*sign, 2.126, end/2-1, .055, .021, end+2)
    for width, height, color in ((3.56, 0., _INK), (.62, .002, _STEEL), (.59, .004, _NAVY)):
        _panel(mesh, color, _UP, (-width/2, height, -2), (width/2, height, -2),
               (width/2, height, end), (-width/2, height, end))
    for s in (-1, 1):
        for x in (.079, .158, .237):
            _panel(mesh, _BLUE, _UP, (s*x, .006, -.3), (s*x, .006, end),
                   (s*(x+.004), .006, end), (s*(x+.004), .006, -.3))
    # The aft galley and the panel behind the pilot.
    _front(mesh, _STEEL, 0., 1.1, end, 3.6, 2.3)
    _front(mesh, _NAVY, 0., 1., end-.01, 1.1, 2.)
    _insignia(mesh, 0., 1.2, end-.02, .21)
    _box(mesh, _NAVY, 1.17, 1.0, .98, 1.28, 2.09, .51)
    _front(mesh, _BLUE, 1.17, 1.3, .72, 1.10, 1.22)
    _insignia(mesh, 1.42, 1.34, .713, .17)
    _box(mesh, _PEARL, 1.17, 1., 1.26, 1.28, 2.09, .065)
    # Lit jet bridge opening, to port.
    _box(mesh, _STEEL, -1.64, .99, .665, .15, 1.98, 1.22)
    _box(mesh, _INK, -1.55, .99, .665, .04, 1.98, 1.11)
    _box(glow, _SKY, -1.525, .91, .665, .04, 1.82, 1.04)
    _box(mesh, _NAVY, -1.49, .44, .665, .04, .88, 1.04)
    for z in (.34, .88):
        _box(mesh, _WHITE, -1.49, 1.35, z, .04, .98, .035)
    _box(mesh, _PEARL, -1.05, 1., 1.35, 1.32, 2., .09)
    _front(mesh, _NAVY, -1.07, 1.49, 1.3, 1.11, .55)
    _insignia(mesh, -1.07, 1.34, 1.295, .15)


def _bin(mesh, pitch, opened):
    """One transverse module with contoured overhead storage and reading lights."""
    for s in (-1, 1):
        # Raised window reveal with a pale sky above a distant apron.
        for x, ry, rz, color in ((1.749, .272, .195, _PEARL), (1.738, .236, .16, _WHITE),
                                  (1.73, .214, .137, _STEEL), (1.724, .2, .124, (.76, .92, 1.))):
            _panel(mesh, color, (-s, 0., 0.),
                   *((s*x, 1.095 + ry*sin(i*pi/8), rz*cos(i*pi/8)) for i in range(16)))
        _box(mesh, _SKY, 1.722*s, 1.167, 0., .008, .11, .201)
        _box(mesh, _PEARL, 1.718*s, .97, 0., .008, .08, .174)
        _box(mesh, _STEEL, 1.709*s, 1.018, 0., .007, .013, .208)
        _box(mesh, _WHITE, 1.714*s, 1.242, 0., .009, .014, .132)
        profile = ((.54, 2.10, _PEARL), (.54, 1.91, _WHITE),
                   (.63, 1.77, _PEARL), (.86, 1.635, _PEARL),
                   (1.31, 1.545, _STEEL), (1.56, 1.535, _WHITE))
        for j, ((x, y, color), (u, v, _)) in enumerate(zip(profile, profile[1:])):
            if opened and j < 3:
                color = _INK
            _panel(mesh, color, (-s, -1., 0.),
                   *((s*w, h, z*(pitch-.011)/2)
                     for w, h, z in ((x, y, -1), (x, y, 1), (u, v, 1), (u, v, -1))))
        if opened:
            for z, color in ((-.19, _BLUE), (.16, (.73, .25, .085))):
                _box(mesh, color, .565*s, 1.91, z, .20, .25, .29)
                _box(mesh, _INK, .46*s, 1.92, z, .025, .036, .14)
            _box(mesh, _WHITE, .459*s, 2.063, 0., .21, .058, pitch-.025)
        else:
            _box(mesh, _STEEL, .538*s, 1.95, 0., .022, .056, .21)
            _box(mesh, _WHITE, .526*s, 1.954, .0, .008, .03, .168)
        _box(mesh, _LIGHT, .827*s, 1.638, 0., .04, .025, pitch-.014)
        _box(mesh, _SKY, 1.49*s, 1.523, 0., .063, .025, pitch-.024)
        for z in (-.16, 0., .16):
            _box(mesh, _INK, .947*s, 1.586, z, .07, .049, .073)
            _box(mesh, _LIGHT, .943*s, 1.56, z, .038, .009, .045)
    _box(mesh, _STEEL, 0., 2.182, 0., .62, .013, .012)


def _seats(first):
    return (.65, 1.284) if first else (.543, 1.008, 1.473)


def _seat_bank(mesh, first):
    width = .548 if first else .417
    for sign in (-1., 1.):
        for column, offset in enumerate(_seats(first)):
            x = sign*offset
            _box(mesh, _STEEL, x, .235, 0., .082, .47, .28)
            _box(mesh, _INK, x, .411, 0., width, .116, .48)
            _box(mesh, _NAVY, x, .482, -.023, width-.02, .074, .465)
            _box(mesh, _NAVY, x, .861, .195, width, .779, .099)
            _box(mesh, _BLUE, x, .879, .136, width-.073, .611, .037)
            _box(mesh, _RED, x, 1.09, .106, width-.058, .012, .026)
            _box(mesh, _NAVY, x, 1.214, .138, width-.036, .208, .142)
            _box(mesh, _BLUE, x, 1.246, .068, width-.096, .115, .021)
            for side in (-1, 1):
                _box(mesh, _NAVY, x+side*(width/2-.041), 1.202, .048, .056, .187, .097)
            _insignia(mesh, x, 1.221, .056, .03)
            for n in range(4):
                _front(mesh, _NAVY, x, .701+.106*n, .116, width-.095, .005)
            _box(mesh, _INK, x+sign*width/2, .68, .022, .066, .056, .45)
            if not column:
                _box(mesh, _STEEL, x-sign*width/2, .539, .044, .085, .265, .362)
                _box(mesh, _INK, x-sign*width/2, .68, .022, .088, .06, .47)
                _box(mesh, _BLUE, x-sign*width/2, .709, .022, .074, .013, .412)


def _pilot(mesh, arms):
    # Friendly proportions. The waving forearm pivots on the near elbow.
    skin, hair = _SKIN, (.235, .126, .084)
    _box(mesh, _INK, 0., .875, 0., .37, .217, .235)
    for s in (-1, 1):
        _rod(mesh, _INK, (s*.086, .86, 0.), (s*.116, .064, .018), .10, .066)
        _box(mesh, _INK, s*.116, .054, -.048, .15, .105, .261)
    _rod(mesh, _WHITE, (0., .959, 0.), (0., 1.418, 0.), .187, .229, 16)
    _rod(mesh, _INK, (0., .942, 0.), (0., .993, 0.), .191, .195, 16)
    _front(mesh, _GOLD, 0., .966, -.197, .064, .036)
    _oval(mesh, _WHITE, 0., 1.403, -.006, .262, .113, .222, 12)
    _rod(mesh, skin, (0., 1.441, 0.), (0., 1.595, 0.), .081, .071)
    for s in (-1, 1):
        _rod(mesh, _WHITE, (s*.192, 1.414, 0.), (s*.285, 1.215, -.041), .097, .074)
        _box(mesh, _NAVY, s*.197, 1.481, -.039, .136, .036, .106)
        for k in range(3):
            _box(mesh, _GOLD, s*(.198+k*.023), 1.484, -.039, .010, .04, .109)
        _panel(mesh, _PEARL, _FRONT, (s*.117, 1.464, -.17), (0., 1.461, -.204),
               (s*.062, 1.371, -.229))
    _panel(mesh, _INK, _FRONT, (-.044, 1.444, -.224), (.044, 1.444, -.224),
           (.026, 1.377, -.238), (-.026, 1.377, -.238))
    _panel(mesh, _NAVY, _FRONT, (-.024, 1.384, -.239), (.024, 1.384, -.239),
           (.049, 1.08, -.213), (0., 1.029, -.211), (-.049, 1.08, -.213))
    # Wing pin, pockets and a small 'BUZZ' badge.
    for s in (-1, 1):
        _front(mesh, _PEARL, s*.131, 1.257, -.19, .105, .11)
        _front(mesh, _WHITE, s*.131, 1.29, -.192, .109, .028)
        _panel(mesh, _GOLD, _FRONT, (.132+s*.064, 1.367, -.212),
               (.132, 1.367, -.212), (.132, 1.337, -.212))
    _oval(mesh, _GOLD, .132, 1.351, -.214, .018, .019, .006)
    _front(mesh, _NAVY, -.129, 1.336, -.211, .128, .046)
    for j, row in enumerate(("110 101 111 111", "101 101 001 001", "110 101 010 010",
                             "101 101 100 100", "110 111 111 111")):
        for i, bit in enumerate(row):
            if bit == "1":
                _front(mesh, _LIGHT, -.129+(7-i)*.007, 1.35-j*.007, -.213, .007, .007)
    _rod(arms, skin, (.278, 1.238, -.041), (.281, 1.012, -.091), .067, .038)
    _oval(arms, skin, .281, .969, -.096, .047, .072, .042)
    _rod(arms, skin, (-.277, 1.243, -.041), (-.325, 1.171, -.092), .067, .058)
    # Short side part, high forehead and moustache. No portrait texture.
    _oval(mesh, skin, 0., 1.663, -.028, .146, .185, .143, 24, 14)
    _oval(mesh, hair, 0., 1.727, .017, .152, .142, .136, 18, 10)
    _oval(mesh, hair, .042, 1.812, -.067, .10, .047, .053, 16)
    _oval(mesh, hair, -.078, 1.799, -.065, .058, .049, .047, 14)
    for s in (-1, 1):
        _oval(mesh, skin, s*.141, 1.648, -.017, .029, .051, .03)
        _oval(mesh, hair, s*.136, 1.714, -.058, .012, .052, .031)
        _oval(mesh, _WHITE, s*.056, 1.659, -.157, .029, .022, .011)
        _oval(mesh, (.202, .113, .073), s*.054, 1.659, -.167, .014, .017, .007)
        _oval(mesh, _INK, s*.053, 1.658, -.174, .008, .012, .003)
        _oval(mesh, _WHITE, s*.054-.005, 1.666, -.176, .004, .004, .002)
        _rod(mesh, hair, (s*.026, 1.701, -.166), (s*.065, 1.709, -.155), .007, .008)
        _rod(mesh, hair, (s*.065, 1.709, -.155), (s*.084, 1.702, -.141), .008, .004)
        _rod(mesh, hair, (s*.006, 1.594, -.167), (s*.058, 1.582, -.151), .014, .009)
        _rod(mesh, (.39, .116, .087), (0., 1.553, -.151), (s*.028, 1.556, -.149), .005)
        _rod(mesh, (.39, .116, .087), (s*.028, 1.556, -.149), (s*.051, 1.568, -.143), .005)
    _oval(mesh, skin, 0., 1.626, -.17, .021, .029, .027)


def _wave(mesh, n):
    skin = _SKIN
    t = .29*(n*2/(_WAVE_STEPS-1)-1)-.21
    def point(distance, side=0., depth=0.):
        return (-.325+sin(t)*distance+cos(t)*side, 1.171+cos(t)*distance-sin(t)*side,
                -.092-distance*.43+depth)
    _rod(mesh, skin, point(0.), point(.261), .058, .036)
    _rod(mesh, _NAVY, point(.199), point(.232), .047)
    _oval(mesh, _GOLD, *point(.22, depth=-.042), .02, .02, .007)
    _oval(mesh, skin, *point(.287), .052, .065, .028)
    for k, length in enumerate((.364, .382, .39, .381)):
        offset = (k-1.5)*.025
        _rod(mesh, skin, point(.31, offset*.76), point(length, offset*1.37), .014, .01, 6)
    _rod(mesh, skin, point(.279, .033), point(.328, .084), .019, .011, 6)


_TRAVELLERS = (
    ((.23, .68, .67), (.63, .365, .253), (.14, .09, .091)),
    ((1., .563, .181), (.98, .751, .624), (.36, .159, .093)),
    ((.49, .42, .86), (.955, .652, .459), (.953, .721, .399)),
    ((.88, .238, .294), (.473, .27, .19), (.14, .089, .073)),
    ((.233, .58, .842), (.95, .807, .701), (.741, .751, .783)),
    ((.242, .51, .414), (.846, .567, .425), (.14, .106, .082)),
)


def _traveller(mesh, style, seated):
    shirt, skin, hair = _TRAVELLERS[style]
    # Body origin at hip. Head details are most visible when facing forward.
    _rod(mesh, shirt, (0., 0., 0.), (0., .469, 0.), .139, .17, 8)
    _oval(mesh, shirt, 0., .442, 0., .194, .093, .134)
    _rod(mesh, skin, (0., .518, 0.), (0., .606, 0.), .064)
    _oval(mesh, skin, 0., .664, -.018, .113, .145, .113, 10, 7)
    _oval(mesh, hair, 0., .751, .003, .121, .082, .113)
    _oval(mesh, hair, .041, .762, -.070, .072, .049, .037)
    if style in (0, 2):
        _oval(mesh, hair, 0., .609, .057, .127, .199, .077)
    if style == 0:
        _oval(mesh, hair, 0., .827, .05, .074, .064, .075)
    for s in (-1, 1):
        _oval(mesh, skin, s*.109, .657, -.018, .017, .035, .018, 6, 4)
        _oval(mesh, _INK, s*.042, .663, -.125, .010, .014, .006, 6, 4)
        _rod(mesh, (.445, .119, .101), (0., .599, -.122), (s*.031, .608, -.117), .004, sides=5)
        _rod(mesh, shirt, (s*.145, .458, 0.), (s*.179, .217, .008), .059, .049, 6)
        hand = (s*.139, .126, -.201) if seated else (s*.194, .004, .052)
        _rod(mesh, skin, (s*.179, .217, .008), hand, .041, .028, 6)
        if seated:
            _rod(mesh, _NAVY, (s*.086, .035, 0.), (s*.09, .021, -.37), .079, .061, 6)
            _rod(mesh, _NAVY, (s*.09, .021, -.37), (s*.09, -.441, -.413), .061, .045, 6)
    if not seated:
        for s in (-1, 1):
            _rod(mesh, _NAVY, (s*.128, .477, .063), (s*.12, .451, -.114), .021, sides=6)
            _rod(mesh, _NAVY, (s*.12, .451, -.114), (s*.141, .106, -.064), .021, sides=6)
            _rod(mesh, _NAVY, (s*.141, .106, -.064), (s*.132, .109, .126), .021, sides=6)
        _box(mesh, _NAVY, 0., .225, .179, .289, .394, .117)
        _box(mesh, shirt, 0., .159, .241, .236, .165, .043)
        _box(mesh, _LIGHT, 0., .193, .265, .049, .028, .008)
        # Roller bag trailing beside the traveller.
        _rod(mesh, _STEEL, (.194, .004, .052), (.19, -.421, .381), .013, sides=6)
        _box(mesh, shirt, .175, -.62, .394, .208, .449, .251)
        _box(mesh, _INK, .175, -.823, .394, .223, .064, .268)


def _stride(mesh, phase):
    for s in (-1, 1):
        # Swing the foot forwards, then plant and straighten in stance.
        lift = max(0., s*sin(phase))
        ankle = (s*.079, .089+.095*lift, s*.239*cos(phase))
        knee = (s*.084, .49+.088*lift, ankle[2]*.5-.128*lift-.025)
        _rod(mesh, _NAVY, (s*.077, .919, 0.), knee, .091, .064, 7)
        _rod(mesh, _NAVY, knee, ankle, .064, .045, 7)
        _box(mesh, _WHITE, ankle[0], ankle[1]-.039, ankle[2]-.044, .117, .09, .239)


def _layout(aircraft_type):
    # Representative arrangements. Tail-specific exceptions are not inferred.
    first = 4 if aircraft_type == "B738" else 5
    main = 24 if aircraft_type == "B738" else 27
    return first, main, _ENTRY + first*_FIRST_PITCH + main*_MAIN_PITCH


def _reverse(mesh):
    """Turn shared walkers around for boarding, rotating both positions and normals."""
    return [(-x, y, -z, -nx, ny, -nz, r, g, b) for x, y, z, nx, ny, nz, r, g, b in mesh]


def _greeting(mesh):
    # Angle towards arriving guests at the forward port door.
    c, s = cos(.4), sin(.4)
    return [(c*x+s*z, y, c*z-s*x, c*nx+s*nz, ny, c*nz-s*nx, r, g, b)
            for x, y, z, nx, ny, nz, r, g, b in mesh]


def parts(aircraft_type):
    """Geometry shared over one animation loop and all occupancy changes."""
    from . import gate_guests
    model = {"cabin_shell": [], "cabin_glow": [], "cabin_pilot": [], "cabin_pilot_arms": []}
    _shell(model["cabin_shell"], model["cabin_glow"], _layout(aircraft_type)[2])
    _pilot(model["cabin_pilot"], model["cabin_pilot_arms"])
    model["cabin_pilot"] = _greeting(model["cabin_pilot"])
    model["cabin_pilot_arms"] = _greeting(model["cabin_pilot_arms"])
    for n in range(_WAVE_STEPS):
        hand = []
        _wave(hand, n)
        model[f"cabin_wave_{n}"] = _greeting(hand)
    for first, name, pitch in ((True, "first", _FIRST_PITCH), (False, "main", _MAIN_PITCH)):
        _seat_bank(model.setdefault("cabin_"+name, []), first)
        for opening in ("open", "closed"):
            _bin(model.setdefault(f"cabin_{name}_{opening}", []), pitch, opening == "open")
    for k in range(len(_TRAVELLERS)):
        _traveller(model.setdefault(f"cabin_seated_{k}", []), k, True)
        out = model.setdefault(f"cabin_exit_{k}", [])
        _traveller(out, k, False)
        model[f"cabin_board_{k}"] = _reverse(out)
    for k in range(_WALK_STEPS):
        stride = model.setdefault(f"cabin_legs_exit_{k}", [])
        _stride(stride, tau*k/_WALK_STEPS)
        model[f"cabin_legs_board_{k}"] = _reverse(stride)
    return model | gate_guests.parts()


def _occupancy(arriving, seconds):
    # Start deplaning once the bridge docks, then thin the queue until the end.
    fraction = (1.-(seconds-40.)/(GATE_IN_DISPLAY_SECONDS-40.) if arriving
                else (40*60-seconds)/(32*60))
    return min(1., max(0., fraction))


def _interior(aircraft_type, arriving, seconds, reserve_seat=False):
    first, main, _ = _layout(aircraft_type)
    fullness = _occupancy(arriving, seconds)
    walking = 0 < fullness < 1
    yield "cabin_shell", _ORIGIN
    yield "cabin_glow", _ORIGIN
    z = _ENTRY
    for row in range(first+main):
        premium = row < first
        name = "first" if premium else "main"
        yield "cabin_"+name, (0., 0., z)
        opened = walking and row % 4 == 1
        yield f"cabin_{name}_{'open' if opened else 'closed'}", (0., 0., z)
        for s in (-1, 1):
            for column, x in enumerate(_seats(premium)):
                # Far window occupants disappear behind the intervening rows.
                if (row > 7 and column) or (reserve_seat and row == 0 and s > 0 and not column):
                    continue
                seat = row*6 + 2*column + (s > 0)
                order = ((seat*41 + 29) % 191 + 1)/192
                # First Class boards early, then families spread through the cabin.
                if premium and not arriving:
                    order *= .35
                elif arriving:
                    order = .68*(1.-row/(first+main)) + .32*order
                if order < fullness:
                    yield f"cabin_seated_{(seat*17+row*3)%len(_TRAVELLERS)}", (s*x, .521, -.056+z)
        z += _FIRST_PITCH if premium else _MAIN_PITCH


def poses(aircraft_type, arriving, seconds, elapsed):
    """Instanced rows, seated passengers, a moving queue and a waving pilot."""
    yield from _interior(aircraft_type, arriving, seconds)
    yield "cabin_pilot", _PILOT
    yield "cabin_pilot_arms", _PILOT
    wave = round((_WAVE_STEPS-1)*(.5+.5*sin(5.7*elapsed)))
    yield f"cabin_wave_{wave}", _PILOT
    if not 0 < _occupancy(arriving, seconds) < 1:
        return
    end = _layout(aircraft_type)[2]
    direction = "exit" if arriving else "board"
    sign = -1 if arriving else 1
    # Spacing includes the roller bag. The front door turns to port, never
    # sending a walker through the pilot or the seats on either side.
    for i in range(14):
        distance = ((i*2.1 + sign*elapsed*_WALK_SPEED) % (14*2.1)) - 2.1
        if distance > end-1.4 or distance < -1.4:
            continue
        x, z = min(0., distance), .649 + max(0., distance) + min(0., distance)*.32
        step = elapsed*_WALK_SPEED/.956 + i*.31
        lift = .017*(1.+cos(2*tau*step))
        yield f"cabin_legs_{direction}_{round(step*_WALK_STEPS)%_WALK_STEPS}", (x, 0., z)
        yield f"cabin_{direction}_{i%len(_TRAVELLERS)}", (x+.011*sin(tau*step), .875+lift, z)


def guest_poses(name, variant, arriving, seconds, t):
    """Keep the gate clock's seated passengers, with the aisle clear for the insert."""
    from . import gate_guests
    yield from _interior(variant, arriving, seconds, reserve_seat=name == "Seat inspector")
    yield from gate_guests.poses(name, t)


def guest_camera(name, variant, arriving, seconds, t):
    from . import gate_guests
    return gate_guests.camera(name, t)


def camera(aircraft_type, arriving, seconds, elapsed):
    """Front-door greeting, followed by a short dolly along the aisle."""
    if elapsed < 2.8:
        f = min(1., max(0., elapsed/2.8))
        return ((.06+.18*f, 1.531, -1.25+.18*f), (.397+.019*f, 1.411, .166), .882)
    # Stay between two walkers. A stationary lens would slice through the
    # head and backpack of each person at the near clipping plane.
    f = min(1., (elapsed-2.8)/4.2)
    travel = _WALK_SPEED*4.2*f
    z = 5.225-travel if arriving else 1.552+travel
    return ((-.122-.054*sin(pi*f), 1.662-.045*f, z),
            (.201, 1.245, z+2.65), 1.037)
