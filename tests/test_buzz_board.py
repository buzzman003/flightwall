from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from flightwall import render
from flightwall.buzz_board import buzz_summary
from flightwall.buzz_sky import postcard
from flightwall.config import DEFAULTS
from flightwall.display import entry_render_state, WEATHER_MOTION_VIEWS
from flightwall.flight_alerts import normalize_operating_status
from flightwall.household_policy import build_rotation


NOW = datetime(2027, 7, 3, 22, tzinfo=timezone.utc)
CONFIG = DEFAULTS | {"airline": "DL", "timezone": "America/Chicago", "demo": False,
                     "local_visits_enabled": True, "flightaware_enabled": True,
                     "brief_leave_times_enabled": True}
INBOUND = {"id": "private-record", "origin": "ATL", "destination": "VPS", "number": "123",
           "start": "2027-07-03T21:00:00Z", "end": "2027-07-03T22:30:00Z"}
OUTBOUND = {"id": "out", "origin": "VPS", "destination": "ATL", "number": "DL456",
            "start": "2027-07-04T14:00:00Z", "end": "2027-07-04T15:10:00Z",
            "report": "2027-07-04T13:00:00Z", "leave_at": "2027-07-04T12:20:00Z",
            "description": "private-crew"}


def fixture(now=NOW, legs=None, **provider):
    legs = [INBOUND, OUTBOUND] if legs is None else legs
    result = {"snapshot": {"demo": False, "last_sync": now.isoformat(), "flights": legs},
              "backend_available": True}
    if provider:
        result.update(operating_flight=legs[0], operating_status=normalize_operating_status(
            {"fa_flight_id": "private-id", **provider}, legs[0], now))
    return result


def labels(state, config):
    with patch.object(render, "_text", wraps=render._text) as text:
        assert render.render_frame(state, config).size == (512, 256)
    return "\n".join(str(call.args[2]).upper() for call in text.call_args_list)


def test_scheduled_and_observed_events_are_separate():
    plan = buzz_summary(fixture(), CONFIG, NOW)
    assert (plan["phase"], plan["number"], plan["event_kind"]) == ("planned", "DL123", "scheduled_arrival")
    assert (plan["tonight"], plan["next_number"], plan["report_airport"]) == ("VPS", "DL456", "VPS")
    assert plan["report_at"] == "2027-07-04T08:00:00-05:00"
    assert plan["next_at"] == "2027-07-04T09:00:00-05:00"
    assert plan["leave_at"] == "2027-07-04T07:20:00-05:00" and plan["leave_source"] == "brief"
    before = NOW - timedelta(hours=3)
    assert buzz_summary(fixture(before), CONFIG, before)["event_kind"] == "scheduled_departure"
    for key, phase, kind in (("out", "taxi_out", "gate_out"), ("off", "airborne", "takeoff"),
                             ("on", "taxi_in", "landing"), ("in", "at_gate", "gate_in")):
        status = fixture(**{"actual_" + key: "2027-07-03T21:55:00Z"})
        actual = buzz_summary(status, CONFIG, NOW)
        assert (actual["phase"], actual["event_kind"], actual["event_at"]) == (phase, kind, "2027-07-03T16:55:00-05:00")
        assert "private" not in repr(actual)
    status = fixture(actual_off="2027-07-03T21:35:00Z")
    assert buzz_summary(status, CONFIG, NOW + timedelta(minutes=6)) == plan
    status["operating_status"]["flight_id"] = "unrelated"
    assert buzz_summary(status, CONFIG, NOW) == plan


def test_provider_warning_clears_routing_assumptions():
    for option, phase in (("diverted", "diverted"), ("cancelled", "tracking_ended")):
        data = fixture(actual_on="2027-07-03T21:55:00Z", **{option: True})
        model = buzz_summary(data, CONFIG, NOW)
        assert model["phase"] == phase
        assert all(model[key] is None for key in ("event_at", "event_kind", "next_at", "report_at", "tonight", "leave_at"))


def test_confirmed_vps_landing_survives_poll_switch_without_claiming_gate_in():
    status = fixture()
    arrival = {"flight_id": INBOUND["id"], "basis": "actual_on", "source": "FlightAware AeroAPI",
               "destination": "VPS", "arrived_at": (NOW - timedelta(minutes=55)).isoformat()}
    status.update(operating_flight=OUTBOUND, recent_vps_arrival=arrival)
    assert buzz_summary(status, CONFIG, NOW)["event_kind"] == "landing"
    tv = entry_render_state(status, CONFIG, {"view": "buzz_board"}, NOW)
    assert "TOUCHDOWN" in labels(tv, CONFIG) and "AT GATE" not in labels(tv, CONFIG)
    assert buzz_summary(status, CONFIG, NOW + timedelta(minutes=5))["phase"] == "planned"
    assert buzz_summary(status, CONFIG | {"flightaware_enabled": False}, NOW)["phase"] == "planned"


