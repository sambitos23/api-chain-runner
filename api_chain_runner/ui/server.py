"""Flask server for the API Chain Runner web UI."""

from __future__ import annotations

import copy
import csv
import io
import dataclasses
import glob
import json
import os
import re
import shutil
import tempfile
import threading
import time
import webbrowser
from datetime import datetime
from urllib.parse import quote, unquote, urlparse
from pathlib import Path

import yaml
from flask import Flask, jsonify, redirect, render_template, request, Response

from api_chain_runner.runner import ChainRunner, _substitute_env_vars
from api_chain_runner import cases as case_tools
from api_chain_runner.models import VALID_CONDITION_OPERATORS, ConfigurationError, normalize_auth, normalize_manual_inputs
from api_chain_runner.models import normalize_browser_actions, normalize_browser_extract
from api_chain_runner.pause import RunStopped

app = Flask(
    __name__,
    template_folder=os.path.join(os.path.dirname(__file__), "templates"),
    static_folder=os.path.join(os.path.dirname(__file__), "static"),
)

# Requests page: single requests saved in collections, kept outside the flow directory.
from api_chain_runner.ui.requests_space import bp as _requests_bp  # noqa: E402

app.register_blueprint(_requests_bp)
# Flow management (rename, duplicate, delete) and exports.
from api_chain_runner.ui.flow_manage import bp as _flow_manage_bp  # noqa: E402
app.register_blueprint(_flow_manage_bp)

# Will be set by start_server()
_flow_dir: str = "."


def _local_timestamp() -> str:
    """Return the local timezone timestamp used by the UI response timeline."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _discover_flows(base_dir: str) -> list[dict]:
    """Recursively find all .yaml/.yml files and extract chain metadata."""
    flows = []
    for ext in ("**/*.yaml", "**/*.yml"):
        for filepath in glob.glob(os.path.join(base_dir, ext), recursive=True):
            try:
                with open(filepath, "r", encoding="utf-8") as f:
                    raw = yaml.safe_load(f)
                if not isinstance(raw, dict) or "chain" not in raw:
                    continue
                chain = raw["chain"]
                if not isinstance(chain, list):
                    continue
                rel_path = os.path.relpath(filepath, base_dir)
                # Determine folder group
                parts = Path(rel_path).parts
                folder = "/".join(parts[:-1]) if len(parts) > 1 else ""
                flows.append({
                    "name": Path(filepath).stem,
                    "path": rel_path,
                    "abs_path": os.path.abspath(filepath),
                    "step_count": len(chain),
                    "folder": folder,
                    "has_docs": os.path.isfile(os.path.splitext(filepath)[0] + ".doc.yaml"),
                })
            except Exception:
                continue
    flows.sort(key=lambda f: f["path"])
    return flows


def _build_flow_tree(flows: list[dict]) -> dict:
    """Group discovered flows into a folder tree for the dashboard and sidebar.

    Each node has ``name``, ``path`` (folder path, "" for the root), ``flows``,
    ``children`` and ``total`` (flows in this folder and everything below it).
    """
    root: dict = {"name": "", "path": "", "flows": [], "children": [], "total": 0}
    for flow in flows:
        node = root
        node["total"] += 1
        parts = [p for p in flow["folder"].split("/") if p]
        for i, part in enumerate(parts):
            child = next((c for c in node["children"] if c["name"] == part), None)
            if child is None:
                child = {"name": part, "path": "/".join(parts[: i + 1]),
                         "flows": [], "children": [], "total": 0}
                node["children"].append(child)
            node = child
            node["total"] += 1
        node["flows"].append(flow)

    def _sort(node: dict) -> None:
        node["children"].sort(key=lambda c: c["name"].lower())
        node["flows"].sort(key=lambda f: f["name"].lower())
        for c in node["children"]:
            _sort(c)

    _sort(root)
    return root


def _normalize_conditions(value, *, field_name="condition", store=False) -> list[dict]:
    """Return condition data in the UI's ordered-list representation.

    ChainRunner accepts both the legacy single mapping form and the current
    list form.  The UI always receives and persists a list.  With ``store=False``
    (what the editor is shown) every ``expected_value`` is editor text: a text
    value that looks like a number is shown in quotes.  With ``store=True`` (what
    is written to the YAML) typed text is converted: ``1`` is saved as the number
    1 and ``'1'`` as the text 1.  ChainRunner reads both as text, so comparison
    semantics do not change.
    """
    if value is None:
        return []
    entries = [value] if isinstance(value, dict) else value
    if not isinstance(entries, list):
        raise ValueError(f"'{field_name}' must be a mapping or list of mappings")

    normalized = []
    required = ("step", "key_path", "expected_value")
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ValueError(f"condition at index {index} must be a mapping")
        missing = [name for name in required if name not in entry]
        if missing:
            raise ValueError(
                f"condition at index {index} missing required field(s): {', '.join(missing)}"
            )
        if not isinstance(entry["step"], str) or not entry["step"].strip():
            raise ValueError(f"condition at index {index} 'step' must be a non-empty string")
        if not isinstance(entry["key_path"], str) or not entry["key_path"].strip():
            raise ValueError(f"condition at index {index} 'key_path' must be a non-empty string")
        operator = str(entry.get("operator", "equals")).strip().lower()
        if operator not in VALID_CONDITION_OPERATORS:
            raise ValueError(
                f"condition at index {index} has invalid operator '{operator}'"
            )
        normalized_entry = {
            "step": entry["step"],
            "key_path": entry["key_path"],
            "expected_value": case_tools.typed_value(entry["expected_value"]) if store else case_tools.editor_text(entry["expected_value"]),
        }
        # Keep legacy YAML/UI output unchanged when operator was omitted.
        if "operator" in entry:
            normalized_entry["operator"] = operator
        normalized.append(normalized_entry)
    return normalized


def _parse_chain(filepath: str) -> dict:
    """Parse a YAML chain file and return structured data for visualization."""
    with open(filepath, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)

    chain = raw.get("chain", [])
    steps = []
    for step in chain:
        if not isinstance(step, dict):
            continue
        condition = _normalize_conditions(step.get("condition"))
        is_browser = str(step.get("type") or "").strip().lower() == "browser" or step.get("browser") is True
        step_info = {
            "name": step.get("name", "unnamed"),
            "method": "MANUAL" if step.get("manual") else ("BROWSER" if is_browser else step.get("method", "GET")),
            "url": step.get("url", ""),
            "browser": is_browser,
            "actions": step.get("actions", []),
            "extract": step.get("extract"),
            "headless": step.get("headless", True),
            "storage_state": step.get("storage_state"),
            "fallback_to_manual": bool(step.get("fallback_to_manual", False)),
            "timeout": step.get("timeout", 30),
            "continue_on_error": step.get("continue_on_error", True),
            "delay": step.get("delay", 0),
            "has_polling": isinstance(step.get("polling"), dict),
            "has_payload": "payload" in step,
            "has_files": "files" in step,
            "has_auth": isinstance(step.get("auth"), dict) and bool(step["auth"].get("type")),
            "auth": step.get("auth"),
            "body_type": step.get("body_type"),
            "has_unique_fields": "unique_fields" in step,
            "has_condition": bool(condition),
            "condition": condition,
            "manual": step.get("manual", False),
            "instruction": step.get("instruction", ""),
            "print_ref": step.get("print_ref", []),
            "inputs": step.get("inputs"),
            "headers": step.get("headers", {}),
            "print_keys": step.get("print_keys", []),
            "payload": step.get("payload"),
            "unique_fields": step.get("unique_fields"),
            "files": step.get("files"),
            "eval_keys": step.get("eval_keys"),
            "eval_condition": step.get("eval_condition", ""),
            "success_message": step.get("success_message", ""),
            "failure_message": step.get("failure_message", ""),
            "retry": step.get("retry"),
        }
        if isinstance(step.get("polling"), dict):
            p = step["polling"]
            step_info["polling"] = {
                "key_path": p.get("key_path", ""),
                "expected_values": p.get("expected_values", []),
                "interval": p.get("interval", 5),
                "max_timeout": p.get("max_timeout", 120),
            }
        steps.append(step_info)

    return {
        "name": Path(filepath).stem,
        "variables": list(raw.get("variables", {}).keys()) if raw.get("variables") else [],
        "steps": steps,
    }


def _read_raw_yaml(filepath: str) -> str:
    """Read raw YAML content for editing."""
    with open(filepath, "r", encoding="utf-8") as f:
        return f.read()


def _validate_step_names(raw: dict) -> None:
    """Validate only the required and unique names in a candidate chain."""
    chain = raw.get("chain") if isinstance(raw, dict) else None
    if not isinstance(chain, list) or not chain:
        raise ValueError("Configuration must contain a non-empty 'chain' list.")

    seen = set()
    for index, step in enumerate(chain):
        if not isinstance(step, dict):
            raise ValueError(f"Step at index {index} must be a mapping.")
        name = step.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"Step at index {index} must have a non-empty name.")
        normalized = name.strip()
        if normalized in seen:
            raise ValueError(f"Duplicate step name '{normalized}'. Step names must be unique.")
        seen.add(normalized)


def _checked_request_options(step: dict, fields: dict) -> dict:
    """Validate ``auth`` and ``body_type`` in ``fields`` (an update or a new step) and return the compact versions.
    ``json`` is the default body type, so it is stored as nothing."""
    out = dict(fields)
    if "auth" in out:
        try:
            out["auth"] = normalize_auth(out["auth"], str(step.get("name", "")))
        except ConfigurationError as exc:
            raise ValueError(str(exc)) from exc
    if "body_type" in out:
        if out["body_type"] in (None, "", "json"):
            out["body_type"] = None
        elif out["body_type"] not in ("form", "urlencoded"):
            raise ValueError("body_type must be json, form or urlencoded")
    return out
def _checked_manual_inputs(step: dict):
    """Validate a step's ``inputs`` before it is written, returning the compact form to store (or None)."""
    if "inputs" not in step or step["inputs"] in (None, [], ""):
        return None
    if not step.get("manual"):
        raise ValueError("inputs are only supported on manual steps")
    try:
        normalized = normalize_manual_inputs(step["inputs"], str(step.get("name", "")))
    except ConfigurationError as exc:
        raise ValueError(str(exc)) from exc
    compact = []
    for spec in normalized or []:
        extra = {k: v for k, v in (("label", spec["label"] if spec["label"] != spec["key"] else None),
                                   ("secret", True if spec["secret"] else None),
                                   ("required", False if not spec["required"] else None),
                                   ("default", spec["default"] or None)) if v is not None}
        compact.append({"key": spec["key"], **extra} if extra else spec["key"])
    return compact


class _FlowDumper(yaml.Dumper):
    """Writes the flow file with text in double quotes, as the editor always did, but numbers, true / false and
    null as plain YAML (``delay: 5``, not ``delay: !!int "5"``), so a number stays a number to anyone reading the file."""


def _plain_scalar(represent):
    def inner(dumper, data):
        node = represent(dumper, data)
        node.style = None
        return node
    return inner


for _type, _represent in ((int, yaml.Dumper.represent_int), (float, yaml.Dumper.represent_float),
                          (bool, yaml.Dumper.represent_bool), (type(None), yaml.Dumper.represent_none)):
    _FlowDumper.add_representer(_type, _plain_scalar(_represent))


def _format_yaml_for_readability(yaml_str: str) -> str:
    """Post-process YAML to add blank lines before each step for better readability."""
    # Add newline before '- name:' if it's not already preceded by a blank line
    import re
    # Match '- name:' that starts a line (possibly with indentation)
    formatted = re.sub(r'(\n\s*-\s+name:)', r'\n\1', yaml_str)
    # Avoid triple newlines if double already existed
    formatted = formatted.replace('\n\n\n', '\n\n')
    return formatted.strip() + '\n'


# ── Active run tracking ──────────────────────────────────────────────
_active_runs: dict[str, dict] = {}
_active_runners: dict[str, ChainRunner] = {}
_manual_events: dict[str, threading.Event] = {}
# Values typed into a manual step's input form, handed from the request thread to the run thread.
_manual_values: dict[str, dict] = {}
# Runners kept alive after a stop-on-fail abort so the failed step can be
# retried with the same response store (context). Keyed by run_id.
_retry_contexts: dict[str, dict] = {}
# Last known step responses per flow file, so a single step sent from the
# request panel can resolve ${step.key} references from earlier runs/sends.
_flow_stores: dict[str, dict] = {}
# Files uploaded from the browser for a selected run, removed when the run ends for good.
_run_temp_dirs: dict[str, str] = {}


