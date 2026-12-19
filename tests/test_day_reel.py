"""Private reel uses synthetic, deliberately short legs here."""
from datetime import datetime, timedelta, timezone

from flightwall import day_reel, gate_show
from flightwall.config import private_json

NOW = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
CFG = dict(demo=False, guest_mode=False, datalink_enabled=True)


def fixture():
    start = int(NOW.timestamp())-7200
    def point(t, phase, kind=None):
        at = (start+t)*1000
        return [at, phase, None if kind else at, -84., 34., None, None, None,
                False, False, kind, at if kind else None, "B739", None, None, None]
    frames = [point(0,"gate_out","estimated_out"), point(60,"taxi_out","actual_out"),
              point(440,"airborne"), point(520,"airborne"), point(1400,"airborne"),
              point(1900,"rollout","actual_on"), point(2100,"gate_in","actual_in"),
              point(2160,"gate_in","actual_in")]
    return dict(day=NOW.date().isoformat(), legs=[dict(
        number="DL123",origin="ATL",destination="GRR",frames=frames,link=[start+450])])


def test_rotating_day_reel(tmp_path):
    private_json(tmp_path/"day-reel.json", fixture())
    reel = day_reel.DayReel(tmp_path)
    assert reel.available(CFG, NOW, NOW.date())
    for i,phase in enumerate(("gate_out","taxi_out","airborne","airborne","airborne","gate_in","gate_out")):
        scene = reel.scene(i, 2., CFG)
        assert scene["history_replay"] and scene["phase"] == phase
        assert reel.scene(i, 20., CFG)["chapter"] == scene["chapter"]
        if i == 0:
            assert gate_show.plan(scene,20.).shot == "Balance beam"
        if i == 2:
            assert scene["datalink"]["count"] == 1
            assert "datalink" not in reel.scene(i,2.,dict(CFG,datalink_enabled=False))
        assert not reel.scene(i, 2., dict(CFG,guest_mode=True))
    assert not reel.available(CFG, NOW+timedelta(days=1), NOW.date()+timedelta(days=1))
    assert not (tmp_path/"day-reel.json").exists()


def test_disabled_and_invalid_day_reel(tmp_path):
    value = fixture()
    value["legs"][0]["frames"][2][3] = 200
    private_json(tmp_path/"day-reel.json", value)
    reel = day_reel.DayReel(tmp_path)
    assert not reel.available(dict(CFG,demo=True), NOW, NOW.date())
    assert not reel.available(CFG, NOW, NOW.date())
    assert not reel.scene(0,1,CFG)
