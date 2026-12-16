"""Synthetic paired phones and a native display. No media devices are used."""
import base64
from contextlib import closing
import hashlib
import http.client
import io
import json
import time
from types import SimpleNamespace

import pytest

from flightwall import call_exchange
from flightwall.remote import RemoteServer
from test_family_companion import phone, join
from test_onboarding import Handler, ADMIN, ORIGIN
from test_quick_share import _image, send


DISPLAY = "/api/v1/quick-share/call"
PHONE = "/companion/share-audio"
PCM = b"\x01\x05\x02\x07"
JPEG = _image("JPEG")
RAW = "application/octet-stream"


@pytest.fixture
def paired(phone):
    join(phone)
    try:
        yield phone
    finally:
        phone.router.companion.share.stop()


def start(phone, talkback=True):
    response = phone("share-call", {"seconds": 120, "talkback": talkback})
    assert response.status == 200
    meta = response.value()
    assert meta["kind"] == "live" and meta["call"] and meta["talkback"] is talkback
    assert len(meta["call_token"]) == 43
    return meta


def call_headers(meta):
    return {"X-Share-ID": meta["id"], "X-Call-Token": meta["call_token"]}


def audio(phone, meta, raw=PCM, **headers):
    return send(phone, "audio", raw, **({"X-Share-Seconds": None, **call_headers(meta)} | headers))


def native_headers(meta, state="connected", length=0):
    return {"Content-Type": RAW, "Authorization": "Bearer " + ADMIN, "X-Share-ID": meta["id"],
            "X-Return-State": state, "X-PCM-Length": str(length), "X-Playback-OK": "1"}


def native(phone, meta, pcm=b"", jpeg=b"", state="connected", **headers):
    handler = Handler(None, native_headers(meta, state, len(pcm)) | headers)
    handler.rfile = io.BytesIO(pcm + jpeg)
    handler.headers.replace_header("Content-Length", str(len(pcm + jpeg)))
    return call_exchange.display_exchange(phone.router.companion.share, handler)


@pytest.fixture
def server(paired):
    api = RemoteServer(paired.router.data_dir, paired.runtime.config.get, {}, port=0).start()
    api._onboarding = paired.router
    try:
        yield api
    finally:
        api.stop()


def post(client, path, data, headers, status=200):
    client.request("POST", path, data, headers)
    with client.getresponse() as response:
        assert response.status == status
        assert response.getheader("Cache-Control") == "no-store"
        assert response.will_close is (status != 200)
        return json.loads(response.read())


def test_both_http_connections_reuse_sockets_and_deliver_each_packet_once(paired, server):
    meta = start(paired)
    caller = {"Host": "board.example.test", "Origin": ORIGIN, "Cookie": paired.cookie,
              "Content-Type": RAW, "X-Flight-Wall": "family", **call_headers(meta)}
    with closing(http.client.HTTPConnection(*server.address, timeout=3)) as mobile, \
            closing(http.client.HTTPConnection(*server.address, timeout=3)) as tv:
        mobile.connect()
        tv.connect()
        original = mobile.sock, tv.sock
        first = post(mobile, PHONE, PCM, caller)
        assert first == {"audio": "", "picture": "", "return_state": "waiting", "playback_ok": True,
                         "display_ready": False}
        handshake = post(tv, DISPLAY, b"", native_headers(meta, "waiting"))
        assert handshake == {"talkback": True, "audio": ""}
        assert post(mobile, PHONE, PCM, caller)["display_ready"]
        shown = post(tv, DISPLAY, PCM[::-1] + JPEG, native_headers(meta, length=len(PCM)))
        assert shown == {"talkback": True, "audio": base64.b64encode(PCM).decode()}
        second = post(mobile, PHONE, PCM, caller)
        assert second["return_state"] == "connected"
        assert base64.b64decode(second["audio"]) == PCM[::-1]
        assert base64.b64decode(second["picture"]) == JPEG
        post(tv, DISPLAY, b"", native_headers(meta) | {"X-Playback-OK": "0"})
        third = post(mobile, PHONE, PCM, caller)
        assert third == {"audio": "", "picture": "", "return_state": "connected", "playback_ok": False,
                         "display_ready": True}
        assert mobile.sock is original[0] and tv.sock is original[1]
        post(mobile, PHONE, PCM, caller | {"X-Call-Token": "bogus"}, 409)
        post(tv, DISPLAY, b"odd", native_headers(meta, length=3), 400)


def test_native_endpoint_excludes_browser_proxy_and_other_capabilities(paired, server):
    meta = start(paired)
    headers = native_headers(meta, length=len(PCM))
    with closing(http.client.HTTPConnection(*server.address, timeout=3)) as client:
        for changes, status in [
            ({"Origin": ORIGIN}, 403), ({"X-Forwarded-For": "127.0.0.1"}, 403),
            ({"Forwarded": "for=127.0.0.1"}, 403), ({"Host": "board.example.test"}, 403),
            ({"Authorization": "Bearer " + meta["call_token"]}, 401),
            ({"Authorization": "Bearer " + server.alexa_token_path.read_text().strip()}, 401),
            ({"Authorization": "", "Cookie": paired.cookie}, 401),
            ({"X-Share-ID": "invalid"}, 409),
        ]:
            answer = post(client, DISPLAY, PCM + JPEG, headers | changes, status)
            assert not {"picture", "audio", "call_token"}.intersection(answer)
    assert audio(paired, meta).value()["return_state"] == "waiting"