def _cleanup_run_files(run_id: str) -> None:
    folder = _run_temp_dirs.pop(run_id, None)
    if folder:
        shutil.rmtree(folder, ignore_errors=True)
_MAX_RETRY_CONTEXTS = 10
_run_lock = threading.Lock()


def _coerce_like(original, text):
    """Convert user-entered *text* back to the type of the *original* template value."""
    text = "" if text is None else str(text)
    if isinstance(original, bool):
        return text.strip().lower() == "true"
    if isinstance(original, int):
        try:
            return int(text.strip())
        except ValueError:
            return text
    if isinstance(original, float):
        try:
            return float(text.strip())
        except ValueError:
            return text
    return text


def _set_payload_value(payload, path: list, text) -> None:
    """Set the leaf at *path* (dict keys / list indexes) in *payload* in place."""
    if not isinstance(path, list) or not path:
        raise ValueError("payload override path must be a non-empty list")
    node = payload
    for seg in path[:-1]:
        node = node[seg] if isinstance(node, list) and isinstance(seg, int) else node[str(seg)]
    last = path[-1]
    if isinstance(node, list):
        if not isinstance(last, int) or isinstance(last, bool):
            raise ValueError(f"invalid payload path {path!r}")
        node[last] = _coerce_like(node[last], text)
    elif isinstance(node, dict) and str(last) in node:
        node[str(last)] = _coerce_like(node[str(last)], text)
    else:
        raise ValueError(f"invalid payload path {path!r}")


def _apply_query_overrides(url: str, overrides: list) -> str:
    """Replace the value of query-string parts (by position) in *url*."""
    base, sep, rest = url.partition("?")
    if not sep:
        raise ValueError("step URL has no query string")
    rest, hsep, fragment = rest.partition("#")
    parts = rest.split("&")
    for item in overrides:
        idx, value = item.get("index"), item.get("value")
        if not isinstance(idx, int) or isinstance(idx, bool) or not 0 <= idx < len(parts):
            raise ValueError("invalid query parameter index")
        key = parts[idx].partition("=")[0]
        parts[idx] = f"{key}={quote('' if value is None else str(value), safe='${}')}"
    return f"{base}?{'&'.join(parts)}{hsep}{fragment}"


def _apply_overrides(runner: ChainRunner, overrides: dict) -> None:
    """Apply per-run payload/query overrides to the runner's in-memory steps.

    The flow YAML is never modified. *overrides* maps a step index (as a
    string) to ``{"query": [{"index", "value"}], "payload": [{"path", "value"}]}``.
    """
    for key, spec in overrides.items():
        try:
            idx = int(key)
        except (TypeError, ValueError):
            raise ValueError(f"invalid step index {key!r}")
        if not 0 <= idx < len(runner.steps) or not isinstance(spec, dict):
            raise ValueError(f"invalid step index {key!r}")
        step = runner.steps[idx]
        changes = {}
        if spec.get("query"):
            changes["url"] = _apply_query_overrides(step.url, spec["query"])
        if spec.get("payload"):
            if not isinstance(step.payload, (dict, list)):
                raise ValueError(f"step '{step.name}' has no payload to override")
            payload = copy.deepcopy(step.payload)
            for item in spec["payload"]:
                _set_payload_value(payload, item.get("path"), item.get("value"))
            changes["payload"] = payload
        if spec.get("files"):
            if not isinstance(step.files, dict):
                raise ValueError(f"step '{step.name}' has no files to override")
            files = copy.deepcopy(step.files)
            for item in spec["files"]:
                field, index, path = item.get("field"), item.get("index"), item.get("path")
                if field not in files or not isinstance(path, str) or not path.strip():
                    raise ValueError(f"invalid file override for step '{step.name}'")
                current = files[field]
                if isinstance(current, list):
                    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(current):
                        raise ValueError(f"invalid file index for field '{field}'")
                    current[index] = path.strip()
                elif index in (0, None):
                    files[field] = path.strip()
                else:
                    raise ValueError(f"invalid file index for field '{field}'")
            changes["files"] = files
        if changes:
            runner.steps[idx] = dataclasses.replace(step, **changes)


def _printed_keys_for(step, body) -> dict[str, str]:
    """Resolve ``step.print_keys`` against a response body ("—" when a key is missing)."""
    from api_chain_runner.executor import StepExecutor
    printed: dict[str, str] = {}
    for kp in step.print_keys or []:
        if isinstance(body, dict):
            try:
                val = StepExecutor._get_nested(body, kp)
                printed[kp] = str(val) if val is not None else "null"
            except Exception:
                printed[kp] = "—"
        else:
            printed[kp] = "—"
    return printed


def _record_live_attempt(run_id: str, idx: int, step, result, attempt: int) -> None:
    """Publish the latest polling attempt of the running step (only when it has print_keys)."""
    if not step.print_keys:
        return
    live = {
        "step_index": idx,
        "step_name": step.name,
        "attempt": attempt,
        "status_code": result.status_code,
        "printed_keys": _printed_keys_for(step, result.response_body),
        "updated_at": _local_timestamp(),
    }
    with _run_lock:
        run = _active_runs.get(run_id)
        if run is not None:
            run["live"] = live


def _set_run_delay(run_id: str, delay: dict | None) -> None:
    with _run_lock:
        run = _active_runs.get(run_id)
        if run is not None:
            run["delay"] = delay


def _wait_step_delay(run_id: str, runner: ChainRunner, idx: int, seconds: float) -> None:
    """Wait out a step's ``delay`` and publish the seconds left, so the flow card can count down.

    Like ``executor._interruptible_sleep``: paused time does not count and a stop request ends the wait.
    """
    pc = runner.pause_controller
    remaining = float(seconds)
    try:
        while remaining > 0:
            _set_run_delay(run_id, {"step_index": idx, "seconds": seconds, "remaining": round(remaining, 2)})
            pc.wait_if_paused()
            if pc.stop_requested:
                return
            chunk = min(0.25, remaining)
            time.sleep(chunk)
            remaining -= chunk
    finally:
        _set_run_delay(run_id, None)


def _finish_stopped(run_id: str, runner: ChainRunner, filepath: str, idx: int, step_result: dict | None) -> None:
    """End a run the user stopped. Keeps the results gathered so far as the report."""
    step = runner.steps[idx]
    with _run_lock:
        run = _active_runs[run_id]
        if step_result is not None:
            run["results"].append(step_result)
        run["status"] = "stopped"
        run["error"] = f"Run stopped by user at step '{step.name}'"
        run["waiting_manual"] = False
        run["manual_instruction"] = ""
        run["manual_step_name"] = ""
        run["manual_print_ref"] = []
        run["live"] = None
        run["retryable"] = False
        _flow_stores[filepath] = dict(runner.store._data)
        _active_runners.pop(run_id, None)
        _manual_events.pop(run_id, None)


def _stopped_step_result(step, partial, execution_time: str) -> dict:
    """Result row for the step that was in progress when the user stopped the run."""
    row = {
        "step_name": step.name,
        "status_code": partial.status_code if partial is not None else 0,
        "success": False,
        "duration_ms": round(partial.duration_ms, 1) if partial is not None else 0,
        "executed_at": execution_time or _local_timestamp(),
        "error": "Stopped by user",
        "stopped": True,
    }
    if partial is not None:
        body = partial.response_body
        row["response_body"] = json.dumps(body, indent=2, default=str) if isinstance(body, (dict, list)) else str(body)
        if step.print_keys:
            row["printed_keys"] = _printed_keys_for(step, body)
    return row


def _abort_run(run_id: str, runner: ChainRunner, filepath: str, idx: int, step_result: dict) -> None:
    """Mark a run aborted at step *idx* and keep its runner so it can be retried."""
    step = runner.steps[idx]
    with _run_lock:
        run = _active_runs[run_id]
        run["results"].append(step_result)
        run["status"] = "aborted"
        run["error"] = f"Chain aborted at step '{step.name}'"
        run["retryable"] = True
        run["failed_step_index"] = idx
        # Add placeholders for remaining steps so UI can show print_keys hints
        for remaining_idx, remaining_step in enumerate(runner.steps[idx + 1:], start=idx + 1):
            placeholder = {
                "step_name": remaining_step.name,
                "status_code": 0,
                "success": False,
                "duration_ms": 0,
                "executed_at": "",
                "error": "Not executed (chain aborted)",
                "skipped": True,
            }
            selected = getattr(runner, "_selected_indexes", None)
            if selected is not None and remaining_idx not in selected:
                placeholder.update(success=True, error="Not selected", not_selected=True)
            if remaining_step.print_keys:
                placeholder["printed_keys"] = {kp: "—" for kp in remaining_step.print_keys}
            run["results"].append(placeholder)
        _active_runners.pop(run_id, None)
        _manual_events.pop(run_id, None)
        _remember_retry_context(run_id, runner, filepath)
        _flow_stores[filepath] = dict(runner.store._data)
def _remember_retry_context(run_id: str, runner: ChainRunner, filepath: str, batch: bool = False) -> None:
    """Keep *runner* so *run_id* can be resumed. Call with ``_run_lock`` held.

    Flow-page runs are capped at ``_MAX_RETRY_CONTEXTS`` (oldest dropped first). Runs of a test-case batch are
    exempt from that cap: they are dropped together with their batch (``_MAX_BATCHES``).
    """
    _retry_contexts[run_id] = {"runner": runner, "filepath": filepath, "batch": batch}
    while sum(1 for c in _retry_contexts.values() if not c.get("batch")) > _MAX_RETRY_CONTEXTS:
        oldest = next(k for k, c in _retry_contexts.items() if not c.get("batch"))
        _retry_contexts.pop(oldest, None)
        _cleanup_run_files(oldest)
        stale = _active_runs.get(oldest)
        if stale:
            stale["retryable"] = False


def _new_run_state() -> dict:
    return {
        "status": "running",
        "paused": False,
        "waiting_manual": False,
        "manual_instruction": "",
        "manual_step_name": "",
        "manual_print_ref": [],
        "manual_seq": 0,
        "manual_inputs": [],
        "manual_unresolved": [],
        "manual_ask": False,  # the card is a running browser step asking for a value
        "current_step": 0,
        "results": [],
        "error": None,
        "retryable": False,
        "failed_step_index": None,
        "live": None,
        "browser_progress": None,  # {"seq", "step_name", "items"} for the latest browser step
        "delay": None,  # {"step_index", "seconds", "remaining"} while a step waits out its delay
    }


def _register_run(run_id: str, status: str = "running") -> None:
    """Create the status record (and manual-step event) for a run before its thread starts."""
    state = _new_run_state()
    state["status"] = status
    with _run_lock:
        _active_runs[run_id] = state
        _manual_events[run_id] = threading.Event()


def _wait_for_value(run_id: str, runner, step_name: str, spec: dict) -> str:
    """Show an input card for a running browser step and block until it is filled in or the run is stopped."""
    evt = _manual_events[run_id]
    evt.clear()
    _manual_values.pop(run_id, None)
    if runner.pause_controller.stop_requested:
        raise RunStopped()
    with _run_lock:
        run = _active_runs[run_id]
        run.update(
            manual_seq=run.get("manual_seq", 0) + 1, waiting_manual=True, manual_ask=True,
            manual_step_name=step_name, manual_print_ref={}, manual_unresolved=[],
            manual_instruction="The browser is waiting. What you enter here is typed into the page.",
            manual_inputs=[{"key": "value", "label": spec["label"], "secret": spec["secret"],
                            "required": True, "default": ""}],
        )
    evt.wait()
    with _run_lock:
        _active_runs[run_id].update(waiting_manual=False, manual_ask=False, manual_instruction="",
                                    manual_step_name="", manual_print_ref=[], manual_inputs=[])
    value = _manual_values.pop(run_id, {}).get("value", "")
    if runner.pause_controller.stop_requested:
        raise RunStopped()
    return value


