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
