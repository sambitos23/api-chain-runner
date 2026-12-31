"""Requests page: test single API requests and save them in collections, like Postman.

Saved requests are personal and live outside the flow directory, in ``~/.api_chain_runner``
(set ``ACR_REQUESTS_DIR`` to use another folder):

* ``collections/<id>.yaml`` - one file per collection: ``{id, name, requests: [...]}``
* ``history.json`` - the last ``MAX_HISTORY`` sends (request, status, time, headers, and response body capped at ``MAX_HISTORY_BODY``)

Nothing here reads or writes flow files, so saved requests never show up as flows.
"""

from __future__ import annotations

import json
import os
import random
import re
import secrets
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone

import yaml
from flask import Blueprint, Response, jsonify, render_template, request

from api_chain_runner.models import ConfigurationError, normalize_auth

bp = Blueprint("requests_space", __name__)

METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
BODY_MODES = ("none", "json", "raw", "form", "urlencoded")
RAW_TYPES = ("text", "xml", "html", "javascript")
RAW_CONTENT_TYPES = {
    "text": "text/plain",
    "xml": "application/xml",
    "html": "text/html",
    "javascript": "application/javascript",
}
MAX_HISTORY = 50
MAX_HISTORY_BODY = 64_000
MAX_ROWS = 100
MAX_NAME = 120
MAX_DESCRIPTION = 1000
MAX_URL = 8000
MAX_BODY = 1_000_000
MAX_REQUESTS_PER_COLLECTION = 500

_COLLECTION_ID = re.compile(r"^c_[0-9a-f]{8}$")
_REQUEST_ID = re.compile(r"^r_[0-9a-f]{8}$")
_ENV_REF = re.compile(r"\$\{ENV:([A-Za-z_][A-Za-z0-9_]*)\}")  # left over after substitution = not set
_PM_VAR_REF = re.compile(r"\{\{\s*(\$?[A-Za-z_][A-Za-z0-9_.-]*)\s*\}\}")
_lock = threading.Lock()


class StoreError(ValueError):
    status = 400


class NotFound(StoreError):
    status = 404


# ── Storage ───────────────────────────────────────────────────────────

def base_dir() -> str:
    return os.environ.get("ACR_REQUESTS_DIR") or os.path.join(os.path.expanduser("~"), ".api_chain_runner")


def _collections_dir() -> str:
    return os.path.join(base_dir(), "collections")


def _history_path() -> str:
    return os.path.join(base_dir(), "history.json")


def _atomic_write(path: str, text: str) -> None:
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-", suffix=os.path.splitext(path)[1])
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _collection_path(cid: str) -> str:
    if not isinstance(cid, str) or not _COLLECTION_ID.match(cid):
        raise NotFound("collection not found")
    return os.path.join(_collections_dir(), cid + ".yaml")


def _clean_collection_auth(raw) -> dict | None:
    try:
        return normalize_auth(raw)
    except ConfigurationError as exc:
        raise StoreError(str(exc)) from None


def _clean_description(value) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise StoreError("description must be text")
    value = value.strip()
    if len(value) > MAX_DESCRIPTION:
        raise StoreError(f"description must be at most {MAX_DESCRIPTION} characters")
    return value


def _read_collection(cid: str) -> dict:
    path = _collection_path(cid)
    if not os.path.isfile(path):
        raise NotFound("collection not found")
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise StoreError(f"collection file {os.path.basename(path)} is not valid")
    requests_ = data.get("requests") if isinstance(data.get("requests"), list) else []
    col = {
        "id": cid,
        "name": str(data.get("name") or "Untitled collection"),
        "description": _clean_description(data.get("description")),
        "headers": _clean_rows(data.get("headers"), "headers"),
        "variables": _clean_rows(data.get("variables"), "variables"),
        "requests": [_clean_request(r, keep_id=True) for r in requests_ if isinstance(r, dict)],
    }
    auth = _clean_collection_auth(data.get("auth"))
    if auth:
        col["auth"] = auth
    return col