def _run_chain_thread_inner(
    run_id: str,
    filepath: str,
    start_idx: int = 0,
    runner: ChainRunner | None = None,
    selected: set[int] | None = None,
    overrides: dict | None = None,
):
    """Execute a chain in a background thread, tracking results.

    When *runner* and *start_idx* are given, the run resumes from that step
    using the runner's existing response store (used by retry). When
    *selected* is given, only those step indexes run; *overrides* patches
    their payload/query values for this run only.
    """
    if runner is None:
        _register_run(run_id)

    try:
        if runner is None:
            runner = ChainRunner(filepath)
            # Don't start the keyboard listener — we control pause from the UI
            runner.pause_controller.stop()
            if selected is not None:
                if not selected or any(i < 0 or i >= len(runner.steps) for i in selected):
                    raise ValueError("selected steps are out of range")
                runner._selected_indexes = set(selected)
            if overrides:
                _apply_overrides(runner, overrides)

        with _run_lock:
            _active_runners[run_id] = runner

        for idx, step in enumerate(runner.steps):
            if idx < start_idx:
                continue
            chosen = getattr(runner, "_selected_indexes", None)
            if chosen is not None and idx not in chosen:
                with _run_lock:
                    _active_runs[run_id]["results"].append({
                        "step_name": step.name,
                        "status_code": 0,
                        "success": True,
                        "duration_ms": 0,
                        "executed_at": "",
                        "error": "Not selected",
                        "skipped": True,
                        "not_selected": True,
                    })
                continue
            with _run_lock:
                _active_runs[run_id]["current_step"] = idx
                _active_runs[run_id]["live"] = None
                _active_runs[run_id]["paused"] = runner.pause_controller._paused.is_set()

            # Block if paused from UI
            runner.pause_controller.wait_if_paused()
            if runner.pause_controller.stop_requested:
                _finish_stopped(run_id, runner, filepath, idx, None)
                return

            try:
                execution_time = None
                if step.condition:
                    execution_time = _local_timestamp()
                    skip = False
                    for cond in step.condition:
                        if runner.store.has(cond.step):
                            from api_chain_runner.executor import StepExecutor
                            stored = runner.store.get_raw(cond.step)
                            actual = StepExecutor._get_nested(stored, cond.key_path)
                            if not runner.condition_matches(actual, cond):
                                skip = True
                                break
                        elif chosen is None:
                            skip = True
                            break
                    if skip:
                        step_result = {
                            "step_name": step.name,
                            "status_code": 0,
                            "success": True,
                            "duration_ms": 0,
                            "executed_at": execution_time or _local_timestamp(),
                            "error": None,
                            "skipped": True,
                        }
                        with _run_lock:
                            _active_runs[run_id]["results"].append(step_result)
                        continue

                if step.manual:
                    execution_time = _local_timestamp()
                    # Resolve print_ref values from previous steps
                    resolved_refs = {}
                    if step.print_ref:
                        from api_chain_runner.executor import StepExecutor
                        for ref in step.print_ref:
                            parts = ref.split(".", 1)
                            if len(parts) == 2 and runner.store.has(parts[0]):
                                try:
                                    stored = runner.store.get_raw(parts[0])
                                    val = StepExecutor._get_nested(stored, parts[1])
                                    resolved_refs[ref] = str(val) if val is not None else "null"
                                except Exception:
                                    resolved_refs[ref] = "—"
                            else:
                                resolved_refs[ref] = "—"

                    # Signal the UI that we're waiting for manual completion
                    manual_evt = _manual_events.get(run_id)
                    if manual_evt:
                        manual_evt.clear()

                    _manual_values.pop(run_id, None)
                    # ${step.key} in the instruction is filled from earlier responses.
                    instruction_text, instruction_unresolved = runner.resolve_text(step.instruction or "")
                    with _run_lock:
                        # A new sequence number per manual step lets the UI tell back-to-back
                        # manual steps apart even if it never sees the gap between them.
                        _active_runs[run_id]["manual_seq"] = _active_runs[run_id].get("manual_seq", 0) + 1
                        _active_runs[run_id]["waiting_manual"] = True
                        _active_runs[run_id]["manual_instruction"] = instruction_text
                        _active_runs[run_id]["manual_unresolved"] = instruction_unresolved
                        _active_runs[run_id]["manual_step_name"] = step.name
                        _active_runs[run_id]["manual_print_ref"] = resolved_refs
                        _active_runs[run_id]["manual_inputs"] = list(step.inputs or [])

                    # Block until the user clicks "Mark as Done" in the UI
                    if manual_evt:
                        manual_evt.wait()

                    with _run_lock:
                        _active_runs[run_id]["waiting_manual"] = False
                        _active_runs[run_id]["manual_instruction"] = ""
                        _active_runs[run_id]["manual_unresolved"] = []
                        _active_runs[run_id]["manual_step_name"] = ""
                        _active_runs[run_id]["manual_print_ref"] = []
                        _active_runs[run_id]["manual_inputs"] = []
                    if runner.pause_controller.stop_requested:
                        _manual_values.pop(run_id, None)
                        raise RunStopped()
                    if step.inputs:
                        # Saved like a response, so later steps use ${this-step.key}.
                        runner.store.save(step.name, _manual_values.pop(run_id, {}))

                    step_result = {
                        "step_name": step.name,
                        "status_code": 0,
                        "success": True,
                        "duration_ms": 0,
                        "executed_at": execution_time,
                        "error": None,
                        "manual": True,
                    }
                elif step.browser:
                    from api_chain_runner.browser import execute_browser_step, summarize_error
                    if step.delay > 0:
                        _wait_step_delay(run_id, runner, idx, step.delay)
                        if runner.pause_controller.stop_requested:
                            raise RunStopped()

                    execution_time = _local_timestamp()
                    def show_progress(items, seq=idx, name=step.name):
                        with _run_lock:
                            _active_runs[run_id]["browser_progress"] = {"seq": seq, "step_name": name, "items": items}

                    def ask_user(spec, name=step.name):
                        return _wait_for_value(run_id, runner, name, spec)

                    result = execute_browser_step(step, runner.executor.resolver, runner.store,
                                                  on_progress=show_progress, on_ask=ask_user)
                    if not result.success and step.fallback_to_manual:
                        manual_evt = _manual_events.get(run_id)
                        if manual_evt:
                            manual_evt.clear()
                        _manual_values.pop(run_id, None)
                        base_instr = step.instruction or f"Complete browser step '{step.name}' manually and continue."
                        print(f"Browser step '{step.name}' fell back to manual: {result.error}")  # full call log
                        instruction_text, instruction_unresolved = runner.resolve_text(base_instr)
                        instruction_text += f"\nBrowser automation failed: {summarize_error(result.error)}"
                        with _run_lock:
                            _active_runs[run_id]["manual_seq"] = _active_runs[run_id].get("manual_seq", 0) + 1
                            _active_runs[run_id]["waiting_manual"] = True
                            _active_runs[run_id]["manual_instruction"] = instruction_text
                            _active_runs[run_id]["manual_unresolved"] = instruction_unresolved
                            _active_runs[run_id]["manual_step_name"] = step.name
                            _active_runs[run_id]["manual_print_ref"] = {}
                            _active_runs[run_id]["manual_inputs"] = list(step.inputs or [])
                        if manual_evt:
                            manual_evt.wait()
                        with _run_lock:
                            _active_runs[run_id]["waiting_manual"] = False
                            _active_runs[run_id]["manual_instruction"] = ""
                            _active_runs[run_id]["manual_unresolved"] = []
                            _active_runs[run_id]["manual_step_name"] = ""
                            _active_runs[run_id]["manual_print_ref"] = []
                            _active_runs[run_id]["manual_inputs"] = []
                        if runner.pause_controller.stop_requested:
                            _manual_values.pop(run_id, None)
                            raise RunStopped()
                        if step.inputs:
                            runner.store.save(step.name, _manual_values.pop(run_id, {}))
                        step_result = {
                            "step_name": step.name, "status_code": 0, "success": True,
                            "duration_ms": round(result.duration_ms, 1), "executed_at": execution_time,
                            "error": None, "manual": True,
                        }
                    else:
                        resp_preview = json.dumps(result.response_body, indent=2, default=str) if isinstance(result.response_body, (dict, list)) else str(result.response_body)
                        step_result = {
                            "step_name": result.step_name, "status_code": result.status_code,
                            "success": result.success, "duration_ms": round(result.duration_ms, 1),
                            "executed_at": execution_time, "error": result.error,
                            "response_body": resp_preview, "browser": True,
                        }
                        if not result.success and not step.continue_on_error:
                            _abort_run(run_id, runner, filepath, idx, step_result)
                            return

                else:
                    if step.delay > 0:
                        _wait_step_delay(run_id, runner, idx, step.delay)
                        if runner.pause_controller.stop_requested:
                            raise RunStopped()

                    execution_time = _local_timestamp()
                    # Publish each polling attempt so the UI can show live print_keys
                    runner.executor.on_poll_attempt = (
                        lambda st, res, n, _idx=idx: _record_live_attempt(run_id, _idx, st, res, n)
                    )
                    result = runner.executor.execute(step)
                    resp_preview = json.dumps(result.response_body, indent=2, default=str) if isinstance(result.response_body, (dict, list)) else str(result.response_body)

                    step_result = {
                        "step_name": result.step_name,
                        "status_code": result.status_code,
                        "success": result.success,
                        "duration_ms": round(result.duration_ms, 1),
                        "executed_at": execution_time,
                        "error": result.error,
                        "response_body": resp_preview,
                    }

                    # Extract print_keys values from response
                    if step.print_keys:
                        printed = _printed_keys_for(step, result.response_body)
                        step_result["printed_keys"] = printed
                    # Extract eval results
                    if result.eval_result:
                        step_result["eval_result"] = {
                            k: str(v) for k, v in result.eval_result.items()
                            if not k.startswith("_")
                        }
                        eval_status = result.eval_result.get("_eval_result")
                        eval_msg = result.eval_result.get("_eval_message")
                        if eval_status and eval_msg:
                            step_result["eval_message"] = {
                                "type": "success" if eval_status == "SUCCESS" else "failure",
                                "text": eval_msg,
                            }

                    if not result.success and not step.continue_on_error:
                        _abort_run(run_id, runner, filepath, idx, step_result)
                        return

            except RunStopped as stop:
                _finish_stopped(run_id, runner, filepath, idx,
                                _stopped_step_result(step, stop.result, execution_time or ""))
                return
            except Exception as exc:
                step_result = {
                    "step_name": step.name,
                    "status_code": -1,
                    "success": False,
                    "duration_ms": 0,
                    "executed_at": execution_time or "",
                    "error": str(exc),
                    "response_body": "",
                }
                # Still include print_keys info so UI knows this step has them
                if step.print_keys:
                    step_result["printed_keys"] = {kp: "—" for kp in step.print_keys}
                if not step.continue_on_error:
                    _abort_run(run_id, runner, filepath, idx, step_result)
                    return

            with _run_lock:
                _active_runs[run_id]["results"].append(step_result)

        with _run_lock:
            _flow_stores[filepath] = dict(runner.store._data)
            _active_runs[run_id]["status"] = "completed"
            _active_runners.pop(run_id, None)
            _manual_events.pop(run_id, None)

    except Exception as exc:
        with _run_lock:
            _active_runs[run_id]["status"] = "error"
            _active_runs[run_id]["error"] = str(exc)
            _active_runners.pop(run_id, None)
            _manual_events.pop(run_id, None)


def _run_chain_thread(
    run_id: str,
    filepath: str,
    start_idx: int = 0,
    runner: ChainRunner | None = None,
    selected: set[int] | None = None,
    overrides: dict | None = None,
    temp_dir: str | None = None,
):
    """Run a chain thread and clean up uploaded files once the run can no longer be retried."""
    if temp_dir:
        _run_temp_dirs[run_id] = temp_dir
    try:
        _run_chain_thread_inner(run_id, filepath, start_idx, runner, selected, overrides)
    finally:
        with _run_lock:
            status = (_active_runs.get(run_id) or {}).get("status")
        _manual_values.pop(run_id, None)
        if status != "aborted":  # an aborted run may still be retried, so keep its files
            _cleanup_run_files(run_id)


# ── Test cases (batches of runs) ──────────────────────────────────────
_batches: dict[str, dict] = {}
_MAX_BATCHES = 20
_RUN_FINAL = ("completed", "aborted", "stopped", "error")


