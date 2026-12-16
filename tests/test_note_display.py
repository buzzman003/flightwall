"""Synthetic message turns. These tests never open a camera, speaker or network."""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from PIL import Image
import pytest

from flightwall import display, note_player as player, render
from test_display_transitions import NOW, gui, key, status_for


HOME = [{"key": "home", "view": "home", "duration_seconds": 5}]
IMAGE = Image.new("RGB", (1280, 720), (210, 94, 120))


def recording(kind="voice", caller="Chris", until=None):
    return {"kind": kind, "caller": caller, "id": ("a" if caller == "Chris" else "b") * 32,
            "created": (NOW - timedelta(seconds=10)).isoformat(),
            "until": until.isoformat() if until else None, "seconds": 120.}


@pytest.fixture
def deck(monkeypatch):
    pg = pytest.importorskip("pygame")
    deck = SimpleNamespace(pg=pg, rows=[recording("video")], jobs=[], dismissed=[], focused=True)
    class Job:
        def __init__(self, root, note, start):
            self.start = start
            self.started = display.time.monotonic()
            self.status = "playing"
            self.picture = IMAGE if note["kind"] == "video" else None
            self.stopped = False
            deck.jobs.append(self)

        def stop(self):
            self.stopped = True

    def dismiss(root, identifier):
        deck.dismissed.append(identifier)
        deck.rows[:] = [row for row in deck.rows if row["id"] != identifier]
        return True

    monkeypatch.setattr(player, "_Playback", Job)
    monkeypatch.setattr(player.family_notes, "list_notes", lambda _: list(deck.rows))
    monkeypatch.setattr(player.family_notes, "acknowledge", dismiss)
    monkeypatch.setattr(pg.display, "get_active", lambda: True)
    monkeypatch.setattr(pg.key, "get_focused", lambda: deck.focused)
    return deck


def test_video_note_keeps_timers_ticker_and_unfiltered_pixels_until_navigation(monkeypatch, tmp_path, deck):
    pg = deck.pg
    status = status_for() | {"shopping_list": {"items": [{"name": "Pie"}]},
                             "timers": [{"label": "Rice", "ends_at": (NOW + timedelta(minutes=20)).isoformat()}]}
    run = gui(monkeypatch, [[], [], [], [], [key(pg, pg.K_RIGHT)]], status=status, slots=HOME,
              times=[0, 5, 5.1, 93, 94], data_dir=tmp_path)
    frame = run.frames[3]
    assert "timer_tiles" in frame.info and "shopping_scroll" in frame.info
    assert "camera_highlight_video" in frame.info
    assert run.caches[3] == (False, True, True)
    output = display._present_frame(frame, {"led_effect": True, "brightness": .5}, (1024, 576))
    assert output.getpixel((230, 280)) == (105, 47, 60)
    assert "camera_highlight_video" not in run.frames[-1].info
    assert deck.jobs[0].stopped and not deck.dismissed


def test_dismiss_targets_one_visible_note_only(monkeypatch, tmp_path, deck):
    pg = deck.pg
    deck.rows.append(recording(caller="Lisa"))
    down = key(pg, pg.K_d)
    up = pg.event.Event(pg.KEYUP, key=pg.K_d)
    run = gui(monkeypatch, [[down], [up], [key(pg, pg.K_RIGHT)], [], [down], [down], [up]],
              slots=HOME, data_dir=tmp_path)
    assert deck.dismissed == ["a"*32] and len(deck.jobs) == 2
    assert all(job.stopped for job in deck.jobs)
    assert "camera_highlight_video" in run.frames[3].info
    assert "camera_highlight_video" not in run.frames[4].info
    assert run.caches[4] == (False, True, True)


def test_no_dismissal_from_queued_repeat_or_modified_key(monkeypatch, tmp_path, deck):
    pg = deck.pg
    queued = iter([True, False])
    monkeypatch.setattr(pg.event, "peek", lambda *args, **kwargs: next(queued, False))
    up = pg.event.Event(pg.KEYUP, key=pg.K_d)
    gui(monkeypatch, [[], [key(pg, pg.K_RIGHT)], [key(pg, pg.K_d)], [up],
                      [pg.event.Event(pg.KEYDOWN, key=pg.K_d, repeat=True)], [up],
                      [pg.event.Event(pg.KEYDOWN, key=pg.K_d, mod=pg.KMOD_CTRL)]],
        slots=HOME, data_dir=tmp_path)
    assert not deck.dismissed


@pytest.mark.parametrize("case", ["demo", "guest", "disconnected", "unfocused"])
def test_ineligible_board_does_not_even_read_note_inventory(monkeypatch, tmp_path, deck, case):
    status = status_for(demo=case == "demo", guest_mode=case == "guest")
    if case == "disconnected":
        status["backend_available"] = False
    deck.focused = case != "unfocused"
    with patch.object(player.family_notes, "list_notes") as inventory:
        gui(monkeypatch, [[], []], times=[0, 8], status=status, slots=HOME, data_dir=tmp_path)
        inventory.assert_not_called()
    assert not deck.jobs


def test_arrival_hold_takes_precedence_during_note(monkeypatch, tmp_path, deck):
    flight = {"key": "flight_scene", "view": "flight_scene", "arrival_hold": True, "duration_seconds": 10}
    def slots(*args, **kwargs):
        return HOME + [flight] if display.time.monotonic() >= 6 else HOME
    monkeypatch.setattr(display, "build_rotation", slots)
    run = gui(monkeypatch, [[], [], [], []], times=[0, 5, 5.1, 6], slots=None, data_dir=tmp_path)
    assert "camera_highlight_video" in run.frames[2].info and deck.jobs[0].stopped
    assert run.states[-1]["view"] == "flight_scene" and not deck.dismissed


