"""Original roof profiles and airport architecture for the family display.

One tessellation pass per loaded field. All coordinates are presentation
metres east and south of that field's fixed artwork origin. See docs/TERMINALS.md.
"""
from math import cos, sin, pi, hypot, floor, ceil, radians, sqrt
from typing import NamedTuple


class Design(NamedTuple):
    eave: float
    rise: float
    period: float
    axis: float      # Degrees clockwise from east along the roof section.
    glass: tuple
    metal: tuple
    pitch: float
    brace: float


# Light falls across actual roof facets. Use a long section on broad halls
# and a shorter bay rhythm on concourses, rather than repeating a texture.
DESIGNS = {
    "ATL": Design(13, 1.6,  96,   0, (.20,.37,.49), (.83,.84,.85), 3.30, 0),
    "NAS": Design(12, 6.5,  57, -26, (.05,.57,.64), (.99,.99,.97), 2.85, 1),
    "IND": Design(15, 9.0, 310,  44, (.21,.48,.61), (.87,.88,.90), 4.50, 1),
    "RDU": Design(15, 5.4,  92, -44, (.21,.40,.44), (.90,.85,.74), 4.00, 2),
    "CHS": Design(12, 2.3,  44,  18, (.12,.43,.53), (.93,.91,.83), 3.10, 0),
    "DTW": Design(16, 2.4, 110,  29, (.21,.42,.52), (.74,.81,.86), 4.75, 0),
    "GRR": Design(13, 2.3,  76,  -8, (.14,.32,.43), (.79,.84,.88), 3.80, 1),
    "LAX": Design(14, 5.8,  72,  90, (.18,.48,.58), (.96,.97,.94), 3.85, 1),
    "MSP": Design(14, 3.2, 116, -58, (.20,.36,.48), (.81,.82,.82), 3.40, 1),
    "RSW": Design(11, 2.6,  83,   8, (.16,.46,.50), (.98,.91,.76), 3.40, 0),
    "SEA": Design(15, 3.4, 130,  45, (.20,.48,.46), (.85,.90,.94), 4.10, 1),
    "SFO": Design(16, 7.2, 219,  27, (.20,.45,.55), (.92,.92,.92), 4.60, 1),
    "SLC": Design(15, 2.6, 113,  85, (.22,.42,.49), (.84,.75,.66), 4.25, 2),
}


def _strips(vertices, step):
    """Slice a convex polygon or edge at shared roof stations.

    The third coordinate is distance along the profile. Adjacent triangles
    split at identical boundaries, including the junction with the walls.
    """
    lo, hi = min(p[2] for p in vertices), max(p[2] for p in vertices)
    if len(vertices) == 2:
        a, b = vertices
        stops = range(floor(lo/step)+1, ceil(hi/step))
        start = a
        for i in (stops if a[2] < b[2] else reversed(stops)):
            end = _crossing(a, b, step*i)
            yield start, end
            start = end
        yield start, b
        return
    for i in range(floor(lo/step)+1, ceil(hi/step)):
        plane = step*i
        piece, rest = [], []
        for j, b in enumerate(vertices):
            a = vertices[j-1]
            if (a[2]-plane)*(b[2]-plane) < 0:
                middle = _crossing(a, b, plane)
                piece.append(middle)
                rest.append(middle)
            if b[2] <= plane:
                piece.append(b)
            if b[2] >= plane:
                rest.append(b)
        if len(piece) >= 3:
            yield piece
        vertices = rest
    if len(vertices) >= 3:
        yield vertices


def _crossing(a, b, at):
    f = (at-a[2])/(b[2]-a[2])
    return a[0]+f*(b[0]-a[0]), a[1]+f*(b[1]-a[1]), at


def concourse(data, code, points, roof, staged):
    spec = DESIGNS.get(code)
    if spec is None or not roof:
        return False
    xx, zz = zip(*points)
    dx, dz = max(xx)-min(xx), max(zz)-min(zz)
    span = max(dx, dz)
    if span < 45 or span > 2100:
        return False
    mid_x, mid_z = (max(xx)+min(xx))*.5, (max(zz)+min(zz))*.5
    if code == "SEA" and not staged and 215 < dx < 247 and 42 < dz < 75 and mid_z > 950:
        # The aerial walkway itself must leave the taxi lane open below.
        return True
    axis = radians(spec.axis if not staged else 0)
    cx, cz = cos(axis), sin(axis)
    run, rise, sill = spec.period, spec.rise, spec.eave
    if staged:
        run = min(230., run)
    elif code == "IND" and (mid_x > -190 or mid_z < 120):
        sill, rise, run = 12., 2.2, 77.
    elif (code == "LAX" and span < 500) or (code == "RDU" and span < 300):
        rise *= .38
    elif code == "ATL" and mid_x < -1450:
        sill, rise = 18., 3.
    if span < 115:
        rise *= .5
        sill *= .83
    station = run/10.
    def project(p):
        return p[0], p[1], (p[0]-mid_x)*cx+(p[1]-mid_z)*cz
    def height(t):
        return sill + rise*(.5+.5*cos(t*2*pi/run))
    def vertex(p, y, normal, u):
        data.extend((p[0], y, p[1], *normal, u, height(p[2]), 0.))
    for face in roof:
        for poly in _strips([project(p) for p in face], station):
            a = floor(sum(p[2] for p in poly)/len(poly)/station)*station
            slope = (height(a+station)-height(a))/station
            inv = 1/sqrt(1+slope*slope)
            normal = -cx*slope*inv, inv, -cz*slope*inv
            for j in range(2, len(poly)):
                for p in (poly[0], poly[j-1], poly[j]):
                    vertex(p, height(p[2]), normal, p[2])
    for i, end in enumerate(points):
        start = points[i-1]
        ex, ez = end[0]-start[0], end[1]-start[1]
        length = hypot(ex, ez)
        normal = ez/length, 0., -ex/length
        u = 0.
        for a,b in _strips((project(start), project(end)), station):
            v = u+hypot(b[0]-a[0],b[1]-a[1])
            ha, hb = height(a[2]), height(b[2])
            for p,y,t in ((a,0.,u),(a,ha,u),(b,hb,v),(b,hb,v),(b,0.,v),(a,0.,u)):
                vertex(p,y,normal,t)
            if length > 12:
                # Shade the upper windows with a projecting fascia. Do
                # not enlarge the footprint along the ground or seal a bay.
                depth = 3.25 if code in ("IND","SFO","NAS","RDU") else 1.25
                def lip(p, h, d):
                    return p[0]+normal[0]*d, h, p[1]+normal[2]*d
                _face(data,3,lip(a,ha,0),lip(b,hb,0),lip(b,hb,depth),lip(a,ha,depth))
                _face(data,3,lip(a,ha,depth),lip(b,hb,depth),
                      lip(b,hb-.46,depth),lip(a,ha-.46,depth))
                if code in ("GRR","CHS","SLC","MSP","DTW"):
                    for y in (7., 9.75):
                        _face(data,3,lip(a,y,0),lip(b,y,0),lip(b,y,1.2),lip(a,y,1.2))
            u = v
    return True