def _mark_not_started(run_id: str, reason: str) -> None:
    with _run_lock:
        st = _active_runs.get(run_id)
        if st is not None and st["status"] in ("queued", "running"):
            st["status"] = "stopped"
            st["error"] = reason
            st["not_started"] = True


def _batch_worker(batch: dict, run: dict, gate: threading.Semaphore, setup_store: dict, setup_results: list) -> None:
    run_id, plan, filepath = run["run_id"], run["plan"], batch["filepath"]
    gate.acquire()
    try:
        if batch["stop_requested"]:
            _mark_not_started(run_id, "Not started: the test run was stopped")
            return
        runner = ChainRunner(filepath)
        runner.pause_controller.stop()  # pause comes from the UI, not the keyboard
        steps, notes = list(runner.steps), []
        if plan.case and plan.case.changes:
            steps, notes = case_tools.apply_changes(steps, plan.case.changes)
        runner.steps = steps
        runner.store._data.update(copy.deepcopy(setup_store))
        chosen = case_tools.plan_step_indexes(steps, plan)
        if chosen is not None:
            runner._selected_indexes = chosen
        run["changes"] = "; ".join(notes)
        if batch["paused"]:
            runner.pause_controller._paused.set()
        with _run_lock:
            st = _active_runs[run_id]
            st["status"] = "running"
            st["results"] = copy.deepcopy(setup_results)  # the shared setup's results head every run
        _run_chain_thread(run_id, filepath, batch["setup_count"], runner)
        _keep_case_run_retryable(run_id, runner, filepath, batch["setup_count"])
    except Exception as exc:
        with _run_lock:
            st = _active_runs.get(run_id)
            if st is not None:
                st["status"] = "error"
                st["error"] = str(exc)
    finally:
        gate.release()
def _step_failed(result: dict) -> bool:
    """True for a step that ran and did not succeed (timeout, connection error, unexpected status)."""
    return not (result.get("success") or result.get("skipped") or result.get("manual") or result.get("stopped")
                or result.get("not_selected"))
def _keep_case_run_retryable(run_id: str, runner: ChainRunner, filepath: str, setup_count: int) -> None:
    """Remember the runner of a finished case run that has a failed step, so Retry can continue from it."""
    with _run_lock:
        st = _active_runs.get(run_id)
        if not st or st["status"] not in ("completed", "aborted"):
            return
        if not any(_step_failed(r) for r in st["results"][setup_count:]):
            return
        _remember_retry_context(run_id, runner, filepath, batch=True)
def _resume_case_run(run_id: str, filepath: str, idx: int, runner: ChainRunner, setup_count: int) -> None:
    _run_chain_thread(run_id, filepath, idx, runner)
    _keep_case_run_retryable(run_id, runner, filepath, setup_count)


def _run_batch(batch: dict) -> None:
    """Run the shared setup once, then every planned run (up to ``parallel`` at a time)."""
    filepath, n = batch["filepath"], batch["setup_count"]
    setup_store: dict = {}
    setup_results: list = []
    try:
        if n:
            run_id = batch["setup"]["run_id"]
            runner = ChainRunner(filepath)
            runner.pause_controller.stop()
            runner.steps = runner.steps[:n]
            if batch["paused"]:
                runner.pause_controller._paused.set()
            _run_chain_thread(run_id, filepath, 0, runner)
            with _run_lock:
                final = _active_runs[run_id]["status"]
                setup_results = copy.deepcopy(_active_runs[run_id]["results"])
            if final != "completed":
                batch["setup_failed"] = True
                for run in batch["runs"]:
                    _mark_not_started(run["run_id"], "Not started: the shared setup did not finish")
                return
            setup_store = copy.deepcopy(runner.store._data)
        gate = threading.Semaphore(batch["parallel"])
        workers = [
            threading.Thread(target=_batch_worker, args=(batch, run, gate, setup_store, setup_results), daemon=True)
            for run in batch["runs"]
        ]
        for w in workers:
            w.start()
        for w in workers:
            w.join()
    except Exception as exc:
        batch["error"] = str(exc)
        for run in batch["runs"]:
            _mark_not_started(run["run_id"], f"Not started: {exc}")
    finally:
        batch["done"] = True


def _flow_and_suite(flow_path: str):
    """Load a flow's steps and its validated cases file. Raises ConfigurationError with a readable message."""
    abs_path = os.path.join(_flow_dir, flow_path)
    cases_path = case_tools.find_cases_file(abs_path)
    if not cases_path:
        raise ConfigurationError("This flow has no cases file.")
    steps = ChainRunner(abs_path).steps
    suite = case_tools.load_cases(cases_path)
    case_tools.validate_against_steps(suite, steps)
    return abs_path, suite, steps


def _cases_info(flow_path: str) -> dict:
    """Everything the cases panel and editor need about a flow's cases file."""
    abs_path = os.path.join(_flow_dir, flow_path)
    cases_path = case_tools.find_cases_file(abs_path)
    if not cases_path:
        return {"exists": False, "file": os.path.basename(case_tools.default_cases_path(abs_path)),
                "setup": [], "cases": [], "raw": []}
    with open(cases_path, "r", encoding="utf-8") as fh:
        raw = case_tools.raw_cases(fh.read())
    try:
        _, suite, steps = _flow_and_suite(flow_path)
    except ConfigurationError as exc:
        return {"exists": True, "file": os.path.basename(cases_path), "error": str(exc), "setup": [], "cases": [], "raw": raw}
    return {
        "exists": True,
        "file": os.path.basename(cases_path),
        "setup": suite.setup,
        "raw": raw,
        "cases": [{
            "id": c.id, "title": c.title, "type": c.type, "step": c.step or "",
            "own_run": c.needs_own_run, "has_expect": c.has_expect,
            "expected": case_tools.expected_text(c),
            "changes": case_tools.describe_changes(steps, c),
            "steps": c.steps,
        } for c in suite.cases],
    }


@app.route("/api/flow/<path:flow_path>/cases")
def api_flow_cases(flow_path):
    if not os.path.isfile(os.path.join(_flow_dir, flow_path)):
        return jsonify({"error": "not found"}), 404
    return jsonify(_cases_info(flow_path))


@app.route("/api/flow/<path:flow_path>/cases/save", methods=["POST"])
def api_flow_cases_save(flow_path):
    """Create / change / delete test cases and write them to the flow's cases file.

    Body: ``{"upsert": [case, ...], "delete": [id, ...], "setup": [step, ...]}`` (all optional). A case without
    an ``id`` gets the next ``TC-nn``. Only the touched cases are rewritten; comments elsewhere survive.
    """
    abs_path = os.path.join(_flow_dir, flow_path)
    if not os.path.isfile(abs_path):
        return jsonify({"error": "not found"}), 404
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "JSON body required"}), 400
    upserts, deletes, setup = data.get("upsert") or [], data.get("delete") or [], data.get("setup")
    if (not isinstance(upserts, list) or not all(isinstance(u, dict) for u in upserts)
            or not isinstance(deletes, list) or not all(isinstance(d, str) for d in deletes)
            or (setup is not None and not isinstance(setup, list))):
        return jsonify({"error": "upsert must be a list of cases, delete a list of ids, setup a list of step names"}), 400
    if not upserts and not deletes and setup is None:
        return jsonify({"error": "nothing to save"}), 400

    cases_path = case_tools.find_cases_file(abs_path) or case_tools.default_cases_path(abs_path)
    text = ""
    if os.path.isfile(cases_path):
        with open(cases_path, "r", encoding="utf-8") as fh:
            text = fh.read()
    try:
        steps = ChainRunner(abs_path).steps
        new_text, ids = case_tools.edit_cases_text(text, upserts, deletes, setup)
        suite = case_tools.load_cases_text(new_text, cases_path)
        case_tools.validate_against_steps(suite, steps)
    except ConfigurationError as exc:
        return jsonify({"error": str(exc)}), 400
    try:
        fd, tmp_path = tempfile.mkstemp(prefix=".cases.", dir=os.path.dirname(cases_path) or ".")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(new_text)
        if os.path.isfile(cases_path):
            os.chmod(tmp_path, os.stat(cases_path).st_mode & 0o777)
        else:
            os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, cases_path)
    except OSError as exc:
        return jsonify({"error": f"could not write {cases_path}: {exc}"}), 500
    return jsonify({**_cases_info(flow_path), "saved_ids": ids})


