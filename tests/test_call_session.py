"""Synthetic Companion ↔ native viewer tests. These never touch real devices."""
import base64
from datetime import datetime, timezone
import time
from unittest.mock import Mock

import pytest

from flightwall.display import BackendConnection
from flightwall.remote import RemoteServer
from flightwall.share_viewer import ShareViewer
from test_family_companion import phone, join
from test_quick_share import send, _image


def _wait(predicate):
    for _ in range(150):
        if predicate():
            return
        time.sleep(.01)
    assert predicate()


@pytest.fixture
def intercom(phone, monkeypatch):
    join(phone, "chris", device="tablet")
    media = Mock(playback_ok=True)
    factory = Mock(return_value=media)
    monkeypatch.setattr("flightwall.call_session.CallMedia", factory)
    config = phone.runtime.config.get()
    server = RemoteServer(phone.router.data_dir, phone.runtime.config.get, {
        "get_display_status": lambda: {"config": config}}, port=0).start()
    server._onboarding = phone.router
    connection = BackendConnection(phone.router.data_dir, {"control_port": server.address[1]})
    viewer = ShareViewer(connection)

    def start(invite=True):
        result = phone("share-call", {"seconds": 120, "talkback": invite}).value()
        state = connection.status()
        headers = {"X-Call-Token": result["call_token"], "X-Share-ID": result["id"]}
        assert result["call_token"] not in str(state)
        assert state["quick_share"]["caller"] == "Chris"
        def show(allowed=True):
            return viewer.frame(state, config, time.monotonic(), datetime.now(timezone.utc), allowed=allowed)
        def upload(pcm):
            return send(phone, "audio", pcm, **headers, **{"X-Share-Seconds": None})
        assert show() is None
        viewer.answer(True)
        assert viewer.return_state == "off"
        assert not media.enable_return.called
        assert upload(bytes(2)).value()["display_ready"] is False
        assert send(phone, "frame", _image("JPEG"), **headers).status == 200
        _wait(lambda: show() is not None)
        _wait(lambda: phone.router.companion.share.call.display_at is not None)
        return show, upload

    try:
        yield viewer, media, start
    finally:
        viewer.close()
        server.stop()


def test_answered_call_media_round_trip_and_local_stop(intercom, phone):
    viewer, media, start = intercom
    jpeg = _image("JPEG")
    media.read_return.return_value = (b"\x02\x03", jpeg, "connected")
    show, upload = start()
    assert viewer.return_state == "waiting"
    packet = upload(b"\x01\x02" * 125).value()
    assert packet["display_ready"] and not packet["picture"] and not packet["audio"]
    _wait(lambda: media.play.called)
    media.play.assert_called_once_with(b"\x01\x02" * 125)
    media.enable_return.assert_not_called()
    viewer.answer(True)
    _wait(lambda: phone.router.companion.share.call.state == "connected")
    media.enable_return.assert_called_once_with()
    result = upload(bytes(2)).value()
    assert result["return_state"] == "connected"
    assert base64.b64decode(result["picture"]) == jpeg
    assert base64.b64decode(result["audio"])[:2] == b"\x02\x03"
    assert show(False) is None and not viewer.active
    assert media.close.called
    _wait(lambda: phone.router.companion.share.state() is None)
    assert upload(bytes(2)).status == 409
    assert show() is None


@pytest.mark.parametrize("invite", [True, False])
def test_decline_and_one_way_never_open_devices(intercom, phone, invite):
    viewer, media, start = intercom
    show, upload = start(invite)
    viewer.answer(False)
    viewer.answer(True)
    state = "declined" if invite else "off"
    _wait(lambda: phone.router.companion.share.call.state == state)
    assert upload(bytes(2)).value()["return_state"] == state
    media.enable_return.assert_not_called()
    media.read_return.assert_not_called()
    media.play.assert_not_called()
    viewer._picture_at -= 2.1
    assert show() is None
    assert media.close.called and not viewer.active


def test_stalled_tv_or_replaced_call_never_keeps_consent(intercom, phone):
    viewer, media, start = intercom
    media.read_return.return_value = (b"", b"", "starting")
    show, upload = start()
    viewer.answer(True)
    _wait(lambda: media.enable_return.called)
    viewer._session.seen -= 2
    _wait(lambda: media.close.called)
    assert show() is None
    _wait(lambda: phone.router.companion.share.state() is None)
    media.reset_mock()
    show, upload = start()
    assert viewer.return_state == "waiting"
    assert phone("share-stop").status == 200
    _wait(lambda: media.close.called)
    assert show() is None
    media.enable_return.assert_not_called()
