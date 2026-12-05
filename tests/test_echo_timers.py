from datetime import datetime, timedelta, timezone
import json
import os

import pytest

from flightwall.echo_timers import EchoTimers, FILE, FOLDER, MAX_BYTES


NOW = datetime(2026, 12, 5, 14, 30, tzinfo=timezone.utc)


def fixture_timer(label="Pasta", end=120):
    return {"id": "echo-" + "f" * 32, "label": label, "ends_at": (NOW + timedelta(seconds=end)).isoformat()}


def fixture_sample(seconds=0, **updates):
    return {"schema": 1, "sampled_at": (NOW + timedelta(seconds=seconds)).isoformat(),
            "timers": [fixture_timer()], **updates}


@pytest.fixture
def exchange(tmp_path):
    directory = tmp_path / FOLDER
    directory.mkdir(mode=0o700)
    return directory / FILE


def publish(exchange, sample):
    exchange.write_text(json.dumps(sample), encoding="utf-8")
    exchange.chmod(0o600)


def test_fresh_deadline_cancellation_and_replay(exchange):
    mirror = EchoTimers(exchange.parent.parent)
    earlier = fixture_sample()
    publish(exchange, earlier)
    assert mirror.visible(0, NOW, permitted=True) == earlier["timers"]
    publish(exchange, fixture_sample(1, timers=[]))
    assert mirror.visible(1, NOW + timedelta(seconds=1), permitted=True) == []
    publish(exchange, earlier)
    assert mirror.visible(2, NOW + timedelta(seconds=2), permitted=True) == []
    resumed = fixture_sample(3, timers=[fixture_timer("Resume")])
    publish(exchange, resumed)
    assert mirror.visible(3, NOW + timedelta(seconds=3), permitted=True) == resumed["timers"]


def test_mirror_expires_per_frame_before_poll_and_hides_unconfirmed_completion(exchange):
    mirror = EchoTimers(exchange.parent.parent)
    sample = fixture_sample(-1, timers=[fixture_timer(end=10)])
    publish(exchange, sample)
    assert mirror.visible(0, NOW, permitted=True) == sample["timers"]
    assert mirror.visible(9.5, NOW + timedelta(seconds=9.5), permitted=True) == sample["timers"]
    assert mirror.visible(10, NOW + timedelta(seconds=10), permitted=True) == []
    publish(exchange, fixture_sample(11))
    assert mirror.visible(100.5, NOW + timedelta(seconds=100.5), permitted=True)
    assert mirror.visible(101, NOW + timedelta(seconds=101), permitted=True) == []
    assert mirror.visible(101.25, NOW + timedelta(seconds=100.8), permitted=True) == []


def test_missing_sample_hides_and_cannot_resume_without_fresh_data(exchange):
    mirror = EchoTimers(exchange.parent.parent)
    sample = fixture_sample()
    publish(exchange, sample)
    assert mirror.visible(0, NOW, permitted=True)
    exchange.unlink()
    assert mirror.visible(1, NOW + timedelta(seconds=1), permitted=True) == []
    publish(exchange, sample)
    assert mirror.visible(2, NOW + timedelta(seconds=2), permitted=True) == []
    publish(exchange, fixture_sample(3))
    assert mirror.visible(3, NOW + timedelta(seconds=3), permitted=True)
    assert mirror.visible(3.1, NOW + timedelta(seconds=3.1), permitted=False) == []


@pytest.mark.parametrize("sample", [
    fixture_sample(schema=True),
    fixture_sample(6),
    fixture_sample(-90),
    fixture_sample(timers=[fixture_timer(), fixture_timer()]),
    fixture_sample(timers=[fixture_timer("multi\nline")]),
    fixture_sample(timers=[fixture_timer() | {"ends_at": "2026-12-05T09:31:00-05:00"}]),
    fixture_sample(timers=[fixture_timer() | {"device": "not allowed"}]),
    fixture_sample(timers=[fixture_timer(end=0)]),
])
def test_invalid_sample_fails_closed(exchange, sample):
    publish(exchange, sample)
    assert EchoTimers(exchange.parent.parent).visible(0, NOW, permitted=True) == []


def test_oversized_or_ambiguous_json_fails_closed(exchange):
    exchange.write_bytes(b" " * (MAX_BYTES + 1))
    exchange.chmod(0o600)
    assert EchoTimers(exchange.parent.parent).visible(0, NOW, permitted=True) == []
    exchange.write_text(json.dumps(fixture_sample())[:-1] + ', "schema": 1}')
    assert EchoTimers(exchange.parent.parent).visible(0, NOW, permitted=True) == []


@pytest.mark.skipif(os.name != "posix", reason="POSIX sharing checks")
def test_shared_or_linked_files_fail_closed(exchange):
    publish(exchange, fixture_sample())
    mirror = EchoTimers(exchange.parent.parent)
    exchange.chmod(0o644)
    assert mirror.visible(0, NOW, permitted=True) == []
    exchange.chmod(0o600)
    exchange.parent.chmod(0o755)
    assert mirror.visible(1, NOW, permitted=True) == []
    exchange.parent.chmod(0o700)
    target = exchange.with_name("outside.json")
    exchange.rename(target)
    exchange.symlink_to(target)
    assert mirror.visible(2, NOW, permitted=True) == []
