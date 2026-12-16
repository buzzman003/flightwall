"""Exercise the real WebSocket client with the socket replaced before I/O."""

import asyncio
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import json
import logging
import ssl
import threading
from types import SimpleNamespace

import pytest
from websockets.exceptions import InvalidStatus

from flightwall import datalink_transport as link


KEY = "synthetic-local-test-key"
HELLO = b'{"type":"hello","protocols":["acars","vdl2"]}'
EVENT = {"type": "message", "protocol": "acars", "ts": "2026-01-01T10:11:12Z",
         "aircraft": {"callsign": "DAL123", "reg": "N123AB"}, "label": "H1"}
MESSAGE = json.dumps(EVENT).encode()


class MockSocket:
    def __init__(self):
        self.opened = []
        self.stop = threading.Event()
        self.frames = []
        self.seen = []
        self.closed = False
        self.error = None
        self.transport = SimpleNamespace(abort=self.abort)

    def abort(self):
        self.closed = True

    async def handshake(self, headers, agent):
        self.headers = headers
        self.agent = agent
        if self.error:
            raise self.error

    def start_keepalive(self):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        self.closed = True

    async def recv(self, *, decode):
        assert decode is False
        if self.frames:
            return self.frames.pop(0)
        raise OSError("fake disconnect")

    def run(self, *frames, key=KEY, receive=None, budget=10**6, seconds=4):
        self.frames = list(frames)
        return link.run_stream(key, self.stop, receive or self.seen.append,
                               max_bytes=budget, max_seconds=seconds)


@pytest.fixture
def socket(monkeypatch):
    sock = MockSocket()

    async def open_fake(client):
        sock.opened.append(client)
        return sock

    monkeypatch.setattr(link._SingleHost, "open_tcp_connection", open_fake)
    return sock


def test_single_connection_and_metadata_only(socket, caplog, monkeypatch, tmp_path):
    caplog.set_level(logging.DEBUG)
    log = tmp_path / "do-not-create"
    monkeypatch.setenv("SSLKEYLOGFILE", str(log))
    frame = {**EVENT, "text": "private", "station": "private", "position": {"lat": 10},
             "aircraft": {**EVENT["aircraft"], "extra": "private"}}
    assert socket.run(HELLO, json.dumps(frame).encode()) == 0
    assert socket.seen == [EVENT] and socket.closed
    client, = socket.opened
    assert client.uri == "wss://api.adsb.lol/1/aircraft-data-links"
    assert client.proxy is None
    assert client.logger.disabled and not client.logger.propagate
    assert socket.headers == {"x-api-key": KEY}
    assert socket.agent.startswith("FlightWall/")
    tls = client.create_connection_kwargs["ssl"]
    assert tls.check_hostname and tls.verify_mode == ssl.CERT_REQUIRED
    assert not log.exists() and KEY not in caplog.text and "private" not in caplog.text


@pytest.mark.parametrize("first", [b"", b"[]", MESSAGE, b'{"type":"hello","protocols":["zz"]}',
                                   b'{"type":"hello","protocols":"acars"}'])
def test_greeting_required(socket, first):
    assert socket.run(first, HELLO, MESSAGE) == 0
    assert socket.closed and not socket.seen and socket.frames == [HELLO, MESSAGE]


def test_enforce_announced_protocol_and_callback_stop(socket):
    def receive(record):
        socket.seen.append(record)
        return False

    assert socket.run(HELLO, b"{", b"null", MESSAGE.replace(b"acars", b"hfdl"),
                      MESSAGE.replace(b"message", b"other"), MESSAGE, MESSAGE, receive=receive) == 0
    assert socket.seen == [EVENT] and socket.frames == [MESSAGE] and socket.closed


def test_byte_limit_counts_greeting_and_rejected_frames(socket):
    assert socket.run(HELLO, b"{}", MESSAGE, MESSAGE, budget=len(HELLO) + len(MESSAGE) + 1) == 0
    assert socket.closed and not socket.seen and socket.frames == [MESSAGE]


@pytest.mark.parametrize("status", [301, 302, 307, 308, 401, 503])
def test_never_redirect_or_retry(socket, status):
    response = SimpleNamespace(status_code=status, headers={"Location": "wss://other.invalid/"})
    socket.error = InvalidStatus(response)
    assert socket.run() == 0
    assert len(socket.opened) == 1 and socket.closed


@pytest.mark.parametrize(("value", "delay"), [("670", 670), ("", 1800), ("x", 1800), ("0", 1)])
def test_quota_backoff(socket, value, delay):
    response = SimpleNamespace(status_code=429, headers={"Retry-After": value})
    socket.error = InvalidStatus(response)
    assert socket.run() == delay and socket.closed


def test_quota_backoff_accepts_http_date(socket):
    future = datetime.now(timezone.utc) + timedelta(seconds=200)
    response = SimpleNamespace(status_code=429, headers={"Retry-After": format_datetime(future)})
    socket.error = InvalidStatus(response)
    assert 195 <= socket.run() <= 200


def test_no_connection_without_key_or_budget_or_permission(socket):
    for key in ("", "short", KEY + "\r\n", "sk-proj-" + KEY):
        assert socket.run(key=key) == 0
    assert socket.run(seconds=0) == socket.run(budget=0) == 0
    socket.stop.set()
    assert socket.run() == 0 and not socket.opened


@pytest.mark.parametrize("at", ["handshake", "recv"])
def test_stop_interrupts_idle_connection(socket, monkeypatch, at):
    async def stalled(*args, **kwargs):
        socket.stop.set()
        await asyncio.sleep(2)
        pytest.fail("stop event ignored")

    monkeypatch.setattr(link, "_STOP_INTERVAL", 0.01)
    monkeypatch.setattr(socket, at, stalled)
    assert socket.run() == 0 and socket.stop.is_set() and socket.closed
