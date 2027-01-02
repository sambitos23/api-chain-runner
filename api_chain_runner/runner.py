"""ChainRunner — top-level orchestrator for chained API execution."""

from __future__ import annotations
import contextlib
import json
import os
import re
import textwrap
import threading
import time
import yaml
from datetime import datetime, timezone, timedelta
from pathlib import Path
from api_chain_runner.executor import StepExecutor
from api_chain_runner.generator import UniqueDataGenerator
from api_chain_runner.logger import ResultLogger
from api_chain_runner.models import (
    ChainResult,
    ConditionConfig,
    ConfigurationError,
    LogEntry,
    PollingConfig,
    StepDefinition,
    StepResult,
    VALID_CONDITION_OPERATORS,
    normalize_browser_actions,
    normalize_browser_extract,
    normalize_manual_inputs,
    validate_steps,
)
from api_chain_runner.pause import PauseController
from api_chain_runner.resolver import ReferenceResolver
from api_chain_runner.store import ResponseStore

# A plain number written as text, such as 10, -3.5 or .8 (not 007x, inf or nan).
_NUMBER_TEXT = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")


IST = timezone(timedelta(hours=5, minutes=30))


def _load_env_file(env_path: str) -> None:
    """Load key=value pairs from a .env file into os.environ.

    Skips blank lines and comments. Strips quotes. Does not override
    existing environment variables.
    """
    if not os.path.isfile(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
                value = value[1:-1]
            if key and key not in os.environ:
                os.environ[key] = value


def _substitute_env_vars(obj):
    """Recursively substitute ``${ENV:VAR_NAME}`` placeholders."""
    if isinstance(obj, dict):
        return {k: _substitute_env_vars(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_substitute_env_vars(item) for item in obj]
    if isinstance(obj, str):
        def _replace(match):
            return os.environ.get(match.group(1), match.group(0))
        return re.sub(r"\$\{ENV:([^}]+)\}", _replace, obj)
    return obj


class ChainRunner:
    """Top-level orchestrator that loads a chain configuration and executes
    steps in order.

    Parameters
    ----------
    config_path:
        Path to a YAML file describing the chain of API steps.
    """

    def __init__(self, config_path: str, env_file: str | None = None) -> None:
        self.config_path = config_path

        # Auto-load .env files (config dir → parent dir → cwd → explicit)
        config_dir = str(Path(config_path).resolve().parent)
        _load_env_file(os.path.join(config_dir, ".env"))
        _load_env_file(os.path.join(config_dir, "..", ".env"))
        _load_env_file(".env")
        if env_file:
            _load_env_file(env_file)

        # Core components
        self.store = ResponseStore()
        self.resolver = ReferenceResolver(self.store)
        self.generator = UniqueDataGenerator()
        self.pause_controller = PauseController()

        # Derive default output path from config filename
        config_stem = Path(config_path).stem
        output_path = f"{config_stem}_results.csv"
        self.logger = ResultLogger(output_path)

        self.executor = StepExecutor(
            resolver=self.resolver,
            generator=self.generator,
            store=self.store,
            logger=self.logger,
            pause_controller=self.pause_controller,
        )

        # Load and validate the chain
        self.steps = self.load_chain(config_path)

        # Pre-seed store with top-level variables (accessible as ${vars.key})
        self._load_variables(config_path)

    def load_chain(self, config_path: str) -> list[StepDefinition]:
        """Parse a YAML config file into a list of validated step definitions.

        Args:
            config_path: Path to the YAML configuration file.

        Returns:
            A list of :class:`StepDefinition` objects.

        Raises:
            ConfigurationError: If the file cannot be read, is not valid YAML,
                or contains invalid step definitions.
        """
        try:
            with open(config_path, "r", encoding="utf-8") as fh:
                raw = yaml.safe_load(fh)
        except FileNotFoundError as exc:
            raise ConfigurationError(
                f"Configuration file not found: {config_path}"
            ) from exc
        except yaml.YAMLError as exc:
            raise ConfigurationError(
                f"Invalid YAML in configuration file: {exc}"
            ) from exc

        # Substitute ${ENV:VAR_NAME} placeholders
        raw = _substitute_env_vars(raw)

        if not isinstance(raw, dict) or "chain" not in raw:
            raise ConfigurationError(
                "Configuration must contain a top-level 'chain' key."
            )

        chain_list = raw["chain"]
        if not isinstance(chain_list, list) or len(chain_list) == 0:
            raise ConfigurationError(
                "'chain' must be a non-empty list of step definitions."
            )

        steps: list[StepDefinition] = []
        for idx, entry in enumerate(chain_list):
            if not isinstance(entry, dict):
                raise ConfigurationError(
                    f"Step at index {idx} must be a mapping, got {type(entry).__name__}."
                )

            # name is always required
            if "name" not in entry:
                raise ConfigurationError(
                    f"Step at index {idx} is missing required field 'name'."
                )

            # Parse retry config
            retry = self._parse_retry(entry)

            # Parse condition config if present (single dict or list of dicts)
            condition = None
            if "condition" in entry:
                c = entry["condition"]
                if isinstance(c, dict):
                    c_list = [c]
                elif isinstance(c, list):
                    c_list = c
                else:
                    raise ConfigurationError(
                        f"Step '{entry['name']}': 'condition' must be a mapping or list of mappings."
                    )
                conditions = []
                for ci in c_list:
                    if not isinstance(ci, dict):
                        raise ConfigurationError(
                            f"Step '{entry['name']}': each condition must be a mapping."
                        )
                    for req_field in ("step", "key_path", "expected_value"):
                        if req_field not in ci:
                            raise ConfigurationError(
                                f"Step '{entry['name']}': condition missing required field '{req_field}'."
                            )
                    operator = str(ci.get("operator", "equals")).strip().lower()
                    if operator not in VALID_CONDITION_OPERATORS:
                        raise ConfigurationError(
                            f"Step '{entry['name']}': invalid condition operator '{operator}'. "
                            f"Must be one of {sorted(VALID_CONDITION_OPERATORS)}."
                        )
                    conditions.append(ConditionConfig(
                        step=ci["step"],
                        key_path=ci["key_path"],
                        expected_value=str(ci["expected_value"]),
                        operator=operator,
                    ))
                condition = conditions

            # Handle manual steps (no url/method required)
            if entry.get("manual", False):
                step = StepDefinition(
                    name=entry["name"],
                    url="",
                    method="",
                    headers={},
                    manual=True,
                    instruction=entry.get("instruction", ""),
                    inputs=normalize_manual_inputs(entry.get("inputs"), entry["name"]),
                    print_ref=entry.get("print_ref"),
                    condition=condition,
                    delay=int(entry.get("delay", 0)),
                    continue_on_error=entry.get("continue_on_error", True),
                    retry=retry,
                    eval_keys=entry.get("eval_keys"),
                    eval_condition=entry.get("eval_condition"),
                    success_message=entry.get("success_message"),
                    failure_message=entry.get("failure_message"),
                )
                steps.append(step)
                continue

            # Handle browser steps (Playwright)
            if str(entry.get("type") or "").strip().lower() == "browser" or entry.get("browser") is True:
                step = StepDefinition(
                    name=entry["name"],
                    url=str(entry.get("url") or ""),
                    method="BROWSER",
                    headers={},
                    browser=True,
                    browser_actions=normalize_browser_actions(entry.get("actions"), entry["name"]),
                    browser_extract=normalize_browser_extract(entry.get("extract"), entry["name"]),
                    browser_headless=entry.get("headless", True) is not False,
                    browser_storage_state=entry.get("storage_state"),
                    fallback_to_manual=bool(entry.get("fallback_to_manual", False)),
                    instruction=entry.get("instruction") or f"Complete browser step '{entry['name']}' manually and continue.",
                    inputs=normalize_manual_inputs(entry.get("inputs"), entry["name"]) if entry.get("inputs") else None,
                    print_ref=entry.get("print_ref"),
                    condition=condition,
                    delay=int(entry.get("delay", 0)),
                    continue_on_error=entry.get("continue_on_error", True),
                    retry=retry,
                    timeout=float(entry.get("timeout", 30)),
                    eval_keys=entry.get("eval_keys"),
                    eval_condition=entry.get("eval_condition"),
                    success_message=entry.get("success_message"),
                    failure_message=entry.get("failure_message"),
                )
                steps.append(step)
                continue

            if "inputs" in entry:
                raise ConfigurationError(
                    f"Step '{entry['name']}': 'inputs' is only supported on manual steps."
                )

            # Check required fields for API steps
            for required in ("url", "method"):
                if required not in entry:
                    raise ConfigurationError(
                        f"Step at index {idx} is missing required field '{required}'."
                    )

            # Parse polling config if present
            polling = None
            if "polling" in entry:
                p = entry["polling"]
                if not isinstance(p, dict):
                    raise ConfigurationError(
                        f"Step '{entry['name']}': 'polling' must be a mapping."
                    )
                if "interval" not in p:
                    raise ConfigurationError(
                        f"Step '{entry['name']}': polling missing required field 'interval'."
                    )

                # key_path and expected_values are optional — if omitted, polls until 2xx
                key_path = p.get("key_path")
                ev = None
                if key_path is not None:
                    if "expected_values" not in p:
                        raise ConfigurationError(
                            f"Step '{entry['name']}': polling with 'key_path' requires 'expected_values'."
                        )
                    ev = p["expected_values"]
                    if isinstance(ev, str):
                        ev = [ev]
                    ev = [str(v) for v in ev]

                polling = PollingConfig(
                    interval=int(p["interval"]),
                    max_timeout=p.get("max_timeout", 120),
                    key_path=key_path,
                    expected_values=ev,
                )

            step = StepDefinition(
                name=entry["name"],
                url=entry["url"],
                method=entry["method"],
                headers=entry.get("headers", {}),
                payload=entry.get("payload"),
                files=entry.get("files"),
                body_type=entry.get("body_type"),
                auth=entry.get("auth"),
                unique_fields=entry.get("unique_fields"),
                extract=entry.get("extract"),
                polling=polling,
                delay=int(entry.get("delay", 0)),
                print_keys=entry.get("print_keys"),
                condition=condition,
                continue_on_error=entry.get("continue_on_error", True),
                retry=retry,
                eval_keys=entry.get("eval_keys"),
                eval_condition=entry.get("eval_condition"),
                success_message=entry.get("success_message"),
                failure_message=entry.get("failure_message"),
            )
            steps.append(step)

        # Validate individual steps and cross-step uniqueness
        validate_steps(steps)

        return steps

    @staticmethod
    def _parse_retry(entry: dict):
        """Parse retry config from a step entry."""
        from api_chain_runner.models import RetryConfig
        r = entry.get("retry")
        if r is None:
            return None  # use default (auto-retry on timeout/connection)
        if r is False:
            return False  # explicitly disabled
        if isinstance(r, dict):
            return RetryConfig(
                max_attempts=int(r.get("max_attempts", 3)),
                delay=int(r.get("delay", 5)),
                retry_on=r.get("on", r.get("retry_on", ["timeout", "connection"])),
            )
        return None

    def _load_variables(self, config_path: str) -> None:
        """Load top-level 'variables' from YAML and pre-seed the store as 'vars'.

        This allows referencing variables in steps as ``${vars.my_token}``.
        """
        with open(config_path, "r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh)
        raw = _substitute_env_vars(raw)
        variables = raw.get("variables")
        if variables and isinstance(variables, dict):
            self.store.save("vars", variables)

    @staticmethod
    def _as_number(value):
        """The value as a float when it is a real number or a string that is plainly one ("9.5"); otherwise None."""
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str) and _NUMBER_TEXT.match(value.strip()):
            return float(value)
        return None

    @staticmethod
    def _text_of(value):
        """The text a number, string or boolean is searched as (booleans as true / false); None for anything else."""
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, (str, int, float)):
            return str(value)
        return None

    @staticmethod
    def _same_value(actual, expected) -> bool:
        """``equals``: text for strings, the same number for numbers (1.0 equals 1), any letter case for true / false."""
        if isinstance(actual, bool):
            return str(expected).strip().lower() == str(actual).lower()
        if str(actual) == str(expected):
            return True
        if isinstance(actual, (int, float)):
            wanted = ChainRunner._as_number(expected)
            return wanted is not None and float(actual) == wanted
        return False

    @staticmethod
    def _contains(actual, expected):
        """True / False, or None when there is nothing to search (null, an object with no text)."""
        if isinstance(actual, (list, tuple)):
            return any(ChainRunner._same_value(item, expected) for item in actual)
        if isinstance(actual, dict):
            return expected in actual
        text = ChainRunner._text_of(actual)
        if text is None:
            return None
        if isinstance(actual, bool):
            return str(expected).strip().lower() in text
        return str(expected) in text

    @staticmethod
    def condition_matches(actual, condition: ConditionConfig) -> bool:
        """Return whether an extracted value satisfies a configured condition.

        Text, numbers and true / false all work with every operator: ``equals`` and ``contains`` look at the
        value as text (numbers also match when they are the same number), and ``>`` ``<`` compare numbers as
        numbers, text that is plainly a number as a number, and other text alphabetically.
        """
        operator = condition.operator or "equals"
        expected = condition.expected_value

        if operator == "equals":
            return ChainRunner._same_value(actual, expected)
        if operator == "not_equals":
            return not ChainRunner._same_value(actual, expected)
        if operator in {"contains", "not_contains"}:
            found = ChainRunner._contains(actual, expected)
            if found is None:
                return operator == "not_contains"
            return found if operator == "contains" else not found
        if operator == "is_null":
            return actual is None
        if operator == "is_not_null":
            return actual is not None
        if operator in {"starts_with", "ends_with"}:
            text = ChainRunner._text_of(actual)
            if text is None:
                return False
            wanted = str(expected)
            if isinstance(actual, bool):
                text, wanted = text, wanted.strip().lower()
            return (text.startswith if operator == "starts_with" else text.endswith)(wanted)

        try:
            if isinstance(actual, bool):
                comparable_expected = str(expected).lower() == "true"
            elif isinstance(actual, (int, float)):
                comparable_expected = float(expected)
            elif isinstance(actual, str):
                actual_number, expected_number = ChainRunner._as_number(actual), ChainRunner._as_number(expected)
                if actual_number is not None and expected_number is not None:
                    actual, comparable_expected = actual_number, expected_number
                else:
                    comparable_expected = str(expected)
            else:
                comparable_expected = str(expected)
            if operator == "greater_than":
                return actual > comparable_expected
            if operator == "greater_than_or_equal":
                return actual >= comparable_expected
            if operator == "less_than":
                return actual < comparable_expected
            if operator == "less_than_or_equal":
                return actual <= comparable_expected
        except (TypeError, ValueError):
            return False

        return False

    # One manual prompt at a time when several runs share a terminal (test cases in parallel).
    _prompt_lock = threading.RLock()

    def run(
        self,
        *,
        interactive: bool = True,
        start_idx: int = 0,
        selected: set[int] | None = None,
        finalize: bool = True,
    ) -> ChainResult:
        """Execute all steps in the chain sequentially.

        ``interactive=False`` skips the keyboard pause listener (for runs that share a
        terminal), ``start_idx`` skips steps already done by a shared setup, ``selected``
        limits the run to those step indexes, and ``finalize=False`` leaves writing the
        results file to the caller.

        For each step, the executor resolves references, generates unique
        data, makes the HTTP call, stores the response, and logs the result.

        If a step fails and its ``continue_on_error`` flag is ``False``,
        the chain aborts immediately.  :class:`ReferenceError` exceptions
        are caught per-step and recorded as failures.

        Returns:
            A :class:`ChainResult` summarising pass/fail counts and
            individual step results.
        """
        results: list[StepResult] = []
        total = len(self.steps)
        chain_name = Path(self.config_path).stem

        self.interactive = interactive
        print(f"\n{'='*60}")
        print(f"  Running chain: {chain_name} ({total} steps)")
        if interactive:
            print("  Press 'p' to pause, 'r' to resume")
        print(f"{'='*60}\n")

        if interactive:
            self.pause_controller.start()

        try:
            for idx, step in enumerate(self.steps, 1):
                if idx - 1 < start_idx or (selected is not None and idx - 1 not in selected):
                    continue
                self.pause_controller.wait_if_paused()

                # Check conditions — skip step if any condition not met
                if step.condition:
                    skip = False
                    for cond in step.condition:
                        if self.store.has(cond.step):
                            stored = self.store.get_raw(cond.step)
                            actual = StepExecutor._get_nested(stored, cond.key_path)
                            if not self.condition_matches(actual, cond):
                                print(f"[{idx}/{total}] ⏭ {step.name} — skipped (condition not met: "
                                      f"{cond.key_path}='{actual}', {cond.operator} '{cond.expected_value}')")
                                skip = True
                                break
                        else:
                            print(f"[{idx}/{total}] ⏭ {step.name} — skipped (step '{cond.step}' not found)")
                            skip = True
                            break
                    if skip:
                        continue

                # Handle manual steps
                if step.manual:
                    result = self._handle_manual_step(idx, total, step)
                    results.append(result)
                    continue

                # Handle browser steps (Playwright)
                if step.browser:
                    from api_chain_runner.browser import execute_browser_step
                    print(f"[{idx}/{total}] 🌐 {step.name} running in browser....")
                    if step.delay > 0:
                        self._interruptible_sleep(step.delay)
                    try:
                        result = execute_browser_step(step, self.executor.resolver, self.store, on_ask=self._ask_value)
                    except ReferenceError as exc:
                        result = StepResult(
                            step_name=step.name, status_code=-1, response_body="",
                            duration_ms=0.0, success=False, error=str(exc),
                        )
                    body = result.response_body
                    self.logger.log(
                        LogEntry(
                            timestamp=datetime.now(IST).isoformat(),
                            step_name=step.name,
                            method="BROWSER",
                            url=(body.get("url") if isinstance(body, dict) else None) or step.url,
                            request_headers="{}",
                            request_body="",
                            status_code=result.status_code,
                            response_body=json.dumps(body, default=str) if isinstance(body, dict) else str(body),
                            duration_ms=result.duration_ms,
                            error=result.error,
                        )
                    )
                    if not result.success and step.fallback_to_manual:
                        print(f"         ⚠️ Browser step failed ({result.error}) — falling back to manual step.")
                        result = self._handle_manual_step(idx, total, step)
                    elif result.success:
                        print(f"         ✅ Browser step passed ({result.duration_ms:.0f}ms)")
                    else:
                        print(f"         ❌ Browser step failed ({result.duration_ms:.0f}ms) — {result.error}")
                    results.append(result)
                    if not result.success and not step.continue_on_error:
                        print(f"\n⛔ Stopping chain: '{step.name}' failed and continue_on_error=false.")
                        break
                    continue

                print(f"[{idx}/{total}] ▶ {step.name} running....")

                if step.delay > 0:
                    print(f"         ⏳ Waiting {step.delay}s before executing...")
                    self._interruptible_sleep(step.delay)

                try:
                    result = self.executor.execute(step)
                except ReferenceError as exc:
                    result = StepResult(
                        step_name=step.name,
                        status_code=-1,
                        response_body="",
                        duration_ms=0.0,
                        success=False,
                        error=str(exc),
                    )
                    self.logger.log(
                        LogEntry(
                            timestamp=datetime.now(IST).isoformat(),
                            step_name=step.name,
                            method=step.method,
                            url=step.url,
                            request_headers="{}",
                            request_body="",
                            status_code=-1,
                            response_body="",
                            duration_ms=0.0,
                            error=str(exc),
                        )
                    )

                if result.success:
                    print(f"         ✅ Passed — HTTP {result.status_code} ({result.duration_ms:.0f}ms)")
                else:
                    error_info = f" — {result.error}" if result.error else ""
                    print(f"         ❌ Failed — HTTP {result.status_code} ({result.duration_ms:.0f}ms){error_info}")

                if step.print_keys and isinstance(result.response_body, dict):
                    for key_path in step.print_keys:
                        value = StepExecutor._get_nested(result.response_body, key_path)
                        print(f"         📋 {key_path} = {value}")

                results.append(result)

                if not result.success and not step.continue_on_error:
                    print(f"\n⛔ Chain aborted at step '{step.name}' (continue_on_error=false)")
                    break
        finally:
            if interactive:
                self.pause_controller.stop()

        if finalize:
            self.logger.finalize()

        passed = sum(1 for r in results if r.success)
        failed = len(results) - passed

        print(f"\n{'='*60}")
        print(f"  Done: {passed} passed, {failed} failed out of {len(results)} steps")
        if finalize:
            print(f"  Results saved to: {self.logger._output_path}")
        print(f"{'='*60}\n")

        return ChainResult(
            total_steps=len(results),
            passed=passed,
            failed=failed,
            results=results,
        )

    def _interruptible_sleep(self, seconds: float) -> None:
        """Sleep for the given duration, but check for pause every 0.5s."""
        remaining = seconds
        while remaining > 0:
            self.pause_controller.wait_if_paused()
            chunk = min(0.5, remaining)
            time.sleep(chunk)
            remaining -= chunk

    _TEXT_REF = re.compile(r"\$\{([^}]+)\}")

    def resolve_text(self, text: str) -> tuple[str, list[str]]:
        """Fill ``${step.key}`` references inside free text (e.g. a manual step's instruction).

        Unlike request fields, a reference that cannot be resolved (the step has not run,
        or the key is missing) is left as written instead of raising, because the person
        reading the instruction still needs to see the rest. Returns the text and the
        references that stayed unresolved.
        """
        unresolved: list[str] = []

        def fill(match: re.Match) -> str:
            try:
                value = self.resolver.resolve(match.group(0))
            except (ReferenceError, KeyError, ValueError):
                unresolved.append(match.group(1))
                return match.group(0)
            if isinstance(value, (dict, list)):
                return json.dumps(value, ensure_ascii=False)
            return str(value)

        return self._TEXT_REF.sub(fill, text or ""), unresolved

    def _prompt_manual_inputs(self, step: StepDefinition) -> dict:
        """Ask for each of a manual step's inputs. Later steps read them as ``${step.key}``."""
        import getpass
        values: dict = {}
        for spec in step.inputs or []:
            hint = f" [{spec['default']}]" if spec["default"] and not spec["secret"] else ""
            prompt = f"         ✏️  {spec['label']}{hint}: "
            while True:
                raw = getpass.getpass(prompt) if spec["secret"] else input(prompt)
                value = raw if spec["secret"] else raw.strip()
                if value == "":
                    value = spec["default"]
                if value == "" and spec["required"]:
                    print("            A value is required.")
                    continue
                values[spec["key"]] = value
                break
        return values

    def _ask_value(self, spec: dict) -> str:
        """Ask in the terminal for a value a browser step needs (e.g. an OTP)."""
        import getpass
        interactive = getattr(self, "interactive", True)
        # One prompt at a time when several runs share the terminal.
        with contextlib.nullcontext() if interactive else ChainRunner._prompt_lock:
            if interactive:
                self.pause_controller.stop()
            try:
                prompt = f"         ✏  {spec['label']}: "
                while True:
                    value = getpass.getpass(prompt) if spec["secret"] else input(prompt).strip()
                    if value:
                        return value
                    print("            A value is required.")
            finally:
                if interactive:
                    self.pause_controller = PauseController()
                    self.pause_controller.start()
                    self.executor.pause_controller = self.pause_controller

    def _handle_manual_step(self, idx: int, total: int, step: StepDefinition) -> StepResult:
        """Display instruction and wait for user to press Enter."""
        if getattr(self, "interactive", True):
            return self._handle_manual_step_unlocked(idx, total, step)
        # Several runs share this terminal: show and answer one manual step at a time.
        with ChainRunner._prompt_lock:
            return self._handle_manual_step_unlocked(idx, total, step)

    def _handle_manual_step_unlocked(self, idx: int, total: int, step: StepDefinition) -> StepResult:
        interactive = getattr(self, "interactive", True)
        # Temporarily stop the keyboard listener so input() works cleanly
        if interactive:
            self.pause_controller.stop()

        print(f"[{idx}/{total}] ▶ {step.name}")
        print(f"         ┌{'─'*50}┐")
        print(f"         │  📋 MANUAL STEP{' '*35}│")
        print(f"         │{' '*51}│")
        if step.instruction:
            instruction, unresolved = self.resolve_text(step.instruction)

            def emit(line: str) -> None:
                # Wrap at word boundaries; a long link stays whole (and may poke out of the box)
                # so it can still be copied intact.
                for part in (textwrap.wrap(line, 49, break_long_words=False, break_on_hyphens=False) or [""]):
                    if len(part) > 49:
                        print(f"         │  {part}")
                    else:
                        print(f"         │  {part.ljust(49)}│")

            for line in instruction.strip().splitlines():
                emit(line)
            if unresolved:
                emit("(not filled in yet: " + ", ".join(unresolved) + ")")
        print(f"         │{' '*51}│")
        print(f"         └{'─'*50}┘")

        # Print references from previous steps if specified
        if step.print_ref:
            for ref in step.print_ref:
                parts = ref.split(".", 1)
                if len(parts) == 2 and self.store.has(parts[0]):
                    stored = self.store.get_raw(parts[0])
                    value = StepExecutor._get_nested(stored, parts[1])
                    print(f"         📋 {ref} = {value}")

        print("         ⏳ Waiting for you to complete the task...")
        if step.inputs:
            self.store.save(step.name, self._prompt_manual_inputs(step))
        else:
            input("         Press Enter to continue ▶ ")

        # Restart the keyboard listener
        if interactive:
            self.pause_controller = PauseController()
            self.pause_controller.start()
            self.executor.pause_controller = self.pause_controller

        print("         ✅ Manual step completed")

        # Log the manual step
        self.logger.log(
            LogEntry(
                timestamp=datetime.now(IST).isoformat(),
                step_name=step.name,
                method="MANUAL",
                url="",
                request_headers="{}",
                request_body="",
                status_code=0,
                response_body="MANUAL — completed by user",
                duration_ms=0.0,
            )
        )

        return StepResult(
            step_name=step.name,
            status_code=0,
            response_body="MANUAL — completed by user",
            duration_ms=0.0,
            success=True,
        )