def _write_collection(col: dict) -> None:
    doc: dict = {"id": col["id"], "name": col["name"]}
    if col.get("description"):
        doc["description"] = col["description"]
    if col.get("auth"):
        doc["auth"] = col["auth"]
    if col.get("headers"):
        doc["headers"] = col["headers"]
    if col.get("variables"):
        doc["variables"] = col["variables"]
    doc["requests"] = col["requests"]
    _atomic_write(_collection_path(col["id"]), yaml.safe_dump(doc, sort_keys=False, allow_unicode=True))


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(4)}"


# ── Validation ────────────────────────────────────────────────────────

def _clean_name(value, default: str) -> str:
    if value is None:
        return default
    if not isinstance(value, str):
        raise StoreError("name must be text")
    value = " ".join(value.split())
    if len(value) > MAX_NAME:
        raise StoreError(f"name must be at most {MAX_NAME} characters")
    return value or default


def _clean_rows(rows, what: str, files: bool = False, keep_upload: bool = False) -> list[dict]:
    """Normalise key/value rows. Form fields (``files=True``) may be ``type: file``: ``value`` is then a
    path on this computer, ``file_name`` remembers a file picked in the browser, and ``upload`` (only kept
    while sending) names the multipart part that carries it."""
    if rows is None:
        return []
    if isinstance(rows, dict):  # also accept a plain {key: value} mapping
        rows = [{"key": k, "value": v} for k, v in rows.items()]
    if not isinstance(rows, list) or len(rows) > MAX_ROWS:
        raise StoreError(f"{what} must be a list of at most {MAX_ROWS} rows")
    out = []
    for row in rows:
        if not isinstance(row, dict):
            raise StoreError(f"each {what} row must be an object")
        key, value = row.get("key", ""), row.get("value", "")
        if not isinstance(key, str) or not isinstance(value, str) or len(key) > 256 or len(value) > MAX_URL:
            raise StoreError(f"{what} keys and values must be text")
        is_file = files and row.get("type") == "file"
        file_name = row.get("file_name") or ""
        upload = row.get("upload") or ""
        if not isinstance(file_name, str) or len(file_name) > 256 or not isinstance(upload, str) or len(upload) > 64:
            raise StoreError(f"{what} file names must be text")
        if not key.strip() and not value.strip() and not file_name:
            continue
        clean = {"key": key, "value": value, "enabled": row.get("enabled", True) is not False}
        if is_file:
            clean["type"] = "file"
            if file_name:
                clean["file_name"] = file_name
            if keep_upload and upload:
                clean["upload"] = upload
        out.append(clean)
    return out


def _clean_request_auth(raw) -> dict | None:
    if isinstance(raw, dict) and str(raw.get("type") or "").strip().lower() == "inherit":
        return {"type": "inherit"}
    try:
        return normalize_auth(raw)
    except ConfigurationError as exc:
        raise StoreError(str(exc)) from None


