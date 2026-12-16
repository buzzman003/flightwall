"""Ephemeral TV intercom media. Only a local acceptance starts return capture."""
from contextlib import suppress
import io
import os
from pathlib import Path
import re
import select
import stat
import subprocess
import sys
import threading
import time

from PIL import Image

from .highlight_player import _decoder_env


_AUDIO_LIMIT = 16000  # Half a second at 16 kHz, mono, signed 16-bit little-endian.
_VIDEO_SIZE = (480, 270)
_FRAME_SIZE = _VIDEO_SIZE[0] * _VIDEO_SIZE[1] * 3
_HEARTBEAT = 2.
_SYS_VIDEO = Path("/sys/class/video4linux")
_DEVICE = Path("/dev")
_AUDIO = ["--raw", "--format=s16le", "--channels=1", "--rate=16000",
          "--latency-msec=60", "--process-time-msec=20", "--client-name=Flight Wall intercom",
          "--property=node.dont-reconnect=true", "--property=node.dont-move=true",
          "--property=node.dont-fallback=true"]
_ERRORS = (OSError, ValueError, subprocess.SubprocessError)


def _environment():
    if sys.platform != "linux":
        raise OSError("TV media requires Linux")
    env = _decoder_env()
    if env is None:
        env = os.environ.copy()
    for key in ("FFREPORT", "PULSE_SOURCE", "PULSE_SINK", "PULSE_LOG"):
        env.pop(key, None)
    if env.get("PULSE_SERVER") and not re.fullmatch(r"(?:unix:)?/\S+", env["PULSE_SERVER"]):
        raise OSError("The intercom requires local audio")
    return env


def _pactl(*args):
    result = subprocess.run(["/usr/bin/pactl", *args], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            env=_environment(), timeout=.75, check=True)
    return result.stdout.decode("ascii", "replace").strip()


def _speaker():
    name = _pactl("get-default-sink")
    if not re.fullmatch(r"alsa_output\.[A-Za-z0-9._-]*hdmi[A-Za-z0-9._-]*", name, re.I):
        raise ValueError("No default HDMI output")
    return name


def _microphone():
    # A real USB mic can have an analog-stereo or mono-fallback profile.
    # Never ask Pulse for an unspecified input, monitor or virtual source.
    choices = []
    for row in _pactl("list", "short", "sources").splitlines():
        fields = row.split()
        if len(fields) < 2 or not fields[0].isdecimal():
            continue
        name = fields[1]
        if (re.fullmatch(r"alsa_input\.usb-[A-Za-z0-9._-]{1,224}", name)
                and not re.search("monitor|loopback|virtual|eufy|remap|echo-cancel", name, re.I)):
            choices.append(name)
    if len(choices) != 1:
        raise ValueError("Choose a single USB microphone")
    return choices[0]


def _camera():
    # Resolve a persistent device link when present, but verify its hardware
    # in sysfs as well. No network inputs, virtual cameras or arbitrary paths.
    choices = {}
    candidates = [*sorted((_DEVICE / "v4l/by-id").glob("usb-*-video-index0")),
                  *sorted(_DEVICE.glob("video[0-9]*"))]
    for candidate in candidates:
        try:
            path = candidate.resolve(strict=True)
            if path.parent != _DEVICE or not re.fullmatch(r"video[0-9]+", path.name):
                continue
            info = path.stat()
            sys_node = _SYS_VIDEO / path.name
            hardware = sys_node / "device"
            if (not stat.S_ISCHR(info.st_mode) or os.major(info.st_rdev) != 81
                    or (sys_node / "index").read_text().strip() != "0"
                    or (hardware / "subsystem").resolve(strict=True).name != "usb"
                    or (hardware / "driver").resolve(strict=True).name != "uvcvideo"
                    or re.search(r"eufy|virtual|loopback|hdmi|capture", (sys_node / "name").read_text(), re.I)):
                continue
            choices.setdefault(path, candidate)
        except (OSError, ValueError, RuntimeError):
            continue
    if len(choices) != 1:
        raise ValueError("Choose a single USB webcam")
    return str(next(iter(choices.values())))


