"""Original 737 ramp miniatures in the aircraft's coordinate system.

The choreography is illustrative, never a report of actual servicing. General
arrangement and sequencing references: Boeing D6-58325-7, sections 5.1 and 5.2.
The meshes are built once per variant. A frame needs only instance offsets.
"""
from math import cos, pi, sin, sqrt

from .aircraft_mesh import FORWARD_PLUG, _AFT_PLUG, _hatch, _panel, _rod
from .arrival import GATE_IN_DISPLAY_SECONDS


_GROUND = -3.45
_INK = (.045, .066, .112)
_TIRE = (.052, .055, .07)
_GLASS = (.083, .218, .332)
_STEEL = (.314, .376, .448)
_ALLOY = (.686, .748, .79)
_IVORY = (.951, .954, .937)
_HONEY = (1., .683, .061)
_CONE = (1., .312, .038)
_RED = (.922, .062, .131)
_BLUE = (.064, .328, .676)
_TEAL = (.018, .686, .701)
_LIME = (.823, .974, .14)
_SHADOW = (.12, .142, .186)
_BAGS = (_RED, _TEAL, _HONEY, (.54, .268, .789))
_BELT_INNER, _BELT_OUTER = 1.38, 8.55


class _Mesh(list):
    """Build in local metres above the concrete. Equipment faces starboard."""

    @staticmethod
    def point(p):
        return p[0], p[1]+_GROUND, p[2]

    def panel(self, color, normal, *points):
        _panel(self, color, normal, *(self.point(p) for p in points))

    def box(self, color, x, y, z, length, height, width, slope=0.):
        # Optional rise per metre lets a belt and its edge rails share a slope.
        def point(i, j, k):
            return x+i*length/2, y+j*height/2+slope*i*length/2, z+k*width/2
        for s in (-1, 1):
            for normal, corners in (
                ((s,0,0), ((s,-1,-1),(s,1,-1),(s,1,1),(s,-1,1))),
                ((0,s,0), ((-1,s,-1),(-1,s,1),(1,s,1),(1,s,-1))),
                ((0,0,s), ((-1,-1,s),(1,-1,s),(1,1,s),(-1,1,s))),
            ):
                self.panel(color, normal, *(point(*p) for p in corners))

    def rod(self, color, a, b, radius, end=None, sides=8):
        _rod(self, color, self.point(a), self.point(b), radius, end, sides=sides)

    def hose(self, color, radius, *path):
        for a, b in zip(path, path[1:]):
            self.rod(color, a, b, radius)

    def axle(self, x, width, r):
        for s in (-1, 1):
            edge = s*width/2
            self.rod(_TIRE, (x,r,edge-s*r*.62), (x,r,edge), r, sides=12)
            self.rod(_ALLOY, (x,r,edge), (x,r,edge+s*.035), .57*r)
            self.rod(_STEEL, (x,r,edge+s*.035), (x,r,edge+s*.057), .26*r)

    def shadow(self, x, length, width):
        # A chamfered contact shadow. Keep the pavement visible around wheels.
        a, b = length/2, width/2
        self.panel(_SHADOW, (0,1,0), (x-a,.012,b*.76), (x-.87*a,.012,b),
                   (x+.87*a,.012,b), (x+a,.012,b*.76), (x+a,.012,-b*.76),
                   (x+.87*a,.012,-b), (x-.87*a,.012,-b), (x-a,.012,-b*.76))

    def truck(self, length, width, accent, height=2.64):
        """Cab-over with wraparound glass, marker lamps and split grille."""
        nose = length/2
        self.shadow(0., length, width)
        self.box(_INK, 0., .62, 0., length, .34, width-.22)
        for axle in (1.1-nose, nose-1.02):
            self.axle(axle, width, .46)
        self.box(_IVORY, nose-.96, 1.24, 0., 1.98, .85, width)
        self.box(_GLASS, nose-1., (height+1.6)/2, 0., 1.9, height-1.6, width-.055)
        self.box(_IVORY, nose-1., height, 0., 2.03, .16, width+.06)
        self.box(accent, .0, 1., 0., length+.09, .16, width+.02)
        self.box(_INK, nose+.04, 1.22, 0., .07, .41, .97)
        self.box(_ALLOY, nose+.045, .69, 0., .14, .22, width)
        self.box(_CONE, nose-1.2, height+.175, 0., .33, .25, .29)
        for s in (-1, 1):
            self.box(_IVORY, nose-.17, height-.46, s*(width/2-.072), .095, .91, .14)
            self.box(_STEEL, nose-.18, height-.38, s*(width/2+.092), .12, .41, .17)
            self.box((1., .957, .641), nose+.052, 1.27, s*width*.36, .08, .26, .34)
            self.box(_RED, -nose-.03, .68, s*width*.37, .08, .16, .31)


