"""Playwright-backed browser step executor for API Chain Runner.

Playwright is installed with the package; Chromium is downloaded on first use.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from typing import Any

from api_chain_runner.models import StepDefinition, StepResult
from api_chain_runner.pause import RunStopped


class BrowserDependencyError(RuntimeError):
    """Raised when Playwright is not installed."""


def _import_playwright():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise BrowserDependencyError(
            "Playwright is required for browser steps. "
            "Install it with: pip install playwright && python -m playwright install chromium"
        ) from exc
    return sync_playwright


def restrict_permissions(path: str) -> None:
    """Login-state files hold session cookies: make them readable by their owner only."""
    if os.path.isfile(path):
        os.chmod(path, 0o600)


def _check_env(value: Any) -> None:
    """A ``${ENV:X}`` still present after loading means X is not set."""
    missing = sorted(set(re.findall(r"\$\{ENV:([^}]+)\}", str(value))))
    if missing:
        raise ValueError(f"Environment variable not set: {', '.join(missing)}")


def summarize_error(error: str | None) -> str:
    """A short reason for people: Playwright errors carry a call log that runs to dozens of lines."""
    lines = (error or "").strip().splitlines()
    if not lines:
        return "unknown error"
    summary = lines[0].strip()[:200]
    target = re.search(r"waiting for (locator\(.*\))", error)
    if target:
        summary += f" Target: {target.group(1)[:160]}."
    if "intercepts pointer events" in error:
        summary += " Another element on the page covers it."
    return summary


_VERBS = {
    "goto": "Open", "click": "Click", "dblclick": "Double click", "fill": "Type into", "select": "Choose in",
    "press": "Press key in", "check": "Tick", "uncheck": "Untick", "wait_for": "Wait for", "screenshot": "Screenshot",
    "expect_visible": "Assert visible", "expect_checked": "Assert ticked", "expect_text": "Assert text of",
    "expect_value": "Assert value of", "ask": "Ask you, then type into",
    "open_tab": "Open new tab", "switch_tab": "Switch to tab", "close_tab": "Close tab",
    "upload": "Upload file to", "download": "Download via",
}


def describe_action(action: dict) -> str:
    """A readable label such as ``Click link "About"``. Typed values are left out: they may be secrets."""
    act, val = next(iter(action.items()))
    if isinstance(val, dict):
        target = val.get("selector") or val.get("url") or val.get("path") or val.get("url_contains") or f"{val.get('ms', 500)} ms"
    else:
        target = val
    target = str(target)
    role = re.fullmatch(r'(?:internal:)?role=(\w+)\[name="(.*)"[is]?\]', target)
    text = re.fullmatch(r'(?:internal:)?(text|label)="(.*)"[is]?', target)
    attribute = re.fullmatch(r'internal:attr=\[(\w+)="(.*)"[is]?\]', target)
    if role:
        target = f'{role.group(1)} "{role.group(2)}"'
    elif text or attribute:
        kind, name = (text or attribute).groups()
        target = f'{kind} "{name}"'
    spot = val.get("position") if isinstance(val, dict) else None
    where = f" at ({spot['x']}, {spot['y']})" if spot else ""
    return f"{_VERBS.get(act, act)} {target[:90]}{where}"


def _run_action(page: Any, action: dict, default_timeout_ms: int) -> None:
    act, val = next(iter(action.items()))
    if act == "goto":
        url = val["url"] if isinstance(val, dict) else val
        page.goto(url, wait_until="domcontentloaded", timeout=default_timeout_ms)
    elif act == "click":
        sel = val["selector"] if isinstance(val, dict) else val
        spot = val.get("position") if isinstance(val, dict) else None  # pixels from the element's top-left
        page.locator(sel).first.click(timeout=default_timeout_ms, **({"position": spot} if spot else {}))
    elif act == "dblclick":
        sel = val["selector"] if isinstance(val, dict) else val
        spot = val.get("position") if isinstance(val, dict) else None  # pixels from the element's top-left
        page.locator(sel).first.dblclick(timeout=default_timeout_ms, **({"position": spot} if spot else {}))
    elif act == "fill":
        page.locator(val["selector"]).first.fill(str(val.get("value", "")), timeout=default_timeout_ms)
    elif act == "select":
        page.locator(val["selector"]).first.select_option(str(val.get("value", "")), timeout=default_timeout_ms)
    elif act == "check":
        sel = val["selector"] if isinstance(val, dict) else val
        page.locator(sel).first.check(timeout=default_timeout_ms)
    elif act == "uncheck":
        sel = val["selector"] if isinstance(val, dict) else val
        page.locator(sel).first.uncheck(timeout=default_timeout_ms)
    elif act == "press":
        page.locator(val["selector"]).first.press(str(val.get("key", "Enter")), timeout=default_timeout_ms)
    elif act == "wait_for":
        t_ms = int(float(val.get("timeout", default_timeout_ms / 1000)) * 1000) if "timeout" in val else default_timeout_ms
        if val.get("selector"):
            page.locator(val["selector"]).first.wait_for(state=val.get("state", "visible"), timeout=t_ms)
        elif val.get("url_contains"):
            substr = str(val["url_contains"])
            page.wait_for_url(lambda u: substr in u, timeout=t_ms)
        else:
            page.wait_for_timeout(int(val.get("ms", 500)))
    elif act.startswith("expect_"):
        from playwright.sync_api import expect

        sel = val["selector"] if isinstance(val, dict) else val
        check = expect(page.locator(sel).first)
        if act == "expect_visible":
            check.to_be_visible(timeout=default_timeout_ms)
        elif act == "expect_checked":
            check.to_be_checked(timeout=default_timeout_ms)
        elif act == "expect_value":
            check.to_have_value(str(val["value"]), timeout=default_timeout_ms)
        elif "contains" in val:
            check.to_contain_text(str(val["contains"]), timeout=default_timeout_ms)
        else:
            check.to_have_text(str(val["equals"]), timeout=default_timeout_ms)
    elif act == "screenshot":
        path = val["path"] if isinstance(val, dict) else val
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        page.screenshot(path=path, full_page=True)


def _ask(page: Any, spec: dict, default_timeout_ms: int, on_ask: Any) -> str:
    """Wait for the field, get its value from the person running the flow, and type it."""
    if on_ask is None:
        raise ValueError("This run has no way to ask you for a value.")
    field = page.locator(spec["selector"]).first
    field.wait_for(state="visible", timeout=default_timeout_ms)  # ask only once the screen is there
    value = on_ask({"label": str(spec.get("label") or "Value"), "secret": bool(spec.get("secret", False))})
    try:
        field.fill("", timeout=default_timeout_ms)
        # Key by key, so OTP widgets with one box per digit move along by themselves.
        field.press_sequentially(value, delay=50, timeout=default_timeout_ms)
    except Exception as exc:
        raise RuntimeError(str(exc).replace(value, "***") if value else str(exc)) from None
    return value


class _Tabs:
    """The step's tabs and popups, numbered from 1 in the order they opened."""

    def __init__(self, context: Any, first: Any) -> None:
        self.context = context
        self.pages = [first]
        self.page = first
        if hasattr(context, "on"):
            context.on("page", self._add)

    def _add(self, page: Any) -> None:
        if page not in self.pages:
            self.pages.append(page)

    def run(self, act: str, val: Any, timeout_ms: int) -> None:
        if act == "open_tab":
            self.page = self.context.new_page()
            self._add(self.page)
            self.page.goto(val, wait_until="domcontentloaded", timeout=timeout_ms)
            return
        while len(self.pages) < val:  # a popup can take a moment to appear
            self._add(self.context.wait_for_event("page", timeout=timeout_ms))
        target = self.pages[val - 1]
        if act == "close_tab":
            if not target.is_closed():  # some popups close themselves
                target.close()
            return
        if target.is_closed():
            raise RuntimeError(f"Tab {val} is already closed.")
        self.page = target
        target.bring_to_front()
        target.wait_for_load_state("domcontentloaded", timeout=timeout_ms)

    def current(self) -> Any:
        """The tab to read from at the end: the current one, or the newest still open."""
        closed = getattr(self.page, "is_closed", lambda: False)
        if not closed():
            return self.page
        return next((p for p in reversed(self.pages) if not p.is_closed()), self.page)


