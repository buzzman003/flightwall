"""Mapped terminal, hangar and skyline footprints for airport panoramas.

Footprints and some heights come from public geography. Other heights,
glazing and lights are illustrations. Unpositioned scenes use a generic set.
The GPU holds at most one field's geometry per context.
"""
from array import array
from ctypes import c_void_p
from functools import lru_cache
import json
import math
import re

from .aircraft_mesh import FORWARD_PLUG, _panel, _rod
from .flight_surface import GATE_PHASES, TAXI_PHASES, airfield, unpositioned
from .operating_map import ASSETS
from .terminal_architecture import DESIGNS, accents, city_blocks, concourse


def _backdrop(gate, style=None):
    """Stage scenery in model space. No geographic features or named stands."""
    def block(x1, z1, x2, z2):
        return "", [(x1,z1), (x2,z1), (x2,z2), (x1,z2), (x1,z1)]
    if gate and style in DESIGNS:
        # Keep the plane and jet bridge in their own coordinate frame.
        # These are scenic sets, never a claim about an assigned stand.
        hall = block(-175,-96,175,-42)
        if style in ("SLC", "ATL", "DTW"):
            # Linear concourse and the next parallel pier across the apron.
            wings = [block(-400,220,400,259), block(-215,-190,215,-142)]
        elif style in ("NAS", "RDU", "IND"):
            wings = [("",[(side*x,z) for x,z in
                          ((59,-42),(104,-42),(212,73),(174,93),(59,-42))]) for side in (-1,1)]
        elif style in ("SEA", "SFO", "MSP"):
            wings = [block(-132,-42,-93,106), block(100,9,178,124)]
        else:
            wings = [block(94,-42,141,99), block(-196,42,-103,88)]
        return {"ways": {"terminal": [hall, *wings],
                         "hangar": [block(-240,140,-170,204), block(198,127,306,221)]}}
    if gate:
        return {"ways": {"terminal": [block(-150,-83,155,-42), block(88,-42,124,54),
                                      block(-124,-42,-88,54)],
                         "hangar": [block(140,64,211,145)]}}
    return {"ways": {"terminal": [block(134,-430,182,528), block(-288,170,-162,242)],
                     "hangar": [block(-248,i,-176,i+68) for i in range(-425,166,95)]}}


def ramp_parts(aircraft_type):
    """Original apron props. Positions relative to the parked model only."""
    steel, silver, rubber = (.32,.4,.49), (.78,.84,.9), (.05,.06,.08)
    glass, safety = (.08,.24,.36), (1.,.44,.045)
    bridge, cart, light = [], [], []
    def box(out, color, x, y, z, width, height, length):
        # y is height above the pavement.
        centre, half = (x,y-3.45,z), (width*.5,height*.5,length*.5)
        for k in range(3):
            for side in (-1, 1):
                direction = [0,0,0]
                direction[k] = side
                points = []
                for i,j in ((1,1),(-1,1),(-1,-1),(1,-1)):
                    signs = [side,i,j]
                    points.append(tuple(c+h*signs[(a-k)%3] for a,(c,h) in enumerate(zip(centre,half))))
                _panel(out, color, direction, *points)

    # Enclosed jet bridge with a ribbed cab at the forward port door.
    door = -16.08 + (FORWARD_PLUG if aircraft_type == "B738" else 0.)
    length = 43.+door
    centre = door-length*.5
    box(bridge, silver, -7,3.96,centre, 2.8,2.75,length)
    box(bridge, glass, -7,4.07,centre, 2.84,1.48,length-.4)
    for i in range(1, int(length), 2):
        box(bridge, steel, -7,4.07,door-i, 2.91,1.62,.1)
    box(bridge, silver, -5.4,3.96,door, 5.7,2.84,3.1)
    box(bridge, glass, -5.45,4.12,door, 5.62,1.53,3.12)
    for i in range(7):
        box(bridge, steel if i%2 else rubber, -2.55+i*.13,3.93,door, .14,2.87,2.58)
    for z in (door, -37):
        box(bridge, steel, -7,1.45,z, 1.,2.9,1.2)
        box(bridge, safety, -7,.38,z, 2.4,.32,1.45)
    cones = []
    for x,z in ((-18.9,5.), (18.9,5.), (-5.,-8.5), (5.,-8.5)):
        box(cones, rubber, x,.04,z, .5,.08,.5)
        _rod(cones, safety, (x,-3.37,z),(x,-2.67,z), .23,.038)
        _rod(cones, silver, (x,-3.03,z),(x,-2.87,z), .146,.105)

    # A baggage tractor and two linked carts travel along a service lane.
    for i,z in enumerate((0.,4.1,7.55)):
        box(cart, steel, 0.,.52,z, 1.81,.34,3.9 if not i else 3.)
        for axle in (z-.95,z+.95):
            _rod(cart, rubber, (-1.,-3.08,axle),(1.,-3.08,axle),.37)
            _rod(cart, silver, (-1.01,-3.08,axle),(1.01,-3.08,axle),.19)
        if i:
            box(cart, silver, 0.,1.31,z, 1.79,1.23,2.8)
            box(cart, glass, 0.,1.32,z, 1.82,.92,2.55)
            box(cart, safety, 0.,.85,z, 1.90,.12,2.94)
            box(cart, rubber, 0.,.44,z-1.92, .16,.15,1.04)
    box(cart, safety, 0.,.93,0., 1.85,.6,3.84)
    box(cart, glass, 0.,1.74,-.34, 1.73,1.05,1.8)
    for z in (-1.21, -.1, .5):
        box(cart, silver, 0.,1.77,z, 1.75,1.16,.077)
    box(cart, silver, 0.,2.33,-.34, 1.83,.15,2.)
    box(light, safety, 0.,2.54,-.34, .28,.28,.28)
    return {"jetbridge": bridge, "cones": cones, "baggage": cart, "warning": light}


