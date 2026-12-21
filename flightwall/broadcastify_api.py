"""Read-only Broadcastify Calls transport. The caller reserves each request.

Use one verified Atlanta channel per query. Never forward credentials
to the audio host or retain responses, signed links or JWTs on disk.
"""
from base64 import urlsafe_b64encode
from dataclasses import dataclass, field
import hmac
from http.client import HTTPSConnection
import json
import re
import time
from urllib.parse import urlencode

from . import __version__


# https://www.broadcastify.com/calls/coverage/ctid/?ctid=442&tagId=15
# KATL service and frequency in kHz, checked 2026-12-17.
CHANNELS = {
    "c-71142": ("CLD", 118100),
    "c-71143": ("GND", 121900),
    "c-71144": ("GND", 121750),
    "c-71146": ("TWR", 119500),
    "c-71147": ("TWR", 125325),
    "c-71148": ("TWR", 119100),
    "c-71149": ("TWR", 123850),
    "c-150175": ("TWR", 119300),
    "c-321781": ("APP", 124600),
    "c-321787": ("DEP", 125650),
}
_API = "api.bcfy.io"
_MEDIA = "calls.broadcastify.com"
_ORIGIN = "https://" + _MEDIA


@dataclass(frozen=True)
class Call:
    group: str
    ts: int
    duration: int
    url: str = field(repr=False)


class Unavailable(RuntimeError):
    """No usable live response. Do not expose transport details to the TV."""


class Backoff(Unavailable):
    """The provider refused or throttled the request."""


def _b64(raw):
    return urlsafe_b64encode(raw).rstrip(b"=")


def _token(credentials, now):
    key, kid, app = (credentials[name] for name in ("api_key", "key_id", "app_id"))
    if (not re.fullmatch(r"[!-~]{16,1024}", key)
            or not all(re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", s) for s in (kid, app))):
        raise ValueError
    header = dict(alg="HS256", typ="JWT", kid=kid)
    claims = dict(iss=app, iat=now, exp=now + 90)
    parts = b".".join(_b64(json.dumps(p, separators=(",", ":")).encode()) for p in (header, claims))
    return (parts + b"." + _b64(hmac.digest(key.encode(), parts, "sha256"))).decode("ascii")


def _get(path, *, jwt=None):
    # Host selection and authorization are inseparable. HTTPSConnection
    # follows neither system proxies nor redirect responses.
    headers = {"Accept-Encoding": "identity", "User-Agent": "FlightWall/" + __version__}
    if jwt is None:
        host, limit = _MEDIA, 900_000
        headers["Accept"] = "audio/mpeg, application/octet-stream"
    else:
        host, limit = _API, 500_000
        headers.update(Accept="application/json", Authorization="Bearer " + jwt)
    conn = HTTPSConnection(host, timeout=5)
    deadline = time.monotonic() + 9
    try:
        conn.request("GET", path, headers=headers)
        with conn.getresponse() as resp:
            if resp.status in (401, 402, 403, 429):
                raise Backoff
            if resp.status != 200 or resp.getheader("Content-Encoding", "identity") != "identity":
                raise Unavailable
            length = resp.getheader("Content-Length")
            if length is not None and (not length.isdecimal() or int(length) > limit):
                raise Unavailable
            raw = bytearray()
            while len(raw) <= limit and time.monotonic() < deadline:
                block = resp.read1(min(65536, limit + 1 - len(raw)))
                if not block:
                    if length is not None and len(raw) != int(length):
                        raise Unavailable
                    return bytes(raw)
                raw.extend(block)
            raise Unavailable
    finally:
        conn.close()


def _path(url):
    # Match a literal origin and an origin-form MP3 path, preserving any
    # signed query exactly. Avoid caching sensitive links in urlsplit.
    if (not isinstance(url, str) or len(url) > 4096 or not url.startswith(_ORIGIN + "/")
            or not url.isascii() or not url.isprintable() or any(c in url for c in " #\\")):
        return None
    target = url[len(_ORIGIN):]
    path = target.partition("?")[0]
    if (".." in path or "/./" in path or "//" in path
            or not re.fullmatch(r"/[a-zA-Z0-9_./~+:,=-]+\.mp3", path)):
        return None
    return target


def live(credentials: dict, group: str, since: int, now: int) -> list[Call]:
    return _calls(credentials, group, since, now, archive=False)


def archive(credentials: dict, group: str, since: int, now: int) -> list[Call]:
    """Catch up on one recent interval, under the same checks as a live poll."""
    return _calls(credentials, group, since, now, archive=True)


def _calls(credentials, group, since, now, *, archive):
    """Fetch once, discarding early, future, malformed or off-channel rows."""
    try:
        if (group not in CHANNELS or type(now) is not int or type(since) is not int
                or not 0 < since <= now):
            raise ValueError
        if archive:
            if not 0 < now - since <= 600:
                raise ValueError
            path = f"/calls/v1/group_archives/{group}/{since}/{now}"
        else:
            since = max(since, now - 900)
            path = "/calls/v1/live/?" + urlencode(dict(groups=group, pos=since))
        # For archive requests, 'now' is the end of a historical interval.
        signed_at = int(time.time()) if archive else now
        data = json.loads(_get(path, jwt=_token(credentials, signed_at)).decode("utf-8"))
        if data.get("errors") or data.get("error"):
            raise Backoff
        if not isinstance(data.get("calls"), list):
            raise ValueError
        calls = []
        for row in data["calls"]:
            if not isinstance(row, dict) or row.get("groupId") != group:
                continue
            ts, duration, freq = row.get("ts"), row.get("duration"), row.get("freq")
            # Skip calls longer than the transcription decoder accepts.
            if (type(ts) is int and since <= ts <= now
                    and type(duration) is int and 1 <= duration <= 20
                    and type(freq) in (float, int) and freq == CHANNELS[group][1] / 1000
                    and _path(row.get("url"))):
                calls.append(Call(group, ts, duration, row["url"]))
        return sorted(dict.fromkeys(calls), key=lambda call: call.ts)
    except Backoff:
        raise
    except Exception:
        raise Unavailable from None


def download(call: Call) -> bytes | None:
    """Fetch one direct MP3. The decoder must independently bound PCM."""
    try:
        path = _path(call.url)
        if not path or call.group not in CHANNELS:
            return None
        raw = _get(path)
        if len(raw) >= 300 and (raw.startswith(b"ID3") or raw[0] == 255 and raw[1] & 224 == 224):
            return raw
    except Exception:
        pass
    return None
