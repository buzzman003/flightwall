"""Synthetic intercom devices. Never enumerate or open host media hardware."""
from collections import deque
import io
from pathlib import Path
import subprocess
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image
import pytest

from flightwall import call_media as media


HDMI = "alsa_output.pci-0000_00_00.1.hdmi-stereo"
USB = "alsa_input.usb-Synthetic_Webcam-00.analog-stereo"
CAMERA = "/dev/v4l/by-id/usb-Synthetic-video-index0"
SOURCES = ("2\talsa_output.pci-card.hdmi-stereo.monitor\tPipeWire\n"
           "3\talsa_input.pci-card.analog-stereo\tPipeWire\n"
           f"4\t{USB}\tPipeWire")


def wait_for(predicate):
    limit = time.monotonic() + 2
    while not predicate():
        assert time.monotonic() < limit, "Synthetic intercom did not reach expected state"
        time.sleep(.005)


class Pipe:
    def __init__(self):
        self.incoming = deque()
        self.writes = []
        self.blocked = self.closed = False
        self.attempted = threading.Event()

    def fileno(self):
        return 456

    def write(self, data):
        self.attempted.set()
        if self.blocked:
            return None
        self.writes.append(bytes(data))
        return len(data)

    def read(self, limit):
        data = self.incoming.popleft()
        if len(data) > limit:
            self.incoming.appendleft(data[limit:])
        return data[:limit]

    def close(self):
        self.closed = True


class Device:
    def __init__(self, capture):
        self.stdin = None if capture else Pipe()
        self.stdout = Pipe() if capture else None
        self.done = False

    def poll(self):
        return 0 if self.done else None

    def kill(self):
        self.done = True

    def wait(self, timeout):
        assert self.done and timeout < 1
        return 0


@pytest.fixture
def rig(monkeypatch):
    devices = {"pacat": Device(False), "parec": Device(True), "ffmpeg": Device(True)}
    source = Mock(side_effect=lambda *args: HDMI if args == ("get-default-sink",) else SOURCES)
    camera = Mock(return_value=CAMERA)
    spawn = Mock(side_effect=lambda args, capture: devices[Path(args[0]).name])
    clock = Mock(return_value=100.)
    blocking = Mock()

    def select(inputs, outputs, errors, timeout):
        assert 0 < timeout <= .1
        ready = [pipe for pipe in inputs if pipe.incoming]
        if not ready:
            time.sleep(.002)
        return ready, [], []

    monkeypatch.setattr(media, "_pactl", source)
    monkeypatch.setattr(media, "_camera", camera)
    monkeypatch.setattr(media, "_spawn", spawn)
    monkeypatch.setattr(media, "select", SimpleNamespace(select=select))
    monkeypatch.setattr(media, "os", SimpleNamespace(set_blocking=blocking))
    monkeypatch.setattr(media, "time", SimpleNamespace(monotonic=clock))
    session = media.CallMedia()
    try:
        yield SimpleNamespace(session=session, source=source, camera=camera, spawn=spawn,
                              clock=clock, blocking=blocking, player=devices["pacat"],
                              video=devices["ffmpeg"], mic=devices["parec"])
    finally:
        session.close()


def test_no_media_discovery_before_use_and_none_after_close(rig):
    session = rig.session
    session.play(b"")
    session.play(b"x")
    assert session.playback_ok and session.read_return() == (b"", b"", "off")
    session.close()
    session.enable_return()
    session.play(b"\0\0")
    session.close()
    assert session.read_return() == (b"", b"", "off")
    for operation in rig.camera, rig.source, rig.spawn:
        operation.assert_not_called()


def test_speaker_never_opens_inputs_and_drops_backlog_when_blocked(rig):
    session = rig.session
    out = rig.player.stdin
    out.blocked = True
    session.play(b"\x01\x02")
    assert out.attempted.wait(1)
    session.play(b"\x03\x04" * 10000)
    out.blocked = False
    wait_for(lambda: len(out.writes) == 5)
    assert b"".join(out.writes) == b"\x03\x04" * 8000
    rig.blocking.assert_called_once_with(456, False)
    args, capture = rig.spawn.call_args.args
    assert args[:3] == ["/usr/bin/pacat", "--playback", "--device=" + HDMI] and not capture
    assert {"--format=s16le", "--rate=16000", "--channels=1", "--raw"} <= set(args)
    rig.source.assert_called_once_with("get-default-sink")
    rig.camera.assert_not_called()
    assert session.playback_ok and session.read_return() == (b"", b"", "off")
    session.close()
    assert rig.player.done and out.closed


@pytest.mark.parametrize("failure", ["analog", "no_pacat", "stopped"])
def test_playback_failure_does_not_retry_or_start_capture(rig, failure):
    if failure == "analog":
        rig.source.side_effect = lambda *args: "alsa_output.pci-card.analog-stereo"
    elif failure == "no_pacat":
        rig.spawn.side_effect = FileNotFoundError()
    else:
        rig.player.done = True
    rig.session.play(b"\x01\x02")
    wait_for(lambda: not rig.session.playback_ok)
    rig.session.play(b"\x01\x02")
    assert rig.spawn.call_count == int(failure != "analog")
    rig.camera.assert_not_called()
    rig.source.assert_called_once()


