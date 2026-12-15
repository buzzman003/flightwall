"""Local Events has two deck slots, even when more pages are available."""

from datetime import timedelta

import pytest

from flightwall.display import COUPLE_PHOTOS, RotationCursor, _featured_photos, entry_render_state
from flightwall.household_policy import build_rotation
from test_home_briefing_display import CONFIG, NOW, status_with_briefing, text_on_frame


def event_status(count):
    status = status_with_briefing()
    section = status["home_briefing"]["events"]
    template = section["rows"][0]
    section["rows"] = [template | {"title": f"Public outing {i}"} for i in range(count)]
    return status


def slots(status):
    return build_rotation(status, CONFIG, NOW)


def before_events(status):
    entries = slots(status)
    first = next(i for i, entry in enumerate(entries) if entry["view"] == "home_events")
    cursor = RotationCursor(entries, 0)
    cursor.select(entries, first - 1, 0)
    return cursor, entries[first - 1]["duration_seconds"]


def check_page(status, entry, page):
    assert entry["view"] == "home_events" and entry["briefing_page"] == page
    lines = text_on_frame(entry_render_state(status, CONFIG, entry, NOW), CONFIG)
    count = len(status["home_briefing"]["events"]["rows"])
    assert f"{page + 1} / {(count + 1) // 2}" in lines
    assert [line for line in lines if line.startswith("PUBLIC OUTING ")] == [
        f"PUBLIC OUTING {i}" for i in range(2 * page, min(2 * page + 2, count))]


@pytest.mark.parametrize("count", range(8))
def test_local_events_reserve_at_most_two_adjacent_slots(count):
    deck = slots(event_status(count))
    indices = [i for i, e in enumerate(deck) if e["view"] == "home_events"]
    assert [deck[i]["briefing_page"] for i in indices] == list(range(min(2, (count + 1) // 2)))
    if len(indices) == 2:
        assert indices[1] == indices[0] + 1


@pytest.mark.parametrize("count,expected", [
    (4, [0, 1, 0, 1, 0, 1]),
    (5, [0, 1, 2, 0, 1, 2]),
    (6, [0, 1, 2, 0, 1, 2]),
    (7, [0, 1, 2, 3, 0, 1]),
])
def test_automatic_laps_share_two_slots_and_cover_all_local_events(count, expected):
    status = event_status(count)
    cursor, now = before_events(status)
    for lap in range(3):
        for page in expected[lap * 2:lap * 2 + 2]:
            entry = cursor.tick(slots(status), now, automatic=True)
            check_page(status, entry, page)
            now += entry["duration_seconds"]
        # Let the real deck wrap. Headlines have their own independent page numbers.
        following = cursor.tick(slots(status), now, automatic=True)
        assert following["view"] != "home_events"
        for _ in range(len(slots(status))):
            if following["view"] == "home_headlines":
                assert following["key"] == "home_headlines:" + str(following["briefing_page"])
            now += following["duration_seconds"]
            following = cursor.tick(slots(status), now, automatic=True)
            if following["view"] == "home_events":
                break
        else:
            pytest.fail("Automatic rotation never returned to Local Events")


def test_back_after_automatic_exit_reopens_the_last_page_shown():
    status = event_status(7)
    cursor, now = before_events(status)
    for page in (0, 1):
        entry = cursor.tick(slots(status), now)
        check_page(status, entry, page)
        now += entry["duration_seconds"]
    assert cursor.tick(slots(status), now)["view"] != "home_events"
    cursor.retreat(slots(status), now + 1)
    check_page(status, cursor.tick(slots(status), now + 1, automatic=False), 1)
    cursor.advance(slots(status), now + 2)
    cursor.retreat(slots(status), now + 3)
    check_page(status, cursor.tick(slots(status), now + 3, automatic=False), 2)


def test_photo_boost_keeps_event_pair_together_and_uses_correct_deck_position(monkeypatch):
    from test_display_transitions import gui, key

    pygame = pytest.importorskip("pygame")
    status = event_status(7)
    events = [e for e in slots(status) if e["view"] == "home_events"]
    focus = {"mode": "more", "until": (NOW + timedelta(hours=1)).isoformat()}
    deck = [*slots(status)[:2], *events, {"key": COUPLE_PHOTOS, "view": COUPLE_PHOTOS}]
    featured = _featured_photos(deck, focus, NOW)
    first = featured.index(events[0])
    assert featured[first + 1] == events[1]
    status["config"] = CONFIG
    right = key(pygame, pygame.K_RIGHT)
    left = key(pygame, pygame.K_LEFT)
    output = gui(monkeypatch, [[], [right], [right], [right], [left], [right], [left]],
                 status=status, slots=[deck[0], *events], wall_start=NOW)
    positions = [(s["briefing_page"], s["deck_index"]) for s in output.states if s["view"] == "home_events"]
    assert positions == [(0, 1), (1, 2), (2, 2), (3, 2)]


def test_shrinking_feed_while_paused_never_shows_a_missing_page():
    status = event_status(7)
    cursor, now = before_events(status)
    cursor.advance(slots(status), now)
    cursor.advance(slots(status), now)
    cursor.advance(slots(status), now)
    cursor.retreat(slots(status), now)
    check_page(status, cursor.tick(slots(status), now, automatic=False), 2)
    smaller = event_status(4)
    check_page(smaller, cursor.tick(slots(smaller), now, automatic=False), 0)
    assert cursor.tick(slots(event_status(0)), now, automatic=False)["view"] != "home_events"


@pytest.mark.parametrize("count,expected", [(5, [2, 0, 1]), (7, [2, 3, 0, 1])])
def test_manual_right_then_back_browses_new_pages_and_pause_survives_rebuilds(count, expected):
    status = event_status(count)
    cursor, now = before_events(status)
    check_page(status, cursor.tick(slots(status), now), 0)
    cursor.advance(slots(status), now + 1)
    check_page(status, cursor.tick(slots(status), now + 1, automatic=False), 1)
    for page in expected:
        now += 2
        cursor.advance(slots(status), now)
        assert cursor.tick(slots(status), now, automatic=False)["view"] != "home_events"
        cursor.retreat(slots(status), now + 1)
        check_page(status, cursor.tick(slots(status), now + 1, automatic=False), page)
        # Other cards can disappear while paused. The event and its text must stay put.
        status["home_briefing"].pop("headlines", None)
        now += 90
        check_page(status, cursor.tick(slots(status), now, automatic=False), page)
    denied = build_rotation(status, CONFIG | {"guest_mode": True}, NOW)
    assert cursor.tick(denied, now + 1, automatic=False)["view"] != "home_events"