def _clean_settings(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    timeout = raw.get("timeout", 30)
    try:
        timeout = float(timeout)
    except (TypeError, ValueError):
        raise StoreError("timeout must be a number") from None
    if not (1 <= timeout <= 300):
        raise StoreError("timeout must be between 1 and 300 seconds")
    timeout_val = int(timeout) if timeout.is_integer() else round(timeout, 2)
    follow_redirects = raw.get("follow_redirects", True) is not False
    verify_ssl = raw.get("verify_ssl", True) is not False
    if timeout_val == 30 and follow_redirects and verify_ssl:
        return None
    return {"timeout": timeout_val, "follow_redirects": follow_redirects, "verify_ssl": verify_ssl}


def _clean_request(data, keep_id: bool = False, keep_upload: bool = False) -> dict:
    if not isinstance(data, dict):
        raise StoreError("request must be an object")
    method = str(data.get("method") or "GET").upper()
    if method not in METHODS:
        raise StoreError(f"method must be one of {', '.join(METHODS)}")
    url = data.get("url") or ""
    if not isinstance(url, str) or len(url) > MAX_URL:
        raise StoreError(f"url must be text of at most {MAX_URL} characters")
    body_mode = data.get("body_mode") or "none"
    if body_mode not in BODY_MODES:
        raise StoreError(f"body_mode must be one of {', '.join(BODY_MODES)}")
    body = data.get("body") or ""
    if not isinstance(body, str) or len(body) > MAX_BODY:
        raise StoreError("body must be text of at most 1 MB")
    out = {"name": _clean_name(data.get("name"), "Untitled request"), "method": method, "url": url.strip(),
           "headers": _clean_rows(data.get("headers"), "headers"), "body_mode": body_mode, "body": body,
           "fields": _clean_rows(data.get("fields"), "fields", files=True, keep_upload=keep_upload)}
    if body_mode == "raw":
        raw_type = str(data.get("raw_type") or "text").lower()
        if raw_type not in RAW_TYPES:
            raise StoreError(f"raw_type must be one of {', '.join(RAW_TYPES)}")
        out["raw_type"] = raw_type
    params = _clean_rows(data.get("params"), "params")
    if params:
        out["params"] = params
    auth = _clean_request_auth(data.get("auth"))
    if auth:
        out["auth"] = auth
    settings = _clean_settings(data.get("settings"))
    if settings:
        out["settings"] = settings
    rid = data.get("id")
    if keep_id:
        out = {"id": rid if isinstance(rid, str) and _REQUEST_ID.match(rid) else _new_id("r"), **out}
    return out


# ── Collections ───────────────────────────────────────────────────────

def list_collections() -> list[dict]:
    folder = _collections_dir()
    if not os.path.isdir(folder):
        return []
    out = []
    for name in os.listdir(folder):
        cid, ext = os.path.splitext(name)
        if ext != ".yaml" or not _COLLECTION_ID.match(cid):
            continue
        try:
            out.append(_read_collection(cid))
        except (StoreError, yaml.YAMLError, OSError):
            continue  # a broken file should not hide every other collection
    return sorted(out, key=lambda c: c["name"].lower())


def create_collection(name) -> dict:
    with _lock:
        col = {"id": _new_id("c"), "name": _clean_name(name, "New collection"), "description": "",
               "headers": [], "variables": [], "requests": []}
        _write_collection(col)
    return col


def rename_collection(cid: str, name) -> dict:
    return update_collection(cid, {"name": name})


def update_collection(cid: str, data) -> dict:
    if not isinstance(data, dict):
        raise StoreError("collection update must be an object")
    with _lock:
        col = _read_collection(cid)
        if "name" in data:
            col["name"] = _clean_name(data.get("name"), col["name"])
        if "description" in data:
            col["description"] = _clean_description(data.get("description"))
        if "auth" in data:
            auth = _clean_collection_auth(data.get("auth"))
            if auth:
                col["auth"] = auth
            else:
                col.pop("auth", None)
        if "headers" in data:
            col["headers"] = _clean_rows(data.get("headers"), "headers")
        if "variables" in data:
            col["variables"] = _clean_rows(data.get("variables"), "variables")
        _write_collection(col)
    return col


def delete_collection(cid: str) -> None:
    with _lock:
        path = _collection_path(cid)
        if not os.path.isfile(path):
            raise NotFound("collection not found")
        os.unlink(path)


def save_request(cid: str, data, rid: str | None = None) -> dict:
    """Add a request to a collection (rid None) or replace the saved request ``rid``."""
    clean = _clean_request(data)
    with _lock:
        col = _read_collection(cid)
        if rid is None:
            if len(col["requests"]) >= MAX_REQUESTS_PER_COLLECTION:
                raise StoreError(f"a collection holds at most {MAX_REQUESTS_PER_COLLECTION} requests")
            saved = {"id": _new_id("r"), **clean}
            col["requests"].append(saved)
        else:
            idx = next((i for i, r in enumerate(col["requests"]) if r["id"] == rid), None)
            if idx is None:
                raise NotFound("request not found")
            saved = {"id": rid, **clean}
            col["requests"][idx] = saved
        _write_collection(col)
    return saved


def delete_request(cid: str, rid: str) -> None:
    with _lock:
        col = _read_collection(cid)
        kept = [r for r in col["requests"] if r["id"] != rid]
        if len(kept) == len(col["requests"]):
            raise NotFound("request not found")
        col["requests"] = kept
        _write_collection(col)


# ── History ───────────────────────────────────────────────────────────

def list_history() -> list[dict]:
    try:
        with open(_history_path(), encoding="utf-8") as fh:
            items = json.load(fh)
    except (OSError, ValueError):
        return []
    return [i for i in items if isinstance(i, dict)][:MAX_HISTORY] if isinstance(items, list) else []


def add_history(entry: dict) -> None:
    with _lock:
        items = [entry] + list_history()
        _atomic_write(_history_path(), json.dumps(items[:MAX_HISTORY], ensure_ascii=False))


def delete_history_entry(hid: str) -> None:
    with _lock:
        items = list_history()
        kept = [i for i in items if i.get("id") != hid]
        if len(kept) != len(items):
            _atomic_write(_history_path(), json.dumps(kept, ensure_ascii=False))
def clear_history() -> None:
    with _lock:
        if os.path.isfile(_history_path()):
            os.unlink(_history_path())


# ── Import and flow conversion ────────────────────────────────────────
def import_text(text) -> dict:
    """Read Postman / OpenAPI / cURL text. A cURL command comes back as one unsaved request; the others
    are saved as a new collection."""
    from api_chain_runner.ui.requests_import import ImportFailed, parse_import
    try:
        parsed = parse_import(text)
    except ImportFailed as exc:
        raise StoreError(str(exc)) from None
    warnings = list(parsed["warnings"])
    requests = []
    for raw in parsed["requests"]:
        try:
            requests.append(_clean_request(raw, keep_id=parsed["kind"] != "curl"))
        except StoreError as exc:
            warnings.append(f"{raw.get('name', 'A request')} was skipped: {exc}")
    if not requests:
        raise StoreError("Nothing could be imported.")
    out = {"kind": parsed["kind"], "warnings": warnings, "variables": parsed["variables"]}
    if parsed["kind"] == "curl":
        return {**out, "request": requests[0]}
    return {**out, "collection": create_collection_with(
        parsed["name"],
        requests,
        auth=parsed.get("collection_auth"),
        variables=parsed.get("collection_variables"),
        description=parsed.get("description", ""),
    )}


def create_collection_with(name, requests: list[dict], *, auth: dict | None = None,
                           variables: list[dict] | None = None, description: str = "") -> dict:
    """Save already-cleaned requests (with ids) as a new collection."""
    with _lock:
        col: dict = {
            "id": _new_id("c"),
            "name": _clean_name(name, "Imported collection"),
            "description": _clean_description(description),
            "headers": [],
            "variables": _clean_rows(variables, "variables"),
            "requests": requests[:MAX_REQUESTS_PER_COLLECTION],
        }
        cleaned_auth = _clean_collection_auth(auth)
        if cleaned_auth:
            col["auth"] = cleaned_auth
        _write_collection(col)
    return col
def create_flow_from_collection(cid: str, name, folder) -> dict:
    """Write the collection's requests, in order, as a new flow YAML in the flow directory."""
    from api_chain_runner.ui import server
    from api_chain_runner.ui.requests_import import collection_to_steps
    col = _read_collection(cid)
    if not col["requests"]:
        raise StoreError("This collection has no requests to turn into a flow.")
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name or col["name"]).strip()).strip("._")
    safe = re.sub(r"\.ya?ml$", "", safe, flags=re.IGNORECASE)[:80]
    if not safe:
        raise StoreError("Enter a name for the flow.")
    root = os.path.realpath(server._flow_dir)
    target_dir = os.path.realpath(os.path.join(root, str(folder or "").strip().strip("/")))
    if target_dir != root and not target_dir.startswith(root + os.sep):
        raise StoreError("That folder is outside the flow directory.")
    if not os.path.isdir(target_dir):
        raise StoreError("That folder does not exist.")
    path = os.path.join(target_dir, safe + ".yaml")
    if os.path.exists(path) or os.path.exists(os.path.join(target_dir, safe + ".yml")):
        raise StoreError(f"A flow named '{safe}' already exists there. Pick another name.")
    steps, warnings = collection_to_steps(
        col["requests"],
        collection_auth=col.get("auth"),
        collection_headers=col.get("headers"),
    )
    dumped = yaml.dump({"chain": steps}, default_flow_style=False, allow_unicode=True, sort_keys=False,
                       default_style='"', Dumper=server._FlowDumper)
    try:
        with open(path, "x", encoding="utf-8") as fh:
            fh.write(server._format_yaml_for_readability(dumped))
    except OSError as exc:
        raise StoreError(f"Could not write the flow: {exc}") from None
    return {"path": os.path.relpath(path, root).replace(os.sep, "/"), "steps": len(steps), "warnings": warnings}
