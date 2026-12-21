"""Synthetic, offline checks for the fixed-origin Broadcastify transport."""
from base64 import urlsafe_b64decode
import hmac
from io import BytesIO
import json
from unittest.mock import MagicMock

import pytest

from flightwall import broadcastify_api as api


CREDS = dict(api_key="synthetic-only-secret", key_id="test-key", app_id="test-app")
NOW = 1_700_000_000
GROUP = "c-71149"
URL = "https://calls.broadcastify.com/2026/node-1234.mp3?Signature=private%2Ftest&a=b"
MP3 = b"ID3" + bytes(600)


def row(**updates):
    return {**dict(groupId=GROUP, ts=NOW - 2, duration=2, freq=123.85, url=URL), **updates}


def live(**updates):
    return api.live(**{**dict(credentials=CREDS, group=GROUP, since=NOW - 60, now=NOW), **updates})


def call(url=URL):
    return api.Call(GROUP, NOW - 2, 2, url)


@pytest.fixture
def service(monkeypatch):
    make = MagicMock()
    monkeypatch.setattr(api, "HTTPSConnection", make)

    def reply(body, status=200, **headers):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        response = make.return_value.getresponse.return_value.__enter__.return_value
        response.status = status
        response.read1.side_effect = BytesIO(raw).read1
        response.getheader.side_effect = headers.get
        return make

    return reply


def test_one_signed_live_query_and_one_unsigned_audio_request(service):
    make = service(dict(calls=[row()], lastPos=NOW, serverTime=NOW))
    [found] = live()
    assert found == call() and "private" not in repr(found)
    make.assert_called_once_with("api.bcfy.io", timeout=5)
    conn = make.return_value
    request = conn.request.call_args
    assert request.args == ("GET", f"/calls/v1/live/?groups={GROUP}&pos={NOW - 60}")
    assert CREDS["api_key"] not in str(request)
    auth = request.kwargs["headers"]["Authorization"]
    assert auth.startswith("Bearer ") and "=" not in auth
    header, claims, signature = auth.removeprefix("Bearer ").split(".")
    assert json.loads(urlsafe_b64decode(header + "==")) == dict(alg="HS256", typ="JWT", kid="test-key")
    assert json.loads(urlsafe_b64decode(claims + "==")) == dict(iss="test-app", iat=NOW, exp=NOW + 90)
    expected = hmac.digest(CREDS["api_key"].encode(), f"{header}.{claims}".encode(), "sha256")
    assert expected == urlsafe_b64decode(signature + "==")
    service(MP3)
    assert api.download(found) == MP3
    make.assert_called_with("calls.broadcastify.com", timeout=5)
    request = conn.request.call_args
    assert request.args == ("GET", "/2026/node-1234.mp3?Signature=private%2Ftest&a=b")
    assert set(request.kwargs["headers"]) == {"User-Agent", "Accept", "Accept-Encoding"}
    assert conn.request.call_count == conn.close.call_count == 2


def test_local_window_and_channel_validation(service):
    service(dict(calls=[None, {}, row(), row(), row(ts=NOW - 50), row(ts=NOW - 61), row(ts=NOW + 1),
                        row(ts=float(NOW)), row(groupId="c-71148"), row(freq=123.851),
                        row(freq="123.85"), row(duration=True), row(duration=21), row(duration=0),
                        row(duration=2.5), row(url=None), row(url="https://other.example/a.mp3")]))
    assert [c.ts for c in live()] == [NOW - 50, NOW - 2]
    make = service(dict(calls=[row(ts=NOW - 901)]))
    assert live(since=NOW - 5000) == []
    assert make.return_value.request.call_args.args[1].endswith(f"pos={NOW - 900}")


def test_signed_recent_archive_uses_live_validation(service, monkeypatch):
    monkeypatch.setattr(api.time, "time", lambda: NOW + 610)
    start = NOW - 180
    make = service(dict(calls=[
        row(), row(), row(ts=start), row(ts=start-1), row(ts=NOW+1),
        row(groupId="c-71148"), row(freq=119.1), row(duration=21),
        row(url="https://other.example/m.mp3")]))
    assert api.archive(CREDS, GROUP, start, NOW) == [api.Call(GROUP, start, 2, URL), call()]
    request = make.return_value.request.call_args
    assert request.args == ("GET", f"/calls/v1/group_archives/{GROUP}/{start}/{NOW}")
    assert request.kwargs["headers"]["Authorization"].startswith("Bearer ")
    payload = request.kwargs["headers"]["Authorization"].split(".")[1]
    claims = json.loads(urlsafe_b64decode(payload + "=="))
    assert (claims["iat"], claims["exp"]) == (NOW + 610, NOW + 700)
    assert CREDS["api_key"] not in str(request)
    make.assert_called_once_with("api.bcfy.io", timeout=5)


