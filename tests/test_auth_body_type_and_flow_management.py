"""Step auth and body_type, importing auth from Postman / OpenAPI / cURL, and the flow menu
(rename, duplicate, delete, export)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import yaml

from api_chain_runner.executor import StepExecutor
from api_chain_runner.models import ConfigurationError, normalize_auth
from api_chain_runner.runner import ChainRunner
from api_chain_runner.ui import flow_export, requests_space, server
from api_chain_runner.ui.requests_import import parse_import

H = {"X-ACR-Request": "1"}


# ── normalize_auth ────────────────────────────────────────────────────
def test_normalize_auth_forms():
    assert normalize_auth(None) is None and normalize_auth({"type": "none"}) is None and normalize_auth("") is None
    assert normalize_auth({"type": "Bearer", "token": "t", "junk": 1}) == {"type": "bearer", "token": "t"}
    assert normalize_auth({"type": "basic", "username": "u"}) == {"type": "basic", "username": "u", "password": ""}
    assert normalize_auth({"type": "apikey", "key": "k", "value": "v"}) == {"type": "apikey", "key": "k", "value": "v", "in": "header"}


@pytest.mark.parametrize("bad", [
    "bearer", {"type": "oauth9"}, {"type": "bearer"}, {"type": "bearer", "token": ["x"]},
    {"type": "basic", "password": "p"}, {"type": "apikey", "key": "k", "in": "body"}, {"type": "apikey", "value": "v"},
])
def test_normalize_auth_rejects(bad):
    with pytest.raises(ConfigurationError):
        normalize_auth(bad)


def test_flow_yaml_auth_and_body_type_are_loaded_and_validated(tmp_path):
    good = tmp_path / "g.yaml"
    good.write_text("chain:\n  - name: a\n    url: https://h\n    method: POST\n    body_type: form\n"
                    "    auth: {type: bearer, token: '${ENV:T}'}\n")
    step = ChainRunner(str(good)).steps[0]
    assert step.body_type == "form" and step.auth == {"type": "bearer", "token": "${ENV:T}"}
    bad = tmp_path / "b.yaml"
    bad.write_text("chain:\n  - name: a\n    url: https://h\n    method: GET\n    auth: {type: basic}\n")
    with pytest.raises(ConfigurationError):
        ChainRunner(str(bad))


# ── Applying auth ─────────────────────────────────────────────────────
def test_apply_auth_header_query_cookie_and_explicit_header_wins():
    apply = StepExecutor._apply_auth
    assert apply({}, {"type": "bearer", "token": "t"})[0] == {"Authorization": "Bearer t"}
    assert apply({}, {"type": "basic", "username": "me", "password": "pw"})[0] == {"Authorization": "Basic bWU6cHc="}
    assert apply({"authorization": "mine"}, {"type": "bearer", "token": "t"})[0] == {"authorization": "mine"}
    assert apply({}, {"type": "apikey", "key": "k", "value": "v", "in": "query"})[1] == {"k": "v"}
    assert apply({"Cookie": "a=1"}, {"type": "apikey", "key": "k", "value": "v", "in": "cookie"})[0] == {"Cookie": "a=1; k=v"}
    assert apply({}, {"type": "apikey", "key": "X-Key", "value": "v"})[0] == {"X-Key": "v"}
    assert apply({}, {"type": "digest", "username": "u", "password": "p"})[2] is not None
    assert apply({}, None) == ({}, None, None)


class Echo(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"path": self.path, "headers": dict(self.headers)}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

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
    flows = tmp_path / "flows"
    (flows / "sub").mkdir(parents=True)
    monkeypatch.setenv("ACR_REQUESTS_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("ACR_TEST_TOKEN", "from-env")
    monkeypatch.setattr(server, "_flow_dir", str(flows))
    server.app.config["TESTING"] = True
    c = server.app.test_client()
    c.flows = flows
    return c


def test_requests_page_sends_auth(client, echo_url):
    def send(auth, url="/x"):
        spec = {"method": "GET", "url": echo_url + url, "auth": auth}
        return json.loads(client.post("/api/requests/send", headers=H, json=spec).get_json()["response_body"])
    assert send({"type": "bearer", "token": "${ENV:ACR_TEST_TOKEN}"})["headers"]["Authorization"] == "Bearer from-env"
    assert send({"type": "apikey", "key": "api_key", "value": "v1", "in": "query"}, "/x?a=1")["path"] in ("/x?a=1&api_key=v1", "/x?api_key=v1&a=1")
    missing = client.post("/api/requests/send", headers=H, json={"method": "GET", "url": echo_url,
                                                                 "auth": {"type": "bearer", "token": "${ENV:NOPE_NOT_SET}"}})
    assert "NOPE_NOT_SET" in missing.get_json()["error"]
    bad = client.post("/api/requests/send", headers=H, json={"method": "GET", "url": echo_url, "auth": {"type": "bearer"}})
    assert bad.status_code == 400 and "token" in bad.get_json()["error"]


def test_auth_is_saved_with_a_request(client):
    col = client.post("/api/collections", headers=H, json={"name": "A"}).get_json()
    spec = {"name": "r", "method": "GET", "url": "https://h", "auth": {"type": "basic", "username": "u", "password": "${ENV:P}", "x": 1}}
    saved = client.post(f"/api/collections/{col['id']}/requests", headers=H, json=spec).get_json()
    assert saved["auth"] == {"type": "basic", "username": "u", "password": "${ENV:P}"}
    plain = client.post(f"/api/collections/{col['id']}/requests", headers=H, json={"name": "p", "url": "https://h"}).get_json()
    assert "auth" not in plain


# ── Importing auth ────────────────────────────────────────────────────
def test_curl_auth_options():
    assert parse_import("curl --digest -u a:b https://h")["requests"][0]["auth"] == {"type": "digest", "username": "a", "password": "b"}
    assert parse_import("curl --oauth2-bearer tok https://h")["requests"][0]["auth"] == {"type": "bearer", "token": "tok"}


def test_postman_auth_types():
    def item(name, auth=None):
        return {"name": name, "request": {"method": "GET", "url": "https://h/" + name, **({"auth": auth} if auth else {})}}
    doc = {"info": {"name": "C"}, "auth": {"type": "apikey", "apikey": [
        {"key": "key", "value": "X-Key"}, {"key": "value", "value": "{{k}}"}, {"key": "in", "value": "header"}]},
        "item": [
            item("inherited", {"type": "inherit"}),
            item("query", {"type": "apikey", "apikey": [{"key": "key", "value": "k"}, {"key": "value", "value": "v"}, {"key": "in", "value": "query"}]}),
            item("digest", {"type": "digest", "digest": [{"key": "username", "value": "u"}, {"key": "password", "value": "p"}]}),
            item("oauth", {"type": "oauth2", "oauth2": [{"key": "accessToken", "value": "{{tok}}"}]}),
            item("aws", {"type": "awsv4", "awsv4": []}),
        ]}
    out = parse_import(json.dumps(doc))
    auths = {r["name"]: r.get("auth") for r in out["requests"]}
    assert auths["inherited"] == {"type": "apikey", "key": "X-Key", "value": "${ENV:k}", "in": "header"}
    assert auths["query"]["in"] == "query"
    assert auths["digest"] == {"type": "digest", "username": "u", "password": "p"}
    assert auths["oauth"] == {"type": "bearer", "token": "${ENV:tok}"}
    assert auths["aws"] is None and any("awsv4" in w for w in out["warnings"])


def test_openapi_security_schemes():
    doc = {"openapi": "3.0.0", "servers": [{"url": "https://h"}],
           "components": {"securitySchemes": {
               "bearerAuth": {"type": "http", "scheme": "bearer"}, "basicAuth": {"type": "http", "scheme": "basic"},
               "ApiKey": {"type": "apiKey", "in": "query", "name": "key"}, "oidc": {"type": "openIdConnect"},
               "mtls": {"type": "mutualTLS"}}},
           "security": [{"bearerAuth": []}],
           "paths": {"/a": {"get": {}}, "/b": {"get": {"security": [{"basicAuth": []}]}},
                     "/c": {"get": {"security": [{"ApiKey": []}]}}, "/d": {"get": {"security": []}},
                     "/e": {"get": {"security": [{"mtls": []}, {"oidc": []}]}}}}
    out = parse_import(json.dumps(doc))
    auth = {r["url"].rsplit("/", 1)[1]: r.get("auth") for r in out["requests"]}
    assert auth["a"] == {"type": "bearer", "token": "${ENV:BEARERAUTH_TOKEN}"}
    assert auth["b"] == {"type": "basic", "username": "${ENV:BASICAUTH_USERNAME}", "password": "${ENV:BASICAUTH_PASSWORD}"}
    assert auth["c"] == {"type": "apikey", "key": "key", "value": "${ENV:APIKEY}", "in": "query"}
    assert auth["d"] is None and auth["e"] == {"type": "bearer", "token": "${ENV:OIDC_TOKEN}"}
    assert "BEARERAUTH_TOKEN" in out["variables"] and any("mutualTLS" in w for w in out["warnings"])
    swagger = {"swagger": "2.0", "host": "h", "securityDefinitions": {"b": {"type": "basic"}, "k": {"type": "apiKey", "in": "header", "name": "X-K"}},
               "paths": {"/a": {"get": {"security": [{"b": []}]}}, "/b": {"get": {"security": [{"k": []}]}}}}
    a, b = parse_import(json.dumps(swagger))["requests"]
    assert a["auth"]["type"] == "basic" and b["auth"] == {"type": "apikey", "key": "X-K", "value": "${ENV:K}", "in": "header"}


# ── Step editor endpoints ─────────────────────────────────────────────
def write_flow(client, name="demo", steps=None, folder=""):
    steps = steps or [{"name": "a", "url": "https://h/a", "method": "GET"}, {"name": "b", "url": "https://h/b", "method": "POST"}]
    path = client.flows / folder / f"{name}.yaml"
    path.write_text(yaml.safe_dump({"chain": steps}, sort_keys=False))
    return f"{folder + '/' if folder else ''}{name}.yaml"


def test_step_update_stores_and_clears_auth_and_body_type(client):
    flow = write_flow(client)
    url = f"/api/flow/{flow}/step/1"
    res = client.post(url, json={"updates": {"auth": {"type": "bearer", "token": "${a.token}"}, "body_type": "form"}})
    assert res.status_code == 200, res.get_json()
    step = yaml.safe_load((client.flows / flow).read_text())["chain"][1]
    assert step["auth"] == {"type": "bearer", "token": "${a.token}"} and step["body_type"] == "form"
    detail = client.get(f"/api/flow/{flow}").get_json()["steps"][1]
    assert detail["has_auth"] and detail["auth"]["type"] == "bearer" and detail["body_type"] == "form"
    assert client.post(url, json={"updates": {"auth": None, "body_type": "json"}}).status_code == 200
    step = yaml.safe_load((client.flows / flow).read_text())["chain"][1]
    assert "auth" not in step and "body_type" not in step
    assert client.post(url, json={"updates": {"auth": {"type": "bearer"}}}).status_code == 400
    assert client.post(url, json={"updates": {"body_type": "xml"}}).status_code == 400


def test_step_add_validates_auth(client):
    flow = write_flow(client)
    ok = client.post(f"/api/flow/{flow}/step", json={"step": {"name": "c", "url": "https://h/c", "method": "GET",
                                                               "auth": {"type": "basic", "username": "u"}, "body_type": "json"}})
    assert ok.status_code == 200
    step = yaml.safe_load((client.flows / flow).read_text())["chain"][2]
    assert step["auth"]["password"] == "" and "body_type" not in step
    bad = client.post(f"/api/flow/{flow}/step", json={"step": {"name": "d", "url": "u", "method": "GET", "auth": {"type": "x"}}})
    assert bad.status_code == 400


# ── Rename / duplicate / delete ───────────────────────────────────────
def test_rename_moves_companion_files(client):
    flow = write_flow(client, "old", folder="sub")
    (client.flows / "sub" / "old.doc.yaml").write_text("title: t\n")
    (client.flows / "sub" / "old.cases.yaml").write_text("cases: []\n")
    assert client.post(f"/api/flow/{flow}/rename", json={"name": "x"}).status_code == 403
    out = client.post(f"/api/flow/{flow}/rename", headers=H, json={"name": "New Name.yaml"}).get_json()
    assert out["path"] == "sub/New_Name.yaml"
    names = sorted(p.name for p in (client.flows / "sub").iterdir())
    assert names == ["New_Name.cases.yaml", "New_Name.doc.yaml", "New_Name.yaml"]


def test_rename_refuses_clashes_and_bad_names(client):
    write_flow(client, "a")
    write_flow(client, "b")
    assert "already exists" in client.post("/api/flow/a.yaml/rename", headers=H, json={"name": "b"}).get_json()["error"]
    assert client.post("/api/flow/a.yaml/rename", headers=H, json={"name": "///"}).status_code == 400
    assert client.post("/api/flow/nope.yaml/rename", headers=H, json={"name": "z"}).status_code == 404
    assert client.post("/api/flow/a.yaml/rename", headers=H, json={"name": "a"}).status_code == 200
    assert client.post("/api/flow/../x.yaml/rename", headers=H, json={"name": "z"}).status_code in (404,)


def test_duplicate_copies_flow_docs_and_cases(client):
    flow = write_flow(client, "orig")
    (client.flows / "orig.cases.yaml").write_text("cases: []\n")
    first = client.post(f"/api/flow/{flow}/duplicate", headers=H, json={}).get_json()["path"]
    second = client.post(f"/api/flow/{flow}/duplicate", headers=H, json={}).get_json()["path"]
    named = client.post(f"/api/flow/{flow}/duplicate", headers=H, json={"name": "mine"}).get_json()["path"]
    assert (first, second, named) == ("orig_copy.yaml", "orig_copy2.yaml", "mine.yaml")
    assert (client.flows / "orig_copy.cases.yaml").is_file() and not (client.flows / "mine.doc.yaml").exists()
    assert yaml.safe_load((client.flows / "mine.yaml").read_text()) == yaml.safe_load((client.flows / flow).read_text())
    assert client.post(f"/api/flow/{flow}/duplicate", headers=H, json={"name": "mine"}).status_code == 400
    assert {f["path"] for f in client.get("/api/flows").get_json()} == {"orig.yaml", "orig_copy.yaml", "orig_copy2.yaml", "mine.yaml"}


def test_delete_removes_flow_and_companions_only(client):
    flow = write_flow(client, "gone")
    keep = write_flow(client, "keep")
    (client.flows / "gone.doc.yaml").write_text("x: 1\n")
    (client.flows / "gone.cases.yml").write_text("cases: []\n")
    assert client.delete(f"/api/flow/{flow}").status_code == 403
    out = client.delete(f"/api/flow/{flow}", headers=H).get_json()
    assert sorted(out["deleted"]) == ["gone.cases.yml", "gone.doc.yaml", "gone.yaml"]
    assert [p.name for p in client.flows.iterdir() if p.is_file()] == [keep]
    assert client.delete(f"/api/flow/{flow}", headers=H).status_code == 404
    (client.flows / "notes.txt").write_text("x")
    assert client.delete("/api/flow/notes.txt", headers=H).status_code == 404


def test_deleting_a_step_still_reaches_the_step_route(client):
    flow = write_flow(client)
    assert client.delete(f"/api/flow/{flow}/step/0").get_json() == {"success": True}
    assert len(yaml.safe_load((client.flows / flow).read_text())["chain"]) == 1


# ── Export ────────────────────────────────────────────────────────────
EXPORT_STEPS = [
    {"name": "login", "url": "${ENV:BASE_URL}/login?x=1", "method": "POST", "headers": {"X-A": "1"},
     "payload": {"user": "${ENV:USER}", "n": 2}, "auth": {"type": "basic", "username": "u", "password": "${ENV:P}"}},
    {"name": "me", "url": "https://api.test/me", "method": "GET", "headers": {"Content-Type": "application/json"},
     "auth": {"type": "bearer", "token": "${login.token}"}},
    {"name": "form", "url": "https://api.test/f", "method": "POST", "body_type": "urlencoded", "payload": {"a": "1"}},
    {"name": "upload", "url": "https://api.test/up", "method": "POST", "payload": {"t": "x"}, "files": {"doc": "/tmp/a.pdf"},
     "auth": {"type": "apikey", "key": "k", "value": "v", "in": "query"}},
    {"name": "wait", "manual": True, "instruction": "do it"},
]


def test_steps_to_requests():
    reqs, warnings = flow_export.steps_to_requests(EXPORT_STEPS)
    assert [r["name"] for r in reqs] == ["login", "me", "form", "upload"] and any("manual" in w for w in warnings)
    assert reqs[0]["body_mode"] == "json" and json.loads(reqs[0]["body"]) == {"user": "${ENV:USER}", "n": 2}
    assert reqs[2]["body_mode"] == "urlencoded" and reqs[2]["fields"][0]["key"] == "a"
    assert reqs[3]["body_mode"] == "form" and reqs[3]["fields"][1] == {"key": "doc", "value": "/tmp/a.pdf", "enabled": True, "type": "file"}


def test_export_postman_roundtrips_through_import(client):
    flow = write_flow(client, "ex", EXPORT_STEPS)
    res = client.get(f"/api/flow/{flow}/export/postman")
    assert res.status_code == 200 and "attachment" in res.headers["Content-Disposition"] and "ex.postman_collection.json" in res.headers["Content-Disposition"]
    doc = res.get_json()
    assert doc["info"]["schema"].endswith("v2.1.0/collection.json") and len(doc["item"]) == 4
    login = doc["item"][0]["request"]
    assert login["url"]["raw"] == "{{BASE_URL}}/login?x=1" and login["auth"]["type"] == "basic"
    assert doc["item"][1]["request"]["auth"]["bearer"][0]["value"] == "{{login.token}}"
    back = parse_import(res.get_data(as_text=True))
    assert back["kind"] == "postman" and [r["name"] for r in back["requests"]] == ["login", "me", "form", "upload"]
    assert back["requests"][0]["auth"] == {"type": "basic", "username": "u", "password": "${ENV:P}"}
    assert back["requests"][0]["url"] == "${ENV:BASE_URL}/login?x=1"
    assert back["requests"][3]["fields"][1]["type"] == "file" and back["requests"][3]["auth"]["in"] == "query"


def test_export_openapi_roundtrips_and_is_valid_shape(client):
    flow = write_flow(client, "oa", EXPORT_STEPS[1:4] + [{"name": "dup", "url": "https://api.test/me", "method": "GET"}])
    doc = client.get(f"/api/flow/{flow}/export/openapi").get_json()
    assert doc["openapi"] == "3.0.3" and doc["servers"] == [{"url": "https://api.test"}]
    assert set(doc["paths"]) == {"/me", "/f", "/up"} and doc["paths"]["/me"]["get"]["security"] == [{"bearerAuth": []}]
    assert doc["components"]["securitySchemes"]["bearerAuth"] == {"type": "http", "scheme": "bearer"}
    assert "multipart/form-data" in doc["paths"]["/up"]["post"]["requestBody"]["content"]
    assert "only the first was kept" in doc["info"]["description"]
    assert all("responses" in op for item in doc["paths"].values() for op in item.values())
    as_yaml = client.get(f"/api/flow/{flow}/export/openapi-yaml")
    assert yaml.safe_load(as_yaml.get_data(as_text=True)) == doc
    back = parse_import(json.dumps(doc))
    assert back["kind"] == "openapi" and {r["url"].split("?")[0] for r in back["requests"]} == {"https://api.test/me", "https://api.test/f", "https://api.test/up"}


def test_export_openapi_placeholder_server(client):
    flow = write_flow(client, "ph", [{"name": "a", "url": "${ENV:BASE_URL}/v1/items", "method": "GET"}])
    doc = client.get(f"/api/flow/{flow}/export/openapi").get_json()
    assert doc["servers"] == [{"url": "{BASE_URL}", "variables": {"BASE_URL": {"default": ""}}}] and "/v1/items" in doc["paths"]


def test_export_curl_script(client):
    flow = write_flow(client, "cu", EXPORT_STEPS)
    text = client.get(f"/api/flow/{flow}/export/curl").get_data(as_text=True)
    assert text.startswith("#!/usr/bin/env bash")
    assert "curl -X POST ''\"${BASE_URL}\"'/login?x=1'" in text and "-u 'u:'\"${P}\"''" in text
    assert "-H 'Authorization: Bearer ${login.token}'" in text and "-F 'doc=@/tmp/a.pdf'" in text
    assert "https://api.test/up?k=v" in text and "--data-urlencode 'a=1'" in text and "# 1. login" in text


def test_export_yaml_is_the_file_and_errors(client):
    flow = write_flow(client, "raw")
    res = client.get(f"/api/flow/{flow}/export/yaml")
    assert res.get_data() == (client.flows / flow).read_bytes()
    assert client.get(f"/api/flow/{flow}/export/pdf").status_code == 404
    assert client.get("/api/flow/missing.yaml/export/postman").status_code == 404
    only_manual = write_flow(client, "man", [{"name": "m", "manual": True, "instruction": "x"}])
    assert client.get(f"/api/flow/{only_manual}/export/postman").status_code == 400


def test_save_flow_in_requests_as_a_collection(client):
    flow = write_flow(client, "tocol", EXPORT_STEPS)
    assert client.post(f"/api/flow/{flow}/to-collection", json={}).status_code == 403
    out = client.post(f"/api/flow/{flow}/to-collection", headers=H, json={}).get_json()
    assert out["collection"]["name"] == "tocol" and out["collection"]["requests"] == 4 and any("manual" in w for w in out["warnings"])
    cols = client.get("/api/collections").get_json()["collections"]
    assert [r["name"] for r in cols[0]["requests"]] == ["login", "me", "form", "upload"]
    assert cols[0]["requests"][1]["auth"] == {"type": "bearer", "token": "${login.token}"}


def test_collection_with_auth_becomes_a_flow_with_auth(client):
    col = client.post("/api/collections", headers=H, json={"name": "C"}).get_json()
    client.post(f"/api/collections/{col['id']}/requests", headers=H, json={
        "name": "a", "method": "GET", "url": "https://h/a", "auth": {"type": "apikey", "key": "k", "value": "v", "in": "cookie"}})
    out = client.post(f"/api/collections/{col['id']}/flow", headers=H, json={"name": "f"}).get_json()
    step = yaml.safe_load((client.flows / out["path"]).read_text())["chain"][0]
    assert step["auth"] == {"type": "apikey", "key": "k", "value": "v", "in": "cookie"}
    assert ChainRunner(str(client.flows / out["path"])).steps[0].auth["in"] == "cookie"


def test_ui_wiring_is_present():
    from pathlib import Path
    root = Path(server.__file__).parent
    assert "flow-menu.js" in (root / "templates" / "index.html").read_text()
    assert "flow-menu.js" in (root / "templates" / "flow.html").read_text()
    assert 'data-flow-path="{{ flow.path }}"' in (root / "templates" / "index.html").read_text()
    assert 'data-flow-path="{{ flow_path }}"' in (root / "templates" / "flow.html").read_text()
    assert 'data-auth="type"' in (root / "static" / "flow.js").read_text()
    assert 'data-field="body_type"' in (root / "static" / "flow.js").read_text()
    assert 'id="rq-auth-type"' in (root / "templates" / "requests.html").read_text()
