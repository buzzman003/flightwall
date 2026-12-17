"""Illustrate reported route revisions, separate from fixes and the flown track.

Airframes /v1/route-plans supports prefix searches. Recheck identifiers,
timestamps and versions locally before displaying anything. Keep only a
small, family-facing projection of complete route plans.
"""
from datetime import datetime, timedelta, timezone
import re

from .flight_alerts import stamp


_KINDS = ("filed", "active", "cleared")
_SOURCES = ("fms", "pdc", "cpdlc", "oceanic", "dispatch")
_WINDOW = timedelta(hours=2)
_MAX_POINTS = 96


def _geometry(row):
    """Read the ordered primary leg. Never join across a discontinuity."""
    items = row.get("elements")
    if (not isinstance(items, list) or not 0 < len(items) <= 256
            or type(row.get("element_count")) is not int or row["element_count"] != len(items)):
        return None
    order = {}
    for item in items:
        if not isinstance(item, dict):
            return None
        seq = item.get("seq")
        if type(seq) is not int or not 0 <= seq < 10000 or seq in order:
            return None
        order[seq] = item
    points, fixes = [], []
    for _, item in sorted(order.items()):
        role = item.get("role")
        if role in ("alternate", "missed"):
            continue
        kind = item.get("type")
        if (kind not in ("airport", "fix", "coordinate", "procedure", "runway")
                or role not in (None, "departure", "sid", "enroute", "star", "approach", "arrival")):
            return None
        ident = item.get("ident")
        if kind in ("fix", "procedure") and isinstance(ident, str) and re.fullmatch("[A-Z0-9]{2,7}", ident):
            fixes.append(ident)
        # Positions learned from other messages can refer to different fixes.
        if item.get("coord_source") not in ("airport", "message", "navdata"):
            continue
        lat, lon = item.get("lat"), item.get("lon")
        if lat is None and lon is None:
            continue
        if (type(lat) not in (int, float) or not -90 <= lat <= 90
                or type(lon) not in (int, float) or not -180 <= lon <= 180):
            return None
        pair = [round(lat, 4), round(lon, 4)]
        if not points or pair != points[-1]:
            points.append(pair)
    if len(points) > _MAX_POINTS:
        # Preserve both endpoints in the small schematic.
        points = [points[round(i*(len(points)-1)/(_MAX_POINTS-1))] for i in range(_MAX_POINTS)]
    points = points if len(points) > 1 else []
    return (fixes, points) if fixes or points else None


def _summary(current, prior):
    fixes, points = current
    if prior and current != prior:
        old_fixes = prior[0]
        added = [fix for fix in fixes if fix not in old_fixes]
        removed = [fix for fix in old_fixes if fix not in fixes]
        if added or removed:
            changes = []
            if added:
                changes.append("Added " + ", ".join(added[:3]))
            if removed:
                changes.append("Removed " + ", ".join(removed[:3]))
            return " · ".join(changes)
        return "Waypoint order changed" if fixes != old_fixes else "Planned path updated"
    if fixes:
        return "Via " + " · ".join(fixes[:5]) + (" …" if len(fixes) > 5 else "")
    return f"{len(points)} mapped route points"


def _select(rows, callsign, origin, destination, since, until):
    versions = {}
    flight_id = None
    aircraft = set()
    for row in rows:
        if (not isinstance(row, dict) or row.get("flight") != callsign
                or row.get("departure") != origin or row.get("destination") != destination
                or row.get("kind") not in _KINDS or row.get("source") not in _SOURCES):
            continue
        try:
            received = stamp(row.get("received_at"))
            first = stamp(row.get("first_seen_at"))
        except (ValueError, TypeError, OverflowError):
            continue
        if not (since <= received <= until and since <= first <= until):
            continue
        provider_id, version = row.get("flight_id"), row.get("version")
        if (type(provider_id) is not int or provider_id < 1
                or type(version) is not int or not 1 <= version <= 9999
                or flight_id is not None and provider_id != flight_id):
            return {}
        flight_id = provider_id
        address = row.get("icao")
        if address is not None:
            if not isinstance(address, str) or not re.fullmatch("[A-Fa-f0-9]{6}", address):
                return {}
            aircraft.add(address.upper())
            if len(aircraft) > 1:
                return {}
        full = row.get("complete") is True and type(row.get("v")) is int and row["v"] == 1
        shape = _geometry(row) if full else None
        value = (received, row["kind"], shape)
        if version in versions and versions[version] != value:
            return {}
        versions[version] = value
    if not versions:
        return {}
    version = max(versions)
    when, kind, shape = versions[version]
    if not shape or any(item[0] > when for item in versions.values()):
        return {}
    # Provider differences from unverified predecessors can describe requests.
    # Compare only consecutive full plans we matched to this exact leg.
    prior = versions[version-1][2] if version-1 in versions else None
    changed = bool(prior and prior != shape)
    return dict(version=version, kind=kind, at=when.isoformat(), summary=_summary(shape, prior),
                points=shape[1], previous=prior[1] if changed else [], changed=changed)


def route_plan(client, callsign, origin, destination, start, end, now):
    """One bounded query for a caller-verified operating leg. Empty on gaps."""
    if (not isinstance(callsign, str) or not re.fullmatch(r"DAL[1-9][0-9]{0,3}", callsign)
            or not all(isinstance(code, str) and re.fullmatch("[A-Z]{4}", code)
                       for code in (origin, destination)) or origin == destination
            or not all(isinstance(t, datetime) and t.utcoffset() is not None for t in (start, end, now))):
        return {}
    try:
        start, end, now = (t.astimezone(timezone.utc) for t in (start, end, now))
        since, until = start - _WINDOW, min(now, end + _WINDOW)
    except (ValueError, OverflowError):
        return {}
    if not timedelta(0) < end - start < timedelta(hours=20) or until <= since:
        return {}
    params = dict(flight=callsign, departure=origin, destination=destination, kind=",".join(_KINDS),
                  since=since.isoformat(), until=until.isoformat(), elements="true", limit=20)
    rows = client._rows("plans", params, now)
    return _select(rows, callsign, origin, destination, since, until)
