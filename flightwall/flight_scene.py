"""A GPU-only, offline illustrated view of a flight or a ground event.

The normal screen retains ownership of the GL context, LED footer, timers,
privacy decisions and software fallback. No network calls, tracking, databases
or personal files here. Dispose of this object with its owning GL context.
"""
from array import array
from concurrent.futures import ThreadPoolExecutor
from ctypes import c_void_p
from datetime import datetime, timezone
import math
from random import Random

from PIL import Image

from . import gate_show
from .aircraft_mesh import FORWARD_PLUG, aircraft_parts
from .flight_sky import QUAD, SKY, PLANE_VS, PLANE_FS, sky_uniforms
from .flight_hud import _place, hud
from .flight_horizon import ridge_atlas, ridge_band
from .space_coast import REGION, cape_texture, near_cape
from .flight_cockpit import relief_image
from .flight_surface import (GATE_PHASES, GROUND_TITLES, TAXI_PHASES, field_height,
                             field_side, field_texture, nearest_field, unpositioned)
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
    if unpositioned(scene):
        return 0.
    if scene["heading_degrees"] is not None:
        return math.radians(scene["heading_degrees"])
    if scene.get("taxi_bearing") is not None and not scene.get("taxi_gap"):
        return math.radians(scene["taxi_bearing"])
    if scene["phase"] == "rollout" or scene["phase"] in GROUND_TITLES:
        return 0.  # Neutral orientation, never aim a ground model toward a stand.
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


def _offset(scene, point):
    """The same local east/south coordinates in metres as the terrain shader."""
    x = ((point[0]-scene["longitude"]+180) % 360-180)*111195
    return x*max(.1, math.cos(math.radians(scene["latitude"]))), (scene["latitude"]-point[1])*111195


def _dot(a, b):
    return sum(x*y for x,y in zip(a,b))


def _in_view(offset, meters):
    distance = math.hypot(*offset)
    return distance <= math.sqrt(2*6371000*meters)*.96 and max(distance, meters) >= 600


def _frame_target(offset, drift, meters, fov, t):
    """Frame two subjects by parallax, keeping the jet above the data rail.

    Use the tangent-plane drop from the sky shader to put the leader on
    the ground at the correct range. Stabilize roll against the bearing
    from the fix so flying right over a point cannot spin the camera.
    """
    x, z = offset
    dx, dz = x-drift[0], z-drift[1]
    target = (dx, -meters-(x*x+z*z)/(2*6371000), dz)
    axis = _unit(target)
    lateral = _unit((-z, 0., x)) if abs(x)+abs(z) > 1. else (1., 0., 0.)
    vertical = _unit(_cross(lateral, axis))
    lateral = _unit(_cross(axis, vertical))
    # A slow dolly pulls the foreground plane off the background marker.
    factor = .39+.055*math.sin(.6*t)
    look = _unit(tuple(v+factor*fov[0]*r-.34*fov[1]*u
                       for v, r, u in zip(axis, lateral, vertical)))
    up = _unit(_cross(lateral, look))
    right = _unit(_cross(look, up))
    depth = (57.+19.*abs(axis[1])+4.*math.cos(t*.66))/fov[0]
    eye = tuple(-depth*(v+.13*fov[0]*r-.025*fov[1]*u) for v,r,u in zip(look,right,up))
    return eye, look, right, target


def _pavement(scene, elapsed):
    """Move only the painted foreground. No extrapolated map or ground fix."""
    if scene["phase"] not in TAXI_PHASES or scene.get("taxi_gap"):
        return 0.
    speed = None if unpositioned(scene) else scene.get("groundspeed_knots")
    rate = 5. if speed is None else min(16., max(0., speed*.51444))
    return rate * (elapsed % 3600)


