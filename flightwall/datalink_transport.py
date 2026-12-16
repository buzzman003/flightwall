"""One metered, receive-only ADSB.lol connection for the flight worker."""

import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import logging
import math
import re
import ssl

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from . import __version__


_ENDPOINT = "wss://api.adsb.lol/1/aircraft-data-links"
_PROTOCOLS = ("acars", "vdl2", "hfdl")
_MAX_FRAME = 192 * 1024
_STOP_INTERVAL = 0.5

# WebSocket debug logging would include the handshake headers and frame text.
_QUIET = logging.Logger(__name__)
_QUIET.disabled = True
_QUIET.propagate = False


class _SingleHost(connect):
    def process_redirect(self, exc):
        # websockets follows redirects by default, including custom headers.
        return exc


def _retry_after(response):
    if response.status_code != 429:
        return 0
    try:
        value = response.headers.get("Retry-After", "").strip()
        if len(value) <= 128:
            if re.fullmatch(r"[0-9]+", value):
                return min(7 * 86400, max(1, int(value)))
            stamp = parsedate_to_datetime(value)
            delay = (stamp - datetime.now(timezone.utc)).total_seconds()
            return min(7 * 86400, max(1, math.ceil(delay)))
    except (ValueError, TypeError, KeyError, OverflowError):
        pass
    return 1800


def _metadata(frame, protocols):
    if (not isinstance(frame, dict) or frame.get("protocol") not in protocols
            or frame.get("type") not in ("message", "position")
            or not isinstance(frame.get("ts"), str)
            or not isinstance(frame.get("aircraft"), dict)):
        return None
    # Drop message bodies, station data and positions at the network boundary.
    record = {k: frame[k] for k in ("type", "protocol", "ts", "label")
              if isinstance(frame.get(k), str)}
    aircraft = frame["aircraft"]
    fields = ("callsign", "reg", "icao")
    if any(aircraft.get(k) is not None and not isinstance(aircraft[k], str) for k in fields):
        return None
    record["aircraft"] = {k: aircraft[k] for k in fields if k in aircraft}
    return record


async def _consume(socket, stop, receive, remaining, deadline):
    loop = asyncio.get_running_loop()
    protocols = None
    while remaining > 0 and not stop.is_set() and loop.time() < deadline:
        async with asyncio.timeout(12 if protocols is None else 90):
            raw = await socket.recv(decode=False)
        remaining -= len(raw)  # Count the greeting and rejected frames too.
        if remaining < 0 or stop.is_set() or loop.time() >= deadline:
            return
        try:
            frame = json.loads(raw)
        except (ValueError, RecursionError):
            frame = None
        finally:
            del raw
        if protocols is None:
            if not isinstance(frame, dict) or frame.get("type") != "hello":
                return
            advertised = frame.get("protocols")
            if not isinstance(advertised, list):
                return
            protocols = tuple(p for p in _PROTOCOLS if p in advertised)
            if not protocols:
                return
            continue
        record = _metadata(frame, protocols)
        del frame
        if record is not None and receive(record) is False:
            return


async def _session(key, stop, receive, max_bytes, deadline):
    # PROTOCOL_TLS_CLIENT verifies certificates and hostnames. Constructing it
    # directly also avoids inheriting an SSLKEYLOGFILE from the environment.
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.load_default_certs()
    if stop.is_set() or asyncio.get_running_loop().time() >= deadline:
        return
    async with _SingleHost(
        _ENDPOINT, ssl=tls, proxy=None, compression=None,
        additional_headers={"x-api-key": key}, user_agent_header=f"FlightWall/{__version__}",
        open_timeout=10, close_timeout=1, max_queue=8, max_size=min(_MAX_FRAME, max_bytes),
        ping_interval=None, logger=_QUIET,  # Server pings still get automatic pongs.
    ) as socket:
        await _consume(socket, stop, receive, max_bytes, deadline)


async def _watch(key, stop, receive, max_bytes, max_seconds):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max_seconds
    task = asyncio.create_task(_session(key, stop, receive, max_bytes, deadline))
    while not task.done() and not stop.is_set() and (left := deadline - loop.time()) > 0:
        await asyncio.wait({task}, timeout=min(_STOP_INTERVAL, left))
    if not task.done():
        task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


def run_stream(key, stop, receive, *, max_bytes, max_seconds):
    """Use one pre-reserved handshake. Return a shared backoff only for 429."""
    if (stop.is_set() or not isinstance(key, str)
            or not re.fullmatch(r"[a-zA-Z0-9._~-]{16,256}", key)
            or key.startswith(("sk-proj-", "sk-svcacct-"))
            or type(max_bytes) is not int or max_bytes <= 0
            or type(max_seconds) not in (float, int) or not 0 < max_seconds <= 86400):
        return 0
    try:
        asyncio.run(_watch(key, stop, receive, max_bytes, max_seconds), debug=False)
    except InvalidStatus as exc:
        return _retry_after(exc.response)
    except Exception:
        # Never print, persist or pass on exceptions with untrusted response data.
        pass
    return 0
