"""Manual step instructions: ${step.key} references are filled in and links are clickable."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from api_chain_runner.runner import ChainRunner
from api_chain_runner.ui import server
from tests.ui_source import flow_js_text
from tests.tables import rows_as_one_test

ROOT = Path(__file__).resolve().parents[1] / "api_chain_runner/ui"
FLOW_JS = flow_js_text()

CHAIN = """
chain:
  - name: create-lead
    url: http://example.test/lead
    method: POST
  - name: check
    manual: true
    instruction: |
      Hello ${create-lead.leadId}, open https://example.test/lead/${create-lead.leadId}/docs.
      Also ${missing-step.token} and ${create-lead.nope}.
"""


class FakeResponse:
    status_code = 200
    headers: dict = {}
    text = "{}"

    def json(self):
        return {"leadId": 4242, "meta": {"a": 1}}


@pytest.fixture
def runner(tmp_path):
    flow = tmp_path / "flow.yaml"
    flow.write_text(CHAIN, encoding="utf-8")
    r = ChainRunner(str(flow))
    r.store.save("create-lead", {"leadId": 4242, "meta": {"a": 1}, "name": "Asha"})
    return r


# ── core ───────────────────────────────────────────────────────────────────────

def test_resolve_text_fills_known_references(runner):
    text, unresolved = runner.resolve_text("Hello ${create-lead.leadId} / ${create-lead.name}!")
    assert text == "Hello 4242 / Asha!" and unresolved == []


def test_unresolved_references_stay_as_written_and_are_reported(runner):
    text, unresolved = runner.resolve_text("a ${missing.x} b ${create-lead.nope} c")
    assert text == "a ${missing.x} b ${create-lead.nope} c"
    assert unresolved == ["missing.x", "create-lead.nope"]


def test_structured_values_are_rendered_as_json_and_plain_text_is_untouched(runner):
    assert runner.resolve_text("m=${create-lead.meta}")[0] == 'm={"a": 1}'
    assert runner.resolve_text("no refs here $ {x}")[0] == "no refs here $ {x}"
    assert runner.resolve_text("")[0] == ""


def test_cli_box_shows_resolved_text_and_keeps_long_links_whole(runner, monkeypatch, capsys):
    step = runner.steps[1]
    monkeypatch.setattr("builtins.input", lambda prompt="": "")
    runner._handle_manual_step(2, 2, step)
    out = capsys.readouterr().out
    assert "Hello 4242" in out
    assert "https://example.test/lead/4242/docs." in out        # not cut at the box width
    for needle in ("not filled in yet", "missing-step.token", "create-lead.nope"):  # the note wraps across lines
        assert needle in out


# ── web UI run ─────────────────────────────────────────────────────────────────

def _wait(client, run_id, pred, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client.get(f"/api/run/{run_id}").get_json()
        if pred(data):
            return data
        time.sleep(0.01)
    raise AssertionError(data)


def test_ui_run_shows_the_resolved_instruction_and_lists_unresolved(tmp_path, monkeypatch):
    (tmp_path / "flow.yaml").write_text(CHAIN, encoding="utf-8")
    monkeypatch.setattr(server, "_flow_dir", str(tmp_path))
    monkeypatch.setattr("api_chain_runner.executor.requests.request", lambda **kw: FakeResponse())
    client = server.app.test_client()
    run_id = client.post("/api/run", json={"flow_path": "flow.yaml"}).get_json()["run_id"]
    waiting = _wait(client, run_id, lambda d: d.get("waiting_manual"))
    assert "Hello 4242, open https://example.test/lead/4242/docs." in waiting["manual_instruction"]
    assert waiting["manual_unresolved"] == ["missing-step.token", "create-lead.nope"]
    client.post(f"/api/run/{run_id}/manual-done", json={"seq": waiting["manual_seq"]})
    done = _wait(client, run_id, lambda d: d["status"] != "running")
    assert done["manual_instruction"] == "" and done["manual_unresolved"] == []


def test_instruction_is_saved_raw_so_references_resolve_at_run_time(tmp_path, monkeypatch):
    (tmp_path / "flow.yaml").write_text(CHAIN, encoding="utf-8")
    monkeypatch.setattr(server, "_flow_dir", str(tmp_path))
    client = server.app.test_client()
    res = client.post("/api/flow/flow.yaml/step/1", json={"updates": {"instruction": "Hi ${create-lead.leadId}"}})
    assert res.status_code == 200
    assert "Hi ${create-lead.leadId}" in (tmp_path / "flow.yaml").read_text(encoding="utf-8")


# ── links in the popup ─────────────────────────────────────────────────────────

def test_popup_builds_safe_links():
    assert "function splitLinks(text)" in FLOW_JS
    assert 'a.rel = "noopener noreferrer"' in FLOW_JS and 'a.target = "_blank"' in FLOW_JS
    assert "manual_unresolved" in FLOW_JS


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@rows_as_one_test(
    "text, expected",
    [
        ("Go to https://a.example/x now", [("Go to ", None), ("https://a.example/x", "link"), (" now", None)]),
        ("See https://a.example/x.", [("See ", None), ("https://a.example/x", "link"), (".", None)]),
        ("(https://a.example/x)", [("(", None), ("https://a.example/x", "link"), (")", None)]),
        ("https://en.wikipedia.org/wiki/Foo_(bar)", [("https://en.wikipedia.org/wiki/Foo_(bar)", "link")]),
        ("https://a.example/?q=1&r=2, then http://b.example;", [("https://a.example/?q=1&r=2", "link"), (", then ", None), ("http://b.example", "link"), (";", None)]),
        ("no links, javascript:alert(1) and ftp://x", [("no links, javascript:alert(1) and ftp://x", None)]),
        ("just https:// alone", [("just https:// alone", None)]),
        ("", [("", None)]),
    ],
)
def test_split_links_behaviour(text, expected):
    start = FLOW_JS.index("function splitLinks(text)")
    end = FLOW_JS.index("function showManualOverlay", start)
    script = FLOW_JS[start:end] + "\nconsole.log(JSON.stringify(splitLinks(JSON.parse(process.argv[1]))));"
    out = subprocess.run(["node", "-e", script, json.dumps(text)], capture_output=True, text=True, check=True).stdout
    got = [(p["text"], "link" if p.get("href") else None) for p in json.loads(out)]
    assert got == expected
