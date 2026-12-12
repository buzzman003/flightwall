from datetime import datetime, timedelta, timezone
import json
from unittest.mock import Mock, patch

from flightwall.backend import Runtime
from flightwall.config import DEFAULTS
from flightwall.display import entry_render_state, fresh_household_status
from flightwall.home_briefing import HomeBriefing, SEED_FILE, TV_PERMISSIONS, visible_sections, voice_payload, voice_summary
from flightwall.household_policy import build_rotation, guest_operations_summary


NOW = datetime(2026, 11, 28, 5, 45, tzinfo=timezone.utc)
ZONE = "America/Chicago"
CFG = DEFAULTS | {"demo": False, "presence_enabled": True, "home_briefing_enabled": True,
                  "guest_ops_enabled": True, "timezone": ZONE}


def four_days(today="2026-11-27"):
    day = datetime.fromisoformat(today).date()
    return [{"date": (day + timedelta(days=i)).isoformat(), "arrivals": i, "departures": 0}
            for i in range(4)]


def test_headlines_rotate_at_six_local_and_keep_polling_every_thirty_minutes(tmp_path):
    early = datetime(2026, 11, 29, 11, 59, tzinfo=timezone.utc)
    boundary = early + timedelta(minutes=1)

    def story(title, stamp):
        return {"title": title, "source": "NPR", "date": "2026-11-29", "published_at": stamp.isoformat()}

    earlier = [story(f"Morning story {i}", early - timedelta(minutes=i + 1)) for i in range(6)]
    newer = [story(f"Other story {i}", early - timedelta(minutes=i + 7)) for i in range(6)]
    unused = [story(f"Unused story {i}", early - timedelta(minutes=i + 13)) for i in range(5)]
    latest = story("New in the feed", boundary + timedelta(minutes=4))
    pool = earlier + newer + unused
    fetch = Mock(side_effect=[pool, pool, [latest] + pool, [], [latest] + pool])
    briefing = HomeBriefing(tmp_path, lambda: CFG)
    with patch("flightwall.home_briefing.PUBLIC_SECTIONS", {"headlines": fetch}):
        briefing.refresh(early, allow_host=False)
        assert briefing.snapshot(early, CFG)["headlines"]["rows"] == earlier
        briefing.refresh(boundary, allow_host=False)
        assert briefing.snapshot(boundary, CFG)["headlines"]["rows"] == newer
        briefing.refresh(boundary + timedelta(minutes=29), allow_host=False)
        assert fetch.call_count == 2
        briefing.refresh(boundary + timedelta(minutes=30), allow_host=False)
        current = briefing.snapshot(boundary + timedelta(minutes=30), CFG)["headlines"]
        assert current["rows"] == newer
        briefing.refresh(boundary + timedelta(hours=1), allow_host=False)
        assert briefing.snapshot(boundary + timedelta(hours=1), CFG)["headlines"] == current
        midday = boundary + timedelta(hours=6)
        briefing.refresh(midday, allow_host=False)
        assert briefing.snapshot(midday, CFG)["headlines"]["rows"] == [latest] + unused
        assert fetch.call_count == 5


def test_headlines_require_recent_publication_timestamps_when_provided():
    stamp = NOW - timedelta(minutes=2)
    recent = {"title": "Recent", "source": "NPR", "date": "2026-11-27",
              "published_at": stamp.isoformat().replace("+00:00", "Z")}
    future = recent | {"title": "Future", "published_at": (NOW + timedelta(minutes=2)).isoformat()}
    stale = recent | {"title": "Stale", "date": "2026-11-26",
                      "published_at": (NOW - timedelta(hours=25)).isoformat()}
    wrong_day = recent | {"title": "Date mismatch", "date": "2026-11-26"}
    sections = {"headlines": {"synced": NOW.isoformat(), "rows": [recent, future, stale, wrong_day]}}
    assert visible_sections(sections, NOW, ZONE)["headlines"]["rows"] == [
        recent | {"published_at": stamp.isoformat()}
    ]


