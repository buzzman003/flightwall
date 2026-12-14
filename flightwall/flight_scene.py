"""A GPU-only, offline illustrated view centred on a verified aircraft fix.

The normal screen retains ownership of the GL context, LED footer, timers,
privacy decisions and software fallback. No network calls, tracking, databases
or personal files here. Dispose of this object with its owning GL context.
"""
from array import array
from ctypes import c_void_p
from datetime import datetime, timezone
import math
from random import Random

from PIL import Image

from .aircraft_mesh import aircraft_parts
from .flight_sky import QUAD, SKY, PLANE_VS, PLANE_FS
from .flight_hud import hud
from .flight_cockpit import relief_image
from .flight_surface import field_texture, nearest_field
from .operating_map import _runways, distance_miles

# The camera travels in aircraft-local space. Its basis is also used by the
# sky shader, so the horizon, aircraft reflections and sun stay registered.
def _unit(p):
    n = math.hypot(*p)
    return tuple(x / n for x in p)


def _cross(a, b):
    return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])


def _sun(lat, lon, stamp):
    """Approximate local solar direction for art direction only, UTC in."""
    t = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(timezone.utc)
    day = t.timetuple().tm_yday
    g = math.tau * (day-1) / 365.25
    correction = (0.000075+0.001868*math.cos(g)-0.032077*math.sin(g)
                  -0.014615*math.cos(2*g)-0.040849*math.sin(2*g))
    tilt = .4091 * math.sin(math.tau*(day-80)/365.25)
    lat = math.radians(lat)
    h = math.radians(15*(t.hour-12+t.minute/60+t.second/3600)+lon)+correction
    ct, st = math.cos(tilt), math.sin(tilt)
    return (-ct*math.sin(h), math.sin(lat)*st+math.cos(lat)*ct*math.cos(h),
            math.sin(lat)*ct*math.cos(h)-math.cos(lat)*st)


def _heading(scene):
    if scene["heading_degrees"] is not None:
        return math.radians(scene["heading_degrees"])
    # Orient the illustrative model toward the destination. The HUD continues
    # to show an unknown track; this is not a measurement or a filed route.
    lon, lat = scene["destination_lonlat"]
    return math.atan2(((lon-scene["longitude"]+180) % 360-180)*math.cos(math.radians(scene["latitude"])),
                      lat-scene["latitude"])


def _illustrated_turn(t, taxi, gear, knots):
    """A single bank and roll-out, centred on the last reported heading.

    Ease the turn rate with a raised cosine. Its integral keeps the horizon
    travelling in one direction through the right-seat shot. Neither angle
    is a flight reading. Keep the map and numeric heading on the real fix.
    """
    if taxi:
        return 0., 0.
    length = 6.2
    u = max(0., min(1., (t-7.2)/length))
    bank = math.radians(7. if gear else 14.)
    speed = max(58., min(315., (knots or (145 if gear else 430))*.51444))
    rate = 9.81 * math.tan(bank) / speed
    roll = -math.atan(math.tan(bank) * math.sin(math.pi*u)**2)
    turn = .5 * length * rate * (u - .5 - math.sin(math.tau*u)/math.tau)
    return roll, turn


