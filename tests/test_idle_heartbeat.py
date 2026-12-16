"""No cameras or private household data are needed for the idle heartbeat."""
from unittest.mock import Mock

import pytest

from flightwall import display as app
from test_call_board import display
from test_call_exchange import paired, phone, server, start
from test_display_idle import asleep
from test_display_transitions import gui, key


IDLE = {"X-Flight-Wall-Idle": "1"}


def test_quiet_poll_omits_deck_but_calls_use_full_privacy_checks(paired, server):
    full = Mock(return_value={"full": True})
    server.callbacks["get_display_status"] = full
    code, quiet = display(server, "sleeping", **IDLE)
    assert code == 200 and quiet["idle_only"] is True
    assert set(quiet) == {"idle_only", "config"}
    assert set(quiet["config"]) == {"sleep_start", "sleep_end", "sleep_enabled", "demo", "guest_mode", "timezone"}
    assert paired("share-state").value()["boardState"] == "sleeping"
    full.assert_not_called()
    assert display(server, None, **IDLE)[0] == 400
    assert display(server, "sleeping", Origin="https://example.org", **IDLE)[0] == 403
    assert display(server, "sleeping", **{"X-Flight-Wall-Idle": "2"})[0] == 400
    call = start(paired)
    code, result = display(server, "sleeping", **IDLE)
    assert code == 200 and result["full"] and result["quick_share"]["id"] == call["id"]
    assert "call_token" not in result["quick_share"]
    full.assert_called_once()
    assert paired("share-stop", {"id": call["id"]}).status == 200
    assert display(server, "sleeping", **IDLE)[1] == quiet
    assert display(server, "awake")[1] == {"full": True}


def test_real_connection_only_asks_for_short_response_while_parked(paired, server):
    server.callbacks["get_display_status"] = Mock(return_value={"full": True})
    conn = app.BackendConnection(paired.router.data_dir, {"control_port": server.address[1]})
    assert conn.idle_status() == {"full": True}
    conn.board_sleeping = True
    assert conn.idle_status()["idle_only"]
    assert conn.status() == {"full": True}


@pytest.mark.parametrize("offline", [True, False])
def test_wake_reloads_cards_without_drawing_a_partial_or_stale_response(monkeypatch, offline):
    pg = pytest.importorskip("pygame")
    check = Mock(return_value={"idle_only": True, "config": {"sleep_enabled": True}})
    result = gui(monkeypatch, [[], [], [key(pg, pg.K_w)], []], times=[0, 2, 2.125, 2.25],
                 status=asleep(), fail_fetch=offline, idle_read=check)
    check.assert_called_once()
    assert result.frames[0].getbbox() is None
    assert len(result.states) == (0 if offline else 2)


def test_morning_wakes_without_waiting_for_next_heartbeat(monkeypatch):
    check = Mock(return_value={"idle_only": True, "config": {"sleep_enabled": True}})
    result = gui(monkeypatch, [[], [], []], times=[0, 3599.5, 3600], status=asleep(), idle_read=check)
    check.assert_called_once()
    assert len(result.states) == 1
