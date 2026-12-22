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
             "companion_selected_dinner": runtime.personal.selected_dinner,
             "companion_photo_focus": runtime.set_photo_focus, "companion_key": lambda: "synthetic",
             "companion_recipe": runtime.recipe_mail.selection_status,
             "companion_checklist": runtime.recipe_shopping.checklist,
             "companion_dinner_options": runtime.dinner_options.companion_dinner_options,
             "companion_select_option": lambda p: runtime.select_dinner_option(p, companion=True),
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


@pytest.mark.parametrize("action", ["watch_buzz", "watch_camera"])
def test_watch_buzz_is_a_single_paired_awake_only_request(phone, action):
    from flightwall.display import BackendConnection
    join(phone, "lisa", device="tablet")
    router = phone.router
    server = RemoteServer(router.data_dir, phone.runtime.config.get, router.callbacks, port=0).start()
    server._onboarding = router
    tv = BackendConnection(router.data_dir, {"control_port":server.address[1]})
    try:
        tv.board_sleeping = True
        tv.status()
        assert phone("apply", change(action)).status != 200
        tv.board_sleeping = False
        assert action not in tv.status()
        assert phone("apply", change(action, card="settings")).status != 200
        assert phone("apply", change(action)).value() == {"queued":True}
        tv.board_sleeping = None
        assert action not in tv.status()
        tv.board_sleeping = False
        assert tv.status().get(action) is True
        assert action not in tv.status()
        assert phone("apply", change(action)).status == 200
        router.companion.admin(dict(action="revoke", person="lisa", device="tablet"))
        assert action not in tv.status()
    finally:
        server.stop()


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


def test_device_year_is_absolute_and_migrates_each_unexpired_cookie_once(phone):
    import time
    from flightwall.companion import TTL
    assert TTL == 365 * 86400
    now = int(time.time())
    join(phone, "chris", device="phone")
    first = phone.cookie
    join(phone, "chris", device="tablet")
    path = phone.router.companion.path
    old = json.loads(path.read_text())
    for record in old.values():
        record.pop("term")
        record["expires"] = now + 80 * 86400
    private_json(path, old)
    with patch("flightwall.companion.time.time", return_value=now):
        result = phone("state")
        assert result.value()["session"] == {"device":"tablet","expires":now+355*86400,"remaining":355*86400}
        assert f"Max-Age={355*86400}" in result.reply_headers["Set-Cookie"]
        assert result.reply_headers["Set-Cookie"].startswith(phone.cookie + ";")
        assert json.loads(path.read_text())["chris"] == old["chris"]
    with patch("flightwall.companion.time.time", return_value=now+295*86400):
        assert phone("state").value()["session"]["remaining"] == 60*86400
        assert phone("state", Cookie=first).status == 401
    with patch("flightwall.companion.time.time", return_value=now+355*86400):
        assert phone("state").status == 401


def test_early_renewal_only_accepts_same_owner_and_slot(phone):
    join(phone, "chris", device="tablet")
    old = phone.cookie
    for person, device in [("lisa", "tablet"), ("chris", "phone")]:
        code = phone.router.companion.admin(dict(action="invite",person=person,device=device))["code"]
        assert phone("renew", {"code":code}).status == 400
        assert phone("state").status == 200
    code = phone.router.companion.admin(dict(action="invite",person="chris",device="tablet"))["code"]
    answer = phone("renew", {"code":code})
    assert answer.status == 200 and "Max-Age=31536000" in answer.reply_headers["Set-Cookie"]
    assert phone("state", Cookie=old).status == 401
    phone.cookie = answer.reply_headers["Set-Cookie"].split(";")[0]
    assert phone("state").value()["session"]["device"] == "tablet"
    assert phone("renew", {"code":code}).status == 400


def test_menu_preview_then_confirm_tomorrow_and_guard_stale_recipe(phone, tmp_path):
    join(phone)
    state = phone("state", {"menu": "tomorrow"}).value()
    assert state["menuDate"] == state["tomorrow"]
    assert len(state["options"]) == 4 and state["menuSource"] == "local"
    body = dict(option=3, date=state["tomorrow"], generation=state["generation"])
    assert phone("recipe", body, Cookie="").status == 401
    assert phone("recipe", body | {"generation": "a"*24}).status == 400
    assert phone("recipe", body | {"option": True}).status == 400
    assert phone("recipe", body | {"extra": 1}).status == 400
    recipe = phone("recipe", body).value()
    assert recipe["servings"] == 8 and recipe["ingredients"] and recipe["steps"]
    assert not phone.runtime.personal.list_items() and not (tmp_path / "recipe-outbox.json").exists()
    assert phone("apply", change("option", **body)).value()["saved"]
    assert phone("state").value()["meals"][state["tomorrow"]]["title"] == state["options"][2]["title"]
    phone.runtime.config.update({"guest_mode": True})
    assert phone("recipe", body).status == 403


