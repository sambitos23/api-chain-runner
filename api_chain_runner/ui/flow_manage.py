"""Flow files: rename, duplicate, delete, and export to other formats.

A flow is ``<name>.yaml`` in the flow directory. Two files can sit next to it and belong to it: the
documentation (``<name>.doc.yaml``) and the test cases (``<name>.cases.yaml`` or ``.yml``). They move, copy
and go with the flow. Images uploaded to the documentation live in ``docs/<name>/``; they are left where they
are, because the documentation text points at them by path.
"""
from __future__ import annotations

import json
import os
import re
import shutil

import yaml
from flask import Blueprint, Response, jsonify, request

bp = Blueprint("flow_manage", __name__)
_COMPANIONS = (".doc.yaml", ".cases.yaml", ".cases.yml")
EXPORT_FORMATS = {
    "postman": ("application/json", ".postman_collection.json"),
    "openapi": ("application/json", ".openapi.json"),
    "openapi-yaml": ("application/yaml", ".openapi.yaml"),
    "curl": ("text/x-shellscript", ".sh"),
    "yaml": ("application/yaml", ".yaml"),
}


class FlowError(ValueError):
    status = 400


class FlowNotFound(FlowError):
    status = 404


def _flow_dir() -> str:
    from api_chain_runner.ui import server
    return os.path.realpath(server._flow_dir)


def _resolve(flow_path: str) -> str:
    """Absolute path of an existing flow file inside the flow directory."""
    root = _flow_dir()
    path = os.path.realpath(os.path.join(root, flow_path))
    if not path.startswith(root + os.sep) or os.path.splitext(path)[1] not in (".yaml", ".yml") or not os.path.isfile(path):
        raise FlowNotFound("flow not found")
    return path


def _stem(path: str) -> str:
    return os.path.splitext(os.path.basename(path))[0]


def _companions(path: str) -> list[str]:
    stem = os.path.splitext(path)[0]
    return [stem + ext for ext in _COMPANIONS if os.path.isfile(stem + ext)]


def _clean_name(value) -> str:
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or "").strip()).strip("._")
    name = re.sub(r"\.ya?ml$", "", name, flags=re.IGNORECASE)
    if not name:
        raise FlowError("Enter a name for the flow.")
    return name[:80]


def _taken(folder: str, stem: str) -> bool:
    return any(os.path.exists(os.path.join(folder, stem + ext)) for ext in (".yaml", ".yml", *_COMPANIONS))


def _rel(path: str) -> str:
    return os.path.relpath(path, _flow_dir()).replace(os.sep, "/")


def rename_flow(flow_path: str, name) -> str:
    path = _resolve(flow_path)
    folder, ext = os.path.dirname(path), os.path.splitext(path)[1]
    stem = _clean_name(name)
    if stem == _stem(path):
        return _rel(path)
    if _taken(folder, stem):
        raise FlowError(f"A flow named '{stem}' already exists in that folder.")
    moves = [(path, os.path.join(folder, stem + ext))]
    for old in _companions(path):
        suffix = old[len(os.path.splitext(path)[0]):]
        moves.append((old, os.path.join(folder, stem + suffix)))
    for old, new in moves:
        os.rename(old, new)
    return _rel(moves[0][1])


def duplicate_flow(flow_path: str, name=None) -> str:
    path = _resolve(flow_path)
    folder, ext = os.path.dirname(path), os.path.splitext(path)[1]
    if name:
        stem = _clean_name(name)
        if _taken(folder, stem):
            raise FlowError(f"A flow named '{stem}' already exists in that folder.")
    else:
        base, n = _stem(path) + "_copy", 1
        stem = base
        while _taken(folder, stem):
            n += 1
            stem = f"{base}{n}"
    copies = [(path, os.path.join(folder, stem + ext))]
    for old in _companions(path):
        copies.append((old, os.path.join(folder, stem + old[len(os.path.splitext(path)[0]):])))
    for old, new in copies:
        shutil.copy2(old, new)
    return _rel(copies[0][1])


def delete_flow(flow_path: str) -> list[str]:
    path = _resolve(flow_path)
    doomed = [path, *_companions(path)]
    for item in doomed:
        os.unlink(item)
    return [_rel(p) for p in doomed]


def load_steps(flow_path: str) -> tuple[str, list]:
    path = _resolve(flow_path)
    try:
        with open(path, encoding="utf-8") as fh:
            raw = yaml.safe_load(fh)
    except (OSError, yaml.YAMLError) as exc:
        raise FlowError(f"Could not read the flow: {exc}") from None
    chain = raw.get("chain") if isinstance(raw, dict) else None
    if not isinstance(chain, list):
        raise FlowError("That file has no 'chain' list.")
    return _stem(path), chain


