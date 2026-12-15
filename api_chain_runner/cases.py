"""Test cases: run one flow several times with different payload / query values and grade the outcome.

A cases file sits next to its flow (``orders.yaml`` + ``orders.cases.yaml``)::

    flow: orders.yaml            # optional, defaults to the file name without ".cases"
    setup: [auth, create-lead]   # optional: leading steps that run once and are shared
    cases:
      - id: TC-01
        title: Wrong doc type is rejected
        step: upload-doc                 # the step this case is about (graded)
        changes:                         # only what differs from the source flow
          upload-doc:
            query:   {docType: PAN}
            payload: {owner.name: Jane}
            files:   {file: doc_file/other.xml}
            headers: {Authorization: Bearer bad}
        steps: [upload-doc]              # optional: run only these steps after the setup
        expect:
          status: [400]
          body:
            - {key_path: message, operator: contains, value: "invalid"}

Every selected case runs the flow once on its own (so each creates its own data). A case without ``changes``
runs the flow unchanged. Only the ``setup`` steps are shared: they run once and every case starts from their responses.
"""
from __future__ import annotations

import contextlib
import copy
import dataclasses
import json
import os
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, unquote

import yaml

from api_chain_runner.models import (
    VALID_CONDITION_OPERATORS,
    ConditionConfig,
    ConfigurationError,
    StepDefinition,
)

SOURCE = "source"
SETUP = "setup"

OUTCOMES = ("PASS", "FAIL", "NOT_RUN", "ERROR", "DONE")  # DONE = ran, but the case has no expectations
SUMMARY_COLUMNS = ["case", "title", "type", "step", "result", "reason", "expected", "actual", "changes", "run"]
STEP_RESULT_COLUMNS = ["case", "changes", "step", "status", "executed_at", "duration_ms", "response"]

_CHANGE_KEYS = {"query", "payload", "files", "headers"}


# ── data ───────────────────────────────────────────────────────────────────────

@dataclass
class CaseSpec:
    id: str
    title: str = ""
    type: str = ""
    step: str | None = None
    steps: list[str] | None = None
    changes: dict = field(default_factory=dict)       # step name -> {"query", "payload", "files", "headers"}
    expect_status: list[int] | None = None
    expect_body: list[ConditionConfig] = field(default_factory=list)
    meta: dict = field(default_factory=dict)          # code_ref, notes, ... (kept, never used)

    @property
    def has_expect(self) -> bool:
        return self.expect_status is not None or bool(self.expect_body)

    @property
    def needs_own_run(self) -> bool:
        """Every case runs the flow on its own, so two cases never share a ``leadId`` or any other response."""
        return True


@dataclass
class CaseSuite:
    path: str
    flow_path: str
    setup: list[str]
    cases: list[CaseSpec]

    def case(self, case_id: str) -> CaseSpec:
        for c in self.cases:
            if c.id == case_id:
                return c
        if not self.cases:
            raise ConfigurationError(f"Unknown case '{case_id}': this cases file has no cases yet.")
        raise ConfigurationError(f"Unknown case '{case_id}'. Available: {', '.join(c.id for c in self.cases)}.")


@dataclass
class RunPlan:
    label: str                      # "source" or the case id
    case_ids: list[str]             # cases graded from this run
    case: CaseSpec | None = None    # set for a case run
    only: list[str] | None = None   # steps picked for this run only (never written to the cases file)


@dataclass
class Grade:
    outcome: str
    reason: str = ""
    expected: str = ""
    actual: str = ""


# ── loading ────────────────────────────────────────────────────────────────────

def find_cases_file(flow_path: str) -> str | None:
    """Return the cases file that belongs to *flow_path* (``x.yaml`` -> ``x.cases.yaml``), if there is one."""
    stem = os.path.splitext(flow_path)[0]
    for ext in (".cases.yaml", ".cases.yml"):
        if os.path.isfile(stem + ext):
            return stem + ext
    return None