_VS = """
#version 120
uniform vec3 eye, rightV, upV, lookV;
uniform vec2 fov;
varying vec3 offset, normal, facade;
varying float height;
void main() {
    offset = gl_Vertex.xyz-eye;
    offset.y -= dot(offset.xz,offset.xz) / 12742000.;
    normal = gl_Normal;
    facade = gl_MultiTexCoord0.xyz;
    height = gl_Vertex.y;
    float z = dot(offset,lookV);
    gl_Position = vec4(dot(offset,rightV)/fov.x,dot(offset,upV)/fov.y,
                       1.00006*z-1.,z);
}
"""

_FS = """
#version 120
uniform vec3 sun, glazing, cladding;
uniform vec2 bays;
uniform float brightness, obscuration;
varying vec3 offset, normal, facade;
varying float height;
float opening(float coordinate, float pitch, float width, float pixel) {
    float dist = abs(mod(coordinate+.5*pitch,pitch)-.5*pitch);
    float line = 1.-smoothstep(max(0.,width-pixel),width+pixel,dist);
    return 1.-line*min(1.,2.*width/max(.01,pixel));
}
void main() {
    float day = smoothstep(-.14,.067,sun.y);
    float direct = max(0.,dot(normal,sun));
    float distanceM = length(offset);
    float along = facade.x, top = facade.y;
    float dx = max(.01,fwidth(along)), dy = max(.01,fwidth(height));
    float detail = (1.-smoothstep(160.,800.,distanceM))*(1.-smoothstep(.7,2.,dx));
    vec3 paint = vec3(.68,.71,.74);
    vec3 light = vec3(0.);
    if (facade.z > 2.5) {
        // Thin, two-sided steel, luminous fabric, and shaded glass.
        direct = abs(dot(normal,sun));
        paint = vec3(.88,.91,.94);
        if (facade.z > 5.5) {
            light = vec3(.26,.68,.98);
        } else if (facade.z > 4.5) {
            paint = glazing * .86;
            light = vec3(.95,.72,.43)*mix(.38,.68,opening(along,3.,.09,dx));
        } else if (facade.z > 3.5) {
            paint = vec3(.72,.81,.9);
            light = mix(vec3(.12,.59,.91),vec3(.62,.21,.82),smoothstep(-1570.,-1470.,along));
        }
    } else if (facade.z > 1.5) {
        // A stable facade pattern, with lit floors tapering to a single
        // distant glow before the window grid can shimmer at subpixel sizes.
        float seed = fract(sin(top*.83+normal.x*3.)*401.3);
        float glass = smoothstep(11.,53.,top);
        float windows = opening(along,4.2,.45,dx)*opening(height,3.4,.51,dy);
        float floorGlow = fract(sin(floor(height/3.4)*7.7+floor(along/8.4)*3.7+seed)*871.);
        float closeup = 1.-smoothstep(.7,2.2,max(dx,dy));
        vec3 stone = mix(vec3(.28,.29,.34),vec3(.77,.68,.53),seed);
        vec3 pane = mix(vec3(.08,.17,.23),vec3(.39,.65,.80),height/top);
        paint = mix(stone,pane,glass*mix(.72,windows,closeup));
        light = mix(vec3(1.,.58,.20),vec3(.55,.83,1.),seed)
                *mix(.14,windows*step(.62,floorGlow),closeup);
        if (normal.y > .5) { paint = stone*.71; light = vec3(0.); }
    } else if (normal.y > .5) {
        // Muted seams in the metal roof.
        if (facade.z < .5) paint = cladding;
        paint *= .89-.11*detail*(1.-opening(along,2.,.075,dx));
        if (facade.z < .5 && bays.y > .5) {
            float strip = 1.-opening(along,33.,1.65,dx);
            paint = mix(paint,glazing,strip*.68);
            light = vec3(.46,.38,.25)*strip;
        }
    } else if (height < top-1.) {
        if (facade.z < .5) {
            // Upper curtain wall with mullions, warm interior, lower apron.
            vec3 reflected = reflect(offset/distanceM,normal);
            float interior = .5+.5*sin(floor(along/10.2)*3.);
            float highlight = pow(max(0.,dot(reflected,sun)),36.);
            vec3 glass = mix(glazing*.29,glazing,height/top);
            glass += .08*interior+.2*max(0.,reflected.y)+.7*highlight;
            float bay = opening(along,bays.x,.076,dx)*opening(height,3.2,.09,dy);
            float pier = 1.-opening(along,bays.x*4.,.23,dx);
            vec3 frame = cladding;
            if (bays.y > .5) {
                float diag = abs(mod(along,bays.x*4.)-bays.x*2.);
                float brace = abs(diag-.56*(height-3.));
                pier = max(pier,(1.-smoothstep(.14,.24+dx,brace))*detail);
                if (bays.y > 1.5) frame = vec3(.81,.51,.27);
            }
            bay *= 1.-pier;
            paint = mix(frame,glass,(.91+.09*detail)*mix(.91,bay,detail));
            light = vec3(.95,.68,.34)*mix(.42,bay*(.25+.6*interior),detail);
            if (height < 3.2) {
                paint = mix(cladding*.63,vec3(.13,.17,.21),opening(along,bays.x*4.,2.,dx)*.63);
                light *= .07;
            }
        } else {
            // Broad ribbed hangar doors with an upper strip of glazing.
            paint *= .66-.09*detail*(1.-opening(height,.8,.05,dy));
            paint *= .63+.37*opening(along,24.,.27,dx);
            if (height > top-3.5) {
                paint = vec3(.19,.28,.34);
                light = vec3(.75,.67,.52);
            }
        }
        paint *= .42+.58*smoothstep(0.,1.8,height);
    } else if (height < top-.55) {
        paint = vec3(.15,.23,.32);
        light = vec3(.52,.79,1.);
    } else if (facade.z < .5) { paint = cladding; }
    vec3 color = paint*(.16+day*(.51+.46*direct))+light*(1.-day);
    vec3 haze = mix(vec3(.04,.07,.11),vec3(.68,.79,.85),day);
    float cover = .23*smoothstep(180.,2900.,distanceM)+.77*smoothstep(3500.,24000.,distanceM);
    cover = 1.-(1.-cover)*exp(-distanceM*obscuration);
    gl_FragColor = vec4(brightness*mix(color,haze,cover),1.);
}
"""


