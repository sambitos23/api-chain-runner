"""Requests page: collections of saved single requests, history, and sending."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import yaml

from api_chain_runner.ui import requests_space, server

UI = Path(__file__).resolve().parents[1] / "api_chain_runner" / "ui"
H = {"X-ACR-Request": "1"}


class Echo(BaseHTTPRequestHandler):
    def _reply(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.dumps({"method": self.command, "path": self.path, "headers": dict(self.headers),
                           "body": self.rfile.read(n).decode() if n else ""}).encode()
        self.send_response(404 if self.path.startswith("/missing") else 200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _reply

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def echo_url():
    srv = HTTPServer(("127.0.0.1", 0), Echo)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.fixture
def client(tmp_path, monkeypatch):
    store = tmp_path / "store"
    flows = tmp_path / "flows"
    flows.mkdir()
    monkeypatch.setenv("ACR_REQUESTS_DIR", str(store))
    monkeypatch.setattr(server, "_flow_dir", str(flows))
    server.app.config["TESTING"] = True
    c = server.app.test_client()
    c.store, c.flows = store, flows
    return c


def make_collection(client, name="Payments"):
    res = client.post("/api/collections", json={"name": name}, headers=H)
    assert res.status_code == 201, res.get_json()
    return res.get_json()


def test_page_renders_three_tiles_with_stats_in_the_response(client):
    html = client.get("/requests").get_data(as_text=True)
    assert '<body class="rq-page">' in html
    assert "requests.js" in html and 'href="/requests" class="nav-item active"' in html
    assert [n for n in ("01", "02", "03", "04") if f'<span class="rq-no">{n}</span>' in html] == ["01", "02", "03"]
    response = html.split('class="rq-tile rq-response"', 1)[1]
    for stat in ("rq-stat-status", "rq-stat-time", "rq-stat-size"):
        assert f'id="{stat}"' in response  # compact strip in the response header, not separate tiles
    assert "rq-stats" not in html and "rq-ring" not in html


def test_every_page_links_to_requests():
    for name in ("index.html", "flow.html", "cases.html", "docs.html", "editor.html", "about.html", "requests.html"):
        assert 'href="/requests"' in (UI / "templates" / name).read_text(), name


def test_requests_page_uses_the_app_blue_and_glass_tiles():
    css = (UI / "static/style.css").read_text()
    block = css[css.index("/* ── Requests page:"):]
    assert "--accent:" not in block and "#ff6b2c" not in block  # same blue accent as the rest of the app
    tile = block.split(".rq-tile {", 1)[1].split("}", 1)[0]
    assert "backdrop-filter: blur(22px)" in tile and "var(--rq-glass)" in tile
    assert ".rq-tile::before" in block  # corner brackets
    # Solid dark backdrop: no colour blobs or gradient wash behind the page.
    assert "rq-ambient" not in block and "background: var(--rq-bg); background-image: none;" in block
    html = (UI / "templates/requests.html").read_text()
    assert 'id="rq-scope"' in html and 'id="rq-live"' in html and "rq-ambient" not in html


def test_folder_fan_stays_inside_the_folder():
    css = (UI / "static/style.css").read_text()
    rule = css.split(".folder-file {", 1)[1].split("}", 1)[0]
    # The fan's total spread is fixed (34% of a sheet), so more files pack closer instead of spilling out.
    assert "--step: calc(34% / var(--gaps));" in rule


def test_writes_need_the_app_header_and_same_origin(client):
    assert client.post("/api/collections", json={"name": "x"}).status_code == 403
    res = client.post("/api/collections", json={"name": "x"}, headers={**H, "Origin": "http://evil.example"})
    assert res.status_code == 403
    assert client.post("/api/requests/send", json={"url": "http://x"}).status_code == 403
    assert not client.store.exists()


def test_collection_and_request_crud_lives_outside_the_flow_dir(client):
    col = make_collection(client)
    saved = client.post(f"/api/collections/{col['id']}/requests", headers=H, json={
        "name": "  Create   order ", "method": "post", "url": " https://api.example.com/orders ",
        "headers": [{"key": "Authorization", "value": "Bearer ${ENV:TOKEN}"}, {"key": "", "value": ""}],
        "body_mode": "json", "body": '{"amount": 10}',
    }).get_json()
    assert saved["id"].startswith("r_") and saved["name"] == "Create order" and saved["method"] == "POST"
    assert saved["url"] == "https://api.example.com/orders"
    assert saved["headers"] == [{"key": "Authorization", "value": "Bearer ${ENV:TOKEN}", "enabled": True}]

    file = client.store / "collections" / f"{col['id']}.yaml"
    doc = yaml.safe_load(file.read_text())
    assert doc["name"] == "Payments" and doc["requests"][0]["name"] == "Create order"
    assert list(client.flows.iterdir()) == []  # nothing is written next to the flows

    updated = client.put(f"/api/collections/{col['id']}/requests/{saved['id']}", headers=H,
                         json={**saved, "name": "Create order v2"}).get_json()
    assert updated["id"] == saved["id"] and updated["name"] == "Create order v2"
    assert client.patch(f"/api/collections/{col['id']}", headers=H, json={"name": "Pay"}).get_json()["name"] == "Pay"

    listed = client.get("/api/collections").get_json()
    assert listed["store"] == str(client.store)
    assert [c["name"] for c in listed["collections"]] == ["Pay"]
    assert listed["collections"][0]["requests"][0]["name"] == "Create order v2"

    assert client.delete(f"/api/collections/{col['id']}/requests/{saved['id']}", headers=H).status_code == 200
    assert client.get("/api/collections").get_json()["collections"][0]["requests"] == []
    assert client.delete(f"/api/collections/{col['id']}", headers=H).status_code == 200
    assert not file.exists()


def test_invalid_input_is_rejected(client):
    col = make_collection(client)
    url = f"/api/collections/{col['id']}/requests"
    assert client.post(url, headers=H, json={"method": "BREW", "url": "x"}).status_code == 400
    assert client.post(url, headers=H, json={"body_mode": "xml"}).status_code == 400
    assert client.post(url, headers=H, json={"headers": "nope"}).status_code == 400
    assert client.post(url, headers=H, json={"name": "n" * 500}).status_code == 400
    # Ids are checked, so a path cannot reach files outside the store.
    assert client.patch("/api/collections/..%2F..%2Fetc", headers=H, json={"name": "x"}).status_code == 404
    assert client.delete("/api/collections/c_zzzzzzzz", headers=H).status_code == 404
    assert client.delete(f"/api/collections/{col['id']}/requests/r_00000000", headers=H).status_code == 404


def test_a_broken_collection_file_does_not_hide_the_others(client):
    make_collection(client, "Good")
    (client.store / "collections" / "c_0badf11e.yaml").write_text("{ not: [valid yaml")
    assert [c["name"] for c in client.get("/api/collections").get_json()["collections"]] == ["Good"]


def test_send_resolves_env_values_and_records_history(client, echo_url, monkeypatch):
    monkeypatch.setenv("RQ_TEST_TOKEN", "abc123")
    res = client.post("/api/requests/send", headers=H, json={
        "name": "Echo", "method": "GET", "url": echo_url + "/items?limit=5",
        "headers": [{"key": "Authorization", "value": "Bearer ${ENV:RQ_TEST_TOKEN}"},
                    {"key": "X-Off", "value": "1", "enabled": False}],
    })
    out = res.get_json()
    assert res.status_code == 200 and out["status_code"] == 200 and out["success"] is True
    echoed = json.loads(out["response_body"])
    assert echoed["path"] == "/items?limit=5"
    assert echoed["headers"]["Authorization"] == "Bearer abc123"
    assert "X-Off" not in echoed["headers"]
    assert out["size_bytes"] > 0 and out["duration_ms"] >= 0

    hist = client.get("/api/requests/history").get_json()["history"]
    assert len(hist) == 1 and hist[0]["status_code"] == 200
    assert hist[0]["request"]["headers"][0]["value"] == "Bearer ${ENV:RQ_TEST_TOKEN}"  # stored unresolved
    assert hist[0]["response_body"] == out["response_body"]
    assert client.delete("/api/requests/history", headers=H).status_code == 200
    assert client.get("/api/requests/history").get_json()["history"] == []


def test_send_bodies(client, echo_url):
    def send(**spec):
        return client.post("/api/requests/send", headers=H, json={"method": "POST", "url": echo_url + "/x", **spec})

    out = json.loads(send(body_mode="json", body='{"a": 1}').get_json()["response_body"])
    assert json.loads(out["body"]) == {"a": 1}
    out = json.loads(send(body_mode="urlencoded", fields=[{"key": "a", "value": "1 2"}],
                          headers=[{"key": "Content-Type", "value": "text/plain"}]).get_json()["response_body"])
    assert out["body"] == "a=1+2" and out["headers"]["Content-Type"] == "application/x-www-form-urlencoded"
    out = json.loads(send(body_mode="form", fields=[{"key": "note", "value": "hi"}]).get_json()["response_body"])
    assert out["headers"]["Content-Type"].startswith("multipart/form-data") and "hi" in out["body"]

    bad = send(body_mode="json", body="{oops")
    assert bad.status_code == 400 and "valid JSON" in bad.get_json()["error"]
    assert send(url="").status_code == 400


def test_form_data_uploads_a_picked_file_and_a_file_by_path(client, echo_url, tmp_path):
    local = tmp_path / "report.csv"
    local.write_text("a,b\n1,2\n")
    meta = {"method": "POST", "url": echo_url + "/upload", "body_mode": "form", "fields": [
        {"key": "note", "value": "hi"},
        {"key": "doc", "type": "file", "file_name": "photo.png", "upload": "file_0"},
        {"key": "sheet", "type": "file", "value": str(local)},
    ]}
    res = client.post("/api/requests/send", headers=H, content_type="multipart/form-data", data={
        "meta": json.dumps(meta), "file_0": (__import__("io").BytesIO(b"PNGDATA"), "photo.png")})
    out = res.get_json()
    assert res.status_code == 200, out
    body = json.loads(out["response_body"])["body"]
    assert 'name="doc"; filename="photo.png"' in body and "PNGDATA" in body
    assert 'name="sheet"; filename="report.csv"' in body and "1,2" in body
    assert 'name="note"' in body and "hi" in body
    hist = client.get("/api/requests/history").get_json()["history"][0]["request"]["fields"]
    assert hist[1] == {"key": "doc", "value": "", "enabled": True, "type": "file", "file_name": "photo.png"}  # no upload id kept


def test_file_rows_are_saved_without_upload_ids(client):
    col = make_collection(client)
    saved = client.post(f"/api/collections/{col['id']}/requests", headers=H, json={
        "method": "POST", "url": "http://x", "body_mode": "form",
        "fields": [{"key": "doc", "type": "file", "file_name": "a.pdf", "upload": "file_0"}]}).get_json()
    assert saved["fields"] == [{"key": "doc", "value": "", "enabled": True, "type": "file", "file_name": "a.pdf"}]


def test_file_problems_are_explained(client, echo_url):
    def send(fields, mode="form", files=None):
        if files is None:
            return client.post("/api/requests/send", headers=H, json={"method": "POST", "url": echo_url, "body_mode": mode, "fields": fields})
        return client.post("/api/requests/send", headers=H, content_type="multipart/form-data",
                           data={"meta": json.dumps({"method": "POST", "url": echo_url, "body_mode": mode, "fields": fields}), **files})

    assert "File not found" in send([{"key": "f", "type": "file", "value": "/no/such/file.bin"}]).get_json()["error"]
    assert "again" in send([{"key": "f", "type": "file", "file_name": "gone.pdf"}]).get_json()["error"]
    assert "not uploaded" in send([{"key": "f", "type": "file", "upload": "file_9"}], files={}).get_json()["error"]
    assert "Form-data" in send([{"key": "f", "type": "file", "value": __file__}], mode="urlencoded").get_json()["error"]


def test_unset_env_variable_gets_a_clear_message(client, echo_url, monkeypatch):
    monkeypatch.delenv("RQ_NOT_SET_TOKEN", raising=False)
    res = client.post("/api/requests/send", headers=H, json={
        "method": "GET", "url": echo_url + "/x", "headers": [{"key": "Authorization", "value": "${ENV:RQ_NOT_SET_TOKEN}"}]})
    assert res.status_code == 400
    assert res.get_json()["error"].startswith("Environment variable not set: RQ_NOT_SET_TOKEN.")
    hist = client.get("/api/requests/history").get_json()["history"]  # the failed attempt is still listed
    assert len(hist) == 1 and hist[0]["status_code"] == 0 and "RQ_NOT_SET_TOKEN" in hist[0]["error"]


def test_failed_status_is_reported_not_raised(client, echo_url):
    out = client.post("/api/requests/send", headers=H, json={"method": "GET", "url": echo_url + "/missing"}).get_json()
    assert out["status_code"] == 404 and out["success"] is False


def test_history_keeps_the_latest_fifty(tmp_path, monkeypatch):
    monkeypatch.setenv("ACR_REQUESTS_DIR", str(tmp_path))
    for n in range(requests_space.MAX_HISTORY + 5):
        requests_space.add_history({"id": f"h_{n}", "request": {}})
    items = requests_space.list_history()
    assert len(items) == requests_space.MAX_HISTORY and items[0]["id"] == f"h_{requests_space.MAX_HISTORY + 4}"


def test_delete_one_history_entry(client):
    for n in range(3):
        requests_space.add_history({"id": f"h_{n}", "request": {}})
    assert client.delete("/api/requests/history/h_1").status_code == 403
    assert client.delete("/api/requests/history/h_1", headers=H).get_json() == {"success": True}
    assert [i["id"] for i in requests_space.list_history()] == ["h_2", "h_0"]
    assert client.delete("/api/requests/history/missing", headers=H).status_code == 200


def test_collection_auth_headers_variables_and_inherit_send(client, monkeypatch):
    col = make_collection(client, "Payments")
    patched = client.patch(f"/api/collections/{col['id']}", headers=H, json={
        "description": "Core REST endpoints",
        "auth": {"type": "bearer", "token": "{{apiToken}}"},
        "headers": [
            {"key": "X-Client", "value": "web", "enabled": True},
            {"key": "X-Override", "value": "col-val", "enabled": True},
        ],
        "variables": [
            {"key": "baseUrl", "value": "https://api.example.com", "enabled": True},
            {"key": "apiToken", "value": "secret-tok", "enabled": True},
        ],
    }).get_json()
    assert patched["auth"] == {"type": "bearer", "token": "{{apiToken}}"}
    assert patched["description"] == "Core REST endpoints"

    captured = {}

    class FakeResp:
        status_code = 200
        headers = {"Content-Type": "application/json", "Set-Cookie": "sid=xyz; Path=/; HttpOnly"}

        def json(self):
            return {"ok": True}

    def fake_request(**kw):
        captured.update(kw)
        return FakeResp()

    monkeypatch.setattr("api_chain_runner.executor.requests.request", fake_request)

    res = client.post("/api/requests/send", headers=H, json={
        "collection_id": col["id"],
        "name": "Get order",
        "method": "POST",
        "url": "{{baseUrl}}/orders?ts={{$timestamp}}",
        "headers": [{"key": "X-Override", "value": "req-val", "enabled": True}],
        "auth": {"type": "inherit"},
        "body_mode": "raw",
        "raw_type": "xml",
        "body": "<order/>",
        "settings": {"timeout": 12, "follow_redirects": False, "verify_ssl": False},
    })
    assert res.status_code == 200, res.get_json()
    assert captured["url"].startswith("https://api.example.com/orders?ts=")
    assert captured["headers"]["Authorization"] == "Bearer secret-tok"
    assert captured["headers"]["X-Client"] == "web"
    assert captured["headers"]["X-Override"] == "req-val"
    assert captured["headers"]["Content-Type"] == "application/xml"
    assert captured["data"] == "<order/>"
    assert captured["timeout"] == 12
    assert captured["allow_redirects"] is False
    assert captured["verify"] is False


def test_postman_export_and_reimport_preserves_collection_auth_and_vars(client):
    col = make_collection(client, "Orders")
    client.patch(f"/api/collections/{col['id']}", headers=H, json={
        "description": "Order API",
        "auth": {"type": "bearer", "token": "${ENV:TOKEN}"},
        "variables": [{"key": "baseUrl", "value": "https://orders.example.com", "enabled": True}],
    })
    client.post(f"/api/collections/{col['id']}/requests", headers=H, json={
        "name": "List orders", "method": "GET", "url": "{{baseUrl}}/v1/orders", "auth": {"type": "inherit"},
    })
    exp = client.get(f"/api/collections/{col['id']}/export?download=1")
    assert exp.status_code == 200
    assert "attachment" in exp.headers["Content-Disposition"]
    pm_doc = json.loads(exp.get_data(as_text=True))
    assert pm_doc["info"]["name"] == "Orders"
    assert pm_doc["auth"]["type"] == "bearer"
    assert pm_doc["variable"][0]["key"] == "baseUrl"
    assert "auth" not in pm_doc["item"][0]["request"]  # inherited

    reimported = client.post("/api/requests/import", headers=H, json={"text": json.dumps(pm_doc)}).get_json()
    assert reimported["collection"]["auth"] == {"type": "bearer", "token": "${ENV:TOKEN}"}
    assert reimported["collection"]["variables"][0]["key"] == "baseUrl"


def test_history_stores_and_truncates_previous_response(client, monkeypatch):
    class FakeResp:
        def __init__(self, text):
            self.status_code = 201
            self.headers = {"Content-Type": "application/json", "X-Req": "ok"}
            self._text = text

        def json(self):
            return {"data": self._text}

    monkeypatch.setattr("api_chain_runner.executor.requests.request", lambda **kw: FakeResp("hello"))
    res = client.post("/api/requests/send", headers=H, json={"method": "GET", "url": "https://api.example.com/small"})
    assert res.status_code == 200

    big = "x" * (requests_space.MAX_HISTORY_BODY + 500)
    monkeypatch.setattr("api_chain_runner.executor.requests.request", lambda **kw: FakeResp(big))
    res2 = client.post("/api/requests/send", headers=H, json={"method": "GET", "url": "https://api.example.com/big"})
    assert res2.status_code == 200

    hist = client.get("/api/requests/history").get_json()["history"]
    assert len(hist) == 2
    newest, oldest = hist[0], hist[1]
    assert oldest["status_code"] == 201
    assert '"data": "hello"' in oldest["response_body"]
    assert oldest["response_headers"]["X-Req"] == "ok"
    assert "response_truncated" not in oldest

    assert newest["response_truncated"] is True
    assert len(newest["response_body"]) == requests_space.MAX_HISTORY_BODY
