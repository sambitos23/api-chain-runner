"""Turn a flow's steps into other formats: a Postman collection, an OpenAPI 3 document or a cURL script.

``steps_to_requests`` first turns the flow's API steps into the request dicts the Requests page stores
(``{name, method, url, headers, body_mode, body, fields, auth}``), and the exporters work from those.
``${ENV:NAME}`` and ``${step.key}`` placeholders become the target format's own placeholders where there is
one (``{{NAME}}`` in Postman, ``{NAME}`` in OpenAPI, ``"${NAME}"`` in a shell script).

Only what a plain request can say is exported. Polling, conditions, retries, delays, unique fields and
manual steps have no equivalent and are left out.
"""
from __future__ import annotations

import json
import re
from urllib.parse import parse_qsl, urlsplit

from api_chain_runner.models import ConfigurationError, normalize_auth

POSTMAN_SCHEMA = "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"
_PLACEHOLDER = re.compile(r"\$\{([^}]+)\}")


# ── Steps -> requests ─────────────────────────────────────────────────
def steps_to_requests(steps: list) -> tuple[list[dict], list[str]]:
    requests, warnings = [], []
    for step in steps:
        if not isinstance(step, dict):
            continue
        name = str(step.get("name") or "step")
        if step.get("browser") is True or str(step.get("type") or "").strip().lower() == "browser":
            warnings.append(f"{name}: a browser step has no request, so it was left out.")
            continue
        if step.get("manual"):
            warnings.append(f"{name}: a manual step has no request, so it was left out.")
            continue
        if not step.get("url"):
            warnings.append(f"{name}: no URL, so it was left out.")
            continue
        requests.append(_step_to_request(step, name))
    return requests, warnings


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _step_to_request(step: dict, name: str) -> dict:
    headers = step.get("headers") if isinstance(step.get("headers"), dict) else {}
    req = {"name": name, "method": str(step.get("method") or "GET").upper(), "url": str(step["url"]),
           "headers": [{"key": str(k), "value": _text(v), "enabled": True} for k, v in headers.items()],
           "body_mode": "none", "body": "", "fields": []}
    payload, files, body_type = step.get("payload"), step.get("files"), step.get("body_type")
    if body_type in ("form", "urlencoded") or files:
        req["body_mode"] = "urlencoded" if body_type == "urlencoded" and not files else "form"
        if isinstance(payload, dict):
            req["fields"] += [{"key": str(k), "value": _text(v), "enabled": True} for k, v in payload.items()]
        for key, paths in (files or {}).items() if isinstance(files, dict) else []:
            for path in paths if isinstance(paths, list) else [paths]:
                req["fields"].append({"key": str(key), "value": _text(path), "enabled": True, "type": "file"})
    elif payload not in (None, "", {}):
        req["body_mode"] = "json"
        req["body"] = json.dumps(payload, indent=2, ensure_ascii=False)
    try:
        auth = normalize_auth(step.get("auth"))
    except ConfigurationError:
        auth = None
    if auth:
        req["auth"] = auth
    return req


# ── Postman ───────────────────────────────────────────────────────────
def _pm(text) -> str:
    """``${ENV:NAME}`` -> ``{{NAME}}``, ``${step.key}`` -> ``{{step.key}}``."""
    return _PLACEHOLDER.sub(lambda m: "{{%s}}" % m.group(1).removeprefix("ENV:"), str(text))


def to_postman(name: str, requests: list[dict]) -> dict:
    return {"info": {"name": name, "schema": POSTMAN_SCHEMA}, "item": [_postman_item(r) for r in requests]}


def _postman_item(req: dict) -> dict:
    out = {"method": req["method"],
           "header": [{"key": _pm(h["key"]), "value": _pm(h["value"]), **({} if h.get("enabled", True) else {"disabled": True})}
                      for h in req["headers"]],
           "url": {"raw": _pm(req["url"])}}
    mode = req.get("body_mode")
    if mode == "json" and req.get("body", "").strip():
        out["body"] = {"mode": "raw", "raw": _pm(req["body"]), "options": {"raw": {"language": "json"}}}
    elif mode == "urlencoded":
        out["body"] = {"mode": "urlencoded", "urlencoded": [
            {"key": _pm(f["key"]), "value": _pm(f["value"]), **({} if f.get("enabled", True) else {"disabled": True})}
            for f in req["fields"]]}
    elif mode == "form":
        out["body"] = {"mode": "formdata", "formdata": [
            ({"key": _pm(f["key"]), "type": "file", "src": _pm(f["value"])} if f.get("type") == "file"
             else {"key": _pm(f["key"]), "value": _pm(f["value"]), "type": "text"})
            for f in req["fields"] if f.get("enabled", True)]}
    auth = req.get("auth")
    if auth:
        entry = lambda k, v: {"key": k, "value": _pm(v), "type": "string"}  # noqa: E731
        if auth["type"] == "bearer":
            out["auth"] = {"type": "bearer", "bearer": [entry("token", auth["token"])]}
        elif auth["type"] in ("basic", "digest"):
            out["auth"] = {"type": auth["type"], auth["type"]: [entry("username", auth["username"]), entry("password", auth["password"])]}
        elif auth["in"] == "cookie":
            out["header"].append({"key": "Cookie", "value": _pm(f"{auth['key']}={auth['value']}")})
        else:
            out["auth"] = {"type": "apikey", "apikey": [entry("key", auth["key"]), entry("value", auth["value"]), entry("in", auth["in"])]}
    return {"name": req["name"], "request": out}


