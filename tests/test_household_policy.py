"""Privacy and flight priority are policy decisions, independent of the TV."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest

from flightwall.config import DEFAULTS
from flightwall.household_policy import build_rotation, card_visible, filter_personal_items, household_context


NOW = datetime(2026, 10, 22, 18, 0, tzinfo=timezone.utc)


def person(state):
    return {"state": state, "stale": False}


def status_fixture():
    return {"presence": {"chris": person("away"), "lisa": person("home")}, "kids": person("away"),
            "snapshot": {"demo": False, "flights": []}, "personal_items": [], "on_duty": False}


def config_fixture():
    return {"rotation_seconds": 15, "lisa_private_enabled": True, "guest_mode": False,
            "kids_filter_enabled": True, "personal_enabled": True,
            "messages_enabled": True, "inspiration_enabled": True, "health_enabled": True}


def card_fixture(**extra):
    return {"id": "fictional-card", "title": "Fictional card for testing", "body": "Test metadata only.",
            "source": "Example source", "source_url": "https://example.org/article",
            "published_at": (NOW - timedelta(days=1)).isoformat(), "observed_at": NOW.isoformat(), **extra}


def assert_photos_keep_blocks_together(deck, *blocks):
    from flightwall.display import COUPLE_PHOTOS, _featured_photos

    photo = {"view": COUPLE_PHOTOS, "key": COUPLE_PHOTOS}
    focus = {"mode": "more", "until": (NOW + timedelta(hours=1)).isoformat()}
    boosted = _featured_photos([*deck, photo], focus, NOW)
    assert [row for row in boosted if row["view"] != COUPLE_PHOTOS] == deck
    assert sum(row["view"] == COUPLE_PHOTOS for row in boosted) > 1
    keys = [row["key"] for row in boosted]
    assert len(set(keys)) == len(keys)
    for block in blocks:
        first = keys.index(block[0])
        assert keys[first:first + len(block)] == block


def test_host_news_and_family_pages_stay_in_order_for_both_agenda_days():
    config = DEFAULTS | {"demo": False, "timezone": "America/Chicago", "presence_enabled": True,
                         "home_briefing_enabled": True, "guest_ops_enabled": True,
                         "guest_ops_details_enabled": True, "guest_ops_summary_enabled": True,
                         "kids_filter_enabled": True, "dinner_options_enabled": True}
    now_iso = NOW.isoformat()
    today = NOW.date().isoformat()
    tomorrow = (NOW.date() + timedelta(days=1)).isoformat()
    detail = {"detail": True, "day": today, "synced": now_iso}
    briefing = {
        "headlines": {"synced": now_iso, "rows": [
            {"date": today, "title": f"Headline {i}", "source": "Test News"} for i in range(3)]},
        "events": {"synced": now_iso, "rows": [
            {"date": tomorrow, "title": f"Concert {i}", "source": "City Events"} for i in range(7)]},
        "guest_ops": detail | {"rows": [
            {"date": tomorrow, "kind": "arrival", "listing": f"Unit {i}"} for i in range(5)]},
        "guest_staying": detail | {"rows": [
            {"date": tomorrow, "guest": f"Guest {i}", "listing": f"Unit {i}"} for i in range(5)]},
        "guest_messages": detail | {"rows": [
            {"date": today, "kind": "pending", "guest": f"Guest {i}"} for i in range(5)]},
    }
    status = status_fixture() | {"backend_available": True, "home_briefing": briefing,
                                "presence": {"chris": person("home") | {"last_seen": now_iso}}}
    status["kids"] = person("home") | {"last_sync": now_iso, "until": (NOW + timedelta(hours=2)).isoformat()}
    status["flight_watches"] = [{"id": "incoming"}]
    status["personal_items"] = [{"kind": "appointment", "start": now_iso,
                                 "end": (NOW + timedelta(hours=1)).isoformat()}]
    status["dinner_today_selected"] = False
    status["dinner_options"] = {
        "status": "ready", "date": today, "generation": "a" * 24, "generated_at": now_iso,
        "options": [{"number": i, "title": f"Meal {i}", "minutes": 25} for i in range(1, 5)],
        "extras": [{"number": 5, "title": "Favorite", "minutes": 15}],
    }
    host = ["guest_summary", "guest_ops:0", "guest_ops:1", "guest_staying:0",
            "guest_staying:1", "guest_messages:0", "guest_messages:1", "guest_messages:2"]

    for offset in (0, 1):
        start = NOW + timedelta(hours=1, days=offset)
        status["custody_outlook"] = {
            "stale": False, "last_sync": now_iso, "activity_last_sync": now_iso,
            "activity_dates": [today, tomorrow], "days": [{"date": today}],
            "activities": [{"title": f"Activity {i}", "start": start.isoformat(),
                            "end": (start + timedelta(hours=1)).isoformat()} for i in range(7)],
        }
        deck = build_rotation(status, config, NOW)
        keys = [entry["key"] for entry in deck]
        first_host = keys.index(host[0])
        news = ["home_headlines:0", "home_headlines:1", "home_events", "home_events:1"]
        family = ["custody_outlook", "today_activities:0", "today_activities:1",
                  "personal:dinner-pending", "dinner_options", "dinner_options:extras"]
        expected = host + news + family
        assert keys[first_host:first_host + len(expected)] == expected
        assert keys.index("flight_watch:incoming") > keys.index(family[-1])
        assert keys.index("personal:0") > keys.index(family[-1])
        assert_photos_keep_blocks_together(deck, news, family)

    # The static-card timeout hides calendar and hosting pages without hiding the menu.
    expired = build_rotation(status, config, NOW, static_cards_open=False)
    remaining = {entry["view"] for entry in expired}
    assert {"home", "home_headlines", "home_events", "dinner_options"} <= remaining
    assert any(entry["key"] == "personal:dinner-pending" for entry in expired)
    assert remaining.isdisjoint({"guest_summary", "guest_ops", "guest_staying", "guest_messages",
                                 "guest_calendar", "custody_outlook", "today_activities"})

    # Selecting a meal replaces the snack/idea block without pulling appointments into it.
    status["dinner_today_selected"] = True
    status["personal_items"].append(status["personal_items"][0] | {"kind": "dinner"})
    deck = build_rotation(status, config | {"dinner_start": "12:00"}, NOW)
    keys = [entry["key"] for entry in deck]
    assert keys[keys.index("today_activities:1") + 1] == "personal:1"
    assert keys.index("personal:0") > keys.index("personal:1")
    assert "personal:dinner-pending" not in keys and "dinner_options" not in keys
    assert_photos_keep_blocks_together(deck, ["custody_outlook", "today_activities:0",
                                             "today_activities:1", "personal:1"])

    briefing["guest_staying"]["rows"] = []
    status.pop("custody_outlook")
    keys = [entry["key"] for entry in build_rotation(status, config, NOW)]
    assert not any(key.startswith("guest_staying") for key in keys)
    assert "home_events" in keys

    evening = NOW + timedelta(hours=5)
    status["presence"]["chris"]["last_seen"] = evening.isoformat()
    briefing["guest_ops"]["synced"] = evening.isoformat()
    expired_evening = {entry["view"] for entry in build_rotation(status, config, evening, static_cards_open=False)}
    assert "guest_summary" in expired_evening
    assert "guest_ops" not in expired_evening
    briefing["guest_ops"]["rows"] = []
    assert "guest_summary" not in {
        entry["view"] for entry in build_rotation(status, config, evening, static_cards_open=False)}


class HouseholdPolicyTests(unittest.TestCase):
    def setUp(self):
        self.status, self.config = status_fixture(), config_fixture()

    def test_private_lisa_requires_every_explicit_known_condition(self):
        self.assertTrue(household_context(self.status, self.config, NOW)["private_lisa"])
        cases = []
        for who, state in (("chris", "home"), ("chris", "unknown"), ("lisa", "away"), ("lisa", "unknown")):
            status = deepcopy(self.status)
            status["presence"][who] = person(state)
            cases.append(status)
        for who in ("chris", "lisa"):
            for stale in (True, None, "false"):
                status = deepcopy(self.status)
                status["presence"][who]["stale"] = stale
                cases.append(status)
        for kids in (person("home"), person("unknown"), {"state": "away", "stale": True}, {"state": "away"}, None):
            status = deepcopy(self.status)
            status["kids"] = kids
            cases.append(status)
        for index, status in enumerate(cases):
            with self.subTest(index=index):
                self.assertFalse(household_context(status, self.config, NOW)["private_lisa"])
        for patch in ({"guest_mode": True}, {"lisa_private_enabled": False}, {"lisa_private_enabled": "true"}):
            self.assertFalse(household_context(self.status, self.config | patch, NOW)["private_lisa"])
        self.assertFalse(household_context({}, {}, NOW)["private_lisa"])

    def test_dinner_filter_unknown_and_stale_fail_closed_but_optout_preserves_behavior(self):
        dinner = {"id": "dinner", "kind": "dinner", "display_start": (NOW - timedelta(hours=1)).isoformat(),
                  "display_end": (NOW + timedelta(hours=1)).isoformat()}
        appointment = {**dinner, "id": "appointment", "kind": "appointment"}
        for kids in (person("away"), person("unknown"), {"state": "home", "stale": True}, None):
            self.status["kids"] = kids
            self.assertEqual([i["id"] for i in filter_personal_items([dinner, appointment], self.status, self.config, NOW)], ["appointment"])
        self.status["kids"] = person("home")
        self.assertEqual(len(filter_personal_items([dinner, appointment], self.status, self.config, NOW)), 2)
        self.status["kids"] = None
        self.assertEqual(len(filter_personal_items([dinner], self.status, self.config | {"kids_filter_enabled": False}, NOW)), 1)
        self.assertFalse(filter_personal_items([dinner], self.status, self.config | {"personal_enabled": False}, NOW))
        self.assertFalse(filter_personal_items([dinner], self.status, self.config | {"kids_filter_enabled": False}, NOW + timedelta(hours=1)))

    def test_flight_priority_exact_window_and_postflight_selection(self):
        flight = {"id": "calendar-flight", "start": NOW.isoformat(), "end": (NOW + timedelta(hours=2)).isoformat()}
        self.status["snapshot"]["flights"] = [flight]
        for delta, expected in ((-3601, False), (-3600, True), (0, True), (10799, True), (10800, False)):
            with self.subTest(delta=delta):
                self.assertEqual(household_context(self.status, self.config, NOW + timedelta(seconds=delta))["flight_priority"], expected)
        post = build_rotation(self.status, self.config, NOW + timedelta(hours=2, minutes=30))
        self.assertEqual(post[0]["selected_flight"]["id"], "calendar-flight")
        self.status["presence"]["chris"] = person("home")
        self.assertTrue(household_context(self.status, self.config, NOW)["flight_priority"])
        self.status["presence"]["chris"] = person("away")
        self.status["snapshot"]["demo"] = True
        self.assertFalse(household_context(self.status, self.config, NOW)["flight_priority"])

    def test_priority_starts_with_one_copy_of_each_flight_view(self):
        self.status["snapshot"]["flights"] = [{"id": "f", "start": NOW.isoformat(), "end": (NOW + timedelta(hours=1)).isoformat()}]
        self.status["personal_items"] = [{"id": f"p{i}", "kind": "appointment", "display_start": (NOW - timedelta(hours=1)).isoformat(),
                                         "display_end": (NOW + timedelta(hours=1)).isoformat()} for i in range(20)]
        rotation = build_rotation(self.status, self.config, NOW)
        priority = [entry for entry in rotation if entry["view"] in {"details", "map"}]
        self.assertEqual(priority, rotation[:2])
        self.assertEqual([entry["view"] for entry in priority], ["details", "map"])
        self.assertEqual([entry["duration_seconds"] for entry in priority], [60, 60])
        personal_ids = [entry["item"]["id"] for entry in rotation if entry["view"] == "personal"]
        self.assertEqual(set(personal_ids), {f"p{i}" for i in range(20)})
        self.assertEqual(len({item["key"] for item in rotation}), len(rotation))

    def test_nearby_stays_available_independently_of_presence(self):
        self.config["nearby_enabled"] = True
        self.assertIn("nearby", [e["view"] for e in build_rotation(self.status, self.config, NOW)])
        self.status["presence"]["chris"] = person("home")
        self.assertIn("nearby", [e["view"] for e in build_rotation(self.status, self.config, NOW)])

    def test_wizard_flight_window_and_focus_adjustments_are_honored(self):
        self.status["snapshot"]["flights"] = [{"id": "f", "start": NOW.isoformat(), "end": (NOW + timedelta(hours=1)).isoformat()}]
        config = self.config | {"flight_window_before_minutes": 30, "flight_window_after_minutes": 15, "flight_focus_seconds": 90}
        self.assertFalse(household_context(self.status, config, NOW - timedelta(minutes=31))["flight_priority"])
        self.assertTrue(household_context(self.status, config, NOW - timedelta(minutes=30))["flight_priority"])
        self.assertFalse(household_context(self.status, config, NOW + timedelta(hours=1, minutes=15))["flight_priority"])
        slots = build_rotation(self.status, config, NOW)
        self.assertTrue(all(slot["duration_seconds"] == 90 for slot in slots if slot["view"] in {"details", "map"}))

    def test_airplane_mode_keeps_roster_priority_without_granting_presence(self):
        self.status["presence"]["chris"] = {"state": "unknown", "stale": True}
        self.status["snapshot"]["flights"] = [{"id": "long-flight", "start": (NOW - timedelta(hours=3)).isoformat(), "end": (NOW + timedelta(hours=2)).isoformat()}]
        self.config["nearby_enabled"] = True
        context = household_context(self.status, self.config, NOW)
        self.assertTrue(context["flight_priority"])
        self.assertFalse(context["chris_away"])
        self.assertFalse(context["trip_away"])
        self.assertFalse(context["private_lisa"])
        rotation = build_rotation(self.status, self.config, NOW)
        self.assertEqual(rotation[0]["duration_seconds"], 60)
        self.assertIn("nearby", [slot["view"] for slot in rotation])

    def test_message_categories_and_presence_are_required(self):
        self.status["messages"] = {"chris": [card_fixture(id="rental", category="rental"), card_fixture(id="inbox", category="all-inbox")],
                                   "lisa": [card_fixture(id="lisa", category="personal")]}
        entries = build_rotation(self.status, self.config, NOW)
        self.assertEqual([e["item"]["id"] for e in entries if e["view"] == "message"], ["lisa"])
        self.status["presence"]["chris"] = person("home")
        entries = build_rotation(self.status, self.config, NOW)
        self.assertEqual([e["item"]["id"] for e in entries if e["view"] == "message"], ["rental"])
        self.assertNotIn("message", [e["view"] for e in build_rotation(self.status, self.config | {"messages_enabled": False}, NOW)])
        self.assertNotIn("message", [e["view"] for e in build_rotation(self.status, self.config | {"guest_mode": True}, NOW)])
        context = household_context(self.status, self.config, NOW)
        self.assertFalse(card_visible("message", card_fixture(profile="chris", category="rental"), context,
                                      self.config | {"guest_mode": True}, NOW))

    def test_health_requires_optin_verified_source_and_fresh_fetch(self):
        card = card_fixture()
        self.status["health_cards"] = [card]
        self.assertIn("health", [e["view"] for e in build_rotation(self.status, self.config, NOW)])
        failures = [{"source": ""}, {"source_url": "http://example.org/a"}, {"published_at": None},
                    {"observed_at": None}, {"observed_at": (NOW - timedelta(days=8)).isoformat()},
                    {"published_at": (NOW + timedelta(days=1)).isoformat()}, {"stale": True}]
        for patch in failures:
            with self.subTest(patch=patch):
                self.status["health_cards"] = [card | patch]
                self.assertNotIn("health", [e["view"] for e in build_rotation(self.status, self.config, NOW)])
        self.status["health_cards"] = [card]
        self.assertNotIn("health", [e["view"] for e in build_rotation(self.status, self.config | {"health_enabled": False}, NOW)])

    def test_public_inspiration_does_not_unlock_private_lisa_cards(self):
        self.status["inspiration"] = [card_fixture(id="public", profile="public"), card_fixture(id="private", profile="lisa")]
        self.status["presence"]["chris"] = person("home")
        ids = [e["item"]["id"] for e in build_rotation(self.status, self.config, NOW) if e["view"] == "inspiration"]
        self.assertEqual(ids, ["public"])

    def test_renderer_gate_does_not_trust_a_stale_private_boolean_alone(self):
        card = card_fixture(profile="lisa", category="personal")
        self.assertFalse(card_visible("message", card, {"private_lisa": True}, self.config, NOW))
        context = household_context(self.status, self.config, NOW)
        self.assertTrue(card_visible("message", card, context, self.config, NOW))
        self.assertFalse(card_visible("message", card, context, self.config | {"guest_mode": True}, NOW))
        self.assertFalse(card_visible("message", card | {"expires_at": NOW.isoformat()}, context, self.config, NOW))

    def test_policy_does_not_modify_account_snapshots(self):
        before = deepcopy(self.status)
        build_rotation(self.status, self.config, NOW)
        self.assertEqual(self.status, before)


if __name__ == "__main__":
    unittest.main()
