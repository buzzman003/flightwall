"""Synthetic Enhanced Radar responses. No network, credentials or recorded audio."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from urllib.parse import parse_qs, urlsplit
from uuid import UUID
import wave

import pytest

from flightwall import radio_provider as radio
from flightwall.config import private_json

NOW = datetime(2026, 12, 31, 22, tzinfo=timezone.utc)
FAKE = "sk_synthetic_testing"


def configure(directory, **changes):
    directory.chmod(0o700)
    config = dict(enabled=True, family_use_approved=True)
    config.update(changes)
    private_json(directory / "radio-provider.json", config)
    key = directory / "enhanced-radar.key"
    key.write_text(FAKE)
    key.chmod(0o600)


def message(index=1, **changes):
    row = dict(audio_sample_id=str(UUID(int=index)),
               received_at=(NOW - timedelta(seconds=30)).isoformat(), duration_seconds=1.0,
               atc_channel_id=7, is_controller_speaking=False, callsigns=["DAL123"],
               transcript="Delta 123,\n  radio check")
    row.update(changes)
    return row


@pytest.fixture
def service(tmp_path, monkeypatch):
    configure(tmp_path)
    prices = [
        dict(priced_item=item, price_band_period=period, price_bands=[
            dict(from_quantity=1, to_quantity=last, usd_per_unit=usd)])
        for item, period, last, usd in [
            ("transcript", "none", None, .03), ("transcript_audio", "month", 500, .02)]
    ]
    sound = BytesIO()
    with wave.open(sound, "wb") as stream:
        stream.setparams((1, 2, 8000, 8000, "NONE", "not compressed"))
        stream.writeframes(b"\x00\x00" * 8000)
    calls, rows = [], [message()]

    def get(host, path, *, key=None):
        calls.append(path)
        if host == "signed.example.com":
            assert key is None
            return sound.getvalue(), None
        assert host == "api.enhancedradar.com" and key == FAKE
        if path == "/api/v0/pricing":
            return json.dumps(dict(current_prices=prices, scheduled_prices=[])).encode(), "0.000"
        if path.startswith("/api/v0/transcripts?"):
            return json.dumps(dict(transcripts=rows, next_cursor=None)).encode(), f"{.03 * len(rows):.3f}"
        assert path.endswith("/audio")
        return json.dumps(dict(audio_sample_id=path.split("/")[-2],
                               audio_link="https://signed.example.com/file.wav?Signature=test",
                               audio_link_expires_at=(NOW + timedelta(minutes=3)).isoformat())).encode(), "0.020"

    monkeypatch.setattr(radio, "_get", get)
    return radio.RadioProvider(tmp_path), calls, rows, prices


def test_private_opt_in_and_bounds(tmp_path, monkeypatch):
    obj = radio.RadioProvider(tmp_path)
    calls = []
    monkeypatch.setattr(radio, "_api", lambda *args: calls.append(1))
    assert not obj.enabled and not obj.poll("DAL123", NOW)
    for invalid in [dict(enabled=False), dict(family_use_approved=1), dict(audio_per_flight=51),
                    dict(monthly_limit_cents=2501), dict(monthly_limit_cents=0)]:
        configure(tmp_path, **invalid)
        assert not obj.enabled and not obj.poll("DAL123", NOW)
    configure(tmp_path, audio_per_flight=50, monthly_limit_cents=2500)
    assert obj.enabled and obj.audio_per_flight == 50
    for bad in ("DL123", "DAL123&foo", "DAL 123", "", "1234"):
        assert obj.poll(bad, NOW) == []
    assert not calls


def test_exact_filter_pcm_and_persisted_cursor(service, tmp_path):
    obj, calls, rows, _ = service
    rows.extend([message(2, callsigns=["DAL1234"]), message(3, received_at=NOW.isoformat())])
    clip, = obj.poll("DAL123", NOW, flight_key="private-leg")
    assert obj.status == "ready" and clip.wav.startswith(b"RIFF")
    assert clip.text == "Delta 123, radio check" and clip.channel_id == 7 and not clip.controller
    assert "radio check" not in repr(clip)
    assert len(calls) == 4 and calls[2] == "/api/v0/transcripts/" + clip.id + "/audio"
    query = parse_qs(urlsplit(calls[1]).query)
    assert set(query) == {"since", "until", "limit", "callsign"} and query["callsign"] == ["DAL123"]
    ledger = (tmp_path / "radio-usage.json").read_text()
    assert json.loads(ledger)["cents"] == 11
    assert not any(secret in ledger for secret in (clip.id, "DAL123", FAKE, "private-leg", "Signature"))
    assert radio.RadioProvider(tmp_path).poll("DAL123", NOW, flight_key="private-leg") == []
    assert len(calls) == 4


def test_stage_limit_and_arrival_reserve(service, tmp_path):
    obj, _, rows, _ = service
    configure(tmp_path, audio_per_flight=2)
    for i, ceiling, audio in [(0, 1, True), (1, 1, False), (2, 50, True), (3, None, False)]:
        now = NOW + timedelta(seconds=i * 30)
        rows[:] = [message(i + 1, received_at=(now - timedelta(seconds=21)).isoformat())]
        clip, = obj.poll("DAL123", now, audio_ceiling=ceiling)
        assert bool(clip.wav) == audio and clip.text
    assert json.loads((tmp_path / "radio-usage.json").read_text())["cents"] == 16


def test_monthly_reset_never_grants_more_lifetime_links(service, tmp_path):
    obj, calls, _, _ = service
    configure(tmp_path, monthly_limit_cents=3)
    private_json(tmp_path / "radio-usage.json", dict(month="2026-11", cents=100, links=500, legs={}))
    clip, = obj.poll("DAL123", NOW)
    assert not clip.wav and clip.text and "limit=1" in calls[1]
    assert not obj.poll("DAL123", NOW + timedelta(seconds=40)) and obj.status == "budget"
    assert len(calls) == 2
    assert json.loads((tmp_path / "radio-usage.json").read_text())["links"] == 500


def test_rate_change_stops_before_billing(service):
    obj, calls, _, prices = service
    prices[0]["price_bands"][0]["usd_per_unit"] = .032
    assert obj.poll("DAL123", NOW) == [] and calls == ["/api/v0/pricing"]
    assert obj.poll("DAL123", NOW) == [] and obj.status == "backoff"


def test_reserve_on_timeout_and_disable_immediately(service, tmp_path, monkeypatch):
    obj, _, _, _ = service
    get = radio._get

    def failed(host, path, **kwargs):
        if path.endswith("/audio"):
            raise TimeoutError(FAKE)
        return get(host, path, **kwargs)

    monkeypatch.setattr(radio, "_get", failed)
    clip, = obj.poll("DAL123", NOW)
    assert clip.text and not clip.wav and obj.status == "unavailable"
    assert json.loads((tmp_path / "radio-usage.json").read_text())["cents"] == 5
    configure(tmp_path, enabled=False)
    assert not obj.poll("DAL123", NOW) and obj.status == "disabled"


def test_reject_private_hosts_and_broken_audio(monkeypatch):
    link = dict(audio_sample_id="x", audio_link_expires_at=(NOW + timedelta(minutes=1)).isoformat())
    monkeypatch.setattr(radio.socket, "getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", ("127.0.0.1", 443))])
    for url in ["http://x.example/file?q", "https://x.example:80/file?q", "https://x.example/file?q",
                "https://me@x.example/file?q", "https://127.0.0.1/file?q"]:
        with pytest.raises(radio._Unavailable):
            radio._download(dict(link, audio_link=url), "x", NOW, 1)
    monkeypatch.setattr(radio, "_get", lambda *a: (b"not a wave file", None))
    with pytest.raises(wave.Error):
        radio._download(dict(link, audio_link="https://cdn.example/file?q"), "x", NOW, 1)


def test_refused_link_has_no_charge_and_keeps_caption(service, tmp_path, monkeypatch):
    obj, _, _, _ = service
    get = radio._get

    def refused(host, path, **kwargs):
        if path.endswith("/audio"):
            raise radio._Refused
        return get(host, path, **kwargs)

    monkeypatch.setattr(radio, "_get", refused)
    clip, = obj.poll("DAL123", NOW)
    assert clip.text and not clip.wav and obj.status == "unavailable"
    ledger = json.loads((tmp_path / "radio-usage.json").read_text())
    assert ledger["cents"] == 3 and ledger["links"] == 0


def test_bad_receipt_disables_future_calls_even_after_restart(service, tmp_path, monkeypatch):
    obj, calls, _, _ = service
    get = radio._get

    def changed(host, path, **kwargs):
        raw, cost = get(host, path, **kwargs)
        return raw, "0.050" if "transcripts?" in path else cost

    monkeypatch.setattr(radio, "_get", changed)
    assert not obj.poll("DAL123", NOW)
    assert not radio.RadioProvider(tmp_path).poll("DAL123", NOW + timedelta(minutes=1))
    assert len(calls) == 2


def test_audio_client_identifies_app_without_credentials(monkeypatch):
    from contextlib import nullcontext
    from unittest.mock import Mock
    transport = Mock()
    response = Mock(status=200)
    response.getheader.side_effect = lambda name, default=None: default
    response.read1.side_effect = [b"audio", b""]
    transport.return_value.getresponse.return_value = nullcontext(response)
    monkeypatch.setattr(radio, "HTTPSConnection", transport)
    monkeypatch.setattr(radio.socket, "getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", ("8.8.8.8", 443))])
    assert radio._get("cdn.example", "/audio?signature=test")[0] == b"audio"
    headers = transport.return_value.request.call_args.kwargs["headers"]
    assert headers["User-Agent"] == f"FlightWall/{radio.__version__}"
    assert "Authorization" not in headers


def test_redirect_does_not_forward_key(monkeypatch):
    from contextlib import nullcontext
    from unittest.mock import Mock
    transport = Mock()
    redirect = Mock(status=302)
    redirect.getheader.return_value = "https://somewhere.example/"
    transport.return_value.getresponse.return_value = nullcontext(redirect)
    monkeypatch.setattr(radio, "HTTPSConnection", transport)
    with pytest.raises(radio._Unavailable):
        radio._get("api.enhancedradar.com", "/api/v0/pricing", key=FAKE)
    transport.assert_called_once_with("api.enhancedradar.com", timeout=4)
    transport.return_value.request.assert_called_once()


def test_free_empty_windows_dont_overlap_after_leg_correction_and_restart(service, tmp_path):
    obj, calls, rows, _ = service
    rows.clear()
    assert obj.poll("DAL123", NOW, flight_key="old") == []
    replacement = radio.RadioProvider(tmp_path)
    assert not replacement.poll("DAL123", NOW + timedelta(seconds=3), flight_key="changed")
    assert len(calls) == 2
    assert not replacement.poll("DAL123", NOW + timedelta(seconds=30), flight_key="changed")
    first, second = [parse_qs(urlsplit(url).query) for url in calls if "transcripts?" in url]
    assert second["since"] == first["until"]
    assert json.loads((tmp_path / "radio-usage.json").read_text())["cents"] == 0
    assert not replacement.poll("DAL456", NOW + timedelta(seconds=31), flight_key="distinct")
    assert "callsign=DAL456" in calls[-1]


def test_existing_account_link_quota_does_not_block_new_text(service, tmp_path, monkeypatch):
    obj, _, rows, _ = service
    get = radio._get
    attempts = []

    def refused(host, path, **kwargs):
        if path.endswith("/audio"):
            attempts.append(path)
            raise radio._Refused(402)
        return get(host, path, **kwargs)

    monkeypatch.setattr(radio, "_get", refused)
    clip, = obj.poll("DAL123", NOW)
    assert clip.text and not clip.wav and obj.status == "text only"
    rows[:] = [message(2, received_at=NOW.isoformat())]
    second, = obj.poll("DAL123", NOW + timedelta(seconds=30))
    assert second.id != clip.id and second.text and not second.wav
    assert len(attempts) == 1
    assert json.loads((tmp_path / "radio-usage.json").read_text())["cents"] == 6


def test_rate_limit_respects_long_retry_after(service, tmp_path, monkeypatch):
    obj, _, _, _ = service
    get = radio._get
    attempts = []

    def throttled(host, path, **kwargs):
        if "transcripts?" in path:
            attempts.append(path)
            raise radio._Refused(429, "3600")
        return get(host, path, **kwargs)

    clock = [100.]
    monkeypatch.setattr(radio.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(radio, "_get", throttled)
    assert not obj.poll("DAL123", NOW)
    clock[0] += 1800
    assert not obj.poll("DAL123", NOW + timedelta(minutes=30))
    assert obj.status == "backoff" and len(attempts) == 1
    assert json.loads((tmp_path / "radio-usage.json").read_text())["cents"] == 0


def test_one_flight_test_is_strict_and_binds_before_empty_results(service, tmp_path):
    obj, calls, rows, _ = service
    rows.clear()
    for invalid in (dict(one_flight_test=1), dict(one_flight_test="false"),
                    dict(one_flight_test=True, audio_per_flight=501), dict(audio_per_flight=500)):
        configure(tmp_path, **invalid)
        assert not obj.enabled
    configure(tmp_path, one_flight_test=True, audio_per_flight=500)
    assert obj.enabled and obj.audio_per_flight == 500
    assert not obj.poll("DAL123", NOW)
    assert not obj.poll("DAL123", NOW, flight_key=" ")
    assert not calls
    assert not obj.poll("DAL123", NOW, flight_key="trial")
    ledger = json.loads((tmp_path / "radio-usage.json").read_text())
    assert ledger["test_cents"] == 0 and len(ledger["test_leg"]) == 32
    assert "trial" not in str(ledger) and "DAL123" not in str(ledger)
    after = radio.RadioProvider(tmp_path)
    assert not after.poll("DAL123", NOW + timedelta(days=3), flight_key="different")
    assert not after.poll("DAL222", NOW + timedelta(days=4), flight_key="trial")
    assert after.status == "test complete" and len(calls) == 2
    # Normal operation allows another leg. It never clears the test latch,
    # even after pruning the expired cursor.
    configure(tmp_path, one_flight_test=False)
    after.poll("DAL123", NOW + timedelta(days=8), flight_key="normal")
    assert len(calls) == 4
    configure(tmp_path, one_flight_test=True)
    assert not after.poll("DAL123", NOW + timedelta(days=9), flight_key="different")
    assert after.status == "test complete" and len(calls) == 4


def test_one_flight_records_bursts_and_ignores_phases(service, tmp_path):
    obj, calls, rows, _ = service
    configure(tmp_path, one_flight_test=True, monthly_limit_cents=2500, audio_per_flight=500)
    rows[:] = [message(i) for i in range(1, 9)]
    clips = obj.poll("DAL123", NOW, flight_key="trial", audio_ceiling=0)
    assert len(clips) == 8 and all(clip.wav for clip in clips)
    rows[:] = [message(10, received_at=NOW.isoformat())]
    clip, = obj.poll("DAL123", NOW + timedelta(seconds=30), flight_key="trial", audio_ceiling=1)
    assert clip.wav
    assert len([p for p in calls if p.endswith("/audio")]) == 9
    ledger = json.loads((tmp_path / "radio-usage.json").read_text())
    assert ledger["test_cents"] == ledger["cents"] == 45


def test_one_flight_cumulative_cap(service, tmp_path):
    obj, calls, _, _ = service
    configure(tmp_path, one_flight_test=True, monthly_limit_cents=9)
    clip, = obj.poll("DAL123", NOW, flight_key="trial")
    assert clip.wav and parse_qs(urlsplit(calls[1]).query)["limit"] == ["1"]
    assert not radio.RadioProvider(tmp_path).poll("DAL123", NOW + timedelta(hours=3), flight_key="trial")
    assert len(calls) == 4  # UTC month changed, still only 4 cents left for the test.


def test_one_flight_prior_usage_constrains_last_link(service, tmp_path):
    obj, calls, _, _ = service
    configure(tmp_path, one_flight_test=True, monthly_limit_cents=2500)
    path = tmp_path / "radio-usage.json"
    private_json(path, dict(month="2026-12", cents=2495, links=499, legs={}))
    assert obj.poll("DAL123", NOW, flight_key="trial")[0].wav
    assert not obj.poll("DAL123", NOW + timedelta(hours=3), flight_key="trial")
    assert len(calls) == 4
    assert json.loads(path.read_text())["links"] == 500


def test_sixty_second_clip_only_in_single_flight_mode(service, tmp_path, monkeypatch):
    obj, _, rows, _ = service
    rows[:] = [message(duration_seconds=60)]
    assert not obj.poll("DAL123", NOW, flight_key="ordinary")[0].wav
    configure(tmp_path, one_flight_test=True)
    rows[:] = [message(2, duration_seconds=60, received_at=NOW.isoformat())]
    get = radio._get
    sound = BytesIO()
    with wave.open(sound, "wb") as out:
        out.setparams((1, 2, 48000, 60 * 48000, "NONE", "not compressed"))
        out.writeframes(b"\x00\x00" * (60 * 48000))

    def long_clip(host, path, **kwargs):
        if host == "signed.example.com":
            return sound.getvalue(), None
        return get(host, path, **kwargs)

    monkeypatch.setattr(radio, "_get", long_clip)
    clip, = obj.poll("DAL123", NOW + timedelta(seconds=30), flight_key="trial")
    assert len(clip.wav) == 5_760_044


def test_primary_filters_simulcasts_and_conflicting_delta_numbers(service, tmp_path):
    obj, calls, rows, _ = service
    configure(tmp_path, primary="enhanced", monthly_limit_cents=2000, audio_per_flight=35)
    rows.extend([message(2, atc_channel_id=22), message(3, is_controller_speaking=True),
                 message(4, received_at=(NOW-timedelta(seconds=22)).isoformat(),
                         transcript="Delta 124 contact departure")])
    clips = obj.poll("DAL123", NOW, flight_key="test")
    assert len(clips) == 2 and all(c.wav for c in clips)
    assert sum(s.endswith("/audio") for s in calls) == 2
    assert json.loads((tmp_path/"radio-usage.json").read_text())["cents"] == 16


def directory():
    return {"facilities": [dict(facility_id="one", facility_type="airport", facility_code="ATL",
        channel_categories=[dict(channel_category_name="Tower", atc_channels=[
            dict(atc_channel_id=i, channel_frequency_mhz=mhz, is_available=active)
            for i, mhz, active in [(7, 123.85, True), (8, 119.3, True), (9, 121.75, False)]])])]}


def test_text_mode_resolves_simulcasts_once_without_buying_audio(service, tmp_path, monkeypatch):
    obj, calls, rows, prices = service
    configure(tmp_path, primary="enhanced", audio_per_flight=0)
    rows[0].update(facility_ids=["one"], transcript="Delta 123, cleared for takeoff")
    rows.append(dict(rows[0], audio_sample_id=str(UUID(int=2)), atc_channel_id=8))
    get = radio._get

    def respond(host, path, *, key=None):
        if path == "/api/v0/facilities":
            calls.append(path)
            return json.dumps(directory()).encode(), "0.000"
        return get(host, path, key=key)

    monkeypatch.setattr(radio, "_get", respond)
    clip, = obj.poll("DAL123", NOW)
    assert not clip.wav and clip.frequency == "airport:KATL:TWR:123850"
    assert clip.duration_ms == 1000 and clip.single_callsign
    assert clip.other_channels == ("airport:KATL:TWR:119300",)
    rows[:] = [message(3, received_at=(NOW+timedelta(seconds=1)).isoformat(), facility_ids=["one"])]
    later, = obj.poll("DAL123", NOW+timedelta(seconds=25))
    assert later.frequency == clip.frequency
    assert calls.count("/api/v0/facilities") == 1 and not any(s.endswith("/audio") for s in calls)
    record = json.loads((tmp_path/"radio-usage.json").read_text())
    assert (record["links"], record["cents"]) == (0, 9)


@pytest.mark.parametrize("changes", [
    dict(facility_ids=["other"]), dict(facility_ids=["one", "other"]), dict(atc_channel_id=9),
    dict(duration_seconds=21), dict(callsigns=["DAL123", "DAL124"]), dict(transcript="x"*193),
])
def test_unusable_reference_retains_only_caption(changes):
    row = message(facility_ids=["one"]) | changes
    clip, _ = radio._matched(row, "DAL123", NOW-timedelta(minutes=1), NOW, radio.channel_directory(directory()))
    assert clip.text and not clip.single_callsign and not clip.frequency and not clip.duration_ms


def test_unavailable_directory_does_not_block_text(service, tmp_path, monkeypatch):
    obj, calls, rows, _ = service
    configure(tmp_path, primary="enhanced", audio_per_flight=0)
    rows[0].update(facility_ids=["one"])
    get = radio._get
    def offline(host, path, *, key=None):
        if path == "/api/v0/facilities":
            raise radio._Unavailable
        return get(host, path, key=key)
    monkeypatch.setattr(radio, "_get", offline)
    clip, = obj.poll("DAL123", NOW)
    assert clip.text and not clip.frequency and not clip.wav
