"""Record browser interactions with Playwright codegen and emit YAML ``browser`` steps."""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any

import yaml

from api_chain_runner.browser import BrowserDependencyError, restrict_permissions


class RecordingError(ValueError):
    """A recording that cannot be saved faithfully, or a target file that is not safe to change."""


def _str_arg(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _locator_part(call: ast.Call) -> str | None:
    """One link of a locator chain as a Playwright selector, or ``None`` if it can't be expressed.

    The ``internal:`` engines are what ``get_by_*`` uses itself. They matter: by default they match
    part of the text and ignore case, while ``text="..."`` and ``[placeholder="..."]`` need the whole value.
    """
    method = call.func.attr
    kwargs = {kw.arg: kw.value for kw in call.keywords}
    exact = kwargs.pop("exact", None)
    flag = "s" if isinstance(exact, ast.Constant) and exact.value is True else "i"
    arg = _str_arg(call.args[0]) if call.args else None
    if method == "filter":  # how codegen picks one row of a list or table
        text = _str_arg(kwargs["has_text"]) if list(kwargs) == ["has_text"] and not call.args else None
        return None if text is None else f"internal:has-text={json.dumps(text, ensure_ascii=False)}i"
    if method == "nth" and len(call.args) == 1 and not kwargs:
        try:
            return f"nth={int(ast.literal_eval(call.args[0]))}"
        except (ValueError, TypeError):
            return None
    if arg is None:
        return None
    if method == "get_by_role":
        name = _str_arg(kwargs.pop("name")) if "name" in kwargs else ""
        if kwargs or name is None:
            return None
        return f"internal:role={arg}[name={json.dumps(name, ensure_ascii=False)}{flag}]" if name else f"role={arg}"
    if kwargs:
        return None
    quoted = json.dumps(arg, ensure_ascii=False)
    if method == "locator":
        return arg
    if method == "get_by_text":
        return f"internal:text={quoted}{flag}"
    if method == "get_by_label":
        return f"internal:label={quoted}{flag}"
    if method == "get_by_test_id":
        return f"internal:testid=[data-testid={quoted}s]"
    attribute = {"get_by_placeholder": "placeholder", "get_by_title": "title", "get_by_alt_text": "alt"}.get(method)
    return f"internal:attr=[{attribute}={quoted}{flag}]" if attribute else None


def _locator_to_selector(node: ast.AST) -> str | None:
    """Convert a chain such as ``page.locator('#row').get_by_role('button').nth(1)`` into one
    Playwright selector. Returns ``None`` if any link would be lost."""
    parts: list[str] = []
    while not (isinstance(node, ast.Name) and node.id == "page"):
        if isinstance(node, ast.Attribute) and node.attr in ("first", "last"):
            parts.append("nth=0" if node.attr == "first" else "nth=-1")
            node = node.value
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            part = _locator_part(node)
            if part is None:
                return None
            parts.append(part)
            node = node.func.value
        else:
            return None
    return " >> ".join(reversed(parts)) or None


def _chain_names(node: ast.AST) -> list[str]:
    """``page.keyboard.press(...)`` -> ``['page', 'keyboard', 'press']`` (no argument values)."""
    names: list[str] = []
    while isinstance(node, (ast.Call, ast.Attribute)):
        if isinstance(node, ast.Call):
            node = node.func
        else:
            names.append(node.attr)
            node = node.value
    if isinstance(node, ast.Name):
        names.append(node.id)
    return names[::-1]


def _to_action(call: ast.Call) -> dict[str, Any] | None:
    action = call.func.attr
    selector = _locator_to_selector(call.func.value)
    if not selector:
        return None
    if action in ("click", "dblclick") and not call.args and [kw.arg for kw in call.keywords] == ["position"]:
        try:  # codegen records the spot for canvas-like elements
            position = ast.literal_eval(call.keywords[0].value)
        except (ValueError, TypeError):
            return None
        return {action: {"selector": selector, "position": position}}
    if call.keywords:
        return None
    if action in ("click", "dblclick", "check", "uncheck") and not call.args:
        return {action: selector}
    value = _str_arg(call.args[0]) if len(call.args) == 1 else None
    if value is None:
        return None
    if action == "fill":
        return {"fill": {"selector": selector, "value": value}}
    if action == "select_option":
        return {"select": {"selector": selector, "value": value}}
    if action == "press":
        return {"press": {"selector": selector, "key": value}}
    return None


def _to_assertion(call: ast.Call) -> dict[str, Any] | None:
    """``expect(page.get_by_text("x")).to_be_visible()``, as recorded by the recorder's Assert buttons."""
    target = call.func.value
    if not (isinstance(target, ast.Call) and len(target.args) == 1) or call.keywords:
        return None
    selector = _locator_to_selector(target.args[0])
    if not selector:
        return None
    check = call.func.attr
    if check in ("to_be_visible", "to_be_checked") and not call.args:
        return {"expect_visible" if check == "to_be_visible" else "expect_checked": selector}
    if check == "to_be_empty" and not call.args:
        return {"expect_value": {"selector": selector, "value": ""}}
    value = _str_arg(call.args[0]) if len(call.args) == 1 else None
    if value is None:
        return None
    if check == "to_contain_text":
        return {"expect_text": {"selector": selector, "contains": value}}
    if check == "to_have_text":
        return {"expect_text": {"selector": selector, "equals": value}}
    if check == "to_have_value":
        return {"expect_value": {"selector": selector, "value": value}}
    return None


def codegen_to_actions(py_source: str, start_url: str = "") -> tuple[str, list[dict[str, Any]]]:
    """Parse a Playwright Python codegen script into ``(initial_url, actions)``.

    Raises :class:`RecordingError` if anything in the script can't be replayed: a step with a
    missing or retargeted click is worse than no step.
    """
    tree = ast.parse(py_source)
    # Only ``def run(playwright)`` holds the recording; the code around it just calls it.
    recorded = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "run"), tree)
    statements = sorted(
        (n for n in ast.walk(recorded) if isinstance(n, (ast.Expr, ast.With, ast.Assign))),
        key=lambda n: (n.lineno, n.col_offset),
    )
    initial_url = start_url
    actions: list[dict[str, Any]] = []
    problems: list[str] = []
    for node in statements:
        if isinstance(node, ast.With):
            for item in node.items:
                names = _chain_names(item.context_expr)
                if names and names[-1].startswith("expect_"):
                    problems.append("a popup, new tab, download or file chooser")
            continue
        if isinstance(node, ast.Assign):
            names = _chain_names(node.value)
            if names[-1:] == ["new_page"] and any(getattr(t, "id", "") != "page" for t in node.targets):
                problems.append("a second tab")
            continue
        call = node.value
        if not isinstance(call, ast.Call):
            continue
        names = _chain_names(call)
        if not names or names[0] in ("context", "browser", "playwright") or names[-1] == "close":
            continue
        if names == ["page", "goto"] and call.args and _str_arg(call.args[0]):
            url = _str_arg(call.args[0])
            if not initial_url:
                initial_url = url
            elif url != initial_url:
                actions.append({"goto": url})
            continue
        if names[0] == "expect":
            action = _to_assertion(call) if isinstance(call.func, ast.Attribute) else None
        else:
            action = _to_action(call) if names[0] == "page" and isinstance(call.func, ast.Attribute) else None
        if action is None:
            problems.append(f"{'.'.join(names)} (line {node.lineno})")
            continue
        actions.append(action)
    if problems:
        raise RecordingError(
            "Nothing was saved. The recording used things a browser step can't replay yet: "
            + "; ".join(dict.fromkeys(problems)) + "."
        )
    return initial_url, actions