def _as_str_list(value, where: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ConfigurationError(f"{where} must be a list of step names.")
    return [v.strip() for v in value]


def _parse_changes(raw, case_id: str) -> dict:
    if raw is None:
        return {}
    where = f"Case '{case_id}': changes"
    if not isinstance(raw, dict):
        raise ConfigurationError(f"{where} must map step names to what changes.")
    out: dict = {}
    for step_name, spec in raw.items():
        if not isinstance(spec, dict) or not spec:
            raise ConfigurationError(f"{where} for '{step_name}' must be a mapping of query / payload / files / headers.")
        unknown = set(spec) - _CHANGE_KEYS
        if unknown:
            raise ConfigurationError(f"{where} for '{step_name}': unknown {sorted(unknown)}. Use {sorted(_CHANGE_KEYS)}.")
        entry: dict = {}
        for key, values in spec.items():
            if not isinstance(values, dict) or not values:
                raise ConfigurationError(f"{where} for '{step_name}': '{key}' must be a mapping of name -> new value.")
            if key == "query":
                for k, v in values.items():
                    if isinstance(v, (dict, list)):
                        raise ConfigurationError(f"{where} for '{step_name}': query value for '{k}' must be a single value.")
            if key == "headers":
                for k, v in values.items():
                    if not isinstance(v, (str, int, float)) or isinstance(v, bool):
                        raise ConfigurationError(f"{where} for '{step_name}': header '{k}' must be text.")
            entry[key] = dict(values)
        out[str(step_name)] = entry
    return out


def _parse_expect(raw, case_id: str):
    if raw is None:
        return None, []
    where = f"Case '{case_id}': expect"
    if not isinstance(raw, dict):
        raise ConfigurationError(f"{where} must be a mapping with 'status' and/or 'body'.")
    unknown = set(raw) - {"status", "body"}
    if unknown:
        raise ConfigurationError(f"{where}: unknown {sorted(unknown)}. Use 'status' and 'body'.")
    status = None
    if "status" in raw:
        st = raw["status"]
        st = [st] if isinstance(st, int) and not isinstance(st, bool) else st
        if not isinstance(st, list) or not st or not all(isinstance(i, int) and not isinstance(i, bool) for i in st):
            raise ConfigurationError(f"{where}.status must be a status code or a list of codes.")
        status = list(st)
    body: list[ConditionConfig] = []
    for item in raw.get("body") or []:
        if not isinstance(item, dict) or "key_path" not in item:
            raise ConfigurationError(f"{where}.body: each check needs a 'key_path'.")
        operator = str(item.get("operator", "equals")).strip().lower()
        if operator not in VALID_CONDITION_OPERATORS:
            raise ConfigurationError(
                f"{where}.body: invalid operator '{operator}'. Must be one of {sorted(VALID_CONDITION_OPERATORS)}."
            )
        needs_value = operator not in ("is_null", "is_not_null")
        if needs_value and "value" not in item and "expected_value" not in item:
            raise ConfigurationError(f"{where}.body: '{item['key_path']}' needs a 'value'.")
        value = item.get("value", item.get("expected_value", ""))
        body.append(ConditionConfig(step="", key_path=str(item["key_path"]), expected_value=str(value), operator=operator))
    return status, body


def load_cases(path: str) -> CaseSuite:
    """Parse and validate a cases file (see the module docstring for the format). An empty file has no cases."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            text = fh.read()
    except FileNotFoundError as exc:
        raise ConfigurationError(f"Cases file not found: {path}") from exc
    return load_cases_text(text, path)


def load_cases_text(text: str, path: str) -> CaseSuite:
    """Like :func:`load_cases` for text already in memory; *path* says where the file lives (or will live)."""
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigurationError(f"Invalid YAML in cases file: {exc}") from exc
    if raw is None:
        raw = {}      # an empty file (or only comments) is a valid, empty set of cases
    if not isinstance(raw, dict):
        raise ConfigurationError("A cases file must be a mapping with an optional 'setup' and a 'cases' list.")
    if raw.get("cases") is None:
        raw["cases"] = []
    if not isinstance(raw["cases"], list):
        raise ConfigurationError("'cases' must be a list of cases.")

    base_dir = os.path.dirname(os.path.abspath(path))
    flow = raw.get("flow")
    if not flow:
        name = os.path.basename(path)
        for ext in (".cases.yaml", ".cases.yml"):
            if name.endswith(ext):
                stem = name[: -len(ext)]
                only_yml = (not os.path.isfile(os.path.join(base_dir, stem + ".yaml"))
                            and os.path.isfile(os.path.join(base_dir, stem + ".yml")))
                flow = stem + (".yml" if only_yml else ".yaml")
                break
        else:
            raise ConfigurationError("Set 'flow:' in the cases file to name the flow it belongs to.")
    if not isinstance(flow, str):
        raise ConfigurationError("'flow' must be a file name.")
    setup = _as_str_list(raw.get("setup") or [], "'setup'")

    cases: list[CaseSpec] = []
    seen: set[str] = set()
    for item in raw["cases"]:
        if not isinstance(item, dict) or not isinstance(item.get("id"), (str, int)) or not str(item["id"]).strip():
            raise ConfigurationError("Every case needs an 'id'.")
        case_id = str(item["id"]).strip()
        if case_id in seen:
            raise ConfigurationError(f"Case id '{case_id}' is used more than once.")
        if case_id in (SOURCE, SETUP):
            raise ConfigurationError(f"'{case_id}' is reserved. Pick another case id.")
        seen.add(case_id)
        step = item.get("step")
        if step is not None and not isinstance(step, str):
            raise ConfigurationError(f"Case '{case_id}': 'step' must be a step name.")
        steps = _as_str_list(item["steps"], f"Case '{case_id}': 'steps'") if item.get("steps") is not None else None
        status, body = _parse_expect(item.get("expect"), case_id)
        if (status is not None or body) and not step:
            raise ConfigurationError(f"Case '{case_id}': 'expect' needs 'step' (the step whose response is checked).")
        known = {"id", "title", "type", "step", "steps", "changes", "expect"}
        cases.append(CaseSpec(
            id=case_id,
            title=str(item.get("title") or ""),
            type=str(item.get("type") or ""),
            step=step,
            steps=steps,
            changes=_parse_changes(item.get("changes"), case_id),
            expect_status=status,
            expect_body=body,
            meta={k: v for k, v in item.items() if k not in known},
        ))
    return CaseSuite(path=os.path.abspath(path), flow_path=os.path.normpath(os.path.join(base_dir, flow)),
                     setup=setup, cases=cases)


def validate_against_steps(suite: CaseSuite, steps: list[StepDefinition]) -> None:
    """Check the suite against the flow's steps. Raises :class:`ConfigurationError` with the first problem."""
    names = [s.name for s in steps]
    n = len(suite.setup)
    if suite.setup:
        missing = [s for s in suite.setup if s not in names]
        if missing:
            raise ConfigurationError(f"setup names unknown steps: {missing}.")
        if set(suite.setup) != set(names[:n]):
            raise ConfigurationError(
                f"setup must be the first {n} steps of the flow ({', '.join(names[:n])}), because it runs once before every case."
            )
    in_setup = set(suite.setup)
    for case in suite.cases:
        for label, step_names in (("step", [case.step] if case.step else []), ("steps", case.steps or []),
                                  ("changes", list(case.changes))):
            for name in step_names:
                if name not in names:
                    raise ConfigurationError(f"Case '{case.id}': {label} refers to unknown step '{name}'.")
                if name in in_setup:
                    raise ConfigurationError(
                        f"Case '{case.id}': '{name}' is a setup step, which runs once for all cases, so a case cannot use or change it."
                    )
        # Surface typos in changes now instead of mid-run.
        if case.changes:
            apply_changes(steps, case.changes)


# ── editing the cases file ─────────────────────────────────────────────────────

_MANAGED_KEYS = ("title", "type", "step", "changes", "expect")   # what the editor owns; every other key is kept as written


_INT_TEXT = re.compile(r"^-?(?:0|[1-9][0-9]*)$")
_FLOAT_TEXT = re.compile(r"^-?(?:0|[1-9][0-9]*)\.[0-9]+$")


def _exact_number(text: str):
    """The number *text* spells, only when printing that number gives back exactly *text*; otherwise None.

    So ``1``, ``-3``, ``0.82`` and ``100.0`` are numbers, while ``+1``, ``.5``, ``1.50``, ``-0``, ``007``
    and ``1 `` are not: turning them into numbers would change what was typed.
    """
    if _INT_TEXT.match(text):
        n = int(text)
        return n if str(n) == text else None
    if _FLOAT_TEXT.match(text):
        f = float(text)
        return f if repr(f) == text else None
    return None


def typed_value(text):
    """The value to store for what a person typed in an Expected Value box.

    ``1`` is stored as the number 1 and ``1.5`` as the number 1.5. Put quotes around it (``'1'`` or ``"1"``)
    to store the text 1. Anything else stays text, exactly as typed. Only text is converted; a value that is
    already a number, boolean or null is kept as it is. (The runner reads every expected value as text, so
    this only changes how the YAML file looks, not how a check runs.)
    """
    if not isinstance(text, str):
        return text
    if len(text) >= 3 and text[0] == text[-1] and text[0] in "'\"" and _exact_number(text[1:-1]) is not None:
        return text[1:-1]
    number = _exact_number(text)
    return text if number is None else number


def editor_text(value) -> str:
    """The text an editor shows for a stored expected value; the inverse of :func:`typed_value`.

    A text value that would otherwise be read back as a number is shown in quotes, so saving it again keeps it as text.
    """
    if value is None:
        return ""
    if isinstance(value, str) and _exact_number(value) is not None:
        return f"'{value}'"
    return str(value)


def default_cases_path(flow_path: str) -> str:
    return os.path.splitext(flow_path)[0] + ".cases.yaml"


def _json_safe(value):
    return json.loads(json.dumps(value, default=str))


def raw_cases(text: str) -> list[dict]:
    """The cases exactly as written in the file (JSON-safe), for an editor to show."""
    try:
        data = yaml.safe_load(text) if text.strip() else None
    except yaml.YAMLError:
        return []
    items = data.get("cases") if isinstance(data, dict) else None
    out = [_json_safe(i) for i in items if isinstance(i, dict)] if isinstance(items, list) else []
    for item in out:      # body-check values come back as editor text, so a text "1" is not turned into the number 1 on save
        body = (item.get("expect") or {}).get("body") if isinstance(item.get("expect"), dict) else None
        for check in body if isinstance(body, list) else []:
            if isinstance(check, dict) and ("value" in check or "expected_value" in check):
                check["value"] = editor_text(check.pop("expected_value", None) if "value" not in check else check["value"])
                check.pop("expected_value", None)
    return out


def next_case_id(taken: set[str]) -> str:
    """``TC-01``, ``TC-02``, ... : the lowest number above every ``TC-<n>`` already used."""
    numbers = [int(m.group(1)) for t in taken for m in [re.fullmatch(r"TC-(\d+)", t)] if m]
    n = max(numbers, default=0) + 1
    return f"TC-{n:02d}"


class _CaseDumper(yaml.SafeDumper):
    """Lists of plain values (``status: [200]``) stay on one line; everything else is block style."""


def _represent_list(dumper, data):
    plain = all(v is None or isinstance(v, (str, int, float, bool)) for v in data)
    return dumper.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=plain)


