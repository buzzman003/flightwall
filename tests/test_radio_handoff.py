"""Synthetic ground-to-Center transitions. No paid services or TV required."""
from datetime import timedelta
from threading import Event
from unittest.mock import Mock
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from flightwall import airframes_scan as scan, broadcastify_radio as bc
from flightwall.config import private_json
from flightwall.flight_hud import _callsign_panel
from flightwall.radio_handoff import spoken, uplink
from test_airframes_listen import URL
from test_broadcastify_radio import NOW, setup_radio, _poll_times
from test_radio_cues import _job
from test_radio_provider import configure
from flightwall.radio_provider import Clip


@pytest.mark.parametrize("phrase,expected", [
    ("monitor ground", ("c-71143","c-71144")),
    ("contact Atlanta tower 119.3", ("c-150175",)),
    ("contact tower one one niner point one", ("c-71148",)),
    ("contact Atlanta ground on one twenty one decimal seven five", ("c-71144",)),
    ("switch to departure 125.65", ("c-321787",)),
    ("contact Atlanta Center 125.325", ()),
    ("contact tower 121.9", ()),
])
def test_explicit_switch(phrase, expected):
    assert spoken("Delta 123, " + phrase, "DAL123", True).groups() == expected


@pytest.mark.parametrize("phrase", [
    "Delta 1234, monitor ground", "Delta 123 hold short", "Delta 123 do not contact tower",
    "Contact ground on point nine", "Delta 123 monitor ground 21.9", "Delta 123 contact tower 119.324",
    "Delta 123 contact tower 119.3 correction 119.1", "Delta 123 contact tower, United 22",
    "Delta 123 monitor ground?", "Delta 123 contact tower 119.3 and Delta 456 monitor ground",
    "Delta 123 expect tower 119.3", "Delta 123 contact center 127.5",
])
def test_reject_ambiguous(phrase):
    assert spoken(phrase, "DAL123", True) is None


def link(line="CONTACT ATLANTA CENTER 127.500"):
    return dict(direction="uplink", age_minutes=1, excerpt=line, source="Airframes.io")


def test_scope():
    assert not spoken("Delta 123 contact tower 119.3", "DAL123", False)
    assert not uplink(link() | dict(age_minutes=15), True)
    assert not uplink(link() | dict(source="ADSB.lol"), True)
    assert uplink(link("MONITOR ZJX 126.5"), False).frequency()=="artcc:ZJX:CTR:126500"
    assert uplink(link("CONTACT JACKSONVILLE CENTER 126.5"), False).frequency()=="artcc:ZJX:CTR:126500"
    assert uplink(link("MONITOR ZTL 125.325"), True).groups()==()
    assert uplink(link("MONITOR GROUND"), True).groups() == ("c-71143", "c-71144")
    assert uplink(link("ATC CONTACT TWR"), True).role == "TWR"
    assert not uplink(link("MONITOR GROUND"), False)
    assert not uplink(link("MONITOR GROUND UNLESS ADVISED"), True)


def test_handoff_directs_next_live_poll_and_uses_lookback(tmp_path, monkeypatch):
    radio, status, departure, token = setup_radio(tmp_path, monkeypatch)
    radio.broadcast.observe(status, status["config"], NOW, 1, True)
    job = radio.broadcast.receiver
    job.follow.hear("Delta 123, monitor tower 119.3", int(NOW.timestamp())-3)
    live = Mock(return_value=[])
    monkeypatch.setattr(bc.api, "live", live)
    _poll_times(job,monkeypatch,[0])
    assert live.call_args.args[1] == "c-150175"
    assert live.call_args.args[2] <= NOW.timestamp()-33


def test_cached_airframes_handoff_and_newer_uplink(tmp_path,monkeypatch):
    job = _job(tmp_path, monkeypatch, age=30, text="Delta 123, contact tower 119.3")
    guide = job.follow
    guide._captions(NOW, NOW.timestamp()-300)
    assert guide.current(NOW.timestamp())[1].groups() == ("c-150175",)
    guide.scene({"datalink":link() | dict(age_minutes=0, observed_at=(NOW-timedelta(seconds=8)).isoformat())},
                int(NOW.timestamp()), True)
    assert guide.current(NOW.timestamp())[1].frequency()=="artcc:ZTL:CTR:127500"
    guide.hear("Delta 123, monitor ground", int(NOW.timestamp())-8)
    assert not guide.current(NOW.timestamp())
    assert not guide.current(NOW.timestamp()+301)


