"""One fixed local film, controlled only through the paired Companion."""
from datetime import datetime
import hashlib
from pathlib import Path
import socket
import subprocess
import threading

from .call_media import _environment

ROOT = Path("/userdata/system/flightwall-fireplace")
MOVIE = ROOT / "Kaminfeuer.webm"
SOCKET = ROOT / "control.sock"
LOCK = threading.Lock()


def available(now):
    return now.date().isoformat() <= "2027-01-05" and MOVIE.is_file()


def control(start, now):
    with LOCK:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(.5)
            try:
                client.connect(str(SOCKET))
            except (FileNotFoundError, ConnectionRefusedError):
                pass
            else:
                if not start:
                    client.sendall(b'{"command":["quit"]}\n')
                return
        if not start:
            return
        if (not available(now) or MOVIE.is_symlink() or MOVIE.stat().st_size != 3751546
                or hashlib.sha256(MOVIE.read_bytes()).hexdigest() !=
                "6877a624fb725ea225c06b9341280a340240bf036fab90443be58cedb8dfd87e"):
            raise ValueError
        env = dict(_environment(), DISPLAY=":0.0")
        window = subprocess.check_output(["/usr/bin/xdotool", "getactivewindow", "getwindowname"],
                                         timeout=2, env=env, stderr=subprocess.DEVNULL)
        if window.strip() != b"Flight Wall":
            raise ValueError
        end = datetime(2027, 1, 6, tzinfo=now.tzinfo)
        seconds = max(1, min(3600, int((end - now).total_seconds())))
        player = subprocess.Popen(
            ["/usr/bin/timeout", str(seconds), "/usr/bin/mpv", "--no-config", "--no-audio",
             "--fullscreen", "--ontop", "--loop-file=inf", "--title=Flight Wall Fireplace",
             "--input-ipc-server=" + str(SOCKET), str(MOVIE)],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
        try:
            player.wait(timeout=.5)
        except subprocess.TimeoutExpired:
            threading.Thread(target=player.wait, daemon=True).start()
            return
        raise ValueError
