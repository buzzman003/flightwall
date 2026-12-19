"""Original little performers on a make-believe apron, in local metres.

The clear strip abaft the wing is between the flap and aft baggage lane.
These are self-contained illustrations. No names, portraits or outside assets.
"""
from math import acos, atan2, cos, hypot, pi, sin, tau

from .gate_friends import _Toy, _PINK, _MINT, _PLUM
from .gate_ramp import (_GROUND, _INK, _TIRE, _IVORY, _HONEY, _CONE, _RED,
                        _BLUE, _TEAL, _LIME, _ALLOY, _STEEL)

SHOTS = frozenset(("Single wheel", "High bar", "Story time", "Duet",
                   "Stitch by stitch", "Light crew", "Balance beam", "Mat practice"))
_SKIN = (1., .687, .48)
_GOLD = (1., .808, .329)
_CHESTNUT = (.49, .244, .116)
_SAND = (.804, .507, .258)
_WOOD = (.822, .282, .059)
_FRONT = (0., 0., 1.)


def _head(hair, *, long=False):
    m = _Toy()
    m.oval(hair, 0., .045, -.045, .188, .208, .178, 10)
    m.oval(_SKIN, 0., 0., 0., .17, .195, .159, 10)
    for s in (-1, 1):
        m.oval(_SKIN, s*.161, -.031, 0., .041, .048, .035, 6)
        m.oval(_INK, s*.068, .002, .148, .022, .029, .013, 7)
        # Flat painted highlights and cheeks, no hidden back halves.
        for color,x,y,z,w,h in ((_IVORY,s*.072,.011,.163,.006,.008),
                                 ((1.,.427,.344),s*.104,-.049,.132,.022,.011)):
            m.panel(color,_FRONT,(x-w,y,z),(x,y-h,z),(x+w,y,z),(x,y+h,z))
        m.oval(hair, s*.139, .096, .062, .052, .093, .064, 7)
        if long:
            m.oval(hair, s*.146, -.14, -.064, .079, .301, .109, 8)
            m.rod(_SAND, (s*.158,.084,.091), (s*.183,-.379,.01), .023, .007)
    m.oval(hair, -.043, .145, .093, .121,.059,.064, 9)
    m.hose(_INK,.008, (-.041,-.074,.148), (0.,-.092,.146), (.041,-.074,.148))
    return m


def _shirt(m, color, y):
    m.rod(color,(0.,y-.425,0.),(0.,y,0.), .155,.187, sides=12)
    m.oval(color,0.,y,0.,.199,.086,.172,10)
    m.rod(_SKIN,(0.,y+.04,0.),(0.,y+.166,0.), .09)
    m.rod(_IVORY,(0.,y+.052,0.),(0.,y+.086,0.), .117,.102)
    m.rod(_IVORY,(0.,y-.394,0.),(0.,y-.36,0.), .165,sides=12)


def _standing(m, color, y=0.):
    for s in (-1,1):
        x = .123*s
        m.rod(_INK, (x,y+.085,0.), (s*.08,y+.816,0.), .076,.097)
        m.oval(color, x,y+.081,.05, .09,.078,.143,8)
        m.box(_IVORY, x,y+.029,.05, .18,.058,.264)
    _shirt(m,color,y+1.17)


def _seat(m, denim=False):
    # Trunk, piping, clasps and two feet tucked underneath.
    m.shadow(0.,.94,.65)
    m.box(_TEAL, 0.,.259,-.066, .913,.49,.538)
    for y in (.081,.393):
        m.box(_IVORY, 0.,y,-.066,.93,.027,.552)
    for s in (-1,1):
        m.box(_HONEY, s*.355,.393,.214,.083,.084,.02)
        hem = (s*.110,.578,.22) if denim else (s*.116,.57,.36)
        m.rod(_BLUE if denim else _TIRE, (s*.099,.59,0.), hem, .089)
        if denim:
            m.rod(_SKIN,hem,(s*.116,.57,.36),.087)
        m.rod(_SKIN if denim else _TIRE, (s*.116,.57,.36), (s*.129,.134,.373), .077,.065)
        m.oval(_IVORY,s*.129,.104,.426,.088,.078,.145,8)