def _upload(page: Any, spec: dict, timeout_ms: int) -> None:
    files = spec["file"] if isinstance(spec["file"], list) else [spec["file"]]
    for path in files:
        if not os.path.isfile(path):
            raise FileNotFoundError(f"File to upload not found: {path}")
    target = page.locator(spec["selector"]).first
    target.wait_for(state="attached", timeout=timeout_ms)  # file inputs are often hidden
    if target.evaluate("e => e.matches('input[type=file]') || e.tagName === 'LABEL'"):
        target.set_input_files(files, timeout=timeout_ms)
        return
    with page.expect_file_chooser(timeout=timeout_ms) as chooser:  # a custom "Upload" button
        target.click(timeout=timeout_ms)
    chooser.value.set_files(files)


def _download(page: Any, val: Any, timeout_ms: int) -> str:
    """Click, wait for the file and save it. Returns where it was saved."""
    spec = val if isinstance(val, dict) else {"selector": val}
    with page.expect_download(timeout=timeout_ms) as info:
        page.locator(spec["selector"]).first.click(timeout=timeout_ms)
    # The site chooses this name, so keep only its last part.
    name = os.path.basename(info.value.suggested_filename.replace("\\", "/")).lstrip(".") or "download"
    path = str(spec.get("path") or "downloads/")
    if path.endswith(("/", os.sep)) or os.path.isdir(path):
        path = os.path.join(path, name)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    info.value.save_as(path)
    return os.path.abspath(path)


