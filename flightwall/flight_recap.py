"""Read-only, aggregate projection of the TV's two recent operating legs.

The caller authenticates the paired owner. Never return a provider ID, fix,
radio message, replay key or audio link. No independent history is created.
"""
from datetime import datetime, timezone

from .airframes import AirframesClient
from .flight_history import FlightHistory, RETENTION
from .flight_radio import LIFE, RadioCache, callsign
from .past_flights import _allowed
from .radio_review import markers
from .taxi_tracker import MAX_GAP


def _gaps(frames):
    """Look for missing fixes and the same breaks that interrupt TV replay."""
    moving = [f for f in frames if f.phase not in ("gate_out", "gate_in")]
    if not moving or moving[0].phase != "taxi_out" or not any(f.phase == "airborne" for f in moving):
        return True
    for index, frame in enumerate(moving):
        if frame.broken or frame.observed is None:
            return True
        if frame.phase == "airborne":
            seconds = 30 if frame.adsb else 300
        else:
            seconds = MAX_GAP if frame.adsb else 120
        if index == 0 and frame.observed - frame.event > seconds*1000:
            return True
        # Use the actual arrival event, independent of the length of the
        # static gate animation or how long the TV remained on that view.
        until = moving[index+1].at if index+1 < len(moving) else frames[-1].event
        if max(frame.at, until) - frame.observed > seconds*1000:
            return True
    return False


def _summary(flight, cache, now):
    frames = flight._samples
    if frames[-1].phase not in ("rollout", "taxi_in", "gate_in"):
        return None

    # Only provider-reported milestones. Gate forecasts and the timestamp
    # of the first airborne fix cannot establish pushback or takeoff time.
    actual = {}
    for frame in frames:
        if frame.kind in ("actual_out", "actual_on", "actual_in"):
            actual[frame.kind] = datetime.fromtimestamp(frame.event/1000, timezone.utc)
    out, on, at_gate = (actual.get(k) for k in ("actual_out", "actual_on", "actual_in"))
    milestones = [t for t in (out, on, at_gate) if t is not None]
    if (not milestones or milestones != sorted(milestones)
            or milestones[-1] > flight.end or milestones[0] < now - RETENTION):
        return None

    # Each key represents one provider leg, including when the return
    # flight has the same callsign. Do not count duplicates or expired
    # indexes as evidence of radio reception.
    matches = None
    if cache is not None and callsign(flight.number) and flight.start > now - LIFE:
        matches = len({row["id"] for row in cache.rows(flight.key, now)
                       if row.get("source") == "Airframes.io"
                       and flight.start <= datetime.fromisoformat(row["at"]) <= flight.end})
    return dict(number=flight.number, origin=flight.origin, destination=flight.destination,
                out_at=out.isoformat() if out else None,
                landed_at=on.isoformat() if on else None,
                in_at=at_gate.isoformat() if at_gate else None,
                block_minutes=int((at_gate-out).total_seconds()//60) if at_gate and out else None,
                radio_matches=matches,
                tracking_gaps=not (out and on and at_gate) or _gaps(frames))


def recaps(data_dir, config, now):
    """Newest first. Landing without an actual gate report stays unconfirmed."""
    if (not data_dir or not isinstance(config, dict) or not _allowed(config)
            or config.get("flightaware_enabled") is not True
            or not isinstance(now, datetime) or now.utcoffset() is None):
        return []
    try:
        now = now.astimezone(timezone.utc)
        flights = FlightHistory(data_dir).flights(now)
        if not flights:
            return []
        cache = RadioCache(data_dir) if AirframesClient(data_dir).enabled else None
        result = []
        for flight in flights:
            item = _summary(flight, cache, now)
            if item:
                # Only the count goes to the paired owner. A saved match
                # does not imply the archive still serves that recording.
                count = len(markers(data_dir, flight, now))
                if count:
                    item["broadcastify_bookmarks"] = count
                result.append(item)
        return result[:2]
    except (OSError, ValueError, OverflowError, KeyError, TypeError, RecursionError):
        return []