def _camera(scene, size, elapsed):
    angle = _heading(scene)
    c, s = math.cos(angle), math.sin(angle)
    def rotate(x, y, z):
        return (x*c-z*s, y, x*s+z*c)

    taxi = scene["phase"] == "taxi_out"
    altitude = scene["altitude_feet"]
    # In the absence of altitude use a neutral panorama. Never supply this
    # illustrative height as a numeric value to the family.
    meters = 3.45 if taxi else (max(35., altitude*.3048) if altitude is not None else 5000.)
    gear = taxi or (altitude is not None and altitude < 2800
                    and (scene["remaining_miles"] < 14 or distance_miles(
                        (scene['longitude'], scene['latitude']), scene['origin_lonlat']) < 9))
    t = elapsed % 20.
    inside = 8.25 <= t < 12.4
    # A quick dip to black, rather than flying through a solid fuselage.
    fade = min(1., .085+min(abs(t-8.25), abs(t-12.4))/.27)
    orbit = math.radians(-54.-t*18.)
    # On the ramp, frame the concourse behind the jet instead of looking
    # down into the pavement. Keep the camera clear of the ground.
    elevation = math.radians(8+17*math.sin(t*math.pi/10) if not taxi else 6+4*math.sin(t*math.pi/10))
    span = size[0] / size[1]
    roll, turn = _illustrated_turn(t, taxi, gear, scene.get("groundspeed_knots"))
    cr, sr = math.cos(roll), math.sin(roll)
    plane_x = rotate(cr, sr, 0.)
    plane_y = rotate(-sr, cr, 0.)
    if inside:
        # The glazing stays fixed in the flight deck. The eye, horizon and
        # sight line all follow the same bank, without a head-pan animation.
        def seat(x, y, z):
            a, b = cr*x-sr*y, sr*x+cr*y
            return rotate(a*math.cos(turn)-z*math.sin(turn), b, a*math.sin(turn)+z*math.cos(turn))

        eye = seat(.565, 1.07, -17.83)
        forward = _unit(seat(0., -.125 if not taxi else -.041, -1.))
        right = seat(1., 0., 0.)
        scale = .44
    else:
        radius = 61 + 3*math.sin(math.pi*t/5) + (6 if taxi else 0) + 9*math.cos(orbit)**4
        eye = rotate(math.sin(orbit)*radius*math.cos(elevation), radius*math.sin(elevation),
                     -math.cos(orbit)*radius*math.cos(elevation))
        forward = _unit((-eye[0], .6-eye[1], -eye[2]))
        right = _unit(_cross(forward, (0., 1., 0.)))
        scale = max(.288, .584 / span)
        if gear:
            # Leave room for the surface map, including the tail on a
            # broadside pass. Shift the entire camera, not the model.
            shift = (.28 if taxi else .205) * scale * span
            forward = _unit(tuple(v + shift*r for v,r in zip(forward,right)))
            right = _unit(_cross(forward, (0., 1., 0.)))
    up = _unit(_cross(right, forward))
    return dict(eye=eye, lookV=forward, rightV=right, upV=up,
                planeX=plane_x, planeY=plane_y, planeZ=rotate(0, 0, 1),
                fov=(scale*span, scale), altitude=meters), inside, gear, fade


def _runway_vectors(scene, scale):
    ll = (scene["longitude"], scene["latitude"])
    side = min(("origin", "destination"), key=lambda key: distance_miles(ll, scene[key+"_lonlat"]))
    if distance_miles(ll, scene[side+"_lonlat"]) > 21:
        return []
    def xy(point):
        return tuple((v-start)/step for v, start, step in zip(point, ll, scale))
    return [(*xy(a), *xy(b)) for a, b, _ in _runways().get(scene[side], ())[:5]]


def _noise():
    # Adjacent lattice slices packed in R/G for one lookup per 3D sample.
    seed = Random(34972).randbytes(256*256)
    data = bytearray(256*256*3)
    data[::3] = seed
    data[1::3] = bytes(seed[((z+17) % 256)*256+(x+37) % 256] for z in range(256) for x in range(256))
    return Image.frombytes("RGB", (256, 256), bytes(data))


def _quad(gl):
    gl.glBegin(gl.GL_QUADS)
    for u, v in ((0, 0), (1, 0), (1, 1), (0, 1)):
        gl.glTexCoord2f(u, 1-v)
        gl.glVertex2f(2*u-1, 2*v-1)
    gl.glEnd()


def _program(gl, vs, fs):
    program = gl.glCreateProgram()
    for kind, text in ((gl.GL_VERTEX_SHADER, vs), (gl.GL_FRAGMENT_SHADER, fs)):
        shader = gl.glCreateShader(kind)
        gl.glShaderSource(shader, text)
        gl.glCompileShader(shader)
        if not gl.glGetShaderiv(shader, gl.GL_COMPILE_STATUS):
            raise RuntimeError(gl.glGetShaderInfoLog(shader))
        gl.glAttachShader(program, shader)
        gl.glDeleteShader(shader)
    gl.glLinkProgram(program)
    if not gl.glGetProgramiv(program, gl.GL_LINK_STATUS):
        raise RuntimeError(gl.glGetProgramInfoLog(program))
    return program


def _upload(gl, texture, image, repeat=False):
    gl.glBindTexture(gl.GL_TEXTURE_2D, texture)
    edge = gl.GL_REPEAT if repeat else gl.GL_CLAMP_TO_EDGE
    for axis in (gl.GL_TEXTURE_WRAP_S, gl.GL_TEXTURE_WRAP_T):
        gl.glTexParameteri(gl.GL_TEXTURE_2D, axis, edge)
    for axis in (gl.GL_TEXTURE_MAG_FILTER, gl.GL_TEXTURE_MIN_FILTER):
        gl.glTexParameteri(gl.GL_TEXTURE_2D, axis, gl.GL_LINEAR)
    color = gl.GL_RGBA if image.mode == "RGBA" else gl.GL_RGB
    gl.glTexImage2D(gl.GL_TEXTURE_2D, 0, color, *image.size, 0, color, gl.GL_UNSIGNED_BYTE, image.tobytes())


