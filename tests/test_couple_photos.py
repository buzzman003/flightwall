"""Validate local photo privacy and high-resolution display with fictional images."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageDraw
import pytest

from flightwall import display
from flightwall.config import ConfigStore, DEFAULTS
from flightwall.couple_photos import (ALWAYS_ON, LocalPhotoDeck, VIEW, eligible, MAX_DAILY,
                                      MAX_PHOTOS, MAX_UPLOAD, matching_upload, prepare_upload,
                                      save_jpeg, save_prepared)
from flightwall.render import compose_display_overlays


NOW = datetime(2026, 1, 1, 18, tzinfo=timezone.utc)


def household(chris="home", lisa="away"):
    config = DEFAULTS | {"demo": False, "presence_enabled": True}
    status = {"config": config, "snapshot": {"demo": False, "flights": []},
              "presence": {person: {"state": value, "stale": False, "last_seen": NOW.isoformat()}
                           for person, value in (("chris", chris), ("lisa", lisa))}}
    return status, config


@pytest.fixture
def album(tmp_path):
    (tmp_path / "config.json").write_text('{"couple_photos_enabled": true}', encoding="utf-8")
    directory = tmp_path / "couple-photos"
    directory.mkdir()
    for number, color in ((1, (180, 20, 30)), (2, (30, 180, 40))):
        Image.new("RGB", (1600, 900), color).save(directory / f"{number:02d}.jpg")
    return directory


@pytest.mark.parametrize("chris,lisa,result", [("home", "away", True), ("away", "home", True),
    ("home", "home", False), ("away", "away", False), ("unknown", "home", False), ("away", "unknown", False)])
def test_card_requires_one_fresh_home_and_one_fresh_away(chris, lisa, result):
    status, config = household(chris, lisa)
    assert eligible(display.fresh_household_status(status, config, NOW), config) is result
    assert not eligible(display.fresh_household_status(status, config, NOW, backend_available=False), config)
    assert not eligible(display.fresh_household_status(status, config | {"guest_mode": True}, NOW),
                        config | {"guest_mode": True})
    expiry = NOW + timedelta(minutes=config["presence_ttl_minutes"])
    assert not eligible(display.fresh_household_status(status, config, expiry), config)


def test_local_opt_in_and_rotation_ignore_non_jpegs_and_release_picture_when_hidden(album):
    Image.new("RGB", (30, 20), (0, 0, 200)).save(album / "03.jpg", format="PNG")
    Image.new("RGB", (30, 20), (0, 0, 200)).save(album / "private file.jpg")
    store = ConfigStore(album.parent)
    assert store.get()["couple_photos_enabled"] is True
    assert "couple_photos_enabled" not in store.public()
    with pytest.raises(ValueError, match="local CLI"):
        store.update({"couple_photos_enabled": False}, remote=True)
    deck = LocalPhotoDeck(album.parent)
    assert deck.refresh(0, True, NOW.date())
    first = deck.select(True)
    assert first.width == 1600 and first.getpixel((20, 20))[0] > 160
    assert not first.info and deck.select(True) is first
    assert not deck.refresh(.1, False, NOW.date())
    assert deck.fit((500, 500)) is None
    assert deck.refresh(.2, True, NOW.date())
    second = deck.select(True)
    assert second.getpixel((20, 20))[1] > 160
    deck.select(False)
    assert deck.select(True).getpixel((20, 20))[0] > 160
    (album.parent / "config.json").write_text(json.dumps({"couple_photos_enabled": False}), encoding="utf-8")
    assert not deck.refresh(1.3, True, NOW.date())
    assert deck.select(True) is None


def test_always_on_requires_a_separate_local_opt_in_and_the_enabled_album(album):
    deck = LocalPhotoDeck(album.parent)
    assert deck.refresh(0, True, NOW.date(), presence_eligible=True)
    assert deck.select(True) is not None
    assert not deck.refresh(.1, True, NOW.date(), presence_eligible=False)
    assert deck.fit((100, 100)) is None
    store = ConfigStore(album.parent)
    assert store.get()[ALWAYS_ON] is False
    assert ALWAYS_ON not in store.public()
    with pytest.raises(ValueError, match="local CLI"):
        store.update({ALWAYS_ON: True}, remote=True)
    store.update({ALWAYS_ON: True})
    assert deck.refresh(1.2, True, NOW.date(), presence_eligible=False)
    assert deck.select(True) is not None
    store.update({"couple_photos_enabled": False})
    assert not deck.refresh(2.3, True, NOW.date(), presence_eligible=False)
    assert deck.fit((100, 100)) is None


def test_whole_album_rotates_without_a_repeat_and_weekly_order_survives_relaunch(album):
    for number in range(1, 9):
        Image.new("RGB", (32, 18), (number * 25, 10, 20)).save(album / f"{number:02d}.jpg")
    sunday = NOW.date() + timedelta(days=6 - NOW.weekday())
    monday = sunday + timedelta(days=1)

    def cards(deck, tick, day):
        assert deck.refresh(tick, True, day)
        found = []
        for _ in range(8):
            deck.select(False)
            picture = deck.select(True)
            found.append(round(picture.getpixel((0, 0))[0] / 25))
        return found

    deck = LocalPhotoDeck(album.parent)
    previous_week = cards(deck, 0, sunday)
    new_week = cards(LocalPhotoDeck(album.parent), .1, monday)
    assert set(previous_week) == set(new_week) == set(range(1, 9))
    assert previous_week != new_week
    assert cards(deck, .1, monday)[0] != previous_week[-1]
    assert cards(LocalPhotoDeck(album.parent), 5, monday + timedelta(days=2)) == new_week


def test_all_128_slots_rotate_once_before_repeating_across_restarts(album):
    expected = set()
    for i in range(1, 129):
        path = album / f"{i:02}.jpg"
        Image.new("RGB", (12, 12), (i, 7 * i % 256, 19 * i % 256)).save(path, quality=98)
        with Image.open(path) as photo:
            expected.add(photo.getpixel((1, 1)))
    assert len(expected) == MAX_PHOTOS == 128
    actual = []
    for i in range(MAX_PHOTOS + 1):
        if i in {0, 65}:
            deck = LocalPhotoDeck(album.parent)
        assert deck.refresh(i, True, NOW.date())
        picture = deck.select(True)
        actual.append(picture.getpixel((1, 1)))
        assert deck.select(True) is picture
        deck.select(False)
    assert set(actual[:MAX_PHOTOS]) == expected
    assert actual[-1] == actual[0]


def test_daily_cap_survives_restart_duplicate_or_replaced_slot_and_resets_locally(album):
    (album / "100.jpg").write_bytes((album / "01.jpg").read_bytes())
    (album / "128.jpg").write_bytes(b"broken")
    for _ in range(MAX_DAILY):
        deck = LocalPhotoDeck(album.parent)
        assert deck.refresh(1, True, NOW.date())
        a = deck.select(True)
        # A continuous showing, even if held for many frames, counts only once.
        for tick in range(2, 17):
            assert deck.refresh(tick, True, NOW.date()) and deck.select(True) is a
        deck.select(False)
        b = deck.select(True)
        assert a.getpixel((1, 1)) != b.getpixel((1, 1))
        deck.select(False)
    deck = LocalPhotoDeck(album.parent)
    deck.refresh(17, True, NOW.date())
    assert deck.select(True) is None
    assert not deck.refresh(18, True, NOW.date())
    journal = (album.parent / "photo-rotation-cache.json").read_text()
    assert ".jpg" not in journal and [n for _, n in json.loads(journal)["shown"]] == [3, 3]
    Image.new("RGB", (12, 12), "blue").save(album / "100.jpg")
    assert deck.refresh(19, True, NOW.date())
    assert deck.select(True).getpixel((0, 0))[2] > 220
    deck.select(False)
    assert deck.refresh(20, True, NOW.date() + timedelta(days=1))
    assert deck.select(True).getpixel((0, 0))[2] < 100


def test_normal_and_featured_modes_share_limits_and_resume_regular_cards(album):
    deck = LocalPhotoDeck(album.parent)
    base = [dict(view=v, key=v, duration_seconds=5) for v in ("home", VIEW, "weather")]
    cursor = display.RotationCursor(base, 0)
    for i, mode in enumerate(("normal", "more", "only", "only", "only", "only", "only")):
        tick = 5 * i
        assert deck.refresh(tick, True, NOW.date())
        focus = {"mode": mode, "until": (NOW + timedelta(hours=1)).isoformat()}
        slots = display._featured_photos(base, focus, NOW)
        if i == 0:
            cursor.select(slots, 1, 0)
        current, selected = display._select_rotation_entry(slots, cursor, deck, tick, True, fallback=base)
        if i < 6:
            assert selected["view"] == VIEW
        else:
            assert selected["view"] == "home"
            assert [slot["view"] for slot in current] == ["home", "weather"]
    assert not deck.refresh(40, True, NOW.date())


def test_photo_accounting_failure_yields_to_other_cards_without_resetting_limits(album):
    deck = LocalPhotoDeck(album.parent)
    assert deck.refresh(0, True, NOW.date())
    with patch("flightwall.couple_photos.private_json", side_effect=OSError):
        assert deck.select(True) is None
        assert not deck.refresh(1, True, NOW.date())
    journal = album.parent / "photo-rotation-cache.json"
    journal.write_text('{"day":"2026-01-01","shown":[["invalid",99]]}')
    assert not LocalPhotoDeck(album.parent).refresh(2, True, NOW.date())


def _upload(i=1, kind="JPEG"):
    photo = Image.new("RGB", (58, 36), (i * 7, 255 - i * 5, 4))
    exif = Image.Exif()
    exif[274] = 6
    exif[270] = "PRIVATE TEST CAPTION"
    out = io.BytesIO()
    photo.save(out, kind, exif=exif)
    return out.getvalue() + b"EXTRA TEST DATA"


def test_phone_import_keeps_orientation_sheds_metadata_and_deduplicates_retries(album):
    assert save_jpeg(album.parent, _upload()) == 101
    assert save_jpeg(album.parent, _upload()) == 101
    assert not (album / "102.jpg").exists()
    target = album / "101.jpg"
    assert b"PRIVATE" not in target.read_bytes() and b"EXTRA" not in target.read_bytes()
    if os.name == "posix":
        assert target.stat().st_mode & 0o077 == 0
    with Image.open(target) as photo:
        assert photo.size == (36, 58) and not photo.getexif()
    for raw in (b"", b"not an image", _upload(kind="PNG"), bytes(MAX_UPLOAD + 1)):
        with pytest.raises(ValueError):
            save_jpeg(album.parent, raw)
    assert not (album / "102.jpg").exists()
    (album.parent / "config.json").write_text("{}")
    with pytest.raises(ValueError):
        save_jpeg(album.parent, _upload(2))


def test_weekly_phone_and_archived_copies_share_one_turn_and_survive_replacement(album):
    assert save_jpeg(album.parent, _upload()) == 101
    phone = album / "101.jpg"
    data = phone.read_bytes()
    weekly = album / "01.jpg"
    weekly.write_bytes(data)
    archive = album.parent / "family-photos"
    archive.mkdir()
    saved = archive / ("family-photo-" + hashlib.sha256(data).hexdigest() + ".jpg")
    saved.write_bytes(data)
    other = (album / "02.jpg").read_bytes()

    deck = LocalPhotoDeck(album.parent)
    assert deck.refresh(0, True, NOW.date())
    assert not deck._hashes  # Inventory scans don't read all the pictures.
    for i in range(2 * MAX_DAILY):
        if i == 4:
            # Change the inventory during a showing. Keep the same picture
            # until the next turn, then resume using the saved copy.
            held = deck.select(True)
            weekly.unlink()
            phone.unlink()
            assert deck.refresh(i, True, NOW.date())
            assert deck.select(True) is held
            deck = LocalPhotoDeck(album.parent)
        deck.select(False)
        assert deck.refresh(i, True, NOW.date())
        assert deck.select(True) is not None
        assert deck._file[1].read_bytes() == (data if i % 2 == 0 else other)
        if i == 2:
            assert len(deck._entries) == 4 and len(deck._order) == 2
    deck.select(False)
    assert not deck.refresh(10, True, NOW.date())
    assert saved.read_bytes() == data
    assert save_jpeg(album.parent, _upload()) == 0
    assert not phone.exists()


def _scene(quality, *, smaller=False, edit=False):
    image = Image.linear_gradient("L").resize((1600, 1200)).convert("RGB")
    draw = ImageDraw.Draw(image)
    for i in range(40):
        x, y = i * 83 % 1050, i * 53 % 790
        draw.ellipse((x, y, x + 120, y + 90), fill=(i * 53 % 256, 50 + i, 150 + i))
    if edit:
        draw.ellipse((408, 650, 417, 659), fill="red")
    if smaller:
        image = image.resize((1280, 960))
    output = io.BytesIO()
    image.save(output, "JPEG", quality=quality)
    return output.getvalue()


def test_recompressed_photo_matches_only_the_same_full_image(album):
    assert save_jpeg(album.parent, _scene(90)) == 101
    stored = (album / "101.jpg").read_bytes()
    for retry in (_scene(91), _scene(91, smaller=True)):
        assert prepare_upload(retry) != stored
        assert save_jpeg(album.parent, retry) == 101
        assert not (album / "102.jpg").exists()
    # A small localized edit is almost invisible in the thumbnail.
    assert save_jpeg(album.parent, _scene(91, edit=True)) == 102
    assert (album / "101.jpg").read_bytes() == stored


def test_recompressed_photo_retry_checks_archive_and_revalidates(album):
    archive = album.parent / "family-photos"
    archive.mkdir()
    stored = prepare_upload(_scene(90))
    path = archive / ("family-photo-" + hashlib.sha256(stored).hexdigest() + ".jpg")
    path.write_bytes(stored)
    retry = prepare_upload(_scene(91))
    assert save_prepared(album.parent, retry) == 0
    assert not (album / "101.jpg").exists()
    match = matching_upload(album.parent, retry)
    assert match == stored
    path.unlink()  # Disappears between preflight and commit.
    assert save_prepared(album.parent, retry, match=match) == 101
    assert (album / "101.jpg").read_bytes() == retry


def test_phone_upload_fills_28_independent_slots_then_archives_oldest_phone_copy(album):
    originals = {p.name: p.read_bytes() for p in album.glob("*.jpg")}
    for i in range(1, 29):
        assert save_jpeg(album.parent, _upload(i)) == 100 + i
    os.utime(album / "112.jpg", (12345678, 12345678))
    prior = (album / "112.jpg").read_bytes()
    assert save_jpeg(album.parent, _upload(29)) == 112
    assert all((album / name).read_bytes() == raw for name, raw in originals.items())
    assert not (album / "129.jpg").exists()
    directory = album.parent / "family-photos"
    assert [f.read_bytes() for f in directory.iterdir()] == [prior]
    assert save_jpeg(album.parent, _upload(12)) == 0  # retry an archived upload
    assert len(list(directory.iterdir())) == 1
    deck = LocalPhotoDeck(album.parent)
    assert deck.refresh(1, True, NOW.date())
    seen = set()
    for _ in range(31):
        assert deck.select(True) is not None
        seen.add(deck._file[1].read_bytes())
        deck.select(False)
    assert len(seen) == 31 and prior in seen


def test_full_disk_or_failed_archive_keeps_every_old_photo(album):
    for i in range(1, 29):
        save_jpeg(album.parent, _upload(i))
    before = {p.name: p.read_bytes() for p in album.glob("*.jpg")}
    for failure in (patch("flightwall.couple_photos.os.link", side_effect=OSError),
                    patch("flightwall.couple_photos.shutil.disk_usage", return_value=SimpleNamespace(free=1))):
        with failure, pytest.raises(OSError):
            save_jpeg(album.parent, _upload(30))
        assert before == {p.name: p.read_bytes() for p in album.glob("*.jpg")}


def test_archive_advances_in_bounded_daily_groups_and_rechecks_privacy(album, monkeypatch):
    import flightwall.couple_photos as photos
    monkeypatch.setattr(photos, "ARCHIVE_WINDOW", 3)
    for i in range(1, 36):
        save_jpeg(album.parent, _upload(i))
    deck = LocalPhotoDeck(album.parent)
    found = set()
    for i in range(3):
        assert deck.refresh(i, True, NOW.date() + timedelta(days=i))
        group = {path for number, path, _ in deck._order if number == 0}
        assert len(group) == 3
        found.update(group)
    assert len(found) == 7
    assert not deck.refresh(3, False, NOW.date())
    assert not deck._archive and not deck.select(True)


def test_phone_upload_refuses_special_slot_or_interrupted_write(album):
    with patch("flightwall.couple_photos.os.replace", side_effect=OSError):
        with pytest.raises(OSError):
            save_jpeg(album.parent, _upload())
    assert not (album / "101.jpg").exists() and not list(album.glob(".upload-*"))
    (album / "101.jpg").mkdir()
    with pytest.raises(OSError):
        save_jpeg(album.parent, _upload())


@pytest.mark.parametrize("fill", [False, True])
def test_photo_uses_clear_undistorted_pixels_with_the_timer_and_ticker(album, fill):
    deck = LocalPhotoDeck(album.parent)
    assert deck.refresh(0, True, NOW.date()) and deck.select(True) is not None
    state = {"view": VIEW, "timers": [{"id": "test", "label": "Fixture",
              "starts_at": NOW.isoformat(), "ends_at": (NOW + timedelta(hours=1)).isoformat()}],
             "shopping_list": {"items": [{"name": "Fixture milk"}]}}
    config = {"led_effect": True, "brightness": .5, "dot_gap": .6, "display_fill_enabled": fill}
    source = Image.new("RGB", (512, 256))
    screen_size = (1920, 1080)
    viewport = display.display_viewport(screen_size, mode="fill" if fill else "fit")
    frame = compose_display_overlays(source, state, NOW, 1, presentation=True)
    display.attach_couple_photo(frame, state, config, deck, screen_size)
    state["shopping_list"]["visible"] = False
    without_ticker = compose_display_overlays(source, state, NOW, 1, presentation=True)
    display.attach_couple_photo(without_ticker, state, config, deck, screen_size)
    assert without_ticker.info["couple_photo"] == frame.info["couple_photo"]
    picture, box = display._project_layer(frame, (0, 0, *viewport[2:]), frame.info["couple_photo"])
    assert picture.width > 512 and abs(picture.width / picture.height - 16 / 9) < .01
    x, y, w, h = box
    assert y > 50 and y + h < viewport[3] - 50
    assert abs(w / h - 16 / 9) < .01
    output = display._present_frame(frame, config, viewport[2:])
    point = (x + w // 8, y + h // 2)
    color = tuple(channel // 2 for channel in picture.getpixel((picture.width // 8, picture.height // 2)))
    assert output.getpixel(point) == output.getpixel((point[0] + 1, point[1])) == color
    timer_colors = set(output.crop((round(209 * 3.75), 0, round(303 * 3.75), 120)).getdata())
    assert len(timer_colors) > 1 and (0, 0, 0) in timer_colors  # The timer keeps its LED gaps.


def test_unreadable_photo_keeps_following_camera_slot_and_navigation():
    entries = [{"key": name, "view": name, "duration_seconds": 15}
               for name in ("home", VIEW, display.CAMERA_HIGHLIGHTS)]
    cursor = display.RotationCursor(entries, 0)
    cursor.select(entries, 1, 1)
    photos = SimpleNamespace(select=lambda active: None)
    deck, entry = display._select_rotation_entry(entries, cursor, photos, 2, False)
    assert [item["view"] for item in deck] == ["home", display.CAMERA_HIGHLIGHTS]
    assert entry["view"] == "home"
    cursor.advance(deck, 3)
    assert cursor.tick(deck, 3, False)["view"] == display.CAMERA_HIGHLIGHTS


@pytest.mark.parametrize("loss", ["guest", "stale", "outage"])
@pytest.mark.parametrize("always_on", [False, True])
def test_paused_photo_respects_every_privacy_transition(monkeypatch, album, loss, always_on):
    pygame = pytest.importorskip("pygame")
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    status, config = household(lisa="home" if always_on else "away")
    if always_on:
        ConfigStore(album.parent).update({ALWAYS_ON: True})
    ticks, now, frames, index = [0.0], [NOW], [], [-1]

    class Connection:
        data_dir = album.parent

        def status(self):
            if loss == "outage" and index[0] >= 2:
                raise OSError("synthetic outage")
            return deepcopy(status)

        def settings(self, _):
            raise OSError("synthetic save failure")

    class Screen:
        gl = None

        def __init__(self, *_):
            self.screen = pygame.Surface((1920, 1080))

        def draw(self, frame, _):
            frames.append("couple_photo" in frame.info)

    def events():
        index[0] += 1
        if index[0] == 1:
            ticks[0] = .5
            return [pygame.event.Event(pygame.KEYDOWN, key=key) for key in (pygame.K_RIGHT, pygame.K_SPACE)]
        if index[0] == 2:
            ticks[0] = 3 if loss == "outage" else .75
            if loss == "stale":
                now[0] += timedelta(minutes=config["presence_ttl_minutes"])
            if loss == "guest":
                return [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_g)]
        return []

    with patch.object(display, "DisplayScreen", Screen), patch.object(display, "datetime") as date, \
            patch.object(display.time, "monotonic", side_effect=lambda: ticks[0]), \
            patch.object(pygame.event, "get", side_effect=events), \
            patch.object(pygame.time, "Clock", return_value=SimpleNamespace(tick=lambda *_: None)):
        date.now.side_effect = lambda *_: now[0]
        display.run_gui(Connection(), windowed=True, max_frames=3, initial_status=status)
    assert frames == [False, True, always_on and loss == "stale"]
