"""Manual steps can ask for values (e.g. an OTP) that later steps read as ${step.key}."""
from __future__ import annotations

import time
from pathlib import Path

import pytest
import yaml

from api_chain_runner.models import ConfigurationError, normalize_manual_inputs
from api_chain_runner.runner import ChainRunner
from api_chain_runner.ui import server
from tests.ui_source import flow_js_text
from tests.tables import rows_as_one_test

ROOT = Path(__file__).resolve().parents[1] / "api_chain_runner/ui"
FLOW_JS = flow_js_text()

CHAIN = """
chain:
  - name: send-otp
    url: http://example.test/otp
    method: POST
  - name: enter-otp
    manual: true
    instruction: Type the OTP you received by SMS
    inputs:
      - otp
      - key: pin
        label: Account PIN
        secret: true
        required: false
        default: "0000"
  - name: verify
    url: http://example.test/verify?otp=${enter-otp.otp}
    method: POST
    headers:
      X-Pin: "${enter-otp.pin}"
    payload:
      otp: "${enter-otp.otp}"
"""


# ── model ──────────────────────────────────────────────────────────────────────

def test_inputs_accept_names_and_mappings_and_fill_defaults():
    out = normalize_manual_inputs(["otp", {"key": "pin", "label": "PIN", "secret": True, "required": False, "default": 1234}])
    assert out[0] == {"key": "otp", "label": "otp", "secret": False, "required": True, "default": ""}
    assert out[1] == {"key": "pin", "label": "PIN", "secret": True, "required": False, "default": "1234"}
    assert normalize_manual_inputs(None) is None


@rows_as_one_test(
    "raw",
    [[], "otp", [5], [{"label": "x"}], ["a.b"], ["has space"], ["otp", "otp"], [{"key": "a", "secret": "yes"}], [{"key": "a", "label": 3}]],
)
def test_invalid_inputs_are_rejected(raw):
    with pytest.raises(ConfigurationError):
        normalize_manual_inputs(raw, "step")


def test_loader_parses_manual_inputs_and_rejects_them_on_api_steps(tmp_path):
    flow = tmp_path / "flow.yaml"
    flow.write_text(CHAIN, encoding="utf-8")
    steps = ChainRunner(str(flow)).steps
    assert [i["key"] for i in steps[1].inputs] == ["otp", "pin"] and steps[0].inputs is None

    bad = tmp_path / "bad.yaml"
    bad.write_text("chain:\n  - name: a\n    url: http://x\n    method: GET\n    inputs: [otp]\n", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="only supported on manual steps"):
        ChainRunner(str(bad))


# ── CLI ────────────────────────────────────────────────────────────────────────

def test_cli_prompts_store_values_and_later_steps_can_reference_them(tmp_path, monkeypatch):
    flow = tmp_path / "flow.yaml"
    flow.write_text(CHAIN, encoding="utf-8")
    runner = ChainRunner(str(flow))
    answers = iter(["", "  123456  "])  # first empty answer is re-asked for the required OTP
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr("getpass.getpass", lambda prompt="": "")  # PIN left empty -> default
    values = runner._prompt_manual_inputs(runner.steps[1])
    assert values == {"otp": "123456", "pin": "0000"}
    runner.store.save("enter-otp", values)
    assert runner.resolver.resolve("?otp=${enter-otp.otp}&p=${enter-otp.pin}") == "?otp=123456&p=0000"


# ── web UI run ─────────────────────────────────────────────────────────────────

class FakeResponse:
    status_code = 200
    headers: dict = {}
    text = "{}"

    def json(self):
        return {"ok": True}


@pytest.fixture
def client(tmp_path, monkeypatch):
    (tmp_path / "flow.yaml").write_text(CHAIN, encoding="utf-8")
    monkeypatch.setattr(server, "_flow_dir", str(tmp_path))
    server._flow_stores.clear()
    return server.app.test_client(), tmp_path


@pytest.fixture
def sent(monkeypatch):
    calls = []
    monkeypatch.setattr("api_chain_runner.executor.requests.request", lambda **kw: (calls.append(kw), FakeResponse())[1])
    return calls


