"""Private date, playback and presentation checks with fictional footage."""
from datetime import datetime, timedelta, timezone
import json
import os
from unittest.mock import patch
from zoneinfo import ZoneInfo

from PIL import Image, ImageChops
import pytest

from flightwall.camera_highlights import ACTIVITY_FILE, CameraHighlights, THUMB_BOX, THUMB_REQUEST, VIDEO_BOX
from flightwall.display import _present_frame
from flightwall.render import render_frame


NOW = datetime(2026, 11, 2, 14, tzinfo=timezone.utc)
ZONE = ZoneInfo("America/Chicago")
ID = "c" * 32


class Player:
    active = False
    status = "idle"
    path = None

    def close(self):
        self.active = False
        self.status = "idle"

    def start(self, path, *, excerpt_start_ms=None):
        self.path = path
        self.excerpt_start_ms = excerpt_start_ms
        self.active = True
        self.status = "playing"
        return True

    def frame(self):
        return Image.new("RGB", (640, 360), (90, 120, 150)) if self.active else None


def write(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    path.chmod(0o600)


def index(folder, *, at="2026-11-01T06:35:00+00:00", events=None, sampled=NOW, schema=2):
    rows = [{"id": ID, "camera": "West Driveway Fixture", "at": at}] if events is None else events
    write(folder / "index.json", {"schema": schema, "sampled_at": sampled.isoformat(), "events": rows})


def test_grouped_clips_can_be_reopened_without_retaining_guest_selection(tmp_path):
    tmp_path.chmod(0o700)
    earlier = {"id": "b" * 32, "camera": "West Fixture",
               "at": (NOW - timedelta(minutes=1)).isoformat(), "highlight": False}
    latest = {"id": ID, "camera": "West Fixture", "at": NOW.isoformat(), "highlight": True}
    index(tmp_path, events=[earlier, latest], schema=3)
    deck = CameraHighlights(exchange=tmp_path, player=Player())
    assert deck.update(0, NOW, ZONE, permitted=True)
    assert [row[2] for row in deck.rows] == [ID]
    assert deck.view(ZONE)["has_groups"]

    deck.toggle_all(NOW)
    assert deck.view(ZONE)["show_all"]
    assert [row[2] for row in deck.rows] == [ID, earlier["id"]]
    deck.move(1)
    deck.thumbnail_frame(0, NOW, visible=True)
    deck.toggle_playback(0, NOW)
    assert deck.active and (tmp_path / "request.json").exists()

    deck.toggle_all(NOW)
    assert not deck.view(ZONE)["show_all"]
    assert not deck.active and not (tmp_path / "request.json").exists()
    assert not (tmp_path / THUMB_REQUEST).exists()
    assert [row[2] for row in deck.rows] == [ID]

    deck.toggle_all(NOW)
    assert not deck.update(1, NOW, ZONE, permitted=False)
    assert not deck.rows
    assert deck.update(1, NOW, ZONE, permitted=True)
    assert not deck.view(ZONE)["show_all"] and len(deck.rows) == 1


def test_refresh_keeps_playing_clip_when_newer_event_takes_its_place(tmp_path):
    tmp_path.chmod(0o700)
    first = {"id": ID, "camera": "West Fixture", "at": NOW.isoformat(), "highlight": True}
    index(tmp_path, events=[first], schema=3)
    deck = CameraHighlights(exchange=tmp_path, player=Player())
    assert deck.update(0, NOW, ZONE, permitted=True)
    deck.toggle_playback(0, NOW)

    later = NOW + timedelta(minutes=1)
    newest = {"id": "b" * 32, "camera": "West Fixture", "at": later.isoformat(), "highlight": True}
    index(tmp_path, events=[newest, first | {"highlight": False}], sampled=later, schema=3)
    assert deck.update(2, later, ZONE, permitted=True)
    assert deck.active and deck.rows[deck.selected][2] == ID

    deck.stop()
    assert deck.update(3, later, ZONE, permitted=True)
    assert [row[2] for row in deck.rows] == [newest["id"]]


def test_grouped_index_rejects_invalid_flags_and_missing_representatives(tmp_path):
    tmp_path.chmod(0o700)
    row = {"id": ID, "camera": "West Fixture", "at": NOW.isoformat()}
    deck = CameraHighlights(exchange=tmp_path)
    for tick, event in ((0, row), (2, row | {"highlight": 1}), (4, row | {"highlight": False})):
        index(tmp_path, events=[event], schema=3)
        assert not deck.update(tick, NOW, ZONE, permitted=True)


def test_rolling_window_preserves_both_local_clocks_across_dst(tmp_path):
    tmp_path.chmod(0o700)
    index(tmp_path, events=[
        {"id": ID, "camera": "West Fixture", "at": "2026-11-01T06:35:00+00:00"},
        {"id": "b" * 32, "camera": "East Fixture", "at": "2026-11-01T07:35:00+00:00"},
    ])
    deck = CameraHighlights(exchange=tmp_path)
    assert deck.update(0, NOW, ZONE, permitted=True)
    rows = deck.view(ZONE)["rows"]
    assert [date.strftime("%H:%M %Z") for date, _ in rows] == ["01:35 CST", "01:35 CDT"]
    assert not deck.update(1, NOW + timedelta(days=1), ZONE, permitted=True)
    index(tmp_path, at=(NOW + timedelta(seconds=1)).isoformat())
    assert not deck.update(3, NOW, ZONE, permitted=True)


def test_index_shows_today_and_ages_out_old_clips_between_refreshes(tmp_path):
    tmp_path.chmod(0o700)
    boundary = NOW - timedelta(hours=48) + timedelta(seconds=1)
    rows = [{"id": "b" * 32, "camera": "Older", "at": boundary.isoformat()},
            {"id": ID, "camera": "Latest", "at": NOW.isoformat()}]
    index(tmp_path, events=rows)
    player = Player()
    deck = CameraHighlights(exchange=tmp_path, player=player)
    assert deck.update(0, NOW, ZONE, permitted=True)
    assert [name for _, name, _ in deck.rows] == ["Latest", "Older"]
    deck.move(1)
    deck.toggle_playback(0, NOW)
    assert deck.active
    assert deck.update(1, NOW + timedelta(seconds=1), ZONE, permitted=True)
    assert [name for _, name, _ in deck.rows] == ["Latest"]
    assert deck.selected == 0 and not deck.active and not (tmp_path / "request.json").exists()


def test_page_navigation_preserves_row_offset_and_stays_inside_short_final_page(tmp_path):
    tmp_path.chmod(0o700)
    rows = [{"id": f"{i:032x}", "camera": f"Fixture {i}", "at": (NOW - timedelta(minutes=i)).isoformat()}
            for i in range(12)]
    index(tmp_path, events=rows)
    deck = CameraHighlights(exchange=tmp_path)
    assert deck.update(0, NOW, ZONE, permitted=True)
    deck.move(1)
    deck.move_page(1)
    assert (deck.selected, deck.view(ZONE)["first"]) == (6, 6)
    deck.move_page(1)
    deck.move_page(1)
    assert (deck.selected, deck.view(ZONE)["first"], len(deck.view(ZONE)["rows"])) == (11, 11, 2)
    deck.move_page(-1)
    assert deck.selected == 6
    deck.move_page(-1)
    deck.move_page(-1)
    assert deck.selected == 1


def test_latest_row_advances_but_other_selection_survives_a_new_event(tmp_path):
    tmp_path.chmod(0o700)
    rows = [{"id": f"{i:032x}", "camera": f"Fixture {i}", "at": (NOW + timedelta(minutes=i)).isoformat()}
            for i in range(3)]
    deck = CameraHighlights(exchange=tmp_path)
    index(tmp_path, events=rows[:1])
    assert deck.update(0, NOW, ZONE, permitted=True)
    second = NOW + timedelta(minutes=1)
    index(tmp_path, events=rows[:2], sampled=second)
    assert deck.update(2, second, ZONE, permitted=True)
    assert deck.rows[deck.selected][2] == rows[1]["id"]
    deck.move(1)
    third = NOW + timedelta(minutes=2)
    index(tmp_path, events=rows, sampled=third)
    assert deck.update(4, third, ZONE, permitted=True)
    assert deck.rows[0][2] == rows[-1]["id"]
    assert deck.rows[deck.selected][2] == rows[0]["id"]


def test_only_fresh_matching_reply_plays_and_guest_cancels(tmp_path):
    tmp_path.chmod(0o700)
    index(tmp_path)
    player = Player()
    deck = CameraHighlights(exchange=tmp_path, player=player)
    assert deck.update(0, NOW, ZONE, permitted=True)
    deck.toggle_playback(0, NOW)
    request = json.loads((tmp_path / "request.json").read_text())
    reply = {"schema": 1, "id": ID, "nonce": request["nonce"], "status": "ready"}
    write(tmp_path / "playback.json", reply | {"nonce": "7" * 32})
    assert deck.video_frame(1, NOW) is None and not player.active
    write(tmp_path / "playback.json", reply)
    assert deck.video_frame(2, NOW).size == (640, 360)
    assert player.path.name == "clip-" + request["nonce"] + ".mp4"
    assert not deck.update(2.1, NOW, ZONE, permitted=False)
    assert (tmp_path / "request.json").exists() is False
    assert deck.video_frame(2.2, NOW) is None and deck.rows == ()


def test_expired_request_never_plays_late(tmp_path):
    tmp_path.chmod(0o700)
    index(tmp_path)
    player = Player()
    deck = CameraHighlights(exchange=tmp_path, player=player)
    assert deck.update(0, NOW, ZONE, permitted=True)
    deck.toggle_playback(0, NOW)
    request = json.loads((tmp_path / "request.json").read_text())
    assert deck.video_frame(70, NOW) is None
    write(tmp_path / "playback.json", {"schema": 1, "id": ID, "nonce": request["nonce"], "status": "ready"})
    assert deck.video_frame(71, NOW) is None and not player.active


def test_playlist_skips_failed_and_expired_clips_and_restores_highlights(tmp_path):
    tmp_path.chmod(0o700)
    at_times = [NOW, NOW - timedelta(minutes=2), NOW - timedelta(hours=48) + timedelta(seconds=10)]
    ids = [f"{i:032x}" for i in range(3)]
    fixtures = [{"id": identifier, "camera": "Fixture", "at": at.isoformat(), "highlight": i != 1}
                for i, (identifier, at) in enumerate(zip(ids, at_times))]
    index(tmp_path, events=fixtures, schema=3)
    player = Player()
    deck = CameraHighlights(exchange=tmp_path, player=player)
    assert deck.update(0, NOW, ZONE, permitted=True)
    deck.toggle_playlist(0, NOW)
    assert deck.active and deck.view(ZONE)["playlist"] == (1, 3)
    path = tmp_path / "request.json"
    first = json.loads(path.read_text())
    assert first["id"] == ids[0]
    write(tmp_path / "playback.json", {"schema": 1, "status": "unavailable", "id": ids[0], "nonce": first["nonce"]})
    assert deck.video_frame(1, NOW + timedelta(seconds=1)) is None
    second = json.loads(path.read_text())
    assert second["id"] == ids[1]  # A also plays clips hidden in grouped browsing.
    write(tmp_path / "playback.json", {"schema": 1, "status": "ready", "id": ids[1], "nonce": second["nonce"]})
    assert deck.video_frame(2, NOW + timedelta(seconds=2)).size == (640, 360)
    later = NOW + timedelta(seconds=10)
    still_current = fixtures[:2]
    new = fixtures[0] | {"id": "d" * 32, "at": later.isoformat()}
    index(tmp_path, events=[new, *still_current], sampled=later, schema=3)
    assert deck.update(10, later, ZONE, permitted=True)
    player.status = "finished"
    assert deck.video_frame(10, later) is None
    assert not deck.active and not path.exists()
    assert [row[2] for row in deck.rows] == [new["id"], ids[0]]
    assert deck.view(ZONE)["message"] == "PLAYLIST COMPLETE / 2 SKIPPED"


def test_playlist_toggle_clears_queue_and_ignores_late_video_reply(tmp_path):
    tmp_path.chmod(0o700)
    index(tmp_path)
    player = Player()
    deck = CameraHighlights(exchange=tmp_path, player=player)
    assert deck.update(0, NOW, ZONE, permitted=True)
    deck.toggle_playlist(0, NOW)
    request = json.loads((tmp_path / "request.json").read_text())
    deck.toggle_playlist(1, NOW)
    assert not deck.active and not (tmp_path / "request.json").exists()
    write(tmp_path / "playback.json", {"schema": 1, "id": ID, "nonce": request["nonce"], "status": "ready"})
    assert deck.video_frame(1, NOW) is None and not player.active
    deck.toggle_playlist(2, NOW)
    assert deck.active
    assert not deck.update(3, NOW, ZONE, permitted=False)
    assert not deck.active and not (tmp_path / "request.json").exists() and deck.rows == ()


def test_playlist_starts_at_selected_grouped_clip_and_keeps_older_repeats(tmp_path):
    tmp_path.chmod(0o700)
    fixtures = [{"id": f"{i:032x}", "camera": "Fixture", "at": (NOW - timedelta(hours=5 * i)).isoformat(),
                 "highlight": i not in {5, 7}} for i in range(9)]
    index(tmp_path, events=fixtures, schema=3)
    player = Player()
    deck = CameraHighlights(exchange=tmp_path, player=player)
    assert deck.update(0, NOW, ZONE, permitted=True)
    deck.move_page(1)
    assert deck.rows[deck.selected][2] == fixtures[6]["id"]
    deck.toggle_playlist(0, NOW)

    # A new recording must not get prepended to the current playlist.
    later = NOW + timedelta(seconds=3)
    newest = fixtures[0] | {"id": "e" * 32, "at": later.isoformat()}
    index(tmp_path, events=[newest, *fixtures], sampled=later, schema=3)
    assert deck.update(3, later, ZONE, permitted=True)
    request_path = tmp_path / "request.json"
    for position, fixture in enumerate(fixtures[6:], 1):
        request = json.loads(request_path.read_text())
        assert request["id"] == fixture["id"]
        assert deck.view(ZONE)["playlist"] == (position, 3)
        write(tmp_path / "playback.json", {"schema": 1, "status": "ready", "id": request["id"], "nonce": request["nonce"]})
        assert deck.video_frame(3 + position, later) is not None
        player.status = "finished"
        assert deck.video_frame(3.5 + position, later) is None
    assert deck.view(ZONE)["message"] == "PLAYLIST COMPLETE"
    assert not deck.active and not request_path.exists()


def test_schema_four_counts_are_optional_and_do_not_expose_unknown_people(tmp_path):
    tmp_path.chmod(0o700)
    rows = [{"id": f"{i:032x}", "camera": "Fixture", "at": (NOW - timedelta(seconds=i)).isoformat(),
             "highlight": True, "people": count} for i, count in enumerate((1, 2, 3, None))]
    index(tmp_path, events=rows, schema=4)
    deck = CameraHighlights(exchange=tmp_path)
    assert deck.update(0, NOW, ZONE, permitted=True)
    assert deck.view(ZONE)["people_counts"] == [1, 2, 3, None]
    state = {"view": "camera_highlights", "now": NOW.isoformat(), "camera_highlights": deck.view(ZONE)}
    with patch("flightwall.render._text") as draw:
        render_frame(state, {})
    details = [call.args[2].split(" / ")[-1] for call in draw.call_args_list]
    assert {"1 PERSON", "2 PEOPLE", "3+ PEOPLE"} <= set(details)
    assert "0 PEOPLE" not in details
    for tick, invalid in enumerate((True, 0, 4, "2", 2.0), 1):
        index(tmp_path, events=[rows[0] | {"people": invalid}], schema=4)
        assert not deck.update(tick * 2, NOW, ZONE, permitted=True)


def test_activity_requires_opt_in_and_exact_event_time_and_uses_only_local_labels(tmp_path):
    tmp_path.chmod(0o700)
    rows = [{"id": f"{i:032x}", "camera": "West Fixture", "at": (NOW - timedelta(minutes=i)).isoformat(),
             "highlight": True, "people": 2} for i in range(2)]
    index(tmp_path, events=rows, schema=4)
    labels = {row["id"]: {"at": rows[0]["at"], "activity": "carrying_box"} for row in rows}
    write(tmp_path / ACTIVITY_FILE, {"schema": 1, "events": labels})
    deck = CameraHighlights(data_dir=tmp_path, exchange=tmp_path)
    assert deck.update(0, NOW, ZONE, permitted=True)
    assert deck.view(ZONE)["activities"] == [None, None]
    assert deck.update(2, NOW, ZONE, permitted=True, activity_enabled=True)
    assert deck.view(ZONE)["activities"] == ["carrying_box", None]
    state = {"view": "camera_highlights", "now": NOW.isoformat(), "camera_highlights": deck.view(ZONE)}
    with patch("flightwall.render._text") as draw:
        render_frame(state, {})
    assert [call.args[2] for call in draw.call_args_list].count("AI CARRYING A BOX") == 1
    assert deck.update(2.1, NOW, ZONE, permitted=True, activity_enabled=False)
    assert deck.view(ZONE)["activities"] == [None, None]
    labels[rows[0]["id"]]["activity"] = "unknown freeform text"
    write(tmp_path / ACTIVITY_FILE, {"schema": 1, "events": labels})
    assert deck.update(4, NOW, ZONE, permitted=True, activity_enabled=True)
    assert deck.view(ZONE)["activities"] == [None, None]


def test_reel_keeps_new_group_sizes_and_changed_activity_and_bounds_length(tmp_path):
    tmp_path.chmod(0o700)
    rows = [{"id": f"{i:032x}", "camera": "West Fixture", "at": (NOW - timedelta(hours=i)).isoformat(),
             "highlight": i not in (1, 2), "people": 3 if i == 23 else 1} for i in range(25)]
    labels = {row["id"]: {"at": row["at"], "activity": "carrying_bag" if i == 2 else "walking"}
              for i, row in enumerate(rows)}
    write(tmp_path / ACTIVITY_FILE, {"schema": 1, "events": labels})
    index(tmp_path, events=rows, schema=4)
    deck = CameraHighlights(data_dir=tmp_path, exchange=tmp_path)
    assert deck.update(0, NOW, ZONE, permitted=True, activity_enabled=True)
    assert len(deck.rows) == 23
    deck.toggle_reel(NOW)
    assert deck.view(ZONE)["show_reel"] and not deck.view(ZONE)["has_groups"]
    chosen = [int(row[2], 16) for row in deck.rows]
    assert len(chosen) == 12 and chosen == sorted(set(chosen))
    assert chosen[:2] == [0, 2] and chosen[-1] == 23
    deck.toggle_reel(NOW)
    assert not deck.view(ZONE)["show_reel"] and len(deck.rows) == 23
    deck.toggle_all(NOW)
    assert len(deck.rows) == 25


def test_reel_playlist_respects_cursor_and_expiry_and_old_companion_reply(tmp_path):
    tmp_path.chmod(0o700)
    rows = [{"id": f"{i:032x}", "camera": "West Fixture", "at": (NOW - timedelta(seconds=s)).isoformat()}
            for i, s in enumerate([0, 70, 200, 24 * 3600 - 4, 24 * 3600])]
    index(tmp_path, events=rows)
    player = Player()
    deck = CameraHighlights(exchange=tmp_path, player=player)
    assert deck.update(0, NOW, ZONE, permitted=True)
    deck.toggle_reel(NOW)
    assert len(deck.rows) == 4
    deck.move(1)
    path = tmp_path / "request.json"
    deck.toggle_playback(0, NOW)
    assert "excerpt" not in json.loads(path.read_text())  # V always plays the original clip.
    deck.stop()
    deck.toggle_playlist(0, NOW)
    first = json.loads(path.read_text())
    assert first["excerpt"] and first["id"] == rows[1]["id"] and deck.view(ZONE)["playlist"] == (1, 3)
    reply = {"schema": 1, "status": "ready", "id": first["id"], "nonce": first["nonce"]}
    write(tmp_path / "playback.json", reply | {"excerpt_start_ms": 112001})
    assert deck.video_frame(0.5, NOW) is None and not player.active
    write(tmp_path / "playback.json", reply | {"excerpt_start_ms": 43000})
    assert deck.video_frame(1, NOW) is not None and player.excerpt_start_ms == 43000
    later = NOW + timedelta(seconds=4)
    newest = rows[0] | {"id": ID, "at": later.isoformat()}
    index(tmp_path, events=[newest, *rows], sampled=later)
    assert deck.update(4, later, ZONE, permitted=True)
    assert [row[2] for row in deck.rows] == [row["id"] for row in rows[:3]]
    player.status = "finished"
    assert deck.video_frame(5, later) is None
    second = json.loads(path.read_text())
    assert second["excerpt"] and second["id"] == rows[2]["id"]
    # A previous companion may reply with only the ordinary full clip.
    write(tmp_path / "playback.json", reply | {"id": second["id"], "nonce": second["nonce"]})
    assert deck.video_frame(6, later) is not None and player.excerpt_start_ms is None
    player.status = "finished"
    assert deck.video_frame(7, later) is None
    assert not deck.active and not path.exists()
    assert deck.view(ZONE)["message"] == "PLAYLIST COMPLETE / 1 SKIPPED"
    assert deck.rows[0][2] == ID
    deck.toggle_playlist(8, later)
    assert not deck.update(9, later, ZONE, permitted=False)
    assert not deck.active and not deck.show_reel and not path.exists()


def test_camera_keyboard_r_opens_reel_and_a_starts_excerpts_at_selection(monkeypatch, tmp_path):
    from flightwall import display
    from test_display_transitions import gui, key, status_for

    pygame = pytest.importorskip("pygame")
    tmp_path.chmod(0o700)
    rows = [{"id": f"{i:032x}", "camera": "Fixture", "at": (NOW - timedelta(hours=i)).isoformat()}
            for i in (0, 2, 5, 30)]
    write(tmp_path / ACTIVITY_FILE, {"schema": 1, "events": {
        rows[1]["id"]: {"at": rows[1]["at"], "activity": "near_vehicle"}}})
    index(tmp_path, events=rows)
    deck = CameraHighlights(data_dir=tmp_path, exchange=tmp_path, player=Player())
    monkeypatch.setattr(display, "CameraHighlights", lambda _: deck)
    requests = []
    receive = deck.video_frame

    def reply(tick, now):
        if deck.pending:
            request = json.loads((tmp_path / "request.json").read_text())
            requests.append(request)
            write(tmp_path / "playback.json", {"schema": 1, "status": "ready", "id": request["id"],
                                              "nonce": request["nonce"], "excerpt_start_ms": 17000})
        return receive(tick, now)

    monkeypatch.setattr(deck, "video_frame", reply)
    status = status_for(camera_group_count_enabled=True, camera_activity_enabled=True)
    shots = gui(monkeypatch, [[], [key(pygame, pygame.K_LEFT)], [key(pygame, pygame.K_r)],
                              [key(pygame, pygame.K_DOWN)], [key(pygame, pygame.K_a)], [key(pygame, pygame.K_r)]],
                status=status, wall_start=NOW)
    views = [state["camera_highlights"] for state in shots.states[1:]]
    assert [view["count"] for view in views] == [4, 3, 3, 3, 4]
    assert views[1]["show_reel"] and views[1]["activities"][1] == "near_vehicle"
    assert len(requests) == 1 and requests[0]["excerpt"] and requests[0]["id"] == rows[1]["id"]
    assert views[3]["playing"] and views[3]["playlist"] == (1, 2)
    assert not views[-1]["show_reel"] and not views[-1]["playing"] and not deck.active


def test_schema_four_can_index_four_hundred_clips_but_old_schemas_stay_bounded(tmp_path):
    tmp_path.chmod(0o700)
    rows = [{"id": f"{i:032x}", "camera": "Recent fictional camera with a long name", "at": NOW.isoformat(),
             "highlight": True, "people": None} for i in range(401)]
    deck = CameraHighlights(exchange=tmp_path)
    index(tmp_path, events=rows[:400], schema=4)
    assert deck.update(0, NOW, ZONE, permitted=True) and len(deck.rows) == 400
    index(tmp_path, events=rows, schema=4)
    assert not deck.update(2, NOW, ZONE, permitted=True)
    index(tmp_path, events=[{key: value for key, value in row.items() if key != "people"} for row in rows[:101]], schema=3)
    assert not deck.update(4, NOW, ZONE, permitted=True)


def test_only_fresh_selected_thumbnail_loads_and_private_mode_cancels(tmp_path):
    tmp_path.chmod(0o700)
    other = "b" * 32
    index(tmp_path, events=[
        {"id": ID, "camera": "West Fixture", "at": "2026-11-01T07:35:00+00:00"},
        {"id": other, "camera": "East Fixture", "at": "2026-11-01T06:35:00+00:00"},
    ])
    deck = CameraHighlights(exchange=tmp_path)
    assert deck.update(0, NOW, ZONE, permitted=True)
    request = tmp_path / THUMB_REQUEST
    assert deck.thumbnail_frame(0, NOW, visible=False) is None and not request.exists()
    assert deck.thumbnail_frame(0, NOW, visible=True) is None
    assert json.loads(request.read_text()) == {"schema": 1, "id": ID, "requested_at": NOW.isoformat()}

    preview = tmp_path / f"thumb-{ID}.jpg"
    fixture = Image.new("RGB", (320, 180), "red")
    fixture.save(preview)
    preview.chmod(0o600)
    old = NOW.timestamp() - 10
    os.utime(preview, (old, old))
    assert deck.thumbnail_frame(.5, NOW, visible=True) is None
    Image.new("RGB", (641, 180), "red").save(preview)
    fresh = NOW.timestamp() + 1
    os.utime(preview, (fresh, fresh))
    assert deck.thumbnail_frame(1, NOW, visible=True) is None
    fixture.save(preview)
    os.utime(preview, (fresh, fresh))
    assert deck.thumbnail_frame(1.5, NOW, visible=True).size == fixture.size
    assert not request.exists()

    deck.move(1)
    assert deck.thumbnail_frame(2, NOW, visible=True) is None
    assert json.loads(request.read_text())["id"] == other
    assert not deck.update(2, NOW, ZONE, permitted=False)
    assert not request.exists() and deck.thumbnail_frame(2, NOW, visible=False) is None


def test_thumbnail_presentation_changes_only_the_preview_box():
    data = {"rows": [(NOW - timedelta(days=1), "West Fixture")],
            "selected": 0, "first": 1, "count": 1, "thumbnail": True}
    state = {"view": "camera_highlights", "now": NOW.isoformat(), "camera_highlights": data}
    board = render_frame(state, {}, (512, 256))
    config = {"led_effect": False, "brightness": 1}
    plain = _present_frame(board, config, board.size)
    board.info["camera_highlight_thumbnail"] = THUMB_BOX, Image.new("RGB", (320, 180), (255, 30, 20))
    composite = _present_frame(board, config, board.size)
    left, top, width, height = THUMB_BOX
    assert ImageChops.difference(plain, composite).getbbox() == (left, top, left + width, top + height)


def test_video_only_changes_the_highlights_media_box_and_preserves_aspect():
    state = {"view": "camera_highlights", "now": NOW.isoformat(),
             "camera_highlights": {"playing": True}}
    frame = render_frame(state, {}, (512, 256))
    config = {"led_effect": False, "brightness": 1}
    plain = _present_frame(frame, config, (1280, 720))
    video = Image.new("RGB", (640, 360), (254, 30, 20))
    frame.info["camera_highlight_video"] = VIDEO_BOX, video
    presented = _present_frame(frame, config, (1280, 720))
    diff = ImageChops.difference(plain, presented).getbbox()
    assert diff is not None
    assert diff == (58, 166, 1222, 624)
    visible = presented.point(lambda value: 255 if value == 254 else 0).convert("RGB").getbbox()
    assert visible is not None
    x, y, right, bottom = visible
    assert abs((right - x) / (bottom - y) - 16 / 9) < .02
