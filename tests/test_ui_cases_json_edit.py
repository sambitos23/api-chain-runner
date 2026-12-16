"""Test cases page: the Changes tab can be edited as one JSON document, and drag-picking keeps cells that scroll out of view."""
import json
import shutil
import subprocess
from pathlib import Path
import pytest

JS_PATH = Path(__file__).resolve().parents[1] / "api_chain_runner/ui/static/cases_page.js"
JS = JS_PATH.read_text(encoding="utf-8")


def test_changes_tab_has_an_edit_as_json_toggle():
    assert 'id="tc-json-toggle"' in JS and "Edit as JSON" in JS
    assert "function changesFromJson(" in JS and "function effectiveRequest(" in JS
    css = (JS_PATH.parent / "style.css").read_text(encoding="utf-8")
    assert ".tc-json-edit" in css and ".tc-json-status" in css


def test_json_toggle_choice_is_stored_in_the_browser():
    assert 'localStorage.getItem(JSON_MODE_KEY) === "1"' in JS
    assert "localStorage.setItem(JSON_MODE_KEY," in JS and "setJsonMode(e.target.checked)" in JS
    assert "jsonMode = e.target.checked" not in JS      # every change goes through setJsonMode


def test_drag_pick_anchors_the_box_in_table_coordinates():
    # The box corner is stored relative to the scrolling table, so cells scrolled out of view stay picked.
    assert "start = toContent(clampTo(press, visible()))" in JS
    assert 'wrap.addEventListener("scroll", update)' in JS


def _slice(a, b):
    i = JS.index(a)
    return JS[i:JS.index(b, i)]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_json_edits_become_exact_per_field_changes_and_round_trip():
    code = ('const KINDS = ["query","payload","files","headers"];\n'
            + _slice("const decode =", "const isSetup") + _slice("function display(", "function parseStatus")
            + _slice("const isObj =", "function requestJsonHtml"))
    script = code + """
const step = { name: "s", url: "http://x/a?id=1&name=bob", payload: { owner: { name: "Jane", age: 30 }, tags: ["a", "b"] }, headers: { A: "1" }, files: { f: "x.xml" } };
const steps = [step];
const r = { changes: {}, exact: {} };
const base = effectiveRequest(r, step);
const same = changesFromJson(step, JSON.stringify(base));
const edit = JSON.parse(JSON.stringify(base));
edit.payload.owner.age = "31"; edit.payload.owner.name = ""; edit.payload.tags.push("c"); edit.query.id = 9; edit.headers.A = "2";
const res = changesFromJson(step, JSON.stringify(edit));
r.changes.s = res.cells; Object.assign(r.exact, res.exact);
const rm = JSON.parse(JSON.stringify(base)); delete rm.payload.owner.age;
const errors = ['{', '[]', '{"zzz":{}}', '{"query":{"nope":1}}', '{"payload":[]}', '{"payload":{"a.b":1}}'].map(t => { try { changesFromJson(step, t); return null; } catch (e) { return e.message; } });
console.log(JSON.stringify({
  unchanged: Object.keys(same.cells).length,
  cells: res.cells,
  roundTrip: deepEqual(effectiveRequest(r, step), edit),
  ageType: typeof effectiveRequest(r, step).payload.owner.age,
  removed: changesFromJson(step, JSON.stringify(rm)).removed,
  allRejected: errors.every(Boolean),
}));
"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert got["unchanged"] == 0
    assert got["cells"] == {"query:id": "9", "headers:A": "2", "payload:owner.name": '""', "payload:owner.age": "31",
                            "payload:tags": '["a","b","c"]'}
    assert got["roundTrip"] and got["ageType"] == "string"      # "31" typed as text stays text
    assert got["removed"] == ["payload.owner.age"]
    assert got["allRejected"]
