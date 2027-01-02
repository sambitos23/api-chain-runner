"""Tests for browser steps (Playwright) and `acr record` codegen-to-YAML conversion."""

from __future__ import annotations

import sys
import types

import pytest
import yaml

from api_chain_runner.browser import execute_browser_step
from api_chain_runner.models import ConfigurationError, StepDefinition
from api_chain_runner.recorder import build_recorded_step, codegen_to_actions
from api_chain_runner.resolver import ReferenceResolver
from api_chain_runner.runner import ChainRunner
from api_chain_runner.store import ResponseStore
from api_chain_runner.ui import server


def test_browser_step_validation_and_yaml_loading(tmp_path):
    flow = tmp_path / "browser.yaml"
    flow.write_text(yaml.safe_dump({
        "chain": [
            {
                "name": "complete_consent",
                "type": "browser",
                "url": "https://example.com/consent",
                "headless": False,
                "storage_state": ".auth/state.json",
                "fallback_to_manual": True,
                "actions": [
                    {"fill": {"selector": "#mobile", "value": "9999999999"}},
                    {"click": "button[type='submit']"},
                    {"wait_for": {"url_contains": "/done", "timeout": 15}},
                ],
                "extract": {
                    "ref_id": {"from": "text", "selector": ".ref-id"},
                    "final_url": {"from": "url"},
                },
            }
        ]
    }))
    runner = ChainRunner(str(flow))
    assert len(runner.steps) == 1
    step = runner.steps[0]
    assert step.browser is True
    assert step.method == "BROWSER"
    assert step.browser_headless is False
    assert step.fallback_to_manual is True
    assert len(step.browser_actions) == 3
    assert step.browser_extract["ref_id"]["from"] == "text"


def test_browser_step_rejects_invalid_action_or_missing_url():
    bad_url = StepDefinition(name="b1", url="", method="BROWSER", headers={}, browser=True)
    with pytest.raises(ConfigurationError, match="url"):
        bad_url.validate()

    bad_act = StepDefinition(
        name="b2", url="https://x", method="BROWSER", headers={}, browser=True,
        browser_actions=[{"fly": "moon"}],
    )
    with pytest.raises(ConfigurationError, match="unsupported browser action"):
        bad_act.validate()


def test_execute_browser_step_with_mock_playwright(tmp_path, monkeypatch):
    events = []
    state_file = tmp_path / "auth" / "state.json"

    class FakeLocator:
        def __init__(self, sel):
            self.sel = sel
            self.first = self

        def fill(self, value, timeout=None):
            events.append(("fill", self.sel, value))

        def click(self, timeout=None):
            events.append(("click", self.sel))

        def inner_text(self, timeout=None):
            return "  REF-42  "

        def input_value(self, timeout=None):
            return "val-1"

        def get_attribute(self, attr, timeout=None):
            return f"{attr}-v"

        def wait_for(self, state=None, timeout=None):
            events.append(("wait_for", self.sel, state))

    class FakePage:
        url = "https://example.com/done"

        def goto(self, url, wait_until=None, timeout=None):
            events.append(("goto", url))

        def locator(self, sel):
            return FakeLocator(sel)

        def title(self):
            return "Done Page"

        def close(self):
            pass

    class FakeContext:
        def new_page(self):
            return FakePage()

        def storage_state(self, path):
            with open(path, "w") as fh:
                fh.write("{}")

        def close(self):
            pass

    class FakeBrowser:
        def new_context(self, **kw):
            events.append(("new_context", kw))
            return FakeContext()

        def close(self):
            pass

    class FakePlaywrightCM:
        def __enter__(self):
            return types.SimpleNamespace(
                chromium=types.SimpleNamespace(launch=lambda headless=True: FakeBrowser())
            )

        def __exit__(self, *a):
            pass

    fake_sync_api = types.ModuleType("playwright.sync_api")
    fake_sync_api.sync_playwright = lambda: FakePlaywrightCM()
    fake_pw = types.ModuleType("playwright")
    fake_pw.sync_api = fake_sync_api
    monkeypatch.setitem(sys.modules, "playwright", fake_pw)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake_sync_api)

    store = ResponseStore()
    store.save("seed", {"id": "L-99"})
    resolver = ReferenceResolver(store)

    step = StepDefinition(
        name="ui_step",
        url="https://example.com/start/${seed.id}",
        method="BROWSER",
        headers={},
        browser=True,
        browser_storage_state=str(state_file),
        browser_actions=[
            {"fill": {"selector": "#lead", "value": "${seed.id}"}},
            {"click": "#go"},
            {"wait_for": {"selector": ".ok"}},
        ],
        browser_extract={
            "ref": {"from": "text", "selector": ".ref"},
            "title": {"from": "title"},
        },
    )
    res = execute_browser_step(step, resolver, store)
    assert res.success is True
    assert res.status_code == 200
    assert res.response_body == {"ref": "REF-42", "title": "Done Page", "url": "https://example.com/done"}
    assert store.get("ui_step", "ref") == "REF-42"
    assert state_file.is_file()
    assert ("goto", "https://example.com/start/L-99") in events
    assert ("fill", "#lead", "L-99") in events
    assert ("click", "#go") in events