_SECRET = re.compile(r"passw(or)?d|passcode|\bpwd\b|secret|otp|one.?time|\bm?pin\b|\bcvv\b|token|api.?key", re.I)


def redact_secrets(actions: list[dict[str, Any]], step_name: str) -> list[str]:
    """Swap values typed into password-like fields for ``${ENV:...}``, in place.
    Returns the variable names the user has to define."""
    prefix = re.sub(r"[^A-Za-z0-9]+", "_", step_name).strip("_").upper() or "BROWSER"
    names: list[str] = []
    for action in actions:
        fill = action.get("fill") or action.get("expect_value")
        if not fill or not fill["value"] or not _SECRET.search(fill["selector"]):
            continue
        name = f"{prefix}_SECRET" if not names else f"{prefix}_SECRET_{len(names) + 1}"
        fill["value"] = "${ENV:%s}" % name
        names.append(name)
    return names


def build_recorded_step(
    name: str,
    url: str,
    actions: list[dict[str, Any]],
    *,
    storage_state: str | None = None,
    headless: bool = False,
) -> dict[str, Any]:
    step: dict[str, Any] = {
        "name": name,
        "type": "browser",
        "url": url,
        "headless": headless,
    }
    if storage_state:
        step["storage_state"] = storage_state
    step["actions"] = actions
    step["fallback_to_manual"] = True
    return step


