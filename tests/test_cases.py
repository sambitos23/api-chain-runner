"""Test cases: variants of one flow with changed payload / query values, graded against expectations."""
from __future__ import annotations

import csv
import http.server
import json
import os
import sys
import threading
from pathlib import Path

import pytest

from api_chain_runner import cases as cases_mod
from api_chain_runner.cases import (
    CaseSpec,
    apply_changes,
    find_cases_file,
    grade_case,
    load_cases,
    plan_runs,
    run_cases,
    validate_against_steps,
)
from api_chain_runner.logger import ResultLogger
from api_chain_runner.models import ConditionConfig, ConfigurationError, LogEntry
from api_chain_runner.runner import ChainRunner
from tests.tables import rows_as_one_test

FLOW = """
chain:
  - name: auth
    url: http://127.0.0.1:{port}/auth
    method: POST
    retry: false
  - name: create-lead
    url: http://127.0.0.1:{port}/lead
    method: POST
    headers:
      Authorization: "Bearer ${{auth.token}}"
    retry: false
  - name: upload
    url: http://127.0.0.1:{port}/upload?docType=CURRENT_ADDRESS_PROOF&leadId=${{create-lead.leadId}}&docType=X
    method: POST
    headers:
      Authorization: "Bearer ${{auth.token}}"
    payload:
      owner:
        name: Asha
      tags: [a, b]
    continue_on_error: true
    retry: false
  - name: after
    url: http://127.0.0.1:{port}/after
    method: GET
    retry: false
"""

CASES = """
setup: [auth, create-lead]
cases:
  - id: TC-01
    title: Genuine upload accepted
    type: positive
    step: upload
    expect:
      status: [200]
      body:
        - {key_path: status, operator: equals, value: success}
  - id: TC-02
    title: Other doc type is rejected
    type: negative
    step: upload
    changes:
      upload:
        query: {docType: PAN}
    expect:
      status: [400]
      body:
        - {key_path: message, operator: contains, value: bad doc}
  - id: TC-03
    title: Name change is echoed
    step: upload
    steps: [upload]
    changes:
      upload:
        payload: {owner.name: Jane, tags.1: z}
        headers: {X-Extra: secret-token}
    expect:
      status: 200
      body:
        - {key_path: name, operator: equals, value: Jane}
  - id: TC-04
    title: Deliberately wrong expectation
    step: upload
    expect:
      status: [201]
"""


class Stub(http.server.BaseHTTPRequestHandler):
    hits: dict = {}
    lock = threading.Lock()

    def log_message(self, *a):
        pass

    def _reply(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _handle(self):
        path = self.path.split("?")[0]
        with Stub.lock:
            Stub.hits[path] = Stub.hits.get(path, 0) + 1
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}") if length else {}
        if path == "/auth":
            return self._reply(200, {"token": "T0K"})
        if path == "/lead":
            return self._reply(200, {"leadId": 77})
        if path == "/upload":
            query = self.path.partition("?")[2]
            if "docType=PAN" in query:
                return self._reply(400, {"message": "bad doc type"})
            return self._reply(200, {"status": "success", "name": body.get("owner", {}).get("name"), "tags": body.get("tags"),
                                     "extra": self.headers.get("X-Extra"), "query": query})
        return self._reply(200, {"ok": True})

    do_GET = do_POST = _handle


@pytest.fixture
def stub():
    Stub.hits = {}
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()


