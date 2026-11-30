"""Expiring local confirmation for Chris's Home briefing on the TV."""

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
from pathlib import Path

from .config import private_json
from .presence import PresenceStore, _parse_stamp


HOST_CHECKIN_FILE = "host-checkin.json"
MAX_CHECKIN_AGE = timedelta(hours=8)
_FIELDS = {"confirmed_at", "expires_at", "signature"}


class HostCheckinError(ValueError):
    """A safe local check-in error with no credential or location details."""


def _scope(data_dir, config, now):
    if (not isinstance(config, dict) or config.get("demo") is not False or config.get("guest_mode") is not False
            or config.get("presence_enabled") is not True
            or not (config.get("home_briefing_enabled") is True or config.get("guest_ops_enabled") is True)):
        raise HostCheckinError("Enable presence and the Home briefing or guest operations on the live display first.")
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise HostCheckinError("Use a timezone-aware time for a Home check-in.")
    try:
        ttl = min(PresenceStore._ttl(config), MAX_CHECKIN_AGE)
        with (Path(data_dir) / "presence" / "chris.token").open("rb") as stream:
            raw = stream.read(2051)
        token = raw.strip()
        if len(raw) > 2050 or not 32 <= len(token) <= 2048 or not all(33 <= char <= 126 for char in token):
            raise ValueError("Invalid token")
    except (OSError, ValueError):
        raise HostCheckinError("A valid Chris phone pairing and presence timeout are required.") from None
    return now.astimezone(timezone.utc), ttl, token


def _last_seen(presence):
    chris = presence.get("chris") if isinstance(presence, dict) else None
    if not isinstance(chris, dict) or type(chris.get("stale")) is not bool:
        raise HostCheckinError("Chris's phone presence status could not be verified.")
    observed = chris.get("last_seen")
    if observed is None and chris.get("state") == "unknown" and chris["stale"]:
        return None
    try:
        return _parse_stamp(observed)
    except ValueError:
        raise HostCheckinError("Chris's phone presence time could not be verified.") from None


def _signature(token, confirmed, expires):
    message = ("flightwall-host-checkin-v1\0" + confirmed + "\0" + expires).encode("ascii")
    return hmac.new(token, message, hashlib.sha256).hexdigest()


def store_host_checkin(data_dir, config, presence, now):
    """Record an explicitly authorized Home check-in from the local console."""
    now, ttl, token = _scope(data_dir, config, now)
    last_seen = _last_seen(presence)
    if last_seen is not None and last_seen >= now:
        raise HostCheckinError("Chris's phone already has a report at or after this check-in time.")
    expires = now + ttl
    confirmed_text, expires_text = now.isoformat(), expires.isoformat()
    document = {"confirmed_at": confirmed_text, "expires_at": expires_text,
                "signature": _signature(token, confirmed_text, expires_text)}
    try:
        private_json(Path(data_dir) / HOST_CHECKIN_FILE, document)
    except (OSError, ValueError):
        raise HostCheckinError("The private Home check-in could not be saved.") from None
    return expires


def host_checkin_active(data_dir, config, presence, now):
    """Return the validated expiry for the TV, or None when the check-in is inactive."""
    try:
        now, ttl, token = _scope(data_dir, config, now)
        with (Path(data_dir) / HOST_CHECKIN_FILE).open("rb") as stream:
            raw = stream.read(513)
        if len(raw) > 512:
            return None
        document = json.loads(raw)
        if not isinstance(document, dict) or set(document) != _FIELDS:
            return None
        confirmed = _parse_stamp(document["confirmed_at"])
        expires = _parse_stamp(document["expires_at"])
        signature = _signature(token, document["confirmed_at"], document["expires_at"])
        if not isinstance(document["signature"], str) or not hmac.compare_digest(document["signature"], signature):
            return None
        if not confirmed < expires <= confirmed + MAX_CHECKIN_AGE:
            return None
        expires = min(expires, confirmed + ttl)
        if not confirmed <= now < expires:
            return None
        # Phone reports are monotonic. Once a later report arrives it replaces
        # this confirmation, even if the later report eventually expires.
        last_seen = _last_seen(presence)
        return expires if last_seen is None or last_seen < confirmed else None
    except (OSError, TypeError, ValueError, OverflowError, RecursionError):
        return None
