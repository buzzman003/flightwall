"""Mapped terminal and hangar footprints for airport panoramas.

Only the floor plans come from the field tiles. Heights, glazing and lights
are illustrations. An unpositioned scene uses a separate, generic set.
The GPU holds at most one field's geometry per context.
"""
from array import array
from ctypes import c_void_p
import math

from .aircraft_mesh import FORWARD_PLUG, _panel, _rod
from .flight_surface import GATE_PHASES, TAXI_PHASES, airfield, unpositioned


def _backdrop(gate):
    """Stage scenery in model space. No geographic features or named stands."""
    def block(x1, z1, x2, z2):
        return "", [(x1,z1), (x2,z1), (x2,z2), (x1,z2), (x1,z1)]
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
    for x,z in ((-18.9,5.), (18.9,5.), (-5.,-8.5), (5.,-8.5), (0.,-22.8)):
        box(bridge, rubber, x,.04,z, .5,.08,.5)
        _rod(bridge, safety, (x,-3.37,z),(x,-2.67,z), .23,.038)
        _rod(bridge, silver, (x,-3.03,z),(x,-2.87,z), .146,.105)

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
    return {"jetbridge": bridge, "baggage": cart, "warning": light}


_VS = """
#version 120
uniform vec3 eye, rightV, upV, lookV;
uniform vec2 fov;
varying vec3 offset, normal, facade;
varying float height;
void main() {
    offset = gl_Vertex.xyz-eye;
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
uniform vec3 sun;
uniform float brightness;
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
    if (normal.y > .5) {
        // Muted seams in the metal roof.
        paint *= .82-.07*detail*(1.-opening(along,4.,.12,dx));
    } else if (height < top-1.) {
        if (facade.z < .5) {
            // Upper curtain wall with mullions, warm interior, lower apron.
            vec3 reflected = reflect(offset/distanceM,normal);
            float interior = .5+.5*sin(floor(along/10.2)*3.);
            float highlight = pow(max(0.,dot(reflected,sun)),36.);
            vec3 glass = mix(vec3(.07,.14,.19),vec3(.26,.52,.69),height/top);
            glass += .08*interior+.2*max(0.,reflected.y)+.7*highlight;
            float bay = opening(along,3.4,.066,dx)*opening(height,3.2,.09,dy);
            paint = mix(paint,glass,(.91+.09*detail)*mix(.91,bay,detail));
            light = vec3(.95,.68,.34)*mix(.42,bay*(.25+.6*interior),detail);
            if (height < 3.2) { paint *= .67; light *= .4; }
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
    }
    vec3 color = paint*(.16+day*(.51+.46*direct))+light*(1.-day);
    vec3 haze = mix(vec3(.04,.07,.11),vec3(.68,.79,.85),day);
    float cover = .35*smoothstep(150.,2000.,distanceM)+.65*smoothstep(2400.,15500.,distanceM);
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


def _mesh(ways):
    data = array("f")
    for kind, name in enumerate(("terminal", "hangar")):
        for _, line in ways.get(name, ()):
            points, roof = _roof(line)
            top = 14. if name == "terminal" else 11.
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
    return data


class Terminals:
    def __init__(self):
        self.site = self.program = None
        self.count = 0

    def _load(self, gl, code, field):
        from .flight_scene import _program
        mesh = _mesh(field["ways"])
        if mesh:
            if self.program is None:
                self.program = _program(gl, _VS, _FS)
                self.buffer = int(gl.glGenBuffers(1))
                self.locations = {k: gl.glGetUniformLocation(self.program, k)
                                  for k in ("eye", "rightV", "upV", "lookV", "fov", "sun", "brightness")}
            gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self.buffer)
            gl.glBufferData(gl.GL_ARRAY_BUFFER, len(mesh)*4, mesh.tobytes(), gl.GL_STATIC_DRAW)
        self.count, self.site = len(mesh)//9, code

    def draw(self, gl, scene, camera, sun, dim, *, site=None):
        phase = scene.get("phase")
        if scene.get("illustrative_rollout"):
            return
        if unpositioned(scene) and phase in GATE_PHASES + TAXI_PHASES:
            gate = phase in GATE_PHASES
            code = "apron" if gate else "taxi"
            field = _backdrop(gate)
            x, z = 0., 0.
        elif site or phase in TAXI_PHASES:
            code = site or scene.get("destination" if phase=="taxi_in" else "origin")
            field = airfield(code)
            if not field or not any(field["ways"].get(k) for k in ("terminal", "hangar")):
                return
            lon, lat = field["origin"]
            x = (scene["longitude"]-lon)*111195.*math.cos(math.radians(lat))
            z = (lat-scene["latitude"])*111195.
            dx, dz = camera.get("drift", (0.,0.)) if camera else (0.,0.)
            x, z = x+dx, z+dz
            if math.hypot(x, z) > field["radius"]+(2100 if phase in (*TAXI_PHASES,"rollout") else 10000):
                return
        else:
            return
        ex, ey, ez = camera["eye"]
        previous = int(gl.glGetIntegerv(gl.GL_CURRENT_PROGRAM))
        buffer = int(gl.glGetIntegerv(gl.GL_ARRAY_BUFFER_BINDING))
        gl.glPushAttrib(gl.GL_DEPTH_BUFFER_BIT | gl.GL_ENABLE_BIT)
        gl.glPushClientAttrib(gl.GL_CLIENT_VERTEX_ARRAY_BIT)
        try:
            if self.site != code:
                self._load(gl, code, field)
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
            gl.glUniform3f(loc["eye"], x+ex, camera["altitude"]+ey, z+ez)
            for key in ("rightV", "upV", "lookV"):
                gl.glUniform3f(loc[key], *camera[key])
            gl.glUniform2f(loc["fov"], *camera["fov"])
            gl.glUniform3f(loc["sun"], *sun)
            gl.glUniform1f(loc["brightness"], dim)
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