def _camera(scene, size, elapsed):
    angle = _heading(scene)
    c, s = math.cos(angle), math.sin(angle)
    def rotate(x, y, z):
        return (x*c-z*s, y, x*s+z*c)

    rollout = scene["phase"] == "rollout"
    parked = scene["phase"] in GATE_PHASES
    grounded = rollout or scene["phase"] in GROUND_TITLES
    altitude = scene["altitude_feet"]
    side, field_feet = field_height(scene)
    height = field_feet if field_feet is not None else altitude
    # In the absence of altitude use a neutral panorama. Never supply this
    # illustrative height as a numeric value to the family.
    meters = 3.45 if grounded else (max(12., height*.3048) if height is not None else 5000.)
    gear = grounded or (height is not None and height < 2800
                    and (scene["remaining_miles"] < 14 or distance_miles(
                        (scene['longitude'], scene['latitude']), scene['origin_lonlat']) < 9))
    t = elapsed % 20.
    inside = not (rollout or parked) and 8.25 <= t < 12.4
    cuts = [8.25, 12.4]
    approach = (not grounded and side == "destination"
                and (scene.get("arrival_stage") == "approach"
                     or -100 <= field_feet <= 2500 and scene["remaining_miles"] < 14))
    speed = min(320., (scene.get("groundspeed_knots") or 0.)*.51444)
    if grounded or (gear and scene["heading_degrees"] is None):
        speed = 0.
    flypast = approach and field_feet <= 500 and 25 <= speed <= 111
    if flypast:
        cuts.append(4.35)
    focus = None
    if approach and t < (4.35 if flypast else 8.25):
        offset = _offset(scene, scene["destination_lonlat"])
        if _in_view(offset, meters):
            focus = offset
    elif not gear and not approach and altitude is not None and "latitude" in scene:
        place = _place((scene["longitude"], scene["latitude"]), scene.get("observed_at"))
        if place:
            offset = _offset(scene, (place.lon, place.lat))
            if _in_view(offset, meters):
                cuts.append(3.35)
                if 3.35 <= t < 8.25:
                    focus = offset
    # Ground motion is illustrative for only a few seconds on either side
    # of a fix. The north-up inset and all HUD readings stay at the fix.
    dt = (elapsed+7.6) % 20. - 7.6
    if inside:
        dt = t-10.3
    elif approach and t < 8.25:
        dt = t-(6.3 if flypast and t >= 4.35 else 2.175 if flypast else 4.125)
    elif focus:
        dt = t-5.8
    # Replays already follow their sampled track. Reapplying the live
    # camera's synthetic travel would drag the world back at every cut.
    drift = (0., 0.) if scene.get("history_replay") else (s*speed*dt, -c*speed*dt)
    orbit = math.radians(-54.-t*18.)
    # On the ramp, frame the concourse behind the jet instead of looking
    # down into the pavement. Keep the camera clear of the ground.
    elevation = math.radians(6+4*math.sin(t*math.pi/10) if grounded else 8+17*math.sin(t*math.pi/10))
    if parked:
        # A continuous crane shot from the service lane. Stay on the open
        # side of the set, with the bridge and concourse behind the model.
        departure = scene["phase"] == "gate_out"
        offset = 0. if departure else math.pi
        orbit = math.radians(108.-31.*math.cos(t*math.pi/10+offset)) * (1. if departure else -1.)
        elevation = math.radians(12.5+10.*math.sin(t*math.pi/10+offset))
    elif scene["phase"] == "taxi_in":
        orbit = -orbit
    if rollout:
        # Orbit the fix, from an eye-level view to an elevated view of
        # the field. No animation of the track or turn off a runway.
        elevation = math.radians(13.5-14.5*math.cos(t*math.pi/10))
    span = size[0] / size[1]
    roll, turn = _illustrated_turn(t, grounded, gear, scene.get("groundspeed_knots"))
    cr, sr = math.cos(roll), math.sin(roll)
    plane_x = rotate(cr, sr, 0.)
    plane_y = rotate(-sr, cr, 0.)
    shot, aim = None, None
    scale = max(.288, .584 / span)
    if scene.get("taxi_replay") or (scene.get("datalink") and not (inside or focus or flypast)):
        scale *= 1.12  # Keep the wings clear of the chart or radio inset.
    if inside:
        # The glazing stays fixed in the flight deck. The eye, horizon and
        # sight line all follow the same bank, without a head-pan animation.
        def seat(x, y, z):
            a, b = cr*x-sr*y, sr*x+cr*y
            return rotate(a*math.cos(turn)-z*math.sin(turn), b, a*math.sin(turn)+z*math.cos(turn))

        eye = seat(.565, 1.07, -17.83 + (FORWARD_PLUG if scene.get("aircraft_type") == "B738" else 0.))
        forward = _unit(seat(0., -.041 if grounded else -.125, -1.))
        right = seat(1., 0., 0.)
        scale = .44
    elif focus:
        eye, forward, right, aim = _frame_target(focus, drift, meters, (scale*span, scale), dt)
        shot = "airport" if approach else "landmark"
    elif flypast and 4.35 <= t < 8.25:
        # Fixed roadside observer with a panning telephoto lens. The
        # illustrated plane passes the camera; the ground remains fixed.
        eye = rotate(-144., 1.75-meters, speed*dt)
        scale = 44./(math.hypot(*eye)*span)
        forward = _unit(tuple(-i for i in eye))
        right = _unit(_cross(forward, (0., 1., 0.)))
        forward = _unit(tuple(v+.14*scale*span*r for v,r in zip(forward,right)))
        right = _unit(_cross(forward, (0., 1., 0.)))
        shot = "spotter"
    else:
        radius = 61 + 3*math.sin(math.pi*t/5) + (6 if grounded else 0) + 9*math.cos(orbit)**4
        eye = rotate(math.sin(orbit)*radius*math.cos(elevation), radius*math.sin(elevation),
                     -math.cos(orbit)*radius*math.cos(elevation))
        forward = _unit((-eye[0], .6-eye[1], -eye[2]))
        right = _unit(_cross(forward, (0., 1., 0.)))
        if gear or scene.get("datalink"):
            # Leave room for the surface map, including the tail on a
            # broadside pass. Shift the entire camera, not the model.
            shift = (.38 if scene.get("taxi_replay") else .28 if grounded else .205 if gear else .13) * scale * span
            forward = _unit(tuple(v + shift*r for v,r in zip(forward,right)))
            right = _unit(_cross(forward, (0., 1., 0.)))
    up = _unit(_cross(right, forward))
    # Zero is also the still frame for reduced motion. Fade across the
    # approach loop boundary only when returning from the previous orbit.
    if approach:
        cuts.append(20.)
        if elapsed >= 20.:
            cuts.append(0.)
    fade = 1. if parked or rollout or scene.get("paused") or scene.get("hold_seconds") or scene.get("history_replay") or scene.get("radio") else min(
        1., .085+min(abs(t-cut) for cut in cuts)/.27)
    return dict(eye=eye, lookV=forward, rightV=right, upV=up,
                planeX=plane_x, planeY=plane_y, planeZ=rotate(0, 0, 1),
                fov=(scale*span, scale), altitude=meters, drift=drift, shot=shot, aim=aim), inside, gear, fade


