"""Tiny original toys visiting the gate. Nothing here represents real operations."""
from math import sin, cos, pi, tau

from .aircraft_mesh import FORWARD_PLUG
from .gate_ramp import _Mesh, _INK, _HONEY, _IVORY, _TEAL, _CONE, _RED

_PINK = (1., .278, .49)
_MINT = (.173, 1., .837)
_PLUM = (.394, .092, .762)
_CREAM = (1., .823, .609)


class _Toy(_Mesh):
    @staticmethod
    def point(p):
        return p

    def oval(self, color, x, y, z, a, b, c, n=12):
        def rim(v):
            return [(x+a*cos(v)*cos(i*tau/n), y+b*sin(v), z+c*cos(v)*sin(i*tau/n))
                    for i in range(n)]
        lower = rim(-pi/2)
        for j in range(1, 7):
            upper = rim(-pi/2+j*pi/6)
            for i in range(n):
                self.panel(color, (lower[i][0]-x, lower[i][1]-y, lower[i][2]-z),
                           lower[i-1], lower[i], upper[i], upper[i-1])
            lower = upper

    def turn(self, angle):
        """Orient local +Z faces toward the camera."""
        c, s = cos(angle), sin(angle)
        self[:] = [(c*x+s*z, y, c*z-s*x, c*u+s*w, v, c*w-s*u, *rgb)
                   for x,y,z,u,v,w,*rgb in self]
        return self


def _cat():
    m, paws = _Toy(), _Toy()
    m.oval(_CREAM, 0., 0., 0., .28, .235, .195, 18)
    m.oval(_CREAM, 0., -.223, -.112, .217, .237, .194)
    m.rod(_RED, (0.,-.21,-.09), (0.,-.167,-.09), .217)
    m.oval(_HONEY, 0., -.22, .148, .045, .046, .035)
    for s in (-1,1):
        tip = (s*.244,.325,.01)
        m.rod(_CREAM, (s*.153,.11,0.), tip, .116, .012)
        m.panel(_PINK, (0,0,1), (s*.127,.163,.086), (s*.225,.12,.094), (s*.24,.291,.034))
        m.oval(_INK, s*.113, .036, .179, .044, .057, .022)
        m.oval(_MINT, s*.113, .016, .197, .028, .024, .005)
        m.oval(_IVORY, s*.126, .062, .198, .013, .013, .008)
        m.oval(_IVORY, s*.045, -.058, .187, .063, .061, .039)
        for i in (-1,0,1):
            m.rod((.45,.268,.17), (s*.082,-.051+i*.013,.222),
                  (s*.327,-.043+i*.06,.203), .004)
        paws.oval(_CREAM, s*.157, 0., .048, .064, .068, .091)
    m.oval(_PINK, 0., -.034, .226, .03, .023, .012)
    for i in (-1,0,1):
        m.rod((.858,.565,.294), (i*.071,.201,.094), (i*.06,.115,.165), .017, .009)
    return {"friend_cat": m.turn(pi/2), "friend_paws": paws.turn(pi/2)}


def _bob():
    m, hand = _Toy(), _Toy()
    rind, dark = (.43,.816,.084), (.061,.384,.141)
    m.oval(rind, 0., .692, 0., .334, .585, .296, 18)
    for s in (-1,1):
        m.rod(dark, (s*.127,.06,0.), (s*.14,.3,0.), .059)
        m.oval(_RED, s*.141, .075, .045, .116, .082, .167)
        m.oval(_INK, s*.158, .835, .269, .153, .118, .045)
        m.rod(_MINT, (s*.16,.887,.312), (s*.197,.813,.319), .014)
        for j in range(4):
            m.oval(dark, s*.223, .445+.086*j, .19, .026, .029, .017, 7)
    m.box(_INK, 0., .924, .282, .634, .048, .053)
    m.hose(_INK, .021, (-.104,.654,.302), (0.,.613,.302), (.107,.674,.301))
    m.rod(_CONE, (0.,1.126,0.), (0.,1.35,0.), .237, .122, sides=14)
    m.oval(_CONE, 0., 1.124, .196, .24, .035, .209)
    m.rod(dark, (-.273,.682,0.), (-.427,.506,.063), .046)
    m.oval(_IVORY, -.427,.506,.063, .076,.074,.073)
    m.rod(dark, (.291,.646,0.), (.49,.72,.063), .045)
    hand.rod(dark, (0.,0.,0.), (.081,.195,0.), .044)
    hand.oval(_IVORY, .084,.236,0., .085,.114,.071)
    hand.oval(_IVORY, .019,.218,.048, .047,.058,.043)
    return {"friend_bob": m, "friend_wave": hand}