# ── Sending ───────────────────────────────────────────────────────────

def _safe_upload_name(name: str) -> str:
    base = os.path.basename((name or "").replace("\\", "/"))
    return base if base not in ("", ".", "..") else "upload"


def _file_fields(req: dict, uploads, tmp_dir: str) -> dict:
    """Form-data file rows -> ``{field: [paths]}``. A picked file is saved to ``tmp_dir``; a typed path
    must point at an existing file on this computer."""
    files: dict = {}
    for n, f in enumerate(req["fields"]):
        if f.get("type") != "file" or not f["enabled"] or not f["key"].strip():
            continue
        if req["body_mode"] != "form":
            raise StoreError("File fields need the Form-data body type")
        key = f["key"].strip()
        if f.get("upload"):
            part = uploads.get(f["upload"]) if hasattr(uploads, "get") else None
            if part is None:
                raise StoreError(f"The file for '{key}' was not uploaded. Choose it again.")
            folder = os.path.join(tmp_dir, str(n))
            os.makedirs(folder)
            dest = os.path.join(folder, _safe_upload_name(part.filename or f.get("file_name", "")))
            part.save(dest)
        elif f["value"].strip():
            dest = os.path.expanduser(f["value"].strip())
            if not os.path.isfile(dest):
                raise StoreError(f"File not found for '{key}': {f['value'].strip()}")
        elif f.get("file_name"):
            raise StoreError(f"Choose the file for '{key}' again (picked files are not kept after a reload)")
        else:
            continue
        files.setdefault(key, []).append(dest)
    return files