def _pin(camera, size):
    """Project the actual focus point through the same lens as the mesh."""
    if camera["aim"] is None:
        return None
    delta = tuple(a-b for a,b in zip(camera["aim"], camera["eye"]))
    depth = _dot(delta, camera["lookV"])
    if depth <= 0:
        return None
    x = _dot(delta, camera["rightV"])/(depth*camera["fov"][0])
    y = _dot(delta, camera["upV"])/(depth*camera["fov"][1])
    if abs(x) < 1 and abs(y) < 1:
        return (1+x)*size[0]/2., (1-y)*size[1]/2.
    return None


def _leader(gl, camera, size, elapsed, dim):
    pin = _pin(camera, size)
    if not pin:
        return
    w, h = size
    scale = min(w/1440., h/640.)
    x, y = pin
    root = 350*scale, h-150*scale
    bent = x, root[1]-abs(x-root[0])
    pulse = (.5-.5*math.cos(elapsed*math.pi))
    gl.glDisable(gl.GL_TEXTURE_2D)

    def vertex(a,b):
        gl.glVertex2f(2.*a/w-1., 1.-2.*b/h)

    def ring(inner, outer):
        gl.glBegin(gl.GL_QUAD_STRIP)
        for i in range(41):
            angle = math.tau*i/40
            dx, dy = scale*math.cos(angle), scale*math.sin(angle)
            vertex(x+inner*dx, y+inner*dy)
            vertex(x+outer*dx, y+outer*dy)
        gl.glEnd()

    for weight, color in ((2., (.02, .07, .12, .8)), (.85, (.43, .98, .94, 1.))):
        gl.glColor4f(*(dim*v for v in color[:3]), color[3])
        gl.glBegin(gl.GL_QUADS)
        for (a,b), (c,d) in ((root,bent), (bent,(x,y))):
            factor = weight*scale/max(1.,math.hypot(c-a,d-b))
            dx, dy = factor*(b-d), factor*(c-a)
            vertex(a-dx, b-dy)
            vertex(a+dx, b+dy)
            vertex(c+dx, d+dy)
            vertex(c-dx, d-dy)
        gl.glEnd()
        ring(11-weight, 11+weight)
    gl.glColor4f(dim,.8*dim,.42*dim,.8*(1.-pulse))
    ring(13+11*pulse,15+11*pulse)
    gl.glColor4f(.02*dim,.07*dim,.12*dim,1.)
    ring(0., 7.)
    gl.glColor4f(dim,.8*dim,.42*dim,1.)
    ring(0., 4.5)


