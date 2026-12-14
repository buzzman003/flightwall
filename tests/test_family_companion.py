"""Family pairing, voice privacy, constrained actions and display fallback."""
from datetime import datetime, timedelta, timezone
import io
import json
from unittest.mock import Mock, patch

import pytest

from flightwall.backend import Runtime
from flightwall.companion_voice import PhoneAI, MAX_CALLS, MAX_PCM, transcribe
from flightwall.config import private_json
from flightwall.display import _featured_photos, _select_rotation_entry, COUPLE_PHOTOS, RotationCursor
from flightwall.onboarding import OnboardingRouter
from flightwall.remote import RemoteServer
from test_onboarding import Handler, ADMIN, ORIGIN


@pytest.fixture
def phone(tmp_path):
    runtime = Runtime(tmp_path, tmp_path / "bin")
    runtime.config.update({"demo": False, "public_url": ORIGIN, "guest_mode": False, "timezone": "UTC",
                           "timers_enabled": True, "dinner_options_enabled": True, "dinner_options_monthly_limit_usd": 5})
    (tmp_path / "control-token.txt").write_text(ADMIN)
    status = {"snapshot": {"demo": False}, "messages": {"lisa": ["private"]}, "layovers": ["private"],
              "health": ["private"], "personal_items": ["private"], "presence": ["private"],
              "home_briefing": {"name": "private"}, "dinner_options": {}}
    calls = {"get_display_status": lambda: status, "companion_meals": runtime.personal.list_items,
             "companion_photo_focus": runtime.set_photo_focus, "companion_key": lambda: "synthetic",
             "companion_recipe": runtime.recipe_mail.selection_status,
             "select_dinner_option": runtime.select_dinner_option, "create_personal_item": runtime.create_personal_item,
             "start_timer": runtime.start_timer, "add_shopping_item": lambda p: runtime._shopping_edit("add", p),
             "update_settings": Mock(side_effect=AssertionError), "setup_save": runtime.config.update}
    router = OnboardingRouter(tmp_path, runtime.config.get, calls)

    def post(action, payload=None, **headers):
        h = Handler(payload or {}, {"Cookie": post.cookie, "X-Flight-Wall": "family", **headers})
        assert router.handle(h, "POST", "/companion/" + action)
        return h
    post.cookie = ""
    post.router, post.runtime, post.board = router, runtime, status
    return post


def join(phone, person="lisa", **selection):
    invite = phone.router.companion.admin({"person": person, "action": "invite", **selection})
    assert invite["url"] == ORIGIN + "/companion"
    h = phone("pair", {"code": invite["code"]})
    assert h.status == 200
    cookie = h.reply_headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=Strict" in cookie
    assert "Path=/companion;" in cookie
    phone.cookie = cookie.split(";")[0]
    assert invite["code"] not in phone.router.companion.path.read_text()
    assert phone.cookie.split("=")[1] not in phone.router.companion.path.read_text()
    return invite


def test_companion_real_loopback_handler_and_privilege_separation(phone, tmp_path):
    from http.client import HTTPConnection
    server = RemoteServer(tmp_path, phone.runtime.config.get, phone.router.callbacks, port=0).start()

    def send(path, body=None, cookie="", csrf=None):
        conn = HTTPConnection(*server.address, timeout=4)
        try:
            headers = {"Host": "board.example.test", "Origin": ORIGIN, "Content-Type": "application/json",
                       "X-Flight-Wall": "family", "Cookie": cookie}
            if csrf:
                headers["X-Setup-CSRF"] = csrf
            conn.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), headers)
            response = conn.getresponse()
            raw = response.read()
            return response.status, response.getheader("Set-Cookie", "").split(";")[0], raw
        finally:
            conn.close()
    try:
        assert b"Connect your device" in send("/companion")[2]
        status, admin, _ = send("/setup/login", {"token": ADMIN})
        assert status == 200
        csrf = json.loads(send("/setup/status", cookie=admin)[2])["csrf"]
        code = json.loads(send("/setup/companion", {"action":"invite","person":"chris"}, admin, csrf)[2])["code"]
        status, cookie, _ = send("/companion/pair", {"code": code})
        assert status == 200
        assert json.loads(send("/companion/state", {}, cookie)[2])["person"] == "chris"
        assert send("/api/v1/settings", {"guest_mode": True}, cookie)[0] == 401
        assert send("/api/v1/voice-context", cookie=cookie)[0] == 401
        assert send("/api/v1/display-status", cookie=cookie)[0] in (401, 404)
        assert send("/setup/status", cookie=cookie)[0] == 401
        assert send("/companion/apply", change("more", minutes=0), cookie)[0] == 200
    finally:
        server.stop()


