"""Read only Hospitable reservations and project narrow, local display data."""

from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
from itertools import chain
import json
import re
import unicodedata
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID


API = "https://public.api.hospitable.com/v2/"
WINDOW_DAYS = 4
HOST_MOVEMENT_DAYS = 2
HOST_STAY_LOOKAHEAD_DAYS = 90
MAX_CURRENT_STAY_NIGHTS = 14
HOST_MAX_ROWS = 128
GUEST_CALENDAR_DAYS = 7
GUEST_CALENDAR_CHECKOUT_LOOKAHEAD_DAYS = 1094
MAX_CALENDAR_LISTINGS = 128
GUEST_CALENDAR_STATES = frozenset(("clear", "booked", "arrival", "departure", "turnover", "overlap"))
MESSAGE_LOOKBACK_DAYS = 7
MAX_MESSAGE_THREADS = 8
MAX_THREAD_MESSAGES = 256
GUEST_LABEL_LIMIT = 48
LISTING_LABEL_LIMIT = 72
PAGE_SIZE = 100
PAGE_LIMIT = 4
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_TOKEN = re.compile(r"[\x21-\x7e]{4,4096}")
BOOKING_PLATFORMS = {
    "airbnb": "airbnb", "homeaway": "vrbo", "vrbo": "vrbo",
    "booking": "booking", "booking.com": "booking", "agoda": "agoda",
    "manual": "manual", "direct": "direct", "ical": "ical",
}
_PROVIDER_ERRORS = (OSError, HTTPException, KeyError, TypeError, ValueError, OverflowError, RecursionError)


