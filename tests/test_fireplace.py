from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from flightwall import fireplace as fire


def test_fireplace_season_and_fixed_file(tmp_path, monkeypatch):
    movie = tmp_path / "sample"
    monkeypatch.setattr(fire, "MOVIE", movie)
    now = datetime(2027, 1, 5, 23, 59, tzinfo=timezone.utc)
    assert not fire.available(now)
    movie.write_bytes(b"untrusted")
    assert fire.available(now)
    assert not fire.available(now.replace(day=6))
    monkeypatch.setattr(fire, "SOCKET", tmp_path / "absent")
    run = Mock()
    monkeypatch.setattr(fire.subprocess, "Popen", run)
    with pytest.raises((ValueError, OSError, AttributeError)):
        fire.control(True, now)
    run.assert_not_called()
