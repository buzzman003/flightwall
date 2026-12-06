"""Private date, playback and presentation checks with fictional footage."""
from datetime import datetime, timedelta, timezone
import json
from zoneinfo import ZoneInfo

from PIL import Image, ImageChops

from flightwall.camera_highlights import CameraHighlights, VIDEO_BOX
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

    def start(self, path):
        self.path = path
        self.active = True
        self.status = "playing"
        return True

    def frame(self):
        return Image.new("RGB", (640, 360), (90, 120, 150)) if self.active else None


def write(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    path.chmod(0o600)


def index(folder, *, at="2026-11-01T06:35:00+00:00", events=None):
    rows = [{"id": ID, "camera": "West Driveway Fixture", "at": at}] if events is None else events
    write(folder / "index.json", {"schema": 1, "day": "2026-11-01", "sampled_at": NOW.isoformat(), "events": rows})


def test_two_local_clocks_across_dst_and_day_rollover(tmp_path):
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
    index(tmp_path, at="2026-11-01T02:00:00+00:00")
    assert not deck.update(3, NOW, ZONE, permitted=True)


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
    assert deck.video_frame(1) is None and not player.active
    write(tmp_path / "playback.json", reply)
    assert deck.video_frame(2).size == (640, 360)
    assert player.path.name == "clip-" + request["nonce"] + ".mp4"
    assert not deck.update(2.1, NOW, ZONE, permitted=False)
    assert (tmp_path / "request.json").exists() is False
    assert deck.video_frame(2.2) is None and deck.rows == ()


def test_expired_request_never_plays_late(tmp_path):
    tmp_path.chmod(0o700)
    index(tmp_path)
    player = Player()
    deck = CameraHighlights(exchange=tmp_path, player=player)
    assert deck.update(0, NOW, ZONE, permitted=True)
    deck.toggle_playback(0, NOW)
    request = json.loads((tmp_path / "request.json").read_text())
    assert deck.video_frame(70) is None
    write(tmp_path / "playback.json", {"schema": 1, "id": ID, "nonce": request["nonce"], "status": "ready"})
    assert deck.video_frame(71) is None and not player.active


def test_video_only_changes_the_highlights_media_box_and_preserves_aspect():
    state = {"view": "camera_highlights", "now": NOW.isoformat(),
             "camera_highlights": {"date": "SUN 11/01", "playing": True}}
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
