"""The W shortcut wakes this sleeping screen without changing settings."""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flightwall import display
from flightwall.config import DEFAULTS


NIGHT = DEFAULTS | {"sleep_enabled": True, "sleep_start": "23:00", "sleep_end": "06:00",
                    "timezone": "America/Chicago"}


def test_sleep_window_stays_identical_across_midnight_and_fall_back():
    def at(iso):
        return display._sleep_window(NIGHT, datetime.fromisoformat(iso))

    assert at("2026-11-01T03:59:59+00:00") is None
    evening = at("2026-11-01T04:00:00+00:00")
    assert evening is not None
    # Both occurrences of local 1:30 am belong to Saturday night.
    assert evening == at("2026-11-01T06:30:00+00:00") == at("2026-11-01T07:30:00+00:00")
    assert evening == at("2026-11-01T11:59:59+00:00")
    assert at("2026-11-01T12:00:00+00:00") is None
    assert at("2026-11-02T05:00:00+00:00") not in (None, evening)


def test_window_is_specific_to_schedule_and_timezone():
    when = datetime(2026, 12, 14, 8, tzinfo=timezone.utc)
    window = display._sleep_window(NIGHT, when)
    assert window is not None
    assert display._sleep_window(NIGHT | {"timezone": "America/New_York"}, when) != window
    assert display._sleep_window(NIGHT | {"sleep_end": "07:00"}, when) != window
    assert display._sleep_window(NIGHT | {"sleep_enabled": False}, when) is None
    daylight = NIGHT | {"sleep_start": "02:00", "sleep_end": "03:00"}
    assert display.is_sleeping(daylight, when)
    assert not display.is_sleeping(daylight, when.replace(hour=9))


def test_w_only_wakes_the_active_window_and_never_writes_settings(monkeypatch):
    pygame = pytest.importorskip("pygame")
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    conn = Mock(data_dir=None)
    conn.status.return_value = {"config": NIGHT.copy(), "snapshot": {"demo": True, "flights": []}}
    frames = []
    screen = SimpleNamespace(gl=None, draw=lambda frame, _: frames.append(frame.getbbox() is not None))

    def run(steps):
        frames.clear()
        sequence = iter(steps)
        with patch.object(display, "datetime") as clock:
            clock.now.return_value = steps[0][0]

            def events():
                when, wake = next(sequence)
                clock.now.return_value = when
                return [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_w)] if wake else []

            with patch.object(display, "DisplayScreen", return_value=screen), \
                    patch.object(pygame.event, "get", side_effect=events), patch.object(pygame.time, "Clock"):
                display.run_gui(conn, windowed=True, max_frames=len(steps))
        return frames

    # Central time. W while the board is already awake cannot arm a future night.
    day = datetime(2026, 12, 14, 4, 59, tzinfo=timezone.utc)
    asleep = day.replace(hour=5, minute=0)
    after_midnight = day.replace(hour=6)
    morning = day.replace(hour=12, minute=0)
    next_night = asleep.replace(day=15)
    assert run([(day, True), (asleep, False), (asleep, True), (after_midnight, False),
                (morning, False), (next_night, False)]) == [True, False, True, True, True, False]
    # A resumed process can jump directly to the next night without seeing morning.
    assert run([(asleep, True), (next_night, False)]) == [True, False]
    assert run([(after_midnight, False)]) == [False]
    conn.settings.assert_not_called()
    assert conn.status.return_value["config"] == NIGHT