def test_finished_playback_advances_and_repeats_next_rotation(monkeypatch, tmp_path, deck):
    job = player._Playback
    def completed(*args):
        played = job(*args)
        played.status = "finished"
        return played
    monkeypatch.setattr(player, "_Playback", completed)
    run = gui(monkeypatch, [[], [], [], [], []], times=[0, 5, 5.1, 6, 11], slots=HOME, data_dir=tmp_path)
    assert run.caches[3][1] is False and len(deck.jobs) == 2 and not deck.dismissed


@pytest.mark.parametrize("case", ["guest", "expires", "offline", "settings", "focus", "sleep", "share"])
def test_private_turn_ends_during_interruptions(monkeypatch, tmp_path, deck, case):
    pg = deck.pg
    status = status_for()
    events = []
    if case == "guest":
        events = [key(pg, pg.K_g)]
    if case == "settings":
        events = [key(pg, pg.K_s)]
    if case == "focus":
        events = [pg.event.Event(pg.WINDOWFOCUSLOST)]
    if case == "expires":
        deck.rows[0]["until"] = (NOW + timedelta(seconds=3)).isoformat()
    if case == "sleep":
        status["config"].update(sleep_enabled=True, sleep_start="13:01", sleep_end="14:00")
    if case == "share":
        from flightwall.share_viewer import ShareViewer
        def introduce(self, *args, **kwargs):
            if display.time.monotonic() >= 3:
                self._key = "c" * 32
                return Image.new("RGB", (20, 20))
        monkeypatch.setattr(ShareViewer, "frame", introduce)
        monkeypatch.setattr(ShareViewer, "_stop", Mock())
    run = gui(monkeypatch, [[], [key(pg, pg.K_RIGHT)], [], events], status=status, slots=HOME,
              times=[0, .2, .3, 60 if case == "sleep" else 3], data_dir=tmp_path, fail_fetch=case == "offline")
    assert "camera_highlight_video" in run.frames[2].info
    assert "camera_highlight_video" not in run.frames[3].info
    assert deck.jobs[0].stopped and not deck.dismissed
    assert run.caches[3][2]


def test_paused_note_expires_even_between_scans(tmp_path, deck):
    deck.rows[0]["until"] = (NOW + timedelta(seconds=.25)).isoformat()
    notes = player.NotePlayer(tmp_path)
    slot, = notes.slots(0, NOW, True)
    notes.update(slot, False)
    notes.update(slot, True)
    assert notes.picture is IMAGE and deck.jobs[0].stopped
    assert not notes.slots(.25, NOW + timedelta(seconds=.25), True)
    assert notes.key is None and notes.picture is None


def test_pause_resume_and_completion_allow_replay_next_lap(tmp_path, deck):
    notes = player.NotePlayer(tmp_path)
    slot, = notes.slots(0, NOW, True)
    notes.update(slot, False)
    deck.jobs[-1].started -= 20
    notes.update(slot, True)
    assert notes.job is None and notes.status == "paused" and deck.jobs[-1].stopped
    notes.update(slot, False)
    assert 20 <= deck.jobs[-1].start < 21
    deck.jobs[-1].status = "finished"
    notes.update(slot, False)
    assert notes.job is None and notes.status == "finished"
    notes.update(HOME[0], False)
    notes.update(slot, False)
    assert len(deck.jobs) == 3 and deck.jobs[-1].start == 0
    assert not deck.dismissed


@pytest.mark.parametrize("kind", ["video", "voice"])
def test_note_art_sender_controls_and_time_fit(tmp_path, deck, kind):
    deck.rows = [recording(kind)]
    notes = player.NotePlayer(tmp_path)
    slot, = notes.slots(0, NOW, True)
    notes.update(slot, False)
    deck.jobs[-1].started -= 63
    notes.update(slot, False)
    state = {"deck_count": 23, "deck_index": 2}
    with patch.object(player, "_text", wraps=player._text) as text:
        frame = notes.render(state, NOW, ZoneInfo("America/Chicago"))
    assert frame.size == (512, 256)
    assert {"D", "DISMISS", "Chris", "1:03 / 2:00"}.issubset({c.args[2] for c in text.call_args_list})
    for call in text.call_args_list:
        x, y = call.args[1]
        size = call.args[4] if len(call.args) > 4 else 1
        width = render._width(call.args[2], size)
        if call.kwargs.get("align") == "center":
            x -= width // 2
        assert 0 < x and x + width < 497 and 46 < y and y + 7 * size < 226


@pytest.mark.parametrize("video", [False, True])
def test_command_uses_restricted_descriptor_and_pcm_audio(video):
    command = player._command(7, 9, video, 9, 111)
    assert command[command.index("-protocol_whitelist")+1] == "fd,pipe"
    assert command[command.index("-fd")+1] == "7" and command[command.index("-i")+1] == "fd:"
    assert "-re" in command and command[command.index("-ss")+1] == "9.0000"
    assert ("pipe:1" in command) is video
    assert "0:a:0" in command and command[-1] == "pipe:9"
    assert command[command.index("-ar")+1] == "16000"
    assert command.count("111.0000") == 1 + int(video)