def send(spec: dict, uploads=None) -> dict:
    """Send one request on its own. ``${ENV:NAME}`` values come from the environment and .env files.
    ``uploads`` maps multipart part names to files picked in the browser (form-data file rows)."""
    with tempfile.TemporaryDirectory(prefix="acr-rq-upload-") as tmp:
        return _send(spec, uploads or {}, tmp)


def _dynamic_var(name: str) -> str | None:
    if name == "$guid":
        return str(uuid.uuid4())
    if name == "$timestamp":
        return str(int(time.time()))
    if name == "$isoTimestamp":
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    if name == "$randomInt":
        return str(random.randint(0, 1000))
    return None


def _sub_vars(value, col_vars: dict[str, str], _substitute_env_vars):
    """Resolve ``${ENV:NAME}``, ``{{var}}``, and Postman ``{{$...}}`` dynamic variables."""
    if isinstance(value, str):
        def repl_pm(m: re.Match) -> str:
            key = m.group(1)
            if key.startswith("$"):
                dyn = _dynamic_var(key)
                return dyn if dyn is not None else m.group(0)
            if key in col_vars:
                return col_vars[key]
            env_key = re.sub(r"[^A-Za-z0-9_]", "_", key)
            if key in os.environ:
                return os.environ[key]
            if env_key in os.environ:
                return os.environ[env_key]
            return m.group(0)

        out = _PM_VAR_REF.sub(repl_pm, value)
        out = _substitute_env_vars(out)
        if col_vars:
            out = _ENV_REF.sub(lambda m: col_vars.get(m.group(1), m.group(0)), out)
        return out
    if isinstance(value, list):
        return [_sub_vars(v, col_vars, _substitute_env_vars) for v in value]
    if isinstance(value, dict):
        return {k: _sub_vars(v, col_vars, _substitute_env_vars) for k, v in value.items()}
    return value


