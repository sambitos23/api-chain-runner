"""Web UI: run several test cases of a flow at once (shared setup, parallel runs, grading, CSVs)."""
from __future__ import annotations

import csv
import io
import time

import pytest

from api_chain_runner.ui import server
from tests.test_cases import CASES, FLOW, Stub, stub  # noqa: F401  (stub is a fixture)
from tests.tables import rows_as_one_test

MANUAL_FLOW = FLOW.replace(
    "  - name: upload\n",
    "  - name: confirm\n    manual: true\n    instruction: Approve case ${{create-lead.leadId}}\n  - name: upload\n",
    1,
)
MANUAL_CASES = """
setup: [auth, create-lead]
cases:
  - id: A
    step: upload
    changes: {upload: {query: {docType: PAN}}}
    expect: {status: 400}
  - id: B
    step: upload
    changes: {upload: {payload: {owner.name: Jane}}}
    expect: {status: 200}
"""


@pytest.fixture
def client(tmp_path, stub, monkeypatch):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(FLOW.format(port=stub), encoding="utf-8")
    (tmp_path / "orders.cases.yaml").write_text(CASES, encoding="utf-8")
    monkeypatch.setattr(server, "_flow_dir", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    server._batches.clear()
    return server.app.test_client(), tmp_path, stub


def _start(c, **body):
    res = c.post("/api/cases/run", json={"flow_path": "orders.yaml", **body})
    assert res.status_code == 200, res.get_json()
    return res.get_json()["batch_id"]


def _wait(c, batch_id, pred, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        view = c.get(f"/api/cases/{batch_id}").get_json()
        if pred(view):
            return view
        time.sleep(0.02)
    raise AssertionError(view)


def _finished(c, batch_id):
    return _wait(c, batch_id, lambda v: not v["active"])


def test_flow_cases_endpoint_lists_cases_and_what_each_changes(client):
    c, _, _ = client
    data = c.get("/api/flow/orders.yaml/cases").get_json()
    assert data["exists"] and data["file"] == "orders.cases.yaml" and data["setup"] == ["auth", "create-lead"]
    by_id = {x["id"]: x for x in data["cases"]}
    assert by_id["TC-02"]["changes"] == ["upload.query.docType: CURRENT_ADDRESS_PROOF → PAN"] and by_id["TC-02"]["own_run"]
    assert by_id["TC-01"]["changes"] == [] and by_id["TC-01"]["own_run"] and by_id["TC-01"]["has_expect"]
    assert "status 400" in by_id["TC-02"]["expected"]


def test_flow_without_a_cases_file_or_with_a_broken_one(client):
    c, tmp, _ = client
    (tmp / "plain.yaml").write_text("chain:\n  - name: a\n    url: http://x\n    method: GET\n", encoding="utf-8")
    none = c.get("/api/flow/plain.yaml/cases").get_json()
    assert none["exists"] is False and none["file"] == "plain.cases.yaml" and none["cases"] == [] and none["raw"] == []
    (tmp / "orders.cases.yaml").write_text("cases:\n  - {id: X, step: nope, expect: {status: 200}}\n", encoding="utf-8")
    broken = c.get("/api/flow/orders.yaml/cases").get_json()
    assert broken["exists"] and "unknown step 'nope'" in broken["error"] and broken["cases"] == []
    assert c.post("/api/cases/run", json={"flow_path": "orders.yaml", "case_ids": ["X"]}).status_code == 400


def test_batch_runs_cases_in_parallel_with_one_setup_and_grades_them(client):
    c, _, port = client
    batch = _start(c, case_ids=["TC-01", "TC-02", "TC-03", "TC-04"], parallel=4)
    view = _finished(c, batch)
    assert view["status"] == "finished"
    assert Stub.hits["/auth"] == 1 and Stub.hits["/lead"] == 1 and Stub.hits["/upload"] == 4   # setup once, each case runs
    assert view["setup"]["status"] == "completed"
    assert [r["label"] for r in view["runs"]] == ["TC-01", "TC-02", "TC-03", "TC-04"]
    assert all(r["status"] == "completed" for r in view["runs"])
    grades = {g["id"]: g for g in view["cases"]}
    assert {k: v["outcome"] for k, v in grades.items()} == {"TC-01": "PASS", "TC-02": "PASS", "TC-03": "PASS", "TC-04": "FAIL"}
    assert grades["TC-02"]["changes"] == "upload.query.docType: CURRENT_ADDRESS_PROOF → PAN" and grades["TC-02"]["run"] == "TC-02"
    assert "status 200 is not 201" in grades["TC-04"]["reason"]
    assert view["summary"] == {"pass": 3, "fail": 1}

    # Every run shows the shared setup first, so the canvas lines up with the flow's steps.
    run = c.get(f"/api/run/{view['runs'][1]['run_id']}").get_json()
    assert [r["step_name"] for r in run["results"][:2]] == ["auth", "create-lead"]
    assert run["results"][2]["step_name"] == "upload"
    assert len({r["run_id"] for r in view["runs"]}) == 4                  # four cases, four separate runs


def test_two_unchanged_cases_do_not_share_one_run(client):
    """TC-01 and TC-04 change nothing, yet each gets its own run and its own call of every step after the setup."""
    c, _, _ = client
    view = _finished(c, _start(c, case_ids=["TC-01", "TC-04"]))
    assert [r["label"] for r in view["runs"]] == ["TC-01", "TC-04"]
    assert [r["case_ids"] for r in view["runs"]] == [["TC-01"], ["TC-04"]]
    assert Stub.hits["/upload"] == 2 and Stub.hits["/after"] == 2
    assert Stub.hits["/auth"] == 1 and Stub.hits["/lead"] == 1         # only the setup is shared
    assert [g["run"] for g in view["cases"]] == ["TC-01", "TC-04"]


def test_nothing_selected_runs_only_the_source_flow(client):
    c, _, _ = client
    view = _finished(c, _start(c))
    assert [r["label"] for r in view["runs"]] == ["source"] and view["cases"] == []
    assert Stub.hits["/upload"] == 1


def test_include_source_runs_it_next_to_changed_cases(client):
    c, _, _ = client
    view = _finished(c, _start(c, case_ids=["TC-02"], include_source=True))
    assert [r["label"] for r in view["runs"]] == ["source", "TC-02"]
    assert [g["id"] for g in view["cases"]] == ["TC-02"]


@rows_as_one_test(
    "body, status",
    [({"case_ids": ["NOPE"]}, 400), ({"case_ids": "TC-01"}, 400), ({"parallel": 0}, 400), ({"parallel": -1}, 400),
     ({"parallel": True}, 400), ({}, 200)],
)
def test_batch_input_validation(client, body, status):
    c, _, _ = client
    res = c.post("/api/cases/run", json={"flow_path": "orders.yaml", **body})
    assert res.status_code == status
    if status == 200:
        _finished(c, res.get_json()["batch_id"])
    assert c.post("/api/cases/run", json={"flow_path": "missing.yaml"}).status_code == 404
    assert c.get("/api/cases/nope").status_code == 404


def test_csv_downloads_name_the_case_and_the_change_on_every_row(client):
    c, _, _ = client
    batch = _start(c, case_ids=["TC-01", "TC-02", "TC-03"])
    _finished(c, batch)
    res = c.get(f"/api/cases/{batch}/results.csv")
    assert res.mimetype == "text/csv" and "orders_cases_results.csv" in res.headers["Content-Disposition"]
    rows = list(csv.DictReader(io.StringIO(res.get_data(as_text=True))))
    assert list(rows[0]) == ["case", "changes", "step", "status", "executed_at", "duration_ms", "response"]
    by_case: dict = {}
    for r in rows:
        by_case.setdefault(r["case"], []).append(r["step"])
    assert by_case["setup"] == ["auth", "create-lead"]                     # once, not once per case
    assert by_case["TC-01"][0] == "upload" and by_case["TC-02"][0] == "upload" and "source" not in by_case
    changed = [r for r in rows if r["case"] == "TC-02"][0]
    assert changed["changes"] == "upload.query.docType: CURRENT_ADDRESS_PROOF → PAN" and changed["status"] == "400"
    assert [r["status"] for r in rows if r["case"] == "TC-03" and r["step"] == "after"] in ([], ["SKIP"], ["—"])

    summary = list(csv.DictReader(io.StringIO(c.get(f"/api/cases/{batch}/summary.csv").get_data(as_text=True))))
    assert [r["case"] for r in summary] == ["TC-01", "TC-02", "TC-03"] and {r["result"] for r in summary} == {"PASS"}


def test_failed_setup_stops_every_case_from_starting(client):
    c, tmp, port = client
    text = (tmp / "orders.yaml").read_text(encoding="utf-8").replace(f"127.0.0.1:{port}/auth", "127.0.0.1:1/auth", 1)
    text = text.replace("/auth\n    method: POST\n    retry: false", "/auth\n    method: POST\n    retry: false\n    continue_on_error: false", 1)
    (tmp / "orders.yaml").write_text(text, encoding="utf-8")
    view = _finished(c, _start(c, case_ids=["TC-02", "TC-03"]))
    assert view["status"] == "setup_failed"
    assert {g["outcome"] for g in view["cases"]} == {"NOT_RUN"} and "setup" in view["cases"][0]["reason"]
    assert Stub.hits.get("/upload", 0) == 0


def test_manual_steps_stop_every_case_and_each_is_released_separately(tmp_path, stub, monkeypatch):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(MANUAL_FLOW.format(port=stub), encoding="utf-8")
    (tmp_path / "orders.cases.yaml").write_text(MANUAL_CASES, encoding="utf-8")
    monkeypatch.setattr(server, "_flow_dir", str(tmp_path))
    server._batches.clear()
    c = server.app.test_client()
    batch = _start(c, case_ids=["A", "B"], parallel=4)
    both = _wait(c, batch, lambda v: all(r["waiting_manual"] for r in v["runs"]))
    assert both["active"] and {r["label"] for r in both["runs"]} == {"A", "B"}
    assert all("Approve case 77" in r["manual"]["manual_instruction"] for r in both["runs"])  # ${...} filled from the shared setup

    first, second = both["runs"]
    assert c.post(f"/api/run/{first['run_id']}/manual-done", json={"seq": first["manual"]["manual_seq"]}).status_code == 200
    mid = _wait(c, batch, lambda v: v["runs"][0]["status"] == "completed")
    assert mid["runs"][1]["waiting_manual"] and mid["active"]           # the other case still waits for its own click
    assert c.post(f"/api/run/{second['run_id']}/manual-done", json={"seq": second["manual"]["manual_seq"]}).status_code == 200
    done = _finished(c, batch)
    assert {g["id"]: g["outcome"] for g in done["cases"]} == {"A": "PASS", "B": "PASS"}


def test_one_at_a_time_queues_the_other_cases(tmp_path, stub, monkeypatch):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(MANUAL_FLOW.format(port=stub), encoding="utf-8")
    (tmp_path / "orders.cases.yaml").write_text(MANUAL_CASES, encoding="utf-8")
    monkeypatch.setattr(server, "_flow_dir", str(tmp_path))
    server._batches.clear()
    c = server.app.test_client()
    batch = _start(c, case_ids=["A", "B"], parallel=1)
    view = _wait(c, batch, lambda v: any(r["waiting_manual"] for r in v["runs"]))
    assert sorted(r["status"] for r in view["runs"]) == ["queued", "running"]
    assert sum(r["waiting_manual"] for r in view["runs"]) == 1
    server_stop = c.post(f"/api/cases/{batch}/stop")
    assert server_stop.status_code == 200
    stopped = _finished(c, batch)
    assert stopped["stop_requested"] and {r["status"] for r in stopped["runs"]} == {"stopped"}
    assert {g["outcome"] for g in stopped["cases"]} == {"NOT_RUN"}
    assert Stub.hits.get("/upload", 0) == 0


def test_pause_and_resume_apply_to_the_whole_batch(tmp_path, stub, monkeypatch):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(MANUAL_FLOW.format(port=stub), encoding="utf-8")
    (tmp_path / "orders.cases.yaml").write_text(MANUAL_CASES, encoding="utf-8")
    monkeypatch.setattr(server, "_flow_dir", str(tmp_path))
    server._batches.clear()
    c = server.app.test_client()
    batch = _start(c, case_ids=["A", "B"])
    _wait(c, batch, lambda v: all(r["waiting_manual"] for r in v["runs"]))
    assert c.post(f"/api/cases/{batch}/pause").get_json()["paused"] is True
    assert c.get(f"/api/cases/{batch}").get_json()["paused"] is True
    assert c.post(f"/api/cases/{batch}/resume").get_json()["paused"] is False
    c.post(f"/api/cases/{batch}/stop")
    _finished(c, batch)


def test_flow_page_draws_a_test_run_from_the_cases_page():
    """The flow page no longer picks cases; it links to the Test cases page and can show a batch via ?batch=."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "api_chain_runner/ui"
    from tests.ui_source import flow_js_text
    js = flow_js_text()
    html = (root / "templates/flow.html").read_text(encoding="utf-8")
    css = (root / "static/style.css").read_text(encoding="utf-8")
    for needle in ('id="cases-tabs"', 'href="/flow/{{ flow_path }}/cases"'):
        assert needle in html, needle
    # The results table and the "Test cases: Open" chip are gone: the sidebar link and the Test cases page cover them.
    assert 'id="cases-bar"' not in html and "cases_editor" not in html
    assert 'id="cases-summary"' not in html and "info-chip-link" not in html
    for needle in ("function attachBatch(", "function pollBatch()", "function controlBase()", 'linked.get("batch")',
                   "manualOverlayKey === overlayKey", "case_label", "more_waiting"):
        assert needle in js, needle
    assert "renderSummary" not in js and "Case results" not in js
    assert ".case-tab" in css and ".cases-table" not in css and ".case-out.pass" in css
    # Pause / resume / stop must reach the whole batch, not a single run.
    assert js.count("controlBase()") >= 4


def test_parallel_has_no_upper_limit_and_blank_means_all_at_once(client):
    c, _, _ = client
    big = _finished(c, _start(c, case_ids=["TC-02", "TC-03"], parallel=500))
    assert big["parallel"] == 500 and big["status"] == "finished"
    unlimited = _finished(c, _start(c, case_ids=["TC-02", "TC-03"]))
    assert unlimited["parallel"] == len(unlimited["runs"]) == 2


# ── adding and editing cases from the UI ───────────────────────────────────────

def _save(c, **body):
    return c.post("/api/flow/orders.yaml/cases/save", json=body)


def test_info_includes_the_cases_as_written_for_the_editor(client):
    c, _, _ = client
    data = c.get("/api/flow/orders.yaml/cases").get_json()
    assert [r["id"] for r in data["raw"]] == ["TC-01", "TC-02", "TC-03", "TC-04"]
    assert data["raw"][1]["changes"] == {"upload": {"query": {"docType": "PAN"}}}


def test_save_adds_several_payloads_for_one_step_and_assigns_ids(client):
    c, tmp, _ = client
    rows = [{"step": "upload", "title": f"Name {n}", "changes": {"upload": {"payload": {"owner.name": n}}},
             "expect": {"status": [200]}} for n in ("Ann", "Bo", "Cy")]
    res = _save(c, upsert=rows)
    assert res.status_code == 200
    data = res.get_json()
    assert data["saved_ids"] == ["TC-05", "TC-06", "TC-07"]
    assert [x["id"] for x in data["cases"]][-3:] == ["TC-05", "TC-06", "TC-07"]
    text = (tmp / "orders.cases.yaml").read_text(encoding="utf-8")
    assert "owner.name: Bo" in text and text.lstrip().startswith("setup: [auth, create-lead]") and "status: [200]" in text
    # and they run: three changed cases -> three runs, graded
    view = _finished(c, _start(c, case_ids=["TC-05", "TC-06", "TC-07"]))
    assert [g["outcome"] for g in view["cases"]] == ["PASS", "PASS", "PASS"]
    assert Stub.hits["/upload"] == 3


def test_save_creates_the_file_when_the_flow_has_none(client):
    c, tmp, _ = client
    (tmp / "orders.cases.yaml").unlink()
    assert c.get("/api/flow/orders.yaml/cases").get_json()["exists"] is False
    res = _save(c, setup=["auth", "create-lead"], upsert=[{"step": "upload", "title": "First", "expect": {"status": [200]}}])
    assert res.status_code == 200 and res.get_json()["saved_ids"] == ["TC-01"]
    assert (tmp / "orders.cases.yaml").is_file() and c.get("/api/flow/orders.yaml/cases").get_json()["setup"] == ["auth", "create-lead"]


def test_save_updates_and_deletes_and_keeps_extra_keys(client):
    c, tmp, _ = client
    path = tmp / "orders.cases.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("  - id: TC-04", "  # keep this note\n  - id: TC-04\n    code_ref: x.py:1", 1), encoding="utf-8")
    res = _save(c, upsert=[{"id": "TC-04", "step": "upload", "title": "Fixed", "expect": {"status": [200]}}], delete=["TC-01"])
    assert res.status_code == 200
    text = path.read_text(encoding="utf-8")
    assert "title: Fixed" in text and "code_ref: x.py:1" in text and "# keep this note" in text and "id: TC-01" not in text


@rows_as_one_test(
    "body, message",
    [
        ({"upsert": [{"step": "nope"}]}, "unknown step 'nope'"),
        ({"upsert": [{"step": "upload", "changes": {"upload": {"query": {"docTyp": "PAN"}}}}]}, "no query param 'docTyp'"),
        ({"upsert": [{"step": "upload", "changes": {"auth": {"headers": {"A": "b"}}}}]}, "setup step"),
        ({"upsert": [{"step": "upload", "expect": {"status": "x"}}]}, "status code"),
        ({"delete": ["TC-99"]}, "unknown case"),
        ({"setup": ["create-lead"]}, "first 1 steps"),
    ],
)
def test_save_rejects_bad_input_without_touching_the_file(client, body, message):
    c, tmp, _ = client
    before = (tmp / "orders.cases.yaml").read_text(encoding="utf-8")
    res = _save(c, **body)
    assert res.status_code == 400 and message in res.get_json()["error"]
    assert (tmp / "orders.cases.yaml").read_text(encoding="utf-8") == before


def test_save_input_shape_is_checked(client):
    c, _, _ = client
    assert _save(c).status_code == 400
    assert _save(c, upsert="x").status_code == 400
    assert _save(c, delete=[1]).status_code == 400
    assert c.post("/api/flow/missing.yaml/cases/save", json={"delete": ["a"]}).status_code == 404


def test_cases_page_is_a_table_of_cases_by_step(client):
    """/flow/<f>/cases renders the matrix page; every flow page links to it above Documentation."""
    from pathlib import Path
    c, _, _ = client
    res = c.get("/flow/orders.yaml/cases")
    assert res.status_code == 200
    html = res.get_data(as_text=True)
    for needle in ('id="tc-table"', 'id="tc-run"', 'id="tc-save"', 'id="tc-setup"', 'id="tc-parallel"', 'id="tc-drawer"',
                   "manual_overlay.js", "cases_page.js", 'class="nav-item active"'):
        assert needle in html, needle
    assert html.index('href="#" class="nav-item active"') < html.index("/docs\" class=\"nav-item\"")
    assert c.get("/flow/missing.yaml/cases").status_code == 404
    root = Path(__file__).resolve().parents[1] / "api_chain_runner/ui"
    for name, docs_link in (("flow.html", '/docs" class="nav-item"'), ("editor.html", '/docs" class="nav-item"'),
                            ("docs.html", 'class="nav-item nav-file-item active"')):
        t = (root / "templates" / name).read_text(encoding="utf-8")
        assert t.index('/cases" class="nav-item"') < t.index(docs_link), name   # Test cases sits above Documentation
    js = (root / "static/cases_page.js").read_text(encoding="utf-8")
    for needle in ("/cases/save", "/api/cases/run", "function rowToCase(", "function checksForSave(", "function fieldDefs(",
                   "function openDrawer(", "function runStateFor(", "function addCheckFrom(", "ACRManual.showManualOverlay(", "sessionStorage"):
        assert needle in js, needle
    css = (root / "static/style.css").read_text(encoding="utf-8")
    assert ".tc-table" in css and ".tc-cell.run-c2" in css and ".tc-drawer" in css


def test_batch_view_has_a_compact_result_per_step_for_every_run(client):
    """One poll of /api/cases/<id> carries every case's per-step status, so the page needs no per-run requests."""
    c, _, _ = client
    view = _finished(c, _start(c, case_ids=["TC-01", "TC-02"]))
    run = next(r for r in view["runs"] if r["label"] == "TC-02")
    names = [s["name"] for s in run["steps"]]
    assert names[:2] == ["auth", "create-lead"]            # the shared setup heads every case's run
    upload = run["steps"][names.index("upload")]
    assert upload["code"] == 400 and upload["ok"] is False and "response_body" not in upload
    assert set(upload) >= {"name", "code", "ok", "ms", "skipped", "manual", "stopped", "not_selected", "error"}


def test_a_case_can_change_several_steps_and_is_graded_on_one(client):
    """A row of the table can change more than one step; the case is still checked on a single step."""
    c, _, stub = client
    res = _save(c, upsert=[{"title": "two steps", "step": "upload",
                            "changes": {"upload": {"payload": {"owner.name": "Zed"}}, "after": {"headers": {"X-Trace": "1"}}},
                            "expect": {"status": [200], "body": [{"key_path": "name", "operator": "equals", "value": "Zed"}]}}])
    assert res.status_code == 200, res.get_json()
    new_id = res.get_json()["saved_ids"][0]
    raw = next(r for r in res.get_json()["raw"] if r["id"] == new_id)
    assert raw["changes"] == {"upload": {"payload": {"owner.name": "Zed"}}, "after": {"headers": {"X-Trace": "1"}}}
    view = _finished(c, _start(c, case_ids=[new_id]))
    grade = next(g for g in view["cases"] if g["id"] == new_id)
    assert grade["outcome"] == "PASS", grade
    run = next(r for r in view["runs"] if r["label"] == new_id)
    assert [s["name"] for s in run["steps"]] == ["auth", "create-lead", "upload", "after"]
    assert "upload.payload.owner.name" in run["changes"] and "after.headers.X-Trace" in run["changes"]


def test_an_empty_cases_file_shows_no_error_and_the_flow_still_runs(client):
    c, tmp, _ = client
    (tmp / "orders.cases.yaml").write_text("", encoding="utf-8")
    info = c.get("/api/flow/orders.yaml/cases").get_json()
    assert info["exists"] is True and "error" not in info and info["cases"] == [] and info["raw"] == []
    view = _finished(c, _start(c))
    assert [r["label"] for r in view["runs"]] == ["source"] and view["cases"] == []
    assert c.post("/api/cases/run", json={"flow_path": "orders.yaml", "case_ids": ["TC-01"]}).status_code == 400


def test_deleting_every_case_from_the_ui_leaves_a_usable_file(client):
    c, tmp, _ = client
    ids = [x["id"] for x in c.get("/api/flow/orders.yaml/cases").get_json()["cases"]]
    res = _save(c, delete=ids)
    assert res.status_code == 200 and res.get_json()["cases"] == [] and "error" not in res.get_json()
    again = _save(c, upsert=[{"step": "upload", "title": "back again"}])
    assert again.status_code == 200 and again.get_json()["saved_ids"] == ["TC-01"]


# ── running only some steps of a case (picked on the page, never saved) ─────────

def test_case_steps_run_only_the_picked_steps_of_that_case(client):
    c, tmp, _ = client
    before = (tmp / "orders.cases.yaml").read_text(encoding="utf-8")
    view = _finished(c, _start(c, case_ids=["TC-01", "TC-02"], case_steps={"TC-01": ["upload"]}))
    by_label = {r["label"]: r for r in view["runs"]}
    tc1 = {s["name"]: s for s in by_label["TC-01"]["steps"]}
    assert tc1["upload"]["code"] == 200 and tc1["after"]["not_selected"] is True      # only the picked step ran
    tc2 = {s["name"]: s for s in by_label["TC-02"]["steps"]}
    assert tc2["upload"]["code"] == 400 and tc2["after"]["code"] == 200               # no picks: every step runs
    assert Stub.hits["/after"] == 1                                                   # TC-02 only
    assert Stub.hits["/auth"] == 1 and Stub.hits["/lead"] == 1                        # the shared setup is untouched
    assert {g["id"]: g["outcome"] for g in view["cases"]} == {"TC-01": "PASS", "TC-02": "PASS"}
    assert (tmp / "orders.cases.yaml").read_text(encoding="utf-8") == before          # nothing was written to the file


def test_picking_the_checked_step_out_gives_not_run(client):
    c, _, _ = client
    view = _finished(c, _start(c, case_ids=["TC-01"], case_steps={"TC-01": ["after"]}))
    grade = view["cases"][0]
    assert grade["outcome"] == "NOT_RUN" and "did not run" in grade["reason"]


def test_a_case_steps_list_in_the_file_narrows_the_picks_further(client):
    c, _, _ = client
    # TC-03 only ever runs `upload`; picking `upload` and `after` still runs just `upload`.
    view = _finished(c, _start(c, case_ids=["TC-03"], case_steps={"TC-03": ["upload", "after"]}))
    steps = {s["name"]: s for s in view["runs"][0]["steps"]}
    assert steps["upload"]["code"] == 200 and steps["after"]["not_selected"] is True


@rows_as_one_test("case_steps, fragment", [
    ({"TC-01": []}, "non-empty list"), ({"TC-01": "upload"}, "non-empty list"), ([["TC-01", "upload"]], "map a case id"),
    ({"TC-01": [3]}, "non-empty list"), ({"TC-02": ["upload"]}, "not one of the cases being run"),
    ({"TC-01": ["nope"]}, "not steps of this flow"), ({"TC-01": ["auth"]}, "setup steps"),
    ({"TC-03": ["after"]}, "none of the picked steps would run"),
])
def test_case_steps_input_is_validated(client, case_steps, fragment):
    c, _, _ = client
    ids = ["TC-03"] if "TC-03" in case_steps else ["TC-01"]
    res = c.post("/api/cases/run", json={"flow_path": "orders.yaml", "case_ids": ids, "case_steps": case_steps})
    assert res.status_code == 400 and fragment in res.get_json()["error"], res.get_json()


def test_cases_page_supports_ctrl_click_and_drag_to_pick_steps():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "api_chain_runner/ui"
    js = (root / "static/cases_page.js").read_text(encoding="utf-8")
    html = (root / "templates/cases.html").read_text(encoding="utf-8")
    css = (root / "static/style.css").read_text(encoding="utf-8")
    assert 'id="tc-pickbar"' in html
    for needle in ("function togglePickFromEvent(", "function setupMarquee()", "function pickWarnings()", "case_steps",
                   "e.ctrlKey || e.metaKey", '"contextmenu"', "suppressClick", "const pickedSteps ="):
        assert needle in js, needle
    assert ".tc-cell.is-picked" in css and ".tc-banner-pick" in css and ".select-marquee" in css
    assert "user-select: none" not in css


# ── Results panel: every response of the last run, one row per case, one column per step ──

def test_responses_endpoint_gives_a_one_line_preview_of_every_step_of_every_run(client):
    c, _, _ = client
    batch = _start(c, case_ids=["TC-01", "TC-02"])
    view = _finished(c, batch)
    data = c.get(f"/api/cases/{batch}/responses").get_json()["previews"]
    ids = [view["setup"]["run_id"]] + [r["run_id"] for r in view["runs"]]
    assert set(data) == set(ids)                                       # the setup run and every case's run
    tc2 = data[next(r["run_id"] for r in view["runs"] if r["label"] == "TC-02")]
    assert len(tc2) == 4 and all("\n" not in p for p in tc2)           # auth, create-lead, upload, after: one line each
    assert json_loads(tc2[2])["message"] == "bad doc type"             # TC-02's upload was rejected
    assert all(len(p) <= 180 for runs in data.values() for p in runs)
    assert c.get("/api/cases/nope/responses").status_code == 404


def json_loads(text):
    import json
    return json.loads(text)


def test_long_bodies_are_cut_to_a_short_preview(client):
    from api_chain_runner.ui.server import _body_preview
    long_body = '{"items": [' + ", ".join(str(n) for n in range(500)) + "]}"
    preview = _body_preview({"response_body": long_body})
    assert len(preview) == 180 and preview.endswith("…")
    assert _body_preview({"response_body": '{\n  "a": 1,\n  "b": [1, 2]\n}'}) == '{"a": 1, "b": [1, 2]}'
    assert _body_preview({"response_body": "plain   text\n  here"}) == "plain text here"
    assert _body_preview({"response_body": ""}) == "" and _body_preview({}) == ""


def test_cases_page_has_a_results_panel_and_no_result_column(client):
    from pathlib import Path
    c, _, _ = client
    html = c.get("/flow/orders.yaml/cases").get_data(as_text=True)
    for needle in ('id="tc-results"', 'id="tc-res-table"', 'id="tc-res-csv"', 'id="tc-res-wrap-text"', 'id="tc-res-empty"'):
        assert needle in html, needle
    assert html.index('id="tc-hint"') < html.index('id="tc-results"')        # the panel sits below the table
    root = Path(__file__).resolve().parents[1] / "api_chain_runner/ui"
    js = (root / "static/cases_page.js").read_text(encoding="utf-8")
    css = (root / "static/style.css").read_text(encoding="utf-8")
    for needle in ("function renderResults()", "function resCellHtml(", "function loadPreviews()", "/responses", "function verdictHtml("):
        assert needle in js, needle
    assert "tc-th-result" not in js and "tc-td-result" not in js and "resultEls" not in js
    assert ".tc-res-cell" in css and ".tc-th-result" not in css and ".tc-td-result" not in css


# ── Last run is part of the Results panel; type hints under checks ──────────────

def test_last_run_card_is_merged_into_the_results_panel(client):
    from pathlib import Path
    c, _, _ = client
    html = c.get("/flow/orders.yaml/cases").get_data(as_text=True)
    assert 'id="tc-summary"' not in html and "Last run" not in html
    results = html[html.index('id="tc-results"'):]
    for needle in ('id="tc-rerun"', 'id="tc-chart"', 'id="tc-sum-csv"', 'id="tc-res-csv"', 'id="tc-res-bar"'):
        assert needle in results, needle
    root = Path(__file__).resolve().parents[1] / "api_chain_runner/ui"
    css = (root / "static/style.css").read_text(encoding="utf-8")
    assert ".tc-summary" not in css and ".tc-sum-" not in css and ".tc-res-bar" in css
    tour = (root / "static/about.js").read_text(encoding="utf-8")
    assert "#tc-summary" not in tour and "#tc-results" in tour


def test_check_and_condition_type_hints_are_wired_on_both_pages(client):
    from pathlib import Path
    c, _, _ = client
    root = Path(__file__).resolve().parents[1] / "api_chain_runner/ui"
    for url, js_name in (("/flow/orders.yaml/cases", "cases_page.js"), ("/flow/orders.yaml", "flow.js")):
        html = c.get(url).get_data(as_text=True)
        assert "typehint.js" in html and html.index("typehint.js") < html.index(js_name), url
    hints = (root / "static/typehint.js").read_text(encoding="utf-8")
    for needle in ("window.ACRTypes", "function valueAt(", "function describe(", "letter by letter", "is_null or is_not_null"):
        assert needle in hints, needle
    cases = (root / "static/cases_page.js").read_text(encoding="utf-8")
    flow = (root / "static/flow.js").read_text(encoding="utf-8")
    assert "function fillCheckHints(" in cases and "function paintCheckHint(" in cases and 'class="type-hint' in cases
    assert "function paintConditionHint(" in flow and "condition-type-hint" in flow
    assert "tc-types" in cases and ".type-hint" in (root / "static/style.css").read_text(encoding="utf-8")


def test_cases_page_has_one_add_test_case_button_in_the_header(client):
    from pathlib import Path
    c, _, _ = client
    html = c.get("/flow/orders.yaml/cases").get_data(as_text=True)
    assert html.count('id="tc-add"') == 1                       # the header button
    root = Path(__file__).resolve().parents[1] / "api_chain_runner/ui"
    js = (root / "static/cases_page.js").read_text(encoding="utf-8")
    assert "tc-add-row" not in js and "<tfoot" not in js        # no second button under the table
    assert 'id="tc-add-first"' in html                          # the empty page keeps its own "Add your first test case"


def test_cases_page_uses_the_same_manual_step_card_as_the_flow_page(client):
    from pathlib import Path
    c, _, _ = client
    html = c.get("/flow/orders.yaml/cases").get_data(as_text=True)
    assert "tc-manual-modal" not in html and html.index("manual_overlay.js") < html.index("cases_page.js")
    flow_html = c.get("/flow/orders.yaml").get_data(as_text=True)
    assert html.count("manual_overlay.js") == 1 and flow_html.index("manual_overlay.js") < flow_html.index("flow.js")
    root = Path(__file__).resolve().parents[1] / "api_chain_runner/ui"
    page = (root / "static/cases_page.js").read_text(encoding="utf-8")
    flow = (root / "static/flow.js").read_text(encoding="utf-8")
    shared = (root / "static/manual_overlay.js").read_text(encoding="utf-8")
    # one implementation: both pages call it, neither builds its own card
    assert "ACRManual.showManualOverlay(" in page and "ACRManual.showManualOverlay(" in flow
    for own_card in ('className = "manual-card"', "manual-inputs", "manual-ref-row", "manual-done-btn"):
        assert own_card not in page and own_card not in flow, own_card
    for needle in ('className = "manual-card"', 'btn.className = "btn btn-primary manual-done-btn"', "renderBoundedValue(v,", "options.onLater", "options.onStop", "/manual-done"):
        assert needle in shared, needle
    assert "tc-manual" not in (root / "static/style.css").read_text(encoding="utf-8")


# ── Stop on one case's manual step ends only that case ──────────────────────────

def test_stopping_one_waiting_case_leaves_the_others_running(tmp_path, stub, monkeypatch):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(MANUAL_FLOW.format(port=stub), encoding="utf-8")
    (tmp_path / "orders.cases.yaml").write_text(MANUAL_CASES, encoding="utf-8")
    monkeypatch.setattr(server, "_flow_dir", str(tmp_path))
    server._batches.clear()
    c = server.app.test_client()
    batch = _start(c, case_ids=["A", "B"], parallel=4)
    both = _wait(c, batch, lambda v: all(r["waiting_manual"] for r in v["runs"]))
    first, second = both["runs"]

    assert c.post(f"/api/run/{first['run_id']}/stop").status_code == 200               # stop only the first case
    mid = _wait(c, batch, lambda v: v["runs"][0]["status"] == "stopped")
    assert mid["active"] and mid["stop_requested"] is False and mid["status"] == "running"
    assert mid["runs"][1]["waiting_manual"] and mid["runs"][1]["status"] == "running"   # the other case still waits for its own click
    grades = {g["id"]: g for g in mid["cases"]}
    assert grades["A"]["outcome"] == "NOT_RUN" and "stopped by user at step 'confirm'" in grades["A"]["reason"]
    assert grades["B"]["outcome"] == "PENDING"

    assert c.post(f"/api/run/{second['run_id']}/manual-done", json={"seq": second["manual"]["manual_seq"]}).status_code == 200
    done = _finished(c, batch)
    assert {g["id"]: g["outcome"] for g in done["cases"]} == {"A": "NOT_RUN", "B": "PASS"}
    assert done["stop_requested"] is False and done["status"] == "finished"
    assert c.post(f"/api/run/{first['run_id']}/stop").status_code == 404              # already ended


def test_stopping_every_case_still_ends_the_whole_batch(tmp_path, stub, monkeypatch):  # noqa: F811
    (tmp_path / "orders.yaml").write_text(MANUAL_FLOW.format(port=stub), encoding="utf-8")
    (tmp_path / "orders.cases.yaml").write_text(MANUAL_CASES, encoding="utf-8")
    monkeypatch.setattr(server, "_flow_dir", str(tmp_path))
    server._batches.clear()
    c = server.app.test_client()
    batch = _start(c, case_ids=["A", "B"], parallel=4)
    _wait(c, batch, lambda v: all(r["waiting_manual"] for r in v["runs"]))
    assert c.post(f"/api/cases/{batch}/stop").status_code == 200
    done = _finished(c, batch)
    assert done["stop_requested"] is True and {r["status"] for r in done["runs"]} == {"stopped"}
    assert {g["outcome"] for g in done["cases"]} == {"NOT_RUN"}


def test_the_cases_page_stop_on_a_manual_card_is_per_case():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "api_chain_runner/ui/static"
    page = (root / "cases_page.js").read_text(encoding="utf-8")
    shared = (root / "manual_overlay.js").read_text(encoding="utf-8")
    assert "onStop: () => askStop(run)" in page and "function stopOneCase(run)" in page and "/stop`" in page
    assert 'control("stop")' in page and "askStop(null)" in page                       # the top-bar Stop still ends every case
    assert "options.stopLabel" in shared
