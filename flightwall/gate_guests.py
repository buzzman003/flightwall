"""Original miniature cabin passengers. All geometry is built once, in metres."""
from math import cos, pi, sin, tau

from .aircraft_mesh import _panel, _rod
from .gate_cabin import (_ENTRY, _FRONT, _GOLD, _INK, _NAVY, _PILOT,
                         _RED, _SKIN, _STEEL, _WHITE, _box, _greeting, _oval)

_CREAM = (1., .854, .665)
_IVORY = (1., .982, .873)
_TOFFEE = (.858, .532, .256)
_PINK = (1., .421, .513)
_BROWN = (.386, .195, .111)
_MINT = (.173, 1., .837)
_TEAL = (.026, .627, .664)
_ORANGE = (1., .359, .107)
_RIND = (.078, .419, .117)
_NIGHT = (.036, .041, .149)
_WALK_SPEED = .342


def _cat():
    head, eyes, blink, body, paws, reach = [], [], [], [], [], []
    _oval(head, _CREAM, 0., 0., 0., .145, .119, .105, 20, 12)
    for s in (-1, 1):
        # Triangular ears with a peach inner fold.
        tip = (s*.125, .166, -.007)
        _rod(head, _CREAM, (s*.079, .055, 0.), tip, .058, .006)
        _panel(head, _PINK, _FRONT, (s*.067, .091, -.052), (s*.115, .068, -.057),
               (s*.122, .148, -.024))
        _oval(eyes, _INK, s*.057, .011, -.096, .024, .031, .013, 12, 8)
        _oval(eyes, _MINT, s*.057, .001, -.105, .016, .013, .004)
        _oval(eyes, _WHITE, s*.057+.006, .024, -.108, .007, .007, .004)
        for d in (-1, 1):
            _rod(blink, _BROWN, (s*.056, .009, -.104),
                 (s*.056+d*.021, .017, -.102+d*s*.009), .004, .002, 6)
        _oval(head, _IVORY, s*.022, -.034, -.099, .034, .031, .021, 12)
        _rod(head, _BROWN, (0., -.026, -.12), (s*.016, -.04, -.12), .002, sides=6)
        for j in (-1, 0, 1):
            _rod(head, _BROWN, (s*.043, -.031+j*.007, -.118),
                 (s*.169, -.03+j*.029, -.102), .0018, .0009, 5)
        _oval(paws, _IVORY, s*.077, 0., 0., .036, .038, .062, 10, 6)
        _rod(reach, _CREAM, (s*.077, 0., .019), (s*.069, .002, .174), .027, .025)
        _rod(reach, _CREAM, (s*.069, .002, .174), (s*.056, -.058, .242), .025, .037)
        for d in (-1, 1):
            _oval(paws, _CREAM, s*.077+d*.014, -.004, -.044, .015, .022, .021)
    for j in (-1, 0, 1):
        _rod(head, _TOFFEE, (.035*j, .111-.008*abs(j), -.034),
             (.028*j, .060+.008*abs(j), -.092), .009, .003, 7)
    _oval(head, _PINK, 0., -.022, -.121, .016, .011, .007)
    _oval(body, _CREAM, 0., -.156, .03, .108, .142, .097, 14, 8)
    _oval(body, _IVORY, 0., -.162, -.038, .083, .105, .04)
    _rod(body, _RED, (0., -.129, .01), (0., -.1, .01), .104, .093, 16)
    _oval(body, _GOLD, 0., -.135, -.097, .022, .024, .017)
    return {"cabin_cat_head": head, "cabin_cat_eyes": eyes, "cabin_cat_blink": blink,
            "cabin_cat_body": body, "cabin_cat_paws": paws, "cabin_cat_reach": reach}


def _cradle():
    arms = []
    for s in (-1, 1):
        elbow = (s*.261, 1.062, -.181)
        wrist = (s*.036, 1.118+s*.011, -.433)
        _rod(arms, _SKIN, (s*.278, 1.235, -.041), elbow, .069, .063)
        _oval(arms, _SKIN, *elbow, .065, .065, .065)
        _rod(arms, _SKIN, elbow, wrist, .066, .041)
        _oval(arms, _SKIN, *wrist, .075, .047, .048)
    return _greeting(arms)


