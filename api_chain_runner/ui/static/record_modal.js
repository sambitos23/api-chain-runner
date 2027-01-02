/* record_modal.js — Frontend "Record Browser" modal for Dashboard and Flow pages */
(function () {

    function ensureModal() {
        let el = document.getElementById("record-browser-modal");
        if (el) return el;
        el = document.createElement("div");
        el.id = "record-browser-modal";
        el.className = "modal-overlay hidden";
        el.setAttribute("role", "dialog");
        el.setAttribute("aria-modal", "true");
        el.innerHTML = `
            <div class="modal-panel" style="max-width:520px">
                <div class="modal-header">
                    <h3>Record Browser Flow</h3>
                    <button type="button" class="btn-icon-only" id="rb-close" aria-label="Close"><svg class="icon"><use href="#i-x"/></svg></button>
                </div>
                <div class="modal-body">
                    <p style="font-size:0.82rem;color:var(--text-secondary);margin-bottom:0.85rem">
                        Opens a Chromium recorder window. Click &amp; fill through your flow, then <b>close the browser window</b> to save it as a YAML <code>browser</code> step.
                    </p>
                    <label class="form-label" for="rb-url">Starting URL</label>
                    <input type="url" class="form-input" id="rb-url" placeholder="https://internal-dashboard.example.com" autocomplete="off">
                    <label class="form-label" for="rb-name" style="margin-top:0.7rem">Step Name</label>
                    <input type="text" class="form-input" id="rb-name" value="browser_step" maxlength="80" autocomplete="off">
                    <div id="rb-new-flow-fields">
                        <label class="form-label" for="rb-flow-name" style="margin-top:0.7rem">Save as Flow Name</label>
                        <input type="text" class="form-input" id="rb-flow-name" value="recorded_flow" maxlength="80" autocomplete="off">
                    </div>
                    <label class="form-label" for="rb-state" style="margin-top:0.7rem">Session State File (optional)</label>
                    <input type="text" class="form-input" id="rb-state" placeholder=".auth/dashboard.json" autocomplete="off">
                    <div id="rb-status" class="create-status" style="margin-top:0.75rem"></div>
                </div>
                <div class="modal-footer">
                    <button type="button" class="btn btn-ghost" id="rb-cancel">Cancel</button>
                    <button type="button" class="btn btn-primary" id="rb-start">
                        <svg class="icon icon-sm"><use href="#i-play"/></svg> Start Recording
                    </button>
                </div>
            </div>`;
        document.body.appendChild(el);
        return el;
    }

    // position: index the step is inserted at in the open flow (null appends).
    function openRecorder({ position = null, name: stepName = "" } = {}) {
        const modal = ensureModal();
        modal.querySelector("#rb-name").value = stepName || "browser_step";
        const isFlowPage = typeof FLOW_PATH !== "undefined" && FLOW_PATH;
        modal.querySelector("#rb-new-flow-fields").classList.toggle("hidden", !!isFlowPage);
        const status = modal.querySelector("#rb-status");
        status.textContent = "";
        status.className = "create-status";
        const startBtn = modal.querySelector("#rb-start");
        startBtn.disabled = false;
        startBtn.innerHTML = '<svg class="icon icon-sm"><use href="#i-play"/></svg> Start Recording';
        status.style.whiteSpace = "pre-line";
        modal.classList.remove("hidden");
        modal.querySelector("#rb-url").focus();

        const close = () => modal.classList.add("hidden");
        modal.querySelector("#rb-close").onclick = close;
        modal.querySelector("#rb-cancel").onclick = close;
        modal.onclick = (e) => { if (e.target === modal && !startBtn.disabled) close(); };

        startBtn.onclick = async () => {
            const url = modal.querySelector("#rb-url").value.trim();
            const name = modal.querySelector("#rb-name").value.trim() || "browser_step";
            const storage_state = modal.querySelector("#rb-state").value.trim();
            const new_flow_name = modal.querySelector("#rb-flow-name").value.trim() || "recorded_flow";
            if (!url) { modal.querySelector("#rb-url").focus(); return; }

            startBtn.disabled = true;
            status.className = "create-status";
            status.textContent = "Recorder open — perform your clicks/fills, then close the browser window to save…";
            try {
                const payload = isFlowPage
                    ? { url, name, flow_path: FLOW_PATH, storage_state, position }
                    : { url, name, new_flow_name, storage_state };
                const res = await fetch("/api/browser/record", {
                    method: "POST",
                    headers: { "Content-Type": "application/json", "X-ACR-Request": "1" },
                    body: JSON.stringify(payload),
                });
                const out = await res.json().catch(() => ({}));
                if (!res.ok) throw new Error(out.error || `Recording failed (${res.status})`);
                status.className = "create-status success";
                const notes = out.notes || [];
                status.textContent = [`Saved to ${out.path}`, ...notes].join("\n");
                const open = () => {
                    if (isFlowPage) window.location.reload();
                    else window.location.href = "/flow/" + out.path.split("/").map(encodeURIComponent).join("/");
                };
                if (!notes.length) { setTimeout(open, 400); return; }
                // Notes need reading, so wait for a click instead of moving on.
                startBtn.textContent = "Open flow";
                startBtn.disabled = false;
                startBtn.onclick = open;
            } catch (err) {
                status.className = "create-status error";
                status.textContent = err.message;
                startBtn.disabled = false;
            }
        };
    }

    window.ACRRecorder = { open: openRecorder };
    // The dashboard has its own button; on a flow page the Add Step drawer opens the recorder.
    document.getElementById("record-browser-btn")?.addEventListener("click", () => openRecorder());
})();
