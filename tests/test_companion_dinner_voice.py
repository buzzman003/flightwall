"""Phone meal dictation creates a bounded draft without reading or selecting a recipe."""
from datetime import datetime, timezone
import json
from unittest.mock import patch

import pytest

from flightwall.companion_voice import interpret


def preview(request, **fields):
    draft = {"action": "option", "title": "", "sides": "", "minutes": 0,
             "day": "", "clock": "", "number": 0, **fields}
    response = {"status": "completed", "output": [{"type": "message", "content": [
        {"type": "output_text", "text": json.dumps(draft)}]}]}
    with patch("flightwall.companion_voice.request_json", return_value=response) as model:
        result = interpret("synthetic", request, datetime(2026, 11, 1, 17, tzinfo=timezone.utc))
    _, _, payload = model.call_args.args
    assert payload["input"] == request and payload["store"] is False and "tools" not in payload
    assert "favorite means option 5" in payload["instructions"]
    assert "leftover idea means option 6" in payload["instructions"]
    assert payload["text"]["format"]["schema"]["properties"]["number"]["maximum"] == 6
    return result


@pytest.mark.parametrize("number", range(1, 7))
def test_numbered_option_keeps_selected_day_or_explicit_tomorrow(number):
    selected = preview(f"Select menu {number}", number=number)
    assert selected["action"] == "option" and selected["number"] == number and selected["day"] == ""
    tomorrow = preview(f"Select menu {number} for tomorrow", number=number, day="2026-11-02")
    assert tomorrow["day"] == "2026-11-02"


@pytest.mark.parametrize("number", [0, True, -1, 7, 6.5, "5"])
def test_invalid_model_choice_is_rejected(number):
    with pytest.raises(ValueError):
        preview("Select menu seven", number=number)


def test_name_with_leftovers_remains_a_custom_dinner():
    draft = preview("Dinner is leftover turkey soup", action="dinner", title="Leftover turkey soup")
    assert draft["action"] == "dinner" and draft["title"] == "Leftover turkey soup"
    assert draft["number"] == 0