class GuestOperationsError(ValueError):
    """A safe, generic provider failure without response or credential data."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def _get_page(opener, path, token, query):
    request = Request(API + path + "?" + urlencode(query), headers={
        "Accept": "application/json", "Authorization": "Bearer " + token, "User-Agent": "FlightWall",
    })
    with opener.open(request, timeout=8) as response:
        payload = response.read(MAX_RESPONSE_BYTES + 1)
    if len(payload) > MAX_RESPONSE_BYTES:
        raise GuestOperationsError("Hospitable returned too much data.")
    return json.loads(payload)


def _rows(opener, path, token, parameters):
    for page in range(1, PAGE_LIMIT + 1):
        document = _get_page(opener, path, token, [*parameters, ("page", page), ("per_page", PAGE_SIZE)])
        metadata = document.get("meta") if isinstance(document, dict) else None
        rows = document.get("data") if isinstance(document, dict) else None
        pages = metadata.get("last_page") if isinstance(metadata, dict) else None
        if (not isinstance(rows, list) or len(rows) > PAGE_SIZE or not all(isinstance(row, dict) for row in rows)
                or type(pages) is not int or not page <= pages <= PAGE_LIMIT
                or metadata.get("current_page") != page):
            raise GuestOperationsError("Hospitable results could not be verified.")
        yield from rows
        if page == pages:
            return


def _accepted_stay(row, *, host_detail=False):
    record = row.get("reservation_status")
    current = record.get("current") if isinstance(record, dict) else None
    category = current.get("category") if isinstance(current, dict) else None
    status = row.get("status")
    if host_detail and category is not None and status == "booking":
        # The provider's deprecated "booking" value does not say whether it
        # is accepted. Keep the current category authoritative in that shape.
        status = None
    statuses = (value for value in (status, category) if value is not None)
    if status is None and category is None:
        raise GuestOperationsError("A Hospitable reservation status could not be verified.")
    if not all(value == "accepted" for value in statuses):
        return None
    if row.get("owner_stay") or row.get("stay_type") == "owner_stay":
        return None
    if row.get("stay_type") not in {None, "guest_stay"}:
        raise GuestOperationsError("A Hospitable stay type could not be verified.")
    identity = row.get("id")
    if not isinstance(identity, str) or not 1 <= len(identity) <= 128:
        raise GuestOperationsError("A Hospitable reservation identity could not be verified.")
    arrival = _local_day(row.get("arrival_date") or row.get("check_in"))
    departure = _local_day(row.get("departure_date") or row.get("check_out"))
    if arrival > departure:
        raise GuestOperationsError("Hospitable returned inconsistent reservation dates.")
    return identity, arrival, departure


def _local_day(value):
    if isinstance(value, str) and len(value) <= 40:
        try:
            if len(value) == 10:
                return date.fromisoformat(value)
            # Hospitable supplies property-local dates. Keep their civil day.
            return datetime.fromisoformat(value).date()
        except ValueError:
            pass
    raise GuestOperationsError("Hospitable returned an invalid stay date.")


def project_operations(today, reservations):
    """Drop provider records after counting accepted guest arrivals and departures."""
    dates = (today + timedelta(days=i) for i in range(WINDOW_DAYS))
    days = {day: {"date": day.isoformat(), "arrivals": 0, "departures": 0} for day in dates}
    stays = {}
    for row in reservations:
        if not isinstance(row, dict):
            raise GuestOperationsError("Hospitable returned an invalid reservation.")
        stay = _accepted_stay(row)
        if stay is None:
            continue
        identity, arrival, departure = stay
        if stays.setdefault(identity, (arrival, departure)) != (arrival, departure):
            raise GuestOperationsError("Hospitable returned inconsistent reservation dates.")
    for arrival, departure in stays.values():
        if arrival in days:
            days[arrival]["arrivals"] += 1
        if departure in days:
            days[departure]["departures"] += 1
    return list(days.values())


def fetch_operations(token, today):
    """Fetch four property-local days of scheduled guest activity over fixed HTTPS."""
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        raise GuestOperationsError("A valid Hospitable read-only token is required.")
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    try:
        properties = sorted({str(UUID(row["id"])) for row in _rows(opener, "properties", token, [])})
        # Dates outside the visible window are discarded below. Padding keeps
        # the first and last visible days even if the API treats an edge as exclusive.
        filters = [("start_date", (today - timedelta(days=1)).isoformat()),
                   ("end_date", (today + timedelta(days=WINDOW_DAYS)).isoformat()), ("status[]", "accepted")]
        reservations = []
        for start in range(0, len(properties), PAGE_SIZE):
            property_filter = [("properties[]", identity) for identity in properties[start:start + PAGE_SIZE]]
            for date_query in ("checkin", "checkout"):
                query = [*filters, *property_filter, ("date_query", date_query)]
                reservations.extend(_rows(opener, "reservations", token, query))
        return project_operations(today, reservations)
    except (OSError, HTTPException, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        raise GuestOperationsError("Hospitable guest operations could not be refreshed.") from None


def _label(value, limit):
    if not isinstance(value, str) or len(value) > 1024:
        return ""
    value = " ".join(value.split())
    if (not value or "@" in value or "://" in value
            or any(unicodedata.category(char).startswith("C") for char in value)):
        return ""
    return value[:limit].strip()


def _platform(value):
    return BOOKING_PLATFORMS.get(value.strip().casefold(), "") if isinstance(value, str) else ""


def _guest_label(resource, *, first_name_only=False):
    guest = next(iter(_resources(resource)), {})
    if first_name_only:
        value = guest.get("first_name")
    elif guest:
        parts = (_label(guest.get(key), GUEST_LABEL_LIMIT) for key in ("first_name", "last_name"))
        value = guest.get("full_name") or " ".join(part for part in parts if part) or guest.get("name")
    else:
        value = resource
    name = _label(value, GUEST_LABEL_LIMIT)
    return name if name and all(char.isalpha() or char in " .'-’" or unicodedata.category(char).startswith("M")
                                for char in name) else ""


def _resources(value):
    """Expanded resources can be a list, one record or a resource envelope."""
    if isinstance(value, dict) and "data" in value:
        value = value["data"]
    if isinstance(value, dict):
        value = [value]
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _listing_label(row, property_labels, platform):
    names = []
    for prop in _resources(row.get("properties")) or _resources(row.get("property")):
        identity = prop.get("id")
        preferred = property_labels.get(identity, "") if isinstance(identity, str) else ""
        names.append(preferred or _label(prop.get("name"), LISTING_LABEL_LIMIT))
    property_id = row.get("property_id")
    if not any(names) and isinstance(property_id, str):
        names.append(property_labels.get(property_id, ""))
    if not any(names):
        listings = _resources(row.get("listings")) or _resources(row.get("listing"))
        for listing in listings:
            channel = _platform(listing.get("platform"))
            if channel == platform and channel or listing.get("platform") is None and len(listings) == 1:
                names.append(_label(listing.get("name") or listing.get("title"), LISTING_LABEL_LIMIT))
    return _label(" / ".join(dict.fromkeys(name for name in names if name)), LISTING_LABEL_LIMIT)


def _offset_datetime(value):
    if isinstance(value, str) and 10 < len(value) <= 40:
        try:
            parsed = datetime.fromisoformat(value)
            if parsed.utcoffset() is not None:
                return parsed
        except ValueError:
            pass
    return None


def _detail_labels(row, property_labels, *, first_name_only=False):
    platform = _platform(row.get("platform"))
    return {"guest": _guest_label(row.get("guest"), first_name_only=first_name_only),
            "listing": _listing_label(row, property_labels, platform), "platform": platform}


def _message_private_labels(row, labels):
    guest = _resources(row.get("guest"))[:1]
    properties = (_resources(row.get("properties")) or _resources(row.get("property")))[:8]
    listings = (_resources(row.get("listings")) or _resources(row.get("listing")))[:8]
    primary = {labels["guest"], *labels["guest"].split(), *labels["listing"].split(" / ")} - {""}
    values = set()
    keys = ("id", "property_id", "listing_id", "reservation_code", "confirmation_code", "booking_code",
            "name", "title", "full_name", "first_name", "last_name", "email", "phone",
            "address", "street", "address1", "street_address")
    for entry in (row, *guest, *properties, *listings):
        for key in keys:
            value = entry.get(key)
            if isinstance(value, str) and 2 <= len(value.strip()) <= 256:
                values.add(value.strip())
    def longest_first(value):
        return -len(value), value.casefold(), value
    return tuple((sorted(primary, key=longest_first) + sorted(values - primary, key=longest_first))[:64])


def _host_stays(rows, property_labels, *, first_name_only=False):
    stays = {}
    for row in rows:
        stay = _accepted_stay(row, host_detail=True)
        if stay is None:
            continue
        identity, arrival, departure = stay
        detail = _detail_labels(row, property_labels, first_name_only=first_name_only)
        checkin = _offset_datetime(row.get("check_in"))
        checkout = _offset_datetime(row.get("check_out"))
        civil_clock = _offset_datetime(row.get("departure_date")) or _offset_datetime(row.get("arrival_date"))
        reduced = (arrival, departure, detail, checkin, checkout, civil_clock)
        if stays.setdefault(identity, reduced) != reduced:
            raise GuestOperationsError("Hospitable returned conflicting stay details.")
    return stays.values()


def _request_stays(opener, token, properties, start, end, field, *, extra=(), include="guest,properties,listings"):
    filters = [("start_date", start.isoformat()), ("end_date", end.isoformat()), ("status[]", "accepted"),
               ("date_query", field), ("include", include), *extra]
    for offset in range(0, len(properties), PAGE_SIZE):
        selected = [("properties[]", identity) for identity in properties[offset:offset + PAGE_SIZE]]
        yield from _rows(opener, "reservations", token, [*filters, *selected])


def _calendar_properties(row, property_labels):
    """Use provider property IDs for joins and discard them before display."""
    identities = set()
    resources = _resources(row.get("properties")) or _resources(row.get("property"))
    references = [item.get("id") for item in resources]
    if row.get("property_id") is not None:
        references.append(row["property_id"])
    for reference in references:
        if not isinstance(reference, str):
            raise GuestOperationsError("A booking calendar property could not be verified.")
        identity = str(UUID(reference))
        if identity not in property_labels:
            raise GuestOperationsError("A booking calendar property could not be verified.")
        identities.add(identity)
    if not identities:
        raise GuestOperationsError("A booking calendar property could not be verified.")
    return frozenset(identities)


def _calendar_cell(booked, arrivals, departures):
    if booked > 1:
        return "overlap"
    if arrivals and departures:
        return "turnover"
    if arrivals:
        return "arrival"
    if departures:
        return "departure"
    return "booked" if booked else "clear"


def _project_guest_calendar(today, property_labels, reservations):
    """Summarize returned confirmed bookings by property and property-local day."""
    days = tuple(today + timedelta(days=offset) for offset in range(GUEST_CALENDAR_DAYS))
    stays = {}
    for row in reservations:
        stay = _accepted_stay(row, host_detail=True)
        if stay is None:
            continue
        identity, arrival, departure = stay
        if arrival > days[-1] or departure < days[0]:
            continue
        properties = _calendar_properties(row, property_labels)
        detail = arrival, departure, properties
        if stays.setdefault(identity, detail) != detail:
            raise GuestOperationsError("Hospitable returned conflicting calendar booking details.")

    facts = {identity: [[0, 0, 0] for _ in days] for identity in property_labels}
    for arrival, departure, properties in stays.values():
        for identity in properties:
            for day, cell in zip(days, facts[identity]):
                cell[0] += arrival <= day < departure
                cell[1] += day == arrival
                cell[2] += day == departure

    order = sorted(property_labels, key=lambda identity: (property_labels[identity].casefold(),
                                                          property_labels[identity], identity))
    return [{"listing": property_labels[identity], "days": [_calendar_cell(*cell) for cell in facts[identity]]}
            for identity in order]


def _request_guest_calendar(opener, token, today, property_labels):
    if len(property_labels) > MAX_CALENDAR_LISTINGS or not all(property_labels.values()):
        raise GuestOperationsError("Hospitable calendar listing labels could not be verified.")
    # A checkout search includes existing stays that started before the grid.
    # Hospitable caps the future end date at three years, so stay within that
    # horizon across leap years and provider/property timezone boundaries.
    end = today + timedelta(days=GUEST_CALENDAR_CHECKOUT_LOOKAHEAD_DAYS)
    reservations = _request_stays(opener, token, sorted(property_labels), today - timedelta(days=1), end,
                                  "checkout", include="properties")
    return _project_guest_calendar(today, property_labels, reservations)


def _host_row_order(row):
    # Departure first helps the host see the rooms that need turning over.
    return row["date"], row.get("kind") == "arrival", row["listing"].casefold(), row["guest"].casefold(), row["platform"]


def _is_staying(arrival, departure, checkin, checkout, civil_clock, now):
    if checkin is not None and checkout is not None:
        return checkin <= now < checkout
    # Date-only records cannot establish a scheduled check-in or checkout on
    # the boundary day. Only show a full intervening day with a known offset.
    anchor = civil_clock or checkin or checkout
    return anchor is not None and arrival < now.astimezone(anchor.tzinfo).date() < departure


def _latest_guest_message(opener, token, identity, listed_at, now, message_summary,
                          message_text_summary=None, private_labels=()):
    # The thread endpoint does not expose sparse fields. Keep its bounded
    # response in memory and project only the latest verified inbound message.
    document = _get_page(opener, f"reservations/{identity}/messages", token, ())
    messages = document.get("data") if isinstance(document, dict) else None
    if not isinstance(messages, list) or not 0 < len(messages) <= MAX_THREAD_MESSAGES:
        raise GuestOperationsError("Hospitable thread history could not be verified.")
    latest = {}
    latest_body = None
    for message in messages:
        if not isinstance(message, dict) or message.get("reservation_id") != identity:
            raise GuestOperationsError("Hospitable returned a message for an unknown reservation.")
        side = message.get("sender_type")
        created = _offset_datetime(message.get("created_at"))
        if side not in ("guest", "host") or created is None or created > now:
            raise GuestOperationsError("Hospitable message direction or date could not be verified.")
        if side not in latest or created > latest[side]:
            latest[side] = created
            if side == "guest":
                latest_body = message.get("body")
        elif side == "guest" and created == latest[side] and message.get("body") != latest_body:
            latest_body = None
    if max(latest.values()) < listed_at:
        raise GuestOperationsError("Hospitable thread history did not include its latest message.")
    guest = latest.get("guest")
    host = latest.get("host")
    if guest is None or (host is not None and guest <= host):
        return None
    brief = None
    if latest_body:
        from .guest_message_brief import message_brief, message_facts, message_resolution, operational_brief

        if message_resolution(latest_body):
            return None
        facts = message_facts(latest_body)
        if message_text_summary is not None:
            brief = message_brief(message_text_summary(latest_body, private_labels))
            # Don't let a polite sign-off make a reported outage or a
            # specific unresolved question disappear from the action count.
            if (brief and brief["action"] in {"notice", "review"} and facts
                    and facts[0]["action"] in {"reply", "investigate"} and facts[0]["topic"] != "question"):
                brief = None
        if brief is None and facts:
            # Text requests already had their chance to use the budget.
            selected = message_summary(facts) if message_text_summary is None and message_summary is not None else facts[0]
            brief = message_brief(selected)
        brief = operational_brief(latest_body, brief)
    return guest, brief


def _pending_messages(opener, token, today, now, property_labels, message_summary, message_text_summary=None):
    since = now - timedelta(days=MESSAGE_LOOKBACK_DAYS)
    recent_parameter = (("last_message_at", since.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")),)
    rows = _request_stays(opener, token, sorted(property_labels), today - timedelta(days=MESSAGE_LOOKBACK_DAYS + 1),
                          today + timedelta(days=HOST_STAY_LOOKAHEAD_DAYS + 1), "checkout", extra=recent_parameter)
    candidates = {}
    for row in rows:
        listed_at = _offset_datetime(row.get("last_message_at"))
        if listed_at is None or not since <= listed_at <= now:
            continue
        stay = _accepted_stay(row, host_detail=True)
        if stay is None:
            continue
        try:
            identity = str(UUID(stay[0]))
        except ValueError:
            continue
        labels = _detail_labels(row, property_labels)
        if identity in candidates and listed_at <= candidates[identity][0]:
            continue
        private_labels = _message_private_labels(row, labels) if message_text_summary is not None else ()
        candidates[identity] = (listed_at, labels, private_labels)
    pending = []
    unavailable = False
    recent = sorted(candidates.items(), key=lambda item: (item[1][0], item[0]), reverse=True)
    for identity, (listed_at, labels, private_labels) in recent[:MAX_MESSAGE_THREADS]:
        try:
            message = _latest_guest_message(opener, token, identity, listed_at, now, message_summary,
                                            message_text_summary, private_labels)
        except _PROVIDER_ERRORS:
            unavailable = True
            continue
        if message is not None:
            created, brief = message
            day = created.astimezone(now.tzinfo).date().isoformat()
            row = {"date": day, "kind": "pending", **labels}
            if brief is not None:
                row["message_brief"] = brief
            pending.append(row)
    if unavailable and not pending:
        raise GuestOperationsError("Hospitable message status could not be verified.")
    return pending


def fetch_host_operations(token, today, *, now=None, message_summary=None, message_text_summary=None,
                          include_calendar=False):
    """Read two days of turns and active short stays for the private TV.

    Movement and active-stay results are independent. A provider failure or
    result above the display ceiling omits its section rather than claiming
    that a truncated or unavailable list is complete.
    """
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        raise GuestOperationsError("A valid Hospitable read-only token is required.")
    now = now if now is not None else datetime.now(timezone.utc)
    if now.utcoffset() is None:
        raise GuestOperationsError("Host operations need a timezone-aware clock.")
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    try:
        property_labels = {str(UUID(row["id"])): _label(row.get("name"), LISTING_LABEL_LIMIT)
                           for row in _rows(opener, "properties", token, [])}
    except _PROVIDER_ERRORS:
        raise GuestOperationsError("Hospitable properties could not be refreshed.") from None

    properties = sorted(property_labels)
    sections = {}
    window_start = today - timedelta(days=1)
    window_end = today + timedelta(days=HOST_MOVEMENT_DAYS)
    try:
        checkins = _request_stays(opener, token, properties, window_start, window_end, "checkin")
        checkouts = _request_stays(opener, token, properties, window_start, window_end, "checkout")
        stays = _host_stays(chain(checkins, checkouts), property_labels)
        movements = [{"date": day.isoformat(), "kind": kind, **detail}
                     for arrival, departure, detail, _, _, _ in stays
                     for day, kind in ((arrival, "arrival"), (departure, "departure"))
                     if today <= day < window_end]
        if len(movements) <= HOST_MAX_ROWS:
            sections["guest_ops"] = sorted(movements, key=_host_row_order)
    except _PROVIDER_ERRORS:
        pass

    try:
        checkouts = _request_stays(opener, token, properties, window_start,
                                   today + timedelta(days=MAX_CURRENT_STAY_NIGHTS + 1), "checkout")
        stays = _host_stays(checkouts, property_labels, first_name_only=True)
        staying = [{"date": departure.isoformat(), **detail}
                   for arrival, departure, detail, checkin, checkout, civil_clock in stays
                   if (departure - arrival).days <= MAX_CURRENT_STAY_NIGHTS
                   and _is_staying(arrival, departure, checkin, checkout, civil_clock, now)]
        if len(staying) <= HOST_MAX_ROWS:
            sections["guest_staying"] = sorted(staying, key=_host_row_order)
    except _PROVIDER_ERRORS:
        pass

    try:
        sections["guest_messages"] = _pending_messages(opener, token, today, now, property_labels, message_summary,
                                                       message_text_summary)
    except _PROVIDER_ERRORS:
        pass

    if include_calendar:
        try:
            sections["guest_calendar"] = _request_guest_calendar(opener, token, today, property_labels)
        except _PROVIDER_ERRORS:
            pass

    if not sections:
        raise GuestOperationsError("Hospitable guest operations could not be refreshed.")
    return sections