@pytest.fixture
def groceries(phone, tmp_path):
    join(phone)
    phone.runtime.config.update({"alexa_enabled": True})
    exchange = tmp_path / "echo-timer-import"
    exchange.mkdir(mode=0o700, exist_ok=True)
    for marker in ("shopping-enabled", "recipe-add-enabled"):
        (exchange / marker).touch(mode=0o600)
    sample = {"schema": 1, "sampled_at": datetime.now(timezone.utc).isoformat()}
    private_json(exchange / "recipe-ready.json", sample)
    private_json(exchange / "echo-shopping.json", sample | {"complete": True, "items": ["unrelated item"]})
    state = phone("state", {"menu": "tomorrow"}).value()
    return exchange, dict(option=3, date=state["tomorrow"], generation=state["generation"])


def test_recipe_shopping_add_and_finish(phone, groceries, tmp_path):
    exchange, menu = groceries
    checklist = phone.runtime.recipe_shopping
    checklist.schedule = Mock(return_value="scheduled")
    recipe = phone("recipe", menu).value()
    assert recipe["shopping"]["ready"] and not checklist.path.exists()
    assert "unrelated item" not in str(recipe)
    add = change("ingredient", **menu, index=0)
    assert phone("apply", add).value()["shopping"]["items"][0] == "pending"
    # A second paired family member cannot double-add the same ingredient.
    join(phone, "chris", device="tablet")
    assert phone("apply", add | {"id": "c"*32}).value()["shopping"]["items"][0] == "pending"
    request, = exchange.glob("recipe-add-*.json")
    job = json.loads(request.read_text(encoding="utf-8"))
    assert job["item"] == recipe["ingredients"][0]
    assert job["item"] not in checklist.path.read_text(encoding="utf-8")
    assert phone("apply", change("gathered", **menu)).value()["shopping"]["gathered"]
    assert phone("apply", add | {"index": 1}).value()["shopping"]["items"][1] is None
    checklist.poll()
    checklist.schedule.assert_not_called()
    private_json(exchange / f"recipe-result-{job['id']}.json", {"schema": 1, "id": job["id"], "status": "added"})
    checklist.poll()
    checklist.poll()
    checklist.schedule.assert_called_once_with(job["item"])
    assert not list(exchange.glob("recipe-add-*.json"))
    state = phone("recipe", menu).value()["shopping"]
    assert state["gathered"] and state["items"][0] == "added"
    assert not phone("apply", change("reopen", **menu)).value()["shopping"]["gathered"]
    assert phone("apply", add).value()["shopping"]["items"][0] == "added"
    assert not list(exchange.glob("recipe-add-*.json"))
    assert not (tmp_path / "recipe-outbox.json").exists() and not phone.runtime.personal.list_items()