@app.route("/api/cases/run", methods=["POST"])
def api_cases_run():
    """Start a batch: the shared setup once, then the source flow and/or the selected cases."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data.get("flow_path"):
        return jsonify({"error": "flow_path required"}), 400
    case_ids = data.get("case_ids") or []
    parallel = data.get("parallel")  # blank = no limit: every run starts at once
    if not isinstance(case_ids, list) or not all(isinstance(i, str) for i in case_ids):
        return jsonify({"error": "case_ids must be a list of case ids"}), 400
    if parallel is not None and (not isinstance(parallel, int) or isinstance(parallel, bool) or parallel < 1):
        return jsonify({"error": "parallel must be a whole number of 1 or more, or empty for no limit"}), 400
    flow_path = data["flow_path"]
    if not os.path.isfile(os.path.join(_flow_dir, flow_path)):
        return jsonify({"error": "flow not found"}), 404
    case_steps = data.get("case_steps")  # {case id: [step names]}: run only these steps of that case this time
    if case_steps is not None and (not isinstance(case_steps, dict) or not all(
            isinstance(k, str) and isinstance(v, list) and v and all(isinstance(n, str) for n in v) for k, v in case_steps.items())):
        return jsonify({"error": "case_steps must map a case id to a non-empty list of step names"}), 400
    try:
        abs_path, suite, steps = _flow_and_suite(flow_path)
        after_setup = [s.name for s in steps[len(suite.setup):]]
        for cid, names in (case_steps or {}).items():
            if cid not in case_ids:
                raise ConfigurationError(f"case_steps names '{cid}', which is not one of the cases being run.")
            bad = [n for n in names if n not in after_setup]
            if bad:
                raise ConfigurationError(
                    f"case_steps for '{cid}': {bad} are not steps of this flow after the shared setup "
                    "(setup steps run once for everyone and cannot be picked)."
                )
        plans = case_tools.plan_runs(suite, case_ids, bool(data.get("include_source")), case_steps)
        for p in plans:
            if p.only is not None and not case_tools.plan_step_indexes(steps, p):
                raise ConfigurationError(f"'{p.label}' only runs {p.case.steps}, so none of the picked steps would run.")
    except ConfigurationError as exc:
        return jsonify({"error": str(exc)}), 400

    import uuid
    batch_id = uuid.uuid4().hex[:8]
    n = len(suite.setup)
    batch = {
        "id": batch_id, "flow_path": flow_path, "filepath": abs_path, "suite": suite, "parallel": parallel or len(plans),
        "setup_count": n, "total_steps": len(steps), "paused": False, "stop_requested": False,
        "setup_failed": False, "done": False, "error": None,
        "case_to_run": {cid: p.label for p in plans for cid in p.case_ids},
        "case_order": [c.id for c in suite.cases if any(c.id in p.case_ids for p in plans)],
        "setup": {"run_id": f"{batch_id}-setup"} if n else None,
        "runs": [{"label": p.label, "run_id": f"{batch_id}-{i}", "plan": p, "changes": ""} for i, p in enumerate(plans)],
    }
    if n:
        _register_run(batch["setup"]["run_id"])
    for run in batch["runs"]:
        _register_run(run["run_id"], status="queued")
    with _run_lock:
        _batches[batch_id] = batch
        while len(_batches) > _MAX_BATCHES:
            old = _batches.pop(next(iter(_batches)))
            for rid in [r["run_id"] for r in old["runs"]] + ([old["setup"]["run_id"]] if old["setup"] else []):
                _active_runs.pop(rid, None)
                _retry_contexts.pop(rid, None)
                _cleanup_run_files(rid)
    threading.Thread(target=_run_batch, args=(batch,), daemon=True).start()
    return jsonify({"batch_id": batch_id})


def _compact_step(result: dict) -> dict:
    return {
        "name": result.get("step_name", ""), "code": result.get("status_code"), "ok": bool(result.get("success")),
        "ms": result.get("duration_ms"), "skipped": bool(result.get("skipped")), "manual": bool(result.get("manual")),
        "stopped": bool(result.get("stopped")), "not_selected": bool(result.get("not_selected")),
        "error": str(result.get("error") or "")[:300],
    }


def _batch_run_entry(batch: dict, label: str, run_id: str, case_ids: list, changes: str) -> dict:
    with _run_lock:
        st = copy.copy(_active_runs.get(run_id) or {})
        can_retry = run_id in _retry_contexts and st.get("status") in ("completed", "aborted")
    waiting = bool(st.get("waiting_manual"))
    return {
        "label": label, "run_id": run_id, "status": st.get("status", "queued"), "case_ids": case_ids, "changes": changes,
        "can_retry": can_retry,
        "steps_done": len(st.get("results", [])), "total_steps": batch["total_steps"],
        "error": st.get("error"), "retryable": bool(st.get("retryable")), "paused": bool(st.get("paused")),
        "waiting_manual": waiting,
        "current_step": st.get("current_step"),
        # One compact entry per step result (no bodies), so a page can draw every case's progress from one poll.
        "steps": [_compact_step(r) for r in st.get("results", [])],
        "manual": {
            "manual_seq": st.get("manual_seq", 0), "manual_step_name": st.get("manual_step_name", ""),
            "manual_instruction": st.get("manual_instruction", ""), "manual_unresolved": st.get("manual_unresolved", []),
            "manual_print_ref": st.get("manual_print_ref", {}), "manual_inputs": st.get("manual_inputs", []),
        } if waiting else None,
    }


def _batch_grades(batch: dict, runs: list[dict]) -> list[dict]:
    by_label = {r["label"]: r for r in runs}
    out = []
    for cid in batch["case_order"]:
        case = batch["suite"].case(cid)
        run = by_label[batch["case_to_run"][cid]]
        base = {"id": case.id, "title": case.title, "type": case.type, "step": case.step or "",
                "run": run["label"], "changes": run["changes"], "expected": case_tools.expected_text(case)}
        if run["status"] in ("queued", "running"):
            out.append({**base, "outcome": "PENDING", "reason": "", "actual": ""})
            continue
        with _run_lock:
            st = copy.copy(_active_runs.get(run["run_id"]) or {})
            results = list(st.get("results", []))
        if st.get("not_started"):
            grade = case_tools.grade_case(case, None, not_started=st.get("error") or "not started")
        elif run["status"] == "error":
            grade = case_tools.grade_case(case, None, run_error=st.get("error") or "the run failed")
        else:
            result = next((r for r in results if r.get("step_name") == case.step), None)
            if run["status"] == "stopped" and (result is None or result.get("stopped") or result.get("skipped")):
                grade = case_tools.grade_case(case, None, not_started=st.get("error") or "stopped by the user")
            else:
                grade = case_tools.grade_case(case, result)
        out.append({**base, "outcome": grade.outcome, "reason": grade.reason, "actual": grade.actual,
                    "expected": grade.expected or base["expected"]})
    return out


def _batch_view(batch: dict) -> dict:
    setup = None
    if batch["setup"]:
        setup = _batch_run_entry(batch, case_tools.SETUP, batch["setup"]["run_id"], [], "")
    runs = [_batch_run_entry(batch, r["label"], r["run_id"], r["plan"].case_ids, r["changes"]) for r in batch["runs"]]
    everything = ([setup] if setup else []) + runs
    if batch["setup_failed"]:
        status = "setup_failed"
    elif setup and setup["status"] == "running":
        status = "setup"
    elif any(r["status"] in ("queued", "running") for r in everything):
        status = "running"
    else:
        status = "finished" if batch["done"] else "running"
    grades = _batch_grades(batch, runs)
    counts: dict = {}
    for g in grades:
        counts[g["outcome"].lower()] = counts.get(g["outcome"].lower(), 0) + 1
    return {
        "batch_id": batch["id"], "flow_path": batch["flow_path"], "status": status,
        "active": status in ("setup", "running"), "parallel": batch["parallel"], "paused": batch["paused"],
        "stop_requested": batch["stop_requested"], "setup": setup, "runs": runs, "cases": grades, "summary": counts,
        "error": batch["error"],
    }


def _get_batch(batch_id: str):
    with _run_lock:
        return _batches.get(batch_id)
@app.route("/api/cases/<batch_id>/retry", methods=["POST"])
def api_cases_retry(batch_id):
    """Run one case's failed step again and carry on from there with the steps after it.

    Body: ``{"run_id": ..., "step_index": N}``. The steps before N keep their results and their stored responses;
    the failed step and every step after it run again, so the case is graded again when they finish.
    """
    if not _same_origin(request):
        return jsonify({"error": "cross-origin requests are not allowed"}), 403
    batch = _get_batch(batch_id)
    if not batch:
        return jsonify({"error": "That test run is no longer available"}), 404
    data = request.get_json(silent=True)
    run_id = data.get("run_id") if isinstance(data, dict) else None
    idx = data.get("step_index") if isinstance(data, dict) else None
    if not isinstance(run_id, str) or not isinstance(idx, int) or isinstance(idx, bool):
        return jsonify({"error": "run_id and step_index required"}), 400
    if run_id not in {r["run_id"] for r in batch["runs"]}:
        return jsonify({"error": "that run is not part of this test run"}), 404
    if batch["stop_requested"]:
        return jsonify({"error": "The test run was stopped"}), 409
    with _run_lock:
        run = _active_runs.get(run_id)
        ctx = _retry_contexts.get(run_id)
        if not run or not ctx:
            return jsonify({"error": "This case can no longer be retried. Run it again."}), 404
        if run["status"] not in ("completed", "aborted"):
            return jsonify({"error": "This case is still running"}), 409
        results = run["results"]
        if not batch["setup_count"] <= idx < len(results):
            return jsonify({"error": "step_index is outside this case's steps"}), 400
        if not _step_failed(results[idx]):
            return jsonify({"error": "That step did not fail, so there is nothing to retry"}), 400
        # Results line up one-to-one with steps, so keeping the first idx drops the failed result and everything after.
        run["results"] = results[:idx]
        run.update(status="running", error=None, retryable=False, failed_step_index=None, paused=False, current_step=idx, live=None)
        _retry_contexts.pop(run_id, None)
        _manual_events[run_id] = threading.Event()
        runner = ctx["runner"]
        if batch["paused"]:
            runner.pause_controller._paused.set()
        else:
            runner.pause_controller._paused.clear()
    threading.Thread(target=_resume_case_run, args=(run_id, ctx["filepath"], idx, runner, batch["setup_count"]), daemon=True).start()
    return jsonify({"success": True, "run_id": run_id})


@app.route("/api/cases/<batch_id>")
def api_cases_status(batch_id):
    batch = _get_batch(batch_id)
    if not batch:
        return jsonify({"error": "batch not found"}), 404
    return jsonify(_batch_view(batch))


def _batch_run_ids(batch: dict) -> list[str]:
    return ([batch["setup"]["run_id"]] if batch["setup"] else []) + [r["run_id"] for r in batch["runs"]]


@app.route("/api/cases/<batch_id>/pause", methods=["POST"])
def api_cases_pause(batch_id):
    batch = _get_batch(batch_id)
    if not batch:
        return jsonify({"error": "batch not found"}), 404
    batch["paused"] = True
    with _run_lock:
        for rid in _batch_run_ids(batch):
            if rid in _active_runners:
                _active_runners[rid].pause_controller._paused.set()
    return jsonify({"success": True, "paused": True})


@app.route("/api/cases/<batch_id>/resume", methods=["POST"])
def api_cases_resume(batch_id):
    batch = _get_batch(batch_id)
    if not batch:
        return jsonify({"error": "batch not found"}), 404
    batch["paused"] = False
    with _run_lock:
        for rid in _batch_run_ids(batch):
            if rid in _active_runners:
                _active_runners[rid].pause_controller._paused.clear()
    return jsonify({"success": True, "paused": False})


@app.route("/api/cases/<batch_id>/stop", methods=["POST"])
def api_cases_stop(batch_id):
    """End every run in the batch. Runs that have not started yet are not started."""
    batch = _get_batch(batch_id)
    if not batch:
        return jsonify({"error": "batch not found"}), 404
    batch["stop_requested"] = True
    with _run_lock:
        targets = [(rid, _active_runners.get(rid), _manual_events.get(rid)) for rid in _batch_run_ids(batch)]
    for rid, runner, evt in targets:
        if runner is not None:
            runner.pause_controller.request_stop()
            if evt:
                evt.set()
        else:
            _mark_not_started(rid, "Not started: the test run was stopped")
    return jsonify({"success": True, "stopping": True})


def _response_text(result: dict) -> str:
    if result.get("response_body"):
        return result["response_body"]
    if result.get("error"):
        return result["error"]
    return "Manual step" if result.get("manual") else "Skipped" if result.get("skipped") else "—"


def _csv_response(rows: list[list], header: list[str], filename: str) -> Response:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows(rows)
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def _body_preview(result: dict, limit: int = 180) -> str:
    """One compact line of a step's response body, for the results grid (the full body is fetched on click)."""
    body = result.get("response_body")
    if not body:
        return ""
    text = body if isinstance(body, str) else json.dumps(body, default=str)
    try:
        text = json.dumps(json.loads(text), ensure_ascii=False, separators=(", ", ": "))
    except ValueError:
        text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


@app.route("/api/cases/<batch_id>/responses")
def api_cases_responses(batch_id):
    """A short preview of every step's response for every run of a batch: ``{run_id: [preview, ...]}``."""
    batch = _get_batch(batch_id)
    if not batch:
        return jsonify({"error": "batch not found"}), 404
    with _run_lock:
        previews = {rid: [_body_preview(r) for r in list(_active_runs.get(rid, {}).get("results", []))]
                    for rid in _batch_run_ids(batch)}
    return jsonify({"previews": previews})


@app.route("/api/cases/<batch_id>/results.csv")
def api_cases_results_csv(batch_id):
    """Every step result of every run, each row saying which case it belongs to and what that case changed."""
    batch = _get_batch(batch_id)
    if not batch:
        return jsonify({"error": "batch not found"}), 404
    n = batch["setup_count"]
    rows: list[list] = []

    def add(label: str, changes: str, results: list[dict]) -> None:
        for r in results:
            code = r.get("status_code") or 0
            status = code if code > 0 else ("MANUAL" if r.get("manual") else "SKIP" if r.get("skipped") else "ERR")
            rows.append([label, changes, r.get("step_name", ""), status, r.get("executed_at", ""),
                         r.get("duration_ms", ""), _response_text(r)])

    with _run_lock:
        if batch["setup"]:
            add(case_tools.SETUP, "", list(_active_runs.get(batch["setup"]["run_id"], {}).get("results", [])))
        for run in batch["runs"]:
            add(run["label"], run["changes"], list(_active_runs.get(run["run_id"], {}).get("results", []))[n:])
    return _csv_response(rows, case_tools.STEP_RESULT_COLUMNS, f"{Path(batch['flow_path']).stem}_cases_results.csv")


@app.route("/api/cases/<batch_id>/summary.csv")
def api_cases_summary_csv(batch_id):
    batch = _get_batch(batch_id)
    if not batch:
        return jsonify({"error": "batch not found"}), 404
    view = _batch_view(batch)
    rows = [[g["id"], g["title"], g["type"], g["step"], g["outcome"], g["reason"], g["expected"], g["actual"],
             g["changes"], g["run"]] for g in view["cases"]]
    return _csv_response(rows, case_tools.SUMMARY_COLUMNS, f"{Path(batch['flow_path']).stem}_cases_summary.csv")


# ── Routes ────────────────────────────────────────────────────────────

@app.route("/")
def index():
    flows = _discover_flows(_flow_dir)
    tree = _build_flow_tree(flows)
    # Drive-style navigation: ?folder=a/b shows the contents of that folder.
    wanted = [p for p in request.args.get("folder", "").split("/") if p]
    current, crumbs = tree, []
    for part in wanted:
        nxt = next((c for c in current["children"] if c["name"] == part), None)
        if nxt is None:
            return redirect("/")
        current = nxt
        crumbs.append(nxt)
    return render_template("index.html", flows=flows, tree=tree, current=current, crumbs=crumbs)