def test_seed_projects_four_days_with_no_private_fields_and_expires(tmp_path):
    rows = four_days()
    rows[0]["sensitive"] = "synthetic private data"
    (tmp_path / SEED_FILE).write_text(json.dumps({"synced": NOW.isoformat(), "rows": rows}), encoding="utf-8")
    source = HomeBriefing(tmp_path, lambda: CFG)
    actual = source.snapshot(NOW, CFG)
    assert actual["guest_ops"]["rows"] == four_days()
    assert not source.snapshot(NOW + timedelta(minutes=15), CFG)
    assert not source.snapshot(NOW, CFG | {"guest_ops_enabled": False})
    operations = {"rows": four_days("2026-11-28"), "synced": NOW.isoformat()}
    assert not visible_sections({"guest_ops": operations}, NOW + timedelta(hours=2), ZONE)


def test_provider_results_never_survive_account_change_or_use_private_identifiers(tmp_path):
    source = HomeBriefing(tmp_path, lambda: CFG)
    key = tmp_path / "hospitable.key"
    key.write_text("test-credential-one", encoding="utf-8")
    with patch("flightwall.home_briefing.PUBLIC_SECTIONS", {}), \
            patch("flightwall.home_briefing.fetch_operations", return_value=four_days()) as fetch:
        source.refresh(NOW)
        source.refresh(NOW + timedelta(minutes=1))
        assert fetch.call_count == 1
        assert source.snapshot(NOW, CFG)["guest_ops"]["rows"] == four_days()
        key.write_text("test-credential-two", encoding="utf-8")
        assert source.snapshot(NOW, CFG) == {}
        source.refresh(NOW + timedelta(minutes=1))
        assert fetch.call_count == 2
    assert "binding" not in json.dumps(source.snapshot(NOW + timedelta(minutes=1), CFG))
    assert sorted(p.name for p in tmp_path.iterdir()) == ["hospitable.key"]


def test_maintenance_status_excludes_home_briefing(tmp_path):
    runtime = Runtime(tmp_path, tmp_path / "install")
    sample = runtime.display_status(NOW) | {"home_briefing": {"guest_ops": {"rows": four_days()}}}
    with patch.object(runtime, "display_status", return_value=sample):
        assert "home_briefing" not in runtime.status(NOW)


def test_host_summary_uses_tv_flags_and_expires_with_host_presence(tmp_path):
    config = CFG | dict.fromkeys(TV_PERMISSIONS, True)
    runtime = Runtime(tmp_path, tmp_path / "install")
    home = {"chris": {"state": "home", "stale": False, "last_seen": NOW.isoformat()}}
    details = {"guest_ops": {"synced": NOW.isoformat(), "detail": True, "day": "2026-11-27", "rows": [
        {"date": "2026-11-27", "kind": "departure", "guest": "Sample",
         "listing": "Sample Inn", "platform": "Vrbo"},
        {"date": "2026-11-28", "kind": "arrival", "guest": "Example",
         "listing": "Sample Inn", "platform": "Airbnb"},
    ]}}
    with patch.object(runtime.config, "get", return_value=config), \
            patch.object(runtime, "snapshot", return_value={"demo": False}), \
            patch.object(runtime.presence, "snapshot", return_value=home), \
            patch.object(runtime.home_briefing, "snapshot", return_value=details):
        status = runtime.display_status(NOW) | {"backend_available": True}
        assert all(status["config"][key] is True for key in TV_PERMISSIONS)
        maintenance = runtime.status(NOW)
        assert all(key not in maintenance["config"] for key in TV_PERMISSIONS)
        assert "guest_ops_focus" not in maintenance

    tv_config = status["config"]
    deck = build_rotation(status, tv_config, NOW)
    assert "guest_ops" in {entry["view"] for entry in deck}
    entry = next(entry for entry in deck if entry["view"] == "guest_summary")
    state = entry_render_state(status, tv_config, entry, NOW)
    summary = guest_operations_summary(state, tv_config, NOW)
    assert [row["date"] for row in summary["rows"]] == ["2026-11-28"]
    assert [row["arrivals"] for row in summary["rows"]] == [1]
    assert [row["departures"] for row in summary["rows"]] == [0]
    assert not guest_operations_summary(state, tv_config | {"guest_mode": True}, NOW)
    assert not guest_operations_summary(state | {"backend_available": False}, tv_config, NOW)
    expired = fresh_household_status(status, tv_config, NOW + timedelta(minutes=90))
    assert not guest_operations_summary(expired, tv_config, NOW + timedelta(minutes=90))


