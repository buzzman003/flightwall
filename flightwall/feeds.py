"""Optional network feeds. Calendar-only operation never calls these services."""
from __future__ import annotations

import copy
import gzip
import io
import json
import math
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .card_preferences import card_enabled
from .airframes import AirframesClient
from .datalink import Datalink
from .config import (DEFAULTS, FLIGHTAWARE_MAX_MONTHLY_LIMIT_USD, FLIGHTAWARE_MAX_NEARBY_MONTHLY_LIMIT_USD,
                     LEGACY_NEARBY_MAX_USD, private_json)
from .flight_watches import FlightWatchStore, day_bounds, matches_designator, tracking_available
from .flight_alerts import (SOURCE as FLIGHT_SOURCE, AIRFRAMES_SOURCE, NEARBY_ROUTE_MAX_AGE, choose_tracking_flight, confirmed_gate_arrival,
                            flight_identity, fresh_status,
                            fresh_nearby_route, nearby_route_result, nearby_lookup_identity,
                            match_operating_flight, normalize_operating_status, operating_ident,
                            stamp as status_stamp, valid_us_registration, within_tracking_window)
from .household_policy import both_adults_away, either_adult_home
from .personal import PersonalError, PersonalStore
from .personal_tracking import PersonalFlightTracker
from .gate_checkpoint import GateCheckpoints
from .presence import PresenceStore
from .taxi_tracker import TaxiTracker


# The two single-page rates have been continuously verified since October.
# https://www.flightaware.com/commercial/aeroapi/ — reviewed 2026-12-18 UTC.
SAME_RATES_SINCE = datetime(2026, 10, 31, tzinfo=timezone.utc).date()
PRICING_CHECKED = datetime(2026, 12, 18, tzinfo=timezone.utc).date()
PRICING_MAX_AGE_DAYS = 90
# Schema 2 stores nominal amounts in milli-USD. Earlier verified schedules
# with those units can carry their recorded spend forward without repricing it.
LEGACY_PRICING_DATES = {"2026-10-31"}
ARRIVAL_POSITION_SECONDS = 15
ARRIVAL_STATUS_SECONDS = 30
# Keep a minute of margin under the five-minute status freshness cutoff.
EARLY_STATUS_SECONDS = 240


class PaidLimitError(ValueError):
    """Only fixed reason codes, without key, URL or provider error contents."""
    def __init__(self, reason):
        self.reason = reason
        super().__init__({"pricing_expired": "FlightAware pricing needs review before paid requests can resume",
                          "monthly_limit": "FlightAware monthly app cost limit reached",
                          "daily_limit": "FlightAware daily request limit reached",
                          "nearby_limit": "Nearby metadata allowance reserved for operating flights",
                          "household_away": "FlightAware requests are paused while both adults are away",
                          "quiet_hours": "FlightAware requests are paused from 9 PM to 9 AM in the board timezone",
                          "usage_unknown": "Cannot verify the local FlightAware usage limit"}[reason])


class PaidRequestsPaused(PaidLimitError):
    """A temporary policy pause, distinct from usage limits or provider errors."""


def _paid_path(path, *, allow_registration=False):
    """Only the two priced single-result-set routes may reach the network."""
    if not isinstance(path, str) or len(path) > 4096:
        raise ValueError("Unsupported paid endpoint")
    split = urllib.parse.urlsplit(path)
    match = re.fullmatch(r"/flights/([^/]+)(/position)?", split.path)
    if split.scheme or split.netloc or split.fragment or not match:
        raise ValueError("Unsupported paid endpoint")
    ident = urllib.parse.unquote(match[1])
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}", ident):
        raise ValueError("Unsupported paid flight identity")
    if match[2]:
        if split.query:
            raise ValueError("Unsupported position query")
        return split.path, 10  # $0.010, integer milli-USD.
    parameters = urllib.parse.parse_qs(split.query, keep_blank_values=True, strict_parsing=True)
    if set(parameters) - {"start", "end", "ident_type", "max_pages"} or any(len(value) != 1 for value in parameters.values()):
        raise ValueError("Unsupported paid flight query")
    if parameters.get("max_pages", ["1"]) != ["1"]:
        raise ValueError("Paid queries must request exactly one result set")
    ident_type = parameters.get("ident_type", ["designator"])[0]
    if ident_type not in ({"designator", "registration"} if allow_registration else {"designator"}):
        raise ValueError("Unsupported paid identity type")
    # Static routes such as /flights/search have a different, higher fee.
    # Permit only exact designators and nearby U.S. registrations.
    if ident_type == "registration":
        if not valid_us_registration(ident):
            raise ValueError("Unsupported paid aircraft registration")
    elif not re.fullmatch(r"(?:[A-Z][A-Z0-9]|[0-9][A-Z]|[A-Z]{3})[0-9]{1,5}[A-Z]?", ident):
        raise ValueError("Unsupported paid flight designator")
    for key in ("start", "end"):
        if key in parameters:
            status_stamp(parameters[key][0])
    parameters["max_pages"] = ["1"]
    return split.path + "?" + urllib.parse.urlencode(parameters, doseq=True), 5  # $0.005.


def utcnow():
    return datetime.now(timezone.utc)


def parse_time(value):
    if not isinstance(value, str):
        raise ValueError("Missing timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Timestamp needs a timezone")
    return parsed


def request_json(url, headers=None):
    if urllib.parse.urlsplit(url).scheme != "https":
        raise ValueError("Feeds require HTTPS")
    request = urllib.request.Request(url, headers={"User-Agent": "FlightWall/0.1.0", **(headers or {})})
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    adsb = urllib.parse.urlsplit(url).netloc == "api.adsb.lol"
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=5 if adsb else 15) as response:
        if response.geturl().split(":", 1)[0] != "https":
            raise ValueError("Feed redirected outside HTTPS")
        raw = response.read(4_000_001)
        if adsb and len(raw) <= 4_000_000 and raw.startswith(b"\x1f\x8b"):
            # readsb traces may be gzip even without Content-Encoding.
            try:
                with gzip.GzipFile(fileobj=io.BytesIO(raw)) as compressed:
                    raw = compressed.read(4_000_001)
            except (EOFError, OSError, zlib.error):
                raise ValueError("Invalid compressed ADS-B response") from None
        if len(raw) > 4_000_000:
            raise ValueError("Feed response is too large")
        return json.loads(raw)


def _is_number(value):
    """JSON booleans and non-finite values are not measurements."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def coordinates(latitude, longitude):
    return _is_number(latitude) and _is_number(longitude) and -90 <= latitude <= 90 and -180 <= longitude <= 180


NEARBY_MAX_AGE_SECONDS = 120
NEARBY_MAX_ROWS = 40
NEARBY_OUTER_RADIUS_MILES = 30
NEARBY_OUTER_MAX_ROWS = 10
# https://www.adsb.lol/docs/open-data/api — 500 requests/day without
# a key, 1,000 with an ad hoc key. The rolling ledger below is stricter
# than either provider bucket and includes taxi and datalink requests.
NEARBY_POLL_SECONDS = 210
NEARBY_KEYED_POLL_SECONDS = 90
NEARBY_FAST_POLL_SECONDS = 5
NEARBY_FAST_REQUEST_LIMIT = 60
NEARBY_REQUEST_LIMIT = 480
ADSB_KEY_LIMIT = 960
ADSB_TAXI_RESERVE = 200
NEARBY_BACKOFF_MAX_SECONDS = 1800
NEARBY_ROUTE_FAILURE_COOLDOWN_SECONDS = 900
NEARBY_ROUTE_DIAGNOSTIC_CODES = ("attempts", "matched", "empty_response", "no_verified_match", "ambiguous",
    "incomplete_response", "invalid_response", "unsupported_identity", "invalid_position", "stale_position",
    "http_400", "http_auth", "http_rate_limit", "http_upstream", "http_other", "transport_error",
    "budget_stop", "configuration_error")
METRES_PER_MILE = 1609.344
METRES_PER_NAUTICAL_MILE = 1852


def nearby_distance_miles(latitude, longitude, other_latitude, other_longitude):
    """Horizontal great-circle distance; altitude is not a home-relative height."""
    lat1, lat2 = math.radians(latitude), math.radians(other_latitude)
    dlat = lat2 - lat1
    dlon = math.radians(other_longitude - longitude)
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 6_371_008.8 * 2 * math.asin(math.sqrt(min(1.0, max(0.0, a)))) / METRES_PER_MILE


def _nearby_offset_miles(latitude, longitude, other_latitude, other_longitude, distance):
    """North-up azimuthal offsets without copying the private center into a row."""
    lat1, lat2 = math.radians(latitude), math.radians(other_latitude)
    dlon = math.radians(other_longitude - longitude)
    bearing = math.atan2(math.sin(dlon) * math.cos(lat2),
                         math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dlon))
    return distance * math.sin(bearing), distance * math.cos(bearing)


def _nearby_text(value, pattern):
    if not isinstance(value, str):
        return None
    value = value.strip().upper()
    return value if re.fullmatch(pattern, value) else None


def _nearby_number(value, low, high):
    return value if _is_number(value) and low <= value <= high else None


def _nearby_fresh(row, now):
    try:
        return 0 <= (now - parse_time(row["observed_at"])).total_seconds() <= NEARBY_MAX_AGE_SECONDS
    except (KeyError, TypeError, ValueError):
        return False


def _nearby_radius(config):
    radius_miles = config.get("nearby_radius_miles")
    request_radius_nm = None
    if radius_miles is None:
        request_radius_nm = config.get("nearby_radius_nm")
        radius_miles = (request_radius_nm * METRES_PER_NAUTICAL_MILE / METRES_PER_MILE
                        if _is_number(request_radius_nm) else None)
    if not _is_number(radius_miles) or not 0 < radius_miles <= 250 * METRES_PER_NAUTICAL_MILE / METRES_PER_MILE:
        raise ValueError("Nearby traffic radius is invalid.")
    if request_radius_nm is None:
        request_radius_nm = min(250, math.ceil(radius_miles * METRES_PER_MILE / METRES_PER_NAUTICAL_MILE))
    return radius_miles, request_radius_nm


def _nearby_snapshot_time(data, now):
    """Use the provider's clock even for an empty or repeated snapshot."""
    if not isinstance(data, dict) or not isinstance(data.get("ac"), list) or len(data["ac"]) > 5000:
        raise ValueError("Invalid nearby traffic response")
    # v2 `now` is epoch milliseconds. seen_pos refers to that snapshot, not our
    # receipt time; re-dating a cached response would make old aircraft look live.
    stamp = data.get("now")
    if not _is_number(stamp):
        raise ValueError("Missing nearby traffic timestamp")
    try:
        observed_snapshot = datetime.fromtimestamp(stamp / 1000, timezone.utc)
    except (OverflowError, OSError, ValueError):
        raise ValueError("Invalid nearby traffic timestamp") from None
    snapshot_age = (now - observed_snapshot).total_seconds()
    if not 0 <= snapshot_age <= NEARBY_MAX_AGE_SECONDS:
        raise ValueError("Nearby traffic snapshot is stale")
    return observed_snapshot


