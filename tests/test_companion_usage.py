"""Only anonymous, intentional section interactions feed the monthly review."""
from datetime import date, datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
from unittest.mock import patch

import pytest

from flightwall.companion_usage import CompanionUsage, SECTIONS
from test_family_companion import join, phone
from test_onboarding import Handler


def test_usage_is_paired_write_only_and_separate_from_refreshes(phone, tmp_path):
    path = tmp_path / "companion-layout-counts.json"
    budget = tmp_path / "companion-usage.json"
    budget.write_bytes(b'{"private-budget":true}')
    body = {"section": "shopping"}
    assert phone("usage", body).status == 401
    join(phone, "chris")
    assert phone("usage", body, Origin="https://invalid.test").status == 403
    assert phone("usage", body, **{"X-Flight-Wall": None}).status == 403
    assert phone("usage", body, Authorization="Bearer example").status == 403
    for invalid in ({}, {"section": []}, {"section": "wake-desktop"}, {"section": "pairing"},
                    {"section": "custom"}, body | {"text": "private"}, body | {"month": "2025-01"}):
        assert phone("usage", invalid).status == 400
    phone.runtime.config.update({"guest_mode": True})
    assert phone("usage", body).status == 403
    phone.runtime.config.update({"guest_mode": False, "demo": True})
    assert phone("usage", body).status == 403
    phone.runtime.config.update({"demo": False, "timezone": "America/Chicago"})
    assert phone("state").status == 200 and not path.exists()
    with patch("flightwall.companion.datetime") as clock:
        instant = datetime(2027, 1, 1, 1, tzinfo=timezone.utc)
        clock.now.side_effect = lambda zone: instant.astimezone(zone)
        assert phone("usage", body).value() == {}
        assert phone("usage", body).value() == {}
        join(phone, "lisa", device="tablet")
        assert phone("usage", {"section": "album"}).value() == {}
    expected = {"schema": 1, "months": {"2026-12": {"shopping": 1, "album": 1}}}
    assert json.loads(path.read_bytes()) == expected
    assert "usage" not in phone("state").value()
    get = Handler(headers={"Cookie": phone.cookie, "X-Flight-Wall": "family"})
    assert phone.router.handle(get, "GET", "/companion/usage")
    assert get.status == 403
    assert json.loads(path.read_bytes()) == expected
    assert budget.read_bytes() == b'{"private-budget":true}'


def test_month_and_burst_boundaries_skip_gaps_and_survive_restart(tmp_path):
    counter = CompanionUsage(tmp_path)
    one = {"section": "planner"}
    day = date(2026, 12, 31)
    with patch("flightwall.companion_usage.monotonic", side_effect=[0, 29.99, 30, 30.1, 31]):
        for _ in range(3):
            counter.record(one, day)
        counter.record({"section": "favorites"}, day)
        counter.record(one, date(2027, 1, 1))
    assert json.loads(counter.path.read_bytes())["months"] == {
        "2026-12": {"planner": 2, "favorites": 1}, "2027-01": {"planner": 1}}
    CompanionUsage(tmp_path).record(one, date(2027, 3, 1))
    assert json.loads(counter.path.read_bytes())["months"] == {
        "2027-01": {"planner": 1}, "2027-03": {"planner": 1}}


@pytest.mark.skipif(not shutil.which("node"), reason="Optional browser event test requires Node")
def test_only_deliberate_controls_send_fixed_names():
    source = Path(__file__).resolve().parents[1] / "assets/onboarding/family.js"
    script = source.read_text("utf-8")
    observer = script[script.index("function observeSections()"):script.index("observeSections();")]
    harness = r"""
const assert = require('node:assert/strict');
let tick=0, handle, data=null;
const calls=[], home={hidden:false}, $=()=>home, performance={now:()=>tick};
const document={hidden:false,addEventListener(type,fn,capture){
  assert.equal(type,'click');assert(capture);handle=fn;
}};
const fetch=(url,opts)=>{
  assert.equal(url,'/companion/usage');assert.equal(opts.method,'POST');
  calls.push(JSON.parse(opts.body));return Promise.resolve();
};
observeSections();
function click(id, trusted=true, closing=false){
  const control={tagName:'SUMMARY',parentElement:{open:closing},
    closest:selector=>selector.split(',').includes('#'+id)?{id}:null};
  handle({isTrusted:trusted,target:{closest:()=>control}});
}
click('pantry');data={};
click('shopping-list',false);click('shopping-list',true,true);
click('wakeControls');click('pairing');click('wakeDesktop');
document.hidden=true;click('table');document.hidden=false;
assert.equal(calls.length,0);
click('shopping-list');tick=1;click('shopping-list');click('pantry');
tick=30001;click('shopping-list');
assert.deepEqual(calls,[{section:'shopping'},{section:'pantry'},{section:'shopping'}]);
for(const id of ['buzz','share-tv','family-notes','requests','table','favorites','planner','familyMedia'])click(id);
console.log(JSON.stringify([...new Set(calls.map(x=>x.section))].sort()));
"""
    run = subprocess.run(["node", "-"], input=observer + harness, text=True,
                         capture_output=True, check=True, timeout=10)
    assert json.loads(run.stdout) == sorted(SECTIONS)