def _extract_values(page: Any, extract_spec: dict[str, dict] | None, default_timeout_ms: int) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if not extract_spec:
        return out
    for key, spec in extract_spec.items():
        src = spec["from"]
        if src == "url":
            out[key] = page.url
        elif src == "title":
            out[key] = page.title()
        elif src == "text":
            out[key] = (page.locator(spec["selector"]).first.inner_text(timeout=default_timeout_ms) or "").strip()
        elif src == "value":
            out[key] = page.locator(spec["selector"]).first.input_value(timeout=default_timeout_ms)
        elif src == "attr":
            out[key] = page.locator(spec["selector"]).first.get_attribute(spec["attr"], timeout=default_timeout_ms)
    return out


def _launch_chromium(p: Any, headless: bool):
    try:
        return p.chromium.launch(headless=headless)
    except Exception as exc:
        if "Executable doesn't exist" not in str(exc):
            raise
        subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=True)
        return p.chromium.launch(headless=headless)


def execute_browser_step(
    step: StepDefinition, resolver: Any, store: Any, on_progress: Any = None, on_ask: Any = None
) -> StepResult:
    """Execute a ``browser`` step using Playwright Chromium.

    ``on_ask({"label", "secret"})`` returns the value for an ``ask`` action; the browser stays
    open while it waits. Such values are not stored or logged.
    """
    start = time.monotonic()
    resolved_actions: list[dict] = []
    asked: list[str] = []
    downloaded: dict[str, str] = {}
    # One line per thing the step does, so a failure can be pinned to one of them.
    labels = [f"Open {step.url}"] if step.url else []
    labels += [describe_action(a) for a in step.browser_actions or []]
    if step.browser_extract:
        labels.append("Read values")
    items = [{"label": label, "status": "pending"} for label in labels]
    first = 1 if step.url else 0
    total = len(step.browser_actions or [])
    for number in range(1, total + 1):  # same numbers as the action list in the drawer
        items[first + number - 1]["number"] = number
    current = -1

    def report() -> None:
        if on_progress:
            on_progress([dict(item) for item in items])

    def advance() -> None:
        nonlocal current
        if current >= 0:
            items[current]["status"] = "done"
        current += 1
        if current < len(items):
            items[current]["status"] = "running"
        report()
    timeout_ms = int((step.timeout or 30) * 1000)

    try:
        _check_env([step.url, step.browser_actions, step.browser_storage_state])
        resolved_url = resolver.resolve(step.url) if step.url else ""
        resolved_actions = resolver.resolve(step.browser_actions or [])
        resolved_state = resolver.resolve(step.browser_storage_state) if step.browser_storage_state else None
        sync_playwright = _import_playwright()
        report()
        with sync_playwright() as p:
            browser = _launch_chromium(p, step.browser_headless)
            ctx_kwargs: dict[str, Any] = {}
            if resolved_state and os.path.isfile(resolved_state):
                ctx_kwargs["storage_state"] = resolved_state
            context = browser.new_context(**ctx_kwargs)
            page = context.new_page()
            tabs = _Tabs(context, page)
            try:
                if resolved_url:
                    advance()
                    page.goto(resolved_url, wait_until="domcontentloaded", timeout=timeout_ms)
                for action in resolved_actions:
                    advance()
                    act, val = next(iter(action.items()))
                    if act in ("open_tab", "switch_tab", "close_tab"):
                        tabs.run(act, val, timeout_ms)
                    elif act == "upload":
                        _upload(tabs.page, val, timeout_ms)
                    elif act == "download":
                        downloaded["download_path"] = _download(tabs.page, val, timeout_ms)
                    elif act == "ask":
                        asked.append(_ask(tabs.page, val, timeout_ms, on_ask))
                    else:
                        _run_action(tabs.page, action, timeout_ms)
                if step.browser_extract:
                    advance()
                page = tabs.current()
                extracted = _extract_values(page, step.browser_extract, timeout_ms)
                final_url = page.url or resolved_url
                if resolved_state:
                    parent = os.path.dirname(resolved_state)
                    if parent:
                        os.makedirs(parent, exist_ok=True)
                    context.storage_state(path=resolved_state)
                    restrict_permissions(resolved_state)
                advance()  # everything ran: marks the last line done
            finally:
                context.close()
                browser.close()

        extracted = {**downloaded, **extracted}
        extracted["url"] = extracted.get("url") or final_url
        store.save(step.name, extracted)
        duration_ms = (time.monotonic() - start) * 1000
        return StepResult(
            step_name=step.name,
            status_code=200,
            response_body=extracted,
            duration_ms=duration_ms,
            success=True,
        )
    except RunStopped:
        raise
    except Exception as exc:
        duration_ms = (time.monotonic() - start) * 1000
        error = str(exc)
        # Playwright's call log quotes what it typed
        for typed in asked + [str((a.get("fill") or {}).get("value") or "") for a in resolved_actions]:
            if len(typed) >= 3:
                error = error.replace(typed, "***")
        if 0 <= current < len(items):
            items[current].update(status="failed", error=summarize_error(error))
            report()
            label, number = items[current]["label"], items[current].get("number")
            where = f"Action {number} of {total} ({label})" if number else label
            error = f"{where} failed: {error}"
        return StepResult(
            step_name=step.name,
            status_code=-1,
            response_body="",
            duration_ms=duration_ms,
            success=False,
            error=error,
        )