def _bowser(fuel):
    m = _Mesh()
    color = _CONE if fuel else _TEAL
    length, r = (10.4, 1.05) if fuel else (6.9, .83)
    m.truck(length, 2.42, color)
    if fuel:
        m.axle(2.27-length/2, 2.42, .46)
    x0, x1 = .18-length/2, length/2-2.1
    h = 1.05+r
    m.rod(_IVORY, (x0,h,0.), (x1,h,0.), r, sides=20)
    for x in (x0+.31, x1-.42):
        m.rod(color, (x,h,0.), (x+.16,h,0.), r+.02, sides=20)
    m.box(_STEEL, -1., h+r, 0., 1.36, .11, .47)
    for s in (-1, 1):
        m.box(color, -1., h, s*r, x1-x0, .27, .05)
        m.box(_INK, -1., .91, s*1.185, 1.9, .63, .16)
        for x in (-1.48, -.95, -.42):
            m.rod(_ALLOY, (x,.9,s*1.26), (x,.9,s*1.31), .145)
    # Side ladder and hose reel on the pump end.
    for z in (.3, .81):
        m.rod(_ALLOY, (x0-.27,.48,z), (x0-.27,h+r,z), .042)
    for y in range(7):
        m.rod(_STEEL, (x0-.27,.72+y*.32,.3), (x0-.27,.72+y*.32,.81), .036)
    m.rod(_INK, (x0-.38,h,-.45), (x0,h,-.45), .39, sides=12)
    m.rod(color, (x0-.4,h,-.45), (x0-.38,h,-.45), .21)
    if not fuel:
        # The lavatory truck faces away from the port side.
        m[:] = [(-x,y,-z,-nx,ny,-nz,*rgb) for x,y,z,nx,ny,nz,*rgb in m]
    return m


def _catering():
    base, box = _Mesh(), _Mesh()
    base.truck(8.4, 2.4, _BLUE)
    base.box(_BLUE, -1., 1.04, 0., 6.3, .27, 2.26)
    box.box(_IVORY, -1., 2.4, 0., 6.15, 2.28, 2.42)
    box.box(_STEEL, -1., 1.23, 0., 6.4, .17, 2.50)
    box.box(_ALLOY, -1., 3.57, 0., 6.22, .12, 2.49)
    box.box(_GLASS, -4.09, 2.35, 0., .06, 2.06, 1.4)
    # Striped galley pod with a serving-dish emblem and guard rails.
    for s in (-1, 1):
        box.box(_BLUE, -1., 1.68, s*1.217, 6.15, .37, .05)
        box.box(_RED, -1., 1.99, s*1.217, 6.15, .16, .05)
        box.box(_BLUE, -.98, 2.39, s*1.217, 1.90, .105, .05)
        box.panel(_BLUE, (0,0,s), *((-1.+.69*cos(i*pi/12),2.5+.59*sin(i*pi/12),s*1.244)
                                    for i in range(13)))
        box.rod(_BLUE, (-1.,3.16,s*1.21), (-1.,3.16,s*1.24), .082)
        box.box(_HONEY, -4.13, 1.80, s*1.12, .1, 1.12, .1)
    lifts = {}
    for i in range(9):
        lift = _Mesh()
        rise = .1+i*1.23/8
        span = sqrt(4.64**2-rise**2)
        for s in (-1, 1):
            for side in (-1, 1):
                z = s*(.94+side*.055)
                lift.rod(_HONEY, (-1-side*span/2,1.10,z), (-1+side*span/2,1.1+rise,z), .089)
        lifts[f"ramp_scissor{i}"] = lift
    return {"ramp_catering": base, "ramp_galley": box, **lifts}


