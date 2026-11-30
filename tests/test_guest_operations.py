from datetime import date, datetime, timedelta, timezone
import io
import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from flightwall.guest_operations import GuestOperationsError, fetch_host_operations, fetch_operations, project_operations


TODAY = date(2026, 10, 31)
LISTING = "00000000-0000-4000-8000-000000000001"


def stay(identifier, arrival, departure, **extra):
    return {"id": identifier, "arrival_date": arrival, "departure_date": departure,
            "reservation_status": {"current": {"category": "accepted"}}, **extra}


def page(rows, current=1, last=1):
    return io.BytesIO(json.dumps({"data": rows, "meta": {"current_page": current, "last_page": last},
                                  "links": {"next": "https://untrusted.invalid/"}}).encode())


class GuestOperationsTests(unittest.TestCase):
    def test_keeps_local_dates_and_deduplicates_without_guest_fields(self):
        guest = stay("stay-1", "2026-10-31T23:30:00-05:00", "2026-11-01T11:00:00-06:00",
                     guests={"name": "not retained"}, notes="never displayed")
        prior = stay("stay-2", "2026-10-20", "2026-10-31")
        final = stay("stay-3", "2026-11-03", "2026-11-04")
        owner = stay("owner", "2026-11-01", "2026-11-02", stay_type="owner_stay")
        canceled = stay("canceled", "2026-11-01", "2026-11-02", status="cancelled")
        self.assertEqual(project_operations(TODAY, [guest, guest, prior, final, owner, canceled]), [
            {"date": "2026-10-31", "arrivals": 1, "departures": 1},
            {"date": "2026-11-01", "arrivals": 0, "departures": 1},
            {"date": "2026-11-02", "arrivals": 0, "departures": 0},
            {"date": "2026-11-03", "arrivals": 1, "departures": 0},
        ])

    def test_fixed_endpoint_filters_and_explicit_pagination(self):
        guests = stay("stay-1", "2026-10-31", "2026-11-03")
        with patch("flightwall.guest_operations.build_opener") as build:
            opener = build.return_value
            opener.open.side_effect = [page([{"id": LISTING}]), page([guests], last=2),
                                       page([], current=2, last=2), page([guests])]
            days = fetch_operations("fixture-token", TODAY)
        requests = [call.args[0] for call in opener.open.call_args_list]
        self.assertEqual([urlsplit(r.full_url).path for r in requests],
                         ["/v2/properties", "/v2/reservations", "/v2/reservations", "/v2/reservations"])
        self.assertTrue(all(urlsplit(r.full_url).netloc == "public.api.hospitable.com" for r in requests))
        self.assertTrue(all(r.get_header("Authorization") == "Bearer fixture-token" for r in requests))
        queries = [parse_qs(urlsplit(r.full_url).query) for r in requests[1:]]
        self.assertEqual([q["date_query"] for q in queries], [["checkin"], ["checkin"], ["checkout"]])
        self.assertEqual([q["page"] for q in queries], [["1"], ["2"], ["1"]])
        for query in queries:
            self.assertNotIn("include", query)
            self.assertEqual(query["properties[]"], [LISTING])
            self.assertEqual(query["status[]"], ["accepted"])
            self.assertEqual(query["start_date"], ["2026-10-30"])
            self.assertEqual(query["end_date"], ["2026-11-04"])
        self.assertEqual(days[0]["arrivals"], 1)
        self.assertEqual(days[-1]["departures"], 1)

    def test_fails_closed_and_hides_provider_errors(self):
        with patch("flightwall.guest_operations.build_opener") as build:
            opener = build.return_value
            with self.assertRaises(GuestOperationsError):
                fetch_operations("fixture-token\nsecret", TODAY)
            opener.open.assert_not_called()
            opener.open.side_effect = OSError("Never show this response detail")
            with self.assertRaisesRegex(GuestOperationsError, "could not be refreshed"):
                fetch_operations("fixture-token", TODAY)
            opener.open.side_effect = [page([], last=5)]
            with self.assertRaises(GuestOperationsError):
                fetch_operations("fixture-token", TODAY)
        with self.assertRaises(GuestOperationsError):
            project_operations(TODAY, [stay("first", "unknown", "2026-11-02")])

    def test_conflicting_duplicate_does_not_display_a_false_summary(self):
        a = stay("stay-1", "2026-10-31", "2026-11-01")
        b = stay("stay-1", "2026-10-31", "2026-11-02")
        with self.assertRaises(GuestOperationsError):
            project_operations(TODAY, [a, b])

    def test_host_operations_uses_local_dates_windows_and_narrow_fields(self):
        now = datetime(2026, 11, 1, 4, tzinfo=timezone.utc)
        in_house = stay("stay-in", "2026-10-31", "2026-11-01",
                        check_in="2026-10-31T16:00:00-05:00", check_out="2026-11-01T10:00:00-06:00",
                        guest={"first_name": "Ada", "last_name": "Example", "email": "private@example.com"},
                        properties={"data": [{"id": LISTING, "name": "Channel listing title"}]},
                        platform="homeaway", phone="not retained", platform_id="booking code")
        future = stay("stay-next", "2026-11-01", "2026-11-04",
                      check_in="2026-11-01T16:00:00-06:00", check_out="2026-11-04T09:00:00-06:00",
                      platform="airbnb", listings=[{"title": "Wrong listing", "platform": "booking"},
                                                  {"title": "Treehouse", "platform": "airbnb"}])
        departed = stay("stay-out", "2026-10-29", "2026-10-31",
                        check_in="2026-10-29T16:00:00-05:00", check_out="2026-10-31T10:00:00-05:00",
                        guest={"first_name": "Guest", "last_name": "example@private.invalid"},
                        listing={"name": "1B", "platform": "direct"}, platform="direct")
        owner = stay("owner-stay", "2026-10-31", "2026-11-02", owner_stay=True)
        canceled = stay("cancelled-stay", "2026-10-31", "2026-11-01", status="cancelled")
        distant = stay("distant", "2026-11-02", "2026-11-04",
                       check_in="2026-11-02T16:00:00-06:00", check_out="2026-11-04T10:00:00-06:00")
        with patch("flightwall.guest_operations.build_opener") as build:
            opener = build.return_value
            opener.open.side_effect = [
                page([{"id": LISTING, "name": "1A"}]),
                page([in_house, future, distant]),
                page([departed, in_house, owner, canceled]),
                page([in_house, future, distant, departed]),
                page([]),
            ]
            result = fetch_host_operations("fixture-token", TODAY, now=now)
        guest = {"guest": "Ada Example", "listing": "1A", "platform": "vrbo"}
        self.assertEqual(result, {
            "guest_ops": [
                {"date": "2026-10-31", "kind": "departure", "guest": "Guest", "listing": "1B", "platform": "direct"},
                {"date": "2026-10-31", "kind": "arrival", **guest},
                {"date": "2026-11-01", "kind": "departure", **guest},
                {"date": "2026-11-01", "kind": "arrival", "guest": "", "listing": "Treehouse", "platform": "airbnb"},
            ],
            "guest_staying": [{"date": "2026-11-01", **(guest | {"guest": "Ada"})}],
            "guest_messages": [],
        })
        requests = [call.args[0] for call in opener.open.call_args_list]
        self.assertEqual([urlsplit(request.full_url).path for request in requests],
                         ["/v2/properties", "/v2/reservations", "/v2/reservations", "/v2/reservations",
                          "/v2/reservations"])
        for request in requests[1:]:
            query = parse_qs(urlsplit(request.full_url).query)
            self.assertEqual(query["include"], ["guest,properties,listings"])
            self.assertEqual(query["properties[]"], [LISTING])
            self.assertEqual(query["status[]"], ["accepted"])

    def test_current_stays_respects_local_night_limit_and_keeps_long_stay_checkout(self):
        now = datetime(2026, 11, 1, 3, tzinfo=timezone.utc)
        short = stay("14-nights", "2026-10-18", "2026-11-01",
                     check_in="2026-10-18T08:00:00-05:00", check_out="2026-11-01T11:00:00-06:00",
                     guest={"first_name": "Ada", "last_name": "Example"})
        long = stay("15-nights", "2026-10-17", "2026-11-01",
                    check_in="2026-10-17T16:00:00-05:00", check_out="2026-11-01T11:00:00-06:00",
                    guest={"first_name": "Casey"})
        with patch("flightwall.guest_operations.build_opener") as build:
            opener = build.return_value
            opener.open.side_effect = [page([{"id": LISTING}]), page([]), page([short, long]),
                                       page([long], last=2), page([short], current=2, last=2), page([])]
            result = fetch_host_operations("fixture-token", TODAY, now=now)
        self.assertEqual([row["guest"] for row in result["guest_staying"]], ["Ada"])
        self.assertEqual([(row["kind"], row["guest"]) for row in result["guest_ops"]],
                         [("departure", "Ada Example"), ("departure", "Casey")])
        stay_queries = [parse_qs(urlsplit(call.args[0].full_url).query) for call in opener.open.call_args_list[3:5]]
        self.assertEqual([query["page"] for query in stay_queries], [["1"], ["2"]])
        self.assertEqual([query["end_date"] for query in stay_queries], [["2026-11-15"], ["2026-11-15"]])

    def test_host_operations_omits_only_unavailable_or_overflowing_section(self):
        overflow = [stay(f"fixture-{idx}", "2026-10-31", "2026-11-01") for idx in range(65)]
        now = datetime(2026, 10, 31, 23, tzinfo=timezone.utc)
        with patch("flightwall.guest_operations.build_opener") as build:
            opener = build.return_value
            opener.open.side_effect = [page([{"id": LISTING}]), page(overflow), page([]), page([]),
                                       page([], last=5)]
            self.assertEqual(fetch_host_operations("fixture-token", TODAY, now=now), {"guest_staying": []})
            opener.open.side_effect = [page([{"id": LISTING}]), page([]), page([]), page([], last=5),
                                       page([], last=5)]
            self.assertEqual(fetch_host_operations("fixture-token", TODAY, now=now), {"guest_ops": []})

    def test_host_calendar_covers_overlapping_stays_and_all_named_properties(self):
        now = datetime(2026, 10, 31, 23, tzinfo=timezone.utc)
        bridge_listing = "00000000-0000-4000-8000-000000000002"
        empty_listing = "00000000-0000-4000-8000-000000000003"
        properties = [{"id": empty_listing, "name": "Empty Cottage"},
                      {"id": bridge_listing, "name": "Bridge Cottage"},
                      {"id": LISTING, "name": "Aster Cottage"}]
        checkout = stay("checkout-private", "2026-10-29", "2026-10-31", property_id=LISTING)
        checkin = stay("checkin-private", "2026-10-31T23:30:00-05:00", "2026-11-02T11:00:00-06:00",
                       properties={"data": [{"id": LISTING}]}, guest={"full_name": "Private name"},
                       notes="Private access information")
        later = stay("overlap-private", "2026-11-01", "2026-11-03", property_id=LISTING)
        bridge = stay("bridge-private", "2026-08-01", (TODAY + timedelta(days=900)).isoformat(),
                      property_id=bridge_listing)
        last = stay("last-private", "2026-11-06", "2026-11-08", property_id=LISTING)
        cancelled = stay("cancelled-private", "2026-11-01", "2026-11-07",
                         property_id=empty_listing, status="cancelled")
        owner = stay("owner-private", "2026-11-01", "2026-11-07", property_id=empty_listing, owner_stay=True)
        without_property = stay("distant-private", "2026-11-10", "2026-11-11")
        with patch("flightwall.guest_operations.build_opener") as build:
            opener = build.return_value
            opener.open.side_effect = [page(properties), page([]), page([]), page([]), page([]),
                                       page([checkout, checkin, bridge, cancelled], last=2),
                                       page([checkin, later, last, owner, without_property], current=2, last=2)]
            result = fetch_host_operations("fixture-token", TODAY, now=now, include_calendar=True)
        self.assertEqual(result["guest_calendar"], [
            {"listing": "Aster Cottage", "days": ["turnover", "overlap", "departure", "departure",
                                                "clear", "clear", "arrival"]},
            {"listing": "Bridge Cottage", "days": ["booked"] * 7},
            {"listing": "Empty Cottage", "days": ["clear"] * 7},
        ])
        queries = [parse_qs(urlsplit(call.args[0].full_url).query) for call in opener.open.call_args_list[-2:]]
        self.assertEqual([query["page"] for query in queries], [["1"], ["2"]])
        for query in queries:
            self.assertEqual(query["date_query"], ["checkout"])
            self.assertEqual(query["start_date"], ["2026-10-30"])
            self.assertEqual(query["end_date"], [(TODAY + timedelta(days=1094)).isoformat()])
            self.assertEqual(query["include"], ["properties"])
            self.assertEqual(query["properties[]"], [LISTING, bridge_listing, empty_listing])

    def test_host_calendar_fails_closed_without_hiding_other_sections(self):
        now = datetime(2026, 10, 31, 23, tzinfo=timezone.utc)
        invalid = [stay("unresolved", "2026-10-31", "2026-11-01", property_id=4)]
        conflict = [stay("conflict", "2026-10-31", "2026-11-01", property_id=LISTING),
                    stay("conflict", "2026-10-31", "2026-11-02", property_id=LISTING)]
        for tail in (page(invalid), page(conflict), page([], last=5), OSError("provider refused the range")):
            with self.subTest(tail=tail), patch("flightwall.guest_operations.build_opener") as build:
                build.return_value.open.side_effect = [page([{"id": LISTING, "name": "Aster"}]),
                                                       page([]), page([]), page([]), page([]), tail]
                result = fetch_host_operations("fixture-token", TODAY, now=now, include_calendar=True)
                self.assertEqual(result, {"guest_ops": [], "guest_staying": [], "guest_messages": []})

    def test_host_messages_project_only_recent_valid_latest_guest_rows(self):
        now = datetime(2026, 10, 31, 23, tzinfo=timezone.utc)
        ids = [f"10000000-0000-4000-8000-{i:012}" for i in range(10)]
        candidates = [
            stay(identity, "2026-10-31", "2026-11-01", status="booking",
                 last_message_at=f"2026-10-31T21:{i:02}:00Z", platform="homeaway",
                 guest={"full_name": "Ada Example", "phone": "unnecessary"},
                 properties=[{"id": LISTING, "name": "Public listing title"}])
            for i, identity in enumerate(ids)
        ]

        def reply(i, sides):
            return io.BytesIO(json.dumps({"data": [
                {"reservation_id": ids[i], "sender_type": side, "created_at": stamp,
                 "body": "This fixture must never appear in output.", "attachments": [{"url": "https://contact.invalid/"}]}
                for side, stamp in sides
            ]}).encode())

        with patch("flightwall.guest_operations.build_opener") as build:
            opener = build.return_value
            opener.open.side_effect = [
                page([{"id": LISTING, "name": "1C"}]), page([]), page([]), page([]), page(candidates),
                reply(9, [("guest", "2026-10-31T21:08:00Z"), ("host", "2026-10-31T21:09:00Z")]),
                reply(8, [("guest", "2026-10-31T21:08:00Z"), ("host", "2026-10-31T21:02:00Z")]),
                reply(0, [("guest", "2026-10-31T21:10:00Z")]),  # wrong reservation
                reply(6, [("guest", "2026-10-31T21:02:00Z")]),  # incomplete history
                reply(5, [("other", "2026-10-31T21:05:00Z")]),  # unknown direction
                reply(4, [("host", "2026-10-31T21:05:00Z"), ("guest", "2026-10-31T21:04:00Z")]),
                reply(3, [("host", "2026-10-31T21:05:00Z"), ("guest", "2026-10-31T21:04:00Z")]),
                reply(2, [("host", "2026-10-31T21:05:00Z"), ("guest", "2026-10-31T21:04:00Z")]),
            ]
            result = fetch_host_operations("fixture-token", TODAY, now=now)
        self.assertEqual(result, {"guest_ops": [], "guest_staying": [], "guest_messages": [
            {"date": "2026-10-31", "kind": "pending", "guest": "Ada Example", "listing": "1C", "platform": "vrbo"}
        ]})
        requests = [call.args[0] for call in opener.open.call_args_list]
        self.assertEqual(parse_qs(urlsplit(requests[4].full_url).query)["last_message_at"],
                         ["2026-10-24 23:00:00"])
        self.assertEqual([urlsplit(request.full_url).path for request in requests[5:]],
                         [f"/v2/reservations/{identity}/messages" for identity in reversed(ids[2:])])
