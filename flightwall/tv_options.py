"""Keyboard/controller TV options and the on-screen rotation icon guide."""
import json
from .card_preferences import CARD_LABELS, TIMING_LABELS

RADIUS_PRESETS = (2.5, 5, 10, 25, 50, 100)
RADAR_SCOPES = ('national', 'southeast', 'local', 'hyperlocal')
GROUPS = (
    ('DISPLAY', ('brightness', 'dot_gap', 'display_scale_mode', 'rotation_seconds',
                 'led_effect', 'motion_effects', 'sleep_enabled', 'shopping_ticker_visible',
                 'shopping_ticker_paged', 'display_fill_enabled')),
    ('CARDS', tuple(CARD_LABELS)),
    ('MAPS', ('nearby_radius_miles', 'national_radar_scope', 'national_radar_flight_only')),
    ('TIMING', ('static_card_hours', *('timing:' + name for name in TIMING_LABELS))),
    ('PAST FLIGHTS', ()),  # Local playback, never a settings patch.
    ('ICON LEGEND', ()),  # Read-only. Shift+Tab reaches this from Display.
)
PAST_GROUP = next(i for i, (title, _) in enumerate(GROUPS) if title == 'PAST FLIGHTS')

# A fixed key for every household, independent of the currently eligible cards.
# Read down the board/flight column, then the family/household column.
_LEGEND = (
    ('home',    'HOME',            'Start of the board',            '#4de7ed'),
    ('flight',  'FLIGHTS',         'Trips, maps and Buzz in 3D',    '#ff7284'),
    ('nearby',  'NEARBY AIRCRAFT', 'Planes in the area',            '#a3f65e'),
    ('weather', 'WEATHER',         'METAR, forecasts and radar',    '#ff77e5'),
    ('news',    'NEWS',            'Headlines, events and council', '#ffbf51'),
    ('family',  'FAMILY',          'Plans, activities and meals',   '#ff85ae'),
    ('album',   'FAMILY ALBUM',    'Photos and videos',             '#d695ff'),
    ('note',    'MESSAGES',        'Voice and video notes',         '#ff9469'),
    ('camera',  'SECURITY',        'Camera highlights',             '#85b5ff'),
    ('host',    'HOSTING',         'Guests, bookings and messages', '#7ffad1'),
)
LABELS = {
    'brightness': 'Brightness', 'dot_gap': 'Dot spacing',
    'display_scale_mode': 'Display fit', 'display_fill_enabled': 'Fill TV screen', 'rotation_seconds': 'Card seconds',
    'led_effect': 'LED effect', 'motion_effects': 'Motion effects', 'sleep_enabled': 'Sleep schedule',
    'shopping_ticker_visible': 'Shopping ticker', 'shopping_ticker_paged': 'Ticker motion',
    'static_card_hours': 'Guest and calendar hours',
    'nearby_radius_miles': 'Aircraft radius',
    'national_radar_scope': 'Radar area', 'national_radar_flight_only': 'Radar schedule',
    **CARD_LABELS,
    **{'timing:' + name: label for name, label in TIMING_LABELS.items()},
}


def nearby_radius(config):
    value = config.get('nearby_radius_miles')
    if value is None:
        value = config.get('nearby_radius_nm', 50) * 1.15078
    return value


def _choice(value, values, direction):
    if value in values:
        return values[max(0, min(len(values) - 1, values.index(value) + direction))]
    if isinstance(value, (int, float)):
        eligible = [v for v in values if v > value] if direction > 0 else [v for v in values if v < value]
        return (min(eligible) if direction > 0 else max(eligible)) if eligible else values[-1 if direction > 0 else 0]
    return values[0]


def next_value(config, name, direction):
    direction = 1 if direction >= 0 else -1
    if name == 'static_card_hours':
        return _choice(config.get(name, 0), tuple(range(9)), direction)
    if name.startswith('timing:') and name[7:] in TIMING_LABELS:
        values = json.loads(config.get('card_seconds', '{}'))
        key = name[7:]
        value = _choice(values.get(key, 0), (0, 5, 10, 15, 20, 30, 45, 60, 90, 120), direction)
        if value:
            values[key] = value
        else:
            values.pop(key, None)
        return json.dumps(values, sort_keys=True, separators=(',', ':'))
    if name in CARD_LABELS or name in {'led_effect', 'motion_effects', 'sleep_enabled',
                                     'shopping_ticker_visible', 'national_radar_flight_only'}:
        return not config.get(name, True)
    if name == 'nearby_radius_miles':
        return _choice(nearby_radius(config), RADIUS_PRESETS, direction)
    if name == 'national_radar_scope':
        return _choice(config.get(name, 'national'), RADAR_SCOPES, direction)
    if name == 'display_scale_mode':
        return 'integer' if config.get(name, 'fit') == 'fit' else 'fit'
    if name in {'display_fill_enabled', 'shopping_ticker_paged'}:
        return not config.get(name, False)
    step, low, high = {'brightness': (.05, .05, 1), 'dot_gap': (.05, 0, .65),
                       'rotation_seconds': (1, 3, 300)}[name]
    return max(low, min(high, round(config.get(name, low) + direction * step, 2)))


