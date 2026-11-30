from datetime import datetime, timedelta, timezone
import json
import os
import stat

import pytest

from flightwall.host_checkin import HOST_CHECKIN_FILE, HostCheckinError, host_checkin_active, store_host_checkin
from flightwall.presence import PresenceStore


NOW = datetime(2026, 11, 29, 22, 30, tzinfo=timezone.utc)


@pytest.fixture
def setup(tmp_path):
    config = {"demo": False, "guest_mode": False, "presence_enabled": True,
              "presence_ttl_minutes": 480, "home_briefing_enabled": True}
    store = PresenceStore(tmp_path, lambda: config)
    token = store.rotate("chris")
    yesterday = NOW - timedelta(days=1)
    store.update("chris", {"state": "home", "observed_at": yesterday.isoformat()}, now=yesterday)
    return config, store, token


def test_manual_tv_confirmation_does_not_change_phone_state(tmp_path, setup):
    config, store, token = setup
    before = store.path.read_bytes()
    presence = store.snapshot(NOW)
    assert presence["chris"]["state"] == "unknown"
    assert host_checkin_active(tmp_path, config, presence, NOW) is None

    expires = store_host_checkin(tmp_path, config, presence, NOW)
    assert expires == NOW + timedelta(hours=8)
    assert host_checkin_active(tmp_path, config, presence, NOW) == expires
    assert host_checkin_active(tmp_path, config, presence, expires) is None
    assert host_checkin_active(tmp_path, config, presence, NOW - timedelta(seconds=1)) is None
    assert store.snapshot(NOW) == presence
    assert store.path.read_bytes() == before
    flag = tmp_path / HOST_CHECKIN_FILE
    assert token not in flag.read_text(encoding="ascii")
    if os.name != "nt":
        assert stat.S_IMODE(flag.stat().st_mode) == 0o600


def test_newer_phone_report_ends_manual_confirmation_even_if_later_state_unknown(tmp_path, setup):
    config, store, _ = setup
    store_host_checkin(tmp_path, config, store.snapshot(NOW), NOW)
    for minutes, state in ((1, "away"), (2, "unknown")):
        now = NOW + timedelta(minutes=minutes)
        store.update("chris", {"state": state, "observed_at": now.isoformat()}, now=now)
        assert host_checkin_active(tmp_path, config, store.snapshot(now), now) is None
    with pytest.raises(HostCheckinError, match="at or after"):
        store_host_checkin(tmp_path, config, store.snapshot(now), now)


def test_ttl_and_live_private_settings_still_apply(tmp_path, setup):
    config, store, _ = setup
    presence = store.snapshot(NOW)
    config["presence_ttl_minutes"] = 1440
    assert store_host_checkin(tmp_path, config, presence, NOW) == NOW + timedelta(hours=8)
    config["presence_ttl_minutes"] = 30
    assert host_checkin_active(tmp_path, config, presence, NOW) == NOW + timedelta(minutes=30)
    for key, value in (("demo", True), ("guest_mode", True), ("presence_enabled", False),
                       ("home_briefing_enabled", False)):
        disabled = config | {key: value}
        with pytest.raises(HostCheckinError, match="live display"):
            store_host_checkin(tmp_path, disabled, presence, NOW)
        assert host_checkin_active(tmp_path, disabled, presence, NOW) is None


def test_confirmation_rejects_rotated_pairing_and_modified_flag(tmp_path, setup):
    config, store, _ = setup
    presence = store.snapshot(NOW)
    store_host_checkin(tmp_path, config, presence, NOW)
    flag = tmp_path / HOST_CHECKIN_FILE
    original = json.loads(flag.read_text(encoding="ascii"))
    flag.write_text(json.dumps(original | {"confirmed_at": (NOW - timedelta(minutes=1)).isoformat()}),
                    encoding="ascii")
    assert host_checkin_active(tmp_path, config, presence, NOW) is None
    flag.write_text(json.dumps(original), encoding="ascii")
    assert host_checkin_active(tmp_path, config, presence, NOW) is not None
    store.rotate("chris")
    assert host_checkin_active(tmp_path, config, store.snapshot(NOW), NOW) is None
    store.token_path("chris").unlink()
    with pytest.raises(HostCheckinError, match="Chris phone pairing"):
        store_host_checkin(tmp_path, config, store.snapshot(NOW), NOW)