def _merge_headers(col_headers: list[dict], req_headers: list[dict]) -> dict[str, str]:
    merged: dict[str, str] = {}
    lower_to_key: dict[str, str] = {}
    for row in list(col_headers or []) + list(req_headers or []):
        if not row.get("enabled", True):
            continue
        key = row.get("key", "").strip()
        if not key:
            continue
        low = key.lower()
        if low in lower_to_key and lower_to_key[low] != key:
            merged.pop(lower_to_key[low], None)
        lower_to_key[low] = key
        merged[key] = row.get("value", "")
    return merged


def _send(spec: dict, uploads, tmp_dir: str) -> dict:
    from api_chain_runner.executor import StepExecutor
    from api_chain_runner.generator import UniqueDataGenerator
    from api_chain_runner.logger import ResultLogger
    from api_chain_runner.models import StepDefinition
    from api_chain_runner.resolver import ReferenceResolver
    from api_chain_runner.runner import _load_env_file, _substitute_env_vars
    from api_chain_runner.store import ResponseStore
    from api_chain_runner.ui import server

    req = _clean_request(spec, keep_upload=True)
    if not req["url"]:
        raise StoreError("Enter a URL to send")
    col = None
    cid = spec.get("collection_id") if isinstance(spec, dict) else None
    if isinstance(cid, str) and _COLLECTION_ID.match(cid):
        try:
            col = _read_collection(cid)
        except NotFound:
            col = None
    files = _file_fields(req, uploads, tmp_dir)
    for path in server._env_candidates():
        _load_env_file(path)
    headers = _merge_headers(col.get("headers", []) if col else [], req["headers"])
    payload = None
    body_type = {"form": "form", "urlencoded": "urlencoded", "raw": "raw"}.get(req["body_mode"])
    if req["body_mode"] == "json" and req["body"].strip():
        try:
            payload = json.loads(req["body"])
        except ValueError as exc:
            raise StoreError(f"Body must be valid JSON: {exc}") from None
    elif req["body_mode"] == "raw":
        payload = req["body"]
        if not any(k.lower() == "content-type" for k in headers):
            headers["Content-Type"] = RAW_CONTENT_TYPES.get(req.get("raw_type", "text"), "text/plain")
    elif req["body_mode"] in ("form", "urlencoded"):
        payload = {f["key"].strip(): f["value"] for f in req["fields"]
                   if f["enabled"] and f["key"].strip() and f.get("type") != "file"} or None
        # The HTTP client sets Content-Type itself (multipart boundary / urlencoded).
        headers = {k: v for k, v in headers.items() if k.lower() != "content-type"}

    auth = req.get("auth")
    if isinstance(auth, dict) and auth.get("type") == "inherit":
        auth = col.get("auth") if col else None

    col_vars = {
        v["key"].strip(): v["value"]
        for v in (col.get("variables", []) if col else [])
        if v.get("enabled", True) and v.get("key", "").strip()
    }
    url, headers, payload, auth = (_sub_vars(v, col_vars, _substitute_env_vars) for v in (req["url"], headers, payload, auth))
    serialized = json.dumps([url, headers, payload, auth], default=str)
    missing_env = set(_ENV_REF.findall(serialized))
    missing_pm = {m for m in _PM_VAR_REF.findall(serialized) if not m.startswith("$")}
    if missing_env and not missing_pm:
        missing = sorted(missing_env)
        names = ", ".join(missing)
        raise StoreError(f"Environment variable{'s' if len(missing) > 1 else ''} not set: {names}. "
                         "Add {} with the Environment button.".format("them" if len(missing) > 1 else "it"))
    missing = sorted(missing_env | missing_pm)
    if missing:
        names = ", ".join(missing)
        raise StoreError(f"Variable{'s' if len(missing) > 1 else ''} not set: {names}. "
                         "Add {} in Collection Settings or Environment.".format("them" if len(missing) > 1 else "it"))
    settings = req.get("settings") or {}
    step = StepDefinition(
        name=req["name"], method=req["method"], url=url, headers=headers, payload=payload, files=files or None,
        body_type=body_type, auth=auth, retry=False,
        timeout=settings.get("timeout", 30),
        follow_redirects=settings.get("follow_redirects", True),
        verify_ssl=settings.get("verify_ssl", True),
    )
    store = ResponseStore()
    resolver = ReferenceResolver(store)
    executor = StepExecutor(resolver=resolver, generator=UniqueDataGenerator(), store=store,
                            logger=ResultLogger(os.devnull))  # entries stay in memory; nothing is written
    resolved_url = resolver.resolve(step.url)
    result = executor.execute(step)
    body = result.response_body
    body_out = json.dumps(body, indent=2, default=str, ensure_ascii=False) if isinstance(body, (dict, list)) else str(body)
    return {
        "status_code": max(0, result.status_code or 0), "success": result.success, "duration_ms": round(result.duration_ms, 1),
        "error": result.error, "response_body": body_out, "response_headers": result.response_headers or {},
        "size_bytes": len(body_out.encode("utf-8")), "resolved_url": resolved_url,
    }


