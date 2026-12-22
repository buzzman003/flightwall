"""Actual GUI navigation/reveals use fictional cards and immediate privacy gates."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image
import pytest

from flightwall import display
from flightwall.config import DEFAULTS
from flightwall.render import compose_display_overlays


NOW = datetime(2026, 10, 31, 18, tzinfo=timezone.utc)
RED, GREEN, BLUE, PRIVATE = (177, 13, 23), (27, 101, 211), (38, 170, 69), (201, 7, 197)
SLOTS = [{"key": view, "view": view, "duration_seconds": 15} for view in ("home", "map", "schedule")]


def status_for(**config):
    return {"config": DEFAULTS | {"demo": False, "timezone": "America/Chicago", **config},
            "snapshot": {"flights": [], "demo": False, "last_sync": NOW.isoformat()},
            "presence": {}, "kids": {}, "personal_items": []}


def household_status(*, shared=False, expires=.15):
    status = status_for(presence_enabled=True, lisa_private_enabled=True, inspiration_enabled=True)
    status["presence"] = {person: {"state": state, "stale": False, "last_seen": NOW.isoformat()}
                          for person, state in (("chris", "away"), ("lisa", "home"))}
    status["kids"] = {"state": "away", "stale": False, "last_sync": NOW.isoformat(),
                      "until": (NOW + timedelta(hours=2)).isoformat()}
    status["inspiration"] = [{"id": "fictional-private", "owner": "lisa", "title": "Fictional private artwork",
                              "display_start": (NOW - timedelta(hours=1)).isoformat(),
                              "display_end": (NOW + timedelta(seconds=expires)).isoformat()}]
    if shared:
        status["personal_items"] = [{"id": "shared", "kind": "appointment", "title": "Fictional shared card",
                                     "start": NOW.isoformat(), "end": (NOW + timedelta(hours=1)).isoformat(),
                                     "display_start": (NOW - timedelta(hours=1)).isoformat(),
                                     "display_end": (NOW + timedelta(hours=1)).isoformat()}]
    return status


def gui(monkeypatch, events, *, times=None, status=None, slots=SLOTS, fail_fetch=False, wall_start=NOW,
        gl=False, data_dir=None, idle_read=None):
    pygame = pytest.importorskip("pygame")
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    data = deepcopy(status or status_for())
    ticks, wall, index = [0.0], [wall_start], [-1]
    states, frames, caches, rates, patches, settings, transitions = [], [], [], [], [], [], []

    class Connection:
        count = 0
        idle_status = staticmethod(idle_read) if idle_read else None
        def __init__(self):
            self.data_dir = data_dir
        def status(self):
            self.count += 1
            if fail_fetch and self.count > 1:
                raise OSError("fictional backend outage")
            return deepcopy(data)
        def settings(self, value):
            settings.append(value)
            data["config"].update(value)

    class Transition(display.CardTransition):
        def __init__(self):
            super().__init__(chooser=lambda effects: effects[0])
            transitions.append(self)

    class Screen:
        def __init__(self, *args):
            self.gl = gl
            self.screen = pygame.Surface((1280, 720))
        def draw(self, frame, config):
            frames.append(frame.copy())
            animation = transitions[0]
            caches.append((animation.active, animation._last is None, animation._previous is None))

    def get_events():
        index[0] += 1
        ticks[0] = times[index[0]] if times else index[0] * .1
        wall[0] = wall_start + timedelta(seconds=ticks[0])
        return events[index[0]]

    def render(state, config):
        states.append(deepcopy(state))
        color = {"home": RED, "map": GREEN, "schedule": BLUE, "personal": GREEN,
                 "inspiration": PRIVATE, "nearby": GREEN, "weather": GREEN}.get(state["view"], BLUE)
        return Image.new("RGB", (512, 256), color)

    with patch.object(display, "datetime") as date, patch.object(display, "DisplayScreen", Screen), \
            patch.object(display, "CardTransition", Transition), patch.object(display, "render_frame", side_effect=render), \
            patch.object(display.time, "monotonic", side_effect=lambda: ticks[0]), \
            patch.object(pygame.time, "Clock", return_value=SimpleNamespace(tick=lambda rate: rates.append(rate))), \
            patch.object(pygame.event, "get", side_effect=get_events), \
            patch.object(pygame.joystick, "get_count", return_value=0), \
            patch.object(display, "attach_nearby_map", side_effect=lambda *args: patches.append((index[0], args[1]["view"]))):
        date.now.side_effect = lambda *_: wall[0]
        if slots is None:
            display.run_gui(Connection(), windowed=True, max_frames=len(events))
        else:
            with patch.object(display, "build_rotation", return_value=slots):
                display.run_gui(Connection(), windowed=True, max_frames=len(events))
    return SimpleNamespace(states=states, frames=frames, caches=caches, rates=rates, patches=patches,
                           settings=settings, transition=transitions[0])


def key(pygame, value):
    return pygame.event.Event(pygame.KEYDOWN, key=value)


def test_keyboard_dpad_and_analog_navigation_wrap_and_settings_keep_their_controls(monkeypatch):
    pygame = pytest.importorskip("pygame")
    axis = lambda value: pygame.event.Event(pygame.JOYAXISMOTION, axis=0, value=value, instance_id=7)
    hat = lambda value: pygame.event.Event(pygame.JOYHATMOTION, value=value)
    result = gui(monkeypatch, [
        [key(pygame, pygame.K_LEFT)], [key(pygame, pygame.K_RIGHT)], [key(pygame, pygame.K_TAB)],
        [key(pygame, pygame.K_s)], [key(pygame, pygame.K_RIGHT)], [hat((-1, 0))], [axis(.9)],
        [key(pygame, pygame.K_s), axis(.95)], [axis(.2)], [axis(-.7)], [axis(-.95)],
        [axis(-.4)], [axis(-.3)], [axis(-.6)], [hat((1, 0))],
    ])
    assert [state["deck_index"] for state in result.states] == [2, 0, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 2, 0]
    assert result.settings == [{"brightness": .75}, {"brightness": .7}]


@pytest.mark.parametrize("nearby_status", ("stale", "unavailable"))
def test_gui_skips_waiting_nearby_card_but_can_browse_and_pause_it(monkeypatch, nearby_status):
    pygame = pytest.importorskip("pygame")
    status = status_for(nearby_enabled=True, weather_enabled=True)
    status["nearby_status"] = nearby_status
    result = gui(monkeypatch, [[], [], [key(pygame, pygame.K_LEFT)], [key(pygame, pygame.K_SPACE)], []],
                 times=[0, 15, 15.1, 15.2, 31], status=status, slots=None)

    assert [state["view"] for state in result.states] == ["home", "weather", "nearby", "nearby", "nearby"]
    assert [(state["deck_index"], state["deck_count"]) for state in result.states[:3]] == [(0, 2), (1, 2), (1, 3)]
    assert [s["deck_groups"] for s in result.states[:3]] == [
        ("home", "weather"), ("home", "weather"), ("home", "nearby", "weather")]
    assert result.states[-1]["rotation_paused"]
    assert result.states[-1]["nearby_status"] == nearby_status


def test_automatic_nearby_returns_in_order_when_feed_recovers():
    status = status_for(nearby_enabled=True, weather_enabled=True)
    config = status["config"]
    waiting = display.build_rotation(status | {"nearby_status": "stale"}, config, NOW)
    ready = display.build_rotation(status | {"nearby_status": "ready", "nearby": []}, config, NOW)
    cursor = display.RotationCursor(waiting, 0)

    assert cursor.tick(waiting, 15)["view"] == "weather"
    assert cursor.tick(ready, 29)["view"] == "weather"
    assert cursor.tick(ready, 30)["view"] == "home"
    assert cursor.tick(ready, 45)["view"] == "nearby"


def test_automatic_nearby_rechecks_position_expiry_between_backend_polls():
    status = status_for(nearby_enabled=True, weather_enabled=True)
    config = status["config"]
    status.update(nearby_status="ready", nearby=[{"observed_at": (NOW - timedelta(seconds=119)).isoformat()}])
    ready = display.build_rotation(status, config, NOW)
    expired = display.build_rotation(status, config, NOW + timedelta(seconds=2))
    cursor = display.RotationCursor(ready, 0)

    assert cursor.tick(expired, 15)["view"] == "weather"
    cursor.retreat(expired, 16)
    cursor.hold_until = 61
    assert cursor.tick(expired, 16)["view"] == "nearby"
    assert cursor.tick(expired, 60)["view"] == "nearby"
    assert cursor.tick(expired, 61)["view"] == "nearby"
    assert cursor.tick(expired, 75)["view"] == "nearby"
    assert cursor.tick(expired, 76)["view"] == "weather"


def test_automatic_deck_uses_home_when_nearby_is_the_only_manual_card():
    status = status_for(nearby_enabled=True, trip_cards_visible=False)
    status["snapshot"]["flights"] = [{"id": "fixture", "number": "DL123", "origin": "ATL", "destination": "VPS",
                                      "start": (NOW + timedelta(days=1)).isoformat(),
                                      "end": (NOW + timedelta(days=1, hours=1)).isoformat()}]
    # An invalid collection from the backend cannot qualify as a fresh empty ring.
    status.update(nearby_status="ready", nearby=42)
    entries = display.build_rotation(status, status["config"], NOW)
    cursor = display.RotationCursor(entries, 0)

    assert [entry["view"] for entry in entries] == ["nearby", "home"]
    assert cursor.tick(entries, 0)["view"] == "home"
    assert cursor.tick(entries, 15)["view"] == "home"
    cursor.advance(entries, 16)
    assert cursor.tick(entries, 16)["view"] == "nearby"


def test_stick_hysteresis_is_independent_for_each_controller():
    stick = display.AnalogNavigation()
    assert stick.direction(1, .6) == 1
    assert stick.direction(1, .9) == stick.direction(1, -.9) == 0
    assert stick.direction(2, -.6) == -1
    assert stick.direction(1, .31) == 0
    assert stick.direction(1, .3) == 0
    assert stick.direction(1, -.6) == -1
    stick.remove(1)
    assert stick.direction(1, .6) == 1
    assert stick.direction(3, float("nan")) == 0


@pytest.mark.parametrize(("gl", "active_rate"), ((False, 12), (True, 30)))
def test_gui_effect_runs_at_transition_rate_and_settles_at_exact_new_card(monkeypatch, gl, active_rate):
    pygame = pytest.importorskip("pygame")
    result = gui(monkeypatch, [[], [key(pygame, pygame.K_RIGHT)], [], []], times=[0, .1, .2, .4], gl=gl)
    assert result.frames[1].getpixel((256, 128)) == RED  # Exact start of the reveal.
    assert result.frames[1].getpixel((478, 240)) == (255, 255, 255)  # Already on the new slot.
    assert result.caches[1][0] and result.caches[2][0]
    assert active_rate in result.rates[1:]
    assert result.frames[3].getpixel((256, 128)) == GREEN
    assert not result.caches[3][0]


def test_same_key_content_change_and_guard_changes_drop_cached_pixels():
    animation = display.CardTransition(chooser=lambda effects: "wipe_left")
    old, current = Image.new("RGB", (512, 256), RED), Image.new("RGB", (512, 256), GREEN)
    animation.render(old, "a", b"guard", 0, view="home")
    animation.render(current, "b", b"guard", .1, view="personal")
    assert animation.active
    assert animation.render(current, "b", b"replacement", .15, view="personal").tobytes() == current.tobytes()
    assert not animation.active
    for view in ("message", "inspiration", "health", "layover", "weather", "nearby", "flight_watch"):
        animation.render(old, "a", b"guard", 0, view="home")
        animation.render(current, "b", b"guard", .1, view="personal")
        animation.render(current, "private", b"guard", .15, view=view)
        assert not animation.active and animation._last is None and animation._previous is None


def test_weather_icon_clock_and_logo_chase_are_local_to_visible_cards(monkeypatch):
    slots = [{"key": "airport_today", "view": "airport_today", "duration_seconds": 15}]
    config = status_for(trip_weather_enabled=True)
    frames = [[], [], [], []]
    report = gui(monkeypatch, frames, slots=slots, times=[0, .125, .55, .75], status=config)
    assert [state["weather_motion_tick"] for state in report.states] == [0, 1, 4, 6]
    assert [state.get("card_entry_logo_step") for state in report.states] == [0, 1, None, None]
    assert [state.get("deck_step") for state in report.states] == [0, 1, None, None]
    assert report.rates == [12, 12, 8]
    assert report.caches == [(False, True, True)] * len(frames)
    config["config"]["motion_effects"] = False
    still = gui(monkeypatch, frames, slots=slots, times=[0, .125, .55, .75], status=config)
    assert all("weather_motion_tick" not in state and "card_entry_logo_step" not in state for state in still.states)
    assert all("deck_step" not in state for state in still.states)
    assert still.rates == [4, 4, 4]


def test_header_chase_never_changes_labels_or_board_brightness():
    from PIL import ImageChops, ImageDraw
    from flightwall.render import _header

    plain, chasing = (Image.new("RGB", (512, 256)) for _ in range(2))
    _header(ImageDraw.Draw(plain), {}, NOW, "FLIGHT WALL")
    _header(ImageDraw.Draw(chasing), {"card_entry_logo_step": 3}, NOW, "FLIGHT WALL")
    assert ImageChops.difference(plain, chasing).getbbox() == (19, 14, 25, 20)


def test_signature_detects_same_key_content_presence_config_and_live_cutoff_but_not_timer_tick():
    status = household_status(shared=True, expires=30)
    entries = [{"key": "same", "view": "personal", "item": status["personal_items"][0]}]
    baseline = display.transition_signature(status, status["config"], entries, True, NOW)
    changed = deepcopy(entries); changed[0]["item"]["title"] = "Changed shared card"
    assert display.transition_signature(status, status["config"], changed, True, NOW) != baseline
    changed_status = deepcopy(status); changed_status["presence"]["lisa"]["state"] = "away"
    assert display.transition_signature(changed_status, status["config"], entries, True, NOW) != baseline
    assert display.transition_signature(status, status["config"] | {"guest_mode": True}, entries, True, NOW) != baseline
    assert display.transition_signature(status, status["config"], entries, False, NOW) != baseline
    ticking = status | {"timers": [{"remaining_seconds": 5}], "shopping_list": {"items": [{"name": "Milk"}]}}
    assert display.transition_signature(ticking, status["config"], entries, True, NOW) == baseline
    live = status | {"live": {"observed_at": (NOW - timedelta(seconds=300)).isoformat()}}
    assert display.transition_signature(live, status["config"], entries, True, NOW) != display.transition_signature(
        live, status["config"], entries, True, NOW + timedelta(microseconds=1))


def test_private_expiry_in_actual_gui_never_animates_the_old_private_card(monkeypatch):
    pygame = pytest.importorskip("pygame")
    result = gui(monkeypatch, [[key(pygame, pygame.K_2)], [], []], times=[0, .1, .2],
                 status=household_status(expires=.15), slots=None)
    assert result.states[0]["view"] == "inspiration"
    assert result.states[0]["deck_groups"] == ("home", "family")
    assert result.states[2]["deck_groups"] == ("home",)
    assert result.frames[0].getpixel((256, 128)) == PRIVATE
    assert result.caches[0] == (False, True, True)
    assert result.states[2]["view"] == "home"
    assert result.frames[2].getpixel((256, 128)) == RED
    assert PRIVATE not in set(result.frames[2].getdata())


@pytest.mark.parametrize("outage", (False, True))
def test_guest_or_backend_loss_mid_reveal_immediately_forgets_all_old_pixels(monkeypatch, outage):
    pygame = pytest.importorskip("pygame")
    status = household_status(shared=True, expires=30)
    events = [[], [key(pygame, pygame.K_RIGHT)], [] if outage else [key(pygame, pygame.K_g)]]
    result = gui(monkeypatch, events, times=[1.8, 1.9, 2.01], status=status, slots=None, fail_fetch=outage)
    assert result.caches[1][0]
    assert result.caches[2] == (False, True, True)
    assert result.frames[2].getpixel((256, 128)) == GREEN
    assert RED not in set(result.frames[2].crop((0, 0, 512, 230)).getdata())


def test_dinner_five_pm_cutoff_cancels_an_active_reveal_exactly(monkeypatch):
    pygame = pytest.importorskip("pygame")
    boundary = datetime(2026, 10, 31, 22, tzinfo=timezone.utc)  # 5 p.m. CDT.
    result = gui(monkeypatch, [[], [key(pygame, pygame.K_RIGHT)], []], times=[0, .1, .2],
                 wall_start=boundary - timedelta(seconds=.15))
    assert result.caches[1][0]
    assert not result.caches[2][0]
    assert result.frames[2].getpixel((256, 128)) == GREEN


def test_timer_and_ticker_are_live_layers_outside_the_card_reveal(monkeypatch):
    pygame = pytest.importorskip("pygame")
    status = status_for()
    status["timers"] = [{"id": "fictional-timer", "label": "TEA", "ends_at": (NOW + timedelta(seconds=1.15)).isoformat()}]
    status["shopping_list"] = {"items": [{"name": "Fictional milk and bread"}]}
    result = gui(monkeypatch, [[], [key(pygame, pygame.K_RIGHT)], []], times=[0, .1, .2], status=status)
    assert result.caches[1][0] and result.caches[2][0]
    config = {"led_effect": False, "brightness": 1}
    tile = (209, 0, 303, 32)
    composites = [display._present_frame(frame, config, frame.size) for frame in result.frames]
    for index, elapsed in enumerate((0, .1, .2)):
        expected = compose_display_overlays(Image.new("RGB", (512, 256)),
                    {"timers": status["timers"], "shopping_list": status["shopping_list"], "shopping_ticker_offset": elapsed * 12},
                    NOW + timedelta(seconds=elapsed))
        assert composites[index].crop(tile).tobytes() == expected.crop(tile).tobytes()
        ticker = (15, 244, 370, 255)
        assert composites[index].crop(ticker).tobytes() == expected.crop(ticker).tobytes()
    assert composites[0].crop(tile).tobytes() != composites[2].crop(tile).tobytes()


@pytest.mark.parametrize("cutoff", ["guest", "family"])
def test_v_plays_the_selected_camera_clip_and_cutoff_clears_it(monkeypatch, tmp_path, cutoff):
    import json
    import os
    from flightwall.camera_highlights import CameraHighlights

    pygame = pytest.importorskip("pygame")
    tmp_path.chmod(0o700)
    # The last frame crosses 14:30 local even with the camera paused.
    start = NOW.replace(hour=19, minute=29, second=59, microsecond=600000)
    status = status_for(kids_filter_enabled=True)
    if cutoff == "family":
        status["kids"] = {"state": "home", "parent": "Mom", "stale": False, "last_sync": start.isoformat(),
                          "until": (start + timedelta(hours=6)).isoformat()}
        status["custody_outlook"] = {"stale": False, "last_sync": start.isoformat(),
                                     "days": [{"date": start.date().isoformat(), "state": "home"}]}
    rows = [{"id": "a" * 32, "camera": "Fictional West", "at": start.isoformat()},
            {"id": "b" * 32, "camera": "Fictional East", "at": (start - timedelta(days=1, minutes=4)).isoformat()}]
    index = tmp_path / "index.json"
    index.write_text(json.dumps({"schema": 2, "sampled_at": start.isoformat(), "events": rows}))
    index.chmod(0o600)
    for event, color in zip(rows, ("red", "blue")):
        picture = tmp_path / f"thumb-{event['id']}.jpg"
        Image.new("RGB", (320, 180), color).save(picture)
        picture.chmod(0o600)
        os.utime(picture, (start.timestamp() + 1, start.timestamp() + 1))

    class Player:
        status = "idle"
        active = False
        def close(self):
            self.status = "idle"
            self.active = False
        def start(self, path):
            self.status = "playing"
            self.active = True
            return True
        def frame(self):
            return Image.new("RGB", (640, 360)) if self.active else None

    original_video_frame = CameraHighlights.video_frame
    requests = []
    def receive(self, tick, now):
        if self.pending and not requests:
            request = json.loads((tmp_path / "request.json").read_text())
            requests.append(request["id"])
            path = tmp_path / "playback.json"
            path.write_text(json.dumps({"schema": 1, "id": request["id"], "nonce": request["nonce"], "status": "ready"}))
            path.chmod(0o600)
        return original_video_frame(self, tick, now)

    monkeypatch.setattr(display, "CameraHighlights", lambda _: CameraHighlights(exchange=tmp_path, player=Player()))
    monkeypatch.setattr(CameraHighlights, "video_frame", receive)
    final = pygame.K_g if cutoff == "guest" else pygame.K_a
    shots = gui(monkeypatch, [[], [key(pygame, pygame.K_LEFT)], [key(pygame, pygame.K_DOWN)],
                              [key(pygame, pygame.K_v)], [key(pygame, final)]],
                status=status, wall_start=start)
    assert requests == ["b" * 32]
    previews = [shots.frames[n].info["camera_highlight_thumbnail"][1].getpixel((50, 50)) for n in (1, 2)]
    assert previews[0][0] > 240 and previews[1][2] > 240
    assert "camera_highlight_video" in shots.frames[3].info
    assert "camera_highlight_thumbnail" not in shots.frames[3].info
    assert "camera_highlight_video" not in shots.frames[4].info
    assert "camera_highlight_thumbnail" not in shots.frames[4].info
    assert shots.states[4]["view"] != "camera_highlights"
    assert not (tmp_path / "request.json").exists()


def test_camera_keyboard_page_keys_move_five_rows_at_a_time(monkeypatch, tmp_path):
    import json
    from flightwall.camera_highlights import CameraHighlights

    pygame = pytest.importorskip("pygame")
    tmp_path.chmod(0o700)
    rows = [{"id": f"{i:032x}", "camera": f"Fictional {i}", "at": (NOW - timedelta(minutes=i)).isoformat()}
            for i in range(12)]
    index = tmp_path / "index.json"
    index.write_text(json.dumps({"schema": 2, "sampled_at": NOW.isoformat(), "events": rows}))
    index.chmod(0o600)
    monkeypatch.setattr(display, "CameraHighlights", lambda _: CameraHighlights(exchange=tmp_path))
    shots = gui(monkeypatch, [[], [key(pygame, pygame.K_LEFT)], [key(pygame, pygame.K_PAGEDOWN)],
                              [key(pygame, pygame.K_PAGEDOWN)], [key(pygame, pygame.K_PAGEUP)]])
    assert [state["camera_highlights"]["first"] for state in shots.states[1:]] == [1, 6, 11, 6]
    assert [len(state["camera_highlights"]["rows"]) for state in shots.states[1:]] == [5, 5, 2, 5]


def test_b_toggles_grouped_and_all_camera_clips(monkeypatch, tmp_path):
    import json
    from flightwall.camera_highlights import CameraHighlights

    pygame = pytest.importorskip("pygame")
    tmp_path.chmod(0o700)
    rows = [{"id": f"{i:032x}", "camera": "Fictional camera", "highlight": highlight,
             "at": (NOW - timedelta(minutes=i)).isoformat()} for i, highlight in enumerate((True, False, True))]
    index = tmp_path / "index.json"
    index.write_text(json.dumps({"schema": 3, "sampled_at": NOW.isoformat(), "events": rows}))
    index.chmod(0o600)
    monkeypatch.setattr(display, "CameraHighlights", lambda _: CameraHighlights(exchange=tmp_path))
    shots = gui(monkeypatch, [[], [key(pygame, pygame.K_LEFT)], [key(pygame, pygame.K_b)],
                              [key(pygame, pygame.K_b)]])
    views = [state["camera_highlights"] for state in shots.states[1:]]
    assert [view["count"] for view in views] == [2, 3, 2]
    assert [view["show_all"] for view in views] == [False, True, False]
    assert all(view["has_groups"] for view in views)


def test_a_plays_all_recent_camera_clips_in_order(monkeypatch, tmp_path):
    import json
    from flightwall.camera_highlights import CameraHighlights

    pygame = pytest.importorskip("pygame")
    tmp_path.chmod(0o700)
    ids = [f"{i:032x}" for i in range(3)]
    rows = [{"id": event_id, "camera": "Fictional camera", "highlight": i != 1,
             "at": (NOW - timedelta(minutes=i)).isoformat()} for i, event_id in enumerate(ids)]
    index = tmp_path / "index.json"
    index.write_text(json.dumps({"schema": 3, "sampled_at": NOW.isoformat(), "events": list(reversed(rows))}))
    index.chmod(0o600)

    class Player:
        status, active = "idle", False

        def close(self):
            self.status, self.active = "idle", False

        def start(self, path):
            self.status, self.active = "playing", True
            return True

        def frame(self):
            return Image.new("RGB", (640, 360)) if self.active else None

    original = CameraHighlights.video_frame
    requests = []

    def receive(self, tick, now):
        if self.pending:
            request = json.loads((tmp_path / "request.json").read_text())
            requests.append(request["id"])
            path = tmp_path / "playback.json"
            path.write_text(json.dumps({"schema": 1, "id": request["id"], "nonce": request["nonce"], "status": "ready"}))
            path.chmod(0o600)
        elif self.player.active:
            self.player.status, self.player.active = "finished", False
        return original(self, tick, now)

    monkeypatch.setattr(display, "CameraHighlights", lambda _: CameraHighlights(exchange=tmp_path, player=Player()))
    monkeypatch.setattr(CameraHighlights, "video_frame", receive)
    shots = gui(monkeypatch, [[], [key(pygame, pygame.K_LEFT)], [key(pygame, pygame.K_a)], [], [], [], [], [], [], []],
                times=[0, .1, .2, 18, 18.1, 22, 22.1, 25, 25.1, 42])
    assert requests == ids and not (tmp_path / "request.json").exists()
    assert [shots.states[i]["camera_highlights"]["playlist"] for i in (2, 4, 6)] == [(1, 3), (2, 3), (3, 3)]
    assert all(shots.states[i]["camera_highlights"]["playing"] for i in (2, 4, 6))
    assert shots.states[-1]["view"] == "home"


def test_a_does_not_play_newest_if_the_shown_selection_expires_on_keypress(monkeypatch, tmp_path):
    import json
    from flightwall.camera_highlights import CameraHighlights

    pygame = pytest.importorskip("pygame")
    tmp_path.chmod(0o700)
    boundary = NOW - timedelta(hours=48) + timedelta(seconds=1)
    rows = [{"id": "a" * 32, "camera": "Latest", "at": NOW.isoformat()},
            {"id": "b" * 32, "camera": "Older", "at": boundary.isoformat()}]
    index = tmp_path / "index.json"
    index.write_text(json.dumps({"schema": 2, "sampled_at": NOW.isoformat(), "events": rows}))
    index.chmod(0o600)
    monkeypatch.setattr(display, "CameraHighlights", lambda _: CameraHighlights(exchange=tmp_path))
    shots = gui(monkeypatch, [[], [key(pygame, pygame.K_LEFT)], [key(pygame, pygame.K_DOWN)],
                              [key(pygame, pygame.K_a)]], times=[0, .1, .2, 1])
    assert shots.states[2]["camera_highlights"]["selected"] == 1
    final_view = shots.states[3]["camera_highlights"]
    assert final_view["playlist"] is None and final_view["message"] == "SELECTED CLIP UNAVAILABLE"
    assert not (tmp_path / "request.json").exists()


def test_private_echo_overlay_joins_local_timers_and_hides_immediately_in_guest_mode(monkeypatch, tmp_path):
    import json

    from flightwall.echo_timers import FILE, FOLDER

    pygame = pytest.importorskip("pygame")
    end = (NOW + timedelta(minutes=3)).isoformat()
    local = {"label": "LOCAL TIMER", "ends_at": end}
    echo = {"id": "echo-" + "a" * 32, "label": "PASTA", "ends_at": end}
    directory = tmp_path / FOLDER
    directory.mkdir(mode=0o700)
    snapshot = directory / FILE
    snapshot.write_text(json.dumps({"schema": 1, "sampled_at": NOW.isoformat(), "timers": [echo]}))
    snapshot.chmod(0o600)
    original = status_for() | {"timers": [local]}
    result = gui(monkeypatch, [[], [key(pygame, pygame.K_g)]], status=original, data_dir=tmp_path)
    assert [box for box, _ in result.frames[0].info["timer_tiles"]] == [(159, 0, 94, 32), (258, 0, 94, 32)]
    assert [box for box, _ in result.frames[1].info["timer_tiles"]] == [(209, 0, 94, 32)]
    assert result.states[0]["timers"] == result.states[1]["timers"] == original["timers"] == [local]


def test_detailed_map_is_attached_only_after_a_card_effect_ends(monkeypatch):
    pygame = pytest.importorskip("pygame")
    slots = [{"key": view, "view": view, "duration_seconds": 15} for view in ("home", "map")]
    result = gui(monkeypatch, [[], [key(pygame, pygame.K_RIGHT)], [], []], times=[0, .1, .2, .4], slots=slots)
    assert (1, "map") not in result.patches and (2, "map") not in result.patches
    assert (3, "map") in result.patches


@pytest.mark.parametrize("mode", ["keyboard", "phone", "away", "guest"])
def test_afternoon_camera_visit(monkeypatch, tmp_path, mode):
    import json
    from flightwall.camera_highlights import CameraHighlights
    from flightwall import camera_rotation
    pygame = pytest.importorskip("pygame")
    monkeypatch.setattr(pygame.display, "get_active", lambda: True)
    monkeypatch.setattr(pygame.key, "get_focused", lambda: True)
    now = NOW.replace(hour=21)
    status = status_for(kids_filter_enabled=True, guest_mode=mode == "guest")
    status["kids"] = {"state": "home", "parent": "Mom", "stale": False, "last_sync": now.isoformat(),
                      "until": (now + timedelta(hours=6)).isoformat()}
    status["custody_outlook"] = {"stale": False, "last_sync": now.isoformat(),
                                 "days": [{"date": now.date().isoformat(), "state": "home"}]}
    tmp_path.chmod(0o700)
    index = tmp_path / "index.json"
    index.write_text(json.dumps({"schema": 2, "sampled_at": now.isoformat(), "events": []}))
    index.chmod(0o600)
    monkeypatch.setattr(display, "CameraHighlights", lambda _: CameraHighlights(exchange=tmp_path))
    if mode == "away":
        camera_rotation.set_resume(tmp_path, now.date(), str(now.date() + timedelta(days=1)))
    if mode == "phone":
        status["watch_camera"] = True
    first = [] if mode == "phone" else [key(pygame, pygame.K_LEFT if mode == "away" else pygame.K_c)]
    shots = gui(monkeypatch, [[], first, [key(pygame, pygame.K_RIGHT)], [key(pygame, pygame.K_LEFT)]],
                status=status, data_dir=tmp_path, wall_start=now)
    views = [s["view"] for s in shots.states]
    assert (views[1] == "camera_highlights") == (mode != "guest")
    assert (views[-1] == "camera_highlights") == (mode == "away")


def test_camera_timed_visit_returns_to_family_rotation(monkeypatch, tmp_path):
    from flightwall.camera_highlights import CameraHighlights
    from flightwall.config import private_json
    pygame = pytest.importorskip("pygame")
    monkeypatch.setattr(pygame.display, "get_active", lambda: True)
    monkeypatch.setattr(pygame.key, "get_focused", lambda: True)
    monkeypatch.setattr(display, "family_focus_active", lambda *_: True)
    tmp_path.chmod(0o700)
    private_json(tmp_path / "index.json", {"schema": 2, "sampled_at": NOW.isoformat(), "events": []})
    monkeypatch.setattr(display, "CameraHighlights", lambda _: CameraHighlights(exchange=tmp_path))
    shots = gui(monkeypatch, [[], [key(pygame, pygame.K_c)], [], [], [], [], []],
                times=[0, 1, 45, 46, 61, 76, 91], data_dir=tmp_path)
    assert [s["view"] for s in shots.states] == [
        "home", "camera_highlights", "camera_highlights", "home", "map", "schedule", "home"]
