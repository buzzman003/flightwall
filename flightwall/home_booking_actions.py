"""Keep a short-lived aggregate of Direct booking requests for the private TV."""

from datetime import timedelta, timezone
from hashlib import sha256
from pathlib import Path
from threading import Lock
from urllib.request import ProxyHandler, build_opener
from uuid import UUID

from .guest_operations import (
    GUEST_CALENDAR_CHECKOUT_LOOKAHEAD_DAYS, PAGE_SIZE, GuestOperationsError,
    _NoRedirect, _PROVIDER_ERRORS, _TOKEN, _rows,
)


REFRESH_INTERVAL = timedelta(minutes=5)
RESULT_LIFETIME = timedelta(minutes=10)
_APPROVAL_REQUESTS = {"pending", "awaiting_approval", "reservation_request"}
_PENDING_VERIFICATION = "pending_verification"
_NONTERMINAL = _APPROVAL_REQUESTS | {_PENDING_VERIFICATION, "booking"}


def _status(value):
    return "_".join(value.strip().casefold().split()) if isinstance(value, str) and len(value) <= 64 else ""


def _request_kind(row):
    if row.get("platform") != "direct" or row.get("owner_stay") or row.get("stay_type") not in (None, "guest_stay"):
        return None
    status = row.get("reservation_status")
    current = status.get("current") if isinstance(status, dict) else None
    category = _status(current.get("category")) if isinstance(current, dict) else ""
    subtype = _status(current.get("sub_category")) if isinstance(current, dict) else ""
    legacy = _status(row.get("status"))
    if (category and category != "request") or (legacy and legacy not in _NONTERMINAL):
        return None
    if subtype == _PENDING_VERIFICATION or (not subtype and legacy == _PENDING_VERIFICATION):
        return "verification"
    if subtype in _APPROVAL_REQUESTS or (not subtype and legacy in {"awaiting_approval", "reservation_request"}):
        return "review"
    # A generic legacy pending value can mean that a guest must pay a quote.
    return None


def project_direct_booking_actions(reservations):
    """Deduplicate provider reservations and then discard all identifying data."""
    statuses = {}
    for row in reservations:
        kind = _request_kind(row)
        identity = row.get("id")
        try:
            identity = str(UUID(identity)) if isinstance(identity, str) and len(identity) <= 40 else None
        except ValueError:
            identity = None
        if identity is None:
            if kind:
                raise GuestOperationsError("A Direct booking request could not be verified.")
            continue
        if statuses.setdefault(identity, kind) != kind:
            raise GuestOperationsError("Hospitable returned inconsistent Direct booking statuses.")
    return sum(kind == "review" for kind in statuses.values()), sum(kind == "verification" for kind in statuses.values())


def fetch_direct_booking_actions(token, now):
    """Read only Direct request classes using Hospitable's fixed API origin."""
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        raise GuestOperationsError("A valid Hospitable read-only token is required.")
    if now.utcoffset() is None:
        raise GuestOperationsError("Direct booking actions need a timezone-aware clock.")
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    today = now.date()
    # Pending requests can have a null booking_date. Filter on check-in so
    # a request for a future stay can surface as soon as it needs review.
    filters = [
        ("start_date", (today - timedelta(days=1)).isoformat()),
        ("end_date", (today + timedelta(days=GUEST_CALENDAR_CHECKOUT_LOOKAHEAD_DAYS)).isoformat()),
        ("date_query", "checkin"), ("status[]", "request"), ("platforms[]", "direct"),
    ]
    try:
        properties = sorted({str(UUID(row["id"])) for row in _rows(opener, "properties", token, [])})
        reservations = (
            row
            for start in range(0, len(properties), PAGE_SIZE)
            for row in _rows(opener, "reservations", token, [
                *filters, *(("properties[]", key) for key in properties[start:start + PAGE_SIZE]),
            ])
        )
        return project_direct_booking_actions(reservations)
    except _PROVIDER_ERRORS:
        raise GuestOperationsError("Hospitable Direct booking requests could not be refreshed.") from None


class DirectBookingActions:
    """Refresh in the authorized host worker and expose counts only, in memory."""

    def __init__(self, data_dir):
        self._token_path = Path(data_dir) / "hospitable.key"
        self._refresh_lock = Lock()
        self._attempt = None
        self._result = None

    def _token(self):
        try:
            with self._token_path.open(encoding="utf-8") as source:
                token = source.read(4097).strip()
            return token if _TOKEN.fullmatch(token) else None
        except (OSError, UnicodeError):
            return None

    @staticmethod
    def _binding(token):
        return sha256(token.encode("ascii")).digest() if token else None

    def refresh(self, now):
        if not self._refresh_lock.acquire(blocking=False):
            return
        try:
            token = self._token()
            binding = self._binding(token)
            if not binding:
                self._attempt = self._result = None
                return
            if self._attempt:
                previous, attempted_at = self._attempt
                if binding == previous and timedelta(0) <= now - attempted_at < REFRESH_INTERVAL:
                    return
            self._attempt = binding, now
            try:
                review, verification = fetch_direct_booking_actions(token, now)
            except GuestOperationsError:
                self._result = None
            else:
                self._result = binding, now, review, verification
        finally:
            self._refresh_lock.release()

    def snapshot(self, now):
        result = self._result
        if result:
            binding, checked, review, verification = result
            if timedelta(0) <= now - checked < RESULT_LIFETIME and binding == self._binding(self._token()):
                return {"review_count": review, "verification_count": verification,
                        "expires_at": (checked + RESULT_LIFETIME).astimezone(timezone.utc).isoformat()}
        return None
