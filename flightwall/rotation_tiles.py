"""Shared rotation layout and the five-pixel fallback for logical previews."""
from typing import NamedTuple


TRAY_COLUMNS = 14
TRAY_CAPACITY = TRAY_COLUMNS * 2

_GROUPS = {
    "home": ("home",),
    "flight": ("details", "schedule", "map", "operating_map", "flight_status", "flight_brief",
               "trip_summary", "trip_map", "buzz_board", "flight_scene", "layover", "local_visit",
               "personal_travel", "personal_tracking", "flight_watch", "airport_alerts"),
    "nearby": ("nearby",),
    "weather": ("weather", "airport_today", "trip_weather", "national_radar"),
    "news": ("home_headlines", "civic_alert", "home_events"),
    "note": ("family_note",),
    "family": ("custody_outlook", "today_activities", "dinner_options", "personal",
               "chris_agenda", "visit_activity", "message", "inspiration", "health"),
    "album": ("couple_photos",),  # Includes family movies.
    "camera": ("camera_highlights",),
    "host": ("guest_summary", "guest_ops", "guest_staying", "guest_messages", "guest_calendar"),
}
_BY_VIEW = {view: group for group, views in _GROUPS.items() for view in views}


def deck_columns(count):
    return min(TRAY_COLUMNS, count)


def deck_groups(deck):
    """Classify only the final, visible rotation. Never carry slot keys or item data."""
    return tuple(_BY_VIEW.get(slot["view"], "other") for slot in deck)


class IconTray(NamedTuple):
    """Map visible cells back to real cards without changing the rotation."""
    starts: tuple
    counts: tuple
    selected: int
    columns: int

    def top_row(self, previous=0):
        """Keep both rows steady until the cursor leaves the window."""
        row = self.selected // self.columns
        last = (len(self.starts) - 1) // self.columns
        return max(0, row - 1, min(previous, row, last - 1))


def icon_tray(count, index, groups=None):
    """Fold only adjacent topics on overflow. Always open the current run."""
    if count <= TRAY_CAPACITY or not isinstance(groups, (list, tuple)) or len(groups) != count:
        return IconTray(tuple(range(count)), (1,) * count, index, deck_columns(count))

    starts, counts = [], []
    selected = widest = runs = 0
    first = 0
    while first < count:
        end = first + 1
        topic = tile_group(groups[first])
        while topic != "other" and end < count and groups[end] == topic:
            end += 1
        length = end - first
        runs += 1
        widest = max(widest, length)
        if first <= index < end:
            selected = len(starts) + index - first
            starts.extend(range(first, end))
            counts.extend([1] * length)
        else:
            starts.append(first)
            counts.append(length)
        first = end
    # Reserve just the widest expansion, keeping the ring and shopping pages
    # steady as the active topic changes. Oversized trays still scroll by row.
    expanded = runs - 1 + widest
    columns = deck_columns(expanded if expanded <= TRAY_COLUMNS else (expanded + 1) // 2)
    return IconTray(tuple(starts), tuple(counts), selected, columns)


# Palettes and row-major pixel art. Different silhouettes keep neighboring
# families distinguishable even when two of the hues look alike on the TV.
_ART = {
    "home":    ("22113 21132 11321 13211 32112", ("167A8C", "26F4FB", "FFCA4E")),
    "flight":  ("11311 11311 13331 13231 32123", ("2355AC", "F8FAFF", "FF2447")),
    "nearby":  ("11123 11231 12311 12111 11111", ("478C1B", "89FD36", "EAFF82")),
    "weather": ("11211 12321 23332 14141 41411", ("862A85", "DA3AC5", "FF88ED", "FFB5FC")),
    "note":    ("11111 22212 23222 22212 11111", ("B34317", "FF8545", "FFFFBB")),
    "news":    ("33333 11111 22222 11111 22211", ("C4650B", "FFB323", "FFEA7B")),
    "family":  ("13131 32223 22222 12221 11211", ("701636", "FF5790", "FFB0C8")),
    "album":   ("11111 13111 11121 21222 22222", ("943DDB", "E3A1FF", "FFDE83")),
    "camera":  ("22223 21112 21312 21112 22222", ("183C86", "619AFF", "FF5163")),
    "host":    ("33333 21212 11111 21212 11311", ("139271", "72FFD0", "B0FFE6")),
    "other":   ("22222 21112 21112 21112 22222", ("435368", "ACBBCC")),
}


def _pixels(pattern, palette, active):
    colors = [tuple(bytes.fromhex(rgb)) for rgb in palette]
    if not active:
        colors = [tuple(c * 3 // 4 for c in color) for color in colors]
    return tuple((dx, dy, colors[int(value) - 1])
                 for dy, row in enumerate(pattern.split()) for dx, value in enumerate(row))


_TILES = {(group, active): _pixels(*art, active) for group, art in _ART.items() for active in (False, True)}


def tile_group(value):
    return value if isinstance(value, str) and value in _ART else "other"


def draw_tile(draw, x, y, group, active, sweep=None):
    group = tile_group(group)
    if active:
        draw.rectangle((x - 1, y - 1, x + 5, y + 5), outline=(255, 255, 255))
    # One brief diagonal glint, driven by the existing card-entry clock.
    glint = 2 * sweep if active and type(sweep) is int and 0 <= sweep <= 4 else -1
    for dx, dy, color in _TILES[group, active]:
        if dx + dy == glint:
            color = tuple((channel + 255) // 2 for channel in color)
        draw.point((x + dx, y + dy), fill=color)