def test_privacy_scope_and_render_invalidation():
    status = fixture()
    for update in ({"demo": True}, {"guest_mode": True}, {"buzz_board_visible": False},
                   {"flight_cards_visible": False}):
        assert buzz_summary(status, CONFIG | update, NOW) is None
        assert "buzz_board" not in {entry["view"] for entry in build_rotation(status, CONFIG | update, NOW)}
    assert buzz_summary(status | {"backend_available": False}, CONFIG, NOW) is None
    assert buzz_summary(status, CONFIG, NOW + timedelta(minutes=31)) is None
    for row in (INBOUND | {"deadhead": True}, INBOUND | {"cancelled": True}, INBOUND | {"number": "bad"},
                INBOUND | {"status": "listed"}, INBOUND | {"commute_role": "primary"}):
        assert buzz_summary(fixture(legs=[row]), CONFIG, NOW) is None
    assert buzz_summary(fixture(legs=[]) | {"personal_tracking": [INBOUND], "flight_watches": [INBOUND]}, CONFIG, NOW) is None
    tv = entry_render_state(status, CONFIG, {"view": "buzz_board"}, NOW)
    assert "WHERE'S BUZZ?" not in labels(tv, CONFIG | {"guest_mode": True})


def test_leave_rules_require_explicit_support_and_keep_conflict_visible():
    status = fixture(legs=[INBOUND, OUTBOUND | {"leave_conflict": True}])
    assert buzz_summary(status, CONFIG, NOW)["leave_conflict"]
    tv = entry_render_state(status, CONFIG, {"view": "buzz_board"}, NOW)
    assert "CONFLICT" in labels(tv, CONFIG)
    assert buzz_summary(status, CONFIG | {"brief_leave_times_enabled": False}, NOW)["leave_at"] is None
    assert buzz_summary(fixture(legs=[OUTBOUND]), CONFIG, NOW)["leave_at"] is None
    assert buzz_summary(fixture(legs=[INBOUND, OUTBOUND, OUTBOUND | {"id": "dup"}]), CONFIG, NOW)["leave_at"] is None
    owner = buzz_summary(fixture(legs=[OUTBOUND]), CONFIG | {"vps_leave_plan_enabled": True}, NOW)
    assert owner["leave_source"] == "owner_plan" and owner["leave_until"] and not owner["leave_conflict"]


def test_long_layover_needs_explicit_coverage_and_hotel_expires_on_tv_only():
    legs = [INBOUND | {"destination": "BNA"},
            OUTBOUND | {"origin": "BNA", "start": "2027-07-05T14:00:00Z", "end": "2027-07-05T15:10:00Z",
                        "report": "2027-07-05T13:00:00Z"}]
    now = NOW + timedelta(hours=3)
    status = fixture(now, legs)
    assert buzz_summary(status, CONFIG, now) is None
    status["snapshot"]["trip_days"] = [{"start_date": "2027-07-04", "end_date": "2027-07-05"}]
    status["layovers"] = [{"airport": "BNA", "start": legs[0]["end"], "end": legs[1]["report"],
                           "hotel": "Test Inn", "description": "never share"}]
    status["presence"] = {"chris": {"state": "away", "last_seen": now.isoformat(), "stale": False}}
    cfg = CONFIG | {"presence_enabled": True, "presence_ttl_minutes": 5, "hotel_details_enabled": True}
    model = buzz_summary(status, cfg, now)
    assert model["tonight"] == "BNA" and "Test Inn" not in repr(model) and "never share" not in repr(model)
    tv = entry_render_state(status, cfg, {"view": "buzz_board"}, now)
    assert "TEST INN" in labels(tv, cfg)
    assert "TEST INN" not in labels(tv, cfg | {"hotel_details_enabled": False})
    assert "TEST INN" not in labels(tv | {"now": (now + timedelta(minutes=5)).isoformat()}, cfg)
    assert "TEST INN" not in labels(tv | {"presence": {}}, cfg)
    assert "TEST INN" not in labels(tv | {"backend_available": False}, cfg)


def test_native_rotation_and_monthly_art_honor_motion_controls():
    status = fixture(actual_off="2027-07-03T21:35:00Z")
    config = CONFIG | {"card_seconds": '{"buzz_board":21}'}
    entries = [e for e in build_rotation(status, config, NOW) if e["view"] == "buzz_board"]
    assert entries == [{"view": "buzz_board", "key": "buzz_board", "duration_seconds": 21}]
    assert "buzz_board" in WEATHER_MOTION_VIEWS
    tv = entry_render_state(status, config, entries[0], NOW)
    words = labels(tv, config)
    assert all(text in words for text in ("WHERE'S BUZZ?", "AIRBORNE", "DL456", "7:20 AM CDT", "8:00 AM CDT"))
    first = render.render_frame(tv, config).tobytes()
    later = tv | {"weather_motion_tick": 22}
    assert first != render.render_frame(later, config).tobytes()
    assert first == render.render_frame(later, config | {"motion_effects": False}).tobytes()
    assert len({postcard(month, 8).tobytes() for month in range(1, 13)}) == 12
