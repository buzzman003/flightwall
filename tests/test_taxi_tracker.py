"""Entirely synthetic provider and readsb data. No API calls or user records."""
from datetime import datetime, timedelta, timezone
import json
from urllib.error import HTTPError

import pytest

from flightwall.flight_alerts import normalize_operating_status, stamp
from flightwall.operating_map import route_endpoints
from flightwall.taxi_tracker import TaxiTracker, read_coverage


NOW = datetime(2026, 11, 4, 18, tzinfo=timezone.utc)


def clock(seconds=0):
    return (NOW + timedelta(seconds=seconds)).isoformat()


FLIGHT = {"id": "synthetic", "number": "123", "origin": "ATL", "destination": "GRR",
          "start": clock(-1800), "end": clock(5400)}
ATL, GRR = route_endpoints(FLIGHT).values()


def status(**times):
    item = {"fa_flight_id": "example", "scheduled_out": FLIGHT["start"], **times}
    return normalize_operating_status(item, FLIGHT, NOW) | {"registration": "N123AB", "ident_icao": "DAL123"}


OUT = status(actual_out=clock(-300))
IN = status(actual_out=clock(-1800), actual_off=clock(-1200), actual_on=clock(-180))


def sample(offset=0, centre=ATL, **changes):
    row = {"hex": "a12345", "flight": "DAL123  ", "r": "N123AB", "lat": centre[1], "lon": centre[0],
           "alt_baro": "ground", "gs": 17, "track": 30, "seen_pos": 0, **changes}
    return {"now": (NOW.timestamp() + offset) * 1000, "ac": [row]}


def history(rows, **changes):
    return {"icao": "a12345", "r": "N123AB", "timestamp": NOW.timestamp() - 500,
            "trace": rows, **changes}


def row(offset, *, flags=0, centre=ATL, alt="ground", meta=None):
    return [500 + offset, centre[1], centre[0] + offset * .00001, alt, 10, 90, flags, 0, meta]


class Board:
    def __init__(self, path):
        self.tracker = TaxiTracker(path)
        self.calls = []

    def tick(self, seconds=0, data=None, state=OUT, *, live=None, flight=FLIGHT):
        def fetch(path):
            self.calls.append(path)
            if isinstance(data, Exception):
                raise data
            assert data is not None, f"unexpected fetch {path}"
            return data

        now = NOW + timedelta(seconds=seconds)
        self.tracker.poll(flight, state, live, now, fetch)
        return self.tracker.snapshot(flight, state, now)


@pytest.fixture
def board(tmp_path):
    return Board(tmp_path)


def test_independent_live_identity_history_cadence_and_private_counters(board, tmp_path):
    track = board.tick(0, sample(seen_pos=2))
    assert track["source"] == "ADSB.lol" and track["phase"] == "taxi_out"
    assert track["live"]["observed_at"] == clock(-2)
    assert track["origin"] == [track["live"]] and not track["destination"]
    track["live"].clear()
    track["origin"][0].clear()
    assert board.tick(4)["origin"][0]["ground"]
    board.tick(5, history([row(-10)]))
    board.tick(9)
    updated = board.tick(10, {"now": NOW.timestamp() * 1000 + 10000, "ac": []})
    assert board.calls == ["/v2/reg/N123AB", "/1/trace/recent/a12345", "/v2/reg/N123AB"]
    assert [r["observed_at"] for r in updated["origin"]] == [clock(-10), clock(-2)]
    assert updated["coverage"]["origin"] == {"samples": 2, "hits": 1}
    assert not board.tracker.snapshot(FLIGHT, OUT, NOW + timedelta(seconds=29))["live"]
    assert len(list(tmp_path.iterdir())) == 1
    assert json.loads((tmp_path / "taxi-coverage.json").read_text()) == read_coverage(tmp_path) == {
        "ATL": {"samples": 2, "hits": 1}}
    assert all(field not in json.dumps(updated) for field in ["N123AB", "DAL123", "a12345"])
    assert TaxiTracker(tmp_path).snapshot(FLIGHT, OUT, NOW) is None


@pytest.mark.parametrize("invalid", [
    {"hex": "a1234"}, {"hex": "~a12345"}, {"hex": "ffffff"}, {"flight": ""}, {"flight": "DAL0123"},
    {"r": "N123AC"}, {"r": None}, {"seen_pos": 31}, {"seen_pos": -1}, {"seen_pos": None, "seen": 0},
    {"alt_baro": 0}, {"lat": GRR[1]}, {"lon": None}, {"lat": float("nan")}, {"gs": 390},
    {"gs": True}, {"track": 361}, {"track": float("inf")},
])
def test_wrong_identity_stale_missing_airborne_or_malformed_never_binds(board, invalid):
    result = board.tick(0, sample(**invalid))
    assert not result["live"] and not result["origin"]
    board.tick(5)
    assert board.calls == ["/v2/reg/N123AB"]


