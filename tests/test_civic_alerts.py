from datetime import datetime, timedelta, timezone
import io
import json
import sys

import pytest

from flightwall.civic_alerts import CivicAlerts, FILE, MAX_AGE, MAX_BYTES, parse_submission, visible_alerts
from flightwall.config import ConfigStore
from flightwall.main import main
from flightwall.personal import PersonalStore


NOW = datetime(2026, 12, 8, 18, 30, tzinfo=timezone.utc)


def meeting(**updates):
    return {
        "id": "park-hearing", "jurisdiction": "Fort Walton Beach", "title": "Waterfront park proposal",
        "summary": "The council will hear public comments on a proposed waterfront park expansion.",
        "source_url": "https://www.fwb.org/AgendaCenter/ViewFile/Agenda/120926-501",
        "meeting_at": "2026-12-09T16:00:00-06:00", "venue": "City Hall, 107 Miracle Strip Pkwy SW",
        **updates,
    }


def payload(*rows, verified_at=NOW):
    return json.dumps({"schema": 1, "verified_at": verified_at.isoformat(), "alerts": list(rows)}).encode("utf-8")


@pytest.fixture
def store(tmp_path):
    config = ConfigStore(tmp_path)
    return CivicAlerts(tmp_path), PersonalStore(tmp_path, config.get)._locked


def test_participation_windows_expire_independently(store):
    civic, lock = store
    public_comment = "https://www.fwb.org/public-comment"
    row = meeting(comment_deadline="2026-12-10T19:30:00Z", comment_url=public_comment)
    civic.replace(payload(row), NOW, private_lock=lock)
    saved = civic.snapshot(NOW)
    assert saved[0]["meeting_at"] == "2026-12-09T22:00:00+00:00"
    assert saved[0]["venue"] == row["venue"]
    assert saved[0]["comment_url"] == public_comment

    at_meeting = datetime(2026, 12, 9, 22, tzinfo=timezone.utc)
    upcoming = visible_alerts(saved, at_meeting)
    assert "meeting_at" not in upcoming[0] and "venue" not in upcoming[0]
    assert upcoming[0]["comment_url"] == public_comment
    assert "meeting_at" in saved[0]
    assert visible_alerts(saved, NOW + MAX_AGE) == []
    assert civic.snapshot(NOW + MAX_AGE) == []
    assert civic.status(NOW + MAX_AGE)["state"] == "stale"


def test_orders_upcoming_paths_and_recovers_only_when_reverified(store):
    civic, lock = store
    early_deadline = NOW + timedelta(hours=1)
    late_meeting = NOW + timedelta(hours=45)
    one = meeting(meeting_at=late_meeting.isoformat(), comment_deadline=early_deadline.isoformat(),
                  comment_url="https://www.fwb.org/public-comment")
    two = meeting(id="later", meeting_at=(NOW + timedelta(hours=2)).isoformat())
    civic.replace(payload(two, one), NOW, private_lock=lock)
    assert [row["id"] for row in civic.snapshot(NOW)] == ["park-hearing", "later"]
    remaining = civic.snapshot(early_deadline)
    assert [row["id"] for row in remaining] == ["later", "park-hearing"]
    assert "comment_deadline" not in remaining[1] and "comment_url" not in remaining[1]
    fresh_now = NOW + timedelta(hours=40)
    assert civic.snapshot(fresh_now) == []
    civic.replace(payload(one, verified_at=fresh_now), fresh_now, private_lock=lock)
    assert civic.snapshot(fresh_now)[0]["id"] == "park-hearing"


def test_invalid_or_old_replacement_cannot_clear_fresh_notices(store):
    civic, lock = store
    raw = payload(meeting())
    original = civic.replace(raw, NOW, private_lock=lock)
    assert civic.replace(raw, NOW, private_lock=lock) == original
    with pytest.raises(ValueError, match="older than or conflicts"):
        civic.replace(payload(), NOW, private_lock=lock)
    with pytest.raises(ValueError, match="older than or conflicts"):
        civic.replace(payload(verified_at=NOW - timedelta(seconds=1)), NOW, private_lock=lock)
    with pytest.raises(ValueError, match="official HTTPS"):
        civic.replace(payload(meeting(), meeting(id="bad", source_url="https://evil.invalid/")), NOW, private_lock=lock)
    assert civic.status(NOW) == original
    then = NOW + timedelta(minutes=1)
    assert civic.replace(payload(verified_at=then), then, private_lock=lock)["visible"] == 0
    assert civic.snapshot(then) == []


@pytest.mark.parametrize("updates", [
    {"source_url": "http://www.fwb.org/agenda"},
    {"source_url": "https://www.fwb.org.evil.invalid/agenda"},
    {"source_url": "https://user@www.fwb.org/agenda"},
    {"source_url": "https://www.fwb.org:444/agenda"},
    {"source_url": "https://www.cityofdestin.com/agenda"},
    {"source_url": "https://www.fwb.org/agenda\x7f"},
    {"meeting_at": "2026-12-09T16:00:00"},
    {"meeting_at": "9999-12-31T23:59:59-06:00"},
    {"venue": None},
    {"comment_deadline": "2026-12-09T16:00:00-06:00"},
    {"summary": "text\u202e goes right to left"},
])
def test_rejects_invalid_sources_times_and_labels(updates):
    with pytest.raises(ValueError):
        parse_submission(payload(meeting(**updates)))


def test_rejects_oversized_or_ambiguous_json():
    with pytest.raises(ValueError):
        parse_submission(b" " * (MAX_BYTES + 1))
    with pytest.raises(ValueError):
        parse_submission(b'{"schema":1,"schema":1,"verified_at":"2026-12-08T18:30:00Z","alerts":[]}')
    with pytest.raises(ValueError, match="distinct IDs"):
        parse_submission(payload(meeting(), meeting()))


def test_online_only_participation_and_malformed_snapshot_rows():
    online = meeting(meeting_at=None, venue=None, comment_deadline="2026-12-09T16:00:00-06:00",
                     comment_url="https://www.fwb.org/public-comment")
    [saved] = parse_submission(payload(online))["alerts"]
    assert visible_alerts([saved, {"id": "bad", "meeting_at": "2026-12-09T16:00:00-06:00"}], NOW) == [saved]
    assert visible_alerts([saved], datetime(2026, 12, 9, 22, tzinfo=timezone.utc)) == []


def test_cli_refuses_demo_and_checks_replacement_from_private_stdin(tmp_path, capsys, monkeypatch):
    cli = ["--data-dir", str(tmp_path), "civic-alerts"]
    current = datetime.now(timezone.utc)
    row = meeting(meeting_at=(current + timedelta(hours=8)).isoformat())
    raw = payload(row, verified_at=current)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
    assert main([*cli, "replace"]) == 1
    assert "Turn off Demo" in capsys.readouterr().err
    assert not (tmp_path / FILE).exists()
    assert main([*cli, "status"]) == 0
    assert json.loads(capsys.readouterr().out) == {"state": "demo", "visible": 0}

    ConfigStore(tmp_path).update({"demo": False})
    assert main([*cli, "replace"]) == 0
    installed = capsys.readouterr().out
    assert main([*cli, "status"]) == 0
    status = capsys.readouterr().out
    assert row["title"] not in installed + status and row["source_url"] not in installed + status
    assert json.loads(installed) == json.loads(status)
    assert json.loads(status)["visible"] == 1