def _board():
    m, wheel, shade = _Toy(), _Toy(), _Toy()
    shade.shadow(0.,.91,.337)
    wheel.rod(_TIRE,(0.,0.,-.098),(0.,0.,.098),.167,sides=24)
    for s in (-1,1):
        for r,z,color in ((.12,.099,_STEEL),(.086,.101,_MINT),(.05,.103,_INK)):
            wheel.rod(color,(0.,0.,s*.091),(0.,0.,s*z),r,sides=16)
        for i in range(5):
            a = i*tau/5
            wheel.rod(_INK,(.06*cos(a),.06*sin(a),s*.103),
                      (.094*cos(a),.094*sin(a),s*.103),.011,sides=5)
        m.box(_BLUE, s*.32,-.038,0., .282,.066,.283)
        m.box(_TIRE, s*.32,.001,0., .274,.019,.28)
        m.box(_CONE, 0.,-.018,s*.121, .712,.052,.026)
        m.box(_IVORY if s>0 else _RED,s*.46,-.034,0., .018,.026,.203)
        m.oval(_IVORY,s*.292,.071,.023,.092,.067,.139,8)
        knee = (s*.225,.326,.102)
        m.hose(_INK,.078,(s*.292,.097,0.),knee,(s*.097,.618,0.))
        m.oval(_BLUE,*knee,.103,.093,.104,8)
        m.rod(_TEAL, (s*.132,.914,0.), (s*.387,.891,.07), .081,.066)
        m.rod(_SKIN, (s*.387,.891,.07), (s*.606,.989,.168), .056,.046)
        m.rod(_INK, (s*.517,.949,.127), (s*.599,.986,.164), .069)
        m.rod(_HONEY, (s*.545,.962,.14), (s*.564,.97,.149), .071)
        m.oval(_SKIN,s*.634,1.,.18,.074,.049,.062,8)
    _shirt(m,_TEAL,.964)
    m.panel(_HONEY,_FRONT,(-.067,.852,.185),(.04,.852,.185),(-.062,.737,.184))
    m.panel(_HONEY,_FRONT,(-.055,.782,.185),(.052,.782,.185),(-.055,.668,.184))
    head = _head(_CHESTNUT)
    head.oval(_BLUE,0.,.141,-.018,.226,.157,.215)
    head.oval(_MINT,0.,.108,.032,.229,.031,.242)
    for s in (-1,1):
        head.rod(_INK,(s*.189,.105,.041),(s*.088,-.166,.041),.018)
        head.oval(_HONEY,s*.12,.203,.149,.03,.039,.018,7)
    m.extend((x,y+1.21,z,*tail) for x,y,z,*tail in head.turn(.43))
    return {"board":m, "tire":wheel, "shadow":shade}


def _bar():
    stand, athlete = _Toy(), _Toy()
    stand.box(_BLUE,0.,.089,0.,3.84,.175,2.26)
    stand.box(_TEAL,0.,.18,0.,3.84,.03,2.26)
    for s in (-1,1):
        z = s*1.016
        stand.box(_IVORY, 0.,.198,z,3.82,.01,.06)
        stand.rod(_ALLOY, (0.,.19,z), (0.,2.15,z), .04)
        stand.rod(_PLUM, (0.,.19,z), (0.,1.08,z), .081)
        stand.rod(_HONEY, (0.,1.056,z), (0.,1.112,z), .085)
        for i in (-1,1):
            stand.rod(_ALLOY,(0.,.84,z),(i*.7,.19,z),.025)
    stand.rod(_SAND,(0.,2.12,-1.067),(0.,2.12,1.067),.033)
    _shirt(athlete,_PLUM,-.478)
    athlete.rod(_MINT,(0.,-.77,0.),(0.,-.701,0.),.177)
    for s in (-1,1):
        athlete.rod(_INK,(s*.073,-.859,0.),(s*.067,-1.434,.084),.079,.054)
        athlete.oval(_IVORY,s*.067,-1.476,.132,.056,.083,.096,8)
        athlete.rod(_PLUM,(s*.154,-.48,0.),(s*.226,-.279,.033),.066,.05)
        athlete.rod(_SKIN,(s*.226,-.279,.033),(s*.229,0.,0.),.047,.038)
        athlete.rod(_MINT,(s*.229,-.106,.013),(s*.229,-.059,.007),.049)
        athlete.oval(_SKIN,s*.229,0.,0.,.053,.055,.062,8)
    head = _head(_GOLD)
    head.oval(_GOLD,0.,-.03,-.135,.184,.149,.121)
    head.oval(_PINK,0.,.16,-.207,.061,.043,.052,7)
    athlete.extend((x,y-.247,z,*tail) for x,y,z,*tail in head)
    return {"mat":stand, "gymnast":athlete.turn(pi/2)}


