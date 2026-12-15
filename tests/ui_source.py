"""The flow page's JavaScript is flow.js plus the shared manual-step overlay (manual_overlay.js)."""
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "api_chain_runner/ui/static"


def flow_js_text() -> str:
    """flow.js followed by manual_overlay.js (the manual card, value viewer and tooltips live in the latter)."""
    return (STATIC / "flow.js").read_text(encoding="utf-8") + "\n" + (STATIC / "manual_overlay.js").read_text(encoding="utf-8")