def scenario(root,monkeypatch):
    job = _job(root,monkeypatch)
    clock = type("Clock",(bc.datetime,),{"now":staticmethod(lambda zone: NOW)})
    monkeypatch.setattr(scan,"datetime",clock)
    monkeypatch.setattr(scan,"time",SimpleNamespace(time=NOW.timestamp,monotonic=lambda:10))
    job.deadline = bc.time.monotonic()+120
    guide = job.follow
    guide.scene(dict(datalink=link()),int(NOW.timestamp()),False)
    private_json(root/scan.GRANT,dict(schema=2,timezone="UTC",legs={job.token:int(bc.stamp(job.departure).timestamp())}))
    guide.generation = scan._generation(root)
    freq = "artcc:ZTL:CTR:127500"
    guide.client.status = "ready"
    guide.client._rows = Mock(return_value=[dict(id=freq,facilityId="artcc:ZTL",status="active",liveFeedCount=1,service="CTR")])
    row = dict(startedAt=(NOW-timedelta(seconds=25)).isoformat(), audioUrl=URL,
               frequencyId=freq, facilityId="artcc:ZTL", durationMs=2000, transcript=None, audioOffsetMs=0)
    guide.client.transmissions = Mock(return_value=[row])
    monkeypatch.setattr(scan.listen,"_download",Mock(return_value=b"opus"))
    monkeypatch.setattr(scan.listen,"decode_ogg",Mock(return_value=b"\x01\x00"*192000))
    monkeypatch.setattr(scan.speech,"transcribe",Mock(side_effect=[
        "Delta 123 contact Jacksonville center 126.5",
        "Delta one two three contact Jacksonville center one two six point five"]))
    return guide,row


@pytest.mark.parametrize("case", ["audio", "captioned", "wrong_caller", "different",
                                   "no_receiver", "wrong_airport", "revoked"])
def test_enhanced_guide_checks_airframes_original_twice(tmp_path, monkeypatch, case):
    guide, row = scenario(tmp_path, monkeypatch)
    configure(tmp_path, primary="enhanced", audio_per_flight=0)
    guide.scene(dict(phase="taxi_out", origin="ATL", destination="GRR"), int(NOW.timestamp()), True)
    freq = "airport:KATL:TWR:123850"
    phrase = "Delta 123 contact departure 125.650"
    ref = Clip("ref", "DAL123", NOW-timedelta(seconds=24), 7, True, phrase,
               frequency="airport:KGRR:TWR:123850" if case == "wrong_airport" else freq,
               single_callsign=True, duration_ms=2100)
    scan.RadioCache(tmp_path).append(guide.job.key, "DAL123", [ref], NOW)
    guide.client._rows.return_value = [dict(id=freq, facilityId="airport:KATL", status="active",
                                           liveFeedCount=0 if case=="no_receiver" else 1, service="TWR")]
    row.update(frequencyId=freq, facilityId="airport:KATL")
    if case in ("captioned", "wrong_caller"):
        row["transcript"] = dict(text=phrase, callsigns=["DAL345" if case=="wrong_caller" else "DAL123"])
    guide._captions(NOW, NOW.timestamp()-300)
    if case == "revoked":
        (tmp_path / scan.GRANT).unlink()
    scan.speech.transcribe.side_effect = [phrase, phrase.replace("125", "126") if case=="different" else phrase]
    guide.scan(NOW, NOW.timestamp()-300, "fake")
    good = case in ("audio", "captioned")
    assert len(guide.ready) == int(good)
    if good:
        assert guide.ready[0].cue_id and guide.ready[0].frequency == freq
        assert scan.speech.transcribe.call_count == 2
        assert guide.client.transmissions.call_args.args[0] == freq
    elif case != "different":
        scan.listen._download.assert_not_called()


