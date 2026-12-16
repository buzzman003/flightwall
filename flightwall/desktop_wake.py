"""Optional, fixed-target Wake-on-LAN from a paired browser on Batocera."""
import hashlib
import ipaddress
import json
import math
import re
import socket
import struct
import sys
import time

from .config import private_json

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_MINI_PAGE = re.compile(rf"https://{_LABEL}\.{_LABEL}\.ts\.net:8443/")
_PRIVATE = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
_COOLDOWN = 30


def _read(path, limit):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError
    return json.loads(path.read_text(encoding="utf-8"))


def _target(path):
    try:
        value = _read(path, 512)
        if not isinstance(value, dict) or set(value) - {"mac", "broadcast", "mini_url"}:
            return None
        if "mini_url" in value and not _MINI_PAGE.fullmatch(value["mini_url"]):
            return None
        mac = value["mac"].replace("-", ":")
        if not re.fullmatch(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", mac):
            return None
        mac = bytes.fromhex(mac.replace(":", ""))
        if mac[0] & 1 or not any(mac):
            return None
        broadcast = ipaddress.IPv4Address(value["broadcast"])
        if str(broadcast) != value["broadcast"] or not any(broadcast in net for net in _PRIVATE):
            return None
        if broadcast.packed[-1] == 255:
            return mac, str(broadcast), value.get("mini_url")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return None


def _on_lan(sock, address):
    # Batocera/Linux. Require the actual broadcast of an up, broadcast-capable
    # interface. A private address ending in .255 alone can still be a host.
    if sys.platform != "linux":
        return False
    from fcntl import ioctl
    for _, name in socket.if_nameindex():
        request = struct.pack("16s24x", name.encode())
        try:
            flags = struct.unpack_from("H", ioctl(sock, 0x8913, request), 16)[0]  # SIOCGIFFLAGS
            if flags & 3 == 3:  # IFF_UP | IFF_BROADCAST
                dest = ioctl(sock, 0x8919, request)[20:24]  # SIOCGIFBRDADDR
                if dest == socket.inet_aton(address):
                    return True
        except OSError:
            continue
    return False


def _send(mac, address):
    packet = b"\xff" * 6 + mac * 16
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(0.5)
        if not _on_lan(sock, address):
            raise OSError
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_DONTROUTE, 1)
        if sock.sendto(packet, (address, 9)) != len(packet):
            raise OSError


class DesktopWake:
    """Companion serializes requests under its pairing/revocation lock."""
    def __init__(self, directory):
        self.config = directory / "desktop-wake.json"
        self.recent = directory / "desktop-wake-recent.json"
        self.next_send = 0

    def _history(self):
        if not self.recent.exists():
            return [], 0
        record = _read(self.recent, 4096)
        keys = record["keys"]
        if not isinstance(keys, list) or not all(isinstance(key, str) for key in keys):
            raise ValueError
        return keys, record["at"]

    def _remaining(self, at):
        seconds = max(self.next_send - time.monotonic(), at + _COOLDOWN - time.time())
        return min(_COOLDOWN, max(0, math.ceil(seconds)))

    def state(self):
        target = _target(self.config)
        if target is None:
            return None
        try:
            state = {"retryAfter": self._remaining(self._history()[1])}
        except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
            return None
        if target[2]:
            state["miniUrl"] = target[2]
        return state

    def request(self, body):
        if (set(body) != {"id", "confirm"} or body["confirm"] is not True
                or not isinstance(body["id"], str) or not re.fullmatch("[a-f0-9]{32}", body["id"])):
            return 400, {"error": "Confirm one desktop wake request."}
        target = _target(self.config)
        if target is None:
            return 404, {"error": "Desktop wake is unavailable."}
        key = hashlib.sha256(body["id"].encode("ascii")).hexdigest()
        try:
            keys, at = self._history()
            if key in keys:
                return 409, {"error": "This wake request has already been used."}
            remaining = self._remaining(at)
            if remaining:
                return 429, {"error": f"Wait {remaining} seconds before trying again.", "retryAfter": remaining}
            # Reserve before sending so a lost response or restart cannot replay it.
            private_json(self.recent, {"at": time.time(), "keys": keys[-31:] + [key]})
            self.next_send = time.monotonic() + _COOLDOWN
            _send(*target[:2])
        except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
            return 503, {"error": "Couldn’t send the signal. Check the home network and try again in 30 seconds."}
        return 200, {"sent": True, "retryAfter": _COOLDOWN}