def _turn(a, b, c):
    return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])


def _roof(line):
    """Ear-clip a closed ring. A fan would bridge concave terminal arms."""
    if not 4 <= len(line) <= 513 or line[0] != line[-1]:
        return [], []
    points = []
    for x, z in line[:-1]:
        if not (-20000 <= x <= 20000 and -20000 <= z <= 20000):
            return [], []
        if not points or points[-1] != (x, z):
            points.append((x, z))
    if len(set(points)) != len(points):
        return [], []
    area = sum(_turn((0, 0), points[i-1], p) for i, p in enumerate(points))
    if abs(area) < 24:
        return [], []
    if area < 0:
        points.reverse()
    ring = points.copy()
    triangles = []
    while len(ring) > 2:
        for i, b in enumerate(ring):
            a, c = ring[i-1], ring[(i+1) % len(ring)]
            bend = _turn(a, b, c)
            if bend < 0:
                continue
            if bend:
                if any(_turn(a,b,p) >= 0 and _turn(b,c,p) >= 0 and _turn(c,a,p) >= 0
                       for p in ring if p not in (a,b,c)):
                    continue
                triangles.append((a,b,c))
            del ring[i]
            break
        else:
            return [], []
    return points, triangles


@lru_cache(maxsize=2)
def _skyline(code, origin):
    """Optional art only. Reject mismatched or malformed files as a unit."""
    if not re.fullmatch("[A-Z]{3}", code):
        return ()
    try:
        path = ASSETS / "city" / (code + ".json")
        if path.stat().st_size > 350_000:
            return ()
        obj = json.loads(path.read_bytes())
        rows = obj["buildings"]
        if tuple(obj["origin"]) != origin or not isinstance(rows, list) or len(rows) > 1000:
            return ()
        for height, line in rows:
            if (type(height) is not int or not 3 <= height <= 650 or not isinstance(line, list)
                    or not 4 <= len(line) <= 17 or line[0] != line[-1]
                    or any(type(x) is not int or type(z) is not int or max(abs(x), abs(z)) > 20000
                           for x, z in line)):
                return ()
        return rows
    except (OSError, KeyError, ValueError, TypeError, RecursionError):
        return ()