class FlightSceneRenderer:
    def __init__(self):
        self.ready = False
        self.tile = self.last_overlay = None
        self.local_field = self.terminals = None
        self.bounds = (0., 0., 0., 0.)
        self.parts, self.locations = {}, {}

    def _setup(self, gl):
        if gl.glGetIntegerv(gl.GL_DEPTH_BITS) < 16:
            raise RuntimeError("Scene needs a depth buffer")
        self.sky, self.jet = _program(gl, QUAD, SKY), _program(gl, PLANE_VS, PLANE_FS)
        self.ground, self.noise, self.overlay, self.airport = (int(gl.glGenTextures(1)) for _ in range(4))
        _upload(gl, self.noise, _noise(), True)
        _upload(gl, self.airport, Image.new("RGB", (1, 1)))
        self.model = int(gl.glGenBuffers(1))
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self.model)
        data = array("f")
        for name, vertices in aircraft_parts().items():
            self.parts[name] = (len(data)//9, len(vertices))
            data.extend(value for vertex in vertices for value in vertex)
        gl.glBufferData(gl.GL_ARRAY_BUFFER, len(data)*4, data.tobytes(), gl.GL_STATIC_DRAW)
        self.ready = True

    def _uniform(self, gl, program, name, *values):
        key = program, name
        if key not in self.locations:
            self.locations[key] = gl.glGetUniformLocation(program, name)
        loc = self.locations[key]
        if loc >= 0:
            if name in {"grain", "relief", "surface"}:
                gl.glUniform1i(loc, *values)
            else:
                getattr(gl, "glUniform%df" % len(values))(loc, *values)

    def _paint(self, gl, scene, size, elapsed, brightness):
        gl.glActiveTexture(gl.GL_TEXTURE0)
        gl.glPixelStorei(gl.GL_UNPACK_ALIGNMENT, 1)
        gl.glDisable(gl.GL_BLEND)
        gl.glDisable(gl.GL_CULL_FACE)
        gl.glDisable(gl.GL_DEPTH_TEST)
        if not self.ready:
            self._setup(gl)
        lat, lon = scene["latitude"], scene["longitude"]
        region = -128 < lon < -62 and 16 < lat < 56
        if self.tile != region:
            _upload(gl, self.ground, relief_image(region))
            self.tile = region
        gl.glBindTexture(gl.GL_TEXTURE_2D, self.ground)
        gl.glActiveTexture(gl.GL_TEXTURE1)
        gl.glBindTexture(gl.GL_TEXTURE_2D, self.noise)
        # Reuse a single detailed local texture. Outside a field perimeter
        # the shader blends back to the existing regional relief texture.
        site = nearest_field(scene)
        gl.glActiveTexture(gl.GL_TEXTURE2)
        gl.glBindTexture(gl.GL_TEXTURE_2D, self.airport)
        if site and self.local_field != site:
            tile = field_texture(site)
            if tile:
                image, self.bounds = tile
                _upload(gl, self.airport, image)
                self.local_field = site
        gl.glActiveTexture(gl.GL_TEXTURE0)
        camera, inside, gear, fade = _camera(scene, size, elapsed)
        sun = _sun(lat, lon, scene["now"])
        dim = max(.05, min(brightness, 1.))
        weather = scene["weather"]
        scale = (1./(111195*max(.1, math.cos(math.radians(lat)))), -1./111195)
        strips = _runway_vectors(scene, scale)
        rain = weather in {"rain", "storm"}
        density = {"clear": 0., "clouds": .68, "rain": .89, "storm": 1., "fog": .8, "snow": .91}.get(weather,.32)
        # Local ground motion is purely a camera effect bounded to a few
        # seconds on either side of the fix. HUD always uses actual telemetry.
        # A continuous direction within each shot. Reset only during a cut.
        local_time = (elapsed+7.6) % 20. - 7.6
        if inside:
            local_time = elapsed % 20. - 10.3
        travel = min(320., (scene["groundspeed_knots"] or 0.)*.51444) * local_time
        if scene['phase'] == 'taxi_out' or (gear and scene['heading_degrees'] is None):
            travel = 0.
        gl.glUseProgram(self.sky)
        camera.update(sun=sun, brightness=(dim*fade,))
        for name in ("eye", "lookV", "rightV", "upV", "fov", "sun", "brightness"):
            self._uniform(gl, self.sky, name, *camera[name])
        for name, args in dict(center=(lon,lat), degreesM=scale, relief=(0,), grain=(1,), surface=(2,),
                               bounds=self.bounds if site and self.local_field == site else (0., 0., 0., 0.),
                               along=tuple(-camera["planeZ"][i] for i in (0,2)),
                               tile=(-130,58,1/70,-1/44) if region else (-180,90,1/360,-1/180),
                               altitude=(camera["altitude"],), second=(elapsed % 3600,),
                               coverage=(density,), rain=(float(rain),), storm=(float(weather == "storm"),),
                               fog=(float(weather == "fog"),), airfield=(float(bool(strips)),),
                               drift=tuple(-camera['planeZ'][i]*travel for i in (0,2))).items():
            self._uniform(gl,self.sky,name,*args)
        for i in range(5):
            self._uniform(gl,self.sky,"strip"+str(i),*(strips[i] if i < len(strips) else (0.,)*4))
        _quad(gl)
        if site and scene["phase"] == "taxi_out" and self.terminals is not False:
            if self.terminals is None:
                from .flight_terminal import Terminals
                self.terminals = Terminals()
            self.terminals.draw(gl, scene, camera, sun, dim*fade)
        if not inside:
            gl.glEnable(gl.GL_DEPTH_TEST)
            gl.glDepthMask(gl.GL_TRUE)
            gl.glClear(gl.GL_DEPTH_BUFFER_BIT)
            gl.glUseProgram(self.jet)
            for name, args in camera.items():
                if name != "altitude":
                    self._uniform(gl, self.jet, name, *args)
            gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self.model)
            for state in (gl.GL_VERTEX_ARRAY, gl.GL_NORMAL_ARRAY, gl.GL_COLOR_ARRAY):
                gl.glEnableClientState(state)
            # These are byte offsets into the bound interleaved GPU buffer.
            # The array wrappers try to retain Python-owned client memory
            # against a GLX context, which SDL's offscreen EGL driver lacks.
            from OpenGL.raw.GL.VERSION.GL_1_1 import glVertexPointer, glNormalPointer, glColorPointer
            glVertexPointer(3, gl.GL_FLOAT, 36, c_void_p(0))
            glNormalPointer(gl.GL_FLOAT, 36, c_void_p(12))
            glColorPointer(3, gl.GL_FLOAT, 36, c_void_p(24))
            flash = elapsed % 1.23
            # Select one trailing-edge silhouette. Takeoff and taxi use
            # less extension than the illustrative final approach.
            flap = ("stowed" if not gear else "flaps" if scene["phase"] == "airborne"
                    and scene["remaining_miles"] < 14 else "departure")
            for name, indices in self.parts.items():
                if name in {"gear", "landing", "slats"} and not gear:
                    continue
                if name in {"stowed", "flaps", "departure"} and name != flap:
                    continue
                pulse = {"red": 1., "green": 1., "beacon": 5. if flash < .16 else 0.,
                         "strobe": 5. if .55 < flash < .66 or .79 < flash < .89 else -.4,
                         "landing": 2.}.get(name, 0.)
                self._uniform(gl, self.jet, "emission", pulse)
                gl.glDrawArrays(gl.GL_TRIANGLES, *indices)
            gl.glDisable(gl.GL_DEPTH_TEST)
        gl.glUseProgram(0)
        gl.glEnable(gl.GL_TEXTURE_2D)
        gl.glBindTexture(gl.GL_TEXTURE_2D, self.overlay)
        # Do not re-rasterize the label layer at animation frame rate.
        key = (scene['number'], scene['observed_at'], scene['phase'], scene['weather'],
               int(scene['position_age_seconds']//15), scene.get("paused"), scene.get("hold_seconds"),
               size, inside, sun[1] < .04, scene.get('preview'), scene.get("top_reserved_fraction"),
               scene["latitude"], scene["longitude"], scene["heading_degrees"], scene["altitude_feet"],
               scene["groundspeed_knots"], scene["origin"], scene["destination"], scene["weather_station"],
               scene.get("gate_origin"), scene.get("gate_destination"))
        if self.last_overlay != key:
            _upload(gl, self.overlay, hud(scene, size, inside, sun[1] < .04))
            self.last_overlay = key
        gl.glEnable(gl.GL_BLEND)
        gl.glBlendFunc(gl.GL_SRC_ALPHA, gl.GL_ONE_MINUS_SRC_ALPHA)
        gl.glColor4f(dim*fade, dim*fade, dim*fade, 1.)
        _quad(gl)

    def draw(self, gl, scene, rect, elapsed, brightness):
        previous = int(gl.glGetIntegerv(gl.GL_CURRENT_PROGRAM))
        buffer = int(gl.glGetIntegerv(gl.GL_ARRAY_BUFFER_BINDING))
        gl.glPushAttrib(gl.GL_ALL_ATTRIB_BITS)
        gl.glPushClientAttrib(gl.GL_CLIENT_ALL_ATTRIB_BITS)
        try:
            gl.glViewport(*rect)
            gl.glScissor(*rect)
            gl.glEnable(gl.GL_SCISSOR_TEST)
            self._paint(gl, scene, rect[2:], elapsed, brightness)
        finally:
            gl.glUseProgram(previous)
            gl.glPopClientAttrib()
            gl.glBindBuffer(gl.GL_ARRAY_BUFFER, buffer)
            gl.glPopAttrib()