def test_guided_clearance_and_readback_share_a_window(tmp_path, monkeypatch):
    guide, row = scenario(tmp_path, monkeypatch)
    configure(tmp_path, primary="enhanced", audio_per_flight=0)
    t = int(NOW.timestamp())
    frequency = row["frequencyId"]
    first = "Delta 123, climb and maintain 10000"
    second = "Climb to 10000, Delta 123"
    guide.guides = [scan.Cue(frequency, t-24, second, "pilot", 2000),
                    scan.Cue(frequency, t-28, first, "controller", 2000)]
    # Receiver lag puts the earlier call closer to the newer caption.
    guide.client.transmissions.return_value = [row, dict(row, startedAt=(NOW-timedelta(seconds=21)).isoformat())]
    scan.speech.transcribe.side_effect = [first, first, second, second]
    guide.scan(NOW, t-300, "fake")
    assert [c.cue_id for c in guide.ready] == ["controller", "pilot"]
    assert guide.client.transmissions.call_count == 1


def test_missing_caption_two_passes_and_chain(tmp_path,monkeypatch):
    guide,row = scenario(tmp_path,monkeypatch)
    guide.client.transmissions.return_value.append(row.copy())
    guide.scan(NOW, NOW.timestamp()-300,"fake")
    assert len(guide.ready)==1
    clip=guide.ready[0]
    assert clip.caption(NOW)["channel"]=="ZTL  CTR  127.500 MHz"
    assert clip.caption(NOW)["ai"] and "Delta" not in repr(clip)
    assert guide.current(NOW.timestamp())[1].frequency()=="artcc:ZJX:CTR:126500"
    assert scan.listen._download.call_count==1
    assert scan.speech.transcribe.call_count==2
    for call in scan.speech.transcribe.call_args_list:
        assert call.args == ("fake",b"\x01\x00"*32000)
        assert set(call.kwargs)=={"spoken_numbers"}
    (tmp_path/scan.GRANT).unlink()
    assert not guide.allowed(clip.generation)


@pytest.mark.parametrize("failure",["revoked","no_feed","captioned","wrong_channel","stale","bad_url","offset","budget","disagree","wrong_leg"])
def test_fail_closed(tmp_path,monkeypatch,failure):
    guide,row=scenario(tmp_path,monkeypatch)
    if failure=="revoked": (tmp_path/scan.GRANT).unlink()
    if failure=="no_feed": guide.client._rows.return_value[0]["liveFeedCount"]=0
    if failure=="captioned": row["transcript"]={"callsigns":["DAL123"]}
    if failure=="wrong_channel": row["frequencyId"]="artcc:ZJX:CTR:127500"
    if failure=="stale": row["startedAt"]=(NOW-timedelta(minutes=13)).isoformat()
    if failure=="bad_url": row["audioUrl"]="https://example.com/x"
    if failure=="offset": row["audioOffsetMs"]=1
    if failure=="budget": guide.job.reserve=Mock(return_value=False)
    if failure=="disagree": scan.speech.transcribe.side_effect=["Delta 123, contact tower", "Delta 234 contact tower"]
    if failure=="wrong_leg": guide.job.token="e"*64
    guide.scan(NOW,NOW.timestamp()-300,"fake")
    assert not guide.ready
    if failure!="disagree": scan.speech.transcribe.assert_not_called()
    if failure not in ("budget","disagree"): scan.listen._download.assert_not_called()


def test_late_index_only_rechecks_once_and_skips_duplicate(tmp_path,monkeypatch):
    guide,row = scenario(tmp_path,monkeypatch)
    guide.client.transmissions.return_value=[]
    guide.scan(NOW,NOW.timestamp()-900,"fake")
    guide.client.transmissions.return_value=[row,row.copy()]
    later=NOW+timedelta(seconds=610)
    guide.scan(later,NOW.timestamp()-900,"fake")
    assert len(guide.ready)==1
    assert guide.client.transmissions.call_args.args[1]==NOW+timedelta(seconds=60)
    guide.scan(later+timedelta(seconds=20),NOW.timestamp()-900,"fake")
    assert guide.client.transmissions.call_count==2
    assert scan.listen._download.call_count==1


