"""Check that native camera selections stay with the intended paired browser."""
from html.parser import HTMLParser
from pathlib import Path
import shutil
import subprocess

import pytest


ASSETS = Path(__file__).resolve().parents[1] / "assets" / "onboarding"


class Controls(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = {}
        self.links = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if "id" in values:
            assert values["id"] not in self.ids
            self.ids[values["id"]] = (tag, values)
        if tag == "a":
            self.links.append(values.get("href"))


def test_camera_inputs_are_separate_from_calls_and_files():
    page = Controls()
    page.feed((ASSETS / "family.html").read_text("utf-8"))
    assert [key for key in page.ids if key in ("familyMedia", "family-notes", "share-tv")] == [
        "share-tv", "familyMedia", "family-notes"]
    assert page.ids["familyMedia"][0] == "details"
    assert {"#familyMedia", "#share-tv"} <= set(page.links)
    for prefix in ("share", "album"):
        for kind, mime in (("Photo", "image/*"), ("Video", "video/*")):
            tag, attrs = page.ids[prefix + kind + "Input"]
            assert tag == "input" and attrs["type"] == "file"
            assert attrs["accept"] == mime and attrs["capture"] == "environment"
            assert "multiple" not in attrs
        files = page.ids[prefix + "FilesInput"][1]
        assert not ({"capture", "accept"} & files.keys())
        assert ("multiple" in files) == (prefix == "album")


@pytest.mark.skipif(not shutil.which("node"), reason="Browser interaction tests use Node")
def test_disconnect_requires_explicit_confirmation():
    controls = Controls()
    controls.feed((ASSETS / "family.html").read_text("utf-8"))
    assert "autofocus" in controls.ids["stayConnected"][1]
    assert controls.ids["disconnectPrompt"][0] == "dialog"
    script = (ASSETS / "family.js").read_text("utf-8")
    handlers = script.split("$('logout').onclick", 1)[1].split("$('refresh').onclick", 1)[0]
    checks = """
const assert=require('node:assert/strict');
const nodes={}, $=id=>nodes[id]??={showModal(){this.open=true},close(){this.open=false}};
let sent=0, cleared=0;
const api=async path=>{assert.equal(path,'logout');sent++}, clearPage=()=>cleared++, tell=()=>{};
$('logout').onclick""" + handlers + """
(async()=>{
  $('logout').onclick();
  assert.equal($('disconnectPrompt').open,true);
  $('stayConnected').onclick();
  await $('disconnectNow').onclick();
  assert.equal(sent,0);
  assert.equal(cleared,0);
  $('logout').onclick();
  await Promise.all([$('disconnectNow').onclick(),$('disconnectNow').onclick()]);
  assert.equal(sent,1);
  assert.equal(cleared,1);
  assert.equal($('logout').disabled,false);
})().catch(e=>{console.error(e);process.exitCode=1;});
"""
    subprocess.run(["node", "-"], input=checks.encode("utf8"), check=True, timeout=15)


@pytest.mark.skipif(not shutil.which("node"), reason="Picker interaction tests use Node")
def test_cancel_reselect_logout_and_session_change():
    script = (ASSETS / "family.js").read_text("utf-8")
    picker = script[script.index("function mediaPicker("):script.index("function clearPage(")]
    checks = """
const assert=require('node:assert/strict');
const data={}, nodes={}, $=id=>nodes[id]??={click(){this.opened=true;}};
let session=1;
for(const prefix of ['share','album']) {
  const received=[];
  const controls=mediaPicker(prefix,{}, {},files=>received.push(files));
  const button=$(prefix+'TakePhoto'), input=$(prefix+'PhotoInput');
  button.onclick();
  input.files=[]; input.onchange();
  assert.deepEqual(received,[]);
  input.files=['photo.jpg']; input.value='photo.jpg'; input.onchange();
  assert.equal(input.value,'');
  button.onclick(); input.onchange();
  assert.deepEqual(received,[['photo.jpg'],['photo.jpg']]);
  button.onclick(); session++; input.onchange();
  assert.equal(received.length,2);
  controls.disable(true);
  assert.ok(button.disabled && $(prefix+'RecordVideo').disabled && $(prefix+'Browse').disabled);
  controls.reset();
  assert.equal(input.onchange,null);
}
"""
    subprocess.run(["node", "-"], input=picker + checks, encoding="utf-8", check=True, timeout=10)


@pytest.mark.skipif(not shutil.which("node"), reason="Companion controls use Node")
def test_camera_panel_actions():
    page = Controls()
    page.feed((ASSETS / "family.html").read_text("utf-8"))
    assert page.ids["cameraPanel"][0] == "details"
    assert page.ids["cameraResume"][1]["type"] == "date"
    script = (ASSETS / "family.js").read_text("utf-8")
    panel = script[script.index("function drawCameras("):script.index("let buzzNotice;")]
    checks = """
const assert=require('node:assert/strict'), nodes={}, sent=[];
const data={tomorrow:'2026-02-10'},session=1,dayName=d=>d,newId=()=>'test';
const $=k=>nodes[k]??={reportValidity:()=>true};
const latest='2026-03-12';
async function api(endpoint,p) {
  assert.equal(endpoint,'apply');
  assert.equal(p.confirm,true);
  sent.push(p.action);
  return {resume:p.resume,latest,scope:p.resume?(p.action==='family_hours'?'all':'camera'):null};
}
(async()=>{
""" + panel + """
drawCameras({resume:null,latest},true);
assert.equal($('cameraResume').value,data.tomorrow);
$('cameraResume').value='2026-02-16';
await $('cameraSave').onclick();
assert.equal($('cameraReset').hidden,false);
assert.match($('cameraSchedule').textContent,/2026-02-16/);
await $('cameraShow').onclick();
assert.equal(data.cameraRotation.resume,'2026-02-16');
await $('cameraReset').onclick();
assert.equal(data.cameraRotation.resume,null);
assert.deepEqual(sent,['family_hours','watch_camera','family_hours']);
$('familyScope').value='camera';
await $('cameraSave').onclick();
assert.equal(sent.at(-1),'camera_rotation');
assert.match($('cameraSchedule').textContent,/Cameras only/);
})().catch(e=>{console.error(e);process.exitCode=1;});
"""
    subprocess.run(["node", "-"], input=checks.encode("utf8"), check=True, timeout=15)
