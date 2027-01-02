"""Data models and validation for API Chain Runner."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


VALID_HTTP_METHODS = frozenset(
    {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}
)

VALID_GENERATOR_TYPES = frozenset({"email", "pan", "mobile", "udyam"})


class ConfigurationError(Exception):
    """Raised when chain configuration is invalid."""


AUTH_TYPES = ("bearer", "basic", "apikey", "digest")
AUTH_API_KEY_PLACES = ("header", "query", "cookie")


def normalize_auth(raw, step_name: str = "") -> dict | None:
    """Validate a step's ``auth`` block and return it in compact form, or ``None`` for no auth.

    ``type`` is one of ``bearer`` (``token``), ``basic`` and ``digest`` (``username``, ``password``) or
    ``apikey`` (``key``, ``value``, ``in`` = header / query / cookie, default header). Values may hold
    ``${ENV:NAME}`` and ``${step.key}`` references.
    """
    if raw is None or raw is False or raw == "":
        return None
    where = f"Step '{step_name}': " if step_name else ""
    if not isinstance(raw, dict):
        raise ConfigurationError(f"{where}'auth' must be a mapping with a 'type'.")
    kind = str(raw.get("type") or "").strip().lower()
    if kind in ("", "none"):
        return None
    if kind not in AUTH_TYPES:
        raise ConfigurationError(f"{where}auth type '{kind}' is not supported. Use one of {', '.join(AUTH_TYPES)}.")

    def text(name: str, required: bool = False) -> str:
        value = raw.get(name)
        if isinstance(value, (dict, list, bool)):
            raise ConfigurationError(f"{where}auth '{name}' must be text.")
        value = "" if value is None else str(value)
        if required and not value.strip():
            raise ConfigurationError(f"{where}auth type '{kind}' needs '{name}'.")
        return value

    if kind == "bearer":
        return {"type": kind, "token": text("token", True)}
    if kind in ("basic", "digest"):
        return {"type": kind, "username": text("username", True), "password": text("password")}
    place = str(raw.get("in") or "header").strip().lower()
    if place not in AUTH_API_KEY_PLACES:
        raise ConfigurationError(f"{where}auth 'in' must be one of {', '.join(AUTH_API_KEY_PLACES)}.")
    return {"type": kind, "key": text("key", True), "value": text("value"), "in": place}


_INPUT_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def normalize_manual_inputs(raw, step_name: str = "") -> list[dict] | None:
    """Validate and normalise a manual step's ``inputs`` list.

    Each item is either a key name (``"otp"``) or a mapping with ``key`` and optional
    ``label``, ``secret`` (mask the value, default false), ``required`` (default true)
    and ``default``. Returns dicts with every field filled in, or ``None`` for no inputs.
    Keys cannot contain dots because later steps read them as ``${step.key}``.
    """
    if raw is None:
        return None
    where = f"Step '{step_name}': " if step_name else ""
    if not isinstance(raw, list) or not raw:
        raise ConfigurationError(f"{where}'inputs' must be a non-empty list.")
    out: list[dict] = []
    seen: set[str] = set()
    for item in raw:
        if isinstance(item, str):
            spec = {"key": item}
        elif isinstance(item, dict):
            spec = dict(item)
        else:
            raise ConfigurationError(f"{where}each input must be a name or a mapping with a 'key'.")
        key = spec.get("key")
        if not isinstance(key, str) or not _INPUT_KEY_RE.match(key.strip()):
            raise ConfigurationError(
                f"{where}input key {key!r} is invalid. Use letters, digits, '_' or '-' (no dots or spaces)."
            )
        key = key.strip()
        if key in seen:
            raise ConfigurationError(f"{where}input '{key}' is listed more than once.")
        seen.add(key)
        label = spec.get("label")
        default = spec.get("default")
        for name, value in (("secret", spec.get("secret", False)), ("required", spec.get("required", True))):
            if not isinstance(value, bool):
                raise ConfigurationError(f"{where}input '{key}': '{name}' must be true or false.")
        if label is not None and not isinstance(label, str):
            raise ConfigurationError(f"{where}input '{key}': 'label' must be text.")
        if default is not None and not isinstance(default, (str, int, float)):
            raise ConfigurationError(f"{where}input '{key}': 'default' must be text or a number.")
        out.append({
            "key": key,
            "label": (label or key).strip() or key,
            "secret": spec.get("secret", False),
            "required": spec.get("required", True),
            "default": "" if default is None else str(default),
        })
    return out


@dataclass
class PollingConfig:
    """Polling configuration for a step that needs to wait for a specific value.

    If ``key_path`` and ``expected_values`` are omitted, polling retries until
    the endpoint returns a successful HTTP response (2xx).
    """

    interval: int  # retry interval in seconds (e.g. 5)
    max_timeout: int = 120  # max total polling time in seconds
    key_path: str | None = None  # dot-notation path in response to check (e.g. "status")
    expected_values: list[str] | None = None  # list of acceptable values (e.g. ["APPROVED", "COMPLETED"])


VALID_CONDITION_OPERATORS = frozenset({
    "equals",
    "not_equals",
    "contains",
    "not_contains",
    "greater_than",
    "greater_than_or_equal",
    "less_than",
    "less_than_or_equal",
    "starts_with",
    "ends_with",
    "is_null",
    "is_not_null",
})


@dataclass
class ConditionConfig:
    """Condition to check before executing a step.

    ``operator`` defaults to ``equals`` so existing condition configurations
    retain their original exact-string comparison behavior.
    """

    step: str  # name of the previous step whose response to check
    key_path: str  # dot-notation path in that step's response
    expected_value: str  # value used by the operator
    operator: str = "equals"


# Default retry: 3 attempts on timeout/connection/5xx errors
DEFAULT_RETRY_ON = ["timeout", "connection", "5xx"]


@dataclass
class RetryConfig:
    """Retry configuration for a step that may fail transiently.

    ``retry_on`` controls which error types trigger a retry:
    - ``"timeout"`` — request timed out
    - ``"connection"`` — connection refused / DNS failure
    - ``"5xx"`` — server returned 500-599
    - ``"4xx"`` — server returned 400-499 (use with caution)
    """

    max_attempts: int = 3
    delay: int = 5  # seconds between retries
    retry_on: list[str] = field(default_factory=lambda: list(DEFAULT_RETRY_ON))


VALID_BROWSER_ACTIONS = frozenset({
    "goto", "click", "dblclick", "fill", "select", "check", "uncheck", "press", "wait_for", "screenshot",
    "expect_visible", "expect_checked", "expect_text", "expect_value", "ask",
    "open_tab", "switch_tab", "close_tab", "upload", "download",
})
VALID_BROWSER_EXTRACT_FROM = frozenset({"text", "value", "attr", "url", "title"})


def normalize_browser_actions(raw, step_name: str = "") -> list[dict]:
    """Validate and normalise a browser step's ``actions`` list."""
    if raw is None:
        return []
    where = f"Step '{step_name}': " if step_name else ""
    if not isinstance(raw, list):
        raise ConfigurationError(f"{where}'actions' must be a list.")
    out: list[dict] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, dict) or len(item) != 1:
            raise ConfigurationError(
                f"{where}action at index {idx} must be a mapping with a single action key."
            )
        act, val = next(iter(item.items()))
        act_name = str(act).strip().lower()
        if act_name not in VALID_BROWSER_ACTIONS:
            raise ConfigurationError(
                f"{where}unsupported browser action '{act}'. "
                f"Use one of {sorted(VALID_BROWSER_ACTIONS)}."
            )
        if act_name in ("goto", "click", "dblclick", "check", "uncheck", "screenshot",
                        "expect_visible", "expect_checked", "download"):
            if isinstance(val, str):
                out.append({act_name: val})
            elif isinstance(val, dict) and isinstance(val.get("selector") or val.get("url") or val.get("path"), str):
                position = val.get("position")
                if position is not None and not (
                    isinstance(position, dict) and set(position) == {"x", "y"}
                    and all(isinstance(n, (int, float)) and n >= 0 for n in position.values())
                ):
                    raise ConfigurationError(f"{where}action '{act_name}': 'position' needs numbers x and y (0 or more).")
                out.append({act_name: val})
            else:
                raise ConfigurationError(f"{where}action '{act_name}' requires a selector or string.")
        elif act_name == "upload":
            files = val.get("file") if isinstance(val, dict) else None
            files = files if isinstance(files, list) else [files]
            if not isinstance(val, dict) or not str(val.get("selector") or "").strip() or not files \
                    or not all(isinstance(f, str) and f.strip() for f in files):
                raise ConfigurationError(f"{where}action 'upload' needs a 'selector' and a 'file' path (or a list).")
            out.append({act_name: dict(val)})
        elif act_name == "open_tab":
            if not isinstance(val, str) or not val.strip():
                raise ConfigurationError(f"{where}action 'open_tab' needs a URL.")
            out.append({act_name: val})
        elif act_name in ("switch_tab", "close_tab"):
            if not isinstance(val, int) or isinstance(val, bool) or val < 1:
                raise ConfigurationError(f"{where}action '{act_name}' needs a tab number (1 is the first tab).")
            out.append({act_name: val})
        elif act_name in ("fill", "select", "press", "expect_text", "expect_value", "ask"):
            if not isinstance(val, dict) or not isinstance(val.get("selector"), str) or not val["selector"].strip():
                raise ConfigurationError(f"{where}action '{act_name}' requires a mapping with 'selector'.")
            if act_name == "expect_text" and ("contains" in val) == ("equals" in val):
                raise ConfigurationError(f"{where}action 'expect_text' needs exactly one of 'contains' or 'equals'.")
            if act_name == "expect_value" and "value" not in val:
                raise ConfigurationError(f"{where}action 'expect_value' needs 'value'.")
            out.append({act_name: dict(val)})
        elif act_name == "wait_for":
            if isinstance(val, (int, float)):
                out.append({"wait_for": {"ms": int(val)}})
            elif isinstance(val, dict):
                out.append({"wait_for": dict(val)})
            else:
                raise ConfigurationError(f"{where}action 'wait_for' must be a mapping or number of ms.")
    return out