# ── cURL ──────────────────────────────────────────────────────────────
def _sq(text) -> str:
    """Single-quote for a shell, turning ``${ENV:NAME}`` into the shell variable ``"${NAME}"``."""
    quoted = "'" + str(text).replace("'", "'\\''") + "'"
    return re.sub(r"\$\{ENV:([A-Za-z_][A-Za-z0-9_]*)\}", lambda m: "'\"${%s}\"'" % m.group(1), quoted)


def to_curl(name: str, requests: list[dict]) -> str:
    lines = ["#!/usr/bin/env bash", f"# {name} (exported from API Chain Runner)",
             "# ${ENV:NAME} values became shell variables: export them before you run this script.",
             "# Values like ${step.key} come from an earlier response; replace them by hand.", ""]
    for n, req in enumerate(requests, 1):
        lines += [f"# {n}. {req['name']}", _curl_command(req), ""]
    return "\n".join(lines)


def _curl_command(req: dict) -> str:
    url, auth = req["url"], req.get("auth")
    if auth and auth["type"] == "apikey" and auth["in"] == "query":
        url += ("&" if "?" in url else "?") + f"{auth['key']}={auth['value']}"
    parts = [f"curl -X {req['method']} {_sq(url)}"]
    mode = req.get("body_mode")
    for h in req["headers"]:
        if h.get("enabled", True) and h["key"].strip() and not (mode in ("form", "urlencoded") and h["key"].strip().lower() == "content-type"):
            parts.append(f"-H {_sq(h['key'].strip() + ': ' + h['value'])}")
    if auth:
        if auth["type"] == "bearer":
            parts.append(f"-H {_sq('Authorization: Bearer ' + auth['token'])}")
        elif auth["type"] in ("basic", "digest"):
            parts.append(("--digest " if auth["type"] == "digest" else "") + f"-u {_sq(auth['username'] + ':' + auth['password'])}")
        elif auth["in"] == "header":
            parts.append(f"-H {_sq(auth['key'] + ': ' + auth['value'])}")
        elif auth["in"] == "cookie":
            parts.append(f"-b {_sq(auth['key'] + '=' + auth['value'])}")
    if mode == "json" and req.get("body", "").strip():
        parts.append(f"--data-raw {_sq(req['body'])}")
    for f in req["fields"]:
        if not f.get("enabled", True) or not f["key"].strip():
            continue
        if mode == "form":
            parts.append(f"-F {_sq(f['key'].strip() + '=' + ('@' + f['value'] if f.get('type') == 'file' else f['value']))}")
        elif mode == "urlencoded":
            parts.append(f"--data-urlencode {_sq(f['key'].strip() + '=' + f['value'])}")
    return " \\\n  ".join(parts)


# ── OpenAPI ───────────────────────────────────────────────────────────
def _oas_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]+", "_", text.removeprefix("ENV:")).strip("_") or "var"


def _oas_text(text) -> tuple[str, list[str]]:
    """Swap placeholders for ``{name}`` and return the names found."""
    names: list[str] = []

    def repl(m):
        names.append(_oas_name(m.group(1)))
        return "{%s}" % names[-1]
    return _PLACEHOLDER.sub(repl, str(text)), names


def _infer_schema(value) -> dict:
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if isinstance(value, list):
        return {"type": "array", "items": _infer_schema(value[0]) if value else {}}
    if isinstance(value, dict):
        return {"type": "object", "properties": {str(k): _infer_schema(v) for k, v in value.items()}}
    return {"type": "string"}