def export_flow(flow_path: str, fmt: str) -> tuple[str, bytes, str]:
    """Return ``(filename, content, mimetype)`` for a download."""
    from api_chain_runner.ui import flow_export
    if fmt not in EXPORT_FORMATS:
        raise FlowNotFound("unknown export format")
    mime, suffix = EXPORT_FORMATS[fmt]
    stem, chain = load_steps(flow_path)
    if fmt == "yaml":
        with open(_resolve(flow_path), "rb") as fh:
            return stem + suffix, fh.read(), mime
    requests, _ = flow_export.steps_to_requests(chain)
    if not requests:
        raise FlowError("This flow has no API steps to export.")
    if fmt == "postman":
        text = json.dumps(flow_export.to_postman(stem, requests), indent=2, ensure_ascii=False)
    elif fmt == "curl":
        text = flow_export.to_curl(stem, requests)
    else:
        doc, _ = flow_export.to_openapi(stem, requests)
        text = (json.dumps(doc, indent=2, ensure_ascii=False) if fmt == "openapi"
                else yaml.safe_dump(doc, sort_keys=False, allow_unicode=True))
    return stem + suffix, text.encode("utf-8"), mime


def flow_to_collection(flow_path: str, name=None) -> dict:
    """Save the flow's API steps in the Requests page as a new collection."""
    from api_chain_runner.ui import flow_export, requests_space
    stem, chain = load_steps(flow_path)
    requests, warnings = flow_export.steps_to_requests(chain)
    if not requests:
        raise FlowError("This flow has no API steps to save.")
    cleaned = []
    for raw in requests:
        try:
            cleaned.append(requests_space._clean_request(raw, keep_id=True))
        except requests_space.StoreError as exc:
            warnings.append(f"{raw['name']}: {exc}")
    col = requests_space.create_collection_with(str(name or stem).strip() or stem, cleaned)
    return {"collection": {"id": col["id"], "name": col["name"], "requests": len(col["requests"])}, "warnings": warnings}


# ── Routes ────────────────────────────────────────────────────────────
def _guard():
    from api_chain_runner.ui.requests_space import _guard as guard
    return guard()


def _fail(exc: FlowError):
    return jsonify({"error": str(exc)}), exc.status


@bp.route("/api/flow/<path:flow_path>/rename", methods=["POST"])
def api_rename(flow_path):
    if (bad := _guard()):
        return bad
    try:
        return jsonify({"success": True, "path": rename_flow(flow_path, (request.get_json(silent=True) or {}).get("name"))})
    except FlowError as exc:
        return _fail(exc)
    except OSError as exc:
        return jsonify({"error": f"Could not rename: {exc}"}), 500


@bp.route("/api/flow/<path:flow_path>/duplicate", methods=["POST"])
def api_duplicate(flow_path):
    if (bad := _guard()):
        return bad
    try:
        return jsonify({"success": True, "path": duplicate_flow(flow_path, (request.get_json(silent=True) or {}).get("name"))}), 201
    except FlowError as exc:
        return _fail(exc)
    except OSError as exc:
        return jsonify({"error": f"Could not duplicate: {exc}"}), 500


@bp.route("/api/flow/<path:flow_path>", methods=["DELETE"])
def api_delete(flow_path):
    if (bad := _guard()):
        return bad
    try:
        return jsonify({"success": True, "deleted": delete_flow(flow_path)})
    except FlowError as exc:
        return _fail(exc)
    except OSError as exc:
        return jsonify({"error": f"Could not delete: {exc}"}), 500


@bp.route("/api/flow/<path:flow_path>/export/<fmt>")
def api_export(flow_path, fmt):
    try:
        filename, content, mime = export_flow(flow_path, fmt)
    except FlowError as exc:
        return _fail(exc)
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", filename)
    return Response(content, mimetype=mime, headers={"Content-Disposition": f'attachment; filename="{safe}"',
                                                     "X-Content-Type-Options": "nosniff"})


@bp.route("/api/flow/<path:flow_path>/to-collection", methods=["POST"])
def api_to_collection(flow_path):
    if (bad := _guard()):
        return bad
    try:
        return jsonify(flow_to_collection(flow_path, (request.get_json(silent=True) or {}).get("name"))), 201
    except FlowError as exc:
        return _fail(exc)