def normalize_browser_extract(raw, step_name: str = "") -> dict[str, dict] | None:
    """Validate and normalise a browser step's ``extract`` mapping."""
    if raw is None:
        return None
    where = f"Step '{step_name}': " if step_name else ""
    if not isinstance(raw, dict):
        raise ConfigurationError(f"{where}'extract' on a browser step must be a mapping.")
    out: dict[str, dict] = {}
    for key, spec in raw.items():
        if not isinstance(spec, dict):
            raise ConfigurationError(f"{where}browser extract '{key}' must be a mapping.")
        src = str(spec.get("from", "text")).strip().lower()
        if src not in VALID_BROWSER_EXTRACT_FROM:
            raise ConfigurationError(
                f"{where}browser extract '{key}' has invalid 'from': '{src}'. "
                f"Use one of {sorted(VALID_BROWSER_EXTRACT_FROM)}."
            )
        if src in ("text", "value", "attr") and not str(spec.get("selector") or "").strip():
            raise ConfigurationError(f"{where}browser extract '{key}' with from='{src}' needs 'selector'.")
        if src == "attr" and not str(spec.get("attr") or "").strip():
            raise ConfigurationError(f"{where}browser extract '{key}' with from='attr' needs 'attr'.")
        out[str(key)] = {**spec, "from": src}
    return out