def value_label(config, name):
    value = config.get(name, True)
    if name == 'static_card_hours':
        hours = config.get(name, 0)
        return f'{hours} H AFTER START' if hours else 'ALWAYS'
    if name.startswith('timing:'):
        seconds = json.loads(config.get('card_seconds', '{}')).get(name[7:])
        return f'{seconds} SEC' if seconds else 'GLOBAL'
    if name in CARD_LABELS:
        return 'SHOW' if value is True else 'HIDE'
    if name == 'shopping_ticker_paged':
        return 'PAGES' if config.get(name, False) else 'SCROLL'
    if name == 'nearby_radius_miles':
        return f'{nearby_radius(config):g} MI'
    if name == 'national_radar_scope':
        return {'national': 'NATIONAL', 'southeast': 'SOUTHEAST', 'local': 'LOCAL / 200 MI',
                'hyperlocal': 'FWB / DESTIN'}.get(config.get(name, 'national'), 'NATIONAL')
    if name == 'national_radar_flight_only':
        return 'FLIGHT DAYS' if config.get(name, True) else 'EVERY DAY'
    if isinstance(value, bool):
        return 'ON' if value else 'OFF'
    return str(config.get(name, 'fit'))


def _draw_legend(draw, frame):
    from .render import _text, AMBER, LINE, MUTED, WHITE
    from .rotation_tiles import draw_tile

    draw.rectangle((201, 32, 209, 40), outline=WHITE)
    _text(draw, (215, 33), 'CURRENT CARD', WHITE)
    _text(draw, (304, 33), 'GOLD NUMBER = CARDS', AMBER)
    draw.line((256, 48, 256, 192), fill=LINE)
    icons = []
    for position, (topic, title, detail, color) in enumerate(_LEGEND):
        column, row = divmod(position, 5)
        x, y = 48 + column * 214, 52 + row * 29
        draw.line((x, y - 4, x + 200, y - 4), fill=LINE)
        if frame is None:
            draw_tile(draw, x + 8, y + 8, topic, False)
        else:
            icons.append((topic, x, y, 21))
        _text(draw, (x + 29, y + 1), title, color, tracking=1)
        _text(draw, (x + 29, y + 13), detail, WHITE)
    if frame is not None:
        frame.info['rotation_legend'] = tuple(icons)
    draw.line((48, 193, 462, 193), fill=LINE)
    _text(draw, (48, 201), 'ON BOARD', AMBER)
    _text(draw, (118, 201), 'UP/DOWN JUMPS ROWS OR SELECTS CAMERA CLIPS', WHITE)
    _text(draw, (48, 216), 'SETTINGS', MUTED)
    _text(draw, (118, 216), 'TAB/A NEXT GROUP   S/ESC/B CLOSE', MUTED)


def draw_options(draw, config, group, selected, *, frame=None, past=None):
    from .render import _text, PANEL, CYAN, WHITE, AMBER, MUTED
    title, rows = GROUPS[group % len(GROUPS)]
    draw.rectangle((36, 24, 476, 234), fill=PANEL, outline=CYAN)
    _text(draw, (48, 33), 'OPTIONS / ' + title, CYAN)
    _text(draw, (462, 33), f'{group + 1}/{len(GROUPS)}', MUTED, align='right')
    if title == 'ICON LEGEND':
        return _draw_legend(draw, frame)
    if frame is not None:
        frame.info.pop('rotation_legend', None)
    if title == 'PAST FLIGHTS':
        from .past_flights import draw_past_flights
        return draw_past_flights(draw, config, past)
    selected %= len(rows)
    start = (selected // 7) * 7
    _text(draw, (48, 49), 'TAB/A GROUP  UP/DOWN SELECT  LEFT/RIGHT CHANGE', MUTED)
    for index, name in enumerate(rows[start:start + 7], start):
        y = 72 + (index - start) * 17
        color = AMBER if index == selected else WHITE
        _text(draw, (48, y), ('> ' if index == selected else '  ') + LABELS[name].upper(), color)
        _text(draw, (460, y), value_label(config, name).upper(), color, align='right')
        if name == 'nearby_radius_miles':
            # Visible discrete slider: six supported owner-selected distances.
            points = [250 + n * 22 for n in range(len(RADIUS_PRESETS))]
            draw.line((points[0], y + 12, points[-1], y + 12), fill=MUTED)
            nearest = min(range(len(RADIUS_PRESETS)), key=lambda n: abs(RADIUS_PRESETS[n] - nearby_radius(config)))
            for n, x in enumerate(points):
                draw.rectangle((x - 2, y + 10, x + 2, y + 14), fill=AMBER if n == nearest else MUTED)
    _text(draw, (48, 199), f'ROW {selected + 1}/{len(rows)} / CHANGES SAVE AUTOMATICALLY', MUTED)
    if group == 0:
        _text(draw, (48, 216), 'S/ESC CLOSE', MUTED)
        _text(draw, (136, 216), 'P PAST FLIGHTS', AMBER)
        _text(draw, (462, 216), 'SHIFT+TAB OR LB  ICON LEGEND', AMBER, align='right')
    else:
        _text(draw, (48, 216), 'S/ESC CLOSE / CARDS SHOW WHEN ELIGIBLE', MUTED)