# ── Routes ────────────────────────────────────────────────────────────

def _guard(allow_multipart: bool = False):
    """Writes and sends must come from this app's own pages (same origin, JSON, custom header).
    The custom header also forces a CORS preflight, so other sites cannot post multipart forms here."""
    from api_chain_runner.ui.server import _same_origin
    if not _same_origin(request) or request.headers.get("X-ACR-Request") != "1":
        return jsonify({"error": "cross-origin requests are not allowed"}), 403
    multipart_ok = allow_multipart and request.mimetype == "multipart/form-data"
    if request.method in ("POST", "PUT", "PATCH") and not request.is_json and not multipart_ok:
        return jsonify({"error": "JSON body required"}), 400
    return None


def _fail(exc: StoreError):
    return jsonify({"error": str(exc)}), exc.status


@bp.route("/requests")
def requests_page():
    return render_template("requests.html")


@bp.route("/api/collections")
def api_list_collections():
    return jsonify({"collections": list_collections(), "store": base_dir()})


@bp.route("/api/collections", methods=["POST"])
def api_create_collection():
    if (bad := _guard()):
        return bad
    try:
        return jsonify(create_collection((request.get_json(silent=True) or {}).get("name"))), 201
    except StoreError as exc:
        return _fail(exc)


@bp.route("/api/collections/<cid>", methods=["PATCH", "DELETE"])
def api_collection(cid):
    if (bad := _guard()):
        return bad
    try:
        if request.method == "DELETE":
            delete_collection(cid)
            return jsonify({"success": True})
        return jsonify(update_collection(cid, request.get_json(silent=True) or {}))
    except StoreError as exc:
        return _fail(exc)


@bp.route("/api/collections/<cid>/export")
def api_export_collection(cid):
    from api_chain_runner.ui.requests_import import export_collection_postman
    try:
        col = _read_collection(cid)
    except StoreError as exc:
        return _fail(exc)
    doc = export_collection_postman(col)
    payload = json.dumps(doc, indent=2, ensure_ascii=False)
    if request.args.get("download") == "1":
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", col["name"]).strip("._") or "collection"
        return Response(
            payload,
            mimetype="application/json",
            headers={"Content-Disposition": f'attachment; filename="{safe}.postman_collection.json"'},
        )
    return Response(payload, mimetype="application/json")


@bp.route("/api/requests/import", methods=["POST"])
def api_import():
    if (bad := _guard()):
        return bad
    try:
        return jsonify(import_text((request.get_json(silent=True) or {}).get("text"))), 201
    except StoreError as exc:
        return _fail(exc)