def _pickle(small):
    mesh, boot = [], []
    green = (.645, .885, .115) if small else (.416, .811, .081)
    _oval(mesh, green, 0., .29, 0., .102, .224, .095, 16, 12)
    for s in (-1, 1):
        for j in range(4):
            _oval(mesh, _RIND, s*.068, .208+.028*j, -.061, .008, .011, .009, 6, 4)
        _rod(mesh, _RIND, (s*.083, .297, 0.), (s*.145, .225, .034), .016, .012, 7)
        _oval(mesh, _IVORY, s*.145, .225, .034, .026, .025, .025)
        _rod(mesh, _INK, (0., .291, -.098), (s*.028, .305, -.095), .005, sides=6)
        if small:
            _oval(mesh, _INK, s*.035, .353, -.086, .014, .021, .009)
            _oval(mesh, _WHITE, s*.035+.004, .361, -.095, .005, .005, .003, 6, 4)
        else:
            _oval(mesh, _INK, s*.046, .365, -.082, .044, .035, .016, 12)
            _rod(mesh, _MINT, (s*.045, .382, -.099), (s*.045-.018, .353, -.098), .004)
    if small:
        _rod(mesh, _RED, (0., .231, 0.), (0., .265, 0.), .105)
        _box(mesh, _RED, -.052, .194, -.094, .034, .097, .014)
        _box(mesh, _GOLD, -.052, .165, -.102, .034, .014, .005)
    else:
        _box(mesh, _INK, 0., .38, -.089, .191, .015, .011)
    hat = _GOLD if small else _ORANGE
    _rod(mesh, hat, (0., .45, 0.), (0., .532, 0.), .084, .041, 14)
    _oval(mesh, hat, 0., .45, -.054, .087, .012, .097)
    _rod(boot, _RIND, (0., .03, 0.), (0., .144, .01), .017)
    _oval(boot, _RED, 0., .028, -.012, .037, .026, .055, 10, 6)
    _box(boot, _IVORY, 0., .01, -.012, .062, .013, .092)
    if small:
        def shrink(part):
            return [(.65*x, .65*y, .65*z, *rest) for x, y, z, *rest in part]
        return shrink(mesh), shrink(boot)
    return mesh, boot


def _roller():
    case = []
    # Ribbed pickle-green carry-on with a brass tag and paired wheels.
    _rod(case, _RIND, (0., .065, 0.), (0., .147, 0.), .063)
    for y in (.065, .147):
        _oval(case, _RIND, 0., y, 0., .063, .045, .063)
    for i in (-1, 0, 1):
        _rod(case, (.568, .843, .125), (i*.031, .062, -.062+.007*abs(i)),
             (i*.031, .153, -.062+.007*abs(i)), .007, sides=6)
    _box(case, _GOLD, 0., .117, -.064, .086, .033, .014)
    for s in (-1, 1):
        _rod(case, _STEEL, (s*.024, .174, 0.), (s*.024, .23, -.059), .005, sides=6)
        _rod(case, _INK, (s*.047, .026, 0.), (s*.03, .026, 0.), .021)
        _oval(case, _GOLD, s*.048, .026, 0., .004, .011, .011)
    _box(case, _INK, 0., .23, -.059, .069, .014, .015)
    return case


def _cadet():
    suit, visor, light, star = [], [], [], []
    _box(suit, _NAVY, 0., 0., .085, .23, .188, .092)
    _oval(suit, _TEAL, 0., -.018, 0., .114, .147, .103, 14, 8)
    _rod(suit, _ORANGE, (0., .06, 0.), (0., .087, 0.), .116, .13)
    _box(suit, _NIGHT, 0., -.018, -.098, .12, .058, .02)
    for j, color in enumerate((_PINK, _GOLD, _MINT)):
        _box(suit, color, (j-1)*.032, -.013, -.11, .018, .022, .006)
    # A deep blue domed visor with a smiling mint constellation.
    _oval(visor, _IVORY, 0., 0., 0., .182, .159, .154, 24, 14)
    _oval(visor, _TEAL, 0., 0., -.068, .167, .123, .11, 20, 12)
    _oval(visor, _NIGHT, 0., 0., -.084, .155, .111, .107, 20, 12)
    for s in (-1, 1):
        _oval(visor, _ORANGE, s*.174, 0., 0., .031, .067, .059)
        _oval(light, _MINT, s*.051, .008, -.184, .011, .024, .006)
        _rod(light, _MINT, (0., -.033, -.188), (s*.019, -.024, -.188), .003, sides=6)
        _rod(suit, _TEAL, (s*.085, .021, 0.), (s*.199, -.05, -.026), .045, .031)
        _rod(suit, _ORANGE, (s*.182, -.039, -.022), (s*.203, -.054, -.026), .038)
        _oval(suit, _IVORY, s*.219, -.058, -.041, .041, .035, .043)
        _rod(suit, _TEAL, (s*.041, -.085, 0.), (s*.071, -.205, s*.041), .05, .038)
        _oval(suit, _IVORY, s*.073, -.212, s*.041-.016, .051, .043, .067)
        _oval(suit, _ORANGE, s*.073, -.235, s*.041-.016, .051, .021, .067)
    # Four-point stars on the visor and the brighter one orbiting the helmet.
    for mesh, x, y, z, r in ((light, .092, .048, -.157, .024),
                              (light, -.09, -.026, -.172, .012), (star, 0., 0., 0., .065)):
        for i in range(8):
            a, b = pi*i/4, pi*(i+1)/4
            u, v = (r*.32, r) if i%2 else (r, r*.32)
            _panel(mesh, _GOLD if i%2 else _IVORY, _FRONT, (x, y, z-.015),
                   (x+u*cos(a), y+u*sin(a), z), (x+v*cos(b), y+v*sin(b), z))
    return {"cabin_cadet": suit, "cabin_helmet": visor, "cabin_glow_visor": light,
            "cabin_glow_star": star}