def test_revoked_clip_not_played(tmp_path,monkeypatch):
    guide,_ = scenario(tmp_path,monkeypatch)
    guide.scan(NOW,NOW.timestamp()-300,"fake")
    radio=bc.BroadcastifyRadio(tmp_path)
    radio.receiver=job=guide.job
    job.output=Mock()
    assert guide.ready
    (tmp_path/scan.GRANT).unlink()
    assert not radio.present({"number":job.ident},job.key,job.departure,NOW)
    job.output.assert_not_called()


def test_same_call_on_two_feeds_is_played_once(tmp_path,monkeypatch):
    guide,_ = scenario(tmp_path,monkeypatch)
    radio=bc.BroadcastifyRadio(tmp_path)
    radio.receiver=job=guide.job
    job.output=Mock(return_value=True)
    t=int(NOW.timestamp())-10
    clip=bc.Clip("c-71143", t, "Delta 123 contact tower 119.3", b"pcm")
    radio._output(job,clip,radio.cancel)
    guide.ready.append(scan.Snippet("airport:KATL:GND:121900", t+1, clip.text,b"pcm",guide.generation))
    assert not radio.present({"number":job.ident},job.key,job.departure,NOW)
    assert job.output.call_count==1


def test_unmatched_speech_never_requests_second_pass(tmp_path,monkeypatch):
    guide,_=scenario(tmp_path,monkeypatch)
    scan.speech.transcribe.side_effect=["Delta 456 switch to 119.3"]
    guide.scan(NOW,NOW.timestamp()-300,"fake")
    guide.scan(NOW,NOW.timestamp()-300,"fake")
    assert not guide.ready
    assert scan.speech.transcribe.call_count==1
    assert scan.listen._download.call_count==1


def test_revoke_while_reserving_does_not_send_audio(tmp_path, monkeypatch):
    guide, _ = scenario(tmp_path, monkeypatch)
    def revoke(**kwargs):
        (tmp_path / scan.GRANT).unlink()
        return True
    guide.job.reserve = revoke
    guide.scan(NOW, NOW.timestamp()-300, "fake")
    scan.speech.transcribe.assert_not_called()
    assert not guide.ready


def test_agreed_callsign_but_disputed_frequency_does_not_retune(tmp_path, monkeypatch):
    guide, _ = scenario(tmp_path, monkeypatch)
    scan.speech.transcribe.side_effect = [
        "Delta 123 contact Jacksonville center 126.5",
        "Delta one two three contact Jacksonville center 126.7",
    ]
    guide.scan(NOW, NOW.timestamp()-300, "fake")
    assert len(guide.ready) == 1
    assert guide.voice is None


def test_surface_starts_search_but_never_overrides_voice(tmp_path, monkeypatch):
    guide, _ = scenario(tmp_path, monkeypatch)
    t = int(NOW.timestamp())
    guide.scene({}, t-20, True, "ATL GND 121.900")
    guide.scene({}, t-10, True, "ATL GND 121.900")
    assert guide.current(t) is None
    assert guide.current(t, surface=True)[0] == t-20
    guide.hear("Delta 123 monitor ground", t-8)
    assert guide.current(t, surface=True)[1].frequency() == "airport:KATL:GND:121900"
    guide.hear("Delta 123 contact tower 119.3", t-2)
    assert guide.current(t, surface=True)[1].frequency() == "airport:KATL:TWR:119300"
    guide.scene({}, t, True)
    assert guide.surface is None
    assert guide.current(t+301, surface=True) is None


def test_late_handoff_can_be_found_without_a_live_poll(tmp_path, monkeypatch):
    guide, row = scenario(tmp_path, monkeypatch)
    t = int(NOW.timestamp())
    guide.scene({"datalink": link() | {"age_minutes": 7,
                 "observed_at": (NOW-timedelta(seconds=420)).isoformat()}}, t, False)
    row["startedAt"] = (NOW-timedelta(seconds=393)).isoformat()
    assert guide.current(t) is None
    guide.scan(NOW, t-900, "fake")
    guide.client.transmissions.assert_not_called()
    later = NOW+timedelta(seconds=245)
    guide.scan(later, t-900, "fake")
    guide.scan(later+timedelta(seconds=20), t-900, "fake")
    assert guide.client.transmissions.call_count == 1
    assert guide.client.transmissions.call_args.args[1] == NOW-timedelta(seconds=300)
    assert len(guide.ready) == 1