@pytest.mark.parametrize("devices", [
    "", "1 alsa_input.pci-analog.stereo", "1 alsa_input.usb-headset.monitor",
    "1 alsa_output.usb-USB.monitor", "1 alsa_input.usb-EufyCamera-01.analog",
    "1 alsa_input.usb-virtual-echo", "1 alsa_input.usb-test;unsafe",
    SOURCES + "\n5 alsa_input.usb-second-mic", "bad alsa_input.usb-test",
])
def test_no_default_monitor_network_or_ambiguous_microphone_fallback(rig, devices):
    rig.source.side_effect = lambda *args: devices
    rig.session.enable_return()
    wait_for(lambda: rig.session.read_return()[2] == "unavailable")
    rig.spawn.assert_not_called()
    rig.source.assert_called_once_with("list", "short", "sources")


def test_missing_camera_does_not_open_even_a_valid_usb_mic(rig):
    rig.camera.side_effect = ValueError()
    rig.session.enable_return()
    wait_for(lambda: rig.session.read_return() == (b"", b"", "unavailable"))
    rig.spawn.assert_not_called()


def test_two_second_watchdog_runs_without_any_incoming_media(rig):
    rig.session.enable_return()
    wait_for(lambda: rig.spawn.call_count == 2)
    assert rig.session.read_return() == (b"", b"", "starting")
    rig.clock.return_value += 2.01
    wait_for(lambda: rig.mic.done and rig.video.done)
    assert rig.session.read_return() == (b"", b"", "unavailable")


def test_explicit_accept_starts_once_only_returns_new_bounded_media(rig):
    session = rig.session
    session.enable_return()
    session.enable_return()
    wait_for(lambda: rig.spawn.call_count == 2)
    assert session.read_return() == (b"", b"", "starting")
    (camera, capture), (mic, record) = (invocation.args for invocation in rig.spawn.call_args_list)
    assert capture and record
    assert camera[0] == "/usr/bin/ffmpeg" and camera[camera.index("-i") + 1] == CAMERA
    assert camera[-1] == "pipe:1" and "v4l2" in camera and "-an" in camera
    assert mic[:3] == ["/usr/bin/parec", "--record", "--device=" + USB]
    assert {"--format=s16le", "--rate=16000", "--channels=1", "--raw"} <= set(mic)
    rig.mic.stdout.incoming.extend([b"\x01", b"\x02" + b"\xff\x00" * 8000])
    wait_for(lambda: len(session._pcm) == 16000)
    assert session.read_return() == (b"", b"", "starting")
    red = b"\xff\x00\x00" * (480 * 270)
    green = b"\x00\xff\x00" * (480 * 270)
    rig.video.stdout.incoming.extend([red[:101], red[101:] + green])
    latest = media._jpeg(green)
    wait_for(lambda: session._photo == latest)
    pcm, jpg, state = session.read_return()
    assert pcm == b"\xff\x00" * 8000 and state == "connected"
    assert 0 < len(jpg) <= 131072
    with Image.open(io.BytesIO(jpg)) as frame:
        assert frame.format == "JPEG" and frame.size == (480, 270)
        assert frame.getpixel((10, 10))[1] > 245 and not frame.getexif()
    assert session.read_return() == (b"", b"", "connected")
    session.close()
    assert rig.mic.done and rig.video.done and rig.mic.stdout.closed and rig.video.stdout.closed
    assert session.read_return() == (b"", b"", "off")


@pytest.mark.parametrize("ended", ["lost_heartbeat", "late_poll", "camera_eof", "mic_exit"])
def test_return_watchdog_and_device_loss_stop_both_devices_and_erase_pending_data(rig, ended):
    session = rig.session
    session.enable_return()
    rig.mic.stdout.incoming.append(b"\x01\x02")
    rig.video.stdout.incoming.append(bytes(480 * 270 * 3))
    wait_for(lambda: session._state == "connected")
    if ended == "camera_eof":
        rig.video.stdout.incoming.append(b"")
    elif ended == "mic_exit":
        rig.mic.done = True
    else:
        rig.clock.return_value += 2.01
        if ended == "late_poll":
            assert session.read_return() == (b"", b"", "unavailable")
    wait_for(lambda: rig.mic.done and rig.video.done)
    assert session.read_return() == (b"", b"", "unavailable")
    assert not session._photo and not session._pcm and rig.spawn.call_count == 2


def test_camera_is_reaped_if_mic_start_fails(rig):
    rig.spawn.side_effect = [rig.video, OSError()]
    rig.session.enable_return()
    wait_for(lambda: rig.video.done)
    assert rig.session.read_return() == (b"", b"", "unavailable")