@app.route("/about")
def about_page():
    return render_template("about.html")
@app.route("/batch")
def batch_page():
    """Pick flows with check boxes and run them together, e.g. as a sanity check after a deploy."""
    return render_template("batch.html")


@app.route("/sanity")
def sanity_redirect():
    """The Batch page's earlier name; kept so old bookmarks still work."""
    return redirect("/batch")


@app.route("/flow/<path:flow_path>")
def flow_view(flow_path):
    abs_path = os.path.join(_flow_dir, flow_path)
    if not os.path.isfile(abs_path):
        return "Flow not found", 404
    chain_data = _parse_chain(abs_path)
    return render_template("flow.html", chain=chain_data, flow_path=flow_path)


@app.route("/flow/<path:flow_path>/cases")
def flow_cases_view(flow_path):
    """The test-cases page: one row per case, one column per step."""
    abs_path = os.path.join(_flow_dir, flow_path)
    if not os.path.isfile(abs_path):
        return "Flow not found", 404
    chain_data = _parse_chain(abs_path)
    return render_template("cases.html", chain=chain_data, flow_path=flow_path)


@app.route("/flow/<path:flow_path>/editor")
def flow_editor_view(flow_path):
    abs_path = os.path.join(_flow_dir, flow_path)
    if not os.path.isfile(abs_path):
        return "Flow not found", 404
    flow_name = Path(flow_path).stem
    return render_template("editor.html", flow_path=flow_path, flow_name=flow_name)


@app.route("/api/flows")
def api_flows():
    return jsonify(_discover_flows(_flow_dir))


@app.route("/api/flow/<path:flow_path>")
def api_flow_detail(flow_path):
    abs_path = os.path.join(_flow_dir, flow_path)
    if not os.path.isfile(abs_path):
        return jsonify({"error": "not found"}), 404
    return jsonify(_parse_chain(abs_path))


@app.route("/api/flow/<path:flow_path>/raw")
def api_flow_raw(flow_path):
    """Return raw YAML content for editing."""
    abs_path = os.path.join(_flow_dir, flow_path)
    if not os.path.isfile(abs_path):
        return jsonify({"error": "not found"}), 404
    return jsonify({"content": _read_raw_yaml(abs_path)})


@app.route("/api/flow/<path:flow_path>/save", methods=["POST"])
def api_flow_save(flow_path):
    """Save edited YAML content back to the file."""
    abs_path = os.path.join(_flow_dir, flow_path)
    if not os.path.isfile(abs_path):
        return jsonify({"error": "not found"}), 404

    data = request.get_json()
    content = data.get("content", "")

    # Validate YAML before saving
    try:
        parsed = yaml.safe_load(content)
        if not isinstance(parsed, dict) or "chain" not in parsed:
            return jsonify({"error": "YAML must contain a top-level 'chain' key"}), 400
    except yaml.YAMLError as exc:
        return jsonify({"error": f"Invalid YAML: {exc}"}), 400

    try:
        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(_format_yaml_for_readability(content))
        return jsonify({"success": True})
    except OSError as exc:
        return jsonify({"error": f"Failed to save: {exc}"}), 500


@app.route("/api/flow/<path:flow_path>/step/<int:step_index>", methods=["POST"])
def api_step_update(flow_path, step_index):
    """Update a specific step's editable fields (payload, headers, url, etc.) and save to file."""
    abs_path = os.path.join(_flow_dir, flow_path)
    if not os.path.isfile(abs_path):
        return jsonify({"error": "not found"}), 404

    data = request.get_json()
    updates = data.get("updates", {})

    try:
        with open(abs_path, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f)

        chain = raw.get("chain", [])
        if step_index < 0 or step_index >= len(chain):
            return jsonify({"error": "step index out of range"}), 400

        step = chain[step_index]
        # Validate conditions before mutating any other field so malformed
        # editor submissions cannot partially save a step.
        normalized_condition = None
        if "condition" in updates:
            submitted_condition = updates["condition"]
            if not isinstance(submitted_condition, list):
                return jsonify({"error": "'condition' must be a list of mappings"}), 400
            try:
                normalized_condition = _normalize_conditions(submitted_condition, store=True)
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400

        if "auth" in updates or "body_type" in updates:
            try:
                updates = _checked_request_options(step, updates)
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400
        if "inputs" in updates:
            try:
                probe = {**step, "manual": step.get("manual") or updates.get("manual")}
                probe["inputs"] = updates["inputs"]
                updates["inputs"] = _checked_manual_inputs(probe)
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400

        if str(step.get("type") or "").lower() == "browser" or step.get("browser") is True:
            probe = {**step, **updates}
            try:
                actions = normalize_browser_actions(probe.get("actions"), str(probe.get("name", "")))
                normalize_browser_extract(probe.get("extract"), str(probe.get("name", "")))
            except ConfigurationError as exc:
                return jsonify({"error": str(exc)}), 400
            if not str(probe.get("url") or "").strip() and not any("goto" in a for a in actions):
                return jsonify({"error": "A browser step needs a URL or an 'Open URL' action."}), 400
        # Apply updates to allowed fields
        allowed = {"actions", "extract", "headless", "storage_state", "fallback_to_manual", "timeout", "name", "payload", "headers", "url", "unique_fields", "delay", "continue_on_error", "method", "files", "print_keys", "polling", "eval_keys", "eval_condition", "success_message", "failure_message", "manual", "instruction", "print_ref", "retry", "condition", "inputs", "auth", "body_type"}
        for key, value in updates.items():
            if key not in allowed:
                continue
            if key == "condition":
                if normalized_condition:
                    step[key] = normalized_condition
                else:
                    # An explicit empty list is the clearing contract.
                    step.pop(key, None)
            elif value is None or value == "":
                step.pop(key, None)
            else:
                step[key] = value

        try:
            _validate_step_names(raw)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        # Write back preserving original formatting as much as possible
        dumped = yaml.dump(
            raw,
            default_flow_style=False,
            allow_unicode=True,
            sort_keys=False,
            default_style='"',
            Dumper=_FlowDumper,
        )
        formatted = _format_yaml_for_readability(dumped)
        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(formatted)

        return jsonify({"success": True})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/api/flow/<path:flow_path>/step/<int:step_index>", methods=["DELETE"])
def api_step_delete(flow_path, step_index):
    """Delete one step after checking the remaining step names."""
    abs_path = os.path.join(_flow_dir, flow_path)
    if not os.path.isfile(abs_path):
        return jsonify({"error": "not found"}), 404

    try:
        with open(abs_path, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f)
        chain = raw.get("chain", []) if isinstance(raw, dict) else []
        if step_index < 0 or step_index >= len(chain):
            return jsonify({"error": "step index out of range"}), 400

        candidate = dict(raw)
        candidate["chain"] = list(chain)
        candidate["chain"].pop(step_index)
        _validate_step_names(candidate)

        dumped = yaml.dump(
            candidate,
            default_flow_style=False,
            allow_unicode=True,
            sort_keys=False,
            default_style='"',
            Dumper=_FlowDumper,
        )
        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(_format_yaml_for_readability(dumped))
        return jsonify({"success": True})
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/api/flow/<path:flow_path>/step", methods=["POST"])
def api_step_add(flow_path):
    """Insert one validated step into an existing flow (appended unless ``position`` is given)."""
    abs_path = os.path.join(_flow_dir, flow_path)
    if not os.path.isfile(abs_path):
        return jsonify({"error": "not found"}), 404

    data = request.get_json(silent=True) or {}
    new_step = data.get("step", data.get("updates"))
    if not isinstance(new_step, dict):
        return jsonify({"error": "step must be a mapping"}), 400
    if new_step.get("manual") is True and not str(new_step.get("instruction") or "").strip():
        return jsonify({"error": "manual steps need an instruction"}), 400
    if "auth" in new_step or "body_type" in new_step:
        try:
            new_step = {k: v for k, v in _checked_request_options(new_step, new_step).items() if v is not None}
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
    if "inputs" in new_step:
        try:
            checked = _checked_manual_inputs(new_step)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        new_step = dict(new_step)
        if checked:
            new_step["inputs"] = checked
        else:
            new_step.pop("inputs", None)

    try:
        with open(abs_path, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f)
        if not isinstance(raw, dict) or not isinstance(raw.get("chain"), list):
            return jsonify({"error": "Configuration must contain a top-level 'chain' list."}), 400
        candidate = dict(raw)
        chain_steps = list(raw["chain"])
        position = data.get("position")
        if position is None:
            position = len(chain_steps)
        if isinstance(position, bool) or not isinstance(position, int) or not 0 <= position <= len(chain_steps):
            return jsonify({"error": "position must be an integer between 0 and the number of steps"}), 400
        chain_steps.insert(position, dict(new_step))
        candidate["chain"] = chain_steps
        _validate_step_names(candidate)

        dumped = yaml.dump(
            candidate,
            default_flow_style=False,
            allow_unicode=True,
            sort_keys=False,
            default_style='"',
            Dumper=_FlowDumper,
        )
        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(_format_yaml_for_readability(dumped))
        return jsonify({"success": True})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/flow/create", methods=["POST"])
def api_flow_create():
    """Create a new flow YAML file with initial steps."""
    data = request.get_json()
    name = data.get("name", "").strip()
    folder = data.get("folder", "").strip()
    steps_data = data.get("steps", [])

    if not name:
        return jsonify({"error": "Flow name is required"}), 400
    if not steps_data:
        return jsonify({"error": "At least one step is required"}), 400

    # Sanitize name
    safe_name = name.replace(" ", "_").replace("/", "_")
    if not safe_name.endswith((".yaml", ".yml")):
        safe_name += ".yaml"

    # Build path
    if folder:
        rel_path = os.path.join(folder, safe_name)
    else:
        rel_path = safe_name

    abs_path = os.path.join(_flow_dir, rel_path)

    if os.path.exists(abs_path):
        return jsonify({"error": f"Flow '{rel_path}' already exists"}), 400

    # Build YAML content
    chain = []
    for s in steps_data:
        step = {
            "name": s.get("name", "unnamed"),
            "url": "https://example.com/api",
            "method": s.get("method", "GET"),
            "continue_on_error": True,
            "headers": {"Content-Type": "application/json"},
        }
        if s.get("method", "GET") in ("POST", "PUT", "PATCH"):
            step["payload"] = {}
        chain.append(step)

    flow_data = {"chain": chain}

    try:
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        with open(abs_path, "w", encoding="utf-8") as f:
            yaml.dump(flow_data, f, default_flow_style=False, allow_unicode=True, sort_keys=False)
        return jsonify({"success": True, "path": rel_path})
    except OSError as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/api/run", methods=["POST"])
def api_run_chain():
    uploads = {}
    if request.mimetype == "multipart/form-data":
        # Needs no CORS preflight, so require same-origin and the custom header (see /send).
        if not _same_origin(request) or request.headers.get("X-ACR-Request") != "1":
            return jsonify({"error": "cross-origin requests are not allowed"}), 403
        try:
            data = json.loads(request.form.get("meta", ""))
        except ValueError:
            return jsonify({"error": "meta must be JSON"}), 400
        uploads = request.files
    else:
        data = request.get_json()
    if not isinstance(data, dict):
        return jsonify({"error": "JSON body required"}), 400
    flow_path = data.get("flow_path")
    if not flow_path:
        return jsonify({"error": "flow_path required"}), 400

    abs_path = os.path.join(_flow_dir, flow_path)
    if not os.path.isfile(abs_path):
        return jsonify({"error": "flow not found"}), 404

    selected = None
    overrides = None
    if data.get("steps") is not None:
        raw_steps = data["steps"]
        if (
            not isinstance(raw_steps, list)
            or not raw_steps
            or any(isinstance(i, bool) or not isinstance(i, int) or i < 0 for i in raw_steps)
        ):
            return jsonify({"error": "steps must be a non-empty list of step indexes"}), 400
        selected = set(raw_steps)
        overrides = data.get("overrides") or {}
        if not isinstance(overrides, dict):
            return jsonify({"error": "overrides must be a mapping"}), 400

    temp_dir = None
    if overrides:
        try:
            for step_key, spec in overrides.items():
                if not isinstance(spec, dict):
                    return jsonify({"error": "invalid override"}), 400
                for n, item in enumerate(spec.get("files") or []):
                    if not isinstance(item, dict):
                        return jsonify({"error": "invalid file override"}), 400
                    part = item.get("upload")
                    if not part:
                        continue
                    up = uploads.get(part) if hasattr(uploads, "get") else None
                    if up is None:
                        return jsonify({"error": f"uploaded file '{part}' is missing"}), 400
                    if temp_dir is None:
                        temp_dir = tempfile.mkdtemp(prefix="acr-run-")
                    folder = Path(temp_dir) / f"{step_key}-{n}"
                    folder.mkdir(parents=True, exist_ok=True)
                    dest = folder / _safe_upload_name(up.filename)
                    up.save(dest)
                    item["path"] = str(dest)
        except Exception as exc:
            if temp_dir:
                shutil.rmtree(temp_dir, ignore_errors=True)
            return jsonify({"error": f"could not store uploaded file: {exc}"}), 400

    import uuid
    run_id = uuid.uuid4().hex[:8]
    t = threading.Thread(
        target=_run_chain_thread,
        args=(run_id, abs_path, 0, None, selected, overrides, temp_dir),
        daemon=True,
    )
    t.start()

    return jsonify({"run_id": run_id})


