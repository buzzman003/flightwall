"""Actual rotation position, including individual pages and privacy changes."""
from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw

from flightwall.display import RotationCursor
from flightwall.household_policy import build_rotation
from flightwall.render import _deck_progress, compose_display_overlays, CYAN, LINE, BG
from flightwall.rotation_tiles import deck_groups

NOW = datetime(2026, 10, 31, 18, tzinfo=timezone.utc)


def squares(count, index):
    frame = Image.new('RGB', (512, 256), BG)
    _deck_progress(ImageDraw.Draw(frame), {'deck_count':count,'deck_index':index})
    return frame


def test_seven_cards_show_seven_squares_current_advances_left_to_right_and_wraps():
    entries = [{'key':str(i),'view':'home','duration_seconds':15} for i in range(7)]
    cursor = RotationCursor(entries,0)
    for i in range(8):
        cursor.tick(entries,i*15)
        assert cursor.index == i % 7
        frame=squares(7,cursor.index)
        left=497-7*10
        for slot in range(7):
            assert frame.getpixel((left+slot*10+4,243)) == (CYAN if slot==cursor.index else LINE)


def test_large_deck_is_bounded_without_the_replaced_numeric_counter():
    with patch('flightwall.render._text') as text:
        frame=squares(65,31)
    assert not any(call.args[2]=='32/65' for call in text.call_args_list)
    # Slot 31 is the fourth icon on the lower row after scrolling one row.
    assert frame.getpixel((391,248))==CYAN
    for count,index in ((False,0),(0,0),(7,-1),(7,7),(257,0),('7',0)):
        assert squares(count,index).tobytes() == squares(0,0).tobytes()


def test_private_cards_never_contribute_to_the_eligible_deck():
    config={'demo':False,'timezone':'America/Chicago','lisa_private_enabled':True,
            'messages_enabled':True,'inspiration_enabled':True,'presence_enabled':True}
    status={'snapshot':{'demo':False,'flights':[]},'messages':{'lisa':[{'id':'private',
             'owner':'lisa','category':'personal','title':'hidden'}]},'presence':{},'kids':{}}
    baseline=build_rotation(status,config,NOW)
    with_private_candidates=deepcopy(status)
    with_private_candidates['inspiration']=[{'id':'art','owner':'lisa'}]
    assert len(build_rotation(with_private_candidates,config,NOW))==len(baseline)
    cursor=RotationCursor(baseline,0)
    # Retaining a cursor never retains the count of a removed private slot.
    cursor.reconcile(baseline+[{'key':'temporarily-visible','view':'inspiration','duration_seconds':15}],0)
    cursor.select(baseline+[{'key':'temporarily-visible','view':'inspiration','duration_seconds':15}],len(baseline),0)
    cursor.reconcile(baseline,1)
    assert cursor.index < len(baseline)


def _tiles(groups, index, **state):
    frame = Image.new("RGB", (512, 256), BG)
    _deck_progress(ImageDraw.Draw(frame), dict(deck_count=len(groups), deck_index=index,
                                              deck_groups=groups, card_remaining=.6, **state))
    return frame


def test_rotation_groups_are_visual_categories_only_and_keep_repeated_pages():
    views = ("home", "details", "operating_map", "flight_scene", "trip_map", "trip_map",
             "nearby", "airport_today", "national_radar", "trip_weather", "weather",
             "guest_staying", "home_headlines", "home_events", "civic_alert", "custody_outlook",
             "today_activities", "dinner_options", "personal", "couple_photos", "camera_highlights",
             "family_note")
    groups = deck_groups([{"view": view, "key": f"private:{i}", "item": {"title": "private"}}
                          for i, view in enumerate(views)])
    assert groups == (("home",) + ("flight",) * 5 + ("nearby",) + ("weather",) * 4 +
                      ("host",) + ("news",) * 3 + ("family",) * 4 + ("album", "camera", "note"))
    assert deck_groups([{"view": "unrecognized"}]) == ("other",)
    distinct = list(dict.fromkeys(groups))
    # Each group is distinct even with the current card elsewhere.
    frame = _tiles(distinct + ["home"], len(distinct))
    left = 497 - (len(distinct) + 1) * 10 + 2
    icons = [frame.crop((x, 241, x + 5, 246)) for x in range(left, left + len(distinct) * 10, 10)]
    assert len({icon.tobytes() for icon in icons}) == len(distinct)
    assert all(BG not in set(icon.getdata()) for icon in icons)
    assert len(icons[distinct.index("flight")].getcolors()) == 3
    assert len(icons[distinct.index("weather")].getcolors()) == 4