def _mesh(ways, code=None, staged=False):
    data = array("f")
    for kind, name in enumerate(("terminal", "hangar", "city")):
        for value, line in ways.get(name, ()):
            points, roof = _roof(line)
            if kind == 0 and concourse(data, code, points, roof, staged):
                continue
            top = value if kind == 2 else (14. if name == "terminal" else 11.)
            for triangle in roof:
                for x, z in triangle:
                    data.extend((x, top, z, 0., 1., 0., x, top, kind))
            for i, b in enumerate(points):
                a = points[i-1]
                dx, dz = b[0]-a[0], b[1]-a[1]
                length = math.hypot(dx, dz)
                normal = dz/length, 0., -dx/length
                for (x,z), y, s in ((a,0.,0.), (a,top,0.), (b,top,length),
                                     (b,top,length), (b,0.,length), (a,0.,0.)):
                    data.extend((x, y, z, *normal, s, top, kind))
    if data and not staged:
        accents(data, code)
    return data


class Terminals:
    def __init__(self):
        self.site = self.program = self.style = None
        self.count = 0

    def _load(self, gl, code, field, style):
        from .flight_scene import _program
        city = _skyline(code, tuple(field.get("origin", ())))
        mesh = _mesh(dict(field["ways"], city=city_blocks(code, city)), style,
                     staged=code in ("apron", "taxi"))
        if mesh:
            if self.program is None:
                self.program = _program(gl, _VS, _FS)
                self.buffer = int(gl.glGenBuffers(1))
                self.locations = {k: gl.glGetUniformLocation(self.program, k)
                                  for k in ("eye", "rightV", "upV", "lookV", "fov", "sun", "brightness",
                                            "obscuration", "glazing", "cladding", "bays")}
            gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self.buffer)
            gl.glBufferData(gl.GL_ARRAY_BUFFER, len(mesh)*4, mesh.tobytes(), gl.GL_STATIC_DRAW)
        self.count, self.site, self.style = len(mesh)//9, code, style

    def draw(self, gl, scene, camera, sun, dim, *, site=None):
        phase = scene.get("phase")
        if scene.get("illustrative_rollout"):
            return
        if unpositioned(scene) and phase in GATE_PHASES + TAXI_PHASES:
            gate = phase in GATE_PHASES
            code = "apron" if gate else "taxi"
            style = scene.get("origin" if phase.endswith("out") else "destination")
            field = _backdrop(gate, style)
            x, z = 0., 0.
        elif site or phase in TAXI_PHASES:
            code = site or scene.get("destination" if phase=="taxi_in" else "origin")
            style = code
            field = airfield(code)
            if not field or not any(field["ways"].get(k) for k in ("terminal", "hangar")):
                return
            lon, lat = field["origin"]
            x = (scene["longitude"]-lon)*111195.*math.cos(math.radians(lat))
            z = (lat-scene["latitude"])*111195.
            dx, dz = camera.get("drift", (0.,0.)) if camera else (0.,0.)
            x, z = x+dx, z+dz
            if math.hypot(x, z) > (field["radius"]+2100 if phase in (*TAXI_PHASES,"rollout") else 24000):
                return
        else:
            return
        ex, ey, ez = camera["eye"]
        previous = int(gl.glGetIntegerv(gl.GL_CURRENT_PROGRAM))
        buffer = int(gl.glGetIntegerv(gl.GL_ARRAY_BUFFER_BINDING))
        gl.glPushAttrib(gl.GL_DEPTH_BUFFER_BIT | gl.GL_ENABLE_BIT)
        gl.glPushClientAttrib(gl.GL_CLIENT_VERTEX_ARRAY_BIT)
        try:
            if self.site != code or self.style != style:
                self._load(gl, code, field, style)
            if not self.count:
                return
            from OpenGL.raw.GL.VERSION.GL_1_1 import glVertexPointer, glNormalPointer, glTexCoordPointer
            gl.glDisable(gl.GL_BLEND)
            gl.glDisable(gl.GL_CULL_FACE)
            gl.glEnable(gl.GL_DEPTH_TEST)
            gl.glDepthMask(gl.GL_TRUE)
            gl.glClear(gl.GL_DEPTH_BUFFER_BIT)
            gl.glUseProgram(self.program)
            loc = self.locations
            design = DESIGNS.get(style, DESIGNS["ATL"])
            gl.glUniform3f(loc["glazing"], *design.glass)
            gl.glUniform3f(loc["cladding"], *design.metal)
            gl.glUniform2f(loc["bays"], design.pitch, design.brace)
            gl.glUniform3f(loc["eye"], x+ex, camera["altitude"]+ey, z+ez)
            for key in ("rightV", "upV", "lookV"):
                gl.glUniform3f(loc[key], *camera[key])
            gl.glUniform2f(loc["fov"], *camera["fov"])
            gl.glUniform3f(loc["sun"], *sun)
            gl.glUniform1f(loc["brightness"], dim)
            effects = scene.get("surface_effects") or {scene.get("weather"): 1.}
            haze = (.00185 * effects.get("fog", effects.get("mist", 0.))
                    + .000061 * effects.get("snow", 0.) + .000039 * effects.get("rain", 0.))
            gl.glUniform1f(loc["obscuration"], haze)
            gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self.buffer)
            gl.glClientActiveTexture(gl.GL_TEXTURE0)
            for state in (gl.GL_VERTEX_ARRAY, gl.GL_NORMAL_ARRAY, gl.GL_TEXTURE_COORD_ARRAY):
                gl.glEnableClientState(state)
            glVertexPointer(3, gl.GL_FLOAT, 36, c_void_p(0))
            glNormalPointer(gl.GL_FLOAT, 36, c_void_p(12))
            glTexCoordPointer(3, gl.GL_FLOAT, 36, c_void_p(24))
            gl.glDrawArrays(gl.GL_TRIANGLES, 0, self.count)
        finally:
            gl.glUseProgram(previous)
            gl.glPopClientAttrib()
            gl.glBindBuffer(gl.GL_ARRAY_BUFFER, buffer)
            gl.glPopAttrib()
