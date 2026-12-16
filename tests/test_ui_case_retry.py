"""Test cases results: a step that hit a timeout or unexpected error can be retried, and the case continues from it."""
from __future__ import annotations
import http.server
import threading
import time
from pathlib import Path
import pytest
from api_chain_runner.ui import server
from tests.test_cases import FLOW, Stub

ROOT = Path(__file__).resolve().parents[1] / "api_chain_runner/ui"
CASES = """
setup: [auth, create-lead]
cases:
  - id: TC-01
    step: upload
    expect: {status: 200}
  - id: TC-02
    step: upload
    expect: {status: 400}
    changes: {upload: {query: {docType: PAN}}}
"""


class Flaky(Stub):
    """Like Stub, but /upload answers 504 (a gateway timeout) for its first ``failures`` calls."""
    failures = 1

    def _handle(self):
        if self.path.startswith("/upload"):
            with Stub.lock:
                n = Stub.hits.get("/upload", 0)
                flaky = n < Flaky.failures and "docType=PAN" not in self.path
                if flaky:
                    Stub.hits["/upload"] = n + 1
            if flaky:
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                return self._reply(504, {"message": "gateway timeout"})
        return Stub._handle(self)

    do_GET = do_POST = _handle


@pytest.fixture
def api(tmp_path, monkeypatch):
    Stub.hits = {}
    Flaky.failures = 1
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Flaky)
    threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    (tmp_path / "orders.yaml").write_text(FLOW.format(port=httpd.server_address[1]), encoding="utf-8")
    (tmp_path / "orders.cases.yaml").write_text(CASES, encoding="utf-8")
    monkeypatch.setattr(server, "_flow_dir", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    server._batches.clear()
    server._retry_contexts.clear()
    yield server.app.test_client()
    httpd.shutdown()


def _run(c, ids):
    res = c.post("/api/cases/run", json={"flow_path": "orders.yaml", "case_ids": ids})
    assert res.status_code == 200, res.get_json()
    return res.get_json()["batch_id"]


def _finished(c, batch):
    deadline = time.time() + 15
    while time.time() < deadline:
        view = c.get(f"/api/cases/{batch}").get_json()
        if not view["active"] and view["status"] == "finished":
            return view
        time.sleep(0.02)
    raise AssertionError(view)


def _retry(c, batch, run_id, step, **kw):
    return c.post(f"/api/cases/{batch}/retry", json={"run_id": run_id, "step_index": step}, **kw)


def test_retry_runs_the_failed_step_again_and_continues_from_it(api):
    c = api
    batch = _run(c, ["TC-01"])
    view = _finished(c, batch)
    case, run = view["cases"][0], view["runs"][0]
    assert case["outcome"] == "FAIL" and run["steps"][2]["code"] == 504 and run["can_retry"]
    assert Stub.hits["/auth"] == 1 and Stub.hits["/lead"] == 1
    res = _retry(c, batch, run["run_id"], 2)
    assert res.status_code == 200, res.get_json()
    view = _finished(c, batch)
    run = view["runs"][0]
    assert view["cases"][0]["outcome"] == "PASS"
    assert [s["code"] for s in run["steps"]] == [200, 200, 200, 200]
    assert Stub.hits["/upload"] == 2 and Stub.hits["/after"] == 2           # failed step and the one after it ran again
    assert Stub.hits["/auth"] == 1 and Stub.hits["/lead"] == 1               # earlier steps were not repeated
    assert not run["can_retry"]                                              # nothing failed any more


def test_a_step_that_fails_again_can_be_retried_again(api):
    Flaky.failures = 2
    c = api
    batch = _run(c, ["TC-01"])
    run = _finished(c, batch)["runs"][0]
    assert _retry(c, batch, run["run_id"], 2).status_code == 200
    view = _finished(c, batch)
    assert view["cases"][0]["outcome"] == "FAIL" and view["runs"][0]["can_retry"]     # 504 once more, still retryable
    assert _retry(c, batch, run["run_id"], 2).status_code == 200
    assert _finished(c, batch)["cases"][0]["outcome"] == "PASS"


def test_a_case_that_got_the_answer_it_expected_is_graded_pass_even_though_the_status_is_not_ok(api):
    c = api
    batch = _run(c, ["TC-02"])                      # expects the 400 it gets: the failed-looking step is the expected answer
    view = _finished(c, batch)
    assert view["cases"][0]["outcome"] == "PASS"
    run = view["runs"][0]
    assert run["steps"][2]["ok"] is False           # a 400 is not a success, but this case wanted it


def test_retry_rejects_steps_that_did_not_fail_and_bad_requests(api):
    c = api
    batch = _run(c, ["TC-01"])
    run = _finished(c, batch)["runs"][0]
    rid = run["run_id"]
    assert _retry(c, batch, rid, 3).status_code == 400                    # "after" succeeded
    assert _retry(c, batch, rid, 0).status_code == 400                    # shared setup is never retried
    assert _retry(c, batch, rid, 99).status_code == 400
    assert c.post(f"/api/cases/{batch}/retry", json={"run_id": rid}).status_code == 400
    assert _retry(c, batch, "nope-0", 2).status_code == 404
    assert c.post("/api/cases/zzzz/retry", json={"run_id": rid, "step_index": 2}).status_code == 404
    assert _retry(c, batch, rid, 2, headers={"Origin": "http://evil.example"}).status_code == 403
    assert Stub.hits["/upload"] == 1                                       # none of those re-sent anything


def test_results_page_shows_a_retry_button_on_hover_for_unsatisfied_failed_steps():
    js = (ROOT / "static/cases_page.js").read_text(encoding="utf-8")
    css = (ROOT / "static/style.css").read_text(encoding="utf-8")
    for needle in ("function canRetryCell(", 'class="tc-retry"', "/retry`", "step_index: i", 'e.target.closest(".tc-retry")',
                   'g.outcome === "PASS"', "st.run.can_retry"):
        assert needle in js, needle
    assert ".tc-res-cell:hover .tc-retry" in css and ".tc-res-cell:focus-within .tc-retry" in css