def _camera_options(device):
    # Only inspect the physical USB parent of the selected UVC node. The
    # C910 advertises raw YUYV first but can deliver no frames in that mode
    # with its stereo mic running. Its native 15 fps MJPEG stream leaves
    # enough USB bandwidth for both and still feeds our 8 fps return view.
    try:
        node = Path(device).resolve(strict=True)
        if node.parent != _DEVICE or not re.fullmatch(r"video[0-9]+", node.name):
            return []
        usb = (_SYS_VIDEO / node.name / "device").resolve(strict=True).parent
        if ((usb / "idVendor").read_text().strip().lower() == "046d"
                and (usb / "idProduct").read_text().strip().lower() == "0821"):
            return ["-input_format", "mjpeg", "-framerate", "15"]
    except (OSError, ValueError, RuntimeError):
        pass
    return []


def _video_command(device):
    return ["/usr/bin/ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
            "-max_alloc", "67108864", "-filter_threads", "1", "-threads", "1",
            "-f", "v4l2", *_camera_options(device), "-video_size", "640x480", "-i", device,
            "-map", "0:v:0", "-an", "-sn", "-dn", "-map_metadata", "-1",
            "-vf", "fps=8,scale=480:270:force_original_aspect_ratio=decrease:flags=bilinear,"
                   "pad=480:270:(ow-iw)/2:(oh-ih)/2,setsar=1",
            "-threads", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]


def _jpeg(raw):
    # Fixed-size frames have no attached device information or EXIF.
    with Image.frombytes("RGB", _VIDEO_SIZE, bytes(raw)) as frame, io.BytesIO() as encoded:
        frame.save(encoded, "JPEG", quality=76)
        if encoded.tell() > 131072:
            raise ValueError("Camera frame is too large")
        return encoded.getvalue()


def _spawn(command, capture):
    return subprocess.Popen(command, env=_environment(), close_fds=True, bufsize=0,
                            pipesize=-1 if capture else 4096,
                            stdin=subprocess.DEVNULL if capture else subprocess.PIPE,
                            stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)


def _kill(process):
    with suppress(OSError):
        if process.poll() is None:
            process.kill()


