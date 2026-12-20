"""Offline tests using a counted decoder. No private album or audio output."""
from datetime import date, timedelta
from dataclasses import replace
import json
from unittest.mock import Mock

from PIL import Image
import pytest

from flightwall import family_media as media
from flightwall import family_playback as playback
from flightwall.couple_photos import LocalPhotoDeck, VIEW
from flightwall.display import RotationCursor, _select_rotation_entry
from flightwall.highlight_player import FPS, _Job


DAY = date(2026, 12, 1)


@pytest.fixture
def library(tmp_path, monkeypatch):
    clips = [media.Video("a"*64, tmp_path / "clip.mp4", 64.25, 300, True, ())]
    prefs = {"seconds":30, "muted":True, "volume":30}
    started = []

    def start(item, offset, length, volume):
        started.append((item.key, offset, length, volume))
        return _Job()

    monkeypatch.setattr(playback, "_decoder_available", lambda: True)
    monkeypatch.setattr(media, "videos", lambda root, eligible: tuple(clips) if eligible else ())
    monkeypatch.setattr(media, "settings", lambda root: prefs.copy())
    monkeypatch.setattr(playback, "start_job", start)
    return clips, prefs, started


def test_first_turn_audio_is_once_per_upload_across_restarts(tmp_path, library):
    clips, prefs, started = library
    clips[0] = replace(clips[0], new_upload=True)
    prefs.update(muted=False, volume=100, first_only=True)
    deck = playback.FamilyVideos(tmp_path)
    assert deck.slot(0, True, DAY, True)
    assert deck.update(0, True, False)
    deck.job.frames = FPS
    assert deck.update(1, True, False)  # one second, before the usual checkpoint
    assert deck.update(2, True, True)
    assert deck.update(4, True, False)
    assert [call[-1] for call in started] == [100, 100]
    deck.job.status = "finished"
    assert not deck.update(34, True, False)
    for i in range(3):
        deck = playback.FamilyVideos(tmp_path)
        assert deck.slot(0, True, DAY + timedelta(days=i), True)
        assert deck.update(0, True, False)
        deck.job.status = "finished"
        assert not deck.update(30, True, False)
    assert [call[1:] for call in started[2:]] == [(30,30,0), (60,4.25,0), (0,30,0)]
    clips.insert(0, replace(clips[0], key="b"*64))
    assert deck.slot(31, True, DAY + timedelta(days=2), True)
    assert deck.update(31, True, False)
    assert started[-1][-1] == 100
    assert "volume=1.00" in playback.command(7, 0, 30, 100)


def test_first_play_skips_old_clips_and_waits_for_a_real_frame(tmp_path, library):
    clips, prefs, started = library
    prefs.update(muted=False, volume=100, first_only=True)
    deck = playback.FamilyVideos(tmp_path)
    assert deck.slot(0, True, DAY, True)
    assert deck.update(0, True, False) and started[-1][-1] == 0
    deck.close()
    clips[0] = replace(clips[0], new_upload=True)
    for tick, volume in enumerate([100, 100, 0]):
        assert deck.slot(tick+1, True, DAY, True)
        assert deck.update(tick+1, True, False) and started[-1][-1] == volume
        if tick:
            deck.job.frames = 1
        deck.close()


def test_movie_segments_resume_from_disk_even_across_midnight(tmp_path, library):
    clips, prefs, started = library
    for i, duration in enumerate([30, 30, 4.25, 30]):
        deck = playback.FamilyVideos(tmp_path)
        assert deck.slot(0, True, DAY + timedelta(days=int(i > 0)), True)["duration_seconds"] == duration
        assert deck.update(0, True, False)
        deck.job.status = "finished"
        assert not deck.update(duration, True, False)
    assert [call[1:] for call in started] == [(0,30,0), (30,30,0), (60,4.25,0), (0,30,0)]
    data = (tmp_path / playback.PROGRESS).read_text()
    assert json.loads(data)["plays"] == [[clips[0].key, 30, 1]]
    assert "clip.mp4" not in data


def test_full_library_resumes_after_reboot_and_rotates_oldest_first(tmp_path, library):
    clips, _, started = library
    clips[:] = [media.Video(f"{i:064x}", tmp_path / f"clip-{i}.mp4", 1200, i, False, ())
                for i in reversed(range(media.MAX_SLOTS))]
    plays = [[movie.key, 0, 1] for movie in reversed(clips)]
    # Every other film finished yesterday. Resume the last at minute 19.
    plays[-1][1] = 1140
    playback.private_json(tmp_path / playback.PROGRESS, {"day": DAY.isoformat(), "plays": plays})
    assert (tmp_path / playback.PROGRESS).stat().st_size > 16384
    for step in range(3):
        deck = playback.FamilyVideos(tmp_path)
        assert deck.slot(0, True, DAY + timedelta(days=1), True)["duration_seconds"] == 30
        assert deck.update(0, True, False)
        deck.job.status = "finished"
        assert not deck.update(30, True, False)
    assert started == [(clips[0].key, 1140, 30, 0), (clips[0].key, 1170, 30, 0),
                       (clips[-1].key, 0, 30, 0)]


