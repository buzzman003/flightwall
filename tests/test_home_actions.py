from datetime import datetime, timedelta, timezone
import json

from flightwall.config import DEFAULTS, validate
from flightwall.display import entry_render_state, fresh_household_status, transition_signature
from flightwall.home_actions import action_rows, appointment_count, focus_candidates, visible_actions


NOW = datetime(2026, 12, 1, 18, tzinfo=timezone.utc)
CONFIG = DEFAULTS | {"demo": False, "presence_enabled": True, "home_actions_enabled": True}


def fixture():
    expiry = (NOW + timedelta(minutes=2)).isoformat()
    actions = action_rows({"review_count": 1, "verification_count": 1, "expires_at": expiry},
                          {"synced": NOW.isoformat(), "rows": [
                              {"kind": "pending", "guest": "Private name",
                               "message_brief": {"topic": "parking", "action": "reply"}},
                              {"kind": "pending", "message_brief": {"topic": "checked_out", "action": "notice"}},
                              {"kind": "pending"},
                          ]}, {"counts": {"legal": 2}, "unread_counts": {"legal": 1},
                               "newest": {"legal": (NOW - timedelta(minutes=10)).isoformat()},
                               "expires_at": expiry}, None)
    return {"backend_available": True, "snapshot": {"demo": False}, "home_actions": actions,
            "presence": {"chris": {"state": "home", "stale": False, "last_seen": NOW.isoformat()}}}


def test_home_actions_revalidate_only_closed_labels_on_home_and_in_card_transitions():
    status = fixture()
    status["home_actions"][0]["label"] = "Untrusted private text"
    slot = {"view": "home", "key": "home"}
    rows = entry_render_state(status, CONFIG, slot, NOW)["home_actions"]
    assert [row["label"] for row in rows] == ["1 DIRECT BOOKING TO REVIEW", "1 GUEST MESSAGE TO REVIEW",
                                               "1 DIRECT BOOKING REQUEST", "2 LEGAL EMAILS TO REVIEW"]
    assert rows[1]["detail"] == "REPLY: PARKING" and rows[3]["detail"] == "1 UNREAD / LAST DEC 1 5:50 PM"
    assert "Private" not in json.dumps(rows) and "Untrusted" not in json.dumps(rows)
    assert "home_actions" not in entry_render_state(status, CONFIG, {"view": "nearby"}, NOW)
    assert visible_actions(status, CONFIG | {"guest_mode": True}, NOW) == []
    away = status | {"presence": {"chris": {"state": "away", "stale": False, "last_seen": NOW.isoformat()}}}
    assert visible_actions(away, CONFIG, NOW) == []
    offline = fresh_household_status(status, CONFIG, NOW, backend_available=False)
    assert entry_render_state(offline, CONFIG, slot, NOW)["home_actions"] == []
    expiry = NOW + timedelta(minutes=2)
    assert visible_actions(status, CONFIG, expiry) == [rows[1]]
    assert transition_signature(status, CONFIG, [slot], True, NOW) != transition_signature(status, CONFIG, [slot], True, expiry)
    local = CONFIG | {"timezone": "America/Chicago"}
    assert visible_actions(status, local, NOW)[3]["detail"] == "1 UNREAD / LAST DEC 1 11:50 AM"


def test_home_appointments_filters_to_selected_timed_entries_within_six_hours():
    def event(title, hours, *, end=None, all_day=False):
        return {"title": title, "date": "2026-12-01" if all_day else "",
                "start": (NOW + timedelta(hours=hours)).isoformat(),
                "end": end or (NOW + timedelta(hours=hours + .5)).isoformat()}

    expected_expiry = (NOW + timedelta(minutes=20)).isoformat()
    rows = [event("Court appointment", .2, end=expected_expiry), event("Court appointment notes", -1),
            event("Court appointment", 6), event("Court appointment", 6.01), event("Child pickup", .4),
            event("Court appointment", .3, all_day=True), {"title": "Court appointment"}]
    terms = validate("home_action_event_terms", ["Court appointment"])
    assert appointment_count(rows, terms, NOW.isoformat(), NOW) == (2, expected_expiry)
    assert appointment_count(rows, terms, (NOW - timedelta(minutes=30)).isoformat(), NOW) is None


def test_home_focus_preserves_urgent_rows_and_revalidates_guest_summary_consent():
    status = fixture()
    config = CONFIG | {"home_action_focus_enabled": True}
    candidates = focus_candidates(status, config, NOW)
    assert candidates == ["awaiting_verification", "guest_question", "inbox_a"]
    status["home_action_focus"] = {"candidates": candidates, "focus": "inbox_a"}
    rows = visible_actions(status, config, NOW)
    assert [row["label"] for row in rows][:2] == ["1 DIRECT BOOKING TO REVIEW", "2 LEGAL EMAILS TO REVIEW"]

    guest_row = next(row for row in status["home_actions"] if row["kind"] == "guest_reply")
    guest_row.update(summary="Driveway gate will not open.", action="investigate", topic=None)
    rows = visible_actions(status, config, NOW)
    assert rows[1]["detail"] == "CHECK REPORTED ISSUE"
    config |= {"guest_message_summaries_enabled": True, "guest_message_text_ai_enabled": True}
    assert visible_actions(status, config, NOW)[1]["detail"] == "DRIVEWAY GATE WILL NOT OPEN."
    assert visible_actions(status, config | {"guest_mode": True}, NOW) == []
    assert visible_actions(status | {"backend_available": False}, config, NOW) == []


def test_sender_config_projects_exact_addresses_to_the_same_format_as_the_existing_file():
    rules = {"legal": ["LAWYER@example.com"]}
    packed = validate("home_action_senders", rules)
    assert packed == validate("home_action_senders", packed)
    assert json.loads(packed) == {"legal": ["lawyer@example.com"]}