def test_companion_week_and_favorites(phone, groceries, tmp_path):
    exchange, menu = groceries
    board = phone.runtime
    state = phone("state", {"menu": "tomorrow", "images": True}).value()
    assert len(state["dates"]) == 7
    assert state["library"] == {"week": {}, "favorites": [], "desserts": {}, "sweets": {}}
    assert state["favoritePick"] is None
    assert all(m["cover"].startswith("/companion/cookbook/") for m in state["options"])
    dish = state["options"][2]
    last = state["dates"][-1]
    target = phone("state", {"menu": last}).value()
    assert target["menuDate"] == last and len(target["options"]) == 4
    response = phone("apply", change("favorite", **menu, value=True)).value()
    favorite = response["library"]["favorites"][0]
    assert response["favoritePick"]["key"] == favorite["key"]
    assert favorite["key"] == dish["key"] and favorite["cover"] == dish["cover"]
    plan = change("plan", **menu, target=last, expected=None)
    assert phone("apply", plan).value()["library"]["week"][last]["key"] == dish["key"]
    assert phone("apply", plan | {"option": 2}).status == 400
    assert not board.personal.list_items() and not board.recipe_mail.outbox.exists()
    join(phone, "chris", device="tablet")
    state = phone("state", {"menu": last}).value()
    assert state["library"]["week"][last]["title"] == dish["title"]
    assert state["favoritePick"]["key"] == dish["key"]
    assert state["favoritePick"]["cover"] == dish["cover"]
    assert len(state["options"]) == 4
    saved = {"saved": dish["key"], "date": last}
    recipe = phone("recipe", saved).value()
    original = phone("recipe", menu).value()
    assert original["steps"] == recipe["steps"] and original["ingredients"] == recipe["ingredients"]
    assert "steps" not in favorite
    assert phone("apply", change("ingredients", **saved, index=[0, 3])).value()["shopping"]["items"][0] == "pending"
    assert phone("apply", change("ingredients", **saved, index=[0, 3])).status == 200
    assert {json.loads(job.read_text(encoding="utf-8"))["item"] for job in exchange.glob("recipe-add-*.json")} == {
        recipe["ingredients"][i] for i in (0, 3)}
    private_json(board.recipe_mail.credentials, {"sender": "sender@gmail.com", "recipient": "recipient@example.test",
                                                "app_password": "syntheticonlyabc"})
    select = change("option", **saved)
    for _ in range(2):
        assert phone("apply", select).value()["recipe"] == "queued"
    assert len(json.loads(board.recipe_mail.outbox.read_text(encoding="utf-8"))) == 1
    assert phone("state").value()["meals"][last]["title"] == dish["title"]
    assert (tmp_path / "dinner-pictures" / (last + ".json")).is_file()
    assert phone("apply", change("unplan", **saved)).value()["library"]["week"] == {}
    assert phone("apply", change("favorite", **saved, value=False)).value()["library"]["favorites"] == []
    assert phone("recipe", saved).status == 400
    assert phone("state").value()["meals"][last]["title"] == dish["title"]


def test_library_accepts_only_saved_or_menu_recipes_for_the_board_week(phone, groceries):
    exchange, menu = groceries
    day = (datetime.fromisoformat(menu["date"]).date() + timedelta(days=6)).isoformat()
    assert phone("state", {"menu": day}).status == 400
    assert phone("state", {"menu": "next month"}).status == 400
    for invalid in [change("plan", **menu, expected=None, target=day),
                    change("favorite", **menu, value=1), change("favorite", **menu, value=True, steps=[]),
                    change("ingredients", **menu, index=[1,1]), change("ingredients", **menu, index=[-1,0]),
                    change("ingredients", **menu, index=[0,1], item="test"),
                    change("option", saved="e"*24, date=menu["date"])]:
        assert phone("apply", invalid).status == 400
    assert not list(exchange.glob("recipe-add-*.json"))
    assert not phone.runtime.personal.list_items()
    favorite = change("favorite", **menu, value=True)
    assert phone("apply", favorite, Cookie="").status == 401
    assert phone("apply", favorite).status == 200
    phone.runtime.config.update({"dinner_options_enabled": False})
    assert not phone("state").value()["library"]
    assert phone("apply", favorite).status == 400
    phone.runtime.config.update({"guest_mode": True})
    assert phone("recipe", menu).status == 403


def test_fifth_pick_rotates_across_devices_and_skips_current_meals(phone, groceries):
    _, menu = groceries
    for number in (1, 2):
        assert phone("apply", change("favorite", **(menu | {"option": number}), value=True)).status == 200
    join(phone, "chris", device="tablet")
    state = phone("state", {"menu": "tomorrow"}).value()
    favorites = {r["key"] for r in state["library"]["favorites"]}
    assert len(favorites) == 2
    picks = []
    for day in state["dates"][2:4]:
        other = phone("state", {"menu": day, "images": True}).value()
        assert len(other["options"]) == 4
        assert other["favoritePick"]["key"] not in {r["key"] for r in other["options"]}
        picks.append(other["favoritePick"]["key"])
    assert set(picks) == favorites
    assert phone("state", {"menu": "tomorrow"}).value()["favoritePick"] == state["favoritePick"]
    other = phone("state", {"menu": state["dates"][-1]}).value()
    added = phone("apply", change("favorite", option=1, date=other["menuDate"],
                                  generation=other["generation"], value=True)).value()
    assert added["favoritePick"]["key"] in favorites
    pick = phone("state", {"menu": "tomorrow"}).value()["favoritePick"]
    assert pick["key"] == other["options"][0]["key"]
    assert not phone.runtime.personal.list_items() and not phone.runtime.recipe_mail.outbox.exists()


