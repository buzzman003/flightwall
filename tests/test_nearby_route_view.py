"""Routes stay legible on the 512x256 board, including the surrounding ring."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from flightwall import flight_alerts, render
from flightwall.extra_views import _aircraft_thumbnail_box, _outer_aircraft_row_y


NOW = datetime(2026, 12, 17, 18, tzinfo=timezone.utc)
CONFIG = dict(demo=False, nearby_enabled=True, nearby_radius_miles=5, nearby_enrichment_enabled=True)


def aircraft(i, distance):
    return dict(hex=f"a12{i:03d}", callsign=f"TST{100+i}", registration=f"N{100+i}AZ",
                aircraft_type="B738", altitude=32000+i, east_miles=distance, north_miles=0,
                latitude=0, longitude=0, source="ADSB.lol", observed_at=NOW.isoformat())


def frame(rows, *, inner=False, now=NOW, enabled=True):
    state = dict(view="nearby", now=now.isoformat(), nearby_status="ready", rotation_paused=True,
                 nearby=rows if inner else [], nearby_outer=[] if inner else rows,
                 deck_count=24, deck_index=10, shopping_list={"items": [{"id": "tea", "name": "tea"}]})
    with patch.object(render, "_text", wraps=render._text) as text:
        render.render_frame(state, CONFIG | {"nearby_enrichment_enabled": enabled})
    return [call for call in text.call_args_list if 32 <= call.args[1][1] < 232]


def labels(calls):
    return [str(call.args[2]) for call in calls]


def test_verified_outer_flightaware_pair_expires_even_while_paused():
    row = aircraft(1, 7)
    row["route"] = dict(source=flight_alerts.SOURCE, origin="VPS", destination="KATL",
                        callsign=row["callsign"], registration=row["registration"], aircraft_hex=row["hex"],
                        provider_flight_id="test-id", fetched_at=NOW.isoformat(),
                        actual_off=(NOW - timedelta(minutes=12)).isoformat())
    first = labels(frame([row]))
    assert {"VPS>KATL", "TST101", "ROUTES / FLIGHTAWARE", "ADSB.lol / ODbL 1.0"} <= set(first)
    assert "VPS>KATL" not in labels(frame([row], enabled=False))
    assert "VPS>KATL" not in labels(frame([row | {"hex": "abcdef"}]))
    later = NOW + timedelta(seconds=flight_alerts.NEARBY_ROUTE_MAX_AGE + 1)
    expired = labels(frame([row | {"observed_at": later.isoformat()}], now=later))
    assert "VPS>KATL" not in expired and "ROUTES / FLIGHTAWARE" not in expired
    assert "N101AZ" in expired and "32001" in expired


def test_inner_airframes_attribution_uses_only_validated_visible_routes():
    row = aircraft(1, 2)
    row["route"] = {"origin": "FAKE", "destination": "NONE"}
    pair = dict(origin="KATL", destination="KVPS", source="Airframes.io")
    with patch.object(flight_alerts, "fresh_nearby_route", return_value=pair) as check:
        visible = labels(frame([row], inner=True))
        assert "KATL>KVPS 2.0 MI" in visible and "ROUTES / FLIGHTAWARE" not in visible
        assert "https://airframes.io" in visible and "Airframes.io and its community of feeders" in visible
        check.reset_mock()
        disabled = labels(frame([row], inner=True, enabled=False))
        stale = labels(frame([row], inner=True, now=NOW + timedelta(seconds=121)))
        check.assert_not_called()
    for value in disabled + stale:
        assert ">" not in value and "airframes.io" not in value.lower()


def test_ten_outer_rows_keep_their_own_routes_visible_and_fit_with_mixed_credits():
    rows = [aircraft(i, 15+i) for i in range(10)]
    routes = {row["hex"]: dict(source=flight_alerts.SOURCE if i == 1 else "Airframes.io",
                               origin=f"AAA{i}", destination=f"BBB{i}")
              for i, row in enumerate(rows) if i != 4}
    with patch.object(flight_alerts, "fresh_nearby_route", side_effect=lambda row, now: routes.get(row["hex"])):
        first = frame(rows[::-1])
        second = frame(rows, now=NOW + timedelta(seconds=4))
    details = []
    for calls in (first, second):
        assert {"ROUTES / FLIGHTAWARE", "https://airframes.io", "ADSB.lol / ODbL 1.0",
                "NO AIRCRAFT INSIDE 5 MI", "5-30 MI / NEAREST 10"} <= set(labels(calls))
        details.append(next(value for value in labels(calls) if value.endswith(" FT") and value.startswith("TST")))
        for i in range(10):
            y = _outer_aircraft_row_y(i, 10)
            line = labels([call for call in calls if call.args[1][1] == y])
            if i != 4:
                assert f"TST{100+i}" in line and f"AAA{i}>BBB{i}" in line
            else:
                assert {"N104AZ", "B738", "32004"} <= set(line)
        # The native map covers x14..310, y56..204. Photos begin at
        # x472. No drawn caption can rely on pixels lost to either layer.
        ends = {}
        for call in calls:
            (x, y), text = call.args[1:3]
            if 56 <= y <= 204 and x <= 310:  # map schematic
                continue
            width = render._width(text)
            if call.kwargs.get("align") == "right":
                x -= width
            assert width <= call.kwargs.get("max_width", 512)
            if y >= 88 and x >= 318:
                assert x + width <= _aircraft_thumbnail_box(0, 10)[0]
            assert x + width <= 498 and y + 7 <= 232
            ends.setdefault(y, []).append((x, x+width))
        for spans in ends.values():
            ordered = sorted(spans)
            assert all(a[1] < b[0] for a, b in zip(ordered, ordered[1:]))
    assert details[0] != details[1]