def test_other_pairing_and_other_tab_cannot_read_return_or_inject_media(paired):
    original = paired.cookie
    meta = start(paired)
    assert meta["caller"] == "Lisa"
    public = {key: value for key, value in meta.items() if key != "call_token"}
    assert native(paired, meta, PCM, JPEG)[0] == 200
    assert paired("share-state").value()["share"] == public
    for person, device in [("lisa", "tablet"), ("chris", "phone")]:
        join(paired, person, device=device)
        assert paired("share-state").value()["share"] == public
        assert meta["call_token"] not in json.dumps(paired("state").value())
        assert audio(paired, meta).status == 409
        assert send(paired, "frame", JPEG, **call_headers(meta)).status == 409
    paired.cookie = original
    for bad in (None, "wrong", ADMIN):
        headers = call_headers(meta) | {"X-Call-Token": bad}
        assert audio(paired, meta, **headers).status == 409
        assert send(paired, "frame", JPEG, **headers).status == 409
    assert send(paired, "frame", JPEG, **call_headers(meta)).status == 200
    received = audio(paired, meta).value()
    assert base64.b64decode(received["picture"]) == JPEG
    assert base64.b64decode(received["audio"]) == PCM
    assert native(paired, meta)[1]["audio"] == base64.b64encode(PCM).decode()


def test_desktop_token_and_spoofed_caller_cannot_start_or_participate(paired):
    secret = "x" * 43
    digest = paired.router.data_dir / "desktop-share.sha256"
    digest.write_bytes(hashlib.sha256(secret.encode()).hexdigest().encode())
    digest.chmod(0o600)
    desktop = {"X-Flight-Wall": "desktop", "Cookie": None, "Origin": None,
               "Authorization": "Bearer " + secret}
    body = {"seconds": 120, "talkback": True}
    assert paired("share-call", body, **desktop).status == 403
    for override in ({"caller": "Chris"}, {"talkback": 1}, {"talkback": "true"},
                     {"seconds": False}, {"seconds": 31}, {"call_token": secret}):
        assert paired("share-call", body | override).status == 400
    assert paired("share-state").value()["share"] is None
    meta = start(paired)
    assert audio(paired, meta, **desktop).status == 403
    assert send(paired, "frame", JPEG, **call_headers(meta), **desktop).status == 409


@pytest.mark.parametrize("reason", ["revoked", "guest", "expired", "lost_audio", "lost_video", "repaired"])
def test_expiry_and_revocation_end_transport_in_both_directions(paired, reason):
    meta = start(paired)
    share = paired.router.companion.share
    assert native(paired, meta, PCM, JPEG)[0] == 200
    if reason == "revoked":
        paired.router.companion.admin({"person": "lisa", "action": "revoke"})
    elif reason == "guest":
        paired.runtime.config.update({"guest_mode": True})
    elif reason == "repaired":
        join(paired)
    elif reason == "lost_audio":
        share.call.last -= 5
    elif reason == "lost_video":
        share.fresh_until = 0
    else:
        share.deadline = 0
    assert native(paired, meta)[0] == 409
    response = audio(paired, meta)
    assert response.status in {401, 403, 409}
    assert not {"audio", "picture", "call_token"}.intersection(response.value())
    assert share.state() is None and share.call is None


def test_superseded_call_cannot_reuse_token_or_leak_queued_media(paired):
    first = start(paired)
    assert audio(paired, first).status == 200
    assert native(paired, first, PCM, JPEG)[0] == 200
    second = start(paired)
    assert first["id"] != second["id"] and first["call_token"] != second["call_token"]
    assert audio(paired, first).status == 409
    assert audio(paired, second, **{"X-Call-Token": first["call_token"]}).status == 409
    assert native(paired, first)[0] == 409
    assert paired("share-stop", {"id": first["id"]}).status == 200
    assert native(paired, second, state="waiting") == (200, {"audio": "", "talkback": True})
    assert audio(paired, second).value() == {
        "audio": "", "picture": "", "return_state": "waiting", "playback_ok": True, "display_ready": True}
    assert paired("share-stop", {"id": second["id"]}).status == 200
    assert audio(paired, second).status == 409
    assert native(paired, second)[0] == 409