def test_frozen_subprocess_environment_and_no_disk_or_shell(monkeypatch):
    monkeypatch.setattr(media.sys, "platform", "linux")
    monkeypatch.setattr(media.sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/synthetic/bundled")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/synthetic/system")
    monkeypatch.setenv("PULSE_SERVER", "unix:/synthetic/pulse")
    monkeypatch.setenv("PULSE_SOURCE", "network")
    monkeypatch.setenv("FFREPORT", "synthetic")
    popen = Mock()
    monkeypatch.setattr(subprocess, "Popen", popen)
    media._spawn(["/usr/bin/parec"], True)
    options = popen.call_args.kwargs
    assert not options.get("shell") and options["bufsize"] == 0
    assert (options["stdin"], options["stdout"], options["stderr"]) == (
        subprocess.DEVNULL, subprocess.PIPE, subprocess.DEVNULL)
    assert options["env"]["LD_LIBRARY_PATH"] == "/synthetic/system"
    assert not {"FFREPORT", "PULSE_SOURCE", "LD_LIBRARY_PATH_ORIG"}.intersection(options["env"])
    monkeypatch.setenv("PULSE_SERVER", "tcp:example.invalid")
    with pytest.raises(OSError):
        media._spawn(["/usr/bin/parec"], True)
    popen.assert_called_once()


def test_camera_requires_local_usb_driver_and_prefers_persistent_identity(tmp_path, monkeypatch):
    dev, nodes = tmp_path / "dev", tmp_path / "sys"
    aliases = dev / "v4l/by-id"
    aliases.mkdir(parents=True)
    current = dev / "video2"
    current.touch()
    alias = aliases / "usb-Example-video-index0"
    alias.touch()
    info = nodes / current.name
    hardware = info / "device"
    hardware.mkdir(parents=True)
    (info / "index").write_text("0\n")
    (info / "name").write_text("Synthetic Webcam")
    # Synthetic sysfs link targets avoid using symlinks or device nodes on Windows.
    targets = {alias: current, hardware / "subsystem": tmp_path / "usb",
               hardware / "driver": tmp_path / "uvcvideo"}
    resolve, stat = Path.resolve, Path.stat

    def fake_resolve(self, strict=False):
        if self in targets:
            return targets[self]
        return resolve(self, strict=strict)

    def fake_stat(self, **kwargs):
        if self == current:
            return SimpleNamespace(st_mode=0, st_rdev=81)
        return stat(self, **kwargs)

    monkeypatch.setattr(media, "_DEVICE", dev)
    monkeypatch.setattr(media, "_SYS_VIDEO", nodes)
    monkeypatch.setattr(media, "os", SimpleNamespace(major=lambda device: 81))
    monkeypatch.setattr(media, "stat", SimpleNamespace(S_ISCHR=lambda mode: True))
    monkeypatch.setattr(Path, "resolve", fake_resolve)
    monkeypatch.setattr(Path, "stat", fake_stat)
    assert media._camera() == str(alias)
    alias.unlink()
    assert media._camera() == str(current)
    for name in ["Eufy webcam", "Loopback", "HDMI capture"]:
        (info / "name").write_text(name)
        with pytest.raises(ValueError):
            media._camera()
    (info / "name").write_text("Synthetic Webcam")
    targets[hardware / "subsystem"] = tmp_path / "platform"
    with pytest.raises(ValueError):
        media._camera()
    targets[hardware / "subsystem"] = tmp_path / "usb"
    targets[hardware / "driver"] = tmp_path / "v4l2loopback"
    with pytest.raises(ValueError):
        media._camera()


@pytest.mark.parametrize("vendor,product,c910", [
    ("046d", "0821", True), ("046D", "0821", True),
    ("046d", "082d", False), ("abcd", "0821", False), (None, None, False),
])
def test_c910_uses_native_mjpeg_with_mic(tmp_path, monkeypatch, vendor, product, c910):
    dev, nodes = tmp_path / "dev", tmp_path / "sys"
    dev.mkdir()
    camera = dev / "video4"
    camera.touch()
    alias = dev / "v4l/by-id/usb-Example-video-index0"
    interface = tmp_path / "usb" / "interface"
    interface.mkdir(parents=True)
    if vendor:
        (interface.parent / "idVendor").write_text(vendor + "\n")
        (interface.parent / "idProduct").write_text(product + "\n")
    targets = {alias: camera, nodes / camera.name / "device": interface}
    resolve = Path.resolve

    def fake_resolve(self, strict=False):
        if self in targets:
            return targets[self]
        return resolve(self, strict=strict)

    monkeypatch.setattr(media, "_DEVICE", dev)
    monkeypatch.setattr(media, "_SYS_VIDEO", nodes)
    monkeypatch.setattr(Path, "resolve", fake_resolve)
    for name in (str(camera), str(alias)):
        command = media._video_command(name)
        options = command[command.index("v4l2") + 1:command.index("-i")]
        expected = ["-input_format", "mjpeg", "-framerate", "15"] if c910 else []
        assert options == expected + ["-video_size", "640x480"]
        assert command[command.index("-i") + 1] == name
        assert command[-1] == "pipe:1"