@dataclass
class StepDefinition:
    """A single step in an API chain."""

    name: str
    url: str
    method: str
    headers: dict[str, str]
    payload: dict | None = None
    files: dict[str, str] | None = None  # field_name -> file_path for multipart uploads
    unique_fields: dict[str, str] | None = None
    extract: dict[str, str] | None = None
    polling: PollingConfig | None = None
    delay: int = 0  # seconds to wait before executing this step
    print_keys: list[str] | None = None  # response key paths to print after execution
    manual: bool = False  # if True, this is a manual step (no HTTP call)
    instruction: str | None = None  # instruction text shown for manual steps
    print_ref: list[str] | None = None  # references to print from previous steps (e.g. "step.key")
    condition: list[ConditionConfig] | None = None  # conditional execution (all must pass)
    continue_on_error: bool = True
    retry: RetryConfig | None | bool = None  # None=use default, False=disable, RetryConfig=custom
    eval_keys: dict[str, str] | None = None  # key alias -> dot-notation path for evaluation
    eval_condition: str | None = None  # Python expression to evaluate using eval_keys values
    success_message: str | None = None  # message to print on success condition
    failure_message: str | None = None  # message to print on failure condition
    inputs: list[dict] | None = None  # manual steps only: values to ask for, saved as ${step.key}
    auth: dict | None = None  # {type: bearer|basic|apikey|digest, ...}; see normalize_auth
    body_type: str | None = None  # None/"json" (default), "form" (multipart), "urlencoded", or "raw"
    timeout: float = 30
    follow_redirects: bool = True
    verify_ssl: bool = True
    browser: bool = False
    browser_actions: list[dict] | None = None
    browser_extract: dict[str, dict] | None = None
    browser_headless: bool = True
    browser_storage_state: str | None = None
    fallback_to_manual: bool = False

    def validate(self) -> None:
        """Validate this step definition.

        Raises:
            ConfigurationError: If any field is invalid.
        """
        if not self.name or not self.name.strip():
            raise ConfigurationError("Step name must be a non-empty string.")

        # Manual steps don't need url/method
        if self.manual:
            if not self.instruction:
                raise ConfigurationError(
                    f"Step '{self.name}': manual steps must have an 'instruction' field."
                )
            normalize_manual_inputs(self.inputs, self.name)
            return
        # Browser steps use Playwright instead of HTTP requests
        if self.browser:
            normalize_browser_actions(self.browser_actions, self.name)
            normalize_browser_extract(self.browser_extract, self.name)
            # Inputs are asked only when the step falls back to manual.
            if self.inputs and not self.fallback_to_manual:
                raise ConfigurationError(f"Step '{self.name}': 'inputs' on a browser step needs fallback_to_manual.")
            normalize_manual_inputs(self.inputs, self.name)
            has_goto = any("goto" in a for a in (self.browser_actions or []))
            if not (self.url and self.url.strip()) and not has_goto:
                raise ConfigurationError(
                    f"Step '{self.name}': browser steps need a 'url' or a 'goto' action."
                )
            return

        if self.inputs:
            raise ConfigurationError(f"Step '{self.name}': 'inputs' is only supported on manual steps.")

        if not self.url or not self.url.strip():
            raise ConfigurationError(
                f"Step '{self.name}': url must be a non-empty string."
            )

        method_upper = self.method.upper() if self.method else ""
        if method_upper not in VALID_HTTP_METHODS:
            raise ConfigurationError(
                f"Step '{self.name}': invalid HTTP method '{self.method}'. "
                f"Must be one of {sorted(VALID_HTTP_METHODS)}."
            )

        normalize_auth(self.auth, self.name)
        if self.body_type not in (None, "json", "form", "urlencoded"):
            raise ConfigurationError(
                f"Step '{self.name}': invalid body_type '{self.body_type}'. Must be json, form or urlencoded."
            )
        if self.unique_fields:
            for field_path, gen_type in self.unique_fields.items():
                # Allow pan-p, pan-c etc. to control PAN's 4th character
                is_pan_with_char = gen_type.startswith("pan-") and len(gen_type) == 5
                if gen_type not in VALID_GENERATOR_TYPES and not is_pan_with_char:
                    raise ConfigurationError(
                        f"Step '{self.name}': invalid generator type '{gen_type}' "
                        f"for field '{field_path}'. "
                        f"Must be one of {sorted(VALID_GENERATOR_TYPES)} or pan-[PCHFAT]."
                    )