def test_chosen_dessert_and_dinner_are_independent_with_separate_recipes(phone, groceries):
    _, menu = groceries
    board = phone.runtime
    day = menu["date"]
    private_json(board.recipe_mail.credentials, {"sender": "sender@gmail.com", "recipient": "recipient@example.test",
                                                "app_password": "syntheticonlyabc"})
    dessert = menu | {"option": 4}
    reference = phone("recipe", dessert).value()
    assert reference["dessert"] is True and reference["cover"].startswith("/companion/cookbook/d")
    for recipe in (menu, dessert):
        assert phone("apply", change("plan", **recipe, target=day, expected=None)).status == 200
    assert not board.recipe_mail.outbox.exists()
    assert phone("apply", change("option", **dessert)).value()["recipe"] == "queued"
    assert not board.personal.list_items()
    assert phone("apply", change("option", **menu)).value()["recipe"] == "queued"
    selected = phone("state", {"menu": "tomorrow"}).value()
    assert selected["meals"][day]["title"] == selected["library"]["week"][day]["title"]
    assert selected["desserts"][day]["key"] == selected["library"]["sweets"][day]["key"] == reference["key"]
    assert selected["desserts"][day]["title"] == board.dinner_options.selected_desserts(datetime.now(timezone.utc))[day]["title"]
    join(phone, "chris", device="tablet")
    saved = {"date": day, "saved": reference["key"]}
    assert phone("apply", change("unplan", **saved)).value()["library"]["sweets"] == {}
    assert phone("recipe", saved).value()["steps"] == reference["steps"]
    assert phone("apply", change("option", **saved)).value()["recipe"] == "queued"
    assert len(board.personal.list_items()) == 1
    outbox = json.loads(board.recipe_mail.outbox.read_text())
    assert len(outbox) == 2 and sum("Dessert for " + day in row["body"] for row in outbox.values()) == 1
    assert phone("apply", change("option", **(menu | {"option": 1}))).status == 200
    assert phone("state").value()["desserts"] == selected["desserts"]


def test_all_packaged_meals_have_distinct_rgb_photos(phone):
    from flightwall.family_cookbook import PHOTOS, family_recipes
    from PIL import Image
    titles = {entry["title"] for offset in range(27)
              for entry in family_recipes(datetime.now(timezone.utc).date() + timedelta(days=offset))}
    assert set(PHOTOS) == titles and len(titles) == 104
    photos = set()
    for path in PHOTOS.values():
        h = Handler()
        assert phone.router.handle(h, "GET", "/companion/" + path)
        assert h.status == 200 and h.reply_headers["Content-Type"] == "image/png"
        with Image.open(io.BytesIO(h.wfile.getvalue())) as photo:
            assert photo.size == (256,256) and photo.mode == "RGB"
            photos.add(photo.tobytes())
    assert len(photos) == len(titles)


def test_gathered_without_adds_is_shared_but_isolated_by_recipe(phone, groceries):
    exchange, menu = groceries
    assert phone("apply", change("gathered", **menu)).value()["shopping"]["gathered"]
    assert phone("recipe", menu).value()["shopping"]["gathered"]
    assert not phone("recipe", menu | {"option": 4}).value()["shopping"]["gathered"]
    assert not list(exchange.glob("recipe-add-*.json"))
    assert not phone.runtime.shopping_mail.outbox.exists()


def test_ingredient_requires_exact_menu_index_and_private_connection(phone, groceries):
    exchange, menu = groceries
    add = change("ingredient", **menu, index=0)
    assert phone("apply", add, Cookie="").status == 401
    for invalid in ({"item": "other"}, {"recipient": "test"}, {"index": True}, {"index": -1},
                    {"index": 100}, {"confirm": False}, {"generation": "1"*24}):
        assert phone("apply", add | invalid).status == 400
    (exchange / "recipe-add-enabled").unlink()
    assert not phone("apply", add).value()["shopping"]["ready"]
    phone.runtime.config.update({"guest_mode": True})
    assert phone("apply", add).status == 403
    assert not list(exchange.glob("recipe-add-*.json"))