def test_atc_ident_precedence_and_ambiguity(board):
    override = OUT | {"atc_ident": "DAL7ZY"}
    assert not board.tick(0, sample(), override)["live"]
    data = sample(10, flight="DAL7ZY")
    data["ac"] *= 2
    assert not board.tick(10, data, override)["live"]
    assert board.tick(20, sample(20, flight="DAL7ZY"), override)["live"]


@pytest.mark.parametrize("changes", [
    {"registration": None}, {"registration": "N234/AB"}, {"atc_ident": "X#DAL"},
    {"ident_icao": ""}, {"cancelled": True}, {"diverted": True}, {"phase": "blocked"},
    {"fetched_at": clock(-301)}, {"fetched_at": clock(1)}, {"status": "stale"},
    {"phase": "airborne"}, {"origin": "FLL"}, {"number": "99"}, {"source": "different"},
    {"provider_flight_id": ""}, {"flight_id": "elsewhere"}, {"times": {"actual_out": clock(-3600)}},
    {"times": {"actual_out": clock(-1), "actual_off": clock(2)}},
])
def test_ineligible_status_suppresses_queries_and_snapshots(board, changes):
    assert board.tick(state=OUT | changes) is None
    assert not board.calls


@pytest.mark.parametrize("change", [{"deadhead": True}, {"standby": True}, {"commute_role": "in"},
                                     {"traveler": "passenger"}, {"summary": "Cancelled: flight"}])
def test_only_operating_leg_is_eligible(board, change):
    assert board.tick(flight=FLIGHT | change) is None


def test_gate_window_has_no_live_position_and_cruise_never_polls(board):
    assert board.tick(state=status(estimated_out=clock(301))) is None
    pre = board.tick(0, sample(), status(estimated_out=clock(300)))
    assert pre["phase"] == "gate_out" and not pre["live"] and not pre["origin"]
    assert board.tick(5, state=status(actual_off=clock(-200))) is None
    assert len(board.calls) == 1


def test_actual_out_interrupts_preflight_wait_and_dismisses_older_fix(board):
    board.tick(0, sample(), status(estimated_out=clock(60)))
    moved = normalize_operating_status({"fa_flight_id": "example", "actual_out": clock(4)}, FLIGHT,
                                       NOW + timedelta(seconds=5)) | {
                                           "registration": "N123AB", "ident_icao": "DAL123"}
    assert not board.tick(5, sample(5, seen_pos=2), moved)["live"]
    assert board.tick(15, sample(15), moved)["live"]
    assert board.calls == ["/v2/reg/N123AB"] * 3


def test_v2_and_trace_rounding_does_not_duplicate_an_observation(board):
    board.tick(0, sample(seen_pos=.3))
    data = history([row(-.4)], timestamp=NOW.timestamp() - 499.9)
    points = board.tick(5, data)["origin"]
    assert len(points) == 1 and points[0]["observed_at"] == clock(-.3)


def test_missing_trace_keeps_live_polling_without_repeated_repair_requests(board):
    board.tick(0, sample())
    board.tick(5, HTTPError("example", 404, "no trace", {}, None))
    assert board.tick(10, sample(10))["live"]["observed_at"] == clock(10)
    board.tick(15)
    assert board.calls == ["/v2/reg/N123AB", "/1/trace/recent/a12345", "/v2/reg/N123AB"]


def test_takeoff_and_approach_fresh_own_position_in_the_correct_airport_window(board):
    start = board.tick(0, sample(alt_baro=1810, gs=154), status(actual_off=clock(-60)))
    assert start["phase"] == "takeoff" and not start["live"]["ground"] and not start["origin"]
    airborne = status(actual_off=clock(-1000))
    live = {"source": "FlightAware", "observed_at": clock(), "latitude": GRR[1], "longitude": GRR[0],
            "flight_id": FLIGHT["id"], "provider_flight_id": "example", "altitude": 3300, "altitude_units": "feet"}
    for bad in [{"observed_at": clock(-121)}, {"provider_flight_id": "other"}, {"altitude": 16000}]:
        assert board.tick(5, state=airborne, live=live | bad) is None
    approached = board.tick(5, sample(5, GRR, alt_baro=3260, gs=145), airborne, live=live)
    assert approached["phase"] == "approach" and approached["live"]["altitude_feet"] == 3260
    assert not approached["destination"]
    assert board.tick(10, sample(10, GRR, alt_baro=3000), airborne, live=live)["live"]["altitude_feet"] == 3000
    assert board.tracker.snapshot(FLIGHT, airborne, NOW + timedelta(seconds=121)) is None


def test_trace_uses_current_window_flags_callsign_and_real_points_only(board):
    board.tick(0, sample())
    rows = [row(-301), row(-160, centre=GRR), row(-130), row(-127), row(-126, flags=1),
            row(-123, flags=2), row(-122, alt=1200), row(-119), row(-118, meta={"flight": "DAL99"}),
            row(-117), row(-110, meta={"flight": "DAL123 "}), row(-45), row(60)]
    points = board.tick(5, history(rows))["origin"]
    assert [p["observed_at"] for p in points] == [clock(i) for i in (-130, -127, -126, -123, -119, -110, -45, 0)]
    assert [p["break_before"] for p in points[1:]] == [False, True, True, True, True, True, True]
    assert all(p["ground"] and p["altitude_feet"] is None for p in points)