def _cart(air):
    m = _Mesh()
    color = _IVORY if air else _HONEY
    m.shadow(0., 3.4, 1.7)
    m.box(_STEEL, 0., .47, 0., 3.4, .18, 1.72)
    m.box(color, 0., 1.08, 0., 3.18, 1.09, 1.62)
    for x in (-1.14, 1.14):
        m.axle(x, 1.81, .32)
    m.rod(_STEEL, (1.63,.49,0.), (2.55,.48,0.), .071)
    for s in (-1, 1):
        m.box(_INK, -1., 1.13, s*.817, .73, .58, .04)
        for i in range(8):
            m.box(_STEEL, -.34+i*.225, 1.14, s*.817, .115, .72, .046)
    if air:
        for x in (-.78, .78):
            m.rod(_INK, (x,1.58,0.), (x,1.7,0.), .60, sides=12)
            m.rod(_ALLOY, (x,1.69,0.), (x,1.73,0.), .135)
    else:
        m.box(_INK, 0., 1.69, 0., 1.56, .14, .88)
    return m


def _connections():
    power, air, fuel, lav = _Mesh(), _Mesh(), _Mesh(), _Mesh()
    # Hose origins are relative to the parked machines.
    power.hose(_CONE, .049, (-1.48,1.,0.), (-2.,.06,0.), (-2.8,.06,.45), (-3.16,2.2,1.65))
    air.hose(_HONEY, .21, (.2,1.,.72), (.3,.24,1.6), (1.55,.24,2.3),
             (2.1,.36,2.5), (2.42,1.18,2.54), (2.72,2.27,2.54))
    for i in range(5):
        air.rod(_INK, (2.14+i*.064,.46+i*.164,2.52), (2.16+i*.064,.50+i*.164,2.52), .223)
    fuel.hose(_INK, .109, (-1.,.9,1.24), (-2.,.125,1.72), (-4.22,.125,2.38),
              (-5.28,.38,2.8), (-5.29,2.67,3.69))
    fuel.rod(_HONEY, (-5.29,2.28,3.55), (-5.29,2.84,3.71), .17)
    lav.hose(_TEAL, .108, (3.5,1.88,.45), (4.,1.39,.45), (4.38,1.47,.1), (4.81,2.78,.03))
    return {"ramp_cable": power, "ramp_air_hose": air, "ramp_fuel_hose": fuel, "ramp_lav_hose": lav}


def _belt_height(x):
    return .94 + (_BELT_OUTER-x)*.146


