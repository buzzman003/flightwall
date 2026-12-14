"""The family page may explain inspiration but cannot read or alter its settings."""
from pathlib import Path
import shutil
import subprocess

import pytest

from test_family_companion import join, phone
from test_onboarding import Handler


def test_inspiration_invitation_only_for_lisa_before_enabling(phone):
    phone.runtime.config.update({"inspiration_enabled": False, "inspiration_topics": "secret-example"})
    join(phone, "chris")
    assert not phone("state").value().get("inspirationOffer")
    join(phone, "lisa", device="tablet")
    assert phone("state").value()["inspirationOffer"] is True
    phone.runtime.config.update({"inspiration_enabled": True})
    state = phone("state").value()
    assert not state.get("inspirationOffer")
    assert "secret-example" not in str(state)
    script = Handler()
    assert phone.router.handle(script, "GET", "/companion/inspiration-nudge.js")
    assert script.status == 200
    assert b"showInspirationNudge" in script.wfile.getvalue()


@pytest.mark.skipif(not shutil.which("node"), reason="Optional browser behavior check requires Node")
def test_invitation_refresh_dismissal_and_signout():
    source = Path(__file__).resolve().parents[1] / "assets/onboarding/inspiration-nudge.js"
    # No browser secrets, network, or real DOM required for these interactions.
    subprocess.run([shutil.which("node"), "-", str(source)], check=True, timeout=10, text=True, input=r"""
const assert = require('node:assert/strict');
const script = require('node:fs').readFileSync(process.argv[2], 'utf8');
const storage = new Map();
const home = {prepend(card) { assert(!this.card); this.card = card; }};
const document = {
  getElementById(id) { assert.equal(id, 'home'); return home; },
  createElement(tag) { return {tag, children: [], append(...items) { this.children.push(...items); },
    remove() { assert.equal(home.card, this); delete home.card; }}; },
};
function load(localStorage) {
  const window = {localStorage};
  require('node:vm').runInNewContext(script, {window, document});
  return window.showInspirationNudge;
}
const accessible = {getItem: storage.get.bind(storage), setItem: storage.set.bind(storage)};
const draw = load(accessible);
draw('chris', true);
draw('lisa', false);
draw('lisa', 'yes');
assert(!home.card);
draw('lisa', true);
const original = home.card;
assert(original);
draw('lisa', true);
assert.equal(original, home.card);
draw(null);
assert(!home.card);
for (const refresh of [load(undefined), draw]) {
  refresh('lisa', true);
  const button = home.card.children.flatMap(el => el.children).find(el => el.tag === 'button');
  button.onclick();
  refresh('lisa', true);
  assert(!home.card);
}
load(accessible)('lisa', true);
assert(!home.card);
assert.deepEqual([...storage.values()], ['hidden']);
""")