def test_cursor_keeps_tile_and_glint_local_and_never_covers_ticker_or_ring():
    groups = ("flight", "weather", "family", "nearby") * 7
    for index in (0, 13, 14, 27):
        frame = _tiles(groups, index)
        x, y = 359 + (index % 14) * 10, 236 + (index // 14) * 10
        assert frame.getpixel((x - 1, y - 1)) == frame.getpixel((x + 5, y + 5)) == (255, 255, 255)
        assert len(frame.crop((x, y, x + 5, y + 5)).getcolors()) >= 3
        assert ImageChops.difference(frame, _tiles(groups, index, deck_step=2)).getbbox() == (x, y, x + 5, y + 5)
        state = {"shopping_list": {"items": [{"name": "Milk"}]}, "deck_index": index, "deck_count": len(groups)}
        ticker = compose_display_overlays(frame, state, NOW)
        assert ImageChops.difference(ticker, frame).getbbox() == (15, 244, 330, 255)
        ring = (336, 237, 351, 252)
        assert CYAN in set(frame.crop(ring).getdata())
        assert frame.crop(ring).tobytes() == _tiles(groups, 0).crop(ring).tobytes()


def test_sliding_rows_keep_preceding_icons_visible_and_short_last_rows_left_aligned():
    for count, start in ((26, 0), (29, 14), (49, 28), (256, 238)):
        # No adjacent repeats, so even a large tray still needs to scroll.
        groups = ["flight" if i % 2 else "weather" for i in range(count)]
        groups[start] = "home"
        groups[-2:] = ["album", "camera"]
        frame = _tiles(groups, count - 1)
        assert set(frame.crop((357, 234, 497, 235)).getdata()) == {BG}  # No page dots.
        for offset in range(28):
            x, y = 359 + offset % 14 * 10, 236 + offset // 14 * 10
            icon = frame.crop((x, y, x + 5, y + 5))
            slot = start + offset
            if slot >= count:
                assert set(icon.getdata()) == {BG}
                continue
            active = slot == count - 1
            expected = _tiles([groups[slot], "other"], 0 if active else 1)
            assert icon.tobytes() == expected.crop((479, 241, 484, 246)).tobytes()
            assert frame.getpixel((x - 1, y - 1)) == ((255, 255, 255) if active else BG)


def test_moving_back_one_row_keeps_icons_stationary_until_the_selection_leaves_the_window():
    groups = ["flight"] * 28 + ["camera"]
    # Up from 28 to 14 keeps slots 14..28 on screen, including the camera below it.
    frame = _tiles(groups, 14, deck_top=1)
    assert frame.getpixel((358, 235)) == (255, 255, 255)
    camera = _tiles(["camera", "other"], 1)
    assert frame.crop((359, 246, 364, 251)).tobytes() == camera.crop((479, 241, 484, 246)).tobytes()
    # Another Up must scroll back to the beginning, even with a stale window.
    assert _tiles(groups, 0, deck_top=1).tobytes() == _tiles(groups, 0).tobytes()


def test_malformed_categories_fall_back_to_squares():
    for malformed in (None, "news", ["news"]):
        frame = Image.new("RGB", (512, 256), BG)
        _deck_progress(ImageDraw.Draw(frame), dict(deck_count=2, deck_index=1, deck_groups=malformed))
        assert frame.tobytes() == squares(2, 1).tobytes()