def _loader():
    belt = _Mesh()
    mid = (_BELT_INNER+_BELT_OUTER)/2
    length = _BELT_OUTER-_BELT_INNER
    y = _belt_height(mid)
    belt.shadow(5.15, 6.35, 1.44)
    for x in (3.74, 6.64):
        belt.axle(x, 1.71, .33)
    belt.box(_HONEY, 5.2, .59, 0., 4.17, .5, 1.56)
    belt.box(_STEEL, 5.3, .86, -.63, 1.46, .23, .36)
    for z in (-.49, .49):
        belt.rod(_STEEL, (3.41,.81,z), (2.34,1.65,z), .087)
        belt.rod(_INK, (5.15,.81,z), (4.46,1.36,z), .08)
        belt.box(_HONEY, mid, y-.068, z, length, .24, .108, -.146)
        # A folding handrail on each side of the elevated section.
        for x in (2.18, 3.87, 5.56):
            belt.rod(_ALLOY, (x,_belt_height(x),z), (x,_belt_height(x)+.68,z), .033)
        belt.box(_HONEY, 3.87, _belt_height(3.87)+.68, z, 3.48, .077, .077, -.146)
    belt.box(_TIRE, mid, y-.072, 0., length, .14, .92, -.146)
    for i in range(13):
        x = 1.59+i*.55
        belt.box(_STEEL, x, _belt_height(x), 0., .046, .016, .89, -.146)
    return belt


def _case(color):
    case = _Mesh()
    # Origin is the middle of the base. The shell, straps and handle ride the slope.
    case.box(color, 0., .167, 0., .679, .32, .47, -.146)
    for x in (-.207, .207):
        case.box(_INK, x, .168-.146*x, 0., .053, .341, .484, -.146)
    case.box(_IVORY, .071, .336, .06, .147, .023, .177, -.146)
    case.box(_TIRE, 0., .192, -.251, .22, .059, .06, -.146)
    return case


def _train():
    """An open pair of dollies coupled to a short electric tractor."""
    m = _Mesh()
    for x in (1.37, 4.53):
        m.shadow(x, 2.64, 1.63)
        for dx in (-.83, .83):
            m.axle(x+dx, 1.71, .27)
            for z in (-.74, .74):
                m.box(_ALLOY, x+dx, 1.35, z, .067, 1.42, .067)
        m.box(_STEEL, x, .58, 0., 2.61, .22, 1.6)
        m.box(_BLUE, x, .75, 0., 2.58, .16, 1.61)
        m.box(_ALLOY, x, 2.11, 0., 2.7, .15, 1.72)
        m.box(_IVORY, x, 2., 0., 2.69, .12, 1.72)
        m.rod(_STEEL, (x+1.27,.52,0.), (x+2.0,.52,0.), .078)
        for j, color in enumerate((_RED, _HONEY, _TEAL)):
            for k in (-1, 1):
                m.box(color if k>0 else _GLASS, x+.77*j-.69, 1.1, k*.39, .68, .52, .56)
    m.shadow(7.91, 3.09, 1.8)
    for x in (7., 8.89):
        m.axle(x, 1.77, .36)
    m.box(_HONEY, 7.91, .79, 0., 3.05, .67, 1.68)
    m.box(_INK, 7.91, .87, 0., 3.08, .116, 1.69)
    m.box(_GLASS, 7.94, 1.61, 0., 1.77, 1., 1.54)
    m.box(_IVORY, 7.94, 2.18, 0., 1.9, .14, 1.67)
    m.box(_CONE, 7.94, 2.35, 0., .23, .21, .24)
    for x in (7.11, 8.77):
        m.box(_HONEY, x, 1.61, 0., .075, 1., 1.59)
    return m


def _tractor():
    """Low-slung counterweight tractor facing the terminal, tow bar aft."""
    m = _Mesh()
    m.shadow(0., 5.44, 2.83)
    for x in (-1.58, 1.58):
        m.axle(x, 2.81, .62)
    m.box(_STEEL, 0., .72, 0., 5.28, .58, 2.41)
    m.box(_HONEY, 0., 1.21, 0., 5.4, .33, 2.89)
    m.box(_GLASS, 1.03, 1.81, 0., 2.03, .97, 2.51)
    m.box(_IVORY, 1.03, 2.36, 0., 2.22, .16, 2.63)
    m.box(_CONE, 1., 2.57, 0., .4, .27, .28)
    for z in (-1.18, 1.18):
        m.box(_HONEY, 2., 1.81, z, .08, 1.05, .19)
        m.box(_IVORY, 2.73, 1.2, z, .09, .17, .35)
    for i in range(7):
        m.box(_TIRE, -2.55+i*.32, 1.38, 0., .17, .06, 1.87)
        m.box(_TIRE, 2.714, .734, i*.375-1.13, .071, .48, .158)
    m.rod(_HONEY, (-2.5,.48,0.), (-6.79,.372,0.), .121)
    m.rod(_STEEL, (-6.79,.372,-.28), (-6.79,.372,.28), .067)
    m[:] = [(z,y,-x,nz,ny,-nx,*rgb) for x,y,z,nx,ny,nz,*rgb in m]
    return m


