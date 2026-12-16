"""Private optional desktop wake. No packets leave these tests."""
import socket
import struct
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from flightwall import desktop_wake
from flightwall.config import private_json
from flightwall.desktop_wake import _on_lan
from test_family_companion import join, phone
from test_onboarding import Handler

TARGET = {"mac": "02:11:22:33:44:55", "broadcast": "10.65.10.255"}
PAGE = "https://desktop.demo.ts.net:8443/"
WAKE = {"id": "a" * 32, "confirm": True}


@pytest.fixture(autouse=True)
def udp():
    with patch.object(desktop_wake.socket, "socket") as factory, patch.object(desktop_wake, "_on_lan", return_value=True):
        sock = factory.return_value.__enter__.return_value
        sock.sendto.return_value = 102
        yield sock


def test_optional_owner_only_authenticated_wake(phone, tmp_path, udp):
    join(phone, "chris")
    assert "desktopWake" not in phone("state").value()
    assert phone("wake-desktop", WAKE).status == 404
    private_json(tmp_path / "desktop-wake.json", TARGET | {"mini_url": PAGE})
    state = phone("state")
    assert state.value()["desktopWake"] == {"retryAfter": 0, "miniUrl": PAGE}
    assert all(value.encode() not in state.wfile.getvalue() for value in TARGET.values())
    for header in ({"Origin": "https://other.test"}, {"X-Flight-Wall": None}, {"Authorization": "Bearer abc"}):
        assert phone("wake-desktop", WAKE, **header).status == 403
    assert phone("wake-desktop", WAKE, Cookie="").status == 401
    h = Handler(WAKE, {"Cookie": phone.cookie, "X-Flight-Wall": "family"})
    h.headers["Origin"] = "https://other.test"
    phone.router.handle(h, "POST", "/companion/wake-desktop")
    assert h.status == 403
    for extra in (TARGET, {"port": 9}, {"id": "invalid"}, {"confirm": 1}, {"mini_url": PAGE}):
        assert phone("wake-desktop", WAKE | extra).status == 400
    for mode in ("guest_mode", "demo"):
        phone.runtime.config.update({mode: True})
        assert phone("wake-desktop", WAKE).status == 403
        phone.runtime.config.update({mode: False})
    join(phone, "lisa")
    assert "desktopWake" not in phone("state").value()
    assert phone("wake-desktop", WAKE).status == 403
    udp.sendto.assert_not_called()


def test_shared_cooldown_and_retry_across_restart(phone, tmp_path, udp):
    private_json(tmp_path / "desktop-wake.json", TARGET)
    join(phone, "chris")
    assert phone("state").value()["desktopWake"] == {"retryAfter": 0}
    assert phone("wake-desktop", WAKE).value() == {"sent": True, "retryAfter": 30}
    packet = b"\xff" * 6 + bytes.fromhex("021122334455") * 16
    udp.sendto.assert_called_once_with(packet, (TARGET["broadcast"], 9))
    join(phone, "chris", device="tablet")
    new = WAKE | {"id": "b" * 32}
    assert phone("wake-desktop", new).status == 429
    phone.router.companion.desktop_wake = desktop_wake.DesktopWake(tmp_path)
    assert 0 < phone("state").value()["desktopWake"]["retryAfter"] <= 30
    assert phone("wake-desktop", new).status == 429
    later = desktop_wake.time.time() + 31
    with patch.object(desktop_wake.time, "time", return_value=later):
        assert phone("wake-desktop", WAKE).status == 409
        assert udp.sendto.call_count == 1
        assert phone("wake-desktop", new).status == 200
        assert udp.sendto.call_count == 2


@pytest.mark.parametrize("invalid", [
    {"mac": "01:23:45:67:89:ab"}, {"mac": "00:00:00:00:00:00"}, {"mac": None},
    {"broadcast": "10.1.1.8"}, {"broadcast": "8.8.8.255"}, {"broadcast": "255.255.255.255"},
    {"port": 7}, {"mini_url": PAGE + "?id=1"}, {"mini_url": PAGE.replace("https", "http")},
    {"mini_url": "https://user@desktop.demo.ts.net:8443/"}, {"mini_url": "https://host.demo.ts.net.evil:8443/"},
])
def test_invalid_private_config(tmp_path, udp, invalid):
    private_json(tmp_path / "desktop-wake.json", TARGET | invalid)
    wake = desktop_wake.DesktopWake(tmp_path)
    assert wake.state() is None
    assert wake.request(WAKE)[0] == 404
    udp.sendto.assert_not_called()


def test_private_address_must_also_be_local_broadcast(tmp_path, udp):
    private_json(tmp_path / "desktop-wake.json", TARGET)
    with patch.object(desktop_wake, "_on_lan", return_value=False):
        status, response = desktop_wake.DesktopWake(tmp_path).request(WAKE)
    assert status == 503 and TARGET["broadcast"] not in str(response)
    udp.sendto.assert_not_called()


def test_linux_interface_check_requires_up_and_configured_broadcast(udp):
    def ioctl(sock, code, request):
        assert sock is udp and request.startswith(b"eth0\x00")
        if code == 0x8913:
            return struct.pack("16xH22x", flags)
        assert code == 0x8919
        return struct.pack("20x4s16x", socket.inet_aton(TARGET["broadcast"]))

    with (patch("sys.platform", "linux"),
          patch.dict("sys.modules", {"fcntl": SimpleNamespace(ioctl=ioctl)}),
          patch.object(socket, "if_nameindex", return_value=[(1, "eth0")])):
        for flags in (0, 1, 2):
            assert not _on_lan(udp, TARGET["broadcast"])
        flags = 3
        assert not _on_lan(udp, "10.65.11.255")
        assert _on_lan(udp, TARGET["broadcast"])
