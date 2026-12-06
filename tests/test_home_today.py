from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from flightwall import render


NOW = datetime(2026, 12, 1, 20, tzinfo=timezone.utc)
CONFIG = {"timezone": "America/Chicago", "weather_enabled": True, "demo": False}


def _state():
    return {
        "view": "home", "now": NOW.isoformat(), "demo": False,
        "weather": {"status": "ready", "source": "National Weather Service",
                    "daily_fetched_at": NOW.isoformat(), "daily_updated_at": NOW.isoformat(),
                    "today": {"date": "2026-12-01", "stale": False, "temperature_unit": "F",
                              "high": 70, "low": 49, "summary": "Chance of rain showers"}},
        "trip_weather": {"today_airport": {"icao": "KVPS", "metar": {
            "icao": "KVPS", "source": "AviationWeather.gov", "status": "ready", "stale": False,
            "checked_at": NOW.isoformat(), "observed_at": (NOW - timedelta(minutes=30)).isoformat(),
            "temperature_f": 64, "summary": "Scattered clouds; broken clouds"}}},
        "home_actions": [{"label": "Direct booking to review", "detail": "Expires by 4:00 PM"},
                         {"label": "Legal reply due"}],
    }


def _labels(state, config=CONFIG):
    with patch.object(render, "_text", wraps=render._text) as text:
        image = render.render_frame(state, config)
    assert image.size == (512, 256)
    return [str(call.args[2]).upper() for call in text.call_args_list]


def test_home_weather_strip_and_actions_keep_the_local_clock():
    labels = _labels(_state())
    assert {"HOME / TODAY", "2:00 PM", "TUESDAY", "01 DEC 2026", "CST"} <= set(labels)
    assert {"VPS OBS 1:30 PM", "64F / SCATTERED CLOUDS",
            "HI 70F / LO 49F / RAIN POSSIBLE"} <= set(labels)
    assert {"DIRECT BOOKING TO REVIEW", "EXPIRES BY 4:00 PM",
            "LEGAL REPLY DUE"} <= set(labels)
    assert "IS CLEAR" not in labels and "NEEDS ATTENTION" not in labels


def test_old_observation_falls_back_to_forecast_without_a_current_temperature():
    state = _state()
    state["trip_weather"]["today_airport"]["metar"]["observed_at"] = (NOW - timedelta(hours=2)).isoformat()
    labels = _labels(state)
    assert {"NWS TODAY", "CHANCE OF RAIN SHOWERS"} <= set(labels)
    assert not any("VPS OBS" in label or "64F" in label for label in labels)
    state["weather"]["today"]["date"] = "2026-11-30"
    labels = _labels(state)
    assert "NWS TODAY" not in labels and "RAIN POSSIBLE" not in " ".join(labels)


@pytest.mark.parametrize("restriction", ["demo", "guest_mode", "disconnected"])
def test_home_render_hides_private_action_rows_when_restricted(restriction):
    state, config = _state(), CONFIG.copy()
    if restriction == "disconnected":
        state["backend_available"] = False
    else:
        config[restriction] = True
    labels = _labels(state, config)
    assert "NEEDS ATTENTION" not in labels and "LEGAL REPLY DUE" not in labels
