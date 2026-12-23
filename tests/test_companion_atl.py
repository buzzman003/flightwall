"""Exercise the companion's ATL listening control without accessing a radio feed."""
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="Optional browser test requires Node")
def test_atl_listening_is_manual_and_does_not_send_flight_details():
    source = Path(__file__).resolve().parents[1] / "assets/onboarding/family.js"
    script = source.read_text("utf-8")
    draw = script[script.index("function drawBuzz("):script.index("function draw(next)")]
    harness = r"""
const assert = require('node:assert/strict');
const opens=[], children=[];
const window={open(...args){opens.push(args);}};
const fetch=()=>assert.fail('External feed requested during display');
const details={replaceChildren(){children.length=0;},append(...els){children.push(...els);}};
const $=id=>id==='flightDetails'?details:{};
const line=()=>{},node=(tag,text)=>({tag,text,append(el){this.credit=el;}}),control=(label,click)=>({label,click});
const flight={number:'DL1234',origin:'NAS',destination:'ATL',phase:'planned'};
for(const route of [flight,{...flight,origin:'ATL',destination:'VPS'}]){
  drawBuzz(route);
  assert.equal(children.length,7);
  assert.match(children[0].label,/Listen at ATL/);
  assert.match(children[1].text,/receiver is online/);
  assert.equal(children.at(-1).credit.href,"https://airframes.io/");
  assert.deepEqual(opens,[]);
  for(const code of [route.origin,route.destination]){
    children.find(el=>el.label==='LiveATC · '+code+' ↗').click();
    const station=({ATL:'KATL',NAS:'MYNN',VPS:'KVPS'})[code];
    assert.deepEqual(opens.pop(),['https://www.liveatc.net/search/?icao='+station,'_blank','noopener,noreferrer']);
  }
  children[0].click();
  assert.deepEqual(opens.pop(),['https://atc.airframes.io/airports/katl/','_blank','noopener,noreferrer']);
}
for(const route of [{...flight,destination:'MIA',next_destination:'ATL'}, {...flight,number:'DAL 0123'}]){
  drawBuzz(route);
  const radio=children.find(el=>el.label?.includes('Airframes ATC'));
  assert.match(radio.label,/DAL123/);
  assert.deepEqual(opens,[]);
  radio.click();
  assert.deepEqual(opens.pop(),['https://atc.airframes.io/','_blank','noopener,noreferrer']);
}
for(const route of [{...flight,origin:'ZZZ',destination:'MIA',number:'AA1234'},null]){
  drawBuzz(route);
  assert(!children.some(el=>el.click));
  assert.deepEqual(opens,[]);
}
"""
    subprocess.run(["node", "-"], input=draw + harness, encoding="utf-8", check=True, timeout=10)