def _runway_vectors(scene, scale):
    ll = (scene["longitude"], scene["latitude"])
    side = field_side(scene)
    if distance_miles(ll, scene[side+"_lonlat"]) > 21:
        return []
    def xy(point):
        return tuple((v-start)/step for v, start, step in zip(point, ll, scale))
    return [(*xy(a), *xy(b)) for a, b, _ in _runways().get(scene[side], ())[:8]]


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
        self._overlay_worker = self._pending = None
        self._overlay_clock = -1.
        self._overlay_critical = self._overlay_size = None
        self.variant = None
        self.bounds = (0., 0., 0., 0.)
        self.parts, self.locations = {}, {}
        self.props = set()
        self.tow = gate_show.TowCue()

    def _setup(self, gl):
        if gl.glGetIntegerv(gl.GL_DEPTH_BITS) < 16:
            raise RuntimeError("Scene needs a depth buffer")
        self.sky, self.jet = _program(gl, QUAD, SKY), _program(gl, PLANE_VS, PLANE_FS)
        self.ground, self.noise, self.overlay, self.airport = (int(gl.glGenTextures(1)) for _ in range(4))
        _upload(gl, self.noise, _noise(), True)
        _upload(gl, self.airport, Image.new("RGB", (1, 1)))
        self.ridges = int(gl.glGenTextures(1))
        _upload(gl, self.ridges, ridge_atlas(), True)
        self.model = int(gl.glGenBuffers(1))
        self.ready = True

    def _aircraft(self, gl, variant, at_gate=False):
        # Reuse one buffer across changes of operating equipment.
        from .flight_terminal import ramp_parts
        if variant == self.variant and (not at_gate or self.props):
            return
        from .aircraft_mesh import moving_parts
        animated = moving_parts(variant)
        meshes = aircraft_parts(variant, moving=True) | ramp_parts(variant) | animated
        props = {}
        if at_gate:
            from . import gate_ramp, gate_cabin, gate_friends, gate_performers
            props = (gate_ramp.parts(variant) | gate_cabin.parts(variant)
                     | gate_friends.parts(variant) | gate_performers.parts(variant))
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self.model)
        data = array("f")
        parts = {}
        for name, vertices in (meshes | props).items():
            parts[name] = (len(data)//9, len(vertices))
            data.extend(value for vertex in vertices for value in vertex)
        gl.glBufferData(gl.GL_ARRAY_BUFFER, len(data)*4, data.tobytes(), gl.GL_STATIC_DRAW)
        self.parts, self.props = parts, set(props)
        self.motion = frozenset(animated)
        self.variant = variant

    def _uniform(self, gl, program, name, *values):
        key = program, name
        if key not in self.locations:
            self.locations[key] = gl.glGetUniformLocation(program, name)
        loc = self.locations[key]
        if loc >= 0:
            if name in {"grain", "relief", "surface", "ridges"}:
                gl.glUniform1i(loc, *values)
            else:
                getattr(gl, "glUniform%df" % len(values))(loc, *values)

    @staticmethod
    def _raster(scene, size, inside, night, shot):
        image = hud(scene, size, inside, night, shot=shot)
        return image.size, image.tobytes()

    def _labels(self, gl, scene, key, critical, elapsed, size, inside, night, shot):
        # One worker, at most one job. GL always stays on the display thread.
        # Superseded results cannot repaint a radio change, seek, or new shot.
        hard = critical != self._overlay_critical or elapsed < self._overlay_clock
        replay = scene.get("history_replay")
        if self._pending:
            future, pending_key = self._pending
            if not hard and not future.done():
                return
            self._pending = None
            if not hard:
                self._upload_labels(gl, future.result(), pending_key)
            elif not future.cancel():
                # Finish using any shared font before a synchronous repaint.
                future.result()
        if key == self.last_overlay and not hard:
            return
        if replay and not hard:
            if elapsed-self._overlay_clock >= .25:
                self._overlay_clock = elapsed
                if self._overlay_worker is None:
                    self._overlay_worker = ThreadPoolExecutor(1, thread_name_prefix="flightwall-labels")
                self._pending = (self._overlay_worker.submit(
                    self._raster, scene.copy(), size, inside, night, shot), key)
            return
        self._upload_labels(gl, self._raster(scene, size, inside, night, shot), key)
        self._overlay_clock, self._overlay_critical = elapsed, critical

    def _upload_labels(self, gl, raster, key):
        size, data = raster
        if self._overlay_size == size:
            gl.glTexSubImage2D(gl.GL_TEXTURE_2D, 0, 0, 0, *size, gl.GL_RGBA, gl.GL_UNSIGNED_BYTE, data)
        else:
            for axis in (gl.GL_TEXTURE_WRAP_S, gl.GL_TEXTURE_WRAP_T):
                gl.glTexParameteri(gl.GL_TEXTURE_2D, axis, gl.GL_CLAMP_TO_EDGE)
            for axis in (gl.GL_TEXTURE_MAG_FILTER, gl.GL_TEXTURE_MIN_FILTER):
                gl.glTexParameteri(gl.GL_TEXTURE_2D, axis, gl.GL_LINEAR)
            gl.glTexImage2D(gl.GL_TEXTURE_2D, 0, gl.GL_RGBA, *size, 0, gl.GL_RGBA, gl.GL_UNSIGNED_BYTE, data)
        self._overlay_size = size
        self.last_overlay = key

    def _paint(self, gl, scene, size, elapsed, brightness):
        gl.glActiveTexture(gl.GL_TEXTURE0)
        gl.glPixelStorei(gl.GL_UNPACK_ALIGNMENT, 1)
        gl.glDisable(gl.GL_BLEND)
        gl.glDisable(gl.GL_CULL_FACE)
        gl.glDisable(gl.GL_DEPTH_TEST)
        if not self.ready:
            self._setup(gl)
        actual = scene
        if scene.get("history_replay") and scene.get("_render_pose") and not scene.get("history_gap"):
            scene = scene | scene["_render_pose"]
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
        # With only a landing event, the airport centre is a lighting
        # reference. Do not put a model on that point in the mapped field.
        overview = unpositioned(scene)
        sun = _sun(lat, lon, scene["now"])
        night = sun[1] < .04
        gate = gate_show.plan(scene, elapsed, None if scene.get("history_replay") else self.tow, night=night)
        cabin = bool(gate and gate.shot in gate_show.CABIN)
        parked = bool(gate) or scene["phase"] in GATE_PHASES
        bridge = gate.bridge*.24 if gate else 0.
        # A 20 s loop brings the tug past the wing, resetting out of frame.
        tug = (25. if scene["phase"] == "gate_out" else -25., 37.-4.*(elapsed % 20.))
        site = None if overview else nearest_field(scene)
        # A single detail texture is shared by regional art and airports.
        # Actual airport charts always win. A flyby is never a taxi site.
        detail = site
        if not site and scene["phase"] == "airborne" and near_cape(lon, lat):
            detail = REGION
        gl.glActiveTexture(gl.GL_TEXTURE2)
        gl.glBindTexture(gl.GL_TEXTURE_2D, self.airport)
        if detail and self.local_field != detail:
            tile = cape_texture() if detail == REGION else field_texture(detail)
            if tile:
                image, self.bounds = tile
                _upload(gl, self.airport, image)
                self.local_field = detail
            elif detail == REGION:
                # Avoid retrying an unreadable optional photo every frame.
                self.local_field, self.bounds = detail, (0., 0., 0., 0.)
        gl.glActiveTexture(gl.GL_TEXTURE3)
        gl.glBindTexture(gl.GL_TEXTURE_2D, self.ridges)
        gl.glActiveTexture(gl.GL_TEXTURE0)
        camera, inside, gear, fade = _camera(scene, size, elapsed)
        if gate:
            eye, aim, width = gate_show.lens(gate)
            look = _unit(tuple(b-a for a,b in zip(eye,aim)))
            right = _unit(_cross(look,(0.,1.,0.)))
            camera.update(eye=eye, lookV=look, rightV=right, upV=_cross(right,look),
                          planeX=(1.,0.,0.), planeY=(0.,1.,0.), planeZ=(0.,0.,1.),
                          fov=(width,width*size[1]/size[0]), drift=(0.,0.), shot=gate.shot)
            inside, gear, fade = False, True, 1.
        dim = max(.05, min(brightness, 1.))
        scale = (1./(111195*max(.1, math.cos(math.radians(lat)))), -1./111195)
        strips = [] if overview else _runway_vectors(scene, scale)
        mapped = (site == "ATL" and self.local_field == site and strips and not parked
                  and not scene.get("taxi_gap") and not scene.get("history_gap"))
        gl.glUseProgram(self.sky)
        camera.update(sun=sun, brightness=(dim*fade,))
        for name in ("eye", "lookV", "rightV", "upV", "fov", "sun", "brightness"):
            self._uniform(gl, self.sky, name, *camera[name])
        for name, args in dict(center=(lon,lat), degreesM=scale, relief=(0,), grain=(1,), surface=(2,),
                               ridges=(3,), ridgeBand=ridge_band(scene),
                               bounds=self.bounds if detail and self.local_field == detail else (0., 0., 0., 0.),
                               along=tuple(-camera["planeZ"][i] for i in (0,2)),
                               tile=(-130,58,1/70,-1/44) if region else (-180,90,1/360,-1/180),
                               altitude=(camera["altitude"],), second=(elapsed % 3600,),
                               rollout=(float(scene["phase"] == "rollout"),),
                               mappedSurface=(float(bool(mapped)),),
                               parked=(float(parked),), paving=(0. if gate else _pavement(scene, elapsed),),
                               bridgeAngle=(bridge,), tug=tug,
                               airfield=(float(bool(strips)),), **sky_uniforms(scene),
                               drift=camera["drift"]).items():
            self._uniform(gl,self.sky,name,*args)
        for i in range(8):
            self._uniform(gl,self.sky,"strip"+str(i),*(strips[i] if i < len(strips) else (0.,)*4))
        _quad(gl)
        # Close enough to see the skyline before the illustrated gear comes down.
        draw_field = site and (gear or camera["altitude"] <= 1850 and scene.get("altitude_feet") is not None)
        if not cabin and (draw_field or overview and gear and scene["phase"] in GROUND_TITLES) and self.terminals is not False:
            if self.terminals is None:
                from .flight_terminal import Terminals
                self.terminals = Terminals()
            stage = scene | {"phase":"gate_out"} if gate and gate.shot == "Pushback" else scene
            self.terminals.draw(gl, stage, camera, sun, dim*fade, site=site)
        if not inside:
            self._aircraft(gl, "B738" if scene.get("aircraft_type") == "B738" else "B739", bool(gate))
            gl.glEnable(gl.GL_DEPTH_TEST)
            gl.glDepthMask(gl.GL_TRUE)
            gl.glClear(gl.GL_DEPTH_BUFFER_BIT)
            gl.glUseProgram(self.jet)
            for name in ("eye","lookV","upV","rightV","fov","planeX","planeY","planeZ","sun","brightness"):
                self._uniform(gl, self.jet, name, *camera[name])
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
            flap = ("stowed" if not gear or parked or scene["phase"]=="taxi_in"
                    else "flaps" if scene["phase"] in {"airborne", "rollout"}
                    and scene["remaining_miles"] < 14 else "departure")
            self._uniform(gl, self.jet, "cabin", float(cabin))
            self._uniform(gl, self.jet, "spin", 0.)
            self._uniform(gl, self.jet, "lean", 0., 0.)
            self._uniform(gl, self.jet, "bridgeAngle", 0.)
            self._uniform(gl, self.jet, "localOffset", 0., 0., gate.push if gate else 0.)
            for name, indices in self.parts.items():
                if cabin or name in self.props or name in self.motion:
                    continue
                if name in {"jetbridge", "cones", "baggage", "warning"} and not parked:
                    continue
                if parked and name in {"landing", "beacon", "strobe"}:
                    continue
                if (name in {"gear", "landing"} and not gear) or (name == "slats" and flap == "stowed"):
                    continue
                if name in {"stowed", "flaps", "departure"} and name != flap:
                    continue
                if name == "jetbridge":
                    self._uniform(gl, self.jet, "bridgeAngle", bridge)
                    self._uniform(gl, self.jet, "localOffset", 0., 0., 0.)
                elif name in {"baggage", "warning"}:
                    self._uniform(gl, self.jet, "localOffset", tug[0], 0., tug[1])
                if name == "strobe" and not (.55 < flash < .66 or .79 < flash < .89):
                    continue
                pulse = {"red": 1.15, "green": 1.15, "beacon": 3.5 if flash < .16 else -.25,
                         "warning": 4. if elapsed % .85 < .25 else .4,
                         "strobe": 4.,
                         "landing": 2.}.get(name, 0.)
                self._uniform(gl, self.jet, "emission", pulse)
                gl.glDrawArrays(gl.GL_TRIANGLES, *indices)
                if name == "jetbridge":
                    self._uniform(gl, self.jet, "bridgeAngle", 0.)
            if not cabin:
                from .aircraft_mesh import motion_poses
                progress = gate_show.lighting(scene, gate)
                clock = 0. if scene.get("motion_disabled") else elapsed
                for name, (x, y, z), spin, glow in motion_poses(self.variant, clock, scene["phase"], night, progress):
                    self._uniform(gl, self.jet, "spin", spin)
                    self._uniform(gl, self.jet, "emission", glow)
                    self._uniform(gl, self.jet, "localOffset", x, y, z + (gate.push if gate else 0.))
                    gl.glDrawArrays(gl.GL_TRIANGLES, *self.parts[name])
            if gate:
                from . import gate_performers
                for name, offset in gate_show.poses(gate):
                    spin = 1.1*gate.shot_time if name.startswith("friend_spin_") else 0.
                    lean = (0., 0.)
                    if name.startswith("performer_"):
                        spin = gate_performers.spin(name, gate.shot_time)
                        lean = gate_performers.yaw_bank(name, gate.shot_time)
                    glow = .52 if name.startswith(("friend_lights", "friend_spin_lights", "cabin_glow", "performer_glow")) else 0.
                    if night and name.startswith("performer_"):
                        glow = max(glow, .19)
                    self._uniform(gl, self.jet, "lean", *lean)
                    self._uniform(gl, self.jet, "spin", spin)
                    self._uniform(gl, self.jet, "emission", glow)
                    self._uniform(gl, self.jet, "localOffset", *offset)
                    gl.glDrawArrays(gl.GL_TRIANGLES, *self.parts[name])
            gl.glDisable(gl.GL_DEPTH_TEST)
        gl.glUseProgram(0)
        gl.glEnable(gl.GL_TEXTURE_2D)
        gl.glBindTexture(gl.GL_TEXTURE_2D, self.overlay)
        scene = actual
        # Do not re-rasterize the label layer at animation frame rate.
        points = scene.get("taxi_points") or ()
        coverage = scene.get("taxi_coverage") or {}
        radio = scene.get("radio") or {}
        speed = scene.get("history_speed", 1)
        key = (scene['number'], scene['observed_at'], scene['phase'], scene['weather'],
               scene.get("history_key"), speed, scene.get("history_paused"), scene.get("history_gap"),
               int(scene.get("history_elapsed", 0) / max(1, speed/4)), radio.get("id"), radio.get("playing"),
               scene.get("position_source"), scene.get("taxi_replay"), tuple(scene.get("taxi_replays") or ()),
               scene.get("taxi_gap"), scene.get("taxi_bearing"), scene.get("replay_duration"),
               len(points), points[-1]["observed_at"] if points else None,
               int(scene.get("replay_progress",0)*40), coverage.get("hits"), coverage.get("samples"),
               scene.get("arrival_stage"), overview, scene.get("touchdown_at"),
               scene.get("ground_event_kind"), scene.get("ground_event_at"),
               int((scene['position_age_seconds'] or 0)//15), scene.get("paused"), scene.get("hold_seconds"),
               size, inside, sun[1] < .04, scene.get('preview'), scene.get("top_reserved_fraction"),
               scene["latitude"], scene["longitude"], scene["heading_degrees"], scene["altitude_feet"],
               scene["groundspeed_knots"], scene["origin"], scene["destination"], scene["weather_station"],
               scene.get("gate_origin"), scene.get("gate_destination"), scene.get("aircraft_type"),
               tuple(sorted((scene.get("datalink") or {}).items())), camera["shot"],
               gate_show.banner(scene, camera["shot"]), scene.get("brief_label"))
        # A 128x replay can cross many observations per second. Bound CPU
        # rasterization and reuse the same GL storage between updates. Keep
        # cuts, privacy changes, discontinuities and radio changes immediate.
        critical = (size, scene.get("history_key"), scene.get("history_paused"),
                    scene.get("camera_visit"), scene.get("arrival_stage"), scene.get("preview"),
                    scene.get("history_gap"), scene.get("taxi_gap"), scene.get("chapter"),
                    scene.get("phase"), camera["shot"], inside, speed, radio.get("id"),
                    radio.get("playing"), key[-4:], scene.get("top_reserved_fraction"))
        self._labels(gl, scene, key, critical, elapsed, size, inside, sun[1] < .04, camera["shot"])
        gl.glEnable(gl.GL_BLEND)
        gl.glBlendFunc(gl.GL_SRC_ALPHA, gl.GL_ONE_MINUS_SRC_ALPHA)
        gl.glColor4f(dim*fade, dim*fade, dim*fade, 1.)
        _quad(gl)
        if not radio:
            _leader(gl, camera, size, elapsed, dim*fade)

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
