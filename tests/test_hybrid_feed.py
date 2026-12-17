"""The paid provider establishes the leg, the shared free bucket fills in the surface."""
from datetime import datetime, timedelta, timezone
import gzip
import json
import os
from unittest.mock import patch
from urllib.error import HTTPError

import pytest

from flightwall.backend import Runtime
from flightwall.feeds import FlightFeeds, request_json
from flightwall.main import main


NOW = datetime(2026, 11, 4, 18, tzinfo=timezone.utc)
KEY = "fixture-adsb-only-credential"
TAIL = "N123AB"
FLIGHT = {"id": "op", "number": "DL123", "origin": "ATL", "destination": "VPS",
          "start": (NOW - timedelta(minutes=2)).isoformat(),
          "end": (NOW + timedelta(hours=1)).isoformat(), "deadhead": False}


def match(**kwargs):
    return {"fa_flight_id": "matched", "ident_iata": "DL123", "ident_icao": "DAL123",
            "registration": TAIL, "origin": {"code_iata": "ATL"}, "destination": {"code_iata": "VPS"},
            "scheduled_out": FLIGHT["start"], "scheduled_in": FLIGHT["end"],
            "actual_out": FLIGHT["start"], **kwargs}


def observed():
    return {"now": NOW.timestamp() * 1000, "ac": [
        {"r": TAIL, "hex": "abc123", "flight": "DAL123  ", "lat": 33.64, "lon": -84.425,
         "seen_pos": 1.2, "alt_baro": "ground", "gs": 14, "track": 84}]}


@pytest.fixture
def wall(tmp_path):
    app = Runtime(tmp_path / "state", tmp_path / "app")
    app.config.update({"demo": False, "airline": "DL", "flightaware_enabled": True,
                       "flightaware_household_gate_tracking_enabled": True, "flightaware_poll_seconds": 120,
                       "home_latitude": 32, "home_longitude": -87, "nearby_enabled": True,
                       "taxi_tracking_enabled": True})
    (app.data_dir / "flightaware.key").write_text("fixture-paid")
    (app.data_dir / "adsblol.key").write_text(KEY)
    app.snapshot = lambda: {"demo": False, "flights": [FLIGHT.copy()], "last_sync": NOW.isoformat()}
    return app


def poll(app, **fields):
    def respond(url, headers=None):
        if url.startswith("https://aeroapi.flightaware.com/"):
            assert headers == {"x-apikey": "fixture-paid"}
            return {} if url.endswith("/position") else {"flights": [match(**fields)]}
        assert url.startswith("https://api.adsb.lol/") and headers == {"x-api-key": KEY}
        return observed()

    with patch("flightwall.feeds.utcnow", return_value=NOW), patch("flightwall.feeds.request_json", side_effect=respond) as net:
        app.feeds.poll(app.config.get(), FLIGHT)
        return [c.args[0] for c in net.call_args_list]


def test_matched_operating_leg_to_private_tv(wall):
    urls = poll(wall)
    assert urls[-1] == "https://api.adsb.lol/v2/reg/" + TAIL
    assert len(urls) == 3 and all("aeroapi" in url for url in urls[:2])
    with patch("flightwall.feeds.request_json") as net:
        tv = wall.display_status(NOW)
        assert tv["operating_taxi"]["live"]["groundspeed"] == 14
        assert tv["operating_taxi"]["phase"] == "taxi_out"
        assert tv["operating_live"] is None
        assert "operating_taxi" not in wall.status(NOW)
        assert "taxi_tracking_enabled" not in wall.status(NOW)["config"]
        for secret in (KEY, TAIL, "abc123", "DAL123"):
            assert secret not in json.dumps(tv)
            assert all(secret not in p.read_text() for p in wall.data_dir.glob("*.json"))
        assert "operating_taxi" not in wall.display_status(NOW + timedelta(minutes=31))
        wall.config.update({"guest_mode": True})
        assert "operating_taxi" not in wall.display_status(NOW)
        net.assert_not_called()


def test_native_board_sleep_leaves_operating_taxi_and_datalink_polling_alone(wall):
    wall.feeds.observe_board("sleeping")
    with (patch.object(wall.feeds.datalink, "poll") as link,
          patch.object(wall.feeds, "_reserve_nearby_request", wraps=wall.feeds._reserve_nearby_request) as reserve):
        urls = poll(wall)
    assert urls[-1].endswith("/v2/reg/" + TAIL)
    link.assert_called_once()
    assert link.call_args.args[1] == FLIGHT
    assert reserve.call_count == 1 and reserve.call_args.kwargs["tracking"] is True


@pytest.mark.parametrize("change", [{"registration": None}, {"ident_icao": None}, {"blocked": True},
                                    {"diverted": True}, {"cancelled": True}, {"registration": "N12/other"}])
def test_no_target_lookup_without_trusted_match(wall, change):
    assert not any("/reg/" in url for url in poll(wall, **change))
    assert "operating_taxi" not in wall.display_status(NOW)


def test_wrong_leg_or_reassignment_drops_the_previous_fix(wall):
    poll(wall)
    feed, cfg = wall.feeds, wall.config.get()
    status = feed.operating_status
    assert feed.taxi_for_display(cfg, FLIGHT, status, NOW)
    assert not feed.taxi_for_display(cfg, FLIGHT | {"destination": "MIA"}, status, NOW)
    assert not feed.taxi_for_display(cfg, FLIGHT, status | {"provider_flight_id": "other"}, NOW)
    feed._match_taxi(cfg, FLIGHT, status, match(registration="N456CD"))
    assert not feed.taxi_for_display(cfg, FLIGHT, status, NOW)
    feed._poll_taxi(cfg, FLIGHT, NOW, False)
    assert feed._taxi_match is None
    with pytest.raises(ValueError):
        wall.config.update({"taxi_tracking_enabled": True}, remote=True)