def _read_flow(path: str) -> tuple[str, dict | None]:
    """The text and parsed document of a flow we may append to (``None`` for a new or empty file)."""
    if not os.path.exists(path):
        return "", None
    with open(path, "r", encoding="utf-8") as fh:
        text = fh.read()
    if not text.strip():
        return "", None
    try:
        doc = yaml.safe_load(text)
        root = yaml.compose(text)
    except yaml.YAMLError as exc:
        raise RecordingError(f"{path} is not valid YAML, so it was left unchanged.") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("chain"), list):
        raise RecordingError(f"{path} has no 'chain' list, so it was left unchanged. Choose another file.")
    node = next(value for key, value in root.value if key.value == "chain")
    if node.flow_style and doc["chain"]:
        raise RecordingError(f"{path} writes 'chain' on one line ([...]), so it was left unchanged.")
    return text, doc


def _append_step(text: str, doc: dict, step: dict, position: int | None = None) -> str:
    """Insert *step* into the ``chain`` list (at the end unless *position* is given)
    without rewriting the rest of the file."""
    key, node = next((k, v) for k, v in yaml.compose(text).value if k.value == "chain")
    item = yaml.safe_dump([step], sort_keys=False, allow_unicode=True)

    def indented(width: int) -> str:
        return "".join(" " * width + line for line in item.splitlines(True))

    at_index = len(doc["chain"]) if position is None else max(0, min(position, len(doc["chain"])))

    def is_filler(line: str) -> bool:  # blank, or a comment belonging to what follows
        return not line.strip() or (line.lstrip().startswith("#")
                                    and len(line) - len(line.lstrip()) <= node.start_mark.column)

    if node.flow_style:  # an empty ``chain: []``
        new_text = (text[:node.start_mark.index].rstrip(" ") + "\n"
                    + indented(key.start_mark.column + 2).rstrip("\n") + text[node.end_mark.index:])
    elif at_index < len(doc["chain"]):
        lines = text.splitlines(True)
        at = node.value[at_index].start_mark.line
        while at and is_filler(lines[at - 1]):
            at -= 1
        before = "".join(lines[:at])
        new_text = before + indented(node.start_mark.column) + text[len(before):]
    else:
        end = node.end_mark.index
        lines = text[:end - node.end_mark.column if end < len(text) else end].splitlines(True)
        at = len(lines)
        # Blank lines and comments that belong to what follows stay below the new step.
        while at and is_filler(lines[at - 1]):
            at -= 1
        before = "".join(lines[:at])
        if not before.endswith("\n"):
            before += "\n"
        new_text = before + indented(node.start_mark.column) + text[len("".join(lines[:at])):]
    try:
        chain = doc["chain"][:at_index] + [step] + doc["chain"][at_index:]
        ok = yaml.safe_load(new_text) == {**doc, "chain": chain}
    except yaml.YAMLError:
        ok = False
    if not ok:
        raise RecordingError("Could not add the step without changing other content; the file was left unchanged.")
    return new_text