@pytest.fixture
def project(tmp_path, stub, monkeypatch):
    (tmp_path / "orders.yaml").write_text(FLOW.format(port=stub), encoding="utf-8")
    (tmp_path / "orders.cases.yaml").write_text(CASES, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


# ── loading and validation ─────────────────────────────────────────────────────

def test_cases_file_is_found_next_to_the_flow_and_flow_is_inferred(project):
    path = find_cases_file(str(project / "orders.yaml"))
    assert path and path.endswith("orders.cases.yaml")
    suite = load_cases(path)
    assert suite.flow_path == str(project / "orders.yaml")
    assert suite.setup == ["auth", "create-lead"] and [c.id for c in suite.cases] == ["TC-01", "TC-02", "TC-03", "TC-04"]
    assert suite.case("TC-02").expect_status == [400] and suite.case("TC-03").expect_status == [200]
    assert find_cases_file(str(project / "missing.yaml")) is None


@rows_as_one_test(
    "text, message",
    [
        ("cases: nope", "must be a list"),
        ("cases:\n  - title: x", "needs an 'id'"),
        ("cases:\n  - {id: a}\n  - {id: a}", "more than once"),
        ("cases:\n  - {id: source}", "reserved"),
        ("cases:\n  - {id: a, expect: {status: 200}}", "needs 'step'"),
        ("cases:\n  - {id: a, step: s, expect: {status: abc}}", "status code"),
        ("cases:\n  - {id: a, step: s, expect: {body: [{key_path: k, operator: nope, value: 1}]}}", "invalid operator"),
        ("cases:\n  - {id: a, step: s, expect: {body: [{key_path: k}]}}", "needs a 'value'"),
        ("cases:\n  - {id: a, changes: {s: {bogus: {a: 1}}}}", "unknown"),
        ("cases:\n  - {id: a, changes: {s: {query: {a: [1]}}}}", "single value"),
        ("setup: nope\ncases:\n  - {id: a}", "list of step names"),
    ],
)
def test_invalid_cases_files_are_rejected_with_a_clear_message(tmp_path, text, message):
    path = tmp_path / "x.cases.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigurationError, match=message):
        load_cases(str(path))


def test_suite_is_checked_against_the_flows_steps(project):
    steps = ChainRunner(str(project / "orders.yaml")).steps
    suite = load_cases(str(project / "orders.cases.yaml"))
    validate_against_steps(suite, steps)

    bad_setup = load_cases(str(project / "orders.cases.yaml"))
    bad_setup.setup = ["create-lead"]
    with pytest.raises(ConfigurationError, match="first 1 steps"):
        validate_against_steps(bad_setup, steps)

    unknown = load_cases(str(project / "orders.cases.yaml"))
    unknown.cases[0].step = "nope"
    with pytest.raises(ConfigurationError, match="unknown step 'nope'"):
        validate_against_steps(unknown, steps)

    touching_setup = load_cases(str(project / "orders.cases.yaml"))
    touching_setup.cases[1].changes = {"auth": {"headers": {"A": "b"}}}
    with pytest.raises(ConfigurationError, match="setup step"):
        validate_against_steps(touching_setup, steps)

    typo = load_cases(str(project / "orders.cases.yaml"))
    typo.cases[1].changes = {"upload": {"query": {"docTyp": "PAN"}}}
    with pytest.raises(ConfigurationError, match="no query param 'docTyp'"):
        validate_against_steps(typo, steps)


# ── applying changes ───────────────────────────────────────────────────────────

def test_changes_replace_query_payload_and_headers_without_touching_the_source(project):
    steps = ChainRunner(str(project / "orders.yaml")).steps
    changed, notes = apply_changes(steps, {"upload": {
        "query": {"docType": "PAN"},
        "payload": {"owner.name": "Jane", "tags.0": "q", "owner.age": 3},
        "headers": {"Authorization": "Bearer other"},
    }})
    up = changed[2]
    assert up.url.count("docType=PAN") == 2 and "leadId=${create-lead.leadId}" in up.url   # every docType, refs kept
    assert up.payload == {"owner": {"name": "Jane", "age": 3}, "tags": ["q", "b"]}
    assert steps[2].payload == {"owner": {"name": "Asha"}, "tags": ["a", "b"]}               # source untouched
    assert "docType=CURRENT_ADDRESS_PROOF" in steps[2].url
    text = "; ".join(notes)
    assert "upload.query.docType: CURRENT_ADDRESS_PROOF → PAN" in text
    assert "upload.payload.owner.name: Asha → Jane" in text and "owner.age: (new) → 3" in text
    assert "Bearer other" not in text and "upload.headers.Authorization: (changed)" in text


@rows_as_one_test(
    "changes, message",
    [
        ({"nope": {"query": {"a": 1}}}, "unknown step"),
        ({"upload": {"payload": {"missing.x": 1}}}, "was not found"),
        ({"upload": {"payload": {"tags.9": 1}}}, "was not found"),
        ({"after": {"payload": {"a": 1}}}, "no payload"),
        ({"after": {"query": {"a": 1}}}, "no query string"),
    ],
)
def test_bad_changes_fail_loudly(project, changes, message):
    steps = ChainRunner(str(project / "orders.yaml")).steps
    with pytest.raises(ConfigurationError, match=message):
        apply_changes(steps, changes)


# ── planning ───────────────────────────────────────────────────────────────────

def test_nothing_selected_runs_only_the_source_flow(project):
    suite = load_cases(str(project / "orders.cases.yaml"))
    assert [(p.label, p.case_ids) for p in plan_runs(suite, [])] == [("source", [])]
    assert [(p.label, p.case_ids) for p in plan_runs(suite, None)] == [("source", [])]


def test_every_selected_case_gets_its_own_run(project):
    """n selected cases are n runs, changed or not, so no two cases share the data a step creates (e.g. a leadId)."""
    suite = load_cases(str(project / "orders.cases.yaml"))
    plans = plan_runs(suite, ["TC-03", "TC-01", "TC-02", "TC-04"])
    assert [(p.label, p.case_ids) for p in plans] == [("TC-03", ["TC-03"]), ("TC-01", ["TC-01"]), ("TC-02", ["TC-02"]), ("TC-04", ["TC-04"])]
    assert all(p.case is not None for p in plans)
    assert [(p.label, p.case_ids) for p in plan_runs(suite, ["TC-02"], include_source=True)] == [("source", []), ("TC-02", ["TC-02"])]
    with pytest.raises(ConfigurationError, match="Unknown case 'TC-99'"):
        plan_runs(suite, ["TC-99"])


# ── grading ────────────────────────────────────────────────────────────────────

def _case(**kw):
    base = dict(id="T", step="s", expect_status=[400],
                expect_body=[ConditionConfig(step="", key_path="message", expected_value="bad", operator="contains")])
    base.update(kw)
    return CaseSpec(**base)


def test_grade_pass_and_each_kind_of_failure():
    ok = {"status_code": 400, "response_body": json.dumps({"message": "a bad thing"})}
    assert grade_case(_case(), ok).outcome == "PASS"
    wrong_status = grade_case(_case(), {**ok, "status_code": 500})
    assert wrong_status.outcome == "FAIL" and "status 500 is not 400" in wrong_status.reason
    wrong_body = grade_case(_case(), {"status_code": 400, "response_body": json.dumps({"message": "fine"})})
    assert wrong_body.outcome == "FAIL" and "message contains 'bad' failed (got fine)" in wrong_body.reason
    missing_key = grade_case(_case(), {"status_code": 400, "response_body": json.dumps({"other": 1})})
    assert missing_key.outcome == "FAIL" and "got null" in missing_key.reason
    html = grade_case(_case(), {"status_code": 400, "response_body": "<html>oops</html>"})
    assert html.outcome == "FAIL" and "not JSON" in html.reason
    both = grade_case(_case(), {"status_code": 500, "response_body": "x"})
    assert "status 500" in both.reason and "not JSON" in both.reason
    assert ok["status_code"] == 400 and "status 400" in grade_case(_case(), ok).actual


def test_grade_not_run_error_and_no_expectations():
    assert grade_case(_case(), None).outcome == "NOT_RUN"
    assert grade_case(_case(), {"skipped": True}).outcome == "NOT_RUN"
    assert grade_case(_case(), {"status_code": 1}, run_error="boom").outcome == "ERROR"
    assert grade_case(_case(), None, not_started="setup failed").reason == "setup failed"
    assert grade_case(_case(expect_status=None, expect_body=[]), {"status_code": 200}).outcome == "DONE"


def test_status_only_expectation_and_null_checks():
    case = _case(expect_status=[200, 201], expect_body=[ConditionConfig(step="", key_path="gone", expected_value="", operator="is_null")])
    assert grade_case(case, {"status_code": 201, "response_body": "{}"}).outcome == "PASS"


# ── logger columns ─────────────────────────────────────────────────────────────

def test_logger_adds_case_and_changes_columns_per_thread(tmp_path):
    logger = ResultLogger(str(tmp_path / "out.csv"), with_case=True)
    entry = lambda name: LogEntry("t", name, "GET", "u", "{}", "", 200, "{}", 1.0, None)  # noqa: E731
    logger.set_context("TC-02", "upload.query.docType: A → B")
    logger.log(entry("one"))

    def other():
        logger.set_context("TC-03", "x")
        logger.log(entry("two"))

    t = threading.Thread(target=other)
    t.start(); t.join()
    logger.finalize()
    rows = list(csv.reader(open(tmp_path / "out.csv", encoding="utf-8")))
    assert rows[0][:3] == ["case", "changes", "timestamp"]
    assert rows[1][:3] == ["TC-02", "upload.query.docType: A → B", "t"] and rows[2][0] == "TC-03"


def test_plain_logger_keeps_the_original_columns(tmp_path):
    logger = ResultLogger(str(tmp_path / "out.csv"))
    logger.log(LogEntry("t", "one", "GET", "u", "{}", "", 200, "{}", 1.0, None))
    logger.finalize()
    assert next(csv.reader(open(tmp_path / "out.csv", encoding="utf-8")))[0] == "timestamp"


# ── end to end from the command line ───────────────────────────────────────────

def test_cli_runs_selected_cases_in_parallel_with_one_shared_setup(project, capsys):
    code = run_cases(str(project / "orders.yaml"), str(project / "orders.cases.yaml"),
                     ["TC-01", "TC-02", "TC-03", "TC-04"], parallel=4, output=str(project / "out.csv"))
    assert code == 1                                         # TC-04 expects 201
    assert Stub.hits["/auth"] == 1 and Stub.hits["/lead"] == 1   # shared setup ran once
    assert Stub.hits["/upload"] == 4                         # one run per case, even for the two unchanged ones

    summary = {r["case"]: r for r in csv.DictReader(open(project / "out_cases_summary.csv", encoding="utf-8"))}
    assert {k: v["result"] for k, v in summary.items()} == {"TC-01": "PASS", "TC-02": "PASS", "TC-03": "PASS", "TC-04": "FAIL"}
    assert summary["TC-02"]["changes"] == "upload.query.docType: CURRENT_ADDRESS_PROOF → PAN"
    assert "Bearer" not in summary["TC-03"]["changes"] and "secret-token" not in summary["TC-03"]["changes"]
    assert "status 200 is not 201" in summary["TC-04"]["reason"]
    assert {k: v["run"] for k, v in summary.items()} == {"TC-01": "TC-01", "TC-02": "TC-02", "TC-03": "TC-03", "TC-04": "TC-04"}

    rows = list(csv.DictReader(open(project / "out.csv", encoding="utf-8")))
    assert list(rows[0])[:2] == ["case", "changes"]
    by_case = {}
    for r in rows:
        by_case.setdefault(r["case"], []).append(r["step_name"])
    assert by_case["setup"] == ["auth", "create-lead"]
    assert by_case["TC-01"] == ["upload", "after"] and by_case["TC-04"] == ["upload", "after"] and by_case["TC-02"] == ["upload", "after"]
    assert "source" not in by_case
    assert by_case["TC-03"] == ["upload"]                    # its own 'steps' list
    changed = [r for r in rows if r["case"] == "TC-03"][0]
    assert "upload.payload.owner.name: Asha → Jane" in changed["changes"]
    out = capsys.readouterr().out
    assert "[TC-02]" in out and "[TC-03]" in out            # each parallel run is labelled
    assert "3 passed, 1 failed" in out


def test_cli_without_selection_runs_the_source_flow_only(project):
    code = run_cases(str(project / "orders.yaml"), str(project / "orders.cases.yaml"), [], output=str(project / "out.csv"))
    assert code == 0 and Stub.hits["/upload"] == 1
    assert not (project / "out_cases_summary.csv").exists()
    rows = list(csv.DictReader(open(project / "out.csv", encoding="utf-8")))
    assert {r["case"] for r in rows} == {"setup", "source"}


def test_cli_one_at_a_time_gives_the_same_results(project):
    code = run_cases(str(project / "orders.yaml"), str(project / "orders.cases.yaml"), ["TC-02", "TC-03"],
                     parallel=1, output=str(project / "seq.csv"))
    assert code == 0


def test_a_failed_setup_stops_everything(project, stub):
    flow = (project / "orders.yaml").read_text(encoding="utf-8").replace("/auth\n    method: POST\n    retry: false",
                                                                          "/nope-host-xyz\n    method: POST\n    retry: false\n    continue_on_error: false", 1)
    flow = flow.replace(f"127.0.0.1:{stub}/nope-host-xyz", "127.0.0.1:1/auth")   # connection refused
    (project / "orders.yaml").write_text(flow, encoding="utf-8")
    code = run_cases(str(project / "orders.yaml"), str(project / "orders.cases.yaml"), ["TC-01"], output=str(project / "o.csv"))
    assert code == 1 and Stub.hits.get("/upload", 0) == 0


def test_main_wires_the_case_options(project, monkeypatch):
    from api_chain_runner import __main__ as cli

    seen = {}
    monkeypatch.setattr(cases_mod, "run_cases", lambda *a, **k: seen.update(args=a, kwargs=k) or 0)
    with pytest.raises(SystemExit) as exit_info:
        cli.main([str(project / "orders.yaml"), "--cases", str(project / "orders.cases.yaml"), "--case", "TC-01,TC-02",
                  "--case", "TC-03", "--parallel", "2", "--source"])
    assert exit_info.value.code == 0
    assert seen["args"][2] == ["TC-01", "TC-02", "TC-03"] and seen["kwargs"]["parallel"] == 2 and seen["kwargs"]["include_source"]
    with pytest.raises(SystemExit) as bad:
        cli.main([str(project / "orders.yaml"), "--case", "TC-01"])
    assert bad.value.code == 2


def test_picked_steps_narrow_a_run_but_never_widen_it(project):
    suite = load_cases(str(project / "orders.cases.yaml"))
    plans = plan_runs(suite, ["TC-01", "TC-03"], only_steps={"TC-01": ["upload"]})
    assert [(p.label, p.only) for p in plans] == [("TC-01", ["upload"]), ("TC-03", None)]
    steps = ChainRunner(str(project / "orders.yaml")).steps
    names = [s.name for s in steps]
    from api_chain_runner.cases import plan_step_indexes
    assert plan_step_indexes(steps, plans[0]) == {names.index("upload")}
    assert plan_step_indexes(steps, plans[1]) == {names.index("upload")}       # TC-03's own `steps: [upload]`
    both = plan_runs(suite, ["TC-03"], only_steps={"TC-03": ["upload", "after"]})[0]
    assert plan_step_indexes(steps, both) == {names.index("upload")}             # the file's list wins when narrower
    assert plan_step_indexes(steps, plan_runs(suite, ["TC-01"])[0]) is None      # no picks, no list: every step