def _run_view(run_id: str, brief: bool = False) -> dict | None:
    """The status record of a run. ``brief`` leaves out the response bodies, which can be large, for pages
    that only show progress (Batch)."""
    with _run_lock:
        run = _active_runs.get(run_id)
        if run and run_id in _active_runners:
            run["paused"] = _active_runners[run_id].pause_controller._paused.is_set()
        if run and brief:
            run = {**run, "live": None, "results": [{k: v for k, v in r.items() if k != "response_body"} for r in run["results"]]}
    return run


@app.route("/api/run/<run_id>")
def api_run_status(run_id):
    run = _run_view(run_id, bool(request.args.get("brief")))
    if not run:
        return jsonify({"error": "run not found"}), 404
    return jsonify(run)


@app.route("/api/runs")
def api_runs_status():
    """Several runs in one call: ``?ids=a,b,c`` gives ``{"runs": {id: brief status, or null if unknown}}``."""
    ids = [i for i in request.args.get("ids", "").split(",") if i][:200]
    return jsonify({"runs": {i: _run_view(i, True) for i in ids}})


@app.route("/api/run/<run_id>/pause", methods=["POST"])
def api_run_pause(run_id):
    with _run_lock:
        runner = _active_runners.get(run_id)
    if not runner:
        return jsonify({"error": "run not found or already finished"}), 404
    runner.pause_controller._paused.set()
    return jsonify({"success": True, "paused": True})


@app.route("/api/run/<run_id>/stop", methods=["POST"])
def api_run_stop(run_id):
    """End a running chain early. The results gathered so far become the report."""
    with _run_lock:
        runner = _active_runners.get(run_id)
        run = _active_runs.get(run_id)
        evt = _manual_events.get(run_id)
    if not runner or not run or run.get("status") != "running":
        return jsonify({"error": "run not found or already finished"}), 404
    runner.pause_controller.request_stop()
    if evt:
        evt.set()  # wake a manual step that is waiting for "Mark as Done"
    return jsonify({"success": True, "stopping": True})


@app.route("/api/run/<run_id>/resume", methods=["POST"])
def api_run_resume(run_id):
    with _run_lock:
        runner = _active_runners.get(run_id)
    if not runner:
        return jsonify({"error": "run not found or already finished"}), 404
    runner.pause_controller._paused.clear()
    return jsonify({"success": True, "paused": False})


@app.route("/api/run/<run_id>/retry", methods=["POST"])
def api_run_retry(run_id):
    """Re-run the failed stop-on-fail step and continue with the existing context."""
    with _run_lock:
        run = _active_runs.get(run_id)
        ctx = _retry_contexts.get(run_id)
        if not run or not ctx:
            return jsonify({"error": "run not found or not retryable"}), 404
        if run.get("status") != "aborted" or not run.get("retryable"):
            return jsonify({"error": "run is not in a retryable state"}), 400
        idx = run["failed_step_index"]
        # Results line up one-to-one with steps, so dropping from idx removes
        # the failed result and the "not executed" placeholders.
        run["results"] = run["results"][:idx]
        run["status"] = "running"
        run["error"] = None
        run["retryable"] = False
        run["failed_step_index"] = None
        run["paused"] = False
        run["current_step"] = idx
        _retry_contexts.pop(run_id, None)
        _manual_events[run_id] = threading.Event()
        runner = ctx["runner"]
        runner.pause_controller._paused.clear()

    t = threading.Thread(
        target=_run_chain_thread,
        args=(run_id, ctx["filepath"], idx, runner),
        daemon=True,
    )
    t.start()
    return jsonify({"success": True, "run_id": run_id})


_SEND_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
_BODY_MODES = {"none", "json", "form", "urlencoded"}


def _same_origin(req) -> bool:
    """True when the request carries no Origin header or it matches this server."""
    origin = req.headers.get("Origin")
    if not origin:
        return True
    return urlparse(origin).netloc == req.host


def _read_send_meta():
    """Return (meta dict, uploaded files mapping) from a JSON or multipart request."""
    if request.mimetype == "multipart/form-data":
        try:
            meta = json.loads(request.form.get("meta", ""))
        except ValueError:
            return None, {}
        return meta, request.files
    return request.get_json(silent=True), {}


def _safe_upload_name(name: str) -> str:
    base = Path((name or "").replace("\\", "/")).name
    return base or "upload"


@app.route("/api/flow/<path:flow_path>/step/<int:step_index>/send", methods=["POST"])
def api_step_send(flow_path, step_index):
    """Send one step on its own (request panel). Nothing is written to the YAML."""
    abs_path = os.path.join(_flow_dir, flow_path)
    if not os.path.isfile(abs_path):
        return jsonify({"error": "flow not found"}), 404
    # Multipart bodies need no CORS preflight, so a web page on another origin could
    # otherwise post here and make this server read local files. Require same-origin.
    if not _same_origin(request):
        return jsonify({"error": "cross-origin requests are not allowed"}), 403
    if request.mimetype == "multipart/form-data" and request.headers.get("X-ACR-Request") != "1":
        return jsonify({"error": "missing X-ACR-Request header"}), 403
    data, uploads = _read_send_meta()
    if not isinstance(data, dict):
        return jsonify({"error": "JSON body required"}), 400

    method = str(data.get("method", "")).upper()
    url = data.get("url")
    headers = data.get("headers") or {}
    body_mode = data.get("body_mode") or "json"
    body_text = data.get("body")
    fields = data.get("fields") or []
    if method not in _SEND_METHODS:
        return jsonify({"error": f"method must be one of {sorted(_SEND_METHODS)}"}), 400
    if not isinstance(url, str) or not url.strip():
        return jsonify({"error": "url is required"}), 400
    if not isinstance(headers, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in headers.items()):
        return jsonify({"error": "headers must be a mapping of strings"}), 400
    if body_mode not in _BODY_MODES:
        return jsonify({"error": f"body_mode must be one of {sorted(_BODY_MODES)}"}), 400
    if not isinstance(fields, list) or not all(isinstance(f, dict) for f in fields):
        return jsonify({"error": "fields must be a list of objects"}), 400

    payload = None
    if body_mode == "json":
        if isinstance(body_text, str) and body_text.strip():
            try:
                payload = json.loads(body_text)
            except ValueError as exc:
                return jsonify({"error": f"Body must be valid JSON: {exc}"}), 400
        elif body_text is not None and not isinstance(body_text, str):
            return jsonify({"error": "body must be a string"}), 400

    tmp = tempfile.TemporaryDirectory(prefix="acr-upload-")
    try:
        text_fields: dict = {}
        file_fields: dict = {}
        if body_mode in ("form", "urlencoded"):
            for n, field in enumerate(fields):
                key = field.get("key")
                if not isinstance(key, str) or not key.strip():
                    continue
                key = key.strip()
                if field.get("type") == "file":
                    if body_mode != "form":
                        return jsonify({"error": "file fields need Form-data"}), 400
                    part = field.get("upload")
                    if part:
                        up = uploads.get(part) if hasattr(uploads, "get") else None
                        if up is None:
                            return jsonify({"error": f"uploaded file '{part}' is missing"}), 400
                        folder = Path(tmp.name) / str(n)
                        folder.mkdir()
                        dest = folder / _safe_upload_name(up.filename)
                        up.save(dest)
                        file_fields.setdefault(key, []).append(str(dest))
                    elif isinstance(field.get("value"), str) and field["value"].strip():
                        file_fields.setdefault(key, []).append(field["value"].strip())
                else:
                    value = field.get("value", "")
                    if not isinstance(value, str):
                        return jsonify({"error": "field values must be strings"}), 400
                    text_fields[key] = value
            payload = text_fields or None
            # The HTTP client must set Content-Type itself (multipart boundary / urlencoded).
            headers = {k: v for k, v in headers.items() if k.strip().lower() != "content-type"}

        runner = ChainRunner(abs_path)
        if not 0 <= step_index < len(runner.steps) or runner.steps[step_index].manual:
            return jsonify({"error": "step not found or not an API step"}), 404
        context_used = False
        with _run_lock:
            previous = dict(_flow_stores.get(abs_path, {}))
        for name, response in previous.items():
            if name != "vars":
                runner.store.save(name, response)
                context_used = True
        # The panel shows raw YAML values, so ${ENV:...} placeholders still need substituting.
        step = dataclasses.replace(
            runner.steps[step_index],
            method=method,
            url=_substitute_env_vars(url.strip()),
            headers={k.strip(): v for k, v in _substitute_env_vars(headers).items() if k.strip()},
            payload=_substitute_env_vars(payload),
            files=_substitute_env_vars(file_fields) or None,
            body_type={"form": "form", "urlencoded": "urlencoded"}.get(body_mode),
            auth=_substitute_env_vars(runner.steps[step_index].auth),
            polling=None,
            retry=False,
            delay=0,
            condition=None,
        )
        resolved_url = runner.resolver.resolve(step.url)
        runner.resolver.resolve(step.headers)
        if step.payload:
            runner.resolver.resolve(step.payload)
        result = runner.executor.execute(step)
    except ReferenceError as exc:
        return jsonify({"error": str(exc), "unresolved_reference": True}), 400
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400
    finally:
        tmp.cleanup()

    body = result.response_body
    body_out = json.dumps(body, indent=2, default=str, ensure_ascii=False) if isinstance(body, (dict, list)) else str(body)
    if isinstance(body, dict):
        with _run_lock:
            merged = dict(_flow_stores.get(abs_path, {}))
            merged[step.name] = body
            _flow_stores[abs_path] = merged
    return jsonify({
        "status_code": result.status_code,
        "success": result.success,
        "duration_ms": round(result.duration_ms, 1),
        "error": result.error,
        "response_body": body_out,
        "response_headers": result.response_headers or {},
        "size_bytes": len(body_out.encode("utf-8")),
        "resolved_url": resolved_url,
        "context_used": context_used,
    })


@app.route("/api/run/<run_id>/manual-done", methods=["POST"])
def api_run_manual_done(run_id):
    """Signal that the user has completed the manual step."""
    with _run_lock:
        evt = _manual_events.get(run_id)
        run = _active_runs.get(run_id)
    if not evt or not run:
        return jsonify({"error": "run not found or already finished"}), 404
    if not run.get("waiting_manual"):
        return jsonify({"error": "not waiting for manual step"}), 400
    body = request.get_json(silent=True) or {}
    seq = body.get("seq")
    if seq is not None and seq != run.get("manual_seq"):
        # A late click for a manual step that has already finished must not complete the next one.
        return jsonify({"error": "that manual step is no longer waiting"}), 409
    spec = run.get("manual_inputs") or []
    if spec:
        values = body.get("values")
        if not isinstance(values, dict):
            return jsonify({"error": "values are required for this step"}), 400
        cleaned, missing = {}, []
        for field in spec:
            raw = values.get(field["key"])
            if raw is None or raw == "":
                raw = field.get("default", "")
            if not isinstance(raw, str) or len(raw) > 4000:
                return jsonify({"error": f"'{field['key']}' must be text of at most 4000 characters"}), 400
            value = raw if field.get("secret") else raw.strip()
            if value == "" and field.get("required", True):
                missing.append(field["key"])
            cleaned[field["key"]] = value
        if missing:
            labels = ", ".join(f["label"] for f in spec if f["key"] in missing)
            return jsonify({"error": f"Enter a value for: {labels}", "missing": missing}), 400
        _manual_values[run_id] = cleaned
    evt.set()
    return jsonify({"success": True})


