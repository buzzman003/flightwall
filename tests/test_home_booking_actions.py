from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest

from flightwall import home_booking_actions as actions
from flightwall.guest_operations import GuestOperationsError


NOW = datetime(2026, 12, 1, 18, tzinfo=timezone.utc)


def reservation(number, subtype, **extra):
    return {
        "id": str(UUID(int=number)), "platform": "direct", "status": "pending",
        "reservation_status": {"current": {"category": "request", "sub_category": subtype}},
        "note": "private booking details", "booking_date": None,
    } | extra


def test_bookings_use_verified_current_types_and_project_only_counts():
    review = reservation(1, "awaiting approval")
    rows = [
        review, dict(review), reservation(2, "pending verification"),
        reservation(3, "request_for_payment"), reservation(4, "unknown subtype"),
        reservation(5, "pending", platform="airbnb"), reservation(6, "pending", owner_stay=True),
        reservation(7, "pending", status="accepted"), reservation(8, "pending", status="expired"),
        reservation(9, None, reservation_status=None),
    ]
    assert actions.project_direct_booking_actions(rows) == (1, 1)
    assert actions.project_direct_booking_actions([]) == (0, 0)


def test_conflicting_pages_and_unverified_identity_fail_without_private_payload():
    with pytest.raises(GuestOperationsError, match="inconsistent Direct booking statuses"):
        actions.project_direct_booking_actions([reservation(1, "pending"), reservation(1, "pending", status="accepted")])
    with pytest.raises(GuestOperationsError, match="request could not be verified"):
        actions.project_direct_booking_actions([reservation(2, "pending", id="private identifier")])


def test_fetch_checks_future_checkin_to_find_unbooked_requests(monkeypatch):
    property_id = str(UUID(int=12))
    calls = []

    def rows(opener, path, token, query):
        calls.append((path, dict(query)))
        if path == "properties":
            return [{"id": property_id}]
        return [reservation(1, "pending verification")]

    monkeypatch.setattr(actions, "_rows", rows)
    assert actions.fetch_direct_booking_actions("example-token", NOW) == (0, 1)
    assert calls[0] == ("properties", {})
    assert calls[1] == ("reservations", {
        "start_date": "2026-11-30", "end_date": "2029-11-29", "date_query": "checkin",
        "status[]": "request", "platforms[]": "direct", "properties[]": property_id,
    })
    with pytest.raises(GuestOperationsError, match="read-only token"):
        actions.fetch_direct_booking_actions("\n", NOW)


def test_private_worker_throttles_expires_and_clears_on_status_or_token_change(tmp_path, monkeypatch):
    source = actions.DirectBookingActions(tmp_path)
    credential = tmp_path / "hospitable.key"
    assert source.snapshot(NOW) is None
    credential.write_text("test-read-only-token\n", encoding="utf-8")
    outputs = iter([(1, 2), (0, 0), GuestOperationsError("Failed"), (0, 1)])
    calls = []

    def fetch(token, now):
        calls.append(now)
        value = next(outputs)
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(actions, "fetch_direct_booking_actions", fetch)
    source.refresh(NOW)
    assert source.snapshot(NOW) == {"review_count": 1, "verification_count": 2,
                                    "expires_at": "2026-12-01T18:10:00+00:00"}
    assert source.snapshot(NOW - timedelta(seconds=1)) is None
    assert source.snapshot(NOW + actions.RESULT_LIFETIME) is None
    source.refresh(NOW + actions.REFRESH_INTERVAL - timedelta(seconds=1))
    assert len(calls) == 1
    source.refresh(NOW + actions.REFRESH_INTERVAL)
    assert source.snapshot(NOW + actions.REFRESH_INTERVAL)["review_count"] == 0
    later = NOW + 2 * actions.REFRESH_INTERVAL
    source.refresh(later)
    assert source.snapshot(later) is None
    credential.write_text("new-read-only-token\n", encoding="utf-8")
    source.refresh(later)
    assert source.snapshot(later)["verification_count"] == 1
    credential.unlink()
    assert source.snapshot(later) is None