_CaseDumper.add_representer(list, _represent_list)


def _dump_item(item: dict, indent: int) -> list[str]:
    block = yaml.dump([item], Dumper=_CaseDumper, sort_keys=False, allow_unicode=True, width=10000)
    pad = " " * indent
    return [pad + line + "\n" for line in block.splitlines()]


def _typed_upsert(upsert: dict) -> dict:
    """A copy of an editor row whose body-check values are stored as typed (1 -> number, '1' -> text)."""
    expect = upsert.get("expect")
    body = expect.get("body") if isinstance(expect, dict) else None
    if not isinstance(body, list):
        return upsert
    checks = [{**c, "value": typed_value(c["value"])} if isinstance(c, dict) and "value" in c else c for c in body]
    return {**upsert, "expect": {**expect, "body": checks}}


def _merged_item(existing: dict | None, upsert: dict) -> dict:
    """Apply an editor row to a case: its own keys are replaced, anything else (code_ref, notes, ...) is kept."""
    wanted = {k: upsert[k] for k in _MANAGED_KEYS if upsert.get(k) not in (None, "", [], {})}
    out: dict = {"id": upsert["id"]}
    for key, value in (existing or {}).items():
        if key == "id":
            continue
        if key in _MANAGED_KEYS:
            if key in wanted:
                out[key] = wanted.pop(key)
        else:
            out[key] = value
    for key in _MANAGED_KEYS:           # keys the case did not have yet, in a readable order
        if key in wanted:
            out[key] = wanted[key]
    return out