def _write_atomic(path: str, text: str) -> None:
    path = os.path.realpath(path)
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        if os.path.exists(path):
            shutil.copymode(path, tmp)
        else:
            os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _ensure_chromium() -> None:
    """``playwright codegen`` doesn't download a missing browser itself."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        path = p.chromium.executable_path
    if not os.path.exists(path):
        subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=True)


def run_recorder(
    url: str,
    *,
    name: str = "browser-step",
    out_path: str | None = None,
    storage_state: str | None = None,
    notes: list[str] | None = None,
    position: int | None = None,
) -> str:
    """Launch ``playwright codegen``, convert the recording to YAML, and optionally save it.

    Things the user should know about the saved step are appended to *notes*.
    """
    notes = [] if notes is None else notes
    try:
        import playwright  # noqa: F401
    except ImportError as exc:
        raise BrowserDependencyError(
            "Playwright is required for `record`. "
            "Install it with: pip install playwright && python -m playwright install chromium"
        ) from exc
    if out_path:
        _read_flow(out_path)  # refuse an unsafe target before the user records anything
    _ensure_chromium()

    with tempfile.NamedTemporaryFile(mode="r", suffix=".py", delete=False, encoding="utf-8") as tmp:
        tmp_py = tmp.name

    try:
        cmd = [sys.executable, "-m", "playwright", "codegen", "--target", "python", "-o", tmp_py]
        if storage_state and os.path.isfile(storage_state):
            cmd.extend(["--load-storage", storage_state])
        if storage_state:
            parent = os.path.dirname(storage_state)
            if parent:
                os.makedirs(parent, exist_ok=True)
            cmd.extend(["--save-storage", storage_state])
        cmd.append(url)
        subprocess.run(cmd, check=True)
        with open(tmp_py, "r", encoding="utf-8") as fh:
            py_source = fh.read()
    finally:
        if os.path.exists(tmp_py):
            os.unlink(tmp_py)
        if storage_state:
            restrict_permissions(storage_state)

    initial_url, actions = codegen_to_actions(py_source, start_url=url)
    text, doc = _read_flow(out_path) if out_path else ("", None)
    taken = {str(s.get("name")) for s in (doc or {}).get("chain", []) if isinstance(s, dict)}
    unique, number = name, 2
    while unique in taken:
        unique, number = f"{name}_{number}", number + 1
    if unique != name:
        notes.append(f"A step called '{name}' already exists, so this one is '{unique}'.")
    secrets = redact_secrets(actions, unique)
    if secrets:
        notes.append(f"Passwords were not saved. Add {', '.join(secrets)} to your .env before running.")
    if storage_state:
        notes.append(f"{storage_state} holds login cookies. Keep it out of git.")

    step = build_recorded_step(unique, initial_url, actions, storage_state=storage_state)
    if doc is None:
        yaml_text = yaml.safe_dump({"chain": [step]}, sort_keys=False, allow_unicode=True)
    else:
        yaml_text = _append_step(text, doc, step, position)
    if out_path:
        _write_atomic(out_path, yaml_text)
    return yaml_text


def build_record_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="api_chain_runner record",
        description="Record browser clicks/fills with Playwright and output a YAML browser step.",
    )
    parser.add_argument("url", help="Starting URL to open in the Playwright recorder.")
    parser.add_argument("--name", default="browser-step", help="Step name (default: browser-step).")
    parser.add_argument("-o", "--out", default=None, help="Write or append the step to a flow YAML file.")
    parser.add_argument("--storage-state", default=None, help="Path to load/save browser login state JSON.")
    return parser