def test_host_details_are_opt_in_bound_to_account_and_projected(tmp_path):
    config = CFG | {"guest_ops_details_enabled": True, "guest_ops_support_mail_enabled": True}
    source = HomeBriefing(tmp_path, lambda: config)
    key = tmp_path / "hospitable.key"
    key.write_text("test-credential-one", encoding="utf-8")
    details = {"guest_ops": [{"date": "2026-11-27", "kind": "departure", "guest": "Sample Guest",
                              "listing": "Sample Inn", "platform": "vrbo", "email": "sensitive"}],
               "guest_staying": [], "guest_messages": []}
    support = [{"date": "2026-11-27", "kind": "support", "platform": "Airbnb"}]
    with patch("flightwall.home_briefing.PUBLIC_SECTIONS", {}), \
            patch("flightwall.home_briefing.fetch_host_operations", return_value=details) as fetch, \
            patch("flightwall.host_support_mail.fetch_airbnb_support", return_value=support) as mail:
        source.refresh(NOW)
        source.refresh(NOW + timedelta(minutes=1))
        assert fetch.call_count == mail.call_count == 1
        actual = source.snapshot(NOW, config)
        assert actual["guest_ops"]["rows"][0]["listing"] == "Sample Inn"
        assert actual["guest_staying"]["rows"] == []
        assert actual["guest_messages"]["rows"][0]["source"] == "airbnb_mail"
        assert "sensitive" not in json.dumps(actual)
        assert "guest_messages" not in source.snapshot(NOW, config | {"guest_ops_support_mail_enabled": False})
        assert not source.snapshot(NOW, config | {"guest_ops_details_enabled": False})
        assert not source.snapshot(NOW + timedelta(minutes=15), config)  # midnight
        key.write_text("test-credential-two", encoding="utf-8")
        assert not source.snapshot(NOW, config)


def test_detailed_host_refresh_retries_missing_message_section_once(tmp_path):
    config = CFG | {"guest_ops_details_enabled": True, "guest_message_summaries_enabled": True}
    source = HomeBriefing(tmp_path, lambda: config)
    (tmp_path / "hospitable.key").write_text("test-credential", encoding="utf-8")
    with patch("flightwall.home_briefing.PUBLIC_SECTIONS", {}), \
            patch("flightwall.home_briefing.fetch_host_operations", return_value={"guest_ops": []}) as fetch:
        source.refresh(NOW)
        source.refresh(NOW + timedelta(seconds=89))
        assert fetch.call_count == 1
        source.refresh(NOW + timedelta(seconds=90))
        source.refresh(NOW + timedelta(minutes=5))
        assert fetch.call_count == 2
        fetch.return_value = {"guest_ops": [], "guest_messages": []}
        source.refresh(NOW + timedelta(minutes=17))
        source.refresh(NOW + timedelta(minutes=19))
        assert fetch.call_count == 3