def _crew():
    """One shared body and articulated arm poses for handlers and marshaller."""
    body = _Mesh()
    body.shadow(0., .64, .53)
    for s in (-1, 1):
        body.rod(_INK, (s*.164,.1,0.), (s*.113,.85,0.), .087, .113)
        body.box(_TIRE, s*.165, .074, .045, .182, .148, .293)
    body.box(_LIME, 0., 1.12, 0., .477, .568, .285)
    for y in (.94, 1.12):
        body.box(_IVORY, 0., y, 0., .487, .064, .304)
    skin = (.713, .438, .295)
    body.rod(skin, (0.,1.39,0.), (0.,1.731,0.), .136, .154)
    body.rod(_HONEY, (0.,1.669,0.), (0.,1.809,0.), .185, .127)
    body.box(_INK, 0., 1.61, .116, .254, .067, .081)
    for s in (-1,1):
        body.box(_INK, s*.141, 1.58, 0., .064, .171, .118)
    parts = {"ramp_crew": body}
    for action in ("guide", "handle"):
        for i in range(7):
            arms = _Mesh()
            raise_by = i/6
            for s in (-1, 1):
                if action == "guide":
                    angle = -.18+raise_by*1.23
                    elbow = (s*(.225+.292*cos(angle)), 1.326+.292*sin(angle), .044)
                    dx, dy = s*cos(angle+.38), sin(angle+.38)
                    hand = (elbow[0]+.3*dx, elbow[1]+.3*dy, .099)
                    arms.rod(_CONE, hand, (hand[0]+.42*dx,hand[1]+.42*dy,.14), .049)
                else:
                    elbow = (s*.246, 1.02+raise_by*.15, .22+raise_by*.071)
                    hand = (s*.18, .968+raise_by*.32, .494+raise_by*.034)
                arms.rod(_BLUE, (s*.192,1.32,0.), elbow, .096, .079)
                arms.rod(skin, elbow, hand, .069, .049)
                arms.box(_CONE, *hand, .14, .13, .13)
            parts[f"ramp_{action}{i}"] = arms
    return parts


def parts(aircraft_type):
    """Each value is a triangle list using aircraft_mesh's nine-float vertices."""
    bays = _Mesh()
    for z in (-11.35, 10.65):
        _hatch(bays, 1, _ALLOY, z, -1.075, 1.43, 1.012, .037)
        _hatch(bays, 1, _INK, z, -1.075, 1.35, .933, .059)
    if aircraft_type == "B738":
        bays[:] = [(x,y,z+(FORWARD_PLUG if z<0 else -_AFT_PLUG),*tail) for x,y,z,*tail in bays]
    return {"ramp_bays": bays, "ramp_loader": _loader(), "ramp_train": _train(),
            "ramp_fuel": _bowser(True), "ramp_lav": _bowser(False), "ramp_push": _tractor(),
            "ramp_gpu": _cart(False), "ramp_air": _cart(True),
            **{f"ramp_bag{i}": _case(color) for i, color in enumerate(_BAGS)},
            **_connections(), **_catering(), **_crew()}


def _smooth(t):
    t = min(1., max(0., t))
    return t*t*(3.-2.*t)