@pytest.mark.parametrize("bad", [{"r": "N123AC"}, {"icao": "badabc"}, {"timestamp": float("nan")},
                                 {"trace": [row(-15), row(-20)]}, {"trace": [None, {}]}])
def test_different_or_malformed_trace_never_merged(board, bad):
    board.tick(0, sample())
    assert len(board.tick(5, history([row(-15)], **bad))["origin"]) == 1


def test_long_track_is_bounded_without_hiding_a_reception_gap(board):
    board.tick(0, sample())
    rows = [row(i) for i in range(-300, 0) if not -200 < i < -165]
    points = board.tick(5, history(rows))["origin"]
    assert len(points) == 100
    assert points[0]["observed_at"] == clock(-300) and points[-1]["observed_at"] == clock(0)
    assert [p["observed_at"] for p in points if p["break_before"]] == [clock(-165)]
    assert [stamp(p["observed_at"]) for p in points] == sorted(stamp(p["observed_at"]) for p in points)


def test_gate_replay_keeps_both_ends_then_disappears_without_extra_fetch(board):
    board.tick(0, sample())
    board.tick(5, history([row(-8)]))
    times = {"actual_out": clock(-300), "actual_off": clock(20), "actual_on": clock(100)}

    def arrival(offset, **extra):
        return normalize_operating_status({"fa_flight_id": "example", **times, **extra}, FLIGHT,
                                          NOW + timedelta(seconds=offset)) | {
                                              "registration": "N123AB", "ident_icao": "DAL123"}

    landing = board.tick(130, sample(130, GRR, gs=75), arrival(130))
    assert landing["phase"] == "rollout" and landing["live"]["ground"]
    board.tick(135, history([row(105, centre=GRR), row(117, centre=GRR)]), arrival(135))
    taxi = board.tick(200, sample(200, GRR), arrival(200))
    assert taxi["phase"] == "taxi_in"
    gate = arrival(210, actual_in=clock(195))
    track = board.tick(210, state=gate)
    assert track["phase"] == "gate_in" and not track["live"]
    assert len(track["origin"]) == 2 and len(track["destination"]) == 3
    assert track["destination"][-1]["observed_at"] == clock(130)
    assert board.tick(494, state=gate)
    assert board.tick(495, state=gate) is None
    assert len(board.calls) == 5


def test_temporary_status_gap_preserves_private_history_but_substitution_clears_it(board):
    board.tick(0, sample())
    assert board.tick(5, state=OUT | {"registration": None}) is None
    assert board.tracker.snapshot(FLIGHT, OUT, NOW)["origin"]
    replacement = OUT | {"registration": "N123AC"}
    assert not board.tracker.snapshot(FLIGHT, replacement, NOW)
    changed = board.tick(10, sample(10, r="N123AC", hex="a12346"), replacement)
    assert len(changed["origin"]) == 1 and board.calls[-1] == "/v2/reg/N123AC"
    assert board.tick(20, sample(20, r="N123AC", hex="a12347"), replacement) is None


def test_observed_tail_change_in_cruise_retires_old_trail_without_a_request(board):
    board.tick(0, sample())
    cruise = status(actual_off=clock(-180)) | {"registration": "N123AC"}
    assert board.tick(5, state=cruise) is None
    assert board.tracker.snapshot(FLIGHT, OUT, NOW) is None
    assert len(board.calls) == 1


@pytest.mark.parametrize("error,wait", [(OSError(), 15), (RuntimeError(), 300),
                                         (HTTPError("example", 429, "quota", {}, None), 300)])
def test_counted_attempt_backoff_no_fetch_until_retry(board, error, wait, tmp_path):
    board.tick(0, error)
    board.tick(wait - 1)
    assert not read_coverage(tmp_path)
    assert board.tick(wait, sample(wait))["live"]
    assert len(board.calls) == 2


def test_reset_during_fetch_invalidates_result_and_snapshot_does_not_wait_for_network(board):
    def fetch(_):
        assert board.tracker.snapshot(FLIGHT, OUT, NOW)["live"] is None
        board.tracker.reset()
        return sample()
    board.tracker.poll(FLIGHT, OUT, None, NOW, fetch)
    assert board.tracker.snapshot(FLIGHT, OUT, NOW) is None


def test_read_coverage_only_accepts_valid_public_airport_counts(tmp_path):
    untrusted = {"ATL": {"hits": 1, "samples": 2, "secret": "discard"},
                 "GRR": {"hits": True, "samples": 1}, "LAX": {"hits": 4, "samples": 1},
                 "fake": {"hits": 2, "samples": 3}}
    (tmp_path / "taxi-coverage.json").write_text(json.dumps(untrusted))
    assert read_coverage(tmp_path) == {"ATL": {"hits": 1, "samples": 2}}