def _wait(client, run_id, pred, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client.get(f"/api/run/{run_id}").get_json()
        if pred(data):
            return data
        time.sleep(0.01)
    raise AssertionError(data)


def test_ui_run_asks_for_inputs_and_the_next_step_uses_them(client, sent):
    c, _ = client
    run_id = c.post("/api/run", json={"flow_path": "flow.yaml"}).get_json()["run_id"]
    waiting = _wait(c, run_id, lambda d: d.get("waiting_manual"))
    assert [f["key"] for f in waiting["manual_inputs"]] == ["otp", "pin"]
    assert waiting["manual_inputs"][1]["secret"] is True

    # A required value is missing: nothing happens and the step keeps waiting.
    missing = c.post(f"/api/run/{run_id}/manual-done", json={"seq": waiting["manual_seq"], "values": {"otp": "  "}})
    assert missing.status_code == 400 and missing.get_json()["missing"] == ["otp"]
    assert c.get(f"/api/run/{run_id}").get_json()["waiting_manual"] is True
    assert c.post(f"/api/run/{run_id}/manual-done", json={"seq": waiting["manual_seq"]}).status_code == 400

    ok = c.post(f"/api/run/{run_id}/manual-done", json={"seq": waiting["manual_seq"], "values": {"otp": " 482913 "}})
    assert ok.status_code == 200
    done = _wait(c, run_id, lambda d: d["status"] != "running")
    assert done["status"] == "completed"

    verify = sent[-1]
    assert verify["url"] == "http://example.test/verify?otp=482913"          # trimmed
    assert verify["headers"] == {"X-Pin": "0000"}                              # default for the optional PIN
    assert verify["json"] == {"otp": "482913"}
    assert "482913" not in str(done)                                           # values never come back in run status


def test_secret_values_are_kept_exactly_and_never_logged_in_status(client, sent):
    c, _ = client
    run_id = c.post("/api/run", json={"flow_path": "flow.yaml"}).get_json()["run_id"]
    waiting = _wait(c, run_id, lambda d: d.get("waiting_manual"))
    res = c.post(f"/api/run/{run_id}/manual-done",
                 json={"seq": waiting["manual_seq"], "values": {"otp": "1", "pin": " 9 9 "}})
    assert res.status_code == 200
    done = _wait(c, run_id, lambda d: d["status"] != "running")
    assert sent[-1]["headers"] == {"X-Pin": " 9 9 "}
    assert " 9 9 " not in str(done)


def test_manual_step_without_inputs_still_continues_on_a_plain_click(tmp_path, monkeypatch, sent):
    (tmp_path / "flow.yaml").write_text(
        "chain:\n  - name: wait\n    manual: true\n    instruction: do it\n  - name: after\n    url: http://example.test/a\n    method: GET\n",
        encoding="utf-8")
    monkeypatch.setattr(server, "_flow_dir", str(tmp_path))
    c = server.app.test_client()
    run_id = c.post("/api/run", json={"flow_path": "flow.yaml"}).get_json()["run_id"]
    waiting = _wait(c, run_id, lambda d: d.get("waiting_manual"))
    assert waiting["manual_inputs"] == []
    assert c.post(f"/api/run/{run_id}/manual-done", json={"seq": waiting["manual_seq"]}).status_code == 200
    assert _wait(c, run_id, lambda d: d["status"] != "running")["status"] == "completed"


# ── editing steps from the UI ──────────────────────────────────────────────────

def test_add_manual_step_with_inputs_stores_the_compact_form(client):
    c, tmp = client
    res = c.post("/api/flow/flow.yaml/step", json={"position": 0, "step": {
        "name": "ask", "manual": True, "instruction": "Enter it",
        "inputs": [{"key": "otp"}, {"key": "pin", "label": "PIN", "secret": True}],
    }})
    assert res.status_code == 200
    stored = yaml.safe_load((tmp / "flow.yaml").read_text(encoding="utf-8"))["chain"][0]
    assert stored["inputs"] == ["otp", {"key": "pin", "label": "PIN", "secret": True}]
    assert ChainRunner(str(tmp / "flow.yaml")).steps[0].inputs[1]["secret"] is True


@pytest.mark.parametrize(
    "step",
    [
        {"name": "a", "manual": True, "instruction": "x", "inputs": [{"key": "bad.key"}]},
        {"name": "a", "manual": True, "instruction": "x", "inputs": ["otp", "otp"]},
        {"name": "a", "url": "http://x", "method": "GET", "inputs": ["otp"]},
    ],
)
def test_invalid_inputs_are_not_written(client, step):
    c, tmp = client
    before = (tmp / "flow.yaml").read_text(encoding="utf-8")
    assert c.post("/api/flow/flow.yaml/step", json={"step": step}).status_code == 400
    assert (tmp / "flow.yaml").read_text(encoding="utf-8") == before


def test_update_can_change_and_clear_inputs(client):
    c, tmp = client
    res = c.post("/api/flow/flow.yaml/step/1", json={"updates": {"inputs": [{"key": "code", "secret": True}]}})
    assert res.status_code == 200
    assert yaml.safe_load((tmp / "flow.yaml").read_text(encoding="utf-8"))["chain"][1]["inputs"] == [{"key": "code", "secret": True}]
    assert c.post("/api/flow/flow.yaml/step/1", json={"updates": {"inputs": None}}).status_code == 200
    assert "inputs" not in yaml.safe_load((tmp / "flow.yaml").read_text(encoding="utf-8"))["chain"][1]
    assert c.post("/api/flow/flow.yaml/step/1", json={"updates": {"inputs": ["a b"]}}).status_code == 400
    # inputs on an API step are refused too
    assert c.post("/api/flow/flow.yaml/step/0", json={"updates": {"inputs": ["otp"]}}).status_code == 400


def test_parsed_chain_exposes_inputs_to_the_drawer(client):
    c, _ = client
    steps = c.get("/api/flow/flow.yaml").get_json()["steps"]
    assert steps[1]["inputs"][0] == "otp"


def test_ui_wiring():
    assert "buildInputsEditor" in FLOW_JS and "updates.inputs" in FLOW_JS
    assert "manual-input" in FLOW_JS and "values })" in FLOW_JS


def test_every_drawer_wiring_function_is_actually_called():
    """A wire*() helper that is defined but never called leaves its buttons dead (this happened to the Inputs editor)."""
    import re

    defined = set(re.findall(r"function (wire[A-Za-z]+)\(", FLOW_JS))
    assert "wireInputsEditor" in defined
    for name in defined:
        calls = re.findall(rf"(?<!function ){name}\(\)", FLOW_JS)
        assert calls, f"{name}() is defined but never called"


def test_drawer_inputs_editor_keeps_required_and_default():
    """Saving a step from the drawer must not drop `required: false` or `default` from the YAML."""
    for needle in ('class="inputs-required-box"', 'inputs-default', "item.required = false", "item.default = def"):
        assert needle in FLOW_JS, needle
    assert "wireInputsEditor();" in FLOW_JS