# Some mapped *roof* outlines also appear among city buildings. Substituting
# a full-height slab there would completely bury a custom structure. Match
# only that artwork's envelope, not its position in the building file.
_REPLACED = {
    "LAX": ((457, 560, -234, -131),),
    "ATL": ((-1652, -1389, -394, -337), (-1652, -1389, -573, -518)),
}


def city_blocks(code, rows):
    if code not in _REPLACED:
        return rows
    def replaced(points):
        x,z = zip(*points)
        bounds = min(x), max(x), min(z), max(z)
        return any(all(abs(a-b) <= 2 for a,b in zip(bounds, site)) for site in _REPLACED[code])
    return [r for r in rows if not replaced(r[1])]


# Special structures use the same interleaved buffer and draw call.
# Material IDs 3, 4, 5, 6 mean steel, translucent canopy, glass and trim.
def _face(data, mat, a,b,c,d):
    x,y,z = (q-p for p,q in zip(a,b))
    i,j,k = (q-p for p,q in zip(a,d))
    nx,ny,nz = y*k-z*j, z*i-x*k, x*j-y*i
    size = hypot(nx,ny,nz)
    if size < .0001:
        return
    for v in (a,b,c,c,d,a):
        data.extend((*v, nx/size,ny/size,nz/size, v[0]+v[2],v[1],mat))


def _beam(data, a,b, half, mat=3):
    # Crossed faces for slender struts visible from either side.
    for axis in (0,1,2):
        def edge(p,d):
            x, y, z = p
            return x+(d if axis == 0 else 0), max(0.,y+(d if axis == 1 else 0)), z+(d if axis == 2 else 0)
        _face(data,mat,edge(a,-half),edge(b,-half),edge(b,half),edge(a,half))


def accents(data, code):
    if code == "ATL":
        for sign, curb in ((-1,-518),(1,-394)):
            def point(x,i):
                t = i*pi/12
                return x, 10+12*sin(t), curb+sign*28*(1-cos(t))
            for j in range(13):
                x = -1652+j*22
                for i in range(12):
                    a,b = point(x,i),point(x,i+1)
                    if j < 12:
                        _face(data,4,a,b,point(x+22,i+1),point(x+22,i))
                    _beam(data,a,b,.45)
                _beam(data,point(x,12),(x,0,curb+sign*56),.5)
    elif code == "SEA":
        # Sloping approaches to the high, enclosed span from S.
        def bridge(s,y,w):
            return 674+s, y+min(26., s*.38, (260-s)*.38), 1001-s*.09+w
        for j in range(26):
            a,b = j*10,j*10+10
            for w in (-7,7):
                for y,h,m in ((9,11,3),(11,15,5),(15,17,3)):
                    _face(data,m,bridge(a,y,w),bridge(b,y,w),bridge(b,h,w),bridge(a,h,w))
                _beam(data,bridge(a,10,w),bridge(a,16,w),.22)
            for y in (9,17):
                _face(data,3,bridge(a,y,-7),bridge(b,y,-7),bridge(b,y,7),bridge(a,y,7))
        for s in (44,216):
            for w in (-5,5):
                for side in (-1,1):
                    _beam(data,bridge(s+side*16,9,w), (674+s,0,1001-s*.09+w),1.55)
    elif code == "LAX":
        def rim(i,r,y):
            return 508+r*cos(i*pi/20), y, -182+r*sin(i*pi/20)
        for i in range(40):
            for r,y,r2,h,mat in ((5,0,5,16,3),(5,16,19,21,3),(19,21,18,25,5),
                                  (18,25,20,26,6),(20,26,0,29,3)):
                _face(data,mat,rim(i,r,y),rim(i+1,r,y),rim(i+1,r2,h),rim(i,r2,h))
            if i < 20:
                for axis in (-1,9):
                    def arch(j):
                        f = j/10-1
                        return rim(axis,51*f,41*(1-f*f))
                    _beam(data,arch(i),arch(i+1),1.2)