def test_pending_guest_requests_prioritize_urgent_and_clear_on_failed_check(tmp_path):
    config = CFG | {"guest_ops_details_enabled": True, "guest_message_summaries_enabled": True}
    source = HomeBriefing(tmp_path, lambda: config)
    (tmp_path / "hospitable.key").write_text("test-credential", encoding="utf-8")
    now = NOW - timedelta(hours=2)
    pending = {"date": "2026-11-27", "kind": "pending"}
    reply = {"topic": "parking", "action": "reply"}
    rows = [pending | {"message_brief": {"topic": "checked_out", "action": "notice"}},
            pending | {"date": "2026-11-18", "message_brief": reply},
            pending | {"message_brief": reply},
            pending | {"message_brief": reply | {"urgent": True}}]
    with patch("flightwall.home_briefing.PUBLIC_SECTIONS", {}), \
            patch("flightwall.home_briefing.fetch_host_operations",
                  side_effect=[{"guest_ops": [], "guest_messages": rows}, OSError, {"guest_messages": []}]) as fetch:
        source.refresh(now)
        shown = source.snapshot(now, config)["guest_messages"]["rows"]
        assert len(shown) == 3 and shown[0]["message_brief"]["urgent"] is True
        assert shown[-1]["message_brief"]["action"] == "notice"
        later = now + timedelta(minutes=15)
        source.refresh(later)
        assert "guest_messages" not in source.snapshot(later, config)
        source.refresh(later + timedelta(seconds=90))
        assert fetch.call_count == 3


def test_guest_text_summary_requires_opt_in_and_stays_out_of_voice_projection(tmp_path):
    config = CFG | {"guest_ops_details_enabled": True, "guest_message_summaries_enabled": True}
    callback = Mock()
    source = HomeBriefing(tmp_path, lambda: config, message_summary=callback)
    (tmp_path / "hospitable.key").write_text("test-credential", encoding="utf-8")
    body = {"guest_ops": [], "guest_messages": [
        {"date": "2026-11-27", "kind": "pending", "guest": "Sample",
         "message_brief": {"summary": "Guest reports that the washer stopped mid-cycle.", "action": "investigate"}}]}
    with patch("flightwall.home_briefing.PUBLIC_SECTIONS", {}), \
            patch("flightwall.home_briefing.fetch_host_operations", return_value=body) as fetch:
        source.refresh(NOW)
        assert fetch.call_args.kwargs["message_summary"] is callback
        assert "message_text_summary" not in fetch.call_args.kwargs
        assert "message_brief" not in source.snapshot(NOW, config)["guest_messages"]["rows"][0]
        config["guest_message_text_ai_enabled"] = True
        source.refresh(NOW + timedelta(seconds=5))
        assert fetch.call_args.kwargs["message_text_summary"] is callback.summarize_text
        now = NOW + timedelta(seconds=5)
        snapshot = source.snapshot(now, config)
        assert snapshot["guest_messages"]["rows"][0]["message_brief"]["action"] == "investigate"
        assert "washer" not in json.dumps(voice_summary(snapshot, datetime.fromisoformat("2026-11-27").date()))
        assert "message_brief" not in source.snapshot(
            now, config | {"guest_message_text_ai_enabled": False})["guest_messages"]["rows"][0]


def test_voice_projection_contains_only_public_headlines_and_counts():
    today = datetime.fromisoformat("2026-11-27").date()
    sections = {"guest_ops": {"detail": True, "rows": [{"date": today.isoformat(), "kind": "departure", "guest": "Confidential"}]},
                "guest_staying": {"rows": [{"date": today.isoformat(), "listing": "Confidential"}]},
                "headlines": {"rows": [{"title": "Public story", "source": "BBC"}]},
                "guest_messages": {"rows": [{"kind": "support", "guest": "Confidential"}]}}
    summary = voice_summary(sections, today)
    assert summary == {"headlines": [{"title": "Public story", "source": "BBC"}],
                       "guest_ops": {"today": {"arrivals": 0, "departures": 1},
                                     "tomorrow": {"arrivals": 0, "departures": 0}, "staying": 1}}
    summary["guest_ops"]["today"]["guest"] = "Confidential"
    summary["guest_messages"] = sections["guest_messages"]
    assert "Confidential" not in json.dumps(voice_payload(summary))