def test_camera_activity_is_a_distinct_local_choice(phone):
    settings = {"camera_activity_enabled": True, "camera_group_count_enabled": True}
    with pytest.raises(ValueError):
        phone.router._save_settings({"settings": settings})
    phone.router._save_settings({"settings": settings, "consenting_person": "chris", "owner_consent": True})
    assert phone.runtime.config.get()["camera_activity_enabled"]
    with pytest.raises(ValueError):
        phone.runtime.config.update({"camera_activity_enabled": True}, remote=True)
    phone.router._save_settings({"settings": {"camera_group_count_enabled":False}})
    assert not phone.runtime.config.get()["camera_activity_enabled"]


def change(action, **kw):
    return {"action": action, "confirm": True, "id": "b" * 32, **kw}


def test_admin_only_code_origin_csrf_and_no_credential_reuse(phone):
    def setup(path, body=None, headers=None, method="POST"):
        h = Handler(body, headers)
        assert phone.router.handle(h, method, "/setup/" + path)
        return h
    payload = {"action": "invite", "person": "chris"}
    assert setup("companion", payload).status == 401
    login = setup("login", {"token": ADMIN})
    headers = {"Cookie": login.reply_headers["Set-Cookie"].split(";")[0]}
    assert setup("companion", payload, headers).status == 403
    headers["X-Setup-CSRF"] = setup("status", None, headers, "GET").value()["csrf"]
    code = setup("companion", payload, headers).value()["code"]
    assert phone("state", **headers).status == 401
    assert phone("pair", {"code": code}, Origin="https://invalid.test").status == 403
    assert phone("state", Authorization="Bearer " + ADMIN).status == 403
    assert phone("state", **{"X-Flight-Wall": None}).status == 403
    assert phone("state", Host="localhost:8765").status == 403
    assert phone("state?key=bad").status == 403
    assert phone("pair", {"code": code}).status == 200
    assert phone("pair", {"code": code}).status == 401
    join(phone)
    assert setup("status", None, {"Cookie": phone.cookie}, "GET").status == 401
    assert phone("state").value()["person"] == "lisa"
    assert "private" not in phone("state").wfile.getvalue().decode()
    assert phone("state", Authorization="Bearer " + ADMIN).status == 403
    phone.runtime.config.update({"guest_mode": True})
    assert phone("state").status == 403
    assert phone("apply", change("only", minutes=120)).status == 403
    phone.runtime.config.update({"guest_mode": False})
    phone.router.companion.admin({"action": "revoke", "person": "lisa"})
    assert phone("state").status == 401


def test_expiration_rotation_restart_disconnect_and_public_shell(phone):
    for path in ("", "/family.css", "/family.js", "/recorder.js"):
        h = Handler()
        assert phone.router.handle(h, "GET", "/companion" + path)
        assert h.status == 200 and "no-store" in h.reply_headers["Cache-Control"]
        assert ADMIN.encode() not in h.wfile.getvalue()
    comp = phone.router.companion
    with patch("flightwall.companion.time.monotonic", return_value=5):
        invite = comp.admin({"person": "lisa", "action": "invite"})
    with patch("flightwall.companion.time.monotonic", return_value=608):
        assert phone("pair", {"code": invite["code"]}).status == 401
    join(phone)
    old = phone.cookie
    join(phone)
    assert phone("state", Cookie=old).status == 401
    phone.router.companion = type(comp)(phone.router)
    assert phone("state").status == 200
    assert phone("logout").status == 200
    assert phone("state").status == 401