def _nearby_aircraft(data, latitude, longitude, radius_miles, now):
    """Normalize one bounded v2 snapshot, without guessing flight-route metadata."""
    observed_snapshot = _nearby_snapshot_time(data, now)
    snapshot_age = (now - observed_snapshot).total_seconds()
    aircraft = {}
    for item in data["ac"]:
        if not isinstance(item, dict):
            continue
        la, lo = item.get("lat"), item.get("lon")
        ident = _nearby_text(item.get("hex"), r"~?[0-9A-F]{6}")
        if not ident or not coordinates(la, lo) or item.get("alt_baro") == "ground":
            continue
        # `seen` only dates the latest message, which need not contain a position.
        age = item.get("seen_pos")
        if not _is_number(age) or not 0 <= age <= NEARBY_MAX_AGE_SECONDS - snapshot_age:
            continue
        distance = nearby_distance_miles(latitude, longitude, la, lo)
        if distance > radius_miles + 1e-7:
            continue
        east, north = _nearby_offset_miles(latitude, longitude, la, lo, distance)
        callsign = _nearby_text(item.get("flight"), r"[A-Z0-9][A-Z0-9 -]{0,11}")
        registration = _nearby_text(item.get("r"), r"[A-Z0-9][A-Z0-9-]{0,15}")
        observed = observed_snapshot - timedelta(seconds=age)
        row = {"latitude": la, "longitude": lo, "lat": la, "lon": lo,
               "hex": ident.lower(), "callsign": callsign, "registration": registration,
               "aircraft_type": _nearby_text(item.get("t"), r"[A-Z0-9]{1,8}"),
               "flight": callsign or registration or ident,
               "altitude": _nearby_number(item.get("alt_baro"), -2000, 100000),
               "groundspeed": _nearby_number(item.get("gs"), 0, 2000),
               "track": _nearby_number(item.get("track"), 0, 360),
               "source": "ADSB.lol", "observed_at": observed.isoformat(),
               "distance_miles": distance, "east_miles": east, "north_miles": north}
        previous = aircraft.get(ident)
        if previous is None or (observed, -distance) > (previous[0], -previous[1]["distance_miles"]):
            aircraft[ident] = (observed, row)
    # Limit only after exact-radius filtering, deduplication and nearest sorting.
    return sorted((entry[1] for entry in aircraft.values()),
                  key=lambda row: (row["distance_miles"], row["hex"]))[:NEARBY_MAX_ROWS]


def _airframes_route(aircraft, reports, now):
    """Bind one observed airborne datalink fix to one fresh ADS-B identity."""
    lookup = nearby_lookup_identity(aircraft)
    address = aircraft.get("hex")
    if not lookup or not isinstance(address, str) or not re.fullmatch("[0-9a-fA-F]{6}", address):
        return None
    matches = [report for report in reports if isinstance(report.get("hex"), str)
               and report["hex"].lower() == address.lower()]
    if len(matches) != 1:
        return None
    report = matches[0]
    pos = report.get("position")
    if (report.get("status") != "active" or report.get("phase") != "airborne"
            or not isinstance(pos, dict) or pos.get("type") != "observed"
            or not coordinates(pos.get("lat"), pos.get("lon"))
            or not coordinates(aircraft.get("latitude"), aircraft.get("longitude"))):
        return None
    kind, ident = lookup
    tail = aircraft.get("registration") or None
    if tail and report.get("tail") and report["tail"] != tail:
        return None
    if kind == "designator":
        if report.get("flightIcao") != ident:
            return None
    elif report.get("tail") != ident or report.get("flightIcao") not in (None, "", ident):
        return None
    # Receiver positions are sampled at different instants. Permit 3 miles
    # for rounding, plus at most 720 statute miles/hour between fixes.
    value = pos.get("timestamp")
    if not _is_number(value):
        return None
    try:
        fix = datetime.fromtimestamp(value / 1000 if value >= 10**12 else value, timezone.utc)
        delta = abs((fix - status_stamp(aircraft.get("observed_at"))).total_seconds())
    except (OSError, ValueError, TypeError, OverflowError):
        return None
    if nearby_distance_miles(aircraft["latitude"], aircraft["longitude"], pos["lat"], pos["lon"]) > 3 + delta / 5:
        return None
    route = dict(source=AIRFRAMES_SOURCE, origin=report.get("departure"), destination=report.get("arrival"),
                 aircraft_hex=address, callsign=ident if kind == "designator" else None, registration=tail,
                 fetched_at=now.isoformat(), airframes_at=fix.isoformat())
    return fresh_nearby_route(dict(aircraft, route=route), now)


def _nearby_retry_seconds(error, now):
    """Honor delta-seconds or HTTP-date Retry-After without logging a URL."""
    if not isinstance(error, urllib.error.HTTPError):
        return 0
    value = error.headers.get("Retry-After") if error.headers else None
    if not isinstance(value, str) or len(value) > 128:
        return 0
    try:
        if re.fullmatch(r"[0-9]{1,10}", value.strip()):
            return min(int(value), 7 * 86400)
        stamp = parsedate_to_datetime(value)
        if stamp.tzinfo is not None:
            return min(max(0, (stamp - now).total_seconds()), 7 * 86400)
    except (ValueError, OverflowError, TypeError):
        pass
    return 0


def _nearby_route_failure_reason(error):
    if not isinstance(error, urllib.error.HTTPError):
        return "transport_error"
    if 500 <= error.code < 600:
        return "http_upstream"
    return {400: "http_400", 401: "http_auth", 403: "http_auth", 429: "http_rate_limit"}.get(
        error.code, "http_other")


def _taxi_allowed(config, flight):
    return (isinstance(flight, dict) and not flight.get("deadhead")
            and config.get("taxi_tracking_enabled") is True
            and config.get("demo") is False and config.get("guest_mode") is False
            and config.get("flightaware_enabled") is True and config.get("nearby_enabled") is True
            and all(card_enabled(view, config) for view in ("details", "buzz_board", "flight_scene")))


def _adsb_key(value):
    if (not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9._~-]{16,256}", value)
            or value.startswith(("sk-proj-", "sk-svcacct-"))):
        raise ValueError("Invalid ADSB.lol key. Use the ad hoc key from ADSB.lol.")
    return value


def _adsb_json(path, key):
    url = "https://api.adsb.lol" + path
    return request_json(url, {"x-api-key": key}) if key else request_json(url)