def _circus(hoop):
    """The aerialist and hoop share a pivot. Only the poi turn for the dancer."""
    m, lights = _Toy(), _Toy()
    skin = (.845, .479, .307)
    m.rod(_PLUM, (0.,-.253,0.), (0.,.267,0.), .158,.192)
    m.rod(_HONEY, (0.,-.137,0.), (0.,-.075,0.), .176)
    m.oval(_INK, -.068,.539,-.082,.203,.222,.208)
    m.oval(_INK, -.231,.672,-.132,.129,.126,.146)
    m.oval(skin, 0.,.447,0., .173,.201,.165)
    m.rod(_HONEY, (0.,.555,0.), (0.,.61,0.), .175)
    m.hose(_INK, .011, (-.039,.413,.164),(0.,.385,.163),(.039,.413,.164))
    for s in (-1,1):
        m.oval(_INK,s*.067,.475,.152,.017,.023,.014,8)
        m.oval(_HONEY,s*.174,.396,.04,.033,.053,.033,8)
        knee = (s*.33, -.515 if s>0 and hoop else -.63, .06)
        toe = (s*.694,-.743,.045) if hoop else (s*.413,-.978,.077)
        m.hose(_TEAL,.086,(s*.079,-.196,0.),knee,toe)
        m.oval(_HONEY,*toe,.125,.068,.12)
        hand = (s*.704,.747,0.) if hoop else (s*.581,.013,0.)
        m.hose(skin,.062,(s*.139,.206,0.),(s*.431,.456 if hoop else .172,0.),hand)
        m.oval(_PINK,*hand,.081,.083,.087)
    if hoop:
        for i in range(48):
            a,b = i*tau/48,(i+1)*tau/48
            lights.rod(_MINT if i%6 else _PINK, (1.03*cos(a),1.03*sin(a),0.),
                       (1.03*cos(b),1.03*sin(b),0.), .044)
        return {"friend_spin_hoop":m, "friend_spin_lights_ring":lights}
    for s in (-1,1):
        lights.rod(_HONEY, (0.,0.,0.), (s*.79,0.,0.), .012)
        for i in range(14):
            col = (_PINK if s<0 else _CONE) if i>2 else _HONEY
            r = .109*(1.-i/15)
            lights.oval(col, s*.79*cos(.112*i), -s*.79*sin(.112*i), 0., r,r,r,7)
    return {"friend_dancer":m.turn(pi), "friend_spin_lights_poi":lights}


def parts(variant):
    return {**_cat(), **_bob(), **_circus(True), **_circus(False)}


def poses(name,t,variant):
    if name == "Stowaway":
        z = -11.35+(FORWARD_PLUG if variant == "B738" else 0.)
        yield "friend_cat", (1.882,-.99+.072*sin(3*t),z)
        yield "friend_paws", (1.966,-1.267,z)
    elif name == "Bob on the wing":
        y = .242+.136*abs(sin(3*t))
        yield "friend_bob", (12.18,y,2.32)
        yield "friend_wave", (12.67+.046*sin(7*t),y+.72,2.383)
    elif name == "Sky circus":
        pivot = (12.18,1.486+.108*sin(3*t),2.32)
        yield "friend_spin_hoop", pivot
        yield "friend_spin_lights_ring", pivot
    elif name == "Light dancer":
        x = 13.+.193*sin(4*t)
        yield "friend_dancer", (x,-2.41,-6.75)
        for s in (-1,1):
            yield "friend_spin_lights_poi", (x+s*.581,-2.407,-6.86)


def camera(name,t,f):
    if name == "Stowaway":
        return (4.55-.141*t,-.52,-11.55+f+.089*t), (1.85,-.965,-11.35+f), .51
    if name == "Bob on the wing":
        return (13.44-.41*t,1.65,6.29), (12.242,1.,2.32), .543
    if name == "Sky circus":
        return (13.86-.82*t,2.13,8.12), (12.18,1.42,2.32), .52
    return (11.+.7*t,-1.33,-10.23), (13.,-2.23,-6.75), .842
