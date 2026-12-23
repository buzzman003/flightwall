"""Exercise the real Companion renderer with synthetic airport reports."""
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="Browser tests require Node")
def test_airport_report_unknown_states_revision_chart_and_manual_mail():
    folder = Path(__file__).resolve().parents[1]/"assets"/"onboarding"
    source = (folder/"family.js").read_text("utf-8")
    assert "drawFlightReport(next.flightReport)" in source
    assert 'id="flightReport" hidden' in (folder/"family.html").read_text("utf-8")
    display = source[source.index("function routeDiagram("):source.index("function draw(next)")]
    checks = r"""
const assert=require('node:assert/strict');
const node=(tag,text='')=>({tag,text,children:[],attrs:{},classList:{toggle(){}},
  append(...items){this.children.push(...items);},
  setAttribute(k,v){this.attrs[k]=v;},replaceChildren(){this.children=[];}});
const document={createElementNS:(uri,tag)=>node(tag)};
const control=(text,click)=>({...node('button',text),click});
const ids={}, $=id=>ids[id]??=node('div'), at=iso=>iso;
const window={location:{href:'private'}};
const airport={code:'ATL',role:'departure',state:'ready',radio:{status:'none',
  ground:0,tower:0,calls_24h:0,checked_at:'15:00'},atis:{letter:'Z',unverified:true,weather:'DO NOT SHOW'}};
const current={number:'DL123',start:'16:00',airports:[airport,
  {...airport,role:'arrival',code:'JFK',atis:{letter:'G',issued_at:'14:55',weather:'10 SM'}}],
  plan:{kind:'filed',version:2,at:'15:03',summary:'Added ABC',changed:true,
    points:[[20,179],[22,-179]],previous:[[20,179],[20,-179]]}};
const past=[{origin:'LAX',destination:'SEA',landed_at:'13:30',number:'DL111',tracking_gaps:true,
  radio_matches:2,broadcastify_bookmarks:1,block_minutes:null}];
drawFlightReport({current,past});
assert.equal(window.location.href,'private');
assert.match($('radioHeadline').textContent,/Airframes.*No ground or tower feeds.*ATL & JFK/);
const content=JSON.stringify($('reportBody'));
assert.match(content,/D-ATIS G/);
assert.match(content,/10 SM/);
assert.match(content,/couldn’t be verified/);
assert.doesNotMatch(content,/DO NOT SHOW|NaN|Infinity/);
assert.match(content,/Gate arrival unconfirmed/);
assert.match(content,/2 matched captions/);
assert.match(content,/Broadcastify calls are separate/);
assert.match(content,/Broadcastify · 1 saved match/);
assert.match(content,/Route changed/);
assert.equal(content.match(/polyline/g).length,2);
$('reportBody').children.find(c=>c.tag==='button').click();
const mail=decodeURIComponent(window.location.href);
assert.match(mail,/^mailto:\?subject=/);
assert.match(mail,/ATL.*JFK/);
assert.doesNotMatch(mail,/DL123|DL111|ABC|10 SM|DO NOT SHOW/);
current.airports=[{code:'SEA',state:'unknown',role:'arrival'}];
drawFlightReport({current,past:[]});
assert.match($('radioHeadline').textContent,/uncertain/);
assert.doesNotMatch(JSON.stringify($('reportBody')),/offline|13:30/);
drawFlightReport(null);
assert.equal($('flightReport').hidden,true);
assert.equal($('reportBody').children.length,0);
assert.equal($('radioHeadline').textContent,'');
"""
    subprocess.run(["node", "-"], input=display+checks, encoding="utf-8", check=True, timeout=10)


def test_only_current_live_scene_gets_brief_labels():
    from flightwall.display import entry_render_state
    from flightwall.flight_scene_data import flight_scene
    from test_taxi_display import NOW, tracked

    status = tracked("taxi_out")
    status["operating_brief"] = dict(origin=dict(status="none", letter="X"),
                                     destination=dict(status="live", letter="G"), revision=2)
    status["config"]["guest_mode"] = False
    state = entry_render_state(status, status["config"], {"view":"flight_scene"}, NOW)
    scene = flight_scene(state, NOW, status["config"])
    assert scene["brief_label"] == scene["origin"]+"  /  NO GROUND OR TOWER FEED  /  D-ATIS X  /  PLAN REV 2"
    guest = flight_scene(state, NOW, dict(status["config"], guest_mode=True))
    assert "brief_label" not in (guest or {})
    assert entry_render_state(status, status["config"], {"view":"weather"}, NOW)["operating_brief"] is None
