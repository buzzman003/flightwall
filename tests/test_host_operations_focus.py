from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import patch

from flightwall.config import DEFAULT_TEXT_MODEL
from flightwall.host_operations_focus import OperationsFocus, operations_summary


NOW = datetime(2026, 11, 28, 5, 45, tzinfo=timezone.utc)
ZONE = "America/Chicago"
CONFIG = {"demo": False, "presence_enabled": True, "guest_mode": False, "guest_ops_enabled": True,
          "guest_ops_summary_enabled": True, "openai_enabled": False, "timezone": ZONE}


def _state(now=NOW):
    from zoneinfo import ZoneInfo

    today = now.astimezone(ZoneInfo(ZONE)).date()
    after = (today + timedelta(days=1)).isoformat()
    shared = {"day": today.isoformat(), "detail": True, "synced": now.isoformat()}
    movement = [
        {"date": today.isoformat(), "kind": "arrival", "listing": "Private Listing", "guest": "Private Guest"},
        {"date": today.isoformat(), "kind": "departure", "listing": "Private Listing", "guest": "Another Guest"},
        {"date": after, "kind": "arrival", "listing": "Other Listing", "guest": "Tomorrow Guest"},
    ]
    messages = [{"date": today.isoformat(), "kind": "pending", "guest": "Private Guest", "platform": "Private Platform",
                 "thread": "Confidential content", "message_brief": {"topic": "parking", "action": "reply"}},
                {"date": today.isoformat(), "kind": "pending", "message_brief": {"topic": "checked_out", "action": "notice"}},
                {"date": today.isoformat(), "kind": "pending"}]
    return {"guest_ops": shared | {"rows": movement}, "guest_messages": shared | {"rows": messages}}


def _response(today="pending_messages", tomorrow="arrivals"):
    return {"status": "completed", "output": [{"type": "message", "role": "assistant",
            "content": [{"type": "output_text", "text": json.dumps({"today": today, "tomorrow": tomorrow})}]}]}


def test_config_and_home_gate_then_only_relative_aggregate_counts_cross_the_boundary(tmp_path):
    config = CONFIG | {"guest_ops_summary_enabled": False}
    home = False
    source = OperationsFocus(tmp_path, lambda: config, nullcontext, lambda: "example-key",
                             home_check=lambda _: home, clock=lambda: NOW)
    state = _state()

    def request(path, key, body):
        assert path == "/v1/responses" and key == "example-key"
        assert body["store"] is False and body["max_output_tokens"] == 256
        assert body["model"] == DEFAULT_TEXT_MODEL and body["reasoning"] == {"effort": "none"}
        assert json.loads(source.path.read_text()) == {"day": "2026-11-27"}
        assert json.loads(body["input"]) == {
            "aggregate_counts": {
                "today": {"arrivals": 1, "departures": 1, "possible_turnovers": 1,
                          "pending_messages": 1, "support_followups": 0},
                "tomorrow": {"arrivals": 1, "departures": 0},
            },
            "available_actions": {"today": ["possible_turnovers", "pending_messages", "arrivals", "departures"],
                                  "tomorrow": ["arrivals"]},
        }
        # Only the model snapshot may contain a date.
        published = json.dumps({key: value for key, value in body.items() if key != "model"})
        assert not any(value in published for value in ("Guest", "Listing", "Private Platform", "Confidential", "2026"))
        return _response()

    fallback = operations_summary(state, NOW, ZONE)
    assert fallback["rows"][0]["actions"][0] == "VERIFY 1 POSSIBLE SAME-LISTING TURNOVER"
    assert fallback["rows"][0]["turnover_listings"] == ["Private Listing"]
    with patch("flightwall.host_operations_focus.request_json", side_effect=request) as call:
        source.poll(state, NOW)
        config["guest_ops_summary_enabled"] = True
        source.poll(state, NOW)
        call.assert_not_called()
        assert not source.path.exists()
        home = True
        source.poll(state, NOW)
        call.assert_called_once()
    focus = source.selection(state, NOW)
    result = operations_summary(state, NOW, ZONE, focus)
    assert result["ai_ordered"]
    assert result["rows"][0]["actions"][0] == "REVIEW 1 PENDING GUEST MESSAGE"
    assert result["rows"][1]["date"] == "2026-11-28"
    expired_messages = state["guest_messages"] | {"synced": (NOW - timedelta(minutes=20)).isoformat()}
    changed = operations_summary(state | {"guest_messages": expired_messages}, NOW, ZONE, focus)
    assert not changed["ai_ordered"] and changed["rows"][0]["actions"] == [
        "VERIFY 1 POSSIBLE SAME-LISTING TURNOVER", "PREPARE FOR 1 CHECK-IN", "COORDINATE 1 CHECKOUT"]
    assert operations_summary(state, NOW + timedelta(minutes=15), ZONE, focus) == {}
    config["guest_mode"] = True
    assert source.selection(state, NOW) is None


def test_failed_request_is_not_retried_until_the_next_local_day(tmp_path):
    clock = NOW

    def source():
        return OperationsFocus(tmp_path, lambda: CONFIG, nullcontext, lambda: "example-key",
                               home_check=lambda _: True, clock=lambda: clock)

    with patch("flightwall.host_operations_focus.request_json", side_effect=TimeoutError) as call:
        source().poll(_state(), clock)
        clock += timedelta(minutes=10)
        source().poll(_state(clock), clock)
        assert call.call_count == 1
        clock += timedelta(minutes=5)
        source().poll(_state(clock), clock)
        assert call.call_count == 2
        source().path.write_text("{}")
        clock += timedelta(days=1)
        source().poll(_state(clock), clock)
        assert call.call_count == 2


def test_refusal_malformed_focus_and_presence_loss_keep_safe_fallback(tmp_path):
    home = True
    source = OperationsFocus(tmp_path, lambda: CONFIG, nullcontext, lambda: "example-key",
                             home_check=lambda _: home, clock=lambda: NOW)
    state = _state()

    def request(*_):
        nonlocal home
        home = False
        return _response()

    with patch("flightwall.host_operations_focus.request_json", side_effect=request):
        source.poll(state, NOW)
    home = True
    assert source.selection(state, NOW) is None
    forged = {"fingerprint": "whatever", "today": "Private data", "tomorrow": "arrivals"}
    assert operations_summary(state, NOW, ZONE, forged) == operations_summary(state, NOW, ZONE)
    day = NOW + timedelta(days=1)
    second = OperationsFocus(tmp_path, lambda: CONFIG, nullcontext, lambda: "example-key",
                             home_check=lambda _: True, clock=lambda: day)
    with patch("flightwall.host_operations_focus.request_json", return_value=_response("unsupported")):
        second.poll(_state(day), day)
    assert second.selection(_state(day), day) is None