def test_four_browser_slots_preserve_legacy_phone_and_disconnect_independently(phone):
    join(phone, "chris")
    chris_phone = phone.cookie
    join(phone, "lisa", device="phone")
    lisa_phone = phone.cookie
    join(phone, "chris", device="tablet")
    chris_tablet = phone.cookie
    join(phone, "lisa", device="tablet")
    lisa_tablet = phone.cookie
    for owner, cookie in [("chris", chris_phone), ("lisa", lisa_phone),
                          ("chris", chris_tablet), ("lisa", lisa_tablet)]:
        assert phone("state", Cookie=cookie).value()["person"] == owner

    join(phone, "lisa", device="tablet")
    assert phone("state", Cookie=lisa_tablet).status == 401
    assert phone("state", Cookie=lisa_phone).status == 200
    assert phone("logout").status == 200
    assert phone("state", Cookie=lisa_phone).status == 200
    phone.router.companion.admin({"person": "chris", "device": "tablet", "action": "revoke"})
    assert phone("state", Cookie=chris_tablet).status == 401
    assert phone("state", Cookie=chris_phone).status == 200
    with pytest.raises(ValueError):
        phone.router.companion.admin({"person": "chris", "device": "other", "action": "invite"})


@pytest.mark.parametrize("attack", [change("settings"), change("shutdown"), change("calendar"),
    change("email"), change("only", minutes=241), change("dinner", title="A", source="alexa"),
    change("timer", minutes=True, title="Soup"), change("more", minutes=-1),
    change("normal", minutes=0, confirm=False), change("shopping", title="item", url="https://example.net")])
def test_no_arbitrary_fields_or_admin_actions(phone, attack):
    join(phone)
    assert phone("apply", attack).status == 400
    phone.router.callbacks["update_settings"].assert_not_called()
    assert phone.runtime._photo_focus is None


def test_family_actions_repeat_and_dates(phone):
    join(phone)
    tomorrow = phone("state").value()["tomorrow"]
    item = change("appointment", title="Sample music", date=tomorrow, time="17:30", duration_minutes=45)
    assert phone("apply", item).status == 200
    assert phone("apply", item).status == 200
    assert len(phone.runtime.personal.list_items()) == 1
    assert phone("apply", change("dinner", id="c"*32, date=tomorrow, title="Soup", sides="Bread")).status == 200
    assert phone("state").value()["meals"][tomorrow]["title"] == "Soup"
    assert phone("apply", change("timer", minutes=5, title="Pasta")).status == 200
    assert phone("apply", change("shopping", title="Oats")).status == 200
    assert phone("apply", change("only", minutes=120)).status == 200
    assert phone.runtime._photo_focus["mode"] == "only"
    assert phone("apply", change("normal", minutes=0)).status == 200
    assert phone.runtime._photo_focus is None


def test_numbered_selection_queues_once_and_only_exposes_status(phone, tmp_path):
    join(phone)
    now = datetime.now(timezone.utc).replace(hour=12, minute=0)
    day = now.date().isoformat()
    rows = [{"number": n, "title": f"Dish {n}", "sides": "Salad", "minutes": 55 if n == 4 else 30,
             "servings": 8, "ingredients": ["8 private ingredients"], "steps": ["Private step"],
             "image_data": None} for n in range(1, 5)]
    private_json(tmp_path / "dinner-options.json", {"schema": 1, "date": day, "generation": "a"*24,
                 "attempted_at": now.isoformat(), "generated_at": now.isoformat(), "status": "ready", "options": rows})
    private_json(tmp_path / "recipe-mail.json", {"sender": "example-sender@gmail.com",
                 "recipient": "example-recipient@example.net", "app_password": "syntheticonlyabc"})
    with patch("flightwall.companion.datetime", wraps=datetime) as clock, \
            patch("flightwall.personal._now", return_value=now), \
            patch("flightwall.dinner_options._now", side_effect=lambda value=None: value or now):
        clock.now.return_value = now
        phone.board["dinner_options"] = phone.runtime.dinner_options.status(now)
        assert len(phone("state").value()["options"]) == 4
        select = change("option", option=3, date=day, generation="a"*24)
        assert phone("apply", select | {"generation": "b"*24}).status == 400
        for _ in range(2):
            assert phone("apply", select).value()["recipe"] == "queued"
        assert len(json.loads((tmp_path / "recipe-outbox.json").read_text())) == 1
        result = phone("state")
        assert result.value()["recipe"] == "queued"
        for secret in ["Private step", "syntheticonlyabc", "example-recipient", "ingredients"]:
            assert secret not in result.wfile.getvalue().decode()