def _region_end(lines: list[str], mark, floor: int) -> int:
    """First line after a YAML node, not counting blank or comment lines that trail it."""
    end = mark.line if not lines or mark.line >= len(lines) or not lines[mark.line][: mark.column].strip() else mark.line + 1
    end = min(end, len(lines))
    while end - 1 > floor and (not lines[end - 1].strip() or lines[end - 1].lstrip().startswith("#")):
        end -= 1
    return end


def edit_cases_text(text: str, upserts: list[dict], deletes: list[str] | None = None,
                    setup: list[str] | None = None) -> tuple[str, list[str]]:
    """Change a cases file's text and keep the rest of it as it was.

    *upserts* are cases (``id`` optional: new ones get the next ``TC-nn``), *deletes* are case ids,
    *setup* replaces the ``setup:`` list when given. Only the cases being changed are rewritten, so
    comments elsewhere survive; comments inside a rewritten case do not. Returns the new text and the
    ids of the upserted cases, in order.
    """
    deletes = list(deletes or [])
    upserts = [_typed_upsert(u) for u in upserts]
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    try:
        root = yaml.compose(text) if text.strip() else None
    except yaml.YAMLError as exc:
        raise ConfigurationError(f"Invalid YAML in cases file: {exc}") from exc
    if root is not None and not isinstance(root, yaml.MappingNode):
        raise ConfigurationError("A cases file must be a mapping with a 'cases' list.")

    top = {k.value: (k, v) for k, v in (root.value if root is not None else [])}
    existing: dict[str, tuple[int, int, int, dict]] = {}        # id -> (start, end, indent, raw)
    last_end, item_indent = None, 2
    empty_cases = None      # (start, end) of a `cases:` / `cases: []` line that has no cases in it yet
    if "cases" in top:
        key_node, seq = top["cases"]
        is_empty = (isinstance(seq, yaml.ScalarNode) and seq.tag == "tag:yaml.org,2002:null") or \
            (isinstance(seq, yaml.SequenceNode) and not seq.value)
        if is_empty:
            start = key_node.start_mark.line
            empty_cases = (start, _region_end(lines, seq.end_mark, start) if isinstance(seq, yaml.SequenceNode) else start + 1)
            seq = yaml.SequenceNode("tag:yaml.org,2002:seq", [])
        elif not isinstance(seq, yaml.SequenceNode) or seq.flow_style:
            raise ConfigurationError("'cases' is written as [ ... ] in the file; use one '- id:' block per case so it can be edited.")
        loader = yaml.SafeLoader("")
        for node in seq.value:
            data = loader.construct_object(node, deep=True)
            if not isinstance(node, yaml.MappingNode) or not isinstance(data, dict) or "id" not in data:
                continue
            start = node.start_mark.line
            end = _region_end(lines, node.end_mark, start)
            indent = len(lines[start]) - len(lines[start].lstrip())
            existing[str(data["id"])] = (start, end, indent, data)
            last_end, item_indent = end, indent

    for cid in deletes:
        if cid not in existing:
            raise ConfigurationError(f"Cannot delete unknown case '{cid}'.")
    taken = set(existing)   # a deleted id is not handed out again, so old CSVs never clash with a new case
    ops: list[tuple[int, int, list[str]]] = []
    for cid in deletes:
        start, end, _, _ = existing[cid]
        ops.append((start, end, []))

    appended: list[str] = []
    ids: list[str] = []
    seen: set[str] = set()
    for up in upserts:
        cid = str(up.get("id") or "").strip()
        if not cid:
            cid = next_case_id(taken | seen)
        if cid in seen:
            raise ConfigurationError(f"Case id '{cid}' appears twice in this save.")
        seen.add(cid)
        ids.append(cid)
        up = {**up, "id": cid}
        if cid in existing and cid not in deletes:
            start, end, indent, raw = existing[cid]
            ops.append((start, end, _dump_item(_merged_item(raw, up), indent)))
        else:
            appended += _dump_item(_merged_item(None, up), item_indent)

    if appended:
        if empty_cases is not None:   # `cases:` or `cases: []` with nothing in it: start the list there
            ops.append((empty_cases[0], empty_cases[1], ["cases:\n"] + appended))
        elif "cases" in top and last_end is not None:
            ops.append((last_end, last_end, appended))
        else:
            ops.append((len(lines), len(lines), ["cases:\n"] + appended))

    if setup is not None:
        names = _as_str_list(setup, "'setup'") if setup else []
        new_line = [f"setup: {yaml.safe_dump(names, default_flow_style=True, allow_unicode=True).strip()}\n"] if names else []
        if "setup" in top:
            key, value = top["setup"]
            start = key.start_mark.line
            ops.append((start, _region_end(lines, value.end_mark, start), new_line))
        elif new_line:
            at = top["cases"][0].start_mark.line if "cases" in top else len(lines)
            ops.append((at, at, new_line))

    for start, end, replacement in sorted(ops, key=lambda o: (o[0], o[1]), reverse=True):
        lines[start:end] = replacement
    return "".join(lines), ids