def _dock(clock, start, finish, duration=22.):
    """Fraction of a service vehicle's route away from the aircraft."""
    if start <= clock < finish:
        return 1.-_smooth(min(clock-start, finish-clock)/duration)
    return None


def poses(aircraft_type, arriving, seconds, elapsed):
    """Yield (batch, offset) for the illustrative stand, never for an active taxi.

    seconds counts down to OUT or up from IN. Only short repeating
    movements use the shot clock.
    """
    short = aircraft_type == "B738"
    fwd, aft = (FORWARD_PLUG, -_AFT_PLUG) if short else (0., 0.)
    clock = seconds if arriving else 3600.-seconds

    def route(approach, depart_start, depart_finish, arrival_finish):
        return (_dock(clock, approach, arrival_finish) if arriving
                else _dock(clock, depart_start, depart_finish))

    # The service trucks approach from the open side of their lane. Connect
    # hoses only when fully stationary, and remove before the reverse journey.
    for name, lead, start, end, x, z, connection in (
        ("gpu", 0., -30., 3430., 4.23, -20.+fwd, "cable"),
        ("air", 3., -30., 3405., -4., -11.45+fwd, "air_hose"),
        ("lav", 24., 60., 720., -6., 13.5+aft, "lav_hose"),
        ("fuel", 48., 780., 2400., 13., -4., "fuel_hose"),
    ):
        # Power and air stay connected. The lavatory truck clears first.
        finish = {"lav": 6*60, "fuel": 13*60}.get(name, GATE_IN_DISPLAY_SECONDS+30)
        distance = route(lead, start, end, finish)
        if distance is not None:
            position = (x + (68. if x>0 else -68.)*distance, 0., z)
            yield "ramp_"+name, position
            if distance == 0:
                yield "ramp_"+connection, position
                if name == "gpu" and not arriving and seconds > 2640:
                    yield "ramp_crew", (x, 0., z-1.32)
                    yield f"ramp_handle{round(3+3*sin(elapsed*2))}", (x, 0., z-1.32)

    catering_end = 10*60 if arriving else 2040.
    distance = route(62., 180., 2040., catering_end)
    if distance is not None:
        since = min(clock-(62. if arriving else 180.), catering_end-clock)
        lift = _smooth((since-22.)/10.)
        position = (6.21+distance*68., 0., -16.08+fwd)
        yield "ramp_catering", position
        yield "ramp_galley", (position[0], lift*1.23, position[2])
        yield f"ramp_scissor{round(lift*8)}", position

    distance = route(7., 934., 3360., GATE_IN_DISPLAY_SECONDS)
    if distance is not None:
        if distance == 0:
            yield "ramp_bays", (0., 0., 0.)
        for lane, z in enumerate((-11.35+fwd, 10.65+aft)):
            yield "ramp_loader", (distance*68., 0., z)
            yield "ramp_train", (8.77+distance*68., 0., z)
            if distance != 0:
                continue
            yield "ramp_crew", (8.03, 0., z-.865)
            yield f"ramp_handle{round(3+3*sin(elapsed*pi+lane))}", (8.03, 0., z-.865)
            for i in range(4):
                t = (elapsed/8+i/4+lane*.14) % 1.
                x = _BELT_INNER + (_BELT_OUTER-_BELT_INNER)*(t if arriving else 1.-t)
                yield f"ramp_bag{i}", (x, _belt_height(x)+.021, z)

    # A conventional tow tractor backs up to the nose gear. Do not simulate
    # movement of the aircraft from a schedule or signal actual pushback.
    if not arriving and seconds <= 480.:
        yield "ramp_push", (0., 0., -23.75+fwd-14.*_smooth((seconds-450.)/30.))
    if (arriving and seconds < 24.) or (not arriving and seconds <= 480.):
        stand = (2.72, 0., -25.9+fwd)
        yield "ramp_crew", stand
        yield f"ramp_guide{round(3+3*sin(elapsed*2.9))}", stand