def test_draft_never_executes_expires_after_limit_and_does_not_log_audio(phone, tmp_path):
    join(phone)
    draft = {"action": "only", "title": "", "sides": "", "minutes": 120, "day": "", "clock": "", "number": 0}
    response = {"status": "completed", "output": [{"type": "message", "content": [
        {"type": "output_text", "text": json.dumps(draft)}]}]}
    with patch("flightwall.companion_voice.request_json", return_value=response) as request:
        assert phone("interpret", {"text": "Use only photos"}).value()["draft"] == draft
        assert phone.runtime._photo_focus is None
        for word in ["private", "tools", "location", "guest", "Gmail"]:
            assert word not in str(request.call_args.args[2])
        draft["action"] = "admin"
        response["output"][0]["content"][0]["text"] = json.dumps(draft)
        assert "error" in phone("interpret", {"text": "Edit the program"}).value()
    h = Handler({}, {"Cookie": phone.cookie, "X-Flight-Wall": "family", "Content-Type": "application/octet-stream"})
    h.headers.replace_header("Content-Length", "16000")
    h.rfile = io.BytesIO(bytes(16000))
    with patch("flightwall.companion_voice.transcribe", return_value={"text": "Synthetic transcript"}) as run:
        assert phone.router.handle(h, "POST", "/companion/audio")
        assert h.value() == {"text": "Synthetic transcript"}
        h.headers.replace_header("Content-Length", str(MAX_PCM + 10))
        assert phone.router.handle(h, "POST", "/companion/audio") and h.status == 400
        assert run.call_count == 1
        cap = PhoneAI(tmp_path, lambda: "mock")
        now = datetime.now(timezone.utc)
        private_json(cap.path, {"calls": MAX_CALLS, "day": str(now.date())})
        assert "error" in cap.run("audio", bytes(16000), now)
        assert run.call_count == 1
    assert "Synthetic transcript" not in cap.path.read_text()


def test_audio_is_a_bounded_mono_wav_sent_to_fixed_destination():
    with patch("flightwall.companion_voice.urllib.request.build_opener") as make:
        response = make.return_value.open.return_value.__enter__.return_value
        response.geturl.return_value = "https://api.openai.com/v1/audio/transcriptions"
        response.read.return_value = b'{"text":"Test"}'
        assert transcribe("mock", bytes(16000)) == {"text":"Test"}
        req = make.return_value.open.call_args.args[0]
        assert req.full_url == response.geturl.return_value
        assert b"RIFF" in req.data and b"gpt-transcribe" in req.data
        with pytest.raises(ValueError):
            transcribe("mock", bytes(MAX_PCM+2))


def test_album_only_cycles_and_expires_and_missing_photos_never_hide_other_cards():
    now = datetime.now(timezone.utc)
    focus = {"mode":"only", "until":(now+timedelta(hours=2)).isoformat()}
    deck = [dict(view=n, key=n, duration_seconds=15) for n in ("home", COUPLE_PHOTOS, "camera")]
    photos = Mock()
    cursor = RotationCursor(deck, 0)
    only = _featured_photos(deck, focus, now)
    assert len(only) == 2 and all(e["view"] == COUPLE_PHOTOS for e in only)
    for tick in (0, 10, 15, 20, 30):
        _select_rotation_entry(only, cursor, photos, tick, True, fallback=deck)
    assert sum(call.args == (False,) for call in photos.select.call_args_list) == 3
    assert _featured_photos(deck, focus, now+timedelta(hours=2)) is deck
    assert _featured_photos(deck[:1], focus, now) == deck[:1]
    photos.select.return_value = None
    recovered, selected = _select_rotation_entry(only, cursor, photos, 31, True, fallback=deck)
    assert selected["view"] == "home" and [e["view"] for e in recovered] == ["home","camera"]
