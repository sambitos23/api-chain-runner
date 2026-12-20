"""Flow chart glass step cards, the delay countdown, and dashboard glass folder cards."""
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from api_chain_runner.pause import PauseController
from api_chain_runner.ui import server

UI = Path(__file__).resolve().parents[1] / "api_chain_runner" / "ui"
CSS = (UI / "static/style.css").read_text()
FLOW_JS = (UI / "static/flow.js").read_text()


def test_step_cards_have_no_icon_tiles_and_a_still_line():
    assert "step-glyph" not in FLOW_JS and "step-glyph" not in CSS
    # The line is drawn per gap and stops short of the next card, leaving a space after the arrowhead.
    assert ".flow-canvas::before" not in CSS
    assert ".flow-canvas > .step-arrow::before" in CSS and ".flow-canvas > .step-arrow::after" in CSS
    assert "bottom: var(--gap);" in CSS
    assert "spine-pulse" not in CSS and "animation" not in CSS.split(".flow-canvas > .step-arrow::before {", 1)[1].split("}", 1)[0]


def test_card_entrance_does_not_fade():
    # Opacity on a card's parent switches off the glass blur, which let the line show through the cards.
    rule = CSS.split(".flow-canvas > .step-node { animation:", 1)[1].split("}", 1)[0]
    assert "backwards" in rule
    keyframes = CSS.split("@keyframes step-rise", 1)[1].split("}\n", 1)[0]
    assert "opacity" not in keyframes


def test_delay_countdown_on_the_card():
    assert "function syncDelayTimer(data)" in FLOW_JS
    assert "syncDelayTimer(data);" in FLOW_JS.split("function updateStepStates(data, runId) {", 1)[1][:80]
    assert 'el.className = "step-delay-timer"' in FLOW_JS
    for rule in (".step-delay-timer {", ".step-delay-ring {", ".step-box.has-delay-timer"):
        assert rule in CSS


def test_server_publishes_seconds_left_during_a_delay():
    run_id = "delay-test"
    server._register_run(run_id)
    runner = SimpleNamespace(pause_controller=PauseController())
    seen = []
    worker = threading.Thread(target=server._wait_step_delay, args=(run_id, runner, 2, 0.6))
    worker.start()
    time.sleep(0.35)  # past the first 0.25 s chunk
    seen.append(dict(server._active_runs[run_id]["delay"]))
    worker.join(2)
    try:
        assert seen[0]["step_index"] == 2 and seen[0]["seconds"] == 0.6
        assert 0 < seen[0]["remaining"] < 0.6
        assert server._active_runs[run_id]["delay"] is None  # cleared once the wait ends
    finally:
        server._active_runs.pop(run_id, None)


def test_stop_ends_a_delay_early():
    run_id = "delay-stop-test"
    server._register_run(run_id)
    runner = SimpleNamespace(pause_controller=PauseController())
    runner.pause_controller.request_stop()
    started = time.monotonic()
    server._wait_step_delay(run_id, runner, 0, 30)
    try:
        assert time.monotonic() - started < 1
        assert server._active_runs[run_id]["delay"] is None
    finally:
        server._active_runs.pop(run_id, None)


def test_dashboard_folders_show_every_item():
    html = (UI / "templates/index.html").read_text()
    assert 'id="folder-section"' in html  # flow-search.js hides it while searching
    assert 'class="folder-card"' in html and 'class="folder-file"' in html and 'class="folder-front"' in html
    assert "{% set items = folder.children + folder.flows %}" in html
    assert "[:3]" not in html  # no cap on how many items open out
    assert "--n: {{ items | length }}" in html
    assert "folders.js" in html and (UI / "static/folders.js").is_file()
    for rule in (".folder-card:hover .folder-front", ".folder-card:focus-within .folder-file", "@keyframes folder-in"):
        assert rule in CSS
