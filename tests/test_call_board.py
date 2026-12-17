"""Board status uses synthetic paired browsers and loopback. No media devices."""
from contextlib import closing
import http.client
import json

from flightwall import quick_share
from flightwall.remote import RemoteServer
from test_call_exchange import phone, paired, server, start
from test_onboarding import ADMIN, ORIGIN


def display(api, state=None, **extra):
    headers = {"Authorization": "Bearer " + ADMIN}
    if state is not None:
        headers["X-Flight-Wall-Board"] = state
    with closing(http.client.HTTPConnection(*api.address, timeout=3)) as connection:
        connection.request("GET", "/api/v1/display", headers=headers | extra)
        with connection.getresponse() as result:
            assert result.getheader("Cache-Control") == "no-store"
            if result.status == 200 and state:
                assert result.getheader("X-Flight-Wall-Board") == state
            return result.status, json.loads(result.read())


def test_board_report_available_on_first_visit_without_starting_a_call(paired):
    api = RemoteServer(paired.router.data_dir, paired.runtime.config.get, paired.router.callbacks, port=0).start()
    try:
        assert api._onboarding is None
        assert display(api, "sleeping")[0] == 200
        with closing(http.client.HTTPConnection(*api.address, timeout=3)) as connection:
            connection.request("POST", "/companion/share-state", b"{}", {
                "Host": "board.example.test", "Origin": ORIGIN, "Cookie": paired.cookie,
                "X-Flight-Wall": "family", "Content-Type": "application/json"})
            with connection.getresponse() as result:
                assert result.status == 200
                assert json.loads(result.read()) == {"share": None, "boardState": "sleeping"}
        assert api._onboarding.companion.share.call is None
    finally:
        api.stop()


def test_effective_sleep_status_and_manual_wake_expire_without_native_display(paired, server, monkeypatch):
    server.callbacks["get_display_status"] = lambda: {"ok": True}
    clock = [100]
    monkeypatch.setattr(quick_share, "time", type("Clock", (), {"monotonic": lambda: clock[0]}))
    assert paired("share-state").value() == {"share": None, "boardState": "unavailable"}
    assert display(server, "sleeping") == (200, {"ok": True})
    assert paired("state").value()["boardState"] == "sleeping"
    assert paired("share-state").value() == {"share": None, "boardState": "sleeping"}
    clock[0] += 5
    assert display(server, "awake")[0] == 200
    assert paired("state").value()["boardState"] == "awake"
    clock[0] += quick_share.BOARD_TIMEOUT - 1
    assert display(server)[0] == 200  # A plain maintenance read must not refresh it.
    assert paired("share-state").value()["boardState"] == "awake"
    clock[0] += 1
    assert paired("share-state").value() == {"share": None, "boardState": "unavailable"}


def test_board_status_is_never_a_browser_wake_action(paired, server):
    server.callbacks["get_display_status"] = lambda: {"ok": True}
    board_reports = []
    server.callbacks["observe_board"] = board_reports.append
    assert display(server, "sleeping")[0] == 200
    for changes, status in [
        ({"Origin": ORIGIN}, 403), ({"X-Forwarded-For": "127.0.0.1"}, 403),
        ({"Host": "board.example.test"}, 403), ({"Forwarded": "for=127.0.0.1"}, 403),
        ({"Authorization": "Bearer " + server.alexa_token_path.read_text().strip()}, 401),
        ({"Authorization": "", "Cookie": paired.cookie}, 401),
    ]:
        assert display(server, "awake", **changes)[0] == status
    assert display(server, "wake")[0] == 400
    assert paired("share-state", {"boardState": "awake"}).status == 400
    assert paired("share-state").value() == {"share": None, "boardState": "sleeping"}
    assert paired.router.companion.share.call is None
    assert display(server)[0] == 200
    assert board_reports == ["sleeping"]
    assert display(server, "sleeping", **{"X-Flight-Wall-Idle": "1"})[0] == 200
    assert display(server, "awake")[0] == 200
    assert board_reports == ["sleeping", "sleeping", "awake"]


def test_hangup_restores_sleep_status_without_shared_secrets(paired, server):
    server.callbacks["get_display_status"] = lambda: {"ok": True}
    assert display(server, "sleeping")[0] == 200
    call = start(paired)
    sharing = paired("share-state").value()
    assert sharing["share"]["id"] == call["id"] and "call_token" not in sharing["share"]
    assert paired("share-stop", {"id": call["id"]}).status == 200
    assert paired("share-state").value() == {"share": None, "boardState": "sleeping"}
    assert paired.router.companion.share.call is None