class CallMedia:
    """One call. Keep device discovery and all pipe I/O off the TV thread."""

    def __init__(self):
        self.playback_ok = True
        self._lock = threading.Condition()
        self._launch = threading.Lock()
        self._closed = False
        self._children = set()
        self._speaker_thread = self._return_thread = None
        self._out = bytearray()
        self._pcm = bytearray()
        self._photo = b""
        self._state = "off"
        self._heartbeat = self._last_audio = self._last_video = self._last_out = 0.

    def _listening(self, now):
        return self._state in ("starting", "connected") and now - self._heartbeat < _HEARTBEAT

    def _start(self, command, *, capture=False):
        with self._launch:
            if self._closed or (capture and not self._listening(time.monotonic())):
                raise OSError("Call ended")
            process = _spawn(command, capture)
            self._children.add(process)
            return process

    def _stop(self, *processes):
        for process in processes:
            if process is not None:
                _kill(process)
        for process in processes:
            if process is not None:
                with suppress(*_ERRORS):
                    process.wait(timeout=.25)
                with suppress(OSError):
                    (process.stdout or process.stdin).close()
                with self._launch:
                    self._children.discard(process)

    def play(self, pcm):
        if not isinstance(pcm, bytes) or not pcm or len(pcm) % 2:
            return
        with self._lock:
            if self._closed or not self.playback_ok:
                return
            now = time.monotonic()
            if now - self._last_out > .5:
                self._out.clear()
            self._out.extend(pcm[-_AUDIO_LIMIT:])
            del self._out[:-_AUDIO_LIMIT]
            self._last_out = now
            if self._speaker_thread is None:
                self._speaker_thread = threading.Thread(target=self._play, daemon=True, name="call-speaker")
                self._speaker_thread.start()
            self._lock.notify()

    def _play(self):
        process = None
        blocked_at = None
        try:
            process = self._start(["/usr/bin/pacat", "--playback", "--device=" + _speaker(), *_AUDIO])
            os.set_blocking(process.stdin.fileno(), False)
            while process.poll() is None:
                with self._lock:
                    if self._closed:
                        return
                    if not self._out:
                        blocked_at = None
                        self._lock.wait(.2)
                        continue
                    if time.monotonic() - self._last_out > .5:
                        self._out.clear()
                        continue
                    # Below Linux PIPE_BUF so a write is either complete or would block.
                    written = process.stdin.write(self._out[:3200])
                    if written is None:
                        if blocked_at is None:
                            blocked_at = time.monotonic()
                        elif time.monotonic() - blocked_at > 1:
                            raise OSError("HDMI audio stalled")
                        self._lock.wait(.01)
                    elif written <= 0 or written % 2:
                        raise OSError("Invalid audio write")
                    else:
                        blocked_at = None
                        del self._out[:written]
        except _ERRORS:
            pass
        finally:
            with self._lock:
                if not self._closed:
                    self.playback_ok = False
                self._out.clear()
            self._stop(process)

    def enable_return(self):
        """Only the local Y handler can call this. Never restart on a heartbeat."""
        with self._lock:
            if self._closed or self._state != "off":
                return
            self._state = "starting"
            self._heartbeat = time.monotonic()
            self._return_thread = threading.Thread(target=self._capture, daemon=True, name="call-return")
            self._return_thread.start()

    def _unavailable(self):
        self._state = "off" if self._closed else "unavailable"
        self._pcm.clear()
        self._photo = b""

    def _capture(self):
        camera = mic = None
        try:
            device = _camera()
            if not self._listening(time.monotonic()):
                return
            source = _microphone()
            camera = self._start(_video_command(device), capture=True)
            mic = self._start(["/usr/bin/parec", "--record", "--device=" + source, *_AUDIO], capture=True)
            frame = bytearray()
            extra = b""
            started = time.monotonic()
            while camera.poll() is None and mic.poll() is None:
                now = time.monotonic()
                oldest = min(self._last_audio or started, self._last_video or started)
                timeout = 4 if self._state == "starting" else 1
                if not self._listening(now) or now - oldest > timeout:
                    break
                # Unbuffered pipes, one reader each. A stalled source cannot block
                # the two-second watchdog or leave the other device running.
                ready, _, _ = select.select([mic.stdout, camera.stdout], [], [], .05)
                for stream in ready:
                    audio = stream is mic.stdout
                    chunk = stream.read(4096 if audio else _FRAME_SIZE - len(frame))
                    if not chunk:
                        return
                    if audio:
                        data = extra + chunk
                        split = len(data) & ~1
                        chunk, extra = data[:split], data[split:]
                    else:
                        frame.extend(chunk)
                        if len(frame) < _FRAME_SIZE:
                            continue
                        chunk = _jpeg(frame)
                        frame.clear()
                    with self._lock:
                        now = time.monotonic()
                        if not self._listening(now):
                            return
                        if audio and chunk:
                            if now - self._last_audio > .5:
                                self._pcm.clear()
                            self._last_audio = now
                            self._pcm.extend(chunk)
                            del self._pcm[:-_AUDIO_LIMIT]
                        elif not audio:
                            self._last_video, self._photo = now, chunk
                        if self._last_audio and self._last_video:
                            self._state = "connected"
        except _ERRORS:
            pass
        finally:
            with self._lock:
                self._unavailable()
            self._stop(camera, mic)

    def read_return(self):
        with self._lock:
            now = time.monotonic()
            if self._state in ("starting", "connected"):
                if self._listening(now):
                    self._heartbeat = now
                else:
                    self._unavailable()
            if self._state != "connected":
                return b"", b"", self._state
            audio = bytes(self._pcm) if now - self._last_audio <= .5 else b""
            photo = self._photo if now - self._last_video <= .5 else b""
            self._pcm.clear()
            self._photo = b""
            return audio, photo, "connected"

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._unavailable()
            self._out.clear()
            self._lock.notify_all()
        with self._launch:
            for process in self._children:
                _kill(process)
        for worker in (self._speaker_thread, self._return_thread):
            if worker is not None:
                worker.join(timeout=.25)