# ── Environment variables (.env) ──────────────────────────────────────
_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_MAX_ENV_ENTRIES = 500


def _env_candidates() -> list[str]:
    """The .env files a flow can load, in the order ChainRunner reads them (first one wins)."""
    flow_dir = os.path.abspath(_flow_dir)
    ordered = [
        os.path.join(flow_dir, ".env"),
        os.path.join(os.path.dirname(flow_dir), ".env"),
        os.path.join(os.getcwd(), ".env"),
    ]
    seen, unique = set(), []
    for path in ordered:
        real = os.path.realpath(path)
        if real not in seen:
            seen.add(real)
            unique.append(path)
    return unique


def _parse_env_text(text: str) -> list[dict]:
    """Split .env text into lines, tagging KEY=VALUE lines the same way the loader reads them."""
    parsed = []
    for raw in text.splitlines():
        stripped = raw.strip()
        key = value = None
        if stripped and not stripped.startswith("#") and "=" in stripped:
            k, _, v = stripped.partition("=")
            k, v = k.strip(), v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
                v = v[1:-1]
            if k:
                key, value = k, v
        parsed.append({"raw": raw, "key": key, "value": value})
    return parsed


def _format_env_line(key: str, value: str) -> str:
    """Quote so the loader (which only strips one matching outer pair) reads the value back unchanged."""
    if value == "":
        return f"{key}="
    if '"' not in value:
        return f'{key}="{value}"'
    if "'" not in value:
        return f"{key}='{value}'"
    return f"{key}={value}"


def _resolve_env_path(requested: str | None):
    candidates = _env_candidates()
    if requested:
        for path in candidates:
            if os.path.realpath(path) == os.path.realpath(requested):
                return path, candidates
        return None, candidates
    for path in candidates:
        if os.path.isfile(path):
            return path, candidates
    return candidates[0], candidates


def _env_guard():
    if not _same_origin(request) or request.headers.get("X-ACR-Request") != "1":
        return jsonify({"error": "cross-origin requests are not allowed"}), 403
    return None


@app.route("/api/env")
def api_env_get():
    blocked = _env_guard()
    if blocked:
        return blocked
    path, candidates = _resolve_env_path(request.args.get("path"))
    if path is None:
        return jsonify({"error": "unknown .env file"}), 400
    entries = []
    exists = os.path.isfile(path)
    if exists:
        with open(path, "r", encoding="utf-8") as fh:
            for item in _parse_env_text(fh.read()):
                if item["key"] is not None:
                    entries.append({"key": item["key"], "value": item["value"]})
    if request.args.get("summary"):
        return jsonify({"count": len(entries), "path": path})  # no values: used for the sidebar badge
    return jsonify({
        "path": path,
        "exists": exists,
        "entries": entries,
        "files": [{"path": c, "exists": os.path.isfile(c)} for c in candidates],
    })


@app.route("/api/env", methods=["POST"])
def api_env_save():
    """Rewrite one .env file. Comments, blank lines and untouched values are kept as written."""
    blocked = _env_guard()
    if blocked:
        return blocked
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        return jsonify({"error": "entries must be a list"}), 400
    path, _ = _resolve_env_path(data.get("path"))
    if path is None:
        return jsonify({"error": "unknown .env file"}), 400
    if len(data["entries"]) > _MAX_ENV_ENTRIES:
        return jsonify({"error": f"at most {_MAX_ENV_ENTRIES} variables are supported"}), 400

    new: dict[str, str] = {}
    for item in data["entries"]:
        if not isinstance(item, dict) or not isinstance(item.get("key"), str) or not isinstance(item.get("value", ""), str):
            return jsonify({"error": "each entry needs a string key and value"}), 400
        key, value = item["key"].strip(), item.get("value", "")
        if not _ENV_KEY_RE.match(key):
            return jsonify({"error": f"'{key}' is not a valid name (letters, digits and _, not starting with a digit)"}), 400
        if key in new:
            return jsonify({"error": f"'{key}' appears more than once"}), 400
        if "\n" in value or "\r" in value:
            return jsonify({"error": f"'{key}': values cannot contain line breaks"}), 400
        new[key] = value

    existing_text = ""
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as fh:
            existing_text = fh.read()
    lines = _parse_env_text(existing_text)
    old_values = {}
    for ln in lines:
        if ln["key"] is not None and ln["key"] not in old_values:
            old_values[ln["key"]] = ln["value"]

    out, seen = [], set()
    for ln in lines:
        if ln["key"] is None:
            out.append(ln["raw"])
        elif ln["key"] in new and ln["key"] not in seen:
            seen.add(ln["key"])
            out.append(ln["raw"] if new[ln["key"]] == ln["value"] else _format_env_line(ln["key"], new[ln["key"]]))
    for key, value in new.items():
        if key not in seen:
            out.append(_format_env_line(key, value))

    try:
        directory = os.path.dirname(path) or "."
        os.makedirs(directory, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".env.", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write("\n".join(out) + ("\n" if out else ""))
            if os.path.isfile(path):
                os.chmod(tmp_path, os.stat(path).st_mode & 0o777)
            else:
                os.chmod(tmp_path, 0o600)  # secrets: owner-only for newly created files
            os.replace(tmp_path, path)
        except Exception:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise
    except OSError as exc:
        return jsonify({"error": f"could not write {path}: {exc}"}), 500

    # Apply to this server process so the next run sees the change without a restart.
    for key, old in old_values.items():
        if key not in new and os.environ.get(key) == old:
            os.environ.pop(key, None)
    for key, value in new.items():
        os.environ[key] = value
    return jsonify({"success": True, "path": path, "count": len(new)})


# ── Flow Documentation ────────────────────────────────────────────────

def _doc_path_for(flow_path: str) -> str:
    """Return the .doc.yaml path for a given flow path."""
    base = os.path.splitext(flow_path)[0]
    return base + ".doc.yaml"


def _get_doc(flow_path: str) -> dict | None:
    """Load the doc file for a flow, or return None."""
    dp = os.path.join(_flow_dir, _doc_path_for(flow_path))
    if not os.path.isfile(dp):
        return None
    try:
        with open(dp, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except Exception:
        return None


def _default_doc(flow_name: str) -> dict:
    """Return a default doc template."""
    return {
        "title": flow_name.replace("_", " ").replace("-", " ").title(),
        "description": "",
        "authors": [{"name": "", "email": "", "role": ""}],
        "group": "",
        "tags": [],
        "context": "",
        "images": [],
        "changelog": [],
    }


@app.route("/flow/<path:flow_path>/docs")
def flow_docs_view(flow_path):
    """Render the docs page for a flow."""
    abs_path = os.path.join(_flow_dir, flow_path)
    if not os.path.isfile(abs_path):
        return "Flow not found", 404
    flow_name = Path(flow_path).stem
    doc = _get_doc(flow_path) or _default_doc(flow_name)
    return render_template("docs.html", doc=doc, flow_path=flow_path, flow_name=flow_name)


@app.route("/api/flow/<path:flow_path>/docs")
def api_flow_docs(flow_path):
    """Get doc data for a flow."""
    doc = _get_doc(flow_path)
    if doc is None:
        return jsonify({"exists": False, "doc": _default_doc(Path(flow_path).stem)})
    return jsonify({"exists": True, "doc": doc})


@app.route("/api/flow/<path:flow_path>/docs/save", methods=["POST"])
def api_flow_docs_save(flow_path):
    """Save doc data for a flow."""
    data = request.get_json()
    doc = data.get("doc", {})
    dp = os.path.join(_flow_dir, _doc_path_for(flow_path))
    try:
        os.makedirs(os.path.dirname(dp), exist_ok=True)
        with open(dp, "w", encoding="utf-8") as f:
            yaml.dump(doc, f, default_flow_style=False, allow_unicode=True, sort_keys=False)
        return jsonify({"success": True})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/api/flow/<path:flow_path>/docs/upload", methods=["POST"])
def api_flow_docs_upload(flow_path):
    """Upload an image for a flow's documentation."""
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400
    f = request.files["file"]
    if not f.filename:
        return jsonify({"error": "Empty filename"}), 400

    flow_stem = Path(flow_path).stem
    docs_dir = os.path.join(_flow_dir, "docs", flow_stem)
    os.makedirs(docs_dir, exist_ok=True)

    # Sanitize filename
    safe_name = f.filename.replace(" ", "_").replace("/", "_")
    save_path = os.path.join(docs_dir, safe_name)
    f.save(save_path)

    rel_path = f"docs/{flow_stem}/{safe_name}"
    return jsonify({"success": True, "path": rel_path})


@app.route("/docs/<path:img_path>")
def serve_doc_image(img_path):
    """Serve uploaded doc images."""
    from flask import send_from_directory
    return send_from_directory(os.path.join(_flow_dir, "docs"), img_path)


@app.route("/api/browser/record", methods=["POST"])
def api_browser_record():
    """Launch Playwright codegen to record clicks/fills and save a browser step to a flow YAML."""
    if not _same_origin(request) or request.headers.get("X-ACR-Request") != "1":
        return jsonify({"error": "cross-origin requests are not allowed"}), 403
    data = request.get_json(silent=True) or {}
    url = str(data.get("url") or "").strip()
    if not (url.startswith("http://") or url.startswith("https://")):
        return jsonify({"error": "Enter a valid http:// or https:// URL"}), 400
    step_name = re.sub(r"[^A-Za-z0-9_-]+", "_", str(data.get("name") or "browser_step").strip()).strip("_") or "browser_step"
    storage_state = str(data.get("storage_state") or "").strip() or None

    root = os.path.realpath(_flow_dir)
    flow_path = str(data.get("flow_path") or "").strip()
    if flow_path:
        target = os.path.realpath(os.path.join(root, flow_path))
        if target != root and not target.startswith(root + os.sep):
            return jsonify({"error": "Invalid flow path"}), 400
        if not os.path.isfile(target):
            return jsonify({"error": "Flow not found"}), 404
    else:
        raw_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(data.get("new_flow_name") or "recorded_flow").strip()).strip("._")
        raw_name = re.sub(r"\.ya?ml$", "", raw_name, flags=re.IGNORECASE)[:80] or "recorded_flow"
        folder = str(data.get("folder") or "").strip().strip("/")
        target_dir = os.path.realpath(os.path.join(root, folder))
        if target_dir != root and not target_dir.startswith(root + os.sep):
            return jsonify({"error": "Invalid folder"}), 400
        if not os.path.isdir(target_dir):
            return jsonify({"error": "Folder does not exist"}), 404
        target = os.path.join(target_dir, f"{raw_name}.yaml")
        if os.path.exists(target):
            return jsonify({"error": f"A flow called '{raw_name}' already exists. Choose another name."}), 409

    position = data.get("position")
    if position is not None and (isinstance(position, bool) or not isinstance(position, int) or position < 0):
        return jsonify({"error": "position must be a whole number"}), 400

    from api_chain_runner.recorder import run_recorder
    notes: list[str] = []
    try:
        yaml_text = run_recorder(url, name=step_name, out_path=target, storage_state=storage_state, notes=notes,
                                 position=position)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400
    rel = os.path.relpath(target, root).replace(os.sep, "/")
    return jsonify({"success": True, "path": rel, "yaml": yaml_text, "notes": notes})


def start_server(flow_dir: str = ".", host: str = "127.0.0.1", port: int = 5656):
    """Start the Flask UI server."""
    global _flow_dir
    _flow_dir = os.path.abspath(flow_dir)

    # Load .env if present in the flow directory or current directory
    from api_chain_runner.__main__ import _load_env_file
    _load_env_file(os.path.join(_flow_dir, ".env"))
    _load_env_file(".env")

    print(f"\n🌐 API Chain Runner UI")
    print(f"   Scanning flows in: {_flow_dir}")
    print(f"   Open http://{host}:{port}\n")

    webbrowser.open(f"http://{host}:{port}")
    app.run(host=host, port=port, debug=False)