def _story():
    m, book = _Toy(), _Toy()
    _seat(m)
    _shirt(m,_PINK,.985)
    for s in (-1,1):
        m.rod(_PINK,(s*.16,.96,0.),(s*.294,.736,.183),.075,.058)
        m.rod(_SKIN,(s*.294,.736,.183),(s*.287,.845,.392),.056,.048)
        leaf = _Toy()
        leaf.box(_IVORY,s*.158,0.,-.026,.3,.371,.051)
        leaf.box(_BLUE,s*.16,0.,0.,.322,.4,.018)
        for y in (-.174,.174):
            leaf.box(_RED,s*.16,y,.012,.32,.032,.009)
        if s < 0:
            # Hand-lettered ballot and a smiling pickle on the jacket.
            for i,glyph in enumerate(("55552","75557","72222","74747")):
                for j,row in enumerate(glyph):
                    for k in range(3):
                        if int(row) & (4 >> k):
                            leaf.box(_IVORY,-.278+i*.065+k*.016,.134-j*.016,.016,.016,.016,.009)
            leaf.oval((.428,.88,.127),-.16,-.045,.021,.062,.102,.021)
            for x in (-.183,-.137):
                leaf.oval(_INK,x,-.02,.042,.01,.015,.006,6)
            leaf.hose(_INK,.005,(-.178,-.042,.044),(-.16,-.054,.044),(-.142,-.042,.044))
            leaf.rod(_IVORY,(-.207,-.11,.043),(-.108,-.057,.043),.012)
            leaf.oval(_RED,-.106,-.055,.048,.021,.021,.006,7)
        else:
            leaf.box(_IVORY,.16,.034,.013,.132,.14,.008)
            leaf.hose(_TEAL,.012,(.11,.04,.025),(.15,.008,.025),(.218,.091,.025))
            for i in range(3):
                leaf.box(_GOLD,.16,-.067-.028*i,.016,.146+.039*(i%2),.011,.009)
        leaf.oval(_SKIN,s*.307,-.063,.006,.058,.068,.048,8)
        book.extend(leaf.turn(s*.269))
    book.rod(_HONEY,(0.,-.204,0.),(0.,.204,0.),.018)
    return {"reader":m, "story_head":_head(_CHESTNUT,long=True), "book":book}


def _duet():
    duo, bow = _Toy(), _Toy()
    for s,color,hair in ((-1,_BLUE,_SAND),(1,_PLUM,_CHESTNUT)):
        m = _Toy()
        _standing(m,color)
        m.shadow(0.,.593,.442)
        head = _head(hair,long=s>0).turn(.22)
        m.extend((x+.03,y+1.413,z,*tail) for x,y,z,*tail in head)
        m.rod(color,(.16,1.148,0.),(.342,.947,.137),.075,.061)
        m.rod(_SKIN,(.342,.947,.137),(.446,1.246,.302),.06,.045)
        m.oval(_SKIN,.445,1.26,.304,.062,.069,.062,8)
        # Twin bouts, bridge, fingerboard, pegs, scroll and strings.
        for x,r in ((.096,.127),(.266,.102)):
            m.oval(_WOOD,x,1.256,.267,r,.079,r)
            m.oval(_CONE,x,1.275,.267,r*.98,.06,r*.98)
        m.rod(_CHESTNUT,(.264,1.283,.267),(.643,1.328,.267),.042,.035)
        m.rod(_INK,(.237,1.323,.267),(.59,1.356,.267),.024)
        m.oval(_WOOD,.637,1.339,.267,.047,.054,.042,8)
        for x in (.546,.597):
            m.rod(_INK,(x,1.328,.202),(x,1.328,.336),.012,sides=6)
        m.box(_GOLD,.14,1.33,.267,.022,.06,.119)
        for z in (.24,.267,.294):
            m.rod(_IVORY,(.044,1.347,z),(.573,1.369,z),.004,sides=5)
        duo.extend((x+s*.614,y,z,*tail) for x,y,z,*tail in m)
    # Bow meets the tilted strings along a diagonal stroke in the YZ plane.
    bow.rod(_IVORY,(0.,.24,-.32),(0.,-.24,.32),.009)
    bow.hose(_CHESTNUT,.013,(0.,.24,-.32),(0.,.271,-.3),
             (0.,-.212,.341),(0.,-.24,.32))
    bow.oval(_SKIN,0.,-.204,.305,.061,.057,.057,8)
    return {"players":duo, "bow":bow.turn(-.56)}