@pytest.mark.parametrize("status", ["unavailable", "existing", "unconfirmed", "timeout"])
def test_no_mail_on_duplicate_or_failure(phone, groceries, status):
    exchange, menu = groceries
    add = change("ingredient", **menu, index=0)
    phone("apply", add)
    job = json.loads(next(exchange.glob("recipe-add-*.json")).read_text(encoding="utf-8"))
    token = job["id"]
    checklist = phone.runtime.recipe_shopping
    checklist.schedule = Mock()
    if status == "timeout":
        (exchange / f"recipe-claim-{token}").touch(mode=0o600)
        saved = checklist._load()
        next(iter(saved.values()))["items"]["0"]["at"] = (datetime.now(timezone.utc)-timedelta(minutes=4)).isoformat()
        private_json(checklist.path, saved)
        status = "unconfirmed"
    else:
        private_json(exchange / f"recipe-result-{token}.json", {"schema": 1, "id": token, "status": status})
    checklist.poll()
    checklist.schedule.assert_not_called()
    assert phone("recipe", menu).value()["shopping"]["items"][0] == status
    phone("apply", add | {"id": "a"*32})
    assert bool(list(exchange.glob("recipe-add-*.json"))) == (status == "unavailable")


def test_evening_switch_and_read_only_today(phone):
    join(phone)
    now = datetime.now(timezone.utc).replace(hour=19, minute=0, second=0)
    with patch("flightwall.companion.datetime", wraps=datetime) as clock, \
            patch("flightwall.dinner_options._now", side_effect=lambda value=None: value or now):
        clock.now.return_value = now
        default = phone("state").value()
        assert default["todayClosed"] and default["menuDate"] == default["tomorrow"]
        today = phone("state", {"menu": "today"}).value()
        body = dict(option=1, date=today["today"], generation=today["generation"])
        assert phone("recipe", body).status == 200
        assert phone("apply", change("option", **body)).status == 400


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
        assert phone("recipe", {"option": 3, "date": day, "generation": "a"*24}).value()["steps"] == ["Private step"]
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


def test_camera_rotation_paired_bounded_and_reversible(phone):
    from flightwall import camera_rotation
    from datetime import date
    assert phone("apply", change("camera_rotation", resume=None)).status == 401
    join(phone)
    state = phone("state").value()
    day = date.fromisoformat(state["today"])
    assert state["cameraRotation"]["resume"] is None
    for invalid in (True, 1, str(day), str(day + timedelta(days=32)), "bogus"):
        assert phone("apply", change("camera_rotation", resume=invalid)).status == 400
    until = str(day + timedelta(days=6))
    assert phone("apply", change("camera_rotation", resume=until)).value()["resume"] == until
    assert phone("state").value()["cameraRotation"]["resume"] == until
    root = phone.router.data_dir
    assert camera_rotation.current(root, day - timedelta(days=1)) is None
    assert camera_rotation.current(root, day + timedelta(days=5)) == until
    assert camera_rotation.current(root, day + timedelta(days=6)) is None
    phone.runtime.config.update({"guest_mode": True})
    assert phone("apply", change("camera_rotation", resume=None)).status == 403
    assert phone("apply", change("watch_camera")).status == 403
    phone.runtime.config.update({"guest_mode": False})
    assert phone("apply", change("camera_rotation", resume=None)).value()["resume"] is None
    assert camera_rotation.current(root, day) is None
    (root / camera_rotation.FILE).write_text("{")
    assert camera_rotation.current(root, day) is None


def test_paired_family_hours_scope_and_restore(phone):
    assert phone("apply", change("family_hours", resume=None)).status == 401
    join(phone, "chris")
    until = phone("state").value()["tomorrow"]
    assert phone("apply", change("family_hours", resume=until, extra=True)).status == 400
    assert phone("apply", change("family_hours", resume=until)).value()["scope"] == "all"
    assert phone("state").value()["cameraRotation"]["scope"] == "all"
    assert phone("apply", change("camera_rotation", resume=until)).value()["scope"] == "camera"
    assert phone("apply", change("family_hours", resume=None)).value()["scope"] is None
    phone.runtime.config.update({"guest_mode": True})
    assert phone("apply", change("family_hours", resume=until)).status == 403