def test_unchanged_album_avoids_rescanning_but_changes_are_seen(tmp_path, library, monkeypatch):
    clips, _, _ = library
    generation = [1]
    lookup = Mock(wraps=media.videos)
    monkeypatch.setattr(media, "library_stamp", lambda root, eligible: generation[0] if eligible else None)
    monkeypatch.setattr(media, "videos", lookup)
    deck = playback.FamilyVideos(tmp_path)
    for tick in range(10):
        assert deck.slot(tick, True, DAY, True)
    assert lookup.call_count == 1
    clips.insert(0, media.Video("b"*64, tmp_path / "new.mp4", 20, 400, False, ()))
    generation[0] += 1
    assert deck.slot(10, True, DAY, True)["duration_seconds"] == 20
    assert lookup.call_count == 2
    assert not deck.slot(10.1, True, DAY, False)
    assert deck.candidate is None and deck.items == ()


def test_privacy_removal_skip_and_pause_release_decoder_and_resume_actual_position(tmp_path, library):
    clips, prefs, started = library
    prefs.update(muted=False, volume=24, seconds=0)
    deck = playback.FamilyVideos(tmp_path)
    assert deck.slot(0, True, DAY, True)["duration_seconds"] == 64.25
    assert deck.update(0, True, False)
    job = deck.job
    job.frames = 7*FPS
    job.picture = Image.new("RGB", (160,90))
    assert deck.update(8, True, True) and job.stop.is_set() and deck.picture
    assert deck.update(30, True, False)
    assert started[-1][1:] == (7, 57.25, 24)
    deck.job.frames = 2*FPS
    deck.update(32, True, False)
    job = deck.job
    assert not deck.slot(32.1, True, DAY, False)
    assert job.stop.is_set() and deck.picture is None
    assert deck.slot(33, True, DAY, True)
    deck.update(33, True, False)
    assert started[-1][1] == 9
    job = deck.job
    assert not deck.slot(33.1, False, None, True)
    assert job.stop.is_set() and deck.active is None
    assert deck.slot(34, True, DAY, True)
    deck.update(34, True, False)
    job = deck.job
    clips.clear()
    assert not deck.slot(36, True, DAY, True)
    assert job.stop.is_set() and deck.active is None


def test_new_clip_priority_tail_and_three_complete_plays(tmp_path, library):
    clips, prefs, started = library
    deck = playback.FamilyVideos(tmp_path)
    prefs.update(seconds=0, muted=False)
    for i in range(6):
        if i == 1:
            clips.insert(0, media.Video("b"*64, tmp_path / "clip2.mp4", 14, 333, False, ()))
        assert deck.slot(i, True, DAY, True)
        assert deck.update(i, True, False)
        deck.job.status = "finished"
        assert not deck.update(i+.1, True, False)
    assert [k[0][0] for k in started] == list("ababab")
    assert [k[-1] for k in started] == [30,0]*3
    assert deck.slot(7, True, DAY, True) is None
    assert deck.slot(8, True, DAY+timedelta(days=1), True)


def test_turn_uses_decoder_time_and_does_not_charge_a_still_photo(tmp_path, library):
    deck = playback.FamilyVideos(tmp_path)
    home = {"key":"home", "view":"home", "duration_seconds":15}
    slots = [deck.slot(0, True, DAY, True), home]
    photos = Mock()
    cursor = RotationCursor(slots, 0)
    def tick(now):
        return _select_rotation_entry(slots, cursor, photos, now, True, movies=deck)[1]
    assert tick(0)["family_video"]
    deck.job.frames = 29*FPS
    assert tick(31)["family_video"]
    deck.job.status = "finished"
    assert tick(32) is home
    assert not any(call.args[0] for call in photos.select.call_args_list)


def test_invalid_journal_or_missing_audio_never_blocks_other_cards(tmp_path, library):
    clips, prefs, started = library
    prefs["muted"] = False
    deck = playback.FamilyVideos(tmp_path)
    assert deck.slot(0, True, DAY, True)
    deck.update(0, True, False)
    deck.job.status = "failed"
    assert deck.update(.5, True, False) and started[-1][-1] == 0
    deck.job.status = "failed"
    assert not deck.update(.6, True, False)
    assert not deck.slot(1, True, DAY, True)
    (tmp_path / playback.PROGRESS).write_bytes(b"bad")
    assert not playback.FamilyVideos(tmp_path).slot(2, True, DAY, True)


def test_sound_is_explicit_bounded_local_and_seeks_before_decoding():
    args = playback.command(7, 30, 17.5, 0)
    assert "-an" in args and "pulse" not in args
    assert args.index("-ss") < args.index("-i") and args[args.index("-fd")+1] == "7"
    with_sound = playback.command(7, 30, 17.5, 30)
    assert "volume=0.30" in with_sound and "pulse" in with_sound
    assert with_sound.count("17.5000") == 2
    for value in [-1, 101, True, "100"]:
        with pytest.raises(ValueError):
            playback.command(7, 30, 10, value)


def test_new_phone_photo_precedes_unseen_album_then_normal_rotation(tmp_path):
    (tmp_path / "config.json").write_text('{"couple_photos_enabled":true}')
    folder = tmp_path / "couple-photos"
    folder.mkdir()
    for i in range(1, 9):
        Image.new("RGB", (16,12), (i*20,0,0)).save(folder/f"{i:02d}.jpg")
    deck = LocalPhotoDeck(tmp_path)
    assert deck.refresh(0, True, DAY)
    deck.select(True)
    deck.select(False)
    Image.new("RGB", (16,12), "blue").save(folder/"101.jpg")
    deck.refresh(2, True, DAY)
    assert deck.select(True).getpixel((0,0))[2] > 220
    deck.select(False)
    assert deck.select(True).getpixel((0,0))[2] < 20