def _embroidery():
    m = _Toy()
    _seat(m, denim=True)
    _shirt(m,_TEAL,1.012)
    bob = _head(_CHESTNUT)
    for side in (-1,1):
        bob.oval(_CHESTNUT,side*.153,.012,-.048,.066,.123,.117,7)
        m.rod(_TEAL,(side*.112,.969,.101),(side*.107,1.093,-.027),.044)
    m.extend((x-.072,y+1.263,z,*tail) for x,y,z,*tail in bob.turn(.34))
    m.rod(_SKIN,(.155,1.,0.),(.371,.79,.168),.075,.061)
    m.rod(_SKIN,(.371,.79,.168),(.45,.806,.413),.057,.05)
    m.oval(_SKIN,.45,.806,.422,.067,.074,.076,8)
    hoop = _Toy()
    hoop.rod(_WOOD,(0.,0.,-.021),(0.,0.,.014),.291,sides=36)
    hoop.rod(_IVORY,(0.,0.,.014),(0.,0.,.018),.267,sides=36)
    hoop.box(_HONEY,0.,.297,0.,.079,.03,.044)
    hoop.rod(_INK,(-.069,.305,0.),(.069,.305,0.),.008)
    for s in (-1,1):
        for color,points in (
            (_BLUE,((0.,.222),(.047,.038),(.037,-.16),(0.,-.16))),
            (_INK,((.023,.109),(.214,-.067),(.214,-.104),(.034,-.075))),
            (_RED,((.024,-.071),(.109,-.167),(.102,-.191),(.024,-.155))),
        ):
            hoop.panel(color,_FRONT,*((s*x,y,.022) for x,y in points))
        for i in range(6):
            x = .052+.026*i
            hoop.rod(_TEAL,(s*x,.096-x,.025),(s*(x+.016),.08-x,.025),.005,sides=5)
        hoop.rod(_CONE,(s*.018,-.165,.023),(s*.018,-.222,.023),.011,.002)
    hoop.oval(_MINT,0.,.088,.024,.017,.053,.006,8)
    m.extend((x+.171,y+.91,z+.433,*tail) for x,y,z,*tail in hoop)
    needle = _Toy()
    needle.rod(_RED,(0.,0.,0.),(-.123,0.,.054),.006)
    needle.rod(_STEEL,(-.123,0.,.054),(-.04,0.,.012),.009,.001)
    needle.oval(_SKIN,-.147,0.,.054,.062,.058,.058,8)
    return {"stitcher":m, "needle":needle}