def test_free_budget_survives_restarts_key_changes_and_prioritizes_taxi(tmp_path):
    feed = FlightFeeds(tmp_path)
    def seed(n):
        stamps = [(NOW - timedelta(seconds=60*i)).isoformat() for i in range(n, 0, -1)]
        (tmp_path / "adsblol-usage.json").write_text(json.dumps(
            {"schema_version": 1, "requested_at": stamps, "retry_until": None}))

    seed(280)
    assert feed._reserve_nearby_request(NOW, fast=True, priority=True) > 0
    assert feed._reserve_nearby_request(NOW, tracking=True) == 0
    assert FlightFeeds(tmp_path)._reserve_nearby_request(NOW, tracking=True) == 5
    seed(480)
    assert feed._reserve_nearby_request(NOW, tracking=True) > 0
    assert feed._reserve_nearby_request(NOW, tracking=True, keyed=True) == 0
    seed(959)
    assert feed._reserve_nearby_request(NOW, tracking=True, keyed=True) == 0
    for keyed in (True, False):
        assert FlightFeeds(tmp_path)._reserve_nearby_request(NOW + timedelta(minutes=1), tracking=True, keyed=keyed) > 0
    assert feed._reserve_nearby_request(NOW + timedelta(days=1), tracking=True) == 0


def test_rate_limits_protect_both_consumers_and_paths_are_fixed(tmp_path):
    feed = FlightFeeds(tmp_path)
    error = HTTPError("", 429, "", {"Retry-After": "7000"}, None)
    with patch("flightwall.feeds.utcnow", return_value=NOW), patch("flightwall.feeds.request_json", side_effect=error) as net:
        with pytest.raises(ValueError):
            feed._taxi_request("//example.org/v2/reg/N123AB")
        with pytest.raises(HTTPError):
            feed._taxi_request("/1/trace/recent/abc123")
        assert net.call_count == 1
    for tracking in (True, False):
        assert FlightFeeds(tmp_path)._reserve_nearby_request(NOW, tracking=tracking) == 7000


def test_priority_ends_at_gate_and_does_not_starve_nearby_on_days_off(wall):
    feed, cfg = wall.feeds, wall.config.get()
    with (patch.object(feed, "_reserve_nearby_request", return_value=9000) as reserve,
          patch("flightwall.feeds.request_json") as net):
        for n, (phase, priority) in enumerate((("idle", False), ("departed_gate", True), ("at_gate", False))):
            feed.operating_status = {"phase": phase}
            feed._taxi_match = None if phase == "idle" else ("fixture",)
            with patch("flightwall.feeds.time.monotonic", return_value=n * 211):
                feed._poll_nearby(cfg, NOW + timedelta(seconds=n * 211))
                assert reserve.call_args.kwargs["priority"] is priority
        net.assert_not_called()


def test_rejected_key_does_not_overwrite_or_echo(wall, capsys):
    rejected = "private-invalid-credential"
    error = HTTPError("", 401, rejected, {}, None)
    with (patch("sys.stdin.isatty", return_value=True), patch("flightwall.main.getpass.getpass", return_value=rejected),
          patch("flightwall.feeds.request_json", side_effect=error)):
        assert main(["--data-dir", str(wall.data_dir), "store-secret", "adsblol"]) == 1
    assert (wall.data_dir / "adsblol.key").read_text() == KEY
    output = capsys.readouterr()
    assert rejected not in output.out + output.err


def test_cli_hidden_local_key_probe_and_coverage(tmp_path, capsys):
    args = ["--data-dir", str(tmp_path)]
    path = tmp_path / "adsblol.key"
    with (patch("flightwall.main.getpass.getpass", return_value=KEY) as ask,
          patch("flightwall.feeds.request_json", return_value={"ac": []}) as net):
        with patch("sys.stdin.isatty", return_value=False):
            assert main(args + ["store-secret", "adsblol"]) == 1
            ask.assert_not_called()
            assert not path.exists()
        with patch("sys.stdin.isatty", return_value=True):
            assert main(args + ["store-secret", "adsblol"]) == 0
        assert path.read_text().strip() == KEY
        if os.name != "nt":
            assert path.stat().st_mode & 0o777 == 0o600
        assert main(args + ["taxi-coverage"]) == 0
        net.assert_called_once_with("https://api.adsb.lol/v2/reg/N123AB", {"x-api-key": KEY})
        output = capsys.readouterr()
        assert KEY not in output.out + output.err and "960" in output.out


def test_gzipped_trace_body_is_bounded():
    with patch("flightwall.feeds.urllib.request.build_opener") as opener:
        r = opener.return_value.open.return_value.__enter__.return_value
        r.geturl.return_value = "https://api.adsb.lol/1/trace/recent/abc123"
        r.read.return_value = gzip.compress(b'{"trace":[]}')
        assert request_json(r.geturl()) == {"trace": []}
        for raw in (gzip.compress(b" " * 4_000_001), b"\x1f\x8b"):
            r.read.return_value = raw
            with pytest.raises(ValueError):
                request_json(r.geturl())