@dataclass
class StepResult:
    """Result of executing a single API step."""

    step_name: str
    status_code: int
    response_body: dict | str
    duration_ms: float
    success: bool
    error: str | None = None
    eval_result: dict | None = None  # extracted eval_keys values (logged to CSV instead of full response)
    response_headers: dict | None = None  # HTTP response headers (used by the UI request panel)


@dataclass
class LogEntry:
    """A single log row capturing full request/response data."""

    timestamp: str
    step_name: str
    method: str
    url: str
    request_headers: str  # JSON-serialized
    request_body: str  # JSON-serialized
    status_code: int
    response_body: str  # JSON-serialized
    duration_ms: float
    error: str | None = None


@dataclass
class ChainResult:
    """Summary of an entire chain execution."""

    total_steps: int
    passed: int
    failed: int
    results: list[StepResult] = field(default_factory=list)


def validate_steps(steps: list[StepDefinition]) -> None:
    """Validate a list of step definitions, including cross-step uniqueness.

    Raises:
        ConfigurationError: If any step is invalid or names are duplicated.
    """
    seen_names: set[str] = set()
    for step in steps:
        step.validate()
        if step.name in seen_names:
            raise ConfigurationError(
                f"Duplicate step name '{step.name}'. Step names must be unique."
            )
        seen_names.add(step.name)