def test_runtime_voice_briefing_requires_fresh_home_and_guest_mode_off(tmp_path):
    runtime = Runtime(tmp_path, tmp_path / "install")
    home = {"chris": {"state": "home", "stale": False, "last_seen": NOW.isoformat()}}
    sections = {"guest_ops": {"rows": four_days()}}
    with patch.object(runtime.config, "get", return_value=CFG) as get, \
            patch.object(runtime, "snapshot", return_value={"demo": False}), \
            patch.object(runtime.presence, "snapshot", return_value=home) as presence, \
            patch.object(runtime.home_briefing, "snapshot", return_value=sections):
        assert runtime.get_voice_briefing(NOW)["guest_ops"]["today"]["arrivals"] == 0
        presence.return_value = {"chris": {"state": "away", "stale": False}}
        assert runtime.get_voice_briefing(NOW) == {}
        presence.return_value = home
        get.return_value = CFG | {"guest_mode": True}
        assert runtime.get_voice_briefing(NOW) == {}


def test_unknown_phone_fallback_keeps_only_public_rows_and_expires_while_paused(tmp_path):
    config = CFG | {"home_briefing_public_fallback_enabled": True}
    runtime = Runtime(tmp_path, tmp_path / "install")
    runtime.presence.rotate("chris")
    public = {"synced": NOW.isoformat(), "rows": [
        {"date": "2026-11-27", "title": "Public news", "source": "NPR"}]}
    (tmp_path / SEED_FILE).write_text(json.dumps({"synced": NOW.isoformat(), "rows": four_days()}), encoding="utf-8")
    runtime.home_briefing.sections = {"headlines": public}
    with patch.object(runtime.config, "get", return_value=config), \
            patch.object(runtime, "snapshot", return_value={"demo": False, "flights": []}):
        status = runtime.display_status(NOW) | {"backend_available": True}
        assert set(status["home_briefing"]) == {"headlines"}
        assert not status["household_context"]["chris_home"]
        assert "public_briefing_fallback_until" not in runtime.status(NOW)
        assert runtime.get_voice_briefing(NOW) == {}
        assert "home_briefing" not in fresh_household_status(status, status["config"], NOW + timedelta(seconds=30))
        with patch("flightwall.home_briefing.PUBLIC_SECTIONS", {}), \
                patch.object(runtime.home_briefing, "_token") as read_token:
            runtime.home_briefing.refresh(NOW, allow_host=False)
            read_token.assert_not_called()


def test_host_checkin_restores_tv_only_and_ends_with_new_away_report(tmp_path):
    from flightwall.host_checkin import store_host_checkin

    runtime = Runtime(tmp_path, tmp_path / "install")
    runtime.config.update({"demo": False, "presence_enabled": True, "guest_ops_enabled": True, "timezone": ZONE})
    runtime.presence.rotate("chris")
    (tmp_path / SEED_FILE).write_text(json.dumps({"synced": NOW.isoformat(), "rows": four_days()}), encoding="utf-8")
    with patch.object(runtime, "snapshot", return_value={"demo": False, "flights": []}):
        checkin = store_host_checkin(tmp_path, runtime.config.get(), runtime.presence.snapshot(NOW), NOW)
        status = runtime.display_status(NOW) | {"backend_available": True}
        assert status["host_checkin_until"] == checkin.isoformat()
        assert status["presence"]["chris"]["state"] == "unknown"
        assert not status["household_context"]["chris_home"]
        assert "guest_ops" in fresh_household_status(status, status["config"], NOW)["home_briefing"]
        assert "home_briefing" not in fresh_household_status(status, status["config"], NOW, backend_available=False)
        assert "home_briefing" not in fresh_household_status(status, status["config"] | {"guest_mode": True}, NOW)
        assert "host_checkin_until" not in runtime.status(NOW)
        assert runtime.get_voice_briefing(NOW) == {}
        later = NOW + timedelta(seconds=1)
        runtime.presence.update("chris", {"state": "away", "observed_at": later.isoformat()}, later)
        assert "home_briefing" not in runtime.display_status(later)