def test_failed_audio_download_retries_only_on_delayed_page(tmp_path, monkeypatch):
    guide, row = scenario(tmp_path, monkeypatch)
    guide.client.transmissions.return_value = [row, row.copy()]
    scan.listen._download.side_effect = [TimeoutError(), b"opus"]
    guide.scan(NOW, NOW.timestamp()-900, "fake")
    guide.scan(NOW+timedelta(seconds=20), NOW.timestamp()-900, "fake")
    assert scan.listen._download.call_count == 1
    scan.speech.transcribe.assert_not_called()
    guide.scan(NOW+timedelta(seconds=610), NOW.timestamp()-900, "fake")
    assert scan.listen._download.call_count == 2
    assert len(guide.ready) == 1


def test_newer_readback_does_not_override_directed_center(tmp_path, monkeypatch):
    job = _job(tmp_path, monkeypatch, age=20, frequencyId="artcc:ZTL:CTR:127500",
               text="Delta 123, good day.")
    guide = job.follow
    t = int(NOW.timestamp())
    guide.scene({}, t, False)  # En route, away from airport-based search hints.
    guide._captions(NOW, t-300)
    assert guide.current(t, surface=True)[1].frequency() == "artcc:ZTL:CTR:127500"
    guide.hear("Delta 123, contact Jacksonville Center 126.5", t-30)
    assert guide.current(t, surface=True)[1].frequency() == "artcc:ZJX:CTR:126500"


@pytest.mark.parametrize("name,code", [
    ("salt lake", "ZLC"), ("seattle", "ZSE"), ("kansas city", "ZKC"),
    ("los angeles", "ZLA"), ("minneapolis", "ZMP"), ("new york", "ZNY"),
])
def test_spoken_and_data_agree_across_the_country(name, code):
    target = spoken(f"Delta 123 change frequency to {name} center 127.5", "DAL123", False)
    assert target.frequency() == f"artcc:{code}:CTR:127500"
    assert target == uplink(link(f"CONTACT {name.upper()} CENTER 127.500"), False)
    assert target == uplink(link(f"MONITOR {code} 127.500"), False)
    assert not target.groups()


def test_non_atl_requires_exact_opt_in_and_never_polls_atl(tmp_path, monkeypatch):
    radio, state, departure, _ = setup_radio(tmp_path, monkeypatch)
    for row in (state["operating_flight"], state["operating_status"]):
        row.update(origin="DTW", destination="SEA")
    token = bc.leg_id("DAL123", "DTW", "SEA", departure)
    grant = dict(schema=2, timezone="UTC", legs={token:int(bc.stamp(departure).timestamp())})
    private_json(tmp_path/bc.GRANT, grant)
    private_json(tmp_path/scan.listen.OPT_IN, grant)
    monkeypatch.setattr(bc, "flight_scene", lambda *args: dict(
        number="DL123", phase="taxi_out", origin="DTW", destination="SEA"))
    radio.broadcast.observe(state, state["config"], NOW, 10, True)
    assert radio.broadcast.receiver is None
    private_json(tmp_path/scan.GRANT, grant)
    radio.broadcast.observe(state, state["config"], NOW, 12, True)
    job = radio.broadcast.receiver
    assert job and not job.groups
    assert job.follow.surface[1].facility == "airport:KDTW"
    assert job.follow.surface[1].role == "GND"
    live = Mock(return_value=[])
    monkeypatch.setattr(bc.api, "live", live)
    monkeypatch.setattr(job.cancel, "wait", lambda delay: job.cancel.set())
    job._receive()
    live.assert_not_called()