@pytest.mark.parametrize("group,since", [
    ("c-1", NOW-60), (GROUP+"/other", NOW-60), (GROUP, NOW), (GROUP, NOW+1),
    (GROUP, NOW-601), (GROUP, float(NOW-60)), (GROUP, False)])
def test_invalid_archive_windows_do_not_connect(service, group, since):
    make = service({})
    with pytest.raises(api.Unavailable):
        api.archive(CREDS, group, since, NOW)
    make.assert_not_called()


def test_known_frequencies_only(service):
    assert len(api.CHANNELS) == 10
    for group, (_, khz) in api.CHANNELS.items():
        service(dict(calls=[row(groupId=group, freq=khz / 1000)]))
        assert live(group=group) == [api.Call(group, NOW - 2, 2, URL)]


@pytest.mark.parametrize("args", [
    dict(credentials={}), dict(credentials={**CREDS, "key_id": "one\ntwo"}),
    dict(credentials={**CREDS, "app_id": ""}), dict(credentials={**CREDS, "api_key": "short"}),
    dict(group=GROUP + "&group=other"), dict(since=True), dict(since=NOW + 1), dict(now=float(NOW)),
])
def test_bad_requests_never_connect(service, args):
    make = service(dict(calls=[]))
    with pytest.raises(api.Unavailable):
        live(**args)
    make.assert_not_called()


@pytest.mark.parametrize("url", [
    URL.replace("https:", "http:"), URL.replace("calls.", "user@calls."),
    URL.replace(".com/", ".com.example/"), URL.replace(".com/", ".com:443/"),
    URL.replace(".com/", ".com@other.example/"), URL.replace(".com/", ".com//"),
    URL.replace("2026", ".."), URL.replace("2026", "%2e%2e"), URL.replace("2026", "a\\b"),
    URL + "\n", URL + "#anchor", URL + " ", URL + "x" * 4100, URL.replace(".mp3", ".wav"),
])
def test_refuse_bad_media_targets_before_connecting(service, url):
    make = service(MP3)
    assert api.download(call(url)) is None
    make.assert_not_called()


@pytest.mark.parametrize("status", [401, 402, 403, 429])
def test_backoff_without_retry(service, status):
    make = service(b"", status)
    with pytest.raises(api.Backoff):
        live()
    make.return_value.request.assert_called_once()
    make.return_value.close.assert_called_once()


@pytest.mark.parametrize("body", [
    b"garbage", b" " * 500_001 + b'{"calls":[]}', [], {}, {"calls": {}},
    {"calls": [row()], "errors": [{"message": "private info"}]},
])
def test_malformed_payloads_and_reported_errors(service, body):
    service(body)
    with pytest.raises(api.Unavailable) as exc:
        live()
    assert "private" not in str(exc.value)


def test_no_redirects_and_no_sensitive_errors(service):
    make = service(MP3, 302, Location="https://example.com")
    with pytest.raises(api.Unavailable):
        live()
    assert api.download(call()) is None
    assert make.return_value.request.call_count == 2
    make.return_value.request.side_effect = OSError("private signed url")
    with pytest.raises(api.Unavailable) as exc:
        live()
    assert "private" not in str(exc.value) and exc.value.__suppress_context__
    assert api.download(call()) is None
    assert make.return_value.close.call_count == 4


@pytest.mark.parametrize("body, headers", [
    (b"ID3", {}), (b"<html>" + MP3, {}), (MP3 + bytes(900_000), {}),
    (MP3, {"Content-Encoding": "gzip"}), (MP3, {"Content-Length": "999999"}),
    (MP3, {"Content-Length": "640"}),
])
def test_malformed_or_unbounded_audio(service, body, headers):
    service(body, **headers)
    assert api.download(call()) is None


def test_mp3_frame_without_id3_tag(service):
    frame = b"\xff\xfb" + bytes(900)
    service(frame, **{"Content-Length": str(len(frame))})
    assert api.download(call()) == frame