@bp.route("/api/collections/<cid>/flow", methods=["POST"])
def api_collection_to_flow(cid):
    if (bad := _guard()):
        return bad
    body = request.get_json(silent=True) or {}
    try:
        return jsonify(create_flow_from_collection(cid, body.get("name"), body.get("folder"))), 201
    except StoreError as exc:
        return _fail(exc)
@bp.route("/api/collections/<cid>/requests", methods=["POST"])
def api_add_request(cid):
    if (bad := _guard()):
        return bad
    try:
        return jsonify(save_request(cid, request.get_json(silent=True))), 201
    except StoreError as exc:
        return _fail(exc)


@bp.route("/api/collections/<cid>/requests/<rid>", methods=["PUT", "DELETE"])
def api_request(cid, rid):
    if (bad := _guard()):
        return bad
    try:
        if request.method == "DELETE":
            delete_request(cid, rid)
            return jsonify({"success": True})
        return jsonify(save_request(cid, request.get_json(silent=True), rid))
    except StoreError as exc:
        return _fail(exc)


@bp.route("/api/requests/history")
def api_history():
    return jsonify({"history": list_history()})


@bp.route("/api/requests/history", methods=["DELETE"])
def api_clear_history():
    if (bad := _guard()):
        return bad
    clear_history()
    return jsonify({"success": True})


@bp.route("/api/requests/history/<hid>", methods=["DELETE"])
def api_delete_history_entry(hid):
    if (bad := _guard()):
        return bad
    delete_history_entry(hid)
    return jsonify({"success": True})
def _record_send(spec, status_code: int, success: bool, duration_ms, error=None, response: dict | None = None) -> None:
    """Add one send to the history. It is a convenience, so a bad spec or a read-only home folder never fails the send."""
    try:
        entry: dict = {
            "id": _new_id("h"), "at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "status_code": status_code, "success": success, "duration_ms": duration_ms,
            "request": _clean_request(spec),
        }
        if error:
            entry["error"] = str(error)[:300]
        if isinstance(response, dict):
            body = response.get("response_body") or ""
            if len(body) > MAX_HISTORY_BODY:
                entry["response_body"] = body[:MAX_HISTORY_BODY]
                entry["response_truncated"] = True
            else:
                entry["response_body"] = body
            hdrs = response.get("response_headers")
            if isinstance(hdrs, dict):
                entry["response_headers"] = dict(list(hdrs.items())[:100])
            entry["size_bytes"] = response.get("size_bytes", len(body.encode("utf-8")))
            if response.get("resolved_url"):
                entry["resolved_url"] = response["resolved_url"]
        add_history(entry)
    except (OSError, StoreError):
        pass
def _record_failed_send(spec, error: str) -> None:
    """A send that stopped before a response (unset variable, bad JSON, missing file) still shows in the history."""
    if isinstance(spec, dict) and str(spec.get("url") or "").strip():
        _record_send(spec, 0, False, None, error)
@bp.route("/api/requests/send", methods=["POST"])
def api_send():
    if (bad := _guard(allow_multipart=True)):
        return bad
    uploads = {}
    if request.mimetype == "multipart/form-data":
        try:
            spec = json.loads(request.form.get("meta", ""))
        except ValueError:
            return jsonify({"error": "meta must be JSON"}), 400
        uploads = request.files
    else:
        spec = request.get_json(silent=True)
    try:
        out = send(spec, uploads)
    except StoreError as exc:
        _record_failed_send(spec, str(exc))
        return _fail(exc)
    except ReferenceError as exc:
        _record_failed_send(spec, str(exc))
        return jsonify({"error": str(exc), "unresolved_reference": True}), 400
    except Exception as exc:  # network errors, bad URLs
        _record_failed_send(spec, str(exc))
        return jsonify({"error": str(exc)}), 400
    _record_send(spec, out["status_code"], out["success"], out["duration_ms"], out.get("error"), out)
    return jsonify(out)