class FlightFeeds:
    def __init__(self, data_dir, *, nearby_view_active=None):
        self.data_dir = Path(data_dir)
        self._nearby_view_active = nearby_view_active
        self.live = None
        self.nearby = []
        self.error = None
        self.watch_results = {}
        self._watch_cache = {}
        self._watch_cursor = 0
        self.personal_tracking = PersonalFlightTracker(
            lambda path, config: self._flightaware(path, config, purpose="household"), self.data_dir)
        self._last_nearby = -math.inf
        self._nearby_sleep_report = None
        self._nearby_query = None
        self._nearby_completed = (None, [])
        self._nearby_outer_completed = (None, [])
        self._nearby_receipt = (None, None, False)
        self._nearby_retry_at = -math.inf
        self._nearby_wait = (False, -math.inf)
        self._nearby_failures = 0
        self._nearby_usage_path = self.data_dir / "adsblol-usage.json"
        self._nearby_fast_usage_path = self.data_dir / "adsblol-fast-usage.json"
        self._nearby_usage_storage = PersonalStore(self.data_dir, lambda: {})
        self._nearby_usage_storage.lock_path = self.data_dir / "adsblol-usage.lock"
        self._last_live = -math.inf
        self._live_id = None
        self._selected = None
        self._lookup_at = -math.inf
        self._budget_path = self.data_dir / "flightaware-usage.json"
        self._budget_storage = PersonalStore(self.data_dir, lambda: {})
        self._budget_storage.lock_path = self.data_dir / "flightaware-usage.lock"
        self.operating_status = {"status": "idle", "source": FLIGHT_SOURCE}
        self._operating_completed = (None, self.operating_status)
        self._operating_next = "status"
        self._operating_terminal = None
        self._fresh_operating = None
        self._taxi_match = None
        self._taxi = TaxiTracker(self.data_dir)
        self._link_reserved_at = None
        self.datalink = Datalink(self.data_dir)
        self._gate_checkpoints = GateCheckpoints(self.data_dir, "operating")
        self._nearby_route_cache = {}
        self._airframes_nearby = AirframesClient(self.data_dir)
        self._airframes_routes = (None, {})
        self._last_airframes_nearby = -math.inf
        self._last_nearby_route = -math.inf
        self._nearby_route_retry_at = -math.inf
        self._nearby_route_diagnostic_counts = {key: 0 for key in NEARBY_ROUTE_DIAGNOSTIC_CODES}
        self._nearby_diagnostics_lock = threading.Lock()
        self._nearby_request_started = False
        self._nearby_lock = threading.Lock()

    def _paid_pause_reason(self, config, now=None, *, purpose="operating", flight=None):
        now = now or utcnow()
        if config.get("flightaware_quiet_hours_enabled") is True:
            hour = now.astimezone(ZoneInfo(config.get("timezone", "UTC"))).hour
            if hour >= 21 or hour < 9:
                if (purpose == "household" and config.get("flightaware_household_gate_tracking_enabled") is True
                        and config.get("demo") is False):
                    presence = (PresenceStore(self.data_dir, lambda: config).snapshot(now)
                                if config.get("presence_enabled") is True else {})
                    if either_adult_home(presence):
                        return None
                    # Only this fresh operating leg can use its own quiet-hours
                    # grant. Never extend it to passenger, nearby or watch calls.
                    if (self._fresh_operating is not None and self._fresh_operating == flight_identity(flight, config)
                            and not both_adults_away(presence)):
                        from .rotation_grants import early_tracking
                        if early_tracking(self.data_dir, config, flight, now):
                            return None
                return "quiet_hours"
        if (config.get("presence_enabled") is True
                and both_adults_away(PresenceStore(self.data_dir, lambda: config).snapshot(now))):
            return "household_away"
        return None

    def paid_paused(self, config, now=None):
        return self._paid_pause_reason(config, now) is not None

    def _allow_paid_request(self, config, path, *, purpose="operating", flight=None):
        from decimal import Decimal, InvalidOperation
        _, fee = _paid_path(path, allow_registration=purpose == "nearby")
        if purpose not in {"operating", "household", "nearby"} or purpose == "nearby" and fee != 5:
            raise ValueError("Unsupported paid request purpose")
        try:
            configured_limit = config.get("flightaware_monthly_limit_usd", DEFAULTS["flightaware_monthly_limit_usd"])
            limit = Decimal(str(configured_limit))
            if (not limit.is_finite() or not 0 <= limit <= FLIGHTAWARE_MAX_MONTHLY_LIMIT_USD
                    or isinstance(configured_limit, bool)):
                raise ValueError("Invalid monthly app budget")
            limit_milliusd = int(limit * 1000)
            configured_nearby_limit = config.get("nearby_enrichment_monthly_limit_usd",
                                                 DEFAULTS["nearby_enrichment_monthly_limit_usd"])
            nearby_limit = Decimal(str(configured_nearby_limit))
            if (not nearby_limit.is_finite() or not 0 <= nearby_limit <= FLIGHTAWARE_MAX_NEARBY_MONTHLY_LIMIT_USD
                    or isinstance(configured_nearby_limit, bool)):
                raise ValueError("Invalid nearby metadata budget")
            # Existing settings retain their 20% share. Only an explicit
            # extended allowance can use up to half the overall budget.
            share = 2 if nearby_limit > LEGACY_NEARBY_MAX_USD else 5
            nearby_cap = min(int(nearby_limit * 1000), limit_milliusd // share)
            daily = config["flightaware_daily_limit"]
            if type(daily) is not int or daily < 0:
                raise ValueError("Invalid daily app budget")
            with self._budget_storage._locked():
                now = utcnow()
                if reason := self._paid_pause_reason(config, now, purpose=purpose, flight=flight):
                    raise PaidRequestsPaused(reason)
                today = now.astimezone(timezone.utc).date()
                # Never stamp an older ledger with a future review. Each
                # reviewed period retains its own hard 90-day cutoff.
                review = PRICING_CHECKED if today >= PRICING_CHECKED else SAME_RATES_SINCE
                if not review <= today <= review + timedelta(days=PRICING_MAX_AGE_DAYS):
                    raise PaidLimitError("pricing_expired")
                day, month = today.isoformat(), today.strftime("%Y-%m")
                try:
                    with self._budget_path.open(encoding="utf-8") as stream:
                        raw = stream.read(8193)
                    if len(raw) > 8192:
                        raise ValueError("Invalid usage file")
                    usage = json.loads(raw)
                except FileNotFoundError:
                    usage = None
                if usage is None:
                    usage = {"schema_version": 2, "day": day, "count": 0, "month": month,
                             "reserved_milliusd": 0, "pricing_checked": review.isoformat()}
                elif isinstance(usage, dict) and set(usage) == {"day", "count"}:
                    # The old daily counter cannot establish earlier spending
                    # in its month. Reserve the maximum so raising the setting
                    # later does not re-enable requests until the UTC rollover.
                    legacy_day, count = usage["day"], usage["count"]
                    if (not isinstance(legacy_day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", legacy_day)
                            or datetime.fromisoformat(legacy_day).date() > today or type(count) is not int or count < 0):
                        raise ValueError("Invalid old usage counter")
                    usage = {"schema_version": 2, "day": legacy_day, "count": count, "month": legacy_day[:7],
                             "reserved_milliusd": max(FLIGHTAWARE_MAX_MONTHLY_LIMIT_USD * 1000, count * 10),
                             "pricing_checked": review.isoformat()}
                base_fields = {"schema_version", "day", "count", "month", "reserved_milliusd", "pricing_checked"}
                nearby_fields = {"nearby_reserved_milliusd", "nearby_day_count"}
                if (not isinstance(usage, dict) or set(usage) not in (base_fields, base_fields | nearby_fields)
                        or type(usage["schema_version"]) is not int or usage["schema_version"] != 2
                        or type(usage["count"]) is not int or usage["count"] < 0
                        or type(usage["reserved_milliusd"]) is not int or usage["reserved_milliusd"] < usage["count"] * 5
                        or usage["reserved_milliusd"] % 5
                        or not isinstance(usage["day"], str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", usage["day"])
                        or datetime.fromisoformat(usage["day"]).date() > today or usage["month"] != usage["day"][:7]
                        or usage["pricing_checked"] not in (LEGACY_PRICING_DATES | {PRICING_CHECKED.isoformat()})
                        or usage["pricing_checked"] > PRICING_CHECKED.isoformat()):
                    raise ValueError("Invalid usage counter")
                usage["pricing_checked"] = max(usage["pricing_checked"], review.isoformat())
                # Earlier schema2 tracked only operating/public-watch requests.
                # Its validated nominal total is preserved; nearby starts at0.
                if not nearby_fields.intersection(usage):
                    usage.update(nearby_reserved_milliusd=0, nearby_day_count=0)
                if (type(usage["nearby_day_count"]) is not int or not 0 <= usage["nearby_day_count"] <= usage["count"]
                        or type(usage["nearby_reserved_milliusd"]) is not int
                        or usage["nearby_reserved_milliusd"] % 5
                        or not usage["nearby_day_count"] * 5 <= usage["nearby_reserved_milliusd"] <= usage["reserved_milliusd"]):
                    raise ValueError("Invalid nearby usage counter")
                if usage["month"] != month:
                    usage.update(month=month, reserved_milliusd=0, nearby_reserved_milliusd=0)
                if usage["day"] != day:
                    usage.update(day=day, count=0, nearby_day_count=0)
                # Persist migration/rollover even if a limit then blocks this
                # request. A lower configured cap cannot erase reservations.
                if usage["count"] >= daily:
                    private_json(self._budget_path, usage)
                    raise PaidLimitError("daily_limit")
                if usage["reserved_milliusd"] + fee > limit_milliusd:
                    private_json(self._budget_path, usage)
                    raise PaidLimitError("monthly_limit")
                if purpose == "nearby" and (
                        usage["nearby_reserved_milliusd"] + fee > nearby_cap
                        or usage["nearby_day_count"] >= min(20, daily // 5)
                        or usage["reserved_milliusd"] + fee > limit_milliusd * 4 // 5):
                    private_json(self._budget_path, usage)
                    raise PaidLimitError("nearby_limit")
                usage["count"] += 1
                usage["reserved_milliusd"] += fee
                if purpose == "nearby":
                    usage["nearby_day_count"] += 1
                    usage["nearby_reserved_milliusd"] += fee
                private_json(self._budget_path, usage)
                if usage["count"] == daily:
                    # Rejections also rewrite the ledger. Preserve the actual last
                    # reservation separately without storing an aircraft or route.
                    try:
                        private_json(self._budget_path.with_name("flightaware-last-limit.json"),
                                     dict(at=now.isoformat(), limit=daily, nearby=usage["nearby_day_count"]))
                    except OSError:
                        pass
        except PaidLimitError:
            raise
        except (OSError, ValueError, TypeError, KeyError, PersonalError, InvalidOperation):
            raise PaidLimitError("usage_unknown") from None

    def _flightaware(self, path, config, *, purpose="operating", flight=None):
        path, _ = _paid_path(path, allow_registration=purpose == "nearby")
        # Recheck for each request, including each call in a batch and the CLI.
        if reason := self._paid_pause_reason(config, purpose=purpose, flight=flight):
            raise PaidRequestsPaused(reason)
        key_path = self.data_dir / "flightaware.key"
        try:
            with key_path.open(encoding="utf-8") as stream:
                raw_key = stream.read(4097)
            api_key = raw_key.strip()
        except OSError:
            raise ValueError("FlightAware is enabled; add its API key using store-secret") from None
        if not api_key or len(raw_key) > 4096:
            raise ValueError("FlightAware key is empty")
        self._allow_paid_request(config, path, purpose=purpose, flight=flight)
        if purpose == "nearby":
            # Count only after the existing allowance has permitted a request.
            # Never include the request URL, aircraft identity or response body.
            self._nearby_request_started = True
            self._record_nearby_route_diagnostic("attempts")
        return request_json("https://aeroapi.flightaware.com/aeroapi" + path, {"x-apikey": api_key})

    def _set_operating_status(self, config, flight, result):
        self.operating_status = result
        self._operating_completed = (flight_identity(flight, config), result)

    def _match_taxi(self, config, flight, status, matched):
        """Retain only the current matched aircraft in RAM, never in the status/checkpoint."""
        self._taxi_match = None
        if not _taxi_allowed(config, flight):
            return
        fields = {}
        for name in ("registration", "atc_ident", "ident_icao", "ident"):
            text = matched.get(name)
            if not isinstance(text, str) or len(text) > 16:
                continue
            text = text.upper().strip()
            if name == "registration":
                if re.fullmatch(r"[A-Z0-9-]{2,12}", text):
                    fields[name] = text
            elif re.fullmatch(r"[A-Z]{3}[A-Z0-9]{1,5}", text) and any(c.isdigit() for c in text):
                fields.setdefault("ident_icao" if name == "ident" else name, text)
        if "registration" in fields and len(fields) >= 2:
            self._taxi_match = (flight_identity(flight, config), status["provider_flight_id"],
                                status["fetched_at"], fields)

    def _taxi_status(self, config, flight, status):
        match = self._taxi_match
        if (match and _taxi_allowed(config, flight) and status.get("status") == "fresh"
                and status.get("phase") not in {"blocked", "tracking_ended"}
                and status.get("cancelled") is not True and status.get("diverted") is not True
                and match[:3] == (flight_identity(flight, config), status.get("provider_flight_id"),
                                  status.get("fetched_at"))):
            return {**status, **match[3]}

    def taxi_for_display(self, config, flight, status, now):
        private = self._taxi_status(config, flight, status)
        if private:
            return self._taxi.snapshot(flight, private, now)

    def _datalink_status(self, config, flight, status, now):
        private = self._taxi_status(config, flight, status)
        if private and not self._paid_pause_reason(config, now, purpose="household", flight=flight):
            return private

    def datalink_for_display(self, config, flight, status, now):
        private = self._datalink_status(config, flight, status, now)
        if private:
            return self.datalink.snapshot(config, flight, private, now)

    def datalink_for_replay(self, config, flight, status, now):
        private = self._datalink_status(config, flight, status, now)
        if private:
            return self.datalink.replay_seconds(config, flight, private, now)
        return set()

    def _poll_taxi(self, config, flight, now, allowed):
        private = None
        if not allowed or not _taxi_allowed(config, flight):
            self._taxi_match = None
            self._taxi.reset()
        else:
            status = self.operating_status_for_config(config, flight, now)
            private = self._taxi_status(config, flight, status)
            if private:
                self._taxi.poll(flight, private, self.live, now, self._taxi_request)
            elif (status.get("status") not in {"fresh", "stale"} or status.get("cancelled")
                  or status.get("diverted") or status.get("phase") in {"blocked", "tracking_ended"}):
                self._taxi_match = None
                self._taxi.reset()
        # Surface positions always get first use of the shared allowance.
        self.datalink.poll(config, flight, private, utcnow(), self._read_adsb_key,
                           self._reserve_nearby_request, self._save_nearby_retry)

    def select_operating_flight(self, snapshot, config, now):
        status = self.operating_status
        if (config.get("flightaware_household_gate_tracking_enabled") is True
                and config.get("flightaware_enabled") is True and config.get("demo") is False
                and not status.get("provider_flight_id") and isinstance(snapshot, dict) and not snapshot.get("demo")):
            restored = [row for f in snapshot.get("flights", []) if isinstance(f, dict) and not f.get("deadhead")
                        if (row := self._gate_checkpoints.get(f, config.get("airline"), now))
                        and within_tracking_window(f, now, row)]
            if restored:
                status = max(restored, key=lambda row: row["fetched_at"])
        selected = choose_tracking_flight(snapshot, config, now, status)
        # A completed flight normally yields immediately to the next leg.
        # Keep its terminal result (zero polling) for the short arrival view,
        # unless the next departure already needs its own preflight view.
        if (selected and status.get("phase") == "at_gate" and selected.get("id") != status.get("flight_id")
                and config.get("guest_mode") is False and config.get("flightaware_enabled") is True
                and all(card_enabled(view, config) for view in ("details", "buzz_board", "flight_scene"))):
            from .arrival import GATE_IN_DISPLAY_SECONDS, GATE_SECONDS
            if (status_stamp(selected["start"]) - now).total_seconds() > GATE_SECONDS:
                for row in snapshot["flights"]:
                    if not isinstance(row, dict) or row.get("id") != status.get("flight_id"):
                        continue
                    # A roster edit can reuse an ID. Never start another
                    # lookup to display a terminal result for a changed leg.
                    if status is self.operating_status and self._operating_terminal != flight_identity(row, config):
                        continue
                    gate = confirmed_gate_arrival(status, row, now)
                    if gate and (now - gate[0]).total_seconds() < GATE_IN_DISPLAY_SECONDS:
                        return copy.deepcopy(row)
        return selected

    def operating_status_for_config(self, config, flight, now=None):
        """No network; ignore results for another calendar leg/configuration."""
        now = now or utcnow()
        base = {"source": FLIGHT_SOURCE}
        if config.get("demo"):
            return {**base, "status": "demo"}
        if not config.get("flightaware_enabled"):
            return {**base, "status": "off"}
        if not tracking_available(self.data_dir, config):
            return {**base, "status": "unconfigured"}
        if not flight or flight.get("deadhead"):
            return {**base, "status": "idle"}
        identity, result = self._operating_completed
        gate_status = result if config.get("flightaware_household_gate_tracking_enabled") is True else None
        if not within_tracking_window(flight, now, gate_status):
            return {**base, "status": "outside_window"}
        selected = flight_identity(flight, config)
        if identity != selected or self._operating_terminal != selected:
            reason = self._paid_pause_reason(config, now, purpose="household", flight=flight)
            budget_pause = (not reason and identity == selected and result.get("status") in ("stale", "unavailable")
                            and result.get("reason") in ("daily_limit", "monthly_limit")
                            and status_stamp(flight["start"]) > now)
            if reason or budget_pause:
                # A paid pause may still illustrate the roster. Don't obscure a
                # known cancellation, diversion, early departure or actual IN.
                times = result.get("times")
                scheduled = (result.get("phase") == "scheduled" and isinstance(times, dict)
                             and not any(result.get(k) for k in ("cancelled", "diverted", "blocked"))
                             and not any(times.get("actual_"+k) for k in ("out", "off", "on", "in")))
                no_lookup = (budget_pause and result.get("status") == "unavailable"
                             and not any(result.get(k) for k in ("phase", "times", "provider_flight_id",
                                                                  "cancelled", "diverted", "blocked")))
                if flight.get("id") and (identity != selected or scheduled or no_lookup):
                    base["scheduled_preview_id"] = flight["id"]
                if budget_pause:
                    if "scheduled_preview_id" not in base:
                        return fresh_status(result, now)
                    return {**base, "status": "paused_budget", "reason": result["reason"]}
                status = "paused_quiet_hours" if reason == "quiet_hours" else "paused_away"
                return {**base, "status": status, "reason": reason}
        if identity != selected:
            return {**base, "status": "pending"}
        return fresh_status(result, now)

    def nearby_for_config(self, config, now=None):
        """Publish only a completed observation for the currently selected pin."""
        if not isinstance(config, dict) or config.get("demo") or not config.get("nearby_enabled"):
            return []
        lat, lon = config.get("home_latitude"), config.get("home_longitude")
        if not coordinates(lat, lon):
            return []
        try:
            radius_miles, _ = _nearby_radius(config)
        except ValueError:
            return []
        # One tuple assignment pairs rows with their completed query. An admin
        # may save another pin while the backend's previous HTTP call is pending.
        query, rows = self._nearby_completed
        if query != (lat, lon, radius_miles):
            return []
        now = now or utcnow()
        result = copy.deepcopy([row for row in rows if _nearby_fresh(row, now)])
        self._attach_routes(result, query, config, now)
        return result

    def _attach_routes(self, rows, query, config, now, *, outer=False):
        if not rows or config.get("guest_mode") or config.get("nearby_enrichment_enabled") is not True:
            return
        regional = self._regional_for_query(query, config)
        paid = tracking_available(self.data_dir, config)
        for row in rows:
            identity = self._nearby_route_identity(row)
            entry = self._nearby_route_cache.get(identity, {}) if paid else {}
            route = (fresh_nearby_route(dict(row, route=regional.get(identity)), now)
                     or fresh_nearby_route(dict(row, route=entry.get("route")), now))
            if route:
                row["route"] = route
            elif not outer and entry.get("outcome") and 0 <= (now - entry["checked_utc"]).total_seconds() <= NEARBY_ROUTE_MAX_AGE:
                row["route_outcome"] = entry["outcome"]
                row["route_checked_at"] = entry["checked_utc"].isoformat()

    def nearby_outer_for_config(self, config, now=None):
        """Fresh surrounding context is never evidence of an empty/stale ring."""
        now = now or utcnow()
        if not isinstance(config, dict) or self.nearby_status_for_config(config, now) != "ready":
            return []
        radius, _ = _nearby_radius(config)
        query = (config.get("home_latitude"), config.get("home_longitude"), radius)
        inner_query, inner_rows = self._nearby_completed
        outer_query, rows = self._nearby_outer_completed
        # A nonempty accepted snapshot whose positions later expire must not
        # turn into an allegedly observed empty sky while the card is paused.
        if inner_query != query or inner_rows or outer_query != query:
            return []
        result = copy.deepcopy([row for row in rows if _nearby_fresh(row, now)
                                and radius < row["distance_miles"] <= NEARBY_OUTER_RADIUS_MILES + 1e-7])
        self._attach_routes(result, query, config, now, outer=True)
        return result[:NEARBY_OUTER_MAX_ROWS]

    def nearby_status_for_config(self, config, now):
        if config.get("demo") or not config.get("nearby_enabled"):
            return "off"
        lat, lon = config.get("home_latitude"), config.get("home_longitude")
        try:
            radius, _ = _nearby_radius(config)
        except ValueError:
            return "unavailable"
        query, checked, accepted = self._nearby_receipt
        if not coordinates(lat, lon) or query != (lat, lon, radius) or checked is None:
            return "unavailable"
        inner_query, inner_rows = self._nearby_completed
        if accepted and inner_query == query and inner_rows and not any(_nearby_fresh(row, now) for row in inner_rows):
            # Expired known positions are not a successful empty-sky observation.
            return "stale"
        return ("ready" if accepted and timedelta(0) <= now - checked <= timedelta(seconds=NEARBY_MAX_AGE_SECONDS)
                else "stale")

    def _read_adsb_key(self):
        try:
            with (self.data_dir / "adsblol.key").open(encoding="ascii") as stream:
                return _adsb_key(stream.read(258).strip())
        except FileNotFoundError:
            return None

    def observe_board(self, state):
        """Only the native display can pause local traffic for board sleep."""
        self._nearby_sleep_report = time.monotonic() if state == "sleeping" else None

    def adsb_usage(self, now):
        with self._nearby_usage_storage._locked():
            usage = self._read_nearby_usage(now)
            keyed = bool(self._read_adsb_key())
            return {"key_present": keyed, "requests_last_24h": len(usage["requested_at"]),
                    "limit": ADSB_KEY_LIMIT if keyed else NEARBY_REQUEST_LIMIT,
                    "retry_until": usage["retry_until"]}

    def test_adsb_key(self, candidate):
        """One free lookup without any household coordinates or flight details."""
        candidate = _adsb_key(candidate)
        try:
            data = self._taxi_request("/v2/reg/N123AB", candidate=candidate)
            if isinstance(data, dict) and isinstance(data.get("ac"), list):
                return
        except urllib.error.HTTPError as exc:
            if exc.code in {401, 403}:
                raise ValueError("ADSB.lol rejected the key. Nothing saved.") from None
        except (OSError, ValueError, TypeError, RecursionError, OverflowError):
            pass
        raise ValueError("No valid ADSB.lol response. Check taxi-coverage for a retry time and try again. Nothing saved.")

    def _taxi_request(self, path, *, candidate=None):
        if not re.fullmatch(r"/(?:v2/reg/[A-Z0-9-]{2,12}|1/trace/recent/[a-f0-9]{6})", path):
            raise ValueError("Unsupported surface lookup")
        key = self._read_adsb_key() if candidate is None else candidate
        wait = self._reserve_nearby_request(utcnow(), tracking=True, keyed=bool(key))
        if candidate and 0 < wait <= NEARBY_FAST_POLL_SECONDS:
            # A concurrent Nearby refresh should not make someone retype a secret.
            time.sleep(wait)
            wait = self._reserve_nearby_request(utcnow(), tracking=True, keyed=True)
        if wait:
            raise OSError("ADSB.lol allowance or cadence reached")
        try:
            return _adsb_json(path, key)
        except urllib.error.HTTPError as exc:
            if exc.code == 429 or (exc.code in {401, 403} and candidate is None):
                now = utcnow()
                self._save_nearby_retry(now, max(NEARBY_BACKOFF_MAX_SECONDS, _nearby_retry_seconds(exc, now)))
            raise

    def _read_nearby_usage(self, now):
        """Private request timestamps only; no home pin or aircraft history."""
        try:
            with self._nearby_usage_path.open(encoding="utf-8") as stream:
                raw = stream.read(65537)
            usage = json.loads(raw) if len(raw) <= 65536 else None
        except FileNotFoundError:
            return {"schema_version": 1, "requested_at": [], "retry_until": None}
        if (not isinstance(usage, dict) or set(usage) != {"schema_version", "requested_at", "retry_until"}
                or type(usage["schema_version"]) is not int or usage["schema_version"] != 1):
            raise ValueError("Nearby request allowance is unavailable")
        retry = usage["retry_until"]
        if retry is not None and parse_time(retry) > now + timedelta(days=7):
            raise ValueError("Nearby retry clock is invalid")
        usage["requested_at"] = self._nearby_usage_stamps(usage["requested_at"], now, ADSB_KEY_LIMIT)
        return usage

    @staticmethod
    def _nearby_usage_stamps(values, now, limit):
        if not isinstance(values, list) or len(values) > limit:
            raise ValueError("Nearby request allowance is unavailable")
        stamps = [parse_time(value) for value in values]
        if any(stamp > now for stamp in stamps) or stamps != sorted(set(stamps)):
            raise ValueError("Nearby request allowance is unavailable")
        return [stamp.isoformat() for stamp in stamps if now - stamp < timedelta(days=1)]

    def _read_nearby_fast_usage(self, now):
        try:
            with self._nearby_fast_usage_path.open(encoding="utf-8") as stream:
                raw = stream.read(4097)
            return self._nearby_usage_stamps(json.loads(raw) if len(raw) <= 4096 else None,
                                             now, NEARBY_FAST_REQUEST_LIMIT)
        except FileNotFoundError:
            return []
        except (OSError, ValueError, TypeError, AttributeError, OverflowError, RecursionError):
            return None  # A damaged fast allowance still permits the ordinary cadence.

    def _reserve_nearby_request(self, now, *, fast=False, tracking=False, keyed=False, priority=False, link=False):
        """A restart/config change cannot reset cadence or the daily allowance."""
        with self._nearby_usage_storage._locked():
            usage = self._read_nearby_usage(now)
            waits = [0]
            if usage["retry_until"] is not None:
                waits.append((parse_time(usage["retry_until"]) - now).total_seconds())
            stamps = usage["requested_at"]
            limit = ADSB_KEY_LIMIT if keyed else NEARBY_REQUEST_LIMIT
            interval = NEARBY_KEYED_POLL_SECONDS if keyed else NEARBY_POLL_SECONDS
            if priority and not tracking:
                limit -= ADSB_TAXI_RESERVE
            if len(stamps) >= limit:
                # A key can be removed or added without resetting request history.
                waits.append((parse_time(stamps[-limit]) + timedelta(days=1) - now).total_seconds())
            if max(waits) > 0:
                return max(waits)
            elapsed = (now - parse_time(stamps[-1])).total_seconds() if stamps else math.inf
            if link:
                # One authenticated WebSocket upgrade is not a position poll.
                # It has its own durable start/byte cap plus the common daily
                # allowance, backoff and protected taxi reserve above.
                if not keyed or not priority or tracking or elapsed <= 0:
                    return NEARBY_FAST_POLL_SECONDS
            elif tracking:
                if stamps and stamps[-1] == self._link_reserved_at and elapsed > 0:
                    elapsed = (now - parse_time(stamps[-2])).total_seconds() if len(stamps) >= 2 else math.inf
                if elapsed < NEARBY_FAST_POLL_SECONDS:
                    return NEARBY_FAST_POLL_SECONDS - elapsed
            elif elapsed < interval:
                fast_stamps = self._read_nearby_fast_usage(now) if fast else None
                if fast_stamps is None:
                    return interval - elapsed
                earliest = NEARBY_FAST_POLL_SECONDS - elapsed
                if len(fast_stamps) >= NEARBY_FAST_REQUEST_LIMIT:
                    fast_release = (parse_time(fast_stamps[0]) + timedelta(days=1) - now).total_seconds()
                    earliest = min(interval - elapsed, max(earliest, fast_release))
                if earliest > 0:
                    return earliest
                # Share the ordinary ledger's lock and reserve the fast slot first.
                # A failed second write can only consume an extra allowance.
                private_json(self._nearby_fast_usage_path, [*fast_stamps, now.isoformat()])
            usage["requested_at"].append(now.isoformat())
            usage["retry_until"] = None
            # Reserve before the request, including errors/timeouts, just as
            # the provider does. Fail closed if its private journal is corrupt.
            private_json(self._nearby_usage_path, usage)
            if link:
                self._link_reserved_at = now.isoformat()
            return 0

    def _save_nearby_retry(self, now, seconds):
        try:
            with self._nearby_usage_storage._locked():
                usage = self._read_nearby_usage(now)
                until = now + timedelta(seconds=seconds)
                if usage["retry_until"] is not None:
                    until = max(until, parse_time(usage["retry_until"]))
                usage["retry_until"] = until.isoformat()
                private_json(self._nearby_usage_path, usage)
        except (OSError, ValueError, TypeError, PersonalError):
            pass  # Keep the in-memory cooldown; never overwrite invalid usage.

    @staticmethod
    def _nearby_route_identity(row):
        return row.get("hex"), nearby_lookup_identity(row), row.get("registration") or None

    def _record_nearby_route_diagnostic(self, code):
        if code not in NEARBY_ROUTE_DIAGNOSTIC_CODES:
            return
        with self._nearby_diagnostics_lock:
            self._nearby_route_diagnostic_counts[code] = min(1_000_000, self._nearby_route_diagnostic_counts[code] + 1)

    def nearby_route_diagnostics(self):
        """Process-lifetime aggregate reasons only; no identities or history."""
        with self._nearby_diagnostics_lock:
            return dict(self._nearby_route_diagnostic_counts)

    def _regional_for_query(self, query, config):
        saved_query, routes = self._airframes_routes
        if (routes and query == saved_query and not config.get("guest_mode")
                and self._airframes_nearby.enabled):
            return routes
        return {}

    def _poll_regional_routes(self, config, now, tick):
        """One coarse Airframes request covers either visible group, never the home pin."""
        if (tick - self._last_airframes_nearby < 90
                or self.nearby_status_for_config(config, now) != "ready"):
            return
        query, inner = self._nearby_completed
        outer_query, outer = self._nearby_outer_completed
        if query is None or query != self._nearby_receipt[0] or (not inner and outer_query != query):
            return
        targets = [row for row in (inner or outer) if _nearby_fresh(row, now)
                   and nearby_lookup_identity(row) and re.fullmatch("[0-9a-fA-F]{6}", row.get("hex") or "")]
        if (not targets or not self._airframes_nearby.enabled or
                self._nearby_view_active is not None and self._nearby_view_active() is not True):
            return
        self._last_airframes_nearby = tick
        lat, lon, _ = query
        reports = self._airframes_nearby.nearby(max(-89, min(89, round(lat))), round(lon), 110, now)
        checked = utcnow()
        if (self._airframes_nearby.status != "ready" or self.paid_paused(config, checked)
                or self._nearby_view_active is not None and self._nearby_view_active() is not True):
            return checked
        routes = {}
        for row in targets:
            route = _airframes_route(row, reports, checked)
            if route:
                routes[self._nearby_route_identity(row)] = route
        self._airframes_routes = (query, routes)
        return checked

    def _poll_nearby_routes(self, config, now, *, visible=False):
        """Use regional coverage first, then at most one metered inner lookup per five minutes."""
        if (visible is not True or config.get("nearby_enrichment_enabled") is not True
                or config.get("demo") is not False or config.get("nearby_enabled") is not True or config.get("guest_mode")
                or self.paid_paused(config, now)):
            return
        tick = time.monotonic()
        checked = self._poll_regional_routes(config, now, tick)
        if checked is not None:
            now = checked
            if self.paid_paused(config, now):
                return
        if not tracking_available(self.data_dir, config):
            return
        regional = self._regional_for_query(self._nearby_completed[0], config)
        if regional:
            # A previous regional fetch can have completed after this pass's
            # snapshot. A backwards clock must not turn a match into a purchase.
            now = utcnow()
            if any(status_stamp(route["fetched_at"]) > now for route in regional.values()):
                return
        # Bound in-memory cache only; no aircraft/history/provider JSON files.
        self._nearby_route_cache = {key: value for key, value in self._nearby_route_cache.items()
                                   if 0 <= tick - value["checked_at"] <= 1800}
        if tick - self._last_nearby_route < 300 or tick < self._nearby_route_retry_at:
            return
        closest = sorted((row for row in self.nearby if _nearby_fresh(row, now)),
                         key=lambda row: (row["distance_miles"], row["hex"]))[:3]
        for row in closest:
            lookup = nearby_lookup_identity(row)
            if not lookup:
                continue
            ident_type, ident = lookup
            identity = self._nearby_route_identity(row)
            if fresh_nearby_route(dict(row, route=regional.get(identity)), now):
                continue
            entry = self._nearby_route_cache.get(identity)
            if entry and tick - entry["checked_at"] < (600 if entry.get("route") else 1800):
                continue
            # Other requests in this pass can outlast the TV's six-second
            # viewing lease. Recheck before reserving money or a cooldown.
            if self._nearby_view_active is not None and self._nearby_view_active() is not True:
                return
            entry = {"checked_at": tick, "route": None}
            self._nearby_request_started = False
            try:
                utc = now.astimezone(timezone.utc)
                stamp_format = "%Y-%m-%dT%H:%M:%SZ"
                params = urllib.parse.urlencode({"start": (utc - timedelta(hours=24)).strftime(stamp_format),
                                                 "end": utc.strftime(stamp_format), "ident_type": ident_type,
                                                 "max_pages": 1})
                response = self._flightaware("/flights/" + ident + "?" + params, config, purpose="nearby")
                checked = utcnow()
                entry["route"], reason = nearby_route_result(response, row, checked)
                if self._nearby_request_started:
                    self._record_nearby_route_diagnostic(reason)
                    if reason in {"empty_response", "no_verified_match", "ambiguous", "incomplete_response"}:
                        entry.update(outcome=reason, checked_utc=checked)
            except PaidRequestsPaused:
                break
            except PaidLimitError:
                self._record_nearby_route_diagnostic("budget_stop")
            except (OSError, urllib.error.URLError) as error:
                reason = _nearby_route_failure_reason(error) if self._nearby_request_started else "configuration_error"
                self._record_nearby_route_diagnostic(reason)
                if reason not in {"http_other", "configuration_error"}:
                    delay = max(NEARBY_ROUTE_FAILURE_COOLDOWN_SECONDS, _nearby_retry_seconds(error, utcnow()))
                    self._nearby_route_retry_at = time.monotonic() + delay
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                self._record_nearby_route_diagnostic("invalid_response" if self._nearby_request_started else "configuration_error")
            self._last_nearby_route = tick
            self._nearby_route_cache[identity] = entry
            if len(self._nearby_route_cache) > 128:
                oldest = min(self._nearby_route_cache, key=lambda key: self._nearby_route_cache[key]["checked_at"])
                self._nearby_route_cache.pop(oldest)
            break

    def poll(self, config, selected, *, on_duty=False, watches=None, personal_flights=None, nearby_visible=False,
             nearby_fast=False, arrival_allowed=True):
        """Called by one backend thread; failures never erase the calendar."""
        self.error = None
        now = utcnow()
        if (config.get("flightaware_household_gate_tracking_enabled") is not True
                or config.get("flightaware_enabled") is not True or config.get("demo") is not False):
            self._gate_checkpoints.clear()
            self.personal_tracking.checkpoints.clear()
        else:
            self._gate_checkpoints.prune(now)
            self.personal_tracking.checkpoints.prune(now)
        # The backend supplies arrival_allowed only for a fresh, error-free roster.
        self._fresh_operating = flight_identity(selected, config) if arrival_allowed is True else None
        household_pause = self._paid_pause_reason(config, now, purpose="household")
        paused = household_pause is not None
        if household_pause == "quiet_hours" and self._fresh_operating is not None:
            paused = self._paid_pause_reason(config, now, purpose="household", flight=selected) is not None
        try:
            if not paused:
                self._poll_live(config, selected, now, arrival_allowed)
        except PaidRequestsPaused:
            paused = True
        except (ValueError, OSError, urllib.error.URLError, KeyError, TypeError, AttributeError, OverflowError) as error:
            self.error = "Live flight lookup unavailable; showing the calendar schedule. Check your airline code, API key, account and request limit."
            previous = fresh_status(self.operating_status, now)
            reason = error.reason if isinstance(error, PaidLimitError) else "provider_unavailable"
            result = (previous if previous.get("status") == "unconfigured" and previous.get("reason") == "airline_required" else
                      {**previous, "status": "stale", "reason": reason} if previous.get("fetched_at") else
                      {"status": "unavailable", "source": FLIGHT_SOURCE, "reason": reason})
            if reason == "pricing_expired":
                result["message"] = "FlightAware pricing needs review before paid requests can resume."
            self._set_operating_status(config, selected, result)
        if self.live:
            try:
                if not 0 <= (now - parse_time(self.live["observed_at"])).total_seconds() <= 300:
                    self.live = None
            except (ValueError, KeyError):
                self.live = None
        # The operating flight always gets the first use of the existing shared
        # paid-request budget. Public requests never replace its live position.
        # Ground fixes after touchdown are only for the operating flight's
        # rollout and taxi views. Passenger tracking keeps its gate-status policy.
        self._poll_taxi(config, selected, utcnow(), arrival_allowed is True and not paused)
        self.personal_tracking.share_operating(config, selected, self.operating_status,
                                               None if self.operating_status.get("phase") == "landed" else self.live)
        if not paused and not household_pause:
            self.personal_tracking.poll(config, personal_flights or [], now, time.monotonic(), operating=selected)
        self._poll_watches(config, watches or [], now)
        if not self._nearby_lock.acquire(blocking=False):
            return
        try:
            self._poll_nearby(config, utcnow(), on_duty=on_duty, nearby_visible=nearby_visible, nearby_fast=nearby_fast)
        finally:
            self._nearby_lock.release()

    def _poll_nearby(self, config, now, *, on_duty=False, nearby_visible=False, nearby_fast=False):
        if config["demo"] or not config["nearby_enabled"]:
            self.nearby = []
            self._nearby_completed = (None, [])
            self._nearby_outer_completed = (None, [])
            self._nearby_receipt = (None, None, False)
            self._last_nearby = -math.inf
            return
        lat, lon = config["home_latitude"], config["home_longitude"]
        if not coordinates(lat, lon):
            self.nearby = []
            self._nearby_completed = (None, [])
            self._nearby_outer_completed = (None, [])
            return
        try:
            radius_miles, request_radius_nm = _nearby_radius(config)
        except ValueError:
            self.nearby = []
            self._nearby_completed = (None, [])
            self._nearby_outer_completed = (None, [])
            self.error = "Nearby traffic radius is invalid."
            return
        query = (lat, lon, radius_miles)
        if query != self._nearby_query:
            self.nearby = []
            self._nearby_completed = (None, [])
            self._nearby_outer_completed = (None, [])
            self._nearby_query = query
            self._last_nearby = -math.inf
        self.nearby = [row for row in self.nearby if _nearby_fresh(row, now)]
        tick = time.monotonic()
        sleep_report = self._nearby_sleep_report
        if sleep_report is not None:
            from .quick_share import BOARD_TIMEOUT
            if 0 <= tick - sleep_report < BOARD_TIMEOUT:
                return
        fast = nearby_visible is True and nearby_fast is True
        # Check for a newly saved key at the first possible keyed interval.
        # The locked ledger enforces the actual cadence across restarts,
        # key changes, config changes and other ADSB.lol consumers.
        interval = NEARBY_FAST_POLL_SECONDS if fast else NEARBY_KEYED_POLL_SECONDS
        waiting_mode, wait_until = self._nearby_wait
        if (tick - self._last_nearby < interval or tick < self._nearby_retry_at
                or (fast == waiting_mode and tick < wait_until)):
            if not on_duty and nearby_visible is True:
                self._poll_nearby_routes(config, utcnow(), visible=True)
            return
        try:
            key = self._read_adsb_key()
            priority = (config.get("taxi_tracking_enabled") is True and self._taxi_match is not None
                        and self.operating_status.get("phase") != "at_gate")
            wait = self._reserve_nearby_request(now, fast=fast, keyed=bool(key), priority=priority)
            if wait > 0:
                # Re-evaluate a newly installed key or completed flight without
                # making a network request while the shared ledger is blocked.
                self._nearby_wait = (fast, tick + min(wait, NEARBY_KEYED_POLL_SECONDS))
                return
            self._nearby_wait = (fast, -math.inf)
            self._last_nearby = tick
            # The community ADS-B feed is optional and has no availability guarantee.
            # One circle supplies both areas without an extra metered request.
            request_radius_nm = max(request_radius_nm, math.ceil(NEARBY_OUTER_RADIUS_MILES *
                                                                METRES_PER_MILE / METRES_PER_NAUTICAL_MILE))
            data = _adsb_json(f"/v2/point/{lat}/{lon}/{request_radius_nm}", key)
            checked = utcnow()
            snapshot_time = _nearby_snapshot_time(data, checked)
            rows = _nearby_aircraft(data, lat, lon, max(radius_miles, NEARBY_OUTER_RADIUS_MILES), checked)
            self.nearby = [row for row in rows if row["distance_miles"] <= radius_miles + 1e-7]
            outer = [row for row in rows if radius_miles < row["distance_miles"] <= NEARBY_OUTER_RADIUS_MILES + 1e-7]
            self._nearby_completed = (query, copy.deepcopy(self.nearby))
            self._nearby_outer_completed = (query, copy.deepcopy(outer[:NEARBY_OUTER_MAX_ROWS]))
            self._nearby_receipt = (query, snapshot_time, True)
            self._nearby_failures = 0
            self._nearby_retry_at = -math.inf
        except (ValueError, OSError, urllib.error.URLError, TypeError, AttributeError, PersonalError) as error:
            self.nearby = []
            self._nearby_completed = (None, [])
            self._nearby_outer_completed = (None, [])
            previous_query, checked, _ = self._nearby_receipt
            self._nearby_receipt = (query, checked if previous_query == query else None, False)
            self._nearby_failures = min(self._nearby_failures + 1, 5)
            backoff = min(NEARBY_BACKOFF_MAX_SECONDS, NEARBY_POLL_SECONDS * 2 ** (self._nearby_failures - 1))
            if isinstance(error, urllib.error.HTTPError) and 400 <= error.code < 500 and error.code not in {408, 429}:
                backoff = NEARBY_BACKOFF_MAX_SECONDS
            backoff = max(backoff, _nearby_retry_seconds(error, now))
            self._nearby_retry_at = time.monotonic() + backoff
            self._save_nearby_retry(utcnow(), backoff)
            self.error = "Nearby traffic feed unavailable."
        if not on_duty and nearby_visible is True:
            self._poll_nearby_routes(config, utcnow(), visible=True)

    @staticmethod
    def _watch_flight(data, watch):
        if not isinstance(data, dict) or not isinstance(data.get("flights"), list) or len(data["flights"]) > 1000:
            raise ValueError("Invalid public flight result")
        links = data.get("links") or {}
        if not isinstance(links, dict):
            raise ValueError("Invalid pagination")
        # Never buy a second page or silently choose a leg from a partial set.
        if links.get("next") or type(data.get("num_pages", 1)) is not int or data.get("num_pages", 1) != 1:
            return "ambiguous", None
        lower, upper = day_bounds(watch)
        matches = []
        for item in data["flights"]:
            if not isinstance(item, dict):
                continue
            if not matches_designator(item, watch["ident"]):
                continue
            try:
                departure = parse_time(item.get("scheduled_out") or item.get("scheduled_off"))
            except ValueError:
                continue
            if lower <= departure < upper:
                matches.append(item)
        if len(matches) != 1:
            return ("ambiguous" if matches else "not_found"), None
        item = matches[0]
        # FlightAware's cancelled flag also covers other tracking termination.
        # Do not describe it as a confirmed airline cancellation.
        if item.get("blocked") or item.get("cancelled"):
            return "unavailable", None
        identifier = item.get("fa_flight_id")
        if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,200}", identifier):
            raise ValueError("Missing provider flight identity")
        start = parse_time(item.get("scheduled_out") or item.get("scheduled_off"))
        end = parse_time(item.get("scheduled_in") or item.get("scheduled_on"))
        if not 0 < (end - start).total_seconds() <= 48 * 3600:
            raise ValueError("Invalid public flight interval")
        origin, destination = item.get("origin") or {}, item.get("destination") or {}
        if not isinstance(origin, dict) or not isinstance(destination, dict):
            raise ValueError("Invalid airports")
        origin, destination = origin.get("code_iata"), destination.get("code_iata")
        if not all(isinstance(code, str) and re.fullmatch(r"[A-Z]{3}", code) for code in (origin, destination)):
            raise ValueError("Missing airport codes")
        # Project only the fields needed by the TV; discard all other response
        # metadata. These results stay in memory, separate from calendar caches.
        return "scheduled", {"id": identifier, "number": watch["ident"], "origin": origin,
                             "destination": destination, "start": start.isoformat(), "end": end.isoformat(),
                             "deadhead": False, "source": "FlightAware"}

    @staticmethod
    def _watch_position(data, flight, now):
        if not isinstance(data, dict) or not isinstance(data.get("last_position"), dict):
            return None
        position = data["last_position"]
        observed = parse_time(position.get("timestamp"))
        lat, lon = position.get("latitude"), position.get("longitude")
        if not coordinates(lat, lon) or not 0 <= (now - observed).total_seconds() <= 300:
            return None
        # If supplied, the response's association must agree with the queried ID.
        if data.get("fa_flight_id", flight["id"]) != flight["id"]:
            return None
        altitude, speed, heading = position.get("altitude"), position.get("groundspeed"), position.get("heading")
        return {"latitude": lat, "longitude": lon, "observed_at": observed.isoformat(), "flight_id": flight["id"],
                "altitude": altitude * 100 if _is_number(altitude) and -20 <= altitude <= 1000 else None,
                "altitude_units": "feet", "groundspeed": speed if _is_number(speed) and 0 <= speed <= 2000 else None,
                "heading": heading if _is_number(heading) and 0 <= heading <= 360 else None, "source": "FlightAware"}

    def _poll_watches(self, config, watches, now):
        safe = []
        if isinstance(watches, list):
            for watch in watches[:5]:
                try:
                    FlightWatchStore._check_watch(watch)
                    if FlightWatchStore._current(watch, now) and watch["id"] not in {row["id"] for row in safe}:
                        safe.append(watch)
                except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
                    continue
        wanted = {row["id"] for row in safe}
        self._watch_cache = {key: value for key, value in self._watch_cache.items() if key in wanted}
        if not tracking_available(self.data_dir, config):
            self._watch_cache.clear()
            self.watch_results = {key: {"status": "unconfigured"} for key in wanted}
            return
        tick = time.monotonic()
        for watch in safe:
            identity = watch["ident"], watch["date"], watch["timezone"]
            entry = self._watch_cache.get(watch["id"])
            if entry is None or entry["identity"] != identity:
                entry = self._watch_cache[watch["id"]] = {
                    "identity": identity, "lookup_at": -math.inf, "position_at": -math.inf,
                    "result": {"status": "pending"}}
            result = entry["result"]
            if result.get("live"):
                try:
                    age = (now - parse_time(result["live"]["observed_at"])).total_seconds()
                    if not 0 <= age <= 300:
                        result.pop("live", None)
                        result["status"] = "scheduled"
                except (ValueError, KeyError, TypeError):
                    result.pop("live", None)
                    result["status"] = "scheduled"
        # At most one extra paid request per backend pass, round-robin among
        # at most five watches. Each still shares the normal persisted daily cap.
        ordered = (safe[self._watch_cursor % len(safe):] + safe[:self._watch_cursor % len(safe)]
                   if safe and not self.paid_paused(config, now) else [])
        for watch in ordered:
            entry = self._watch_cache[watch["id"]]
            lower, upper = day_bounds(watch)
            # /flights/{ident} only accepts start/end up to two days ahead.
            # Save distant requests, then wait without spending a paid query.
            if upper > now + timedelta(days=2):
                entry["result"] = {"status": "pending"}
                continue
            flight = entry["result"].get("flight")
            lookup_due = tick - entry["lookup_at"] >= (1800 if flight else 300)
            position_due = (flight and parse_time(flight["start"]) - timedelta(hours=1) <= now
                            <= parse_time(flight["end"]) + timedelta(hours=1)
                            and tick - entry["position_at"] >= config["flightaware_poll_seconds"])
            if not lookup_due and not position_due:
                continue
            try:
                if lookup_due:
                    params = urllib.parse.urlencode({"start": lower.isoformat(), "end": upper.isoformat(),
                                                     "ident_type": "designator", "max_pages": 1})
                    response = self._flightaware("/flights/" + urllib.parse.quote(watch["ident"], safe="") + "?" + params, config)
                    status, resolved = self._watch_flight(response, watch)
                    old = entry["result"]
                    entry["result"] = {"status": status}
                    if resolved:
                        entry["result"]["flight"] = resolved
                        if old.get("flight", {}).get("id") == resolved["id"] and old.get("live"):
                            entry["result"].update(status="tracking", live=old["live"])
                        else:
                            entry["position_at"] = -math.inf
                else:
                    response = self._flightaware("/flights/" + urllib.parse.quote(flight["id"], safe="") + "/position", config)
                    live = self._watch_position(response, flight, now)
                    entry["result"] = {"status": "tracking" if live else "scheduled", "flight": flight}
                    if live:
                        entry["result"]["live"] = live
            except PaidRequestsPaused:
                break
            except (ValueError, OSError, urllib.error.URLError, KeyError, TypeError, AttributeError, OverflowError):
                entry["result"] = {"status": "unavailable", **({"flight": flight} if flight else {})}
            entry["lookup_at" if lookup_due else "position_at"] = tick
            self._watch_cursor = (safe.index(watch) + 1) % len(safe)
            break
        self.watch_results = {watch["id"]: copy.deepcopy(self._watch_cache[watch["id"]]["result"]) for watch in safe}

    def _poll_live(self, config, selected, now, arrival_allowed=True):
        from .arrival import arrival_stage, rollout_window

        if not config["flightaware_enabled"] or not selected or config["demo"] or selected.get("deadhead"):
            self.live = None
            self._selected, self._live_id = None, None
            self._operating_terminal = None
            self._set_operating_status(config, selected, {"status": "demo" if config["demo"] else "off" if not config["flightaware_enabled"] else "idle", "source": FLIGHT_SOURCE})
            return
        identity = flight_identity(selected, config)
        if self._selected != identity:
            self._selected, self._live_id, self._lookup_at = identity, None, -math.inf
            self._last_live = -math.inf
            self.live = None
            self._operating_terminal = None
            self._operating_next = "status"
            self._set_operating_status(config, selected, {"status": "pending", "source": FLIGHT_SOURCE})
            if config.get("flightaware_household_gate_tracking_enabled") is True:
                saved = self._gate_checkpoints.get(selected, config.get("airline"), now)
                if saved and within_tracking_window(selected, now, saved):
                    self._set_operating_status(config, selected, saved)
                    self._live_id = saved["provider_flight_id"]
                    if saved["phase"] in {"at_gate", "blocked", "tracking_ended"}:
                        self._operating_terminal = identity
        if not tracking_available(self.data_dir, config):
            self.live = None
            self._set_operating_status(config, selected, {"status": "unconfigured", "source": FLIGHT_SOURCE})
            return
        follow_gate = config.get("flightaware_household_gate_tracking_enabled") is True
        if not within_tracking_window(selected, now, self.operating_status if follow_gate else None):
            self.live = None
            self._set_operating_status(config, selected, {"status": "outside_window", "source": FLIGHT_SOURCE})
            return
        if self._operating_terminal == identity:
            self.live = None
            return
        try:
            number = operating_ident(selected, config.get("airline", ""))
        except ValueError:
            self._set_operating_status(config, selected, {"status": "unconfigured", "source": FLIGHT_SOURCE, "reason": "airline_required"})
            raise
        tick = time.monotonic()
        elapsed = tick - self._last_live
        if elapsed < min(ARRIVAL_POSITION_SECONDS, config["flightaware_poll_seconds"]):
            return
        # The first qualifying descent fix must come from normal polling.
        # Never buy additional requests for a scheduled arrival or a stale
        # fix. A missing surface position also ends the faster cadence.
        arrival = (arrival_allowed is True and config.get("guest_mode") is False and self._live_id is not None
                   and all(card_enabled(view, config) for view in ("details", "buzz_board", "flight_scene"))
                   and arrival_stage(selected, self.operating_status, self.live, now) in {"approach", "rollout"})
        if not arrival and elapsed < config["flightaware_poll_seconds"]:
            return
        if not self._live_id and tick - self._lookup_at < 300:
            return
        start = status_stamp(selected["start"])
        phase = self.operating_status.get("phase")
        if (phase == "scheduled" and elapsed < EARLY_STATUS_SECONDS
                and fresh_status(self.operating_status, now).get("status") == "fresh"):
            # For an already matched leg the first three hours of the four-hour
            # preflight window need only a status refresh every four minutes.
            # Restore normal cadence for the earliest known gate window.
            times = self.operating_status.get("times") or {}
            earliest = min([start] + [status_stamp(times[k]) for k in ("scheduled_out", "estimated_out")
                                      if times.get(k)])
            if now < earliest - timedelta(hours=1):
                return
        previous_live_tick = self._last_live
        self._last_live = tick
        position_eligible = arrival or (phase != "landed"
                                        and (start - timedelta(hours=1) <= now or phase in {"departed_gate", "airborne"}))
        first = self._live_id is None
        # During arrival a periodic status lookup checks for touchdown and
        # gate-in without replacing that turn's position. Each request still
        # passes through its own household policy check and cost reservation.
        status_due = (tick - self._lookup_at >= ARRIVAL_STATUS_SECONDS if arrival
                      else first or self._operating_next == "status" or not position_eligible)
        if status_due:
            previous_lookup_tick = self._lookup_at
            self._lookup_at = tick
            params = urllib.parse.urlencode({"start": (start - timedelta(hours=6)).isoformat(),
                                             "end": (start + timedelta(hours=6)).isoformat(),
                                             "ident_type": "designator", "max_pages": 1})
            try:
                data = self._flightaware("/flights/" + urllib.parse.quote(number, safe="") + "?" + params,
                                         config, purpose="household", flight=selected)
            except PaidRequestsPaused:
                self._last_live, self._lookup_at = previous_live_tick, previous_lookup_tick
                raise
            outcome, matched = match_operating_flight(data, selected, config,
                                                      provider_id=self._live_id if follow_gate or arrival else None)
            if matched is None:
                # Once the operating instance is identified, a missing update
                # must not switch tracking to a different flight of that number.
                if not follow_gate:
                    self._live_id = None
                self.live = None
                self._operating_next = "status"
                if follow_gate and self._live_id and self.operating_status.get("fetched_at"):
                    self._set_operating_status(config, selected, fresh_status(self.operating_status, now, False))
                else:
                    self._set_operating_status(config, selected, {"status": outcome, "source": FLIGHT_SOURCE})
                return
            status = normalize_operating_status(matched, selected, now, previous=self.operating_status)
            self._match_taxi(config, selected, status, matched)
            if follow_gate:
                self._gate_checkpoints.save(selected, config.get("airline"), status, now)
            previous_id = self._live_id
            self._live_id = status["provider_flight_id"]
            if previous_id != self._live_id:
                self.live = None
            self._set_operating_status(config, selected, status)
            if status["phase"] in {"at_gate", "blocked", "tracking_ended"}:
                self._operating_terminal = identity
                self.live = None
                return
            if phase == "landed" and status["phase"] != "landed":
                # A corrected flight phase needs a new airborne fix. Never
                # reinterpret a taxi-speed position as a fresh approach.
                self.live = None
                self._operating_next = "position" if status["phase"] == "airborne" else "status"
                return
            if status["phase"] == "landed":
                if arrival_stage(selected, status, self.live, now) == "clear":
                    # Preserve this observation (with its original timestamp)
                    # so an early gate poll cannot restart the fallback scene.
                    self._operating_next = "status"
                    return
                if not arrival or not rollout_window(status, now):
                    self.live = None
                    self._operating_next = "status"
                    return
            elif arrival and arrival_stage(selected, status, self.live, now) != "approach":
                self.live = None
                self._operating_next = "status"
                return
            if follow_gate and status["phase"] == "scheduled":
                self._operating_next = "status"
                return
            self._operating_next = "position"
            if not (first or arrival) or not position_eligible:
                return
        # Outside arrival, only initial association can buy a position
        # immediately. Subsequent passes alternate status and position.
        previous_request_kind = self._operating_next
        self._operating_next = "status"
        try:
            data = self._flightaware("/flights/" + urllib.parse.quote(self._live_id, safe="") + "/position",
                                     config, purpose="household", flight=selected)
            live = self._watch_position(data, {"id": self._live_id}, now)
            if live and self.live and status_stamp(live["observed_at"]) < status_stamp(self.live["observed_at"]):
                # A replayed descent fix must not undo a newer climb.
                live = None
        except PaidRequestsPaused:
            self._operating_next = previous_request_kind
            if not status_due:
                self._last_live = previous_live_tick
            raise
        except (OSError, ValueError, KeyError, TypeError, OverflowError) as error:
            if not arrival or self.operating_status.get("phase") != "landed":
                raise
            # Surface coverage can end at touchdown (including a 404).
            # Keep the independent landing observation, and stop buying
            # positions until a different operating flight is selected.
            self.live = None
            self.error = str(error) if isinstance(error, PaidLimitError) else "Surface position unavailable."
            return
        self.live = ({**live, "flight_id": selected["id"], "provider_flight_id": self._live_id} if live else None)
