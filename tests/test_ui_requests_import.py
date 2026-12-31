"""Requests page: import from Postman / OpenAPI / cURL, and turn a collection into a flow."""
import json

import pytest
import yaml

from api_chain_runner.runner import ChainRunner
from api_chain_runner.ui import requests_space, server
from api_chain_runner.ui.requests_import import ImportFailed, parse_import

H = {"X-ACR-Request": "1"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    flows = tmp_path / "flows"
    (flows / "partner").mkdir(parents=True)
    monkeypatch.setenv("ACR_REQUESTS_DIR", str(tmp_path / "store"))
    monkeypatch.setattr(server, "_flow_dir", str(flows))
    server.app.config["TESTING"] = True
    c = server.app.test_client()
    c.flows = flows
    return c


# ── cURL ──────────────────────────────────────────────────────────────
def test_curl_json_post_with_headers_and_ansi_quotes():
    out = parse_import("""curl 'https://api.example.com/v1/users?a=1' \\
      -H 'Content-Type: application/json' -H 'Authorization: Bearer abc' \\
      --data-raw $'{"name":"Z\\u00e9"}'""")
    req = out["requests"][0]
    assert out["kind"] == "curl" and req["method"] == "POST" and req["url"] == "https://api.example.com/v1/users?a=1"
    assert req["body_mode"] == "json" and json.loads(req["body"]) == {"name": "Zé"}
    assert {h["key"]: h["value"] for h in req["headers"]} == {"Content-Type": "application/json", "Authorization": "Bearer abc"}


def test_curl_form_fields_files_and_basic_auth():
    req = parse_import("curl -u me:pw -F 'a=b' -F 'f=@/tmp/x.png;type=image/png' api.test/up")["requests"][0]
    assert req["url"] == "http://api.test/up" and req["body_mode"] == "form"
    assert req["fields"][0]["key"] == "a" and req["fields"][1] == {"key": "f", "value": "/tmp/x.png", "enabled": True, "type": "file"}
    assert req["headers"] == [] and req["auth"] == {"type": "basic", "username": "me", "password": "pw"}


def test_curl_urlencoded_flags_and_get_mode():
    put = parse_import("curl -sSL -XPUT -d 'a=1&b=2' http://localhost:8000/x")["requests"][0]
    assert put["method"] == "PUT" and put["body_mode"] == "urlencoded" and [f["key"] for f in put["fields"]] == ["a", "b"]
    get = parse_import("curl -G -d q=1 --data-urlencode 'x=a b' https://h/s")["requests"][0]
    assert get["method"] == "GET" and get["url"] == "https://h/s?q=1&x=a%20b" and get["body_mode"] == "none"


def test_curl_body_from_file_is_reported():
    out = parse_import("curl -d @body.json https://h/x")
    assert out["requests"][0]["body_mode"] == "none" and "file" in out["warnings"][0]


def test_unrecognised_text_is_rejected():
    for text in ("", "   ", "hello world", '{"a": 1}', "curl 'unterminated"):
        with pytest.raises(ImportFailed):
            parse_import(text)


# ── Postman ───────────────────────────────────────────────────────────
POSTMAN = {
    "info": {"name": "Payments", "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"},
    "variable": [{"key": "baseUrl", "value": "https://api.example.com"}],
    "auth": {"type": "bearer", "bearer": [{"key": "token", "value": "{{token}}"}]},
    "item": [
        {"name": "Auth", "item": [
            {"name": "Login", "request": {
                "method": "POST", "url": {"raw": "{{baseUrl}}/login?x=1&y=2", "query": [
                    {"key": "x", "value": "1"}, {"key": "y", "value": "2", "disabled": True}]},
                "header": [{"key": "X-Trace", "value": "{{trace-id}}"}, {"key": "Old", "value": "1", "disabled": True}],
                "body": {"mode": "raw", "raw": "{\"user\": \"{{user.name}}\"}", "options": {"raw": {"language": "json"}}}}},
        ]},
        {"name": "Upload", "request": {
            "method": "POST", "url": "{{baseUrl}}/up", "auth": {"type": "noauth"},
            "body": {"mode": "formdata", "formdata": [
                {"key": "a", "value": "b", "type": "text"}, {"key": "doc", "type": "file", "src": "/tmp/a.pdf"}]}}},
    ],
}


def test_postman_collection_folders_variables_and_auth():
    out = parse_import(json.dumps(POSTMAN))
    assert out["kind"] == "postman" and out["name"] == "Payments"
    login, upload = out["requests"]
    assert login["name"] == "Auth / Login" and login["url"] == "https://api.example.com/login?x=1"
    assert {h["key"]: (h["value"], h["enabled"]) for h in login["headers"]} == {
        "X-Trace": ("${ENV:trace_id}", True), "Old": ("1", False)}
    assert login["auth"] == {"type": "bearer", "token": "${ENV:token}"}
    assert json.loads(login["body"].replace("${ENV:user_name}", "u")) == {"user": "u"}
    assert out["variables"] == ["token", "trace_id", "user_name"]
    assert upload["body_mode"] == "form" and "auth" not in upload  # noauth cancels the inherited bearer
    assert upload["fields"][1]["type"] == "file" and upload["fields"][1]["value"] == "/tmp/a.pdf"


# ── OpenAPI ───────────────────────────────────────────────────────────
OPENAPI3 = """
openapi: 3.0.0
info: {title: Pets}
servers: [{url: "https://{env}.pets.test/v1", variables: {env: {default: api}}}]
paths:
  /pets/{id}:
    get:
      summary: Get a pet
      parameters:
        - {name: id, in: path, required: true, schema: {type: integer}, example: 7}
        - {name: verbose, in: query, required: true, schema: {type: boolean, default: true}}
        - {name: limit, in: query, schema: {type: integer}}
        - {name: X-Key, in: header, required: true, schema: {type: string}}
  /pets:
    post:
      operationId: addPet
      requestBody:
        content:
          application/json:
            schema: {$ref: "#/components/schemas/Pet"}
components:
  schemas:
    Pet:
      allOf:
        - {$ref: "#/components/schemas/Base"}
        - type: object
          properties:
            name: {type: string, example: Rex}
            tags: {type: array, items: {type: string}}
            owner: {$ref: "#/components/schemas/Pet"}
    Base:
      type: object
      properties: {id: {type: integer}}
"""

SWAGGER2 = {
    "swagger": "2.0", "info": {"title": "Old"}, "host": "old.test", "basePath": "/api", "schemes": ["https"],
    "paths": {"/up": {"post": {"consumes": ["multipart/form-data"], "parameters": [
        {"name": "file", "in": "formData", "type": "file"}, {"name": "note", "in": "formData", "type": "string"}]}}},
}


def test_openapi3_yaml_urls_params_and_example_bodies():
    out = parse_import(OPENAPI3)
    get, post = out["requests"]
    assert out["kind"] == "openapi" and out["name"] == "Pets"
    assert get["name"] == "Get a pet" and get["url"] == "https://api.pets.test/v1/pets/7?verbose=true"
    assert [h["key"] for h in get["headers"]] == ["X-Key"]
    assert post["name"] == "addPet" and post["method"] == "POST" and post["body_mode"] == "json"
    body = json.loads(post["body"])
    assert body["name"] == "Rex" and body["id"] == 0 and body["tags"] == ["string"] and "owner" in body


def test_openapi_without_a_server_uses_base_url_variable():
    out = parse_import(json.dumps({"openapi": "3.0.0", "paths": {"/a": {"get": {}}}}))
    assert out["requests"][0]["url"] == "${ENV:BASE_URL}/a" and out["variables"] == ["BASE_URL"]


def test_swagger2_form_data():
    req = parse_import(json.dumps(SWAGGER2))["requests"][0]
    assert req["url"] == "https://old.test/api/up" and req["body_mode"] == "form"
    assert [(f["key"], f.get("type")) for f in req["fields"]] == [("file", "file"), ("note", None)]


# ── Endpoints ─────────────────────────────────────────────────────────
def test_import_endpoint_saves_a_collection(client):
    res = client.post("/api/requests/import", headers=H, json={"text": json.dumps(POSTMAN)})
    assert res.status_code == 201
    out = res.get_json()
    assert out["collection"]["name"] == "Payments" and len(out["collection"]["requests"]) == 2
    saved = client.get("/api/collections").get_json()["collections"]
    assert [c["id"] for c in saved] == [out["collection"]["id"]]


def test_import_endpoint_returns_curl_without_saving(client):
    out = client.post("/api/requests/import", headers=H, json={"text": "curl https://h/x -X DELETE"}).get_json()
    assert out["kind"] == "curl" and out["request"]["method"] == "DELETE" and "collection" not in out
    assert client.get("/api/collections").get_json()["collections"] == []


def test_import_endpoint_guards_and_errors(client):
    assert client.post("/api/requests/import", json={"text": "curl https://h"}).status_code == 403
    bad = client.post("/api/requests/import", headers=H, json={"text": "nonsense"})
    assert bad.status_code == 400 and "Not recognised" in bad.get_json()["error"]


# ── Collection -> flow ────────────────────────────────────────────────
def _collection(client, requests):
    col = client.post("/api/collections", headers=H, json={"name": "Demo"}).get_json()
    for r in requests:
        assert client.post(f"/api/collections/{col['id']}/requests", headers=H, json=r).status_code in (200, 201)
    return col


def test_collection_becomes_a_runnable_flow(client):
    col = _collection(client, [
        {"name": "Log in!", "method": "POST", "url": "https://h/login", "body_mode": "json", "body": '{"u": "${ENV:U}"}',
         "headers": [{"key": "X-A", "value": "1"}, {"key": "X-Off", "value": "2", "enabled": False}]},
        {"name": "Log in!", "method": "GET", "url": "https://h/me?x=1"},
        {"name": "Form", "method": "POST", "url": "https://h/f", "body_mode": "urlencoded",
         "fields": [{"key": "a", "value": "1"}]},
        {"name": "Upload", "method": "POST", "url": "https://h/up", "body_mode": "form",
         "fields": [{"key": "t", "value": "x"}, {"key": "doc", "value": "/tmp/a.pdf", "type": "file"},
                    {"key": "pic", "value": "", "type": "file", "file_name": "p.png"}]},
        {"name": "No url", "method": "GET", "url": ""},
        {"name": "Bad json", "method": "POST", "url": "https://h/b", "body_mode": "json", "body": '{"a": ${ENV:X}}'},
    ])
    res = client.post(f"/api/collections/{col['id']}/flow", headers=H, json={"name": "My Flow.yaml", "folder": "partner"})
    assert res.status_code == 201, res.get_json()
    out = res.get_json()
    assert out["path"] == "partner/My_Flow.yaml" and out["steps"] == 5
    assert any("No url" in w for w in out["warnings"]) and any("Bad json" in w for w in out["warnings"])
    assert any("picked in the browser" in w for w in out["warnings"])
    steps = yaml.safe_load((client.flows / out["path"]).read_text())["chain"]
    assert [s["name"] for s in steps] == ["Log_in", "Log_in_2", "Form", "Upload", "Bad_json"]
    assert steps[0] == {"name": "Log_in", "url": "https://h/login", "method": "POST", "headers": {"X-A": "1"},
                        "payload": {"u": "${ENV:U}"}}
    assert steps[2]["body_type"] == "urlencoded" and steps[2]["payload"] == {"a": "1"}
    assert steps[3]["body_type"] == "form" and steps[3]["files"] == {"doc": "/tmp/a.pdf"} and steps[3]["payload"] == {"t": "x"}
    assert "payload" not in steps[4]
    loaded = ChainRunner(str(client.flows / out["path"])).steps  # the runner accepts what was written
    assert loaded[2].body_type == "urlencoded" and loaded[3].body_type == "form"
    flows = client.get("/api/flows").get_json()
    assert any(f["path"] == "partner/My_Flow.yaml" for f in flows)


def test_flow_conversion_refuses_bad_targets(client):
    col = _collection(client, [{"name": "A", "method": "GET", "url": "https://h/a"}])
    url = f"/api/collections/{col['id']}/flow"
    assert client.post(url, json={"name": "x"}).status_code == 403
    assert client.post(url, headers=H, json={"name": "x", "folder": "../.."}).status_code == 400
    assert client.post(url, headers=H, json={"name": "x", "folder": "nope"}).status_code == 400
    assert client.post(url, headers=H, json={"name": "///"}).status_code == 400
    assert client.post(url, headers=H, json={"name": "x"}).status_code == 201
    again = client.post(url, headers=H, json={"name": "x.yml"})
    assert again.status_code == 400 and "already exists" in again.get_json()["error"]
    empty = client.post("/api/collections", headers=H, json={"name": "Empty"}).get_json()
    assert client.post(f"/api/collections/{empty['id']}/flow", headers=H, json={"name": "e"}).status_code == 400
    assert client.post("/api/collections/c_00000000/flow", headers=H, json={"name": "e"}).status_code == 404


def test_flow_yaml_may_set_body_type_but_only_known_values(tmp_path):
    from api_chain_runner.models import ConfigurationError
    path = tmp_path / "f.yaml"
    path.write_text("chain:\n  - name: a\n    url: https://h\n    method: POST\n    body_type: xml\n")
    with pytest.raises(ConfigurationError):
        ChainRunner(str(path))