def test_browser_step_fallback_to_manual_in_runner(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # the run writes its results file to the current folder
    flow = tmp_path / "fb.yaml"
    flow.write_text(yaml.safe_dump({
        "chain": [{
            "name": "dash",
            "type": "browser",
            "url": "https://example.com/dash",
            "fallback_to_manual": True,
            "instruction": "Do it manually",
        }]
    }))
    runner = ChainRunner(str(flow))
    monkeypatch.setattr("api_chain_runner.browser.execute_browser_step", lambda *a, **kw: types.SimpleNamespace(
        step_name="dash", status_code=-1, response_body="", duration_ms=10.0, success=False, error="timeout"
    ))
    called = []
    monkeypatch.setattr(runner, "_handle_manual_step", lambda idx, total, st: (
        called.append(st.name),
        types.SimpleNamespace(step_name=st.name, status_code=0, response_body={}, duration_ms=0.0, success=True, error=None),
    )[1])
    out = runner.run()
    assert called == ["dash"]
    assert out.passed == 1 and out.failed == 0


def test_codegen_to_actions_parses_playwright_script():
    py_script = """
from playwright.sync_api import sync_playwright

def run(playwright):
    browser = playwright.chromium.launch(headless=False)
    context = browser.new_context()
    page = context.new_page()
    page.goto("https://app.example.com/login")
    page.get_by_placeholder("Work email").fill("qa@example.com")
    page.get_by_label("Password").fill("s3cr3t")
    page.get_by_role("button", name="Sign in").click()
    page.locator("#role").select_option("admin")
    page.locator("#remember").check()
    page.locator("#otp").press("Enter")
    context.close()
    browser.close()
"""
    url, actions = codegen_to_actions(py_script)
    assert url == "https://app.example.com/login"
    assert actions == [
        {"fill": {"selector": 'internal:attr=[placeholder="Work email"i]', "value": "qa@example.com"}},
        {"fill": {"selector": 'internal:label="Password"i', "value": "s3cr3t"}},
        {"click": 'internal:role=button[name="Sign in"i]'},
        {"select": {"selector": "#role", "value": "admin"}},
        {"check": "#remember"},
        {"press": {"selector": "#otp", "key": "Enter"}},
    ]
    step = build_recorded_step("login", url, actions, storage_state=".auth/app.json")
    assert step["type"] == "browser" and step["storage_state"] == ".auth/app.json" and step["fallback_to_manual"] is True


def test_ui_flow_endpoint_serializes_browser_step(tmp_path, monkeypatch):
    flows = tmp_path / "flows"
    flows.mkdir()
    (flows / "demo.yaml").write_text(yaml.safe_dump({
        "chain": [{
            "name": "open_dash",
            "type": "browser",
            "url": "https://internal.test",
            "actions": [{"click": "#approve"}],
        }]
    }))
    monkeypatch.setattr(server, "_flow_dir", str(flows))
    server.app.config["TESTING"] = True
    c = server.app.test_client()
    data = c.get("/api/flow/demo.yaml").get_json()
    assert data["steps"][0]["method"] == "BROWSER"
    assert data["steps"][0]["browser"] is True
    assert data["steps"][0]["actions"] == [{"click": "#approve"}]


def test_ui_record_endpoint_and_button_presence(tmp_path, monkeypatch):
    flows = tmp_path / "flows"
    flows.mkdir()
    (flows / "demo.yaml").write_text(yaml.safe_dump({"chain": [{"name": "a", "url": "https://h", "method": "GET"}]}))
    monkeypatch.setattr(server, "_flow_dir", str(flows))
    server.app.config["TESTING"] = True
    c = server.app.test_client()

    assert "record-browser-btn" in c.get("/").get_data(as_text=True)
    assert "record_modal.js" in c.get("/flow/demo.yaml").get_data(as_text=True)

    # Guard rejects missing header
    assert c.post("/api/browser/record", json={"url": "https://example.com"}).status_code == 403
    # Rejects invalid URL
    bad = c.post("/api/browser/record", headers={"X-ACR-Request": "1"}, json={"url": "ftp://x"})
    assert bad.status_code == 400

    called = {}
    monkeypatch.setattr(
        "api_chain_runner.recorder.run_recorder",
        lambda url, **kw: (called.update({"url": url, **kw}), "chain: []")[1],
    )
    ok = c.post("/api/browser/record", headers={"X-ACR-Request": "1"}, json={
        "url": "https://app.example.com", "name": "login", "flow_path": "demo.yaml",
    })
    assert ok.status_code == 200
    assert ok.get_json()["path"] == "demo.yaml"
    assert called["url"] == "https://app.example.com"
    assert called["name"] == "login"


def _record(monkeypatch, out, script='page.get_by_label("Password").fill("hunter2")', **kw):
    from api_chain_runner import recorder

    def fake_codegen(cmd, **_):
        with open(cmd[cmd.index("-o") + 1], "w", encoding="utf-8") as fh:
            fh.write(script)

    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
    monkeypatch.setattr(recorder, "_ensure_chromium", lambda: None)
    monkeypatch.setattr(recorder.subprocess, "run", fake_codegen)
    return recorder.run_recorder("https://a.test/", name="login", out_path=str(out), **kw)


@pytest.mark.parametrize("original", [
    "# top\nchain:\n  - name: login   # inline\n    url: http://x\n",
    "chain:\n- name: a\n  url: http://x\n\n# about other\nother: 1\n",
    "chain: []\nother: 1\n",
    "chain:\n  - name: a\n    url: http://x",
])
def test_recording_appends_without_rewriting(tmp_path, monkeypatch, original):
    flow = tmp_path / "f.yaml"
    flow.write_text(original)
    _record(monkeypatch, flow)
    text = flow.read_text()
    for line in original.replace("chain: []", "chain:").splitlines():
        assert line in text
    doc = yaml.safe_load(text)
    assert doc["chain"][-1]["type"] == "browser"
    names = [s["name"] for s in doc["chain"]]
    assert len(names) == len(set(names))
    assert "hunter2" not in text and "_SECRET}" in text


@pytest.mark.parametrize("original", ["base: keep\n", "- a\n", "chain: [{name: a}]\n", "chain: [\n"])
def test_recording_leaves_unsuitable_files_alone(tmp_path, monkeypatch, original):
    flow = tmp_path / "f.yaml"
    flow.write_text(original)
    with pytest.raises(ValueError):
        _record(monkeypatch, flow)
    assert flow.read_text() == original


@pytest.mark.parametrize("script", [
    'page.keyboard.press("Enter")',
    'page.get_by_text("x").click(button="right")',
])
def test_recording_refuses_what_it_cannot_replay(script):
    with pytest.raises(ValueError, match="Nothing was saved"):
        codegen_to_actions(script)


def test_recording_keeps_scope_position_and_double_click():
    _, actions = codegen_to_actions(
        'page.locator("#r").get_by_role("button", name="Edit").nth(2).click()\npage.get_by_text("y").dblclick()')
    assert actions == [{"click": '#r >> internal:role=button[name="Edit"i] >> nth=2'}, {"dblclick": 'internal:text="y"i'}]


def test_export_leaves_browser_steps_out():
    from api_chain_runner.ui.flow_export import steps_to_requests

    requests, warnings = steps_to_requests([{"name": "b", "type": "browser", "url": "http://x"}])
    assert requests == [] and "browser step" in warnings[0]


def test_unset_env_variable_fails_the_browser_step(monkeypatch):
    from api_chain_runner.browser import execute_browser_step

    step = StepDefinition(name="b", url="http://x", method="BROWSER", headers={}, browser=True,
                          browser_actions=[{"fill": {"selector": "#p", "value": "${ENV:NOPE}"}}])
    result = execute_browser_step(step, None, None)
    assert not result.success and "NOPE" in result.error


def test_browser_fallback_inputs_feed_later_steps(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    flow = tmp_path / "f.yaml"
    flow.write_text(yaml.safe_dump({"chain": [
        {"name": "page", "type": "browser", "url": "https://a.test", "fallback_to_manual": True,
         "inputs": [{"key": "heading"}]},
    ]}))
    monkeypatch.setattr("api_chain_runner.browser.execute_browser_step", lambda *a, **kw: types.SimpleNamespace(
        success=False, status_code=-1, response_body="", duration_ms=1.0, error="boom"))
    monkeypatch.setattr("builtins.input", lambda *a: "typed")
    runner = ChainRunner(str(flow))
    assert runner.run(interactive=False).passed == 1
    assert runner.store.get("page", "heading") == "typed"


def test_recording_reads_a_complete_codegen_script():
    script = '''import re
from playwright.sync_api import Playwright, sync_playwright, expect


def run(playwright: Playwright) -> None:
    browser = playwright.chromium.launch(headless=False)
    context = browser.new_context()
    page = context.new_page()
    page.goto("https://a.test/")
    page.get_by_role("listitem").filter(has_text="two Edit").get_by_role("button").click()
    page.close()

    # ---------------------
    context.close()
    browser.close()


with sync_playwright() as playwright:
    run(playwright)
'''
    assert codegen_to_actions(script, "https://a.test/") == (
        "https://a.test/", [{"click": 'role=listitem >> internal:has-text="two Edit"i >> role=button'}])


def test_browser_error_summary_drops_the_call_log():
    from api_chain_runner.browser import summarize_error

    error = ('Locator.click: Timeout 30000ms exceeded.\nCall log:\n  - waiting for locator("h3").first\n'
             + "  - <p> intercepts pointer events\n" * 40)
    summary = summarize_error(error)
    assert "\n" not in summary and len(summary) < 300
    assert 'locator("h3")' in summary and "covers it" in summary


@pytest.mark.parametrize("position, expected", [(0, ["login", "a", "b"]), (1, ["a", "login", "b"]), (None, ["a", "b", "login"])])
def test_recording_inserts_at_the_chosen_position(tmp_path, monkeypatch, position, expected):
    flow = tmp_path / "f.yaml"
    flow.write_text("chain:\n  # first\n  - name: a\n    url: http://x\n\n  # second\n  - name: b\n    url: http://x\n")
    _record(monkeypatch, flow, position=position)
    text = flow.read_text()
    assert [s["name"] for s in yaml.safe_load(text)["chain"]] == expected
    assert "# first\n  - name: a" in text and "# second\n  - name: b" in text


def test_recording_keeps_assertions():
    _, actions = codegen_to_actions(
        'expect(page.get_by_text("Our stack")).to_be_visible()\n'
        'expect(page.locator("h1")).to_contain_text("Hi")\n'
        'expect(page.get_by_role("textbox", name="Email", exact=True)).to_have_value("a@b")')
    assert actions == [
        {"expect_visible": 'internal:text="Our stack"i'},
        {"expect_text": {"selector": "h1", "contains": "Hi"}},
        {"expect_value": {"selector": 'internal:role=textbox[name="Email"s]', "value": "a@b"}},
    ]
    with pytest.raises(ValueError, match="Nothing was saved"):
        codegen_to_actions('expect(page.locator("h1")).to_match_aria_snapshot("- heading")')


def test_failed_browser_step_names_the_action_that_broke(monkeypatch):
    class Locator:
        first = property(lambda self: self)
        def __init__(self, sel): self.sel = sel
        def click(self, **_):
            if "Broken" in self.sel:
                raise RuntimeError("boom")

    page = types.SimpleNamespace(goto=lambda *a, **k: None, locator=Locator, url="http://x")
    context = types.SimpleNamespace(new_page=lambda: page, close=lambda: None)
    browser = types.SimpleNamespace(new_context=lambda **_: context, close=lambda: None)

    class Manager:
        def __enter__(self): return types.SimpleNamespace(chromium=types.SimpleNamespace(launch=lambda **_: browser))
        def __exit__(self, *a): return False

    monkeypatch.setattr("api_chain_runner.browser._import_playwright", lambda: Manager)
    step = StepDefinition(name="b", url="http://x", method="BROWSER", headers={}, browser=True, browser_actions=[
        {"click": 'internal:role=link[name="About"i]'}, {"click": 'internal:text="Broken"i'}, {"click": "#never"}])
    seen = []
    result = execute_browser_step(step, ReferenceResolver(ResponseStore()), ResponseStore(), on_progress=seen.append)
    assert [i["status"] for i in seen[-1]] == ["done", "done", "failed", "pending"]
    assert seen[-1][1]["label"] == 'Click link "About"'
    assert result.error.startswith('Action 2 of 3 (Click text "Broken") failed: boom')


def test_browser_step_can_be_edited_from_the_drawer(tmp_path, monkeypatch):
    (tmp_path / "f.yaml").write_text(yaml.safe_dump({"chain": [
        {"name": "b", "type": "browser", "url": "http://x", "headless": False, "actions": [{"click": "#a"}]}]}))
    monkeypatch.setattr(server, "_flow_dir", str(tmp_path))
    client = server.app.test_client()
    ok = client.post("/api/flow/f.yaml/step/0", json={"updates": {
        "actions": [{"fill": {"selector": "#e", "value": "v"}}], "headless": True, "timeout": 5}})
    assert ok.status_code == 200, ok.get_json()
    step = yaml.safe_load((tmp_path / "f.yaml").read_text())["chain"][0]
    assert step["actions"] == [{"fill": {"selector": "#e", "value": "v"}}] and step["headless"] is True
    assert step["timeout"] == 5 and step["type"] == "browser"
    before = (tmp_path / "f.yaml").read_text()
    bad = client.post("/api/flow/f.yaml/step/0", json={"updates": {"actions": [{"hover": "#a"}]}})
    assert bad.status_code == 400 and (tmp_path / "f.yaml").read_text() == before


def test_click_position_is_validated_recorded_and_used():
    from api_chain_runner.browser import _run_action, describe_action
    from api_chain_runner.models import normalize_browser_actions

    action = {"click": {"selector": ".backdrop", "position": {"x": 10, "y": 10}}}
    assert normalize_browser_actions([action]) == [action]
    with pytest.raises(ConfigurationError):
        normalize_browser_actions([{"click": {"selector": "#a", "position": {"x": 1}}}])
    assert describe_action(action) == "Click .backdrop at (10, 10)"
    _, recorded = codegen_to_actions('page.locator(".backdrop").click(position={"x": 10, "y": 10})')
    assert recorded == [action]

    seen = []
    target = types.SimpleNamespace(click=lambda **kw: seen.append(kw))
    page = types.SimpleNamespace(locator=lambda sel: types.SimpleNamespace(first=target))
    _run_action(page, action, 5)
    _run_action(page, {"click": "#a"}, 5)
    assert seen == [{"timeout": 5, "position": {"x": 10, "y": 10}}, {"timeout": 5}]


@pytest.mark.parametrize("fail", [False, True])
def test_ask_action_types_what_the_user_enters(monkeypatch, fail):
    typed = []

    class Field:
        first = property(lambda self: self)
        def wait_for(self, **_): typed.append("waited")
        def fill(self, value, **_): typed.append(value)
        def press_sequentially(self, value, **_):
            typed.append(value)
            if fail:
                raise RuntimeError(f"could not type {value}")

    page = types.SimpleNamespace(goto=lambda *a, **k: None, locator=lambda sel: Field(), url="http://x")
    context = types.SimpleNamespace(new_page=lambda: page, close=lambda: None)
    browser = types.SimpleNamespace(new_context=lambda **_: context, close=lambda: None)

    class Manager:
        def __enter__(self): return types.SimpleNamespace(chromium=types.SimpleNamespace(launch=lambda **_: browser))
        def __exit__(self, *a): return False

    monkeypatch.setattr("api_chain_runner.browser._import_playwright", lambda: Manager)
    step = StepDefinition(name="b", url="http://x", method="BROWSER", headers={}, browser=True,
                          browser_actions=[{"ask": {"selector": "#otp", "label": "OTP"}}])
    store, questions = ResponseStore(), []
    result = execute_browser_step(step, ReferenceResolver(store), store,
                                  on_ask=lambda spec: questions.append(spec) or "482913")
    assert questions == [{"label": "OTP", "secret": False}]
    assert typed == ["waited", "", "482913"]
    assert result.success is not fail
    assert "482913" not in f"{result.error}{result.response_body}"


def test_recording_follows_tabs_popups_and_filters():
    script = '''import re
def run(playwright):
    browser = playwright.chromium.launch()
    context = browser.new_context()
    page = context.new_page()
    page.goto("https://a.test/")
    page.locator("div").filter(has_text=re.compile(r"^Plans$")).click()
    with page.expect_popup() as page1_info:
        page.get_by_role("link", name="Docs").click()
    page1 = page1_info.value
    page1.get_by_role("button", name="OK").click()
    page2 = context.new_page()
    page2.goto("https://b.test/")
    page2.get_by_role("textbox", name="q").fill("x")
    page.get_by_text("Back").click()
    page1.close()
    page.get_by_text("Done").click()
    page2.close()
    page.close()
    context.close()
'''
    url, actions = codegen_to_actions(script, "https://a.test/")
    assert actions == [
        {"click": "div >> internal:has-text=/^Plans$/"},
        {"click": 'internal:role=link[name="Docs"i]'},
        {"switch_tab": 2},
        {"click": 'internal:role=button[name="OK"i]'},
        {"open_tab": "https://b.test/"},
        {"fill": {"selector": 'internal:role=textbox[name="q"i]', "value": "x"}},
        {"switch_tab": 1},
        {"click": 'internal:text="Back"i'},
        {"close_tab": 2},
        {"click": 'internal:text="Done"i'},
    ]


def test_recording_handles_iframes_uploads_and_downloads():
    script = """
def run(playwright):
    page = context.new_page()
    page.goto("https://a.test/")
    page.locator("iframe[name=\\"pay\\"]").content_frame.get_by_text("Agree").click()
    page.get_by_label("Proof").click()
    page.get_by_label("Proof").set_input_files("id.pdf")
    with page.expect_download() as download_info:
        with page.expect_popup() as page1_info:
            page.get_by_text("Statement").click()
        page1 = page1_info.value
    download = download_info.value
    page1.close()
    with page.expect_file_chooser() as fc_info:
        page.get_by_text("Attach").click()
    file_chooser = fc_info.value
    file_chooser.set_files(["a.png", "b.png"])
    page.get_by_text("Done").click()
    page.locator("#cv").fill("C:\\\\fakepath\\\\cv.pdf")
"""
    _, actions = codegen_to_actions(script, "https://a.test/")
    assert actions == [
        {"click": 'iframe[name="pay"] >> internal:control=enter-frame >> internal:text="Agree"i'},
        {"upload": {"selector": 'internal:label="Proof"i', "file": "id.pdf"}},
        {"download": 'internal:text="Statement"i'},
        {"upload": {"selector": 'internal:text="Attach"i', "file": ["a.png", "b.png"]}},
        {"click": 'internal:text="Done"i'},
        {"upload": {"selector": "#cv", "file": "cv.pdf"}},
    ]