def _lights():
    m, bulbs, clip = _Toy(), _Toy(), _Toy()
    m.shadow(0.,1.21,.947)
    for s in (-1,1):
        x = s*.346
        for k in (-1,1):
            m.rod(_HONEY,(x,0.,k*.581),(x,1.405,k*.062),.044)
            m.box(_INK,x,.051,k*.581,.126,.102,.149)
        m.box(_STEEL,x,.667,0.,.054,.063,.713)
        m.rod(_HONEY,(x,1.03,.036),(x,2.034,.036),.034)
        m.rod(_ALLOY,(x,2.034,.036),(x,2.034,.451),.034)
        m.rod(_ALLOY,(x,2.034,.451),(x,1.03,.451),.034)
    for i in range(1,5):
        m.box(_ALLOY,0.,.26*i,.58-.094*i,.68,.059,.178)
    m.box(_BLUE,0.,1.059,0.,.743,.074,.69)
    _standing(m,_RED,1.096)
    m.extend((x,y+2.51,z,*tail) for x,y,z,*tail in _head(_SAND).turn(.5))
    m.oval(_RED,0.,2.689,-.029,.208,.162,.203)
    m.rod(_IVORY,(0.,2.608,0.),(0.,2.671,0.),.213)
    m.oval(_IVORY,-.129,2.834,-.069,.071,.068,.066,8)
    m.hose(_RED,.065,(-.158,2.244,0.),(-.277,2.14,.224),(-.346,2.03,.304))
    m.oval(_IVORY,-.346,2.033,.304,.064,.066,.071,8)
    # Independent festive rail under the trailing edge. One hand on the
    # platform guard, the other clipping the last bulb onto its socket.
    for s in (-1,1):
        m.rod(_STEEL,(s*2.,0.,.252),(s*2.,2.996,.252),.034)
        m.box(_STEEL,s*2.,.036,.252,.41,.072,.41)
    for i in range(-8,9):
        x = .25*i
        y = 2.97-.172*abs(sin(x*pi/2))
        if i>-8:
            m.rod(_INK,prev,(x,y,.252),.012)
        prev = (x,y,.252)
        m.rod(_INK,prev,(x,y-.085,.252),.026)
        if i != 2:
            bulbs.oval((_PINK,_LIME,_HONEY,_MINT)[i%4],x,y-.117,.252,.049,.071,.049,8)
    clip.rod(_RED,(0.,0.,0.),(.098,.192,.149),.069,.056)
    clip.oval(_IVORY,.103,.209,.149,.061,.067,.061,8)
    clip.oval(_HONEY,.137,.297,.149,.05,.071,.05,8)
    m.rod(_RED,(.16,2.254,0.),(.363,2.433,.103),.08,.071)
    return {"ladder":m, "glow_festoon":bulbs, "glow_clip":clip}


# A single wheel on a slalom. Steering follows the tangent, and the rider
# banks into the turn in proportion to the transverse acceleration.
_SPEED, _SWEEP, _RATE = 2.23, .335, 2.47


def _ride(t):
    phase = _RATE*t
    vz = _RATE*_SWEEP*cos(phase)
    yaw = -atan2(vz,_SPEED)
    bank = atan2(-_SWEEP*_RATE**2*sin(phase)*cos(yaw),9.81)
    # Raise the axle by the projected width of the leaning tire.
    return (5.55+_SPEED*t,_GROUND+.167*cos(bank)+.098*abs(sin(bank)),
            5.75+_SWEEP*sin(phase)), (yaw,bank)


def _stroke(s,t):
    d = .106*sin(6.2*t+.36*s)+.033*sin(3.1*t)
    return .165+.8*sin(.56)*d,1.36+.6*d,.267-.8*cos(.56)*d


def _needle(t):
    return -.18+.77*sin(t*4.7)


def _arm(part,t):
    """Two-link reach. Solve the elbow in the plane of the hand and gravity."""
    if part.endswith("sew"):
        a = _needle(t)
        start = (-.16,.991,0.)
        hand = (.014-.147*cos(a),.896-.147*sin(a),.513)
        length = .301
        base = 7.65
    else:
        s = -1 if part.endswith("left") else 1
        x,y,z = _stroke(s,t)
        start = (-.151,1.147,.051)
        hand = (x-.305*sin(.56),y-.204,z+.305*cos(.56))
        length = .365
        base = 7.6+s*.614
    dx,dy,dz = (b-a for a,b in zip(start,hand))
    yaw = -atan2(dz,dx)
    bend = acos(min(1.,hypot(dx,dy,dz)/(2*length)))
    angle = atan2(dy,hypot(dx,dz))-bend
    x,y,z = start
    if part.startswith("fore_"):
        x += length*cos(angle)*cos(yaw)
        y += length*sin(angle)
        z -= length*cos(angle)*sin(yaw)
        angle += 2*bend
    return (base+x,_GROUND+y,5.7+z),angle,yaw


