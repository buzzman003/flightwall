"""Anonymous counts, shared approvals, and reservation-before-send behavior."""

from base64 import b64decode, b64encode
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from types import SimpleNamespace

from PIL import Image
import pytest

from flightwall import camera_count as counting
from flightwall.config import private_json
from integrations.home_assistant.custom_components.flightwall_highlights import _activity_rows, counts


NOW = datetime(2026, 12, 6, 19, tzinfo=timezone.utc)
EVENT = "1" * 32
OTHER = "2" * 32
KEY = "sk-" + "x" * 24
CONFIG = {"camera_group_count_enabled": True, "demo": False, "guest_mode": False}


def _image():
    output = BytesIO()
    image = Image.new("RGB", (256, 144), "gray")
    exif = image.getexif()
    exif[270] = "Private description"
    image.save(output, "JPEG", exif=exif)
    return b64encode(output.getvalue()).decode("ascii")


def _request(directory, event=EVENT, stamp=NOW, *, indexed=True, frames=None):
    requests = {"schema": 1, "id": event, "at": (stamp - timedelta(minutes=10)).isoformat(),
                "requested_at": stamp.isoformat(), "frames": frames if frames is not None else [_image(), _image()]}
    private_json(directory / counting.REQUEST_FILE, requests)
    private_json(directory / "index.json", {"schema": 4, "sampled_at": stamp.isoformat(), "events": [
        {"id": event if indexed else OTHER, "at": requests["at"], "camera": "Private test camera",
         "highlight": True, "people": None}]})
    return requests


def _response(people=2, input_tokens=830):
    return {"model": counting.MODEL, "status": "completed", "service_tier": "default",
            "usage": {"input_tokens": input_tokens, "output_tokens": 6, "total_tokens": input_tokens + 6},
            "output": [{"type": "message", "role": "assistant", "content": [
                {"type": "output_text", "text": json.dumps({"people": people})}]}]}


@pytest.fixture
def worker(tmp_path):
    data = tmp_path / "data"
    data.mkdir(mode=0o700)
    exchange = tmp_path / "ha-exchange"
    exchange.mkdir(mode=0o700)
    key = data / "openai.key"
    key.touch(mode=0o600)
    key.write_text(KEY)
    config = CONFIG.copy()
    return counting.CameraGroupCount(data, lambda: config, nullcontext, exchange=exchange), config


def test_transient_approval_and_bounded_anonymous_request(worker, monkeypatch):
    source, config = worker
    sample = _request(source.exchange)
    sent = []

    def fake(path, key, payload, *, max_request_bytes):
        assert path == "/v1/responses" and key == KEY and max_request_bytes == counting.MAX_REQUEST_BYTES
        assert json.loads((source.data_dir / counting.LEDGER_FILE).read_text())["reserved_cents"] == 1
        assert payload["model"] == counting.MODEL and payload["store"] is False
        public = json.dumps(payload)
        assert not any(value in public for value in (EVENT, sample["at"], "Private test camera"))
        for frame in payload["input"][0]["content"][1:]:
            assert frame["detail"] == "low"
            with Image.open(BytesIO(b64decode(frame["image_url"].split(",", 1)[1]))) as image:
                assert not image.getexif() and image.size == (256, 144)
        sent.append(payload)
        return _response()

    monkeypatch.setattr(counting, "request_json", fake)
    source.poll(NOW)
    source.poll(NOW + timedelta(seconds=2))
    assert len(sent) == 1
    assert counts._policy(json.loads((source.exchange / counting.POLICY_FILE).read_text()), NOW) == (True, True)
    data = json.loads((source.exchange / counting.RESULTS_FILE).read_text())
    assert counts._counts(data, NOW) == {(EVENT, datetime.fromisoformat(sample["at"])): 2}
    config["guest_mode"] = True
    source.poll(NOW + timedelta(seconds=3))
    assert not (source.exchange / counting.POLICY_FILE).exists()
    assert not (source.exchange / counting.RESULTS_FILE).exists()


def test_budget_is_separate_fail_closed_and_rolls_in_utc(worker, monkeypatch):
    source, _ = worker
    _request(source.exchange, stamp=NOW)
    calls = []
    monkeypatch.setattr(counting, "request_json", lambda *a, **k: calls.append(True) or _response())
    ledger = source.data_dir / counting.LEDGER_FILE
    private_json(ledger, {"schema": 1, "month": NOW.strftime("%Y-%m"), "reserved_cents": 5000,
                          "halted": False, "counts": {}})
    source.poll(NOW)
    assert not calls
    policy = json.loads((source.exchange / counting.POLICY_FILE).read_text())
    assert counts._policy(policy, NOW) == (True, False)
    ledger.write_text("invalid")
    source.poll(NOW)
    assert not calls and not (source.exchange / counting.POLICY_FILE).exists()
    private_json(ledger, {"schema": 1, "month": "2026-11", "reserved_cents": 5000,
                          "halted": True, "counts": {}})
    source.poll(NOW)
    assert len(calls) == 1
    assert json.loads(ledger.read_text())["reserved_cents"] == 1


def test_bad_provider_usage_stops_further_sends_and_keeps_clips_browsable(worker, monkeypatch):
    source, _ = worker
    _request(source.exchange)
    calls = []
    monkeypatch.setattr(counting, "request_json", lambda *a, **k: calls.append(True) or _response(input_tokens=9999))
    source.poll(NOW)
    _request(source.exchange, OTHER, NOW + timedelta(seconds=3))
    source.poll(NOW + timedelta(seconds=3))
    assert len(calls) == 1
    ledger = json.loads((source.data_dir / counting.LEDGER_FILE).read_text())
    assert ledger["halted"] and ledger["counts"][EVENT]["people"] is None


def test_expired_unindexed_and_invalid_image_samples_cost_nothing(worker, monkeypatch):
    source, _ = worker
    monkeypatch.setattr(counting, "request_json", lambda *a, **k: pytest.fail("Unexpected paid request"))
    _request(source.exchange, stamp=NOW - timedelta(seconds=55))
    source.poll(NOW)
    _request(source.exchange, indexed=False)
    source.poll(NOW)
    _request(source.exchange, frames=[b64encode(b"not a frame").decode("ascii")])
    source.poll(NOW)
    assert not (source.data_dir / counting.LEDGER_FILE).exists()


def test_no_false_merges_across_confirmed_group_changes_or_cameras():
    sampled = [(0, 1, "a"), (25, 1, "a"), (35, 1, "b"), (45, None, "a"),
               (75, 2, "a"), (90, 2, "a"), (100, 3, "a"), (120, 1, "a"), (800, 1, "a")]
    clips = []
    found = {}
    for order, (seconds, people, camera) in enumerate(sampled):
        clip = SimpleNamespace(id=str(order), at=NOW - timedelta(seconds=seconds),
                               station=SimpleNamespace(serial="Station"),
                               row=SimpleNamespace(device_sn=camera), camera="Same camera label")
        clips.append(clip)
        found[clip.id, clip.at] = people
    rows = list(_activity_rows(clips, found))
    assert [row["people"] for row in rows] == [person for _, person, _ in sampled]
    assert [row["highlight"] for row in rows] == [True, False, True, False, True, False, True, True, True]