def parts():
    adult, boots = _pickle(False)
    child, shoes = _pickle(True)
    tray = []
    _box(tray,_NAVY,0.,.438,0.,.417,.876,.54)
    _box(tray,_STEEL,0.,.875,0.,.455,.026,.566)
    for y in (.18,.36,.54,.72):
        _box(tray,_GOLD,0.,y,-.273,.212,.012,.013)
    for y, radius, color in ((.894,.213,_WHITE),(.909,.208,_TEAL),(.915,.196,_WHITE)):
        _rod(tray,color,(0.,y,0.),(0.,y+.008,0.),radius,sides=24)
    return {**_cat(), **_cadet(), "cabin_lunch":tray, "cabin_cradle": _cradle(), "cabin_pickle": adult,
            "cabin_pickle_boot": boots, "cabin_sprout": child, "cabin_sprout_boot": shoes,
            "cabin_roller": _roller()}


def _parade_z(t):
    return 5.87-_WALK_SPEED*t


def _march(name, x, z, scale, t):
    # Each foot travels backward at the dolly speed while planted. The return
    # swing lifts it off the carpet, then eases it into the next step.
    period = .6*scale
    phase = t/period
    yield name, (x+.008*scale*sin(tau*phase), .006+.012*scale*sin(tau*phase)**2, z)
    for s in (-1, 1):
        f = (phase + (.5 if s < 0 else 0.)) % 1.
        swing = max(0., 2*f-1)
        lift = .033*sin(pi*swing)**2
        stride = period*_WALK_SPEED*(f-.25-swing*swing*(3.-2.*swing))
        yield name+"_boot", (x+s*.041*scale, .005+scale*lift, z+stride)


def poses(name, t):
    if name in ("Pilot cuddle", "Seat inspector"):
        if name == "Pilot cuddle":
            sway = .011*sin(2.7*t)
            pilot = (_PILOT[0]+sway, 0., _PILOT[2])
            yield "cabin_pilot", pilot
            yield "cabin_cradle", pilot
            body = (.59+sway, 1.352+.004*sin(4*t), -.193)
            yield "cabin_cat_paws", (.562+sway, 1.157, -.295)
        else:
            # Ears appear first, then the face peeks over the front headrest.
            rise = .5-.5*cos(pi*min(1., t/1.23, (4.7-t)/.9))
            body = (.65+.033*sin(3*t), 1.201+.253*rise+.015*sin(5*t), _ENTRY+.362)
            grip = (.65, 1.342, _ENTRY+.1)
            yield "cabin_cat_paws", grip
            yield "cabin_cat_reach", grip
        x, y, z = body
        head = (x+.016*sin(3.7*t), y+.012*cos(5*t), z-.011*cos(3*t))
        yield "cabin_cat_body", body
        yield "cabin_cat_head", head
        blink = abs(t-2.21) < .094 or abs(t-3.42) < .076
        yield "cabin_cat_blink" if blink else "cabin_cat_eyes", head
    elif name == "Lunch break":
        # The first course hops, then its little sidekick follows.
        z = 5.32-.29*t
        yield "cabin_lunch", (0.,0.,z)
        for part,x,delay in (("cabin_pickle",-.071,0.),("cabin_sprout",.092,.31)):
            jump = .214*max(0.,sin(4.2*(t-delay)))**2
            y = .927+jump
            yield part,(x,y,z)
            for s in (-1,1):
                yield part+"_boot",(x+s*(.041 if delay==0 else .026),y,z+.018*s)
    elif name == "Pickle parade":
        z = _parade_z(t)
        yield from _march("cabin_pickle", .055, z, 1., t)
        yield "cabin_roller", (.2, 0., z+.093)
        yield from _march("cabin_sprout", -.161, z+.149, .65, t)
    elif name == "Space cadet":
        x, y, z = .035*sin(2*t), 1.063+.042*sin(3*t), 4.72-.29*t
        yield "cabin_cadet", (x, y, z)
        helmet = (x+.014*cos(2*t), y+.212+.009*sin(4*t), z-.021)
        yield "cabin_helmet", helmet
        yield "cabin_glow_visor", helmet
        yield "cabin_glow_star", (x+.289*cos(2*t), y+.215+.236*sin(2*t), z+.236*sin(2*t))


def camera(name, t):
    f = t/4.5
    if name == "Lunch break":
        z = 5.32-.29*t
        return ((-.17+.34*f,1.47,z-1.04), (0.,1.151,z), .788)
    if name == "Pilot cuddle":
        return ((.046+.217*f, 1.521, -1.273+.094*f), (.656, 1.428, -.031), .923)
    if name == "Seat inspector":
        return ((.39+.182*f, 1.392+.056*f, 1.671+.162*f), (.638, 1.401, _ENTRY+.21), .653)
    if name == "Pickle parade":
        z = _parade_z(t)
        return ((.093-.181*f, .319+.082*f, z-1.176), (.013, .242, z), .731)
    z = 4.72-.29*t
    return ((-.137+.275*f, 1.203, z-1.391+.166*f), (0., 1.162, z), .847)