def test_airport_scopes_live_receivers_and_narrows_on_switch(tmp_path, monkeypatch):
    guide, _ = scenario(tmp_path, monkeypatch)
    t = int(NOW.timestamp())
    guide.scene(dict(phase="rollout", destination="DTW", origin="SEA"), t, False)
    guide.client._rows.return_value = [
        dict(id=f"airport:{icao}:{role}:{khz}", facilityId=f"airport:{icao}",
             status="active", service=role, liveFeedCount=count)
        for icao, role, khz, count in [
            ("KDTW", "TWR", 128125, 1), ("KDTW", "TWR", 128750, 1),
            ("KDTW", "TWR", 135000, 0), ("KDTW", "GND", 132725, 1),
            ("KATL", "TWR", 119300, 2)]]
    for elapsed in (0, 20):
        guide.scan(NOW+timedelta(seconds=elapsed), t-300, "fake")
    assert [call.args[0] for call in guide.client.transmissions.call_args_list] == [
        "airport:KDTW:TWR:128125", "airport:KDTW:TWR:128750"]
    guide.hear("Delta 123 contact Atlanta tower 119.3", t)
    assert not guide.voice
    guide.hear("Delta 123 contact Detroit ground 132.725", t+1)
    assert not guide.voice[1].groups()
    guide.scan(NOW+timedelta(seconds=40), t-300, "fake")
    assert guide.client.transmissions.call_args.args[0] == "airport:KDTW:GND:132725"
    guide.hear("Delta 123 contact tower 135.0", t+2)
    guide.scan(NOW+timedelta(seconds=60), t-300, "fake")
    assert guide.client.transmissions.call_count == 3
    scan.listen._download.assert_not_called()


def test_bare_frequency_needs_one_local_service(tmp_path, monkeypatch):
    guide, _ = scenario(tmp_path, monkeypatch)
    t = int(NOW.timestamp())
    guide.scene(dict(phase="taxi_out", origin="DTW", destination="SEA"), t, False)
    transfer = spoken("Delta 123 switch to 132.725", "DAL123", False, guide.airport)
    assert transfer == uplink(link("CONTACT 132.725"), False, guide.airport)
    assert not transfer.groups()
    assert uplink(link("CONTACT KATL 132.725"), False, guide.airport) is None
    active = {"airport:KDTW:GND:132725"}
    guide.directory["airport:KDTW"] = t, active
    assert guide._resolve(transfer, NOW).role == "GND"
    active.add("airport:KDTW:TWR:132725")
    assert guide._resolve(transfer, NOW) is None


def test_confirmed_airframes_audio_reaches_live_card_and_stops_on_revoke(tmp_path, monkeypatch):
    guide, _ = scenario(tmp_path, monkeypatch)
    guide.scan(NOW, NOW.timestamp()-300, "fake")
    radio = bc.BroadcastifyRadio(tmp_path)
    radio.receiver = job = guide.job
    started, stopped = Event(), Event()

    def hdmi(pcm, cancel):
        if pcm == b"\x01\x00"*192000:
            started.set()
        if cancel.wait(3):
            stopped.set()
        return False

    monkeypatch.setattr(bc, "play_hdmi", hdmi)
    scene = {"number": job.ident}
    assert radio.present(scene, job.key, job.departure, NOW)
    worker = radio.playing
    try:
        assert started.wait(1)
        card = scene["radio"]
        assert card["playing"] and card["ai"] and card["source"] == "Airframes.io"
        assert card["channel"] == "ZTL  CTR  127.500 MHz"
        assert "Jacksonville" in card["text"] and "pcm" not in card
        canvas, draw_text = Image.new("RGBA", (800, 210)), Mock()
        _callsign_panel(canvas, ImageDraw.Draw(canvas), card, 2, 50, int, draw_text)
        assert "AI CALLSIGN MATCH" in str(draw_text.call_args_list)
        assert "Airframes.io and its community of feeders" in str(draw_text.call_args_list)
        (tmp_path/scan.GRANT).unlink()
        assert not radio.present(scene, job.key, job.departure, NOW)
        assert stopped.wait(1)
    finally:
        radio.stop()
        worker.join(2)
    assert not any(b"Jacksonville" in f.read_bytes() or b"X-Amz-Signature" in f.read_bytes()
                   for f in tmp_path.rglob("*") if f.is_file())