def _sports():
    # Fixed support points. The free leg rises around the hip, the gi bows at the belt.
    beam, pose, leg, mat, gi = (_Toy() for _ in range(5))
    beam.box(_TEAL,0.,.05,0.,3.32,.10,1.38)
    for s in (-1,1):
        beam.box(_PLUM,1.13*s,.33,0.,.085,.46,.18)
        beam.box(_HONEY,1.13*s,.135,0.,.19,.07,.95)
    beam.box(_SAND,0.,.63,0.,3.06,.14,.21)
    pose.rod(_INK,(0.,.065,0.),(0.,.614,0.),.05,.082)
    pose.box(_IVORY,.018,.036,0.,.161,.072,.105)
    _shirt(pose,_PLUM,1.)
    pose.rod(_MINT,(0.,.59,0.),(0.,.67,0.),.16)
    leg.rod(_INK,(0.,0.,0.),(0.,-.56,0.),.079,.049)
    leg.box(_IVORY,.02,-.58,0.,.147,.073,.099)
    mat.box(_BLUE,0.,.046,0.,2.64,.092,1.75)
    mat.box(_CONE,0.,.098,0.,2.22,.012,1.4)
    _shirt(gi,_IVORY,.42)
    for s in (-1,1):
        pose.rod(_PINK,(s*.136,1.,0.),(s*.547,1.28,.04),.068,.045)
        pose.box(_SKIN,s*.566,1.292,.04,.094,.086,.083)
        mat.rod(_IVORY,(s*.266,.19,0.),(s*.073,.824,0.),.089,.113)
        mat.box(_SKIN,s*.266,.149,.028,.143,.09,.216)
        gi.rod(_IVORY,(s*.136,.417,0.),(s*.313,.215,.176),.094,.086)
        gi.rod(_IVORY,(s*.313,.215,.176),(s*.123,.328,.311),.088,.067)
        gi.box(_SKIN,s*.096,.345,.323,.112,.108,.116)
        gi.rod(_BLUE,(s*.102,.457,.106),(-s*.106,.154,.142),.021)
        gi.rod(_INK,(0.,.047,.173),(s*.123,-.084,.209),.024)
    gi.rod(_INK,(0.,.01,0.),(0.,.084,0.),.182)
    # Use the same faces as the gymnast and the violinist.
    for body,hair,y in ((pose,_GOLD,1.232),(gi,_SAND,.66)):
        body.extend((x,yy+y,z,*tail) for x,yy,z,*tail in _head(hair))
    pose.oval(_GOLD,.151,1.368,-.076,.101,.115,.107,7)
    return dict(beam=beam, balance=pose, lift=leg, dojo=mat, gi=gi)


def parts(variant):
    meshes = _board() | _bar() | _story() | _duet() | _embroidery() | _lights()
    meshes.update(_sports())
    for side,color in (("left",_BLUE),("right",_PLUM),("sew",_SKIN)):
        length = .301 if side=="sew" else .365
        upper, fore = _Toy(), _Toy()
        upper.rod(color,(0.,0.,0.),(length,0.,0.),.077,.061)
        fore.oval(_SKIN,0.,0.,0.,.062,.062,.062,7)
        fore.rod(_SKIN,(0.,0.,0.),(length,0.,0.),.061,.042)
        meshes["upper_"+side],meshes["fore_"+side] = upper,fore
    return {"performer_"+key:mesh for key,mesh in meshes.items()}