def test_one_way_cannot_be_promoted_or_grant_consent_from_browser(paired):
    meta = start(paired, False)
    assert native(paired, meta, state="off") == (200, {"audio": "", "talkback": False})
    response = audio(paired, meta, **{"X-Return-State": "connected", "X-Playback-OK": "1"})
    assert response.value() == {"return_state": "off", "playback_ok": True, "audio": "", "picture": "",
                                "display_ready": True}
    assert native(paired, meta, PCM, JPEG)[0] == 409
    assert native(paired, meta, state="starting")[0] == 409
    assert native(paired, meta, state="off") == (
        200, {"audio": base64.b64encode(PCM).decode(), "talkback": False})
    assert native(paired, meta, state="off")[1]["audio"] == ""


@pytest.mark.parametrize("state", ["waiting", "starting", "unavailable", "declined"])
def test_nonconnected_states_forbid_return_bytes_and_flush_pending_data(paired, state):
    meta = start(paired)
    assert native(paired, meta, PCM, JPEG)[0] == 200
    assert native(paired, meta, PCM, JPEG, state)[0] == 400
    assert native(paired, meta, state=state)[0] == 200
    assert audio(paired, meta).value() == {
        "return_state": state, "playback_ok": True, "audio": "", "picture": "", "display_ready": True}


@pytest.mark.parametrize("invalid", [
    {"Transfer-Encoding": "chunked"}, {"Content-Encoding": "gzip"}, {"Content-Type": "application/json"},
    {"X-Share-Seconds": "30"}, {"X-Call-Token": None}, {"X-Share-ID": None}, {"Origin": None},
])
def test_invalid_mobile_packet_fails_without_consuming_or_queuing(paired, invalid):
    meta = start(paired)
    assert native(paired, meta, PCM, JPEG)[0] == 200
    result = audio(paired, meta, **invalid)
    assert result.status in (400, 403, 409) and result.close_connection
    assert native(paired, meta)[1]["audio"] == ""
    assert base64.b64decode(audio(paired, meta).value()["picture"]) == JPEG


def test_packet_lengths_media_and_duplicate_headers_are_checked(paired):
    meta = start(paired)
    for data in (b"x", bytes(16002)):
        assert audio(paired, meta, data).status == 400
        assert native(paired, meta, data)[0] == 400
    for changes in ({"X-PCM-Length": "99"}, {"X-PCM-Length": "-2"}, {"X-Playback-OK": "yes"},
                    {"X-Return-State": "answer"}, {"Transfer-Encoding": "chunked"}, {"Content-Encoding": "gzip"}):
        assert native(paired, meta, PCM, **changes)[0] == 400
    assert native(paired, meta, jpeg=b"not a JPEG")[0] == 400
    assert native(paired, meta, jpeg=b"\xff\xd8" + bytes(131069) + b"\xff\xd9")[0] == 400
    for header in ("X-Share-ID", "X-Call-Token", "Content-Length", "Content-Type"):
        handler = Handler(None, {"Content-Type": RAW, "X-Flight-Wall": "family", "Cookie": paired.cookie,
                                 **call_headers(meta)})
        handler.headers[header] = handler.headers[header]
        assert paired.router.handle(handler, "POST", PHONE)
        assert handler.status in (400, 403, 409)
    assert native(paired, meta, state="waiting")[1]["audio"] == ""


def test_latest_bounds_and_independent_freshness_for_audio_and_jpeg():
    latest = call_exchange._Latest()
    latest.add(10, PCM * 4000, JPEG)
    latest.add(10.1, PCM[::-1])
    assert latest.take(10.2) == (PCM * 3999 + PCM[::-1], JPEG)
    assert latest.take(10.3) == (b"", b"")
    latest.add(20, PCM, JPEG)
    latest.add(20.4, PCM)
    audio_data, photo = latest.take(20.6)
    assert audio_data == PCM and not photo
    latest.add(30, PCM)
    latest.add(30.4, b"")
    assert latest.take(30.6) == (b"", b"")


def test_audio_rate_budget_recovers_and_muted_heartbeat_never_queues_a_sample(paired, monkeypatch):
    now = time.monotonic()
    monkeypatch.setattr(call_exchange, "time", SimpleNamespace(monotonic=lambda: now))
    meta = start(paired)
    assert native(paired, meta, state="waiting")[0] == 200
    assert audio(paired, meta).status == 200
    for _ in range(3):
        assert audio(paired, meta, b"\0\0").status == 200
    assert audio(paired, meta).status == 429
    assert native(paired, meta, state="waiting")[1]["audio"] == ""
    now += .1
    assert audio(paired, meta).status == 200


def test_display_timeout_drops_both_directions_before_reconnect(paired, monkeypatch):
    now = time.monotonic()
    monkeypatch.setattr(call_exchange, "time", SimpleNamespace(monotonic=lambda: now))
    meta = start(paired)
    assert native(paired, meta, PCM, JPEG)[0] == 200
    now += 1.6
    response = audio(paired, meta).value()
    assert not response["display_ready"] and not response["audio"] and not response["picture"]
    assert native(paired, meta)[1]["audio"] == ""
    assert audio(paired, meta).value()["display_ready"]
    assert base64.b64decode(native(paired, meta)[1]["audio"]) == PCM