# ── applying changes ───────────────────────────────────────────────────────────

def _short(value, limit: int = 60) -> str:
    if isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False)
    elif isinstance(value, bool):
        text = "true" if value else "false"
    elif value is None:
        text = "null"
    else:
        text = str(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _query_text(value) -> str:
    return ("true" if value else "false") if isinstance(value, bool) else str(value)


def _change_query(url: str, changes: dict, step_name: str) -> tuple[str, list[str]]:
    base, sep, rest = url.partition("?")
    if not sep:
        raise ConfigurationError(f"Step '{step_name}' has no query string, so it has no params to change.")
    rest, hsep, fragment = rest.partition("#")
    parts = rest.split("&")
    notes: list[str] = []
    for key, value in changes.items():
        hits = [i for i, part in enumerate(parts) if unquote(part.partition("=")[0]) == key]
        if not hits:
            have = [unquote(p.partition("=")[0]) for p in parts if p]
            raise ConfigurationError(f"Step '{step_name}' has no query param '{key}' (it has: {', '.join(have) or 'none'}).")
        old = unquote(parts[hits[0]].partition("=")[2])
        for i in hits:
            raw_key = parts[i].partition("=")[0]
            parts[i] = f"{raw_key}={quote(_query_text(value), safe='${}')}"
        notes.append(f"{step_name}.query.{key}: {_short(old)} → {_short(value)}")
    return f"{base}?{'&'.join(parts)}{hsep}{fragment}", notes


def _set_path(root, dotted: str, value, step_name: str):
    """Set ``a.b.0.c`` inside a payload. Parents must exist; the last key may be new. Returns the old value."""
    segments = str(dotted).split(".")
    node = root
    for seg in segments[:-1]:
        try:
            node = node[int(seg)] if isinstance(node, list) else node[seg]
        except (KeyError, IndexError, ValueError, TypeError):
            raise ConfigurationError(f"Step '{step_name}': payload path '{dotted}' was not found (stopped at '{seg}').") from None
    last = segments[-1]
    if isinstance(node, list):
        try:
            idx = int(last)
            old = node[idx]
        except (ValueError, IndexError):
            raise ConfigurationError(f"Step '{step_name}': payload path '{dotted}' was not found.") from None
        node[idx] = value
        return old
    if isinstance(node, dict):
        old = node.get(last, "(new)")
        node[last] = value
        return old
    raise ConfigurationError(f"Step '{step_name}': payload path '{dotted}' was not found.")


def apply_changes(steps: list[StepDefinition], changes: dict) -> tuple[list[StepDefinition], list[str]]:
    """Return copies of *steps* with a case's changes applied, plus a readable list of what changed.

    Nothing is written to the flow file. Header values are not echoed in the notes (they are often tokens).
    """
    new_steps = list(steps)
    notes: list[str] = []
    index = {s.name: i for i, s in enumerate(new_steps)}
    for step_name, spec in changes.items():
        if step_name not in index:
            raise ConfigurationError(f"changes refers to unknown step '{step_name}'.")
        step = new_steps[index[step_name]]
        replacement: dict = {}
        if spec.get("query"):
            replacement["url"], q_notes = _change_query(step.url, spec["query"], step_name)
            notes += q_notes
        if spec.get("payload"):
            if not isinstance(step.payload, (dict, list)):
                raise ConfigurationError(f"Step '{step_name}' has no payload to change.")
            payload = copy.deepcopy(step.payload)
            for dotted, value in spec["payload"].items():
                old = _set_path(payload, dotted, value, step_name)
                notes.append(f"{step_name}.payload.{dotted}: {_short(old)} → {_short(value)}")
            replacement["payload"] = payload
        if spec.get("files"):
            files = dict(step.files or {})
            for field_name, value in spec["files"].items():
                notes.append(f"{step_name}.files.{field_name}: {_short(files.get(field_name, '(new)'))} → {_short(value)}")
                files[field_name] = value
            replacement["files"] = files
        if spec.get("headers"):
            headers = dict(step.headers or {})
            for name, value in spec["headers"].items():
                headers[name] = str(value)
                notes.append(f"{step_name}.headers.{name}: (changed)")
            replacement["headers"] = headers
        new_steps[index[step_name]] = dataclasses.replace(step, **replacement)
    return new_steps, notes


def describe_changes(steps: list[StepDefinition], case: CaseSpec) -> list[str]:
    """What a case changes, as readable notes (``[]`` for an unchanged case)."""
    return apply_changes(steps, case.changes)[1] if case.changes else []


# ── planning ───────────────────────────────────────────────────────────────────

def plan_runs(suite: CaseSuite, selected_ids: list[str] | None, include_source: bool = False,
              only_steps: dict[str, list[str]] | None = None) -> list[RunPlan]:
    """Decide which runs happen.

    Nothing selected runs just the source flow. Every selected case gets a run of its own (after the
    shared setup), so each one creates its own data. *include_source* adds one more run of the unchanged flow.
    *only_steps* maps a case id to the step names that case should run this time (the rest are skipped); it is
    not saved anywhere.
    """
    ids = list(dict.fromkeys(selected_ids or []))
    chosen = [suite.case(i) for i in ids]  # raises for unknown ids
    if not chosen and not include_source:
        return [RunPlan(SOURCE, [])]
    plans: list[RunPlan] = []
    if include_source:
        plans.append(RunPlan(SOURCE, []))
    only_steps = only_steps or {}
    plans += [RunPlan(c.id, [c.id], c, only=only_steps.get(c.id)) for c in chosen]
    return plans


def case_step_indexes(steps: list[StepDefinition], case: CaseSpec) -> set[int] | None:
    """Indexes a case runs (its ``steps``), or ``None`` for the whole flow."""
    if case.steps is None:
        return None
    wanted = set(case.steps)
    return {i for i, s in enumerate(steps) if s.name in wanted}


def plan_step_indexes(steps: list[StepDefinition], plan: RunPlan) -> set[int] | None:
    """Indexes one run executes: the case's ``steps`` list and the steps picked for this run, whichever are narrower."""
    base = case_step_indexes(steps, plan.case) if plan.case else None
    if plan.only is None:
        return base
    picked = {i for i, s in enumerate(steps) if s.name in set(plan.only)}
    return picked if base is None else picked & base


# ── grading ────────────────────────────────────────────────────────────────────

def expected_text(case: CaseSpec) -> str:
    parts = []
    if case.expect_status is not None:
        parts.append("status " + " or ".join(str(s) for s in case.expect_status))
    for c in case.expect_body:
        parts.append(f"{c.key_path} {c.operator}" + ("" if c.operator in ("is_null", "is_not_null") else f" {c.expected_value}"))
    return "; ".join(parts)


def _parse_body(text):
    if isinstance(text, (dict, list)):
        return text
    try:
        parsed = json.loads(text) if isinstance(text, str) and text.strip() else None
    except ValueError:
        return None
    return parsed if isinstance(parsed, (dict, list)) else None


def grade_case(case: CaseSpec, result: dict | None, *, run_error: str | None = None, not_started: str | None = None) -> Grade:
    """Compare a case's step result with what it expects.

    *result* is the step's final result as a dict (``status_code`` and ``response_body`` as text), or
    ``None`` when the step never ran.
    """
    from api_chain_runner.executor import StepExecutor
    from api_chain_runner.runner import ChainRunner

    expected = expected_text(case)
    if not_started:
        return Grade("NOT_RUN", not_started, expected)
    if run_error:
        return Grade("ERROR", run_error, expected)
    if not case.has_expect:
        return Grade("DONE", "no expectations to check")
    if result is None or result.get("skipped") or result.get("not_selected") or result.get("stopped"):
        return Grade("NOT_RUN", f"step '{case.step}' did not run", expected)

    status = result.get("status_code")
    problems: list[str] = []
    if case.expect_status is not None and status not in case.expect_status:
        problems.append(f"status {status} is not {' or '.join(str(s) for s in case.expect_status)}")
    seen: list[str] = [f"status {status}"]
    if case.expect_body:
        body = _parse_body(result.get("response_body"))
        if body is None:
            problems.append("response body is not JSON")
            seen.append("body not JSON")
        else:
            for check in case.expect_body:
                actual = StepExecutor._get_nested(body, check.key_path)
                seen.append(f"{check.key_path}={_short(actual, 80)}")
                if not ChainRunner.condition_matches(actual, check):
                    exp = "" if check.operator in ("is_null", "is_not_null") else f" {check.expected_value!r}"
                    problems.append(f"{check.key_path} {check.operator}{exp} failed (got {_short(actual, 80)})")
    return Grade("FAIL" if problems else "PASS", "; ".join(problems), expected, "; ".join(seen))


def summarize(grades: list[Grade]) -> dict:
    out = {o.lower(): 0 for o in OUTCOMES}
    out["pending"] = 0
    for g in grades:
        key = g.outcome.lower()
        out[key] = out.get(key, 0) + 1
    return out


# ── command line ───────────────────────────────────────────────────────────────

class _PrefixedStdout:
    """Prefix every printed line with the running case, so parallel runs stay readable in one terminal."""

    def __init__(self, base) -> None:
        self._base = base
        self._local = threading.local()
        self._lock = threading.Lock()

    def set_label(self, label: str | None) -> None:
        self._local.label = label
        self._local.buf = ""
        self._local.mid = False

    def write(self, text: str) -> int:
        label = getattr(self._local, "label", None)
        if not label:
            with self._lock:
                return self._base.write(text)
        data = getattr(self._local, "buf", "") + text
        *lines, rest = data.split("\n")
        with self._lock:
            for line in lines:
                prefix = "" if getattr(self._local, "mid", False) else f"[{label}] "
                self._base.write(prefix + line + "\n")
                self._local.mid = False
        self._local.buf = rest
        return len(text)

    def flush(self) -> None:
        label = getattr(self._local, "label", None)
        rest = getattr(self._local, "buf", "")
        if label and rest:  # an input() prompt: show it now
            with self._lock:
                prefix = "" if getattr(self._local, "mid", False) else f"[{label}] "
                self._base.write(prefix + rest)
            self._local.buf = ""
            self._local.mid = True
        with self._lock:
            self._base.flush()

    def __getattr__(self, name):
        return getattr(self._base, name)


@contextlib.contextmanager
def _prefixed_output():
    original = sys.stdout
    wrapper = _PrefixedStdout(original)
    sys.stdout = wrapper
    try:
        yield wrapper
    finally:
        sys.stdout = original


def _result_dict(result) -> dict:
    body = result.response_body
    return {
        "step_name": result.step_name,
        "status_code": result.status_code,
        "response_body": json.dumps(body, ensure_ascii=False, default=str) if isinstance(body, (dict, list)) else str(body),
        "error": result.error,
    }


def run_cases(
    config: str,
    cases_path: str,
    case_ids: list[str] | None,
    *,
    include_source: bool = False,
    parallel: int | None = None,
    output: str | None = None,
    fmt: str = "csv",
    env_file: str | None = None,
) -> int:
    """Run selected cases from the command line. Returns the process exit code (0 when nothing failed)."""
    import csv

    from api_chain_runner.logger import ResultLogger
    from api_chain_runner.runner import ChainRunner

    base = ChainRunner(config, env_file=env_file)
    suite = load_cases(cases_path)
    if os.path.realpath(suite.flow_path) != os.path.realpath(config):
        print(f"Note: {os.path.basename(cases_path)} names flow '{os.path.basename(suite.flow_path)}', "
              f"but you are running '{os.path.basename(config)}'.")
    validate_against_steps(suite, base.steps)
    plans = plan_runs(suite, case_ids, include_source)
    n_setup = len(suite.setup)

    output_path = output or str(base.logger._output_path)
    logger = ResultLogger(output_path, fmt=fmt, with_case=True)

    def make_runner(steps=None) -> ChainRunner:
        runner = ChainRunner(config, env_file=env_file)
        runner.logger = logger
        runner.executor.logger = logger
        if steps is not None:
            runner.steps = steps
        return runner

    setup_store: dict = {}
    if n_setup:
        logger.set_context(SETUP, "")
        setup_runner = make_runner(base.steps[:n_setup])
        print(f"\nSetup: running {n_setup} shared step(s) once...")
        outcome = setup_runner.run(interactive=True, finalize=False)
        done = {r.step_name: r for r in outcome.results}
        if any(not s.continue_on_error and s.name in done and not done[s.name].success for s in setup_runner.steps):
            logger.finalize()
            print("\nSetup failed, so no case was run.")
            return 1
        setup_store = copy.deepcopy(setup_runner.store._data)

    runs: dict[str, dict] = {}

    def work(plan: RunPlan, out) -> None:
        out.set_label(plan.label)
        try:
            steps, notes = (apply_changes(base.steps, plan.case.changes) if plan.case and plan.case.changes
                            else (list(base.steps), []))
            changes_text = "; ".join(notes)
            logger.set_context(plan.label, changes_text)
            runner = make_runner(steps)
            runner.store._data.update(copy.deepcopy(setup_store))
            selected = case_step_indexes(steps, plan.case) if plan.case else None
            result = runner.run(interactive=False, start_idx=n_setup, selected=selected, finalize=False)
            runs[plan.label] = {"changes": changes_text, "results": {r.step_name: _result_dict(r) for r in result.results}}
        except Exception as exc:  # one broken case must not stop the others
            runs[plan.label] = {"changes": "", "results": {}, "error": str(exc)}
            print(f"Run failed: {exc}")
        finally:
            out.set_label(None)

    workers = max(1, min(parallel or len(plans), len(plans)))
    print(f"\nRunning {len(plans)} run(s), {workers} at a time: {', '.join(p.label for p in plans)}")
    with _prefixed_output() as out:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for future in [pool.submit(work, plan, out) for plan in plans]:
                future.result()
    logger.finalize()

    # Grade and report.
    rows, grades = [], []
    for plan in plans:
        run = runs.get(plan.label, {"results": {}, "changes": ""})
        for cid in plan.case_ids:
            case = suite.case(cid)
            grade = grade_case(case, run["results"].get(case.step or ""), run_error=run.get("error"))
            grades.append(grade)
            rows.append([case.id, case.title, case.type, case.step or "", grade.outcome, grade.reason,
                         grade.expected, grade.actual, run.get("changes", ""), plan.label])
    summary_path = str(Path(output_path).with_name(Path(output_path).stem + "_cases_summary.csv"))
    if rows:
        with open(summary_path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(SUMMARY_COLUMNS)
            writer.writerows(rows)
    print(f"\n{'=' * 60}\n  Cases\n{'=' * 60}")
    for row in rows:
        print(f"  {row[4]:<8} {row[0]:<10} {row[1]}" + (f"  — {row[5]}" if row[5] and row[4] != "PASS" else ""))
    if not rows:
        print("  (source flow only; no cases were selected)")
    counts = summarize(grades)
    print(f"\n  {counts['pass']} passed, {counts['fail']} failed, {counts['not_run']} not run, "
          f"{counts['error']} errors, {counts['done']} without expectations")
    print(f"  Step results: {output_path}" + (f"\n  Case summary: {summary_path}" if rows else ""))
    return 1 if (counts["fail"] or counts["error"] or counts["not_run"]) else 0