def poses(name,t,variant):
    if name == "Single wheel":
        pos,_ = _ride(t)
        yield "performer_shadow",(pos[0],_GROUND,pos[2])
        yield "performer_board",pos
        yield "performer_tire",pos
    elif name == "High bar":
        yield "performer_mat",(7.6,_GROUND,5.65)
        yield "performer_gymnast",(7.6,_GROUND+2.12,5.65)
    elif name == "Balance beam":
        yield "performer_beam",(7.6,_GROUND,5.65)
        yield "performer_balance",(7.6,_GROUND+.70,5.65)
        yield "performer_lift",(7.69,_GROUND+1.31,5.65)
    elif name == "Mat practice":
        yield "performer_dojo",(7.6,_GROUND,5.65)
        yield "performer_gi",(7.6,_GROUND+.80,5.65)
    elif name == "Story time":
        yield "performer_reader",(7.65,_GROUND,5.7)
        yield "performer_story_head",(7.65,_GROUND+1.236,5.7)
        yield "performer_book",(7.65,_GROUND+.92+.023*sin(3*t),6.148)
    elif name == "Duet":
        yield "performer_players",(7.6,_GROUND,5.7)
        for s,player in ((-1,"left"),(1,"right")):
            x,y,z = _stroke(s,t)
            yield "performer_bow",(7.6+s*.614+x,_GROUND+y,5.7+z)
            for part in ("upper_"+player,"fore_"+player):
                yield "performer_"+part,_arm(part,t)[0]
    elif name == "Stitch by stitch":
        yield "performer_stitcher",(7.65,_GROUND,5.7)
        yield "performer_needle",(7.664,_GROUND+.896,6.159)
        for part in ("upper_sew","fore_sew"):
            yield "performer_"+part,_arm(part,t)[0]
    elif name == "Light crew":
        yield "performer_ladder",(8.2,_GROUND,3.75)
        yield "performer_glow_festoon",(8.2,_GROUND,3.75)
        yield "performer_glow_clip",(8.563,_GROUND+2.433,3.853)


def yaw_bank(part,t):
    key = part.removeprefix("performer_")
    if key=="gi":
        return 0., .67*sin(pi*min(1.,t/2.))**2 + .22*sin(5.*max(0.,t-2.))**2
    if key in ("board","tire","shadow"):
        yaw,bank = _ride(t)[1]
        return yaw,0. if key=="shadow" else bank
    if key.startswith(("upper_","fore_")):
        return _arm(key,t)[2],0.
    if key=="story_head":
        return .211*sin(4.17*t), .346+.105*cos(2.25*t)
    if key=="book":
        return .045*sin(2.1*t), .191
    return 0.,0.


def spin(part,t):
    key = part.removeprefix("performer_")
    if key=="lift":
        return .08+1.71*sin(pi*min(1.,t/4.45))**2
    if key=="gi":
        return .23*sin(5.*max(0.,t-2.))
    if key=="board":
        return -.041+.049*cos(_RATE*t)
    if key=="tire":
        # Arc length through fourth order in the ratio of lateral to
        # longitudinal speed, integrated from sqrt(1 + k*cos(phase)**2).
        k = (_SWEEP*_RATE/_SPEED)**2
        phase = _RATE*t
        length = ((1+k/4-3*k*k/64)*t + (k/8-k*k/32)*sin(2*phase)/_RATE
                  - k*k*sin(4*phase)/(256*_RATE))
        return -_SPEED*length/.167
    if key=="gymnast":
        return 1.028*sin(2.86*t-.83)
    if key=="needle":
        return _needle(t)
    if key.startswith(("upper_","fore_")):
        return _arm(key,t)[1]
    if key=="glow_clip":
        return -1.19*(1.-min(1.,t/3.25))**2*(1.+.18*sin(6*t))
    if key=="book":
        return .053*sin(2.31*t)
    return 0.


def camera(name,t,f):
    """Track each close-up between the HUD header and lower data strip."""
    if name=="Single wheel":
        (x,y,z),_ = _ride(t)
        return (x+1.45-.351*t,-2.26,8.54), (x+.13,-2.602,z), .865
    if name in ("Balance beam","Mat practice"):
        angle = .61-.22*t
        target = (7.6,_GROUND+(1.125 if name=="Balance beam" else .92),5.65)
        return (7.6+3.42*sin(angle),-1.51,5.65+3.42*cos(angle)),target,.81
    if name=="High bar":
        return (10.24+.164*t,-1.5,8.12-.2*t), (7.6,-2.175,5.65), .707
    if name=="Light crew":
        return (9.77+.208*t,-1.067,7.77), (8.2,-1.803,3.75), .886
    if name=="Duet":
        return (8.94+.163*t,-1.94,8.31), (7.66,-2.334,5.854), .754
    if name=="Story time":
        return (8.08-.167*t,-2.136,8.346-.247*t), (7.65,-2.631+.046*t,5.965), .717
    return (7.193+.151*t,-2.143,8.07-.113*t), (7.726,-2.514+.018*t,5.957), .707