def to_openapi(name: str, requests: list[dict]) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    paths: dict = {}
    schemes: dict = {}
    origins: list[str] = []
    used_ids: set[str] = set()
    for req in requests:
        text, path_names = _oas_text(req["url"])
        parts = urlsplit(text)
        origin = f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else ""
        if not origin:  # a leading placeholder such as ${ENV:BASE_URL}/x
            m = re.match(r"^(\{[A-Za-z0-9_]+\})(.*)$", text.split("?")[0].split("#")[0])
            origin, rest = (m.group(1), m.group(2)) if m else ("", text.split("?")[0])
        else:
            rest = parts.path
        rest = rest or "/"
        if not rest.startswith("/"):
            rest = "/" + rest
        if origin and origin not in origins:
            origins.append(origin)
        method = req["method"].lower()
        if method in paths.get(rest, {}):
            warnings.append(f"{req['name']}: {req['method']} {rest} appears more than once; only the first was kept.")
            continue
        op_id = _oas_name(req["name"])
        base_id, n = op_id, 2
        while op_id in used_ids:
            op_id, n = f"{base_id}_{n}", n + 1
        used_ids.add(op_id)
        op: dict = {"summary": req["name"], "operationId": op_id, "responses": {"200": {"description": "Successful response"}}}
        params = [{"name": n_, "in": "path", "required": True, "schema": {"type": "string"}} for n_ in dict.fromkeys(path_names)
                  if "{%s}" % n_ in rest]
        params += [{"name": k, "in": "query", "schema": {"type": "string"}, "example": v}
                   for k, v in parse_qsl(parts.query, keep_blank_values=True)]
        skip = {"content-type", "authorization"}  # OpenAPI says these are not declared as header parameters
        params += [{"name": h["key"].strip(), "in": "header", "schema": {"type": "string"}, "example": _oas_text(h["value"])[0]}
                   for h in req["headers"] if h.get("enabled", True) and h["key"].strip() and h["key"].strip().lower() not in skip]
        auth = req.get("auth")
        if auth:
            scheme_name, scheme = _oas_scheme(auth)
            schemes.setdefault(scheme_name, scheme)
            op["security"] = [{scheme_name: []}]
            if auth["type"] == "apikey" and auth["in"] == "query":
                params = [p for p in params if not (p["in"] == "query" and p["name"] == auth["key"])]
        if params:
            op["parameters"] = params
        body = _oas_body(req)
        if body:
            op["requestBody"] = body
        paths.setdefault(rest, {})[method] = op
    doc: dict = {"openapi": "3.0.3", "info": {"title": name, "version": "1.0.0",
                                              "description": "Exported from API Chain Runner."}, "paths": paths}
    if origins:
        doc["servers"] = [{"url": origins[0], **_server_variables(origins[0])}]
        if len(origins) > 1:
            warnings.append("The steps use more than one server (" + ", ".join(origins) + "); only the first is listed under servers.")
    if schemes:
        doc["components"] = {"securitySchemes": schemes}
    if warnings:
        doc["info"]["description"] += "\n\n" + "\n".join(f"- {w}" for w in warnings)
    return doc, warnings


def _server_variables(url: str) -> dict:
    names = dict.fromkeys(re.findall(r"\{([A-Za-z0-9_]+)\}", url))
    return {"variables": {n: {"default": ""} for n in names}} if names else {}


def _oas_scheme(auth: dict) -> tuple[str, dict]:
    kind = auth["type"]
    if kind == "bearer":
        return "bearerAuth", {"type": "http", "scheme": "bearer"}
    if kind in ("basic", "digest"):
        return f"{kind}Auth", {"type": "http", "scheme": kind}
    return f"apiKeyAuth_{_oas_name(auth['key'])}", {"type": "apiKey", "name": auth["key"], "in": auth["in"]}


def _oas_body(req: dict) -> dict | None:
    mode = req.get("body_mode")
    if mode == "json" and req.get("body", "").strip():
        try:
            example = json.loads(req["body"])
        except ValueError:
            return {"content": {"application/json": {"schema": {"type": "object"}}}}
        return {"content": {"application/json": {"schema": _infer_schema(example), "example": example}}}
    if mode in ("form", "urlencoded"):
        props, example = {}, {}
        for f in req["fields"]:
            if not f.get("enabled", True) or not f["key"].strip():
                continue
            if f.get("type") == "file":
                props[f["key"]] = {"type": "string", "format": "binary"}
            else:
                props[f["key"]] = {"type": "string"}
                example[f["key"]] = _oas_text(f["value"])[0]
        media = "multipart/form-data" if mode == "form" else "application/x-www-form-urlencoded"
        content: dict = {"schema": {"type": "object", "properties": props}}
        if example:
            content["example"] = example
        return {"content": {media: content}}
    return None
