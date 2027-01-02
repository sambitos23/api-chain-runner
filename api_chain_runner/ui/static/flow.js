/* flow.js — Vertical flow, editable drawer, run execution, response display */
(function () {
    const canvas = document.getElementById("flow-canvas");
    const runBtn = document.getElementById("run-btn");
    const pauseBtn = document.getElementById("pause-btn");
    const resumeBtn = document.getElementById("resume-btn");
    const stopBtn = document.getElementById("stop-btn");
    const runStatus = document.getElementById("run-status");
    const runBtnLabel = document.getElementById("run-btn-label");
    const clearSelectionBtn = document.getElementById("clear-selection-btn");
    const runInputsModal = document.getElementById("run-inputs-modal");
    const runInputsBody = document.getElementById("run-inputs-body");
    const runInputsTitle = document.getElementById("run-inputs-title");
    const detailOverlay = document.getElementById("step-detail");
    const detailName = document.getElementById("detail-name");
    const detailBody = document.getElementById("detail-body");
    const detailClose = document.getElementById("detail-close");
    const detailDelete = document.getElementById("detail-delete");
    const deleteConfirmModal = document.getElementById("delete-confirm-modal");
    const deleteConfirmStepName = document.getElementById("delete-confirm-step-name");
    const deleteConfirmClose = document.getElementById("delete-confirm-close");
    const deleteConfirmCancel = document.getElementById("delete-confirm-cancel");
    const deleteConfirmOk = document.getElementById("delete-confirm-ok");
    const detailSave = document.getElementById("detail-save");
    const detailSaveStatus = document.getElementById("detail-save-status");
    const responsePanel = document.getElementById("response-panel");
    const responseList = document.getElementById("response-list");
    const responseClose = document.getElementById("response-close");
    const responseDownloadCsv = document.getElementById("response-download-csv");

    const steps = CHAIN_DATA.steps;
    // The manual-step card and the value viewer are shared with the Test cases page (static/manual_overlay.js).
    const { attachFloatingTooltip, renderBoundedValue, splitLinks, hideManualOverlay } = window.ACRManual;
    const showManualOverlay = (runId, data) => window.ACRManual.showManualOverlay(runId, data, { onStop: stopRun });
    const stepBoxes = [];
    let currentStepIndex = -1;
    let isCreatingStep = false;
    const selectedSteps = new Set(); // step indexes chosen with Ctrl/Cmd+click or Ctrl/Cmd+drag
    let insertPosition = null; // index a new step will be inserted at; null appends
    let currentResponseResults = [];

    // ── Render VERTICAL flow ─────────────────────────────────
    function renderFlow() {
        canvas.innerHTML = "";
        stepBoxes.length = 0;

        steps.forEach((step, i) => {
            const node = document.createElement("div");
            node.className = "step-node";
            node.dataset.index = i;

            // Keep the original compact row: side output is attached to the
            // same row while the card, label, and arrow remain in the canvas.
            const row = document.createElement("div");
            row.className = "step-row";

            const box = document.createElement("div");
            box.className = `step-box method-${step.method.toUpperCase()}`;

            const tags = [];
            if (step.has_polling) tags.push("polling");
            if (step.has_payload) tags.push("body");
            if (step.has_files) tags.push("files");
            if (step.has_auth) tags.push("auth");
            if (step.body_type === "form" || step.body_type === "urlencoded") tags.push(step.body_type);
            if (step.has_unique_fields) tags.push("unique");
            if (step.has_condition) tags.push("cond");
            if (step.delay > 0) tags.push(`${step.delay}s`);
            if (!step.continue_on_error) tags.push("stop-on-fail");

            box.innerHTML = `
                <span class="method-badge">${esc(step.method.toUpperCase())}</span>
                <div class="step-name">${esc(step.name)}</div>
                ${tags.length ? `<div class="step-tags">${tags.map(t => `<span class="tag">${esc(t)}</span>`).join("")}</div>` : ""}
            `;
            node.style.setProperty("--i", i); // staggers the entrance animation

            row.appendChild(box);
            node.appendChild(row);

            const idx = document.createElement("div");
            idx.className = "step-index";
            idx.textContent = `Step ${i + 1}`;
            node.appendChild(idx);

            // Hovering a card reveals "Add Step" below it (insert after this
            // step); the first card also gets one above it (insert before).
            if (i === 0) node.appendChild(buildInsertButton(0, "before", step.name));
            node.appendChild(buildInsertButton(i + 1, "after", step.name));

            // Only the step card opens the detail drawer. The row, label,
            // arrow, and side output are deliberately non-interactive.
            // Ctrl/Cmd+click selects a step to run on its own; a plain click opens the drawer.
            // macOS reports Ctrl+click as a context-menu event, so handle both.
            let lastToggle = 0;
            const toggleFromEvent = (e) => {
                e.preventDefault();
                e.stopPropagation();
                const now = Date.now();
                if (now - lastToggle < 300) return;
                lastToggle = now;
                toggleStepSelection(i);
            };
            box.addEventListener("click", (e) => {
                if (!(e.ctrlKey || e.metaKey)) return;
                e.stopImmediatePropagation(); // keep the plain-click handler below from opening the drawer
                toggleFromEvent(e);
            });
            box.addEventListener("click", (e) => { e.stopPropagation(); showDetail(step, i); });
            box.addEventListener("contextmenu", (e) => { if (e.ctrlKey) toggleFromEvent(e); });
            canvas.appendChild(node);
            stepBoxes.push(box);

            // Vertical arrow between steps remains in the original canvas flow.
            if (i < steps.length - 1) {
                const arrow = document.createElement("div");
                arrow.className = "step-arrow";
                arrow.innerHTML = `<svg viewBox="0 0 20 40">
                    <line x1="10" y1="0" x2="10" y2="30" stroke-width="1.5"/>
                    <polygon points="5,30 10,40 15,30"/>
                </svg>`;
                canvas.appendChild(arrow);
            }
        });
    }

    // ── Sidebar step list: jump to a step and open its details ─
    const sidebarSteps = document.getElementById("sidebar-steps");
    const sidebarItems = [];

    function renderSidebarSteps() {
        if (!sidebarSteps) return;
        sidebarSteps.innerHTML = "";
        sidebarItems.length = 0;
        steps.forEach((step, i) => {
            const method = (step.manual ? "MANUAL" : (step.browser ? "BROWSER" : step.method || "")).toUpperCase();
            const item = document.createElement("button");
            item.type = "button";
            item.className = "nav-step";
            item.setAttribute("role", "listitem");
            item.title = step.name;
            item.innerHTML = `<span class="nav-step-index">${i + 1}</span>
                <span class="nav-step-method method-${esc(method)}">${esc(method)}</span>
                <span class="nav-step-name">${esc(step.name)}</span>`;
            item.addEventListener("click", () => openStepFromSidebar(i));
            item.title = step.manual ? `${step.name} (manual step)` : `${step.name} — click to open the request panel`;
            sidebarSteps.appendChild(item);
            sidebarItems.push(item);
        });
    }

    function openStepFromSidebar(i) {
        const box = stepBoxes[i];
        if (box) {
            box.scrollIntoView({ block: "center", behavior: "smooth" });
            box.classList.add("flash");
            setTimeout(() => box.classList.remove("flash"), 1400);
        }
        openRequestPanel(i);
    }

    function syncSidebarActive() {
        const open = (!detailOverlay.classList.contains("hidden") && !isCreatingStep) || requestOpenIndex >= 0;
        sidebarItems.forEach((item, i) => {
            const active = open && i === (requestOpenIndex >= 0 ? requestOpenIndex : currentStepIndex);
            item.classList.toggle("active", active);
            if (active) item.setAttribute("aria-current", "true"); else item.removeAttribute("aria-current");
        });
    }
    new MutationObserver(syncSidebarActive).observe(detailOverlay, { attributes: true, attributeFilter: ["class"] });

    // ── Request panel (Postman-style single request) ─────────
    const requestModal = document.getElementById("request-modal");
    const reqTitle = document.getElementById("req-title");
    const reqMethod = document.getElementById("req-method");
    const reqUrl = document.getElementById("req-url");
    const reqSend = document.getElementById("req-send");
    const reqSendLabel = document.getElementById("req-send-label");
    const reqBody = document.getElementById("req-body");
    const reqBodyNote = document.getElementById("req-body-note");
    const reqJsonState = document.getElementById("req-json-state");
    const reqNote = document.getElementById("req-note");
    const reqResolved = document.getElementById("req-resolved");
    const reqMeta = document.getElementById("req-meta");
    const reqResponse = document.getElementById("req-response");
    const rpMethodBadge = document.getElementById("rp-method-badge");
    const rpRequest = document.getElementById("rp-request");
    const rpSplit = document.getElementById("rp-split");
    const rpPanes = {
        params: requestModal.querySelector('[data-pane="params"]'),
        headers: requestModal.querySelector('[data-pane="headers"]'),
    };
    let requestOpenIndex = -1;
    let bodyMode = "none";
    let formTable = null;
    let urlencTable = null;
    let paramsTable = null;
    let headersTable = null;
    let lastResponse = null;
    let isSending = false;
    let elapsedTimer = null;
    let wrapLines = true;
    let syncingUrl = false;

    function flashButton(btn, text = "Copied") {
        const label = btn.querySelector("span");
        const icon = btn.querySelector("use");
        const prevText = label.textContent;
        const prevIcon = icon.getAttribute("href");
        label.textContent = text;
        icon.setAttribute("href", "#i-check");
        btn.classList.add("is-done");
        clearTimeout(btn._flashTimer);
        btn._flashTimer = setTimeout(() => {
            label.textContent = prevText;
            icon.setAttribute("href", prevIcon);
            btn.classList.remove("is-done");
        }, 1400);
    }

    async function copyText(text) {
        try {
            await navigator.clipboard.writeText(text);
            return true;
        } catch (e) {
            const ta = document.createElement("textarea");
            ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
            document.body.appendChild(ta); ta.select();
            let ok = false;
            try { ok = document.execCommand("copy"); } catch (err) { ok = false; }
            ta.remove();
            return ok;
        }
    }

    function safeDecodeParam(text) {
        try { return decodeURIComponent(text.replace(/\+/g, " ")); } catch (e) { return text; }
    }

    function encodeParam(text) {
        // Keep ${...} references readable instead of percent-encoding them.
        return encodeURIComponent(text).replace(/%24/g, "$").replace(/%7B/g, "{").replace(/%7D/g, "}");
    }

    function parseUrlParams(url) {
        const q = url.indexOf("?");
        if (q < 0) return [];
        return url.slice(q + 1).split("#")[0].split("&").filter(Boolean).map(part => {
            const eq = part.indexOf("=");
            return {
                key: safeDecodeParam(eq < 0 ? part : part.slice(0, eq)),
                value: eq < 0 ? "" : safeDecodeParam(part.slice(eq + 1)),
                enabled: true,
            };
        });
    }

    function urlWithParams(url, rows) {
        const hashAt = url.indexOf("#");
        const fragment = hashAt >= 0 ? url.slice(hashAt) : "";
        const noFragment = hashAt >= 0 ? url.slice(0, hashAt) : url;
        const base = noFragment.split("?")[0];
        const query = rows.filter(r => r.key !== "").map(r => `${encodeParam(r.key)}=${encodeParam(r.value)}`).join("&");
        return base + (query ? "?" + query : "") + fragment;
    }

    // Editable key/value rows with an enable checkbox (used for Params and Headers).
    function buildKvTable(rows, { keyPlaceholder, valuePlaceholder, onChange }) {
        const root = document.createElement("div");
        root.className = "rp-kv";
        root.innerHTML = `<div class="rp-kv-head"><span></span><span>Key</span><span>Value</span><span></span></div>`;
        const list = document.createElement("div");
        list.className = "rp-kv-list";
        root.appendChild(list);

        const addRow = (key = "", value = "", enabled = true) => {
            const row = document.createElement("div");
            row.className = "rp-kv-row" + (enabled ? "" : " is-off");
            const chk = document.createElement("input");
            chk.type = "checkbox"; chk.checked = enabled; chk.className = "rp-check"; chk.setAttribute("aria-label", "Include this row");
            const k = document.createElement("input");
            const v = document.createElement("input");
            [k, v].forEach(el => { el.type = "text"; el.className = "rp-kv-input"; el.autocomplete = "off"; el.spellcheck = false; });
            k.placeholder = keyPlaceholder; v.placeholder = valuePlaceholder;
            k.value = key; v.value = value;
            const del = document.createElement("button");
            del.type = "button"; del.className = "rp-icon-btn rp-kv-del"; del.setAttribute("aria-label", "Remove row"); del.title = "Remove";
            del.innerHTML = '<svg class="icon icon-sm"><use href="#i-x"/></svg>';
            chk.addEventListener("change", () => { row.classList.toggle("is-off", !chk.checked); onChange(); });
            k.addEventListener("input", onChange);
            v.addEventListener("input", onChange);
            del.addEventListener("click", () => { row.remove(); onChange(); });
            row.append(chk, k, v, del);
            list.appendChild(row);
            return row;
        };
        const add = document.createElement("button");
        add.type = "button"; add.className = "rp-add";
        add.innerHTML = '<svg class="icon icon-sm"><use href="#i-plus"/></svg><span>Add row</span>';
        add.addEventListener("click", () => { addRow().querySelector(".rp-kv-input").focus(); });
        root.appendChild(add);
        rows.forEach(r => addRow(r.key, r.value, r.enabled !== false));

        const all = () => [...list.querySelectorAll(".rp-kv-row")].map(r => {
            const [k, v] = r.querySelectorAll(".rp-kv-input");
            return { key: k.value.trim(), value: v.value, enabled: r.querySelector(".rp-check").checked };
        });
        return {
            el: root,
            rows: () => all().filter(r => r.enabled && r.key !== ""),
            // Replace the enabled rows (e.g. after the URL was edited) but keep rows the user switched off.
            replaceEnabled: (next) => {
                const off = all().filter(r => !r.enabled);
                list.innerHTML = "";
                next.forEach(r => addRow(r.key, r.value, true));
                off.forEach(r => addRow(r.key, r.value, false));
            },
        };
    }

    // Form-data rows: text or file. A file row takes a path on disk (e.g. from the YAML) or a file picked in the browser.
    function buildFormTable(rows, { onChange, allowFiles }) {
        const root = document.createElement("div");
        root.className = "rp-kv rp-form";
        root.innerHTML = `<div class="rp-kv-head rp-form-head${allowFiles ? "" : " no-type"}"><span></span><span>Key</span>${allowFiles ? "<span>Type</span>" : ""}<span>Value</span><span></span></div>`;
        const list = document.createElement("div");
        root.appendChild(list);

        const addRow = (r = {}) => {
            const row = document.createElement("div");
            const enabled = r.enabled !== false;
            row.className = "rp-kv-row rp-form-row" + (enabled ? "" : " is-off") + (allowFiles ? "" : " no-type");
            row._file = null;
            const chk = document.createElement("input");
            chk.type = "checkbox"; chk.checked = enabled; chk.className = "rp-check"; chk.setAttribute("aria-label", "Include this field");
            const key = document.createElement("input");
            key.type = "text"; key.className = "rp-kv-input"; key.placeholder = "Field name"; key.value = r.key || ""; key.autocomplete = "off"; key.spellcheck = false;
            const type = document.createElement("select");
            type.className = "rp-type"; type.setAttribute("aria-label", "Field type");
            type.innerHTML = '<option value="text">Text</option><option value="file">File</option>';
            type.value = allowFiles && r.type === "file" ? "file" : "text";
            if (!allowFiles) type.hidden = true;

            const cell = document.createElement("div");
            cell.className = "rp-form-cell";
            const text = document.createElement("input");
            text.type = "text"; text.className = "rp-kv-input"; text.autocomplete = "off"; text.spellcheck = false;
            text.value = r.value || "";
            const picker = document.createElement("input");
            picker.type = "file"; picker.hidden = true;
            const browse = document.createElement("button");
            browse.type = "button"; browse.className = "rp-btn rp-btn-sm rp-browse";
            browse.innerHTML = '<svg class="icon icon-sm"><use href="#i-plus"/></svg><span>Choose file</span>';
            const chip = document.createElement("span");
            chip.className = "rp-chipfile hidden";
            cell.append(text, browse, chip, picker);

            const del = document.createElement("button");
            del.type = "button"; del.className = "rp-icon-btn rp-kv-del"; del.setAttribute("aria-label", "Remove field"); del.title = "Remove";
            del.innerHTML = '<svg class="icon icon-sm"><use href="#i-x"/></svg>';

            const paint = () => {
                const isFile = type.value === "file";
                text.placeholder = isFile ? "Path on this machine, or choose a file" : "Value";
                browse.classList.toggle("hidden", !isFile);
                chip.classList.toggle("hidden", !(isFile && row._file));
                text.classList.toggle("hidden", isFile && !!row._file);
                if (row._file) chip.innerHTML = `<span class="rp-chipfile-name">${esc(row._file.name)}</span><span class="rp-chipfile-size">${formatSize(row._file.size)}</span><button type="button" class="rp-chipfile-x" aria-label="Remove chosen file">×</button>`;
            };
            type.addEventListener("change", () => { paint(); onChange(); });
            browse.addEventListener("click", () => picker.click());
            picker.addEventListener("change", () => { row._file = picker.files[0] || null; paint(); onChange(); });
            chip.addEventListener("click", (e) => {
                if (e.target.closest(".rp-chipfile-x")) { row._file = null; picker.value = ""; paint(); onChange(); text.focus(); }
            });
            chk.addEventListener("change", () => { row.classList.toggle("is-off", !chk.checked); onChange(); });
            key.addEventListener("input", onChange);
            text.addEventListener("input", onChange);
            del.addEventListener("click", () => { row.remove(); onChange(); });
            row.append(chk, key, type, cell, del);
            row._get = () => ({ key: key.value.trim(), type: type.value, value: text.value, file: type.value === "file" ? row._file : null, enabled: chk.checked });
            paint();
            list.appendChild(row);
            return row;
        };
        const add = document.createElement("button");
        add.type = "button"; add.className = "rp-add";
        add.innerHTML = '<svg class="icon icon-sm"><use href="#i-plus"/></svg><span>Add field</span>';
        add.addEventListener("click", () => { addRow().querySelector(".rp-kv-input").focus(); onChange(); });
        root.appendChild(add);
        rows.forEach(addRow);
        return { el: root, rows: () => [...list.children].map(r => r._get()).filter(r => r.enabled && r.key !== "") };
    }

    function updateRequestCounts() {
        document.getElementById("req-count-params").textContent = paramsTable.rows().length || "";
        document.getElementById("req-count-headers").textContent = headersTable.rows().length || "";
        const hasBody = bodyMode === "json" ? reqBody.value.trim() !== ""
            : bodyMode === "form" ? !!formTable && formTable.rows().length > 0
            : bodyMode === "urlencoded" ? !!urlencTable && urlencTable.rows().length > 0 : false;
        document.getElementById("req-dot-body").classList.toggle("on", hasBody);
    }

    function updateJsonState() {
        const text = reqBody.value.trim();
        reqJsonState.className = "rp-json-state";
        if (!text) { reqJsonState.textContent = "No body will be sent"; return; }
        try {
            JSON.parse(text);
            reqJsonState.textContent = "Valid JSON";
            reqJsonState.classList.add("ok");
        } catch (e) {
            reqJsonState.textContent = `Invalid JSON: ${e.message}`;
            reqJsonState.classList.add("bad");
        }
    }

    function setTab(group, name) {
        requestModal.querySelectorAll(`.rp-tabs[data-group="${group}"] .rp-tab`).forEach(t => t.classList.toggle("active", t.dataset.tab === name));
        if (group === "request") {
            requestModal.querySelectorAll(".rp-pane").forEach(p => p.classList.toggle("hidden", p.dataset.pane !== name));
        } else {
            renderResponse();
        }
    }
    requestModal.querySelectorAll(".rp-tab").forEach(tab => {
        tab.addEventListener("click", () => setTab(tab.closest(".rp-tabs").dataset.group, tab.dataset.tab));
    });

    function methodClass(method) { return `m-${String(method).toUpperCase()}`; }

    function paintMethod() {
        const m = reqMethod.value;
        reqMethod.className = `rp-method ${methodClass(m)}`;
        rpMethodBadge.textContent = m;
        rpMethodBadge.className = `rp-badge ${methodClass(m)}`;
    }
    reqMethod.addEventListener("change", paintMethod);

    function setBodyMode(mode) {
        bodyMode = mode;
        requestModal.querySelectorAll("#req-body-modes .rp-seg-btn").forEach(b => b.classList.toggle("active", b.dataset.mode === mode));
        requestModal.querySelectorAll(".rp-bodymode").forEach(el => el.classList.toggle("hidden", el.dataset.bodymode !== mode));
        const step = steps[requestOpenIndex] || {};
        const notes = [];
        if (mode === "form" || mode === "urlencoded") notes.push("Content-Type is set automatically for this body type, so any Content-Type header is ignored.");
        if (step.unique_fields && Object.keys(step.unique_fields).length && mode !== "none") notes.push("Unique fields (e.g. email, PAN) are regenerated on every send.");
        reqBodyNote.textContent = notes.join(" ");
        reqBodyNote.classList.toggle("hidden", !notes.length);
        if (paramsTable) updateRequestCounts();
    }
    requestModal.querySelectorAll("#req-body-modes .rp-seg-btn").forEach(b => b.addEventListener("click", () => setBodyMode(b.dataset.mode)));

    function payloadRows(payload) {
        if (!payload || typeof payload !== "object" || Array.isArray(payload)) return [];
        return Object.entries(payload).map(([key, v]) => ({
            key, type: "text",
            value: v === null || v === undefined ? "" : (typeof v === "object" ? JSON.stringify(v) : String(v)),
        }));
    }

    function openRequestPanel(i) {
        const step = steps[i];
        if (step.manual || step.browser) { showDetail(step, i); return; } // no HTTP request to send
        requestOpenIndex = i;
        lastResponse = null;
        isSending = false;
        reqTitle.textContent = step.name;
        document.getElementById("rp-step-no").textContent = `Step ${i + 1}`;
        reqMethod.value = (step.method || "GET").toUpperCase();
        reqUrl.value = step.url || "";
        paintMethod();

        paramsTable = buildKvTable(parseUrlParams(reqUrl.value), {
            keyPlaceholder: "Parameter", valuePlaceholder: "Value",
            onChange: () => {
                syncingUrl = true;
                reqUrl.value = urlWithParams(reqUrl.value, paramsTable.rows());
                syncingUrl = false;
                updateRequestCounts();
            },
        });
        const headerRows = Object.entries(step.headers || {}).map(([key, value]) => ({ key, value: String(value), enabled: true }));
        headersTable = buildKvTable(headerRows, { keyPlaceholder: "Header", valuePlaceholder: "Value", onChange: updateRequestCounts });
        rpPanes.params.replaceChildren(paramsTable.el);
        rpPanes.headers.replaceChildren(headersTable.el);

        const hasPayload = step.payload !== null && step.payload !== undefined && step.payload !== "";
        const fileRows = [];
        Object.entries(step.files || {}).forEach(([key, v]) => (Array.isArray(v) ? v : [v]).forEach(path => fileRows.push({ key, type: "file", value: String(path) })));
        reqBody.value = hasPayload ? JSON.stringify(step.payload, null, 2) : "";
        updateJsonState();
        formTable = buildFormTable([...payloadRows(step.payload), ...fileRows], { onChange: updateRequestCounts, allowFiles: true });
        urlencTable = buildFormTable(payloadRows(step.payload), { onChange: updateRequestCounts, allowFiles: false });
        requestModal.querySelector('[data-bodymode="form"]').replaceChildren(formTable.el);
        requestModal.querySelector('[data-bodymode="urlencoded"]').replaceChildren(urlencTable.el);
        setBodyMode(fileRows.length || step.body_type === "form" ? "form" : step.body_type === "urlencoded" ? "urlencoded" : hasPayload ? "json" : "none");
        const refs = /\$\{(?!ENV:|vars\.)[^}]+\}/.test(JSON.stringify([step.url, step.headers, step.payload]));
        const authNote = step.has_auth ? `This step's ${({ bearer: "Bearer token", basic: "Basic", apikey: "API key", digest: "Digest" })[step.auth.type] || ""} auth is added when you send.` : "";
        reqNote.textContent = [refs ? "Uses ${step.key} references. They resolve from the last run of this flow or earlier sends. Run the chain first, or replace them with literal values." : "", authNote].filter(Boolean).join(" ");
        reqNote.classList.toggle("hidden", !reqNote.textContent);
        reqResolved.classList.add("hidden");

        reqMeta.innerHTML = "";
        document.getElementById("req-count-resp-headers").textContent = "";
        rpRequest.style.height = "";
        setTab("request", bodyMode !== "none" && !Object.keys(step.headers || {}).length && !parseUrlParams(reqUrl.value).length ? "body" : "params");
        setTab("response", "resp-body");
        updateRequestCounts();
        requestModal.classList.remove("hidden");
        syncSidebarActive();
        reqSend.focus();
    }

    function closeRequestPanel() {
        requestModal.classList.add("hidden");
        requestOpenIndex = -1;
        clearInterval(elapsedTimer);
        syncSidebarActive();
    }

    reqUrl.addEventListener("input", () => {
        if (syncingUrl || !paramsTable) return;
        paramsTable.replaceEnabled(parseUrlParams(reqUrl.value));
        updateRequestCounts();
    });

    reqBody.addEventListener("input", () => { updateJsonState(); updateRequestCounts(); });
    reqBody.addEventListener("keydown", (e) => {
        if (e.key !== "Tab") return;
        e.preventDefault();
        const { selectionStart: s0, selectionEnd: s1 } = reqBody;
        reqBody.setRangeText("  ", s0, s1, "end");
        updateJsonState();
    });
    document.getElementById("req-beautify").addEventListener("click", () => {
        try {
            reqBody.value = JSON.stringify(JSON.parse(reqBody.value), null, 2);
            updateJsonState();
        } catch (e) { updateJsonState(); reqJsonState.classList.add("shake"); setTimeout(() => reqJsonState.classList.remove("shake"), 400); }
    });

    // JSON syntax highlighting (escaped first, so response content can never inject markup).
    function highlightJson(text) {
        const safe = esc(text);
        return safe.replace(
            /("(?:\\u[a-fA-F0-9]{4}|\\[^u]|[^\\"])*"(\s*:)?|\b(?:true|false|null)\b|-?\d+(?:\.\d*)?(?:[eE][+\-]?\d+)?)/g,
            (m) => {
                let cls = "tok-num";
                if (m.startsWith('"')) cls = /:\s*$/.test(m) ? "tok-key" : "tok-str";
                else if (m === "true" || m === "false") cls = "tok-bool";
                else if (m === "null") cls = "tok-null";
                return `<span class="${cls}">${m}</span>`;
            }
        );
    }

    function looksLikeJson(text) {
        const t = text.trim();
        return (t.startsWith("{") && t.endsWith("}")) || (t.startsWith("[") && t.endsWith("]"));
    }

    function activeResponseTab() {
        const t = requestModal.querySelector('.rp-tabs[data-group="response"] .rp-tab.active');
        return t ? t.dataset.tab : "resp-body";
    }

    function emptyState(title, hint, spinner) {
        const el = document.createElement("div");
        el.className = "rp-empty";
        el.innerHTML = `${spinner ? '<span class="rp-spinner"></span>' : '<svg class="icon icon-xl"><use href="#i-play"/></svg>'}
            <div class="rp-empty-title">${esc(title)}</div><div class="rp-empty-hint">${hint}</div>`;
        return el;
    }

    function renderResponse() {
        const tab = activeResponseTab();
        reqResponse.innerHTML = "";
        reqResponse.classList.toggle("is-wrap", wrapLines);
        requestModal.querySelector(".rp-toolbar").classList.toggle("hidden", tab !== "resp-body" || !lastResponse || lastResponse.status_code === undefined);

        if (isSending) {
            const el = emptyState("Sending request…", '<span id="rp-elapsed">0 ms</span>', true);
            reqResponse.appendChild(el);
            return;
        }
        if (!lastResponse) {
            reqResponse.appendChild(emptyState("Ready when you are", "Press <kbd class=\"rp-kbd\">Send</kbd> or <kbd class=\"rp-kbd\">Ctrl/⌘ + Enter</kbd> to run this request."));
            return;
        }
        if (lastResponse.status_code === undefined) {
            const err = document.createElement("div");
            err.className = "rp-error";
            err.innerHTML = `<strong>Couldn't send the request</strong><span>${esc(lastResponse.error || "Request failed")}</span>`;
            reqResponse.appendChild(err);
            return;
        }
        if (tab === "resp-headers") {
            const entries = Object.entries(lastResponse.response_headers || {});
            if (!entries.length) { reqResponse.appendChild(emptyState("No response headers", "")); return; }
            const table = document.createElement("div");
            table.className = "rp-headers";
            entries.forEach(([k, v]) => {
                const row = document.createElement("button");
                row.type = "button";
                row.className = "rp-headers-row";
                row.title = "Click to copy value";
                row.innerHTML = `<span class="rp-headers-key">${esc(k)}</span><span class="rp-headers-val">${esc(String(v))}</span><svg class="icon icon-sm rp-headers-copy"><use href="#i-copy"/></svg>`;
                row.addEventListener("click", async () => {
                    if (await copyText(String(v))) {
                        row.classList.add("copied");
                        setTimeout(() => row.classList.remove("copied"), 1200);
                    }
                });
                table.appendChild(row);
            });
            reqResponse.appendChild(table);
            return;
        }
        if (lastResponse.error) {
            const err = document.createElement("div");
            err.className = "rp-error";
            err.innerHTML = `<strong>Request failed</strong><span>${esc(lastResponse.error)}</span>`;
            reqResponse.appendChild(err);
        }
        const text = lastResponse.response_body || "";
        if (!text) {
            if (!lastResponse.error) reqResponse.appendChild(emptyState("No response body", ""));
            return;
        }
        const pre = document.createElement("pre");
        pre.className = "rp-code";
        if (looksLikeJson(text) && text.length < 400000) pre.innerHTML = highlightJson(text);
        else pre.textContent = text;
        reqResponse.appendChild(pre);
    }

    function formatSize(bytes) {
        if (bytes < 1024) return `${bytes} B`;
        return bytes < 1048576 ? `${(bytes / 1024).toFixed(1)} KB` : `${(bytes / 1048576).toFixed(1)} MB`;
    }

    function statusText(code) {
        const names = { 200: "OK", 201: "Created", 202: "Accepted", 204: "No Content", 301: "Moved Permanently", 302: "Found", 304: "Not Modified",
            400: "Bad Request", 401: "Unauthorized", 403: "Forbidden", 404: "Not Found", 405: "Method Not Allowed", 409: "Conflict", 422: "Unprocessable Entity",
            429: "Too Many Requests", 500: "Internal Server Error", 502: "Bad Gateway", 503: "Service Unavailable", 504: "Gateway Timeout" };
        return names[code] || "";
    }

    function currentRequestParts() {
        const headers = {};
        headersTable.rows().forEach(r => { headers[r.key] = r.value; });
        const meta = { method: reqMethod.value, url: reqUrl.value, headers, body_mode: bodyMode, body: bodyMode === "json" ? reqBody.value : "", fields: [] };
        const uploads = [];
        const table = bodyMode === "form" ? formTable : bodyMode === "urlencoded" ? urlencTable : null;
        if (table) {
            table.rows().forEach(r => {
                const field = { key: r.key, type: r.type, value: r.value };
                if (r.type === "file" && r.file) { field.upload = `file_${uploads.length}`; uploads.push(r.file); }
                meta.fields.push(field);
            });
        }
        return { meta, uploads };
    }

    function buildCurl() {
        const { meta, uploads } = currentRequestParts();
        const q = (t) => `'${String(t).replace(/'/g, "'\\''")}'`;
        const parts = [`curl -X ${meta.method} ${q(meta.url)}`];
        Object.entries(meta.headers).forEach(([k, v]) => {
            if ((meta.body_mode === "form" || meta.body_mode === "urlencoded") && k.toLowerCase() === "content-type") return;
            parts.push(`-H ${q(`${k}: ${v}`)}`);
        });
        if (meta.body_mode === "json" && meta.body.trim()) parts.push(`--data-raw ${q(meta.body)}`);
        if (meta.body_mode === "form") {
            meta.fields.forEach(f => {
                if (f.type !== "file") parts.push(`-F ${q(`${f.key}=${f.value}`)}`);
                else if (f.upload) parts.push(`-F ${q(`${f.key}=@${uploads[Number(f.upload.slice(5))].name}`)}`);
                else if (f.value) parts.push(`-F ${q(`${f.key}=@${f.value}`)}`);
            });
        }
        if (meta.body_mode === "urlencoded") meta.fields.forEach(f => parts.push(`--data-urlencode ${q(`${f.key}=${f.value}`)}`));
        return parts.join(" \\\n  ");
    }

    async function sendRequest() {
        if (requestOpenIndex < 0 || isSending) return;
        const sentAt = performance.now();
        isSending = true;
        lastResponse = null;
        reqSend.disabled = true;
        reqSend.classList.add("is-sending");
        reqSendLabel.textContent = "Sending";
        reqMeta.innerHTML = "";
        reqResolved.classList.add("hidden");
        setTab("response", "resp-body");
        clearInterval(elapsedTimer);
        elapsedTimer = setInterval(() => {
            const el = document.getElementById("rp-elapsed");
            if (el) el.textContent = `${Math.round(performance.now() - sentAt)} ms`;
        }, 60);
        const sent = currentRequestParts();
        try {
            const endpoint = `/api/flow/${FLOW_PATH}/step/${requestOpenIndex}/send`;
            let init;
            if (sent.uploads.length) {
                const fd = new FormData();
                fd.append("meta", JSON.stringify(sent.meta));
                sent.uploads.forEach((file, n) => fd.append(`file_${n}`, file, file.name));
                init = { method: "POST", headers: { "X-ACR-Request": "1" }, body: fd };
            } else {
                init = { method: "POST", headers: { "Content-Type": "application/json", "X-ACR-Request": "1" }, body: JSON.stringify(sent.meta) };
            }
            const res = await fetch(endpoint, init);
            const data = await res.json();
            if (!res.ok || (data.error && data.status_code === undefined)) {
                lastResponse = { error: data.error || "Request failed" };
                reqMeta.innerHTML = `<span class="rp-chip rp-chip-err">Error</span>`;
            } else {
                lastResponse = data;
                const cls = data.status_code > 0 ? statusClass(data.status_code) : "err";
                const label = data.status_code > 0 ? `${data.status_code} ${statusText(data.status_code)}`.trim() : "No response";
                reqMeta.innerHTML = `<span class="rp-chip rp-chip-${cls}">${esc(label)}</span>
                    <span class="rp-stat" title="Time"><svg class="icon icon-sm"><use href="#i-retry"/></svg>${Math.round(data.duration_ms)} ms</span>
                    <span class="rp-stat" title="Size">${formatSize(data.size_bytes)}</span>`;
                document.getElementById("req-count-resp-headers").textContent = Object.keys(data.response_headers || {}).length || "";
                if (data.resolved_url && data.resolved_url !== sent.meta.url) {
                    reqResolved.innerHTML = `<span>Sent to</span> <code>${esc(data.resolved_url)}</code>`;
                    reqResolved.classList.remove("hidden");
                }
            }
        } catch (err) {
            lastResponse = { error: err.message };
            reqMeta.innerHTML = `<span class="rp-chip rp-chip-err">Error</span>`;
        } finally {
            clearInterval(elapsedTimer);
            isSending = false;
            reqSend.disabled = false;
            reqSend.classList.remove("is-sending");
            reqSendLabel.textContent = "Send";
        }
        renderResponse();
    }

    reqSend.addEventListener("click", sendRequest);
    reqUrl.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); sendRequest(); } });
    requestModal.addEventListener("keydown", (e) => {
        if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); sendRequest(); }
    });
    document.getElementById("req-close").addEventListener("click", closeRequestPanel);
    document.getElementById("req-edit-step").addEventListener("click", () => {
        const i = requestOpenIndex;
        closeRequestPanel();
        if (i >= 0) showDetail(steps[i], i);
    });
    document.getElementById("req-curl").addEventListener("click", async (e) => {
        if (await copyText(buildCurl())) flashButton(e.currentTarget, "Copied");
    });
    document.getElementById("req-copy").addEventListener("click", async (e) => {
        if (lastResponse && await copyText(lastResponse.response_body || "")) flashButton(e.currentTarget, "Copied");
    });
    document.getElementById("req-wrap").addEventListener("click", (e) => {
        wrapLines = !wrapLines;
        e.currentTarget.classList.toggle("is-on", wrapLines);
        reqResponse.classList.toggle("is-wrap", wrapLines);
    });
    document.getElementById("req-wrap").classList.add("is-on");
    requestModal.addEventListener("mousedown", (e) => { if (e.target === requestModal) closeRequestPanel(); });

    // Drag the divider to give the request or the response more room.
    rpSplit.addEventListener("pointerdown", (e) => {
        e.preventDefault();
        rpSplit.setPointerCapture(e.pointerId);
        rpSplit.classList.add("dragging");
        const startY = e.clientY;
        const startH = rpRequest.getBoundingClientRect().height;
        const bodyH = document.getElementById("rp-body").getBoundingClientRect().height;
        const move = (ev) => {
            const next = Math.min(Math.max(startH + (ev.clientY - startY), 110), bodyH - 190);
            rpRequest.style.height = `${next}px`;
        };
        const up = () => {
            rpSplit.classList.remove("dragging");
            rpSplit.removeEventListener("pointermove", move);
            rpSplit.removeEventListener("pointerup", up);
        };
        rpSplit.addEventListener("pointermove", move);
        rpSplit.addEventListener("pointerup", up);
    });
    rpSplit.addEventListener("dblclick", () => { rpRequest.style.height = ""; });

    // ── Step selection (run only chosen steps) ───────────────
    function toggleStepSelection(i) {
        if (selectedSteps.has(i)) selectedSteps.delete(i); else selectedSteps.add(i);
        refreshSelectionUI();
    }

    function clearSelection() {
        selectedSteps.clear();
        refreshSelectionUI();
    }

    function refreshSelectionUI() {
        const order = [...selectedSteps].sort((a, b) => a - b);
        stepBoxes.forEach((box, i) => {
            box.classList.toggle("is-selected", selectedSteps.has(i));
            let badge = box.querySelector(".step-select-badge");
            if (selectedSteps.has(i)) {
                if (!badge) {
                    badge = document.createElement("span");
                    badge.className = "step-select-badge";
                    box.appendChild(badge);
                }
                badge.textContent = order.indexOf(i) + 1;
            } else if (badge) {
                badge.remove();
            }
        });
        updateRunLabel();
        clearSelectionBtn.classList.toggle("hidden", order.length === 0);
    }

    clearSelectionBtn.addEventListener("click", clearSelection);

    // Hold Ctrl/Cmd and drag a box over the empty canvas to add every step it touches
    // to the selection (a trackpad-friendly alternative to Ctrl/Cmd+click on each card).
    (function setupMarquee() {
        const wrap = document.querySelector(".flow-canvas-wrapper");
        if (!wrap) return;
        const SKIP = ".step-box, button, a, input, select, textarea, .side-connector, .eval-side-connector, .retry-side-connector, .insert-step-btn";
        let start = null, box = null, base = null, active = false;
        const hits = (r) => {
            const out = new Set();
            stepBoxes.forEach((b, i) => {
                const s = b.getBoundingClientRect();
                if (s.right > r.left && s.left < r.right && s.bottom > r.top && s.top < r.bottom) out.add(i);
            });
            return out;
        };
        const rectOf = (e) => ({
            left: Math.min(start.x, e.clientX), top: Math.min(start.y, e.clientY),
            right: Math.max(start.x, e.clientX), bottom: Math.max(start.y, e.clientY),
        });
        const noSelect = (e) => e.preventDefault();
        function finish() {
            if (!start) return;
            document.removeEventListener("selectstart", noSelect);
            window.removeEventListener("pointermove", move);
            window.removeEventListener("pointerup", finish);
            window.removeEventListener("pointercancel", finish);
            if (box) box.remove();
            start = box = base = null; active = false;
        }
        function move(e) {
            if (!start) return;
            if (!active) {
                if (Math.hypot(e.clientX - start.x, e.clientY - start.y) < 5) return;
                active = true;
                box = document.createElement("div");
                box.className = "select-marquee";
                document.body.appendChild(box);
                document.addEventListener("selectstart", noSelect);
            }
            const r = rectOf(e);
            box.style.left = r.left + "px"; box.style.top = r.top + "px";
            box.style.width = (r.right - r.left) + "px"; box.style.height = (r.bottom - r.top) + "px";
            const next = new Set(base);
            hits(r).forEach(i => next.add(i));
            selectedSteps.clear();
            next.forEach(i => selectedSteps.add(i));
            refreshSelectionUI();
            const sel = window.getSelection && window.getSelection();
            if (sel && sel.removeAllRanges) sel.removeAllRanges();
        }
        // macOS reports Ctrl+press as a right click; keep its menu from interrupting the drag.
        wrap.addEventListener("contextmenu", (e) => {
            if (e.ctrlKey && !e.target.closest(SKIP)) e.preventDefault();
        });
        wrap.addEventListener("pointerdown", (e) => {
            if (e.button !== 0 || !(e.ctrlKey || e.metaKey) || e.target.closest(SKIP)) return;
            // Ignore presses on the wrapper's scrollbars.
            if (e.offsetX > wrap.clientWidth || e.offsetY > wrap.clientHeight) return;
            start = { x: e.clientX, y: e.clientY };
            base = new Set(selectedSteps);
            window.addEventListener("pointermove", move);
            window.addEventListener("pointerup", finish);
            window.addEventListener("pointercancel", finish);
        });
    })();
    window.addEventListener("keydown", (e) => {
        if (e.key !== "Escape") return;
        if (!requestModal.classList.contains("hidden")) closeRequestPanel();
        else if (!runInputsModal.classList.contains("hidden")) closeRunInputs();
        else if (selectedSteps.size && detailOverlay.classList.contains("hidden")) clearSelection();
    });

    // ── Values popup for selected steps ──────────────────────
    function safeDecode(text) {
        try { return decodeURIComponent(text.replace(/\+/g, " ")); } catch (e) { return text; }
    }

    function queryFields(step) {
        const url = step.url || "";
        const q = url.indexOf("?");
        if (q < 0) return [];
        const query = url.slice(q + 1).split("#")[0];
        const fields = [];
        query.split("&").forEach((part, index) => {
            if (!part) return;
            const eq = part.indexOf("=");
            const key = safeDecode(eq < 0 ? part : part.slice(0, eq));
            const value = eq < 0 ? "" : safeDecode(part.slice(eq + 1));
            fields.push({ kind: "query", index, label: key, value, original: value });
        });
        return fields;
    }

    function payloadFields(payload) {
        const fields = [];
        const walk = (node, path) => {
            if (Array.isArray(node)) {
                node.forEach((item, i) => walk(item, path.concat(i)));
            } else if (node && typeof node === "object") {
                Object.entries(node).forEach(([k, v]) => walk(v, path.concat(k)));
            } else if (path.length) {
                const label = path.map((seg, n) => typeof seg === "number" ? `[${seg}]` : (n ? `.${seg}` : seg)).join("");
                const type = typeof node === "boolean" ? "boolean" : "text";
                const value = node === null || node === undefined ? "" : String(node);
                fields.push({ kind: "payload", path, label, value, original: value, type });
            }
        };
        walk(payload, []);
        return fields;
    }

    function fileFields(step) {
        const out = [];
        if (step.manual || !step.files || typeof step.files !== "object") return out;
        Object.entries(step.files).forEach(([field, v]) => {
            const list = Array.isArray(v) ? v : [v];
            list.forEach((path, index) => out.push({
                kind: "file", field, index, label: list.length > 1 ? `${field}[${index}]` : field,
                value: String(path), original: String(path), file: null,
            }));
        });
        return out;
    }

    function stepFields(step) {
        if (step.manual) return { query: [], payload: [], files: [] };
        return { query: queryFields(step), payload: payloadFields(step.payload), files: fileFields(step) };
    }

    function unselectedRefs(value, selectedNames) {
        const names = new Set(steps.map(s => s.name));
        const found = new Set();
        String(value).replace(/\$\{([^}.]+)\./g, (m, name) => {
            if (names.has(name) && !selectedNames.has(name)) found.add(name);
            return m;
        });
        return [...found];
    }

    let pendingRunFields = [];

    function closeRunInputs() {
        runInputsModal.classList.add("hidden");
        pendingRunFields = [];
    }

    function openRunInputs() {
        const order = [...selectedSteps].sort((a, b) => a - b);
        const selectedNames = new Set(order.map(i => steps[i].name));
        runInputsBody.innerHTML = "";
        pendingRunFields = [];
        let fieldCount = 0;

        order.forEach(i => {
            const step = steps[i];
            const { query, payload, files } = stepFields(step);
            const section = document.createElement("section");
            section.className = "run-inputs-step";
            section.innerHTML = `<div class="run-inputs-step-head">
                <span class="step-select-badge static">${order.indexOf(i) + 1}</span>
                <span class="run-inputs-step-name">${esc(step.name)}</span>
                <span class="run-inputs-method">${esc((step.method || "").toUpperCase())}</span>
            </div>`;
            [["Query params", query], ["Payload", payload], ["Files", files]].forEach(([title, list]) => {
                if (!list.length) return;
                const group = document.createElement("div");
                group.className = "run-inputs-group";
                group.innerHTML = `<div class="run-inputs-group-title">${title}</div>`;
                list.forEach(field => {
                    fieldCount++;
                    const row = document.createElement("label");
                    row.className = "run-inputs-row";
                    const key = document.createElement("span");
                    key.className = "run-inputs-key";
                    key.textContent = field.label;
                    key.title = field.label;
                    if (field.kind === "file") {
                        // A path on this machine, or a file picked in the browser (uploaded with the run).
                        const cell = document.createElement("div");
                        cell.className = "run-inputs-filecell";
                        const pathInput = document.createElement("input");
                        pathInput.type = "text"; pathInput.className = "form-input run-inputs-input";
                        pathInput.value = field.value; pathInput.autocomplete = "off"; pathInput.spellcheck = false;
                        pathInput.placeholder = "Path on this machine, or choose a file";
                        const picker = document.createElement("input");
                        picker.type = "file"; picker.hidden = true;
                        const browse = document.createElement("button");
                        browse.type = "button"; browse.className = "rp-btn rp-btn-sm rp-browse";
                        browse.innerHTML = '<svg class="icon icon-sm"><use href="#i-plus"/></svg><span>Choose file</span>';
                        const chip = document.createElement("span");
                        chip.className = "rp-chipfile hidden";
                        const paint = () => {
                            chip.classList.toggle("hidden", !field.file);
                            pathInput.classList.toggle("hidden", !!field.file);
                            if (field.file) chip.innerHTML = `<span class="rp-chipfile-name">${esc(field.file.name)}</span><span class="rp-chipfile-size">${formatSize(field.file.size)}</span><button type="button" class="rp-chipfile-x" aria-label="Remove chosen file">×</button>`;
                        };
                        browse.addEventListener("click", (e) => { e.preventDefault(); picker.click(); });
                        picker.addEventListener("change", () => { field.file = picker.files[0] || null; paint(); });
                        chip.addEventListener("click", (e) => {
                            if (e.target.closest(".rp-chipfile-x")) { e.preventDefault(); field.file = null; picker.value = ""; paint(); pathInput.focus(); }
                        });
                        cell.append(pathInput, browse, chip, picker);
                        row.append(key, cell);
                        group.appendChild(row);
                        pendingRunFields.push({ stepIndex: i, field, input: pathInput });
                        return;
                    }
                    let input;
                    if (field.type === "boolean") {
                        input = document.createElement("select");
                        ["true", "false"].forEach(v => {
                            const o = document.createElement("option");
                            o.value = v; o.textContent = v;
                            input.appendChild(o);
                        });
                        input.value = field.value;
                    } else {
                        input = document.createElement("input");
                        input.type = "text";
                        input.value = field.value;
                        input.autocomplete = "off";
                        input.spellcheck = false;
                    }
                    input.className = "form-input run-inputs-input";
                    row.appendChild(key);
                    row.appendChild(input);
                    const refs = unselectedRefs(field.value, selectedNames);
                    if (refs.length) {
                        input.classList.add("needs-value");
                        const hint = document.createElement("span");
                        hint.className = "run-inputs-hint";
                        hint.textContent = `Uses a value from ${refs.join(", ")}, which isn't selected. Enter a value to use instead.`;
                        row.appendChild(hint);
                    }
                    group.appendChild(row);
                    pendingRunFields.push({ stepIndex: i, field, input });
                });
                section.appendChild(group);
            });
            if (!query.length && !payload.length && !files.length) {
                const none = document.createElement("div");
                none.className = "run-inputs-none";
                none.textContent = "No payload, query parameters or files.";
                section.appendChild(none);
            }
            runInputsBody.appendChild(section);
        });

        if (!fieldCount) { startRun({ steps: order }); return; }
        runInputsTitle.textContent = `Run ${order.length} selected step${order.length > 1 ? "s" : ""}`;
        runInputsModal.classList.remove("hidden");
        pendingRunFields[0]?.input.focus();
    }

    function submitRunInputs() {
        const order = [...selectedSteps].sort((a, b) => a - b);
        const overrides = {};
        const uploads = [];
        pendingRunFields.forEach(({ stepIndex, field, input }) => {
            const changed = field.kind === "file" ? (field.file || input.value !== field.original) : input.value !== field.original;
            if (!changed) return; // untouched values stay as written in the YAML
            const entry = overrides[stepIndex] || (overrides[stepIndex] = { query: [], payload: [], files: [] });
            if (field.kind === "query") entry.query.push({ index: field.index, value: input.value });
            else if (field.kind === "file") {
                if (field.file) { entry.files.push({ field: field.field, index: field.index, upload: `file_${uploads.length}` }); uploads.push(field.file); }
                else entry.files.push({ field: field.field, index: field.index, path: input.value });
            } else entry.payload.push({ path: field.path, value: input.value });
        });
        closeRunInputs();
        startRun({ steps: order, overrides }, uploads);
    }

    document.getElementById("run-inputs-close").addEventListener("click", closeRunInputs);
    document.getElementById("run-inputs-cancel").addEventListener("click", closeRunInputs);
    document.getElementById("run-inputs-run").addEventListener("click", submitRunInputs);
    runInputsModal.addEventListener("click", (e) => { if (e.target === runInputsModal) closeRunInputs(); });
    runInputsBody.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && e.target.tagName === "INPUT") { e.preventDefault(); submitRunInputs(); }
    });

    function buildInsertButton(position, side, stepName) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `insert-step-btn insert-${side}`;
        btn.setAttribute("aria-label", `Add step ${side} ${stepName}`);
        btn.innerHTML = `<span class="insert-step-plus" aria-hidden="true">+</span><span class="insert-step-label">Add Step</span>`;
        btn.addEventListener("click", (e) => {
            e.stopPropagation();
            openNewStepDrawer(position);
        });
        return btn;
    }

    function blankStep(manual, name = "") {
        if (manual) {
            return { name, method: "", url: "", manual: true, instruction: "", inputs: [], print_ref: [], condition: [], delay: 0, continue_on_error: true, headers: {} };
        }
        return {
            name,
            method: "GET",
            url: "",
            manual: false,
            continue_on_error: true,
            delay: 0,
            headers: {},
            print_keys: [],
            condition: [],
            retry: false,
        };
    }
    function openNewStepDrawer(position) {
        insertPosition = position;
        showDetail(blankStep(false), -1, true);
        detailBody.querySelector('[data-field="name"]')?.focus();
    }
    // ── Detail drawer with editable fields ───────────────────
    function showDetail(step, index, isNew = false) {
        currentStepIndex = index;
        isCreatingStep = isNew;
        queueMicrotask(syncSidebarActive); // runs after the drawer is shown, so switching steps updates the highlight
        detailName.textContent = isNew ? "Add Step" : step.name;
        detailDelete.classList.toggle("hidden", isNew);
        detailSave.textContent = isNew ? "Save Step" : "Save Changes";
        detailSaveStatus.textContent = "";
        detailSaveStatus.className = "detail-save-status";

        const isManual = step.manual;
        const isBrowser = !!step.browser;
        const curMethod = step.method.toUpperCase();
        let html = "";

        if (isNew) {
            html += `<div class="detail-row"><div class="detail-label">Step type</div>
                <div class="rp-seg" id="new-step-type" role="group" aria-label="Step type">
                    <button type="button" class="rp-seg-btn${isManual ? "" : " active"}" data-type="api">API request</button>
                    <button type="button" class="rp-seg-btn${isManual ? " active" : ""}" data-type="manual">Manual step</button>
                    <button type="button" class="rp-seg-btn" data-type="browser">Record Browser</button>
                </div></div>`;
        }
        if (isBrowser) {
            html += window.ACRBrowserEditor.html(step);
        } else if (isManual) {
            // ── Manual step UI ──
            if (!isNew) html += `<div class="detail-row"><div class="detail-label">Type</div><div class="detail-value">Manual Step</div></div>`;
            html += inputRow("name", "Step Name", step.name || "");
            html += editableRow("instruction", "Instruction", step.instruction || "");
            html += buildInputsEditor(step.inputs);
            html += buildListField("print_ref", "Print References", step.print_ref || [], "e.g. create-lead.leadId");
            html += buildToggleSection("condition", "Conditions", (step.condition || []).length ? step.condition : null, buildConditionFields);
            html += numberRow("delay", "Delay (seconds)", step.delay || 0);
            html += dropdownRow("continue_on_error", "Continue on Error", step.continue_on_error);
        } else {
            // ── API step UI ──
            html += inputRow("name", "Step Name", step.name || "");
            const methods = ["GET","POST","PUT","DELETE","PATCH","HEAD","OPTIONS"];
            html += `<div class="detail-row"><div class="detail-label">Method</div>
                <select class="detail-select" data-field="method">${methods.map(m => `<option${m===curMethod?" selected":""}>${m}</option>`).join("")}</select></div>`;
            html += inputRow("url", "URL", step.url || "");
            html += buildQueryParams(step.url || "");
            html += numberRow("delay", "Delay (seconds)", step.delay || 0);
            html += dropdownRow("continue_on_error", "Continue on Error", step.continue_on_error);
            // Headers and the body fields. The body rows are always rendered and only hidden for
            // methods without a body, so switching the Method select shows them straight away.
            html += `<div id="sec-request-data">`;
            html += editableRow("headers", "Headers", step.headers && Object.keys(step.headers).length ? JSON.stringify(step.headers, null, 2) : "{}");
            html += buildAuthEditor(step.auth);
            html += `<div class="method-body-rows${methodHasBody(curMethod) ? "" : " hidden"}" id="method-body-rows">`;
            html += bodyTypeRow(step.body_type);
            html += editableRow("payload", "Payload", step.payload ? JSON.stringify(step.payload, null, 2) : "", '{ "key": "value" }');
            html += editableRow("unique_fields", "Unique Fields", step.unique_fields ? JSON.stringify(step.unique_fields, null, 2) : "");
            html += editableRow("files", "Files", step.files ? JSON.stringify(step.files, null, 2) : "");
            html += `</div></div>`;

            // Print Keys — structured list
            html += `<div id="sec-print">` + buildListField("print_keys", "Print Keys", step.print_keys || [], "e.g. leadId") + `</div>`;
            html += `<div id="sec-condition">` + buildToggleSection("condition", "Conditions", (step.condition || []).length ? step.condition : null, buildConditionFields) + `</div>`;

            // Polling — structured
            const p = (step.has_polling && step.polling) ? step.polling : null;
            html += `<div id="sec-polling">` + buildToggleSection("polling", "Polling", p, buildPollingFields) + `</div>`;

            // Retry — structured
            const retryData = step.retry;
            const hasRetry = retryData && retryData !== false && typeof retryData === "object";
            html += buildToggleSection("retry", "Retry", hasRetry ? retryData : null, buildRetryFields);

            // Eval Keys — structured
            const hasEval = step.eval_keys && Object.keys(step.eval_keys).length;
            html += buildToggleSection("eval", "Eval Keys", hasEval ? step : null, buildEvalFields);
        }

        detailBody.innerHTML = html;
        if (isBrowser) window.ACRBrowserEditor.wire(detailBody, step);
        wireToggleSections();
        wireListFields();
        wireConditionFields();
        wireInputsEditor();
        wireQueryParams();
        wireMethodSelect();
        wireAuthEditor();
        if (isNew) {
            // Switching type rebuilds the form but keeps whatever name was already typed.
            detailBody.querySelectorAll("#new-step-type .rp-seg-btn").forEach(btn => btn.addEventListener("click", () => {
                if (btn.dataset.type === "browser") {
                    // A browser step is recorded, not typed in: hand over to the recorder.
                    const typedName = detailBody.querySelector('[data-field="name"]')?.value.trim() || "";
                    detailOverlay.classList.add("hidden");
                    window.ACRRecorder.open({ position: insertPosition, name: typedName });
                    return;
                }
                const wantManual = btn.dataset.type === "manual";
                if (wantManual === !!isManual) return;
                const typedName = detailBody.querySelector('[data-field="name"]')?.value || "";
                showDetail(blankStep(wantManual, typedName), -1, true);
                detailBody.querySelector(wantManual ? '[data-field="instruction"]' : '[data-field="url"]')?.focus();
            }));
        }
        detailOverlay.classList.remove("hidden");
    }

    // ── Field builders ───────────────────────────────────────
    // Inputs a manual step asks for while it runs (e.g. an OTP). Later steps read them as ${step.key}.
    function inputRowHtml(item) {
        const spec = typeof item === "string" ? { key: item } : (item || {});
        const required = spec.required !== false;
        const def = spec.default === undefined || spec.default === null ? "" : String(spec.default);
        // Two lines per input: key / label / remove, then default / flags.
        return `<div class="inputs-row">
            <input class="detail-editable-input inputs-key" type="text" placeholder="Key, e.g. otp" value="${esc(spec.key || "")}" spellcheck="false" autocomplete="off" aria-label="Input key">
            <input class="detail-editable-input inputs-label" type="text" placeholder="Label (optional)" value="${esc(spec.label && spec.label !== spec.key ? spec.label : "")}" autocomplete="off" aria-label="Input label">
            <button type="button" class="btn-icon-only inputs-del" title="Remove input" aria-label="Remove input">×</button>
            <input class="detail-editable-input inputs-default" type="text" placeholder="Default (optional)" value="${esc(def)}" autocomplete="off" aria-label="Default value">
            <div class="inputs-flags">
                <label class="inputs-flag" title="Must be filled in before the step can continue"><input type="checkbox" class="inputs-required-box"${required ? " checked" : ""}> Required</label>
                <label class="inputs-flag" title="Hide the value while typing"><input type="checkbox" class="inputs-secret-box"${spec.secret ? " checked" : ""}> Secret</label>
            </div>
        </div>`;
    }
    function buildInputsEditor(inputs) {
        const list = Array.isArray(inputs) ? inputs : [];
        return `<div class="detail-row"><div class="detail-label">Inputs <span class="edit-hint">(asked when this step runs; use as \${step-name.key})</span></div>
            <div class="toggle-section inputs-section" id="inputs-editor">
                <div class="polling-empty inputs-empty${list.length ? " hidden" : ""}">Not configured</div>
                <div class="inputs-list">${list.map(inputRowHtml).join("")}</div>
                <button type="button" class="btn btn-ghost btn-sm inputs-add">+ Add Input</button>
            </div></div>`;
    }
    function wireInputsEditor() {
        const editor = detailBody.querySelector("#inputs-editor");
        if (!editor) return;
        const list = editor.querySelector(".inputs-list");
        const empty = editor.querySelector(".inputs-empty");
        const sync = () => empty.classList.toggle("hidden", list.children.length > 0);
        editor.querySelector(".inputs-add").addEventListener("click", () => {
            list.insertAdjacentHTML("beforeend", inputRowHtml({}));
            sync();
            list.lastElementChild.querySelector(".inputs-key").focus();
        });
        list.addEventListener("click", (e) => {
            if (e.target.closest(".inputs-del")) { e.target.closest(".inputs-row").remove(); sync(); }
        });
    }

    function inputRow(field, label, value) {
        return `<div class="detail-row"><div class="detail-label">${esc(label)}</div>
            <input class="detail-editable-input" data-field="${esc(field)}" value="${esc(String(value))}" spellcheck="false"></div>`;
    }
    function numberRow(field, label, value) {
        return `<div class="detail-row"><div class="detail-label">${esc(label)}</div>
            <input type="number" class="detail-editable-input" data-field="${esc(field)}" value="${value}" min="0"></div>`;
    }
    function dropdownRow(field, label, currentVal) {
        return `<div class="detail-row"><div class="detail-label">${esc(label)}</div>
            <select class="detail-select" data-field="${esc(field)}">
                <option value="true"${currentVal?" selected":""}>true</option>
                <option value="false"${!currentVal?" selected":""}>false</option>
            </select></div>`;
    }
    function editableRow(field, label, value, placeholder) {
        const ph = placeholder ? ` placeholder="${esc(placeholder)}"` : "";
        return `<div class="detail-row"><div class="detail-label">${esc(label)}</div>
            <textarea class="detail-editable" data-field="${esc(field)}" spellcheck="false"${ph}>${esc(String(value))}</textarea></div>`;
    }

    // How Payload is sent. JSON is the default and is stored as nothing; Files always make the request multipart.
    function bodyTypeRow(current) {
        const kinds = [["json", "JSON"], ["form", "Form-data (multipart)"], ["urlencoded", "x-www-form-urlencoded"]];
        const cur = current === "form" || current === "urlencoded" ? current : "json";
        return `<div class="detail-row"><div class="detail-label">Body Type <span class="edit-hint">(how Payload is sent)</span></div>
            <select class="detail-select" data-field="body_type">${kinds.map(([v, l]) => `<option value="${v}"${v === cur ? " selected" : ""}>${l}</option>`).join("")}</select></div>`;
    }
    // Auth: the runner turns this into a header, a query parameter or a digest login when the step is sent.
    const AUTH_KINDS = [["", "None"], ["bearer", "Bearer token"], ["basic", "Basic"], ["apikey", "API key"], ["digest", "Digest"]];
    function authFieldHtml(key, label, placeholder, value, kinds) {
        return `<div class="auth-field" data-kinds="${kinds}"><label class="poll-label">${esc(label)}</label>
            <input class="detail-editable-input" data-auth="${key}" placeholder="${esc(placeholder)}" value="${esc(value == null ? "" : String(value))}" spellcheck="false" autocomplete="off"></div>`;
    }
    function buildAuthEditor(auth) {
        const a = auth && typeof auth === "object" ? auth : {};
        const type = AUTH_KINDS.some(([v]) => v === a.type) ? a.type : "";
        const place = ["header", "query", "cookie"].includes(a.in) ? a.in : "header";
        return `<div class="detail-row" id="auth-editor"><div class="detail-label">Auth <span class="edit-hint">(adds the header or parameter for you; use \${ENV:NAME} or \${step.key})</span></div>
            <select class="detail-select" data-auth="type" aria-label="Auth type">${AUTH_KINDS.map(([v, l]) => `<option value="${v}"${v === type ? " selected" : ""}>${l}</option>`).join("")}</select>
            ${authFieldHtml("token", "Token", "\${ENV:API_TOKEN}", a.token, "bearer")}
            ${authFieldHtml("username", "Username", "\${ENV:API_USER}", a.username, "basic digest")}
            ${authFieldHtml("password", "Password", "\${ENV:API_PASSWORD}", a.password, "basic digest")}
            ${authFieldHtml("key", "Name (header, query parameter or cookie)", "X-API-Key", a.key, "apikey")}
            ${authFieldHtml("value", "Value", "\${ENV:API_KEY}", a.value, "apikey")}
            <div class="auth-field" data-kinds="apikey"><label class="poll-label">Send in</label>
                <select class="detail-select" data-auth="in" aria-label="Where to send the API key">${["header", "query", "cookie"].map(v => `<option value="${v}"${v === place ? " selected" : ""}>${v}</option>`).join("")}</select></div>
        </div>`;
    }
    function wireAuthEditor() {
        const editor = detailBody.querySelector("#auth-editor");
        if (!editor) return;
        const select = editor.querySelector('[data-auth="type"]');
        const paint = () => editor.querySelectorAll(".auth-field").forEach(f => f.classList.toggle("hidden", !f.dataset.kinds.split(" ").includes(select.value)));
        select.addEventListener("change", paint);
        paint();
    }
    function collectAuth(editor) {
        const type = editor.querySelector('[data-auth="type"]').value;
        if (!type) return null;
        const auth = { type };
        editor.querySelectorAll(".auth-field").forEach(f => {
            if (!f.dataset.kinds.split(" ").includes(type)) return;
            const el = f.querySelector("[data-auth]");
            auth[el.dataset.auth] = el.value;
        });
        return auth;
    }
    // Methods that can carry a request body show Payload, Unique Fields and Files in the drawer.
    function methodHasBody(method) {
        return !["GET", "HEAD", "OPTIONS"].includes(String(method).toUpperCase());
    }
    function wireMethodSelect() {
        const select = detailBody.querySelector('select[data-field="method"]');
        const rows = detailBody.querySelector("#method-body-rows");
        if (!select || !rows) return;
        select.addEventListener("change", () => rows.classList.toggle("hidden", !methodHasBody(select.value)));
    }

    // Query params live in the URL after "?". These rows edit that part of the URL input.
    function queryItemHtml(key, value) {
        return `<div class="query-item"><input class="detail-editable-input query-key" value="${esc(key)}" placeholder="key" spellcheck="false" aria-label="Query param name">`
            + `<input class="detail-editable-input query-val" value="${esc(value)}" placeholder="value" spellcheck="false" aria-label="Query param value">`
            + `<button type="button" class="btn-icon-only query-remove" title="Remove" aria-label="Remove query param">×</button></div>`;
    }
    function buildQueryParams(url) {
        return `<div class="detail-row" id="sec-query"><div class="detail-label">Query Params</div>
            <div class="query-field">${parseUrlParams(url).map(r => queryItemHtml(r.key, r.value)).join("")}`
            + `<button type="button" class="btn btn-ghost btn-sm query-add">+ Add</button></div></div>`;
    }
    function wireQueryParams() {
        const field = detailBody.querySelector(".query-field");
        const urlInput = detailBody.querySelector('input[data-field="url"]');
        if (!field || !urlInput) return;
        const addBtn = field.querySelector(".query-add");
        const collect = () => [...field.querySelectorAll(".query-item")].map(item => ({
            key: item.querySelector(".query-key").value.trim(),
            value: item.querySelector(".query-val").value,
        }));
        const syncUrl = () => { urlInput.value = urlWithParams(urlInput.value, collect()); };
        field.addEventListener("input", (e) => { if (e.target.closest(".query-item")) syncUrl(); });
        field.addEventListener("click", (e) => {
            const remove = e.target.closest(".query-remove");
            if (remove) { remove.closest(".query-item").remove(); syncUrl(); }
        });
        addBtn.addEventListener("click", () => {
            addBtn.insertAdjacentHTML("beforebegin", queryItemHtml("", ""));
            field.querySelectorAll(".query-key")[field.querySelectorAll(".query-key").length - 1].focus();
        });
        // Typing in the URL box rebuilds the rows, so both views always agree.
        urlInput.addEventListener("input", () => {
            field.querySelectorAll(".query-item").forEach(item => item.remove());
            addBtn.insertAdjacentHTML("beforebegin", parseUrlParams(urlInput.value).map(r => queryItemHtml(r.key, r.value)).join(""));
        });
    }

    // List field — add/remove items
    function buildListField(field, label, items, placeholder) {
        let html = `<div class="detail-row"><div class="detail-label">${esc(label)}</div>
            <div class="list-field" data-list-field="${esc(field)}">`;
        (items || []).forEach(item => {
            html += `<div class="list-item"><input class="detail-editable-input list-input" value="${esc(item)}" placeholder="${esc(placeholder)}"><button class="btn-icon-only list-remove" title="Remove">×</button></div>`;
        });
        html += `<button class="btn btn-ghost btn-sm list-add">+ Add</button></div></div>`;
        return html;
    }

    function wireListFields() {
        detailBody.querySelectorAll(".list-field").forEach(container => {
            container.querySelector(".list-add").addEventListener("click", () => {
                const item = document.createElement("div");
                item.className = "list-item";
                item.innerHTML = `<input class="detail-editable-input list-input" placeholder=""><button class="btn-icon-only list-remove" title="Remove">×</button>`;
                container.insertBefore(item, container.querySelector(".list-add"));
                item.querySelector(".list-remove").addEventListener("click", () => item.remove());
            });
            container.querySelectorAll(".list-remove").forEach(btn => {
                btn.addEventListener("click", () => btn.parentElement.remove());
            });
        });
    }

    function buildConditionFields(conditions) {
        let html = `<div class="condition-param">
            <div class="condition-entries">`;
        (conditions || []).forEach(condition => {
            html += buildConditionEntry(condition);
        });
        return html + `</div><button type="button" class="btn btn-ghost btn-sm condition-add">+ Add Condition</button></div>`;
    }

    function conditionOperatorOptions(current) {
        const options = [
            ["equals", "Equals"],
            ["not_equals", "Not equals"],
            ["contains", "Contains"],
            ["not_contains", "Does not contain"],
            ["greater_than", "Greater than"],
            ["greater_than_or_equal", "Greater than or equal"],
            ["less_than", "Less than"],
            ["less_than_or_equal", "Less than or equal"],
            ["starts_with", "Starts with"],
            ["ends_with", "Ends with"],
            ["is_null", "Is null"],
            ["is_not_null", "Is not null"],
        ];
        const selected = current || "equals";
        return options.map(([value, label]) =>
            `<option value="${value}"${selected === value ? " selected" : ""}>${label}</option>`
        ).join("");
    }

    function buildConditionEntry(condition) {
        const item = condition || {};
        return `<div class="condition-entry">
            <label class="poll-label">Source Step</label>
            <input class="detail-editable-input condition-input" data-condition="step" value="${esc(String(item.step ?? ""))}" placeholder="e.g. check-status" spellcheck="false">
            <label class="poll-label">Response Key Path</label>
            <input class="detail-editable-input condition-input" data-condition="key_path" value="${esc(String(item.key_path ?? ""))}" placeholder="e.g. status.value" spellcheck="false">
            <label class="poll-label">Operator</label>
            <select class="detail-select condition-input" data-condition="operator">
                ${conditionOperatorOptions(item.operator)}
            </select>
            <label class="poll-label">Expected Value</label>
            <input class="detail-editable-input condition-input" data-condition="expected_value" value="${esc(String(item.expected_value ?? ""))}" placeholder="e.g. SUCCESS" spellcheck="false">
            <div class="type-hint is-muted condition-type-hint"></div>
            <button type="button" class="btn-icon-only condition-remove" title="Remove condition" aria-label="Remove condition">×</button>
        </div>`;
    }

    // Under each condition: the value its key path returned in the last run, its type, and what the operator will do with it.
    function paintConditionHint(entry) {
        const hint = entry.querySelector(".condition-type-hint");
        if (!hint || !window.ACRTypes) return;
        const get = (name) => (entry.querySelector(`[data-condition="${name}"]`) || { value: "" }).value.trim();
        const stepName = get("step"), keyPath = get("key_path");
        hint.className = "type-hint is-muted condition-type-hint";
        if (!stepName || !keyPath) { hint.textContent = "Pick the source step and key path to see the value's type after a run."; return; }
        const last = [...currentResponseResults].reverse().find(r => r.step_name === stepName);
        const body = last ? window.ACRTypes.bodyOf(last) : null;
        if (!body) { hint.textContent = `Run the flow once and the type of this value in ${stepName} shows here.`; return; }
        const op = get("operator") || "equals", wanted = get("expected_value");
        hint.className = "type-hint condition-type-hint" + (window.ACRTypes.describe(body, keyPath, op, wanted).warn ? " has-warn" : "");
        hint.innerHTML = window.ACRTypes.html(body, keyPath, op, wanted);
    }
    function paintConditionHints() { detailBody.querySelectorAll(".condition-entry").forEach(paintConditionHint); }

    function wireConditionFields() {
        paintConditionHints();
        if (detailBody.dataset.conditionWired) return;
        detailBody.dataset.conditionWired = "true";
        const repaint = (event) => { const entry = event.target.closest && event.target.closest(".condition-entry"); if (entry) paintConditionHint(entry); };
        detailBody.addEventListener("input", repaint);
        detailBody.addEventListener("change", repaint);
        detailBody.addEventListener("click", (event) => {
            const addButton = event.target.closest(".condition-add");
            if (addButton && detailBody.contains(addButton)) {
                const entries = addButton.closest(".condition-param").querySelector(".condition-entries");
                const wrapper = document.createElement("div");
                wrapper.innerHTML = buildConditionEntry({});
                const entry = wrapper.firstElementChild;
                entries.appendChild(entry);
                paintConditionHint(entry);
                entry.querySelector('[data-condition="step"]').focus();
                return;
            }
            const removeButton = event.target.closest(".condition-remove");
            if (removeButton && detailBody.contains(removeButton)) {
                removeButton.closest(".condition-entry").remove();
            }
        });
    }

    // Toggle section — add/remove structured block
    function buildToggleSection(id, label, data, buildFn) {
        const hasData = data !== null && data !== undefined;
        return `<div class="detail-row"><div class="detail-label">${esc(label)}</div>
            <div class="toggle-section" id="${id}-section">
                ${hasData ? buildFn(data) : `<div class="polling-empty">Not configured</div>`}
                <button type="button" class="btn btn-ghost btn-sm toggle-btn" data-target="${id}" style="margin-top:0.4rem">${hasData ? "Remove" : "+ Add"}</button>
            </div></div>`;
    }

    function wireToggleSections() {
        if (detailBody.dataset.toggleWired) return;
        detailBody.dataset.toggleWired = "true";
        detailBody.addEventListener("click", (event) => {
            const button = event.target.closest(".toggle-btn");
            if (!button || !detailBody.contains(button)) return;
            const id = button.dataset.target;
            const section = document.getElementById(id + "-section");
            const hasParam = section.querySelector(".polling-param, .retry-param, .eval-param, .condition-param");
            if (hasParam) {
                section.innerHTML = `<div class="polling-empty">Not configured</div><button type="button" class="btn btn-ghost btn-sm toggle-btn" data-target="${id}" style="margin-top:0.4rem">+ Add</button>`;
                return;
            }
            const buildFn = id === "polling" ? buildPollingFields
                : id === "retry" ? buildRetryFields
                : id === "condition" ? buildConditionFields
                : buildEvalFields;
            const defaults = id === "polling"
                ? {key_path:"",expected_values:[],interval:10,max_timeout:120}
                : id === "retry"
                ? {max_attempts:3,delay:5,retry_on:["timeout","connection","5xx"]}
                : id === "condition"
                ? []
                : {eval_keys:{},eval_condition:"",success_message:"",failure_message:""};
            section.innerHTML = buildFn(defaults) + `<button type="button" class="btn btn-ghost btn-sm toggle-btn" data-target="${id}" style="margin-top:0.4rem">Remove</button>`;
        });
    }

    function buildPollingFields(p) {
        return `<div class="polling-param">
            <label class="poll-label">Key Path</label>
            <input class="detail-editable-input poll-input" data-poll="key_path" value="${esc(p.key_path || "")}" placeholder="e.g. status or applications.-1.status">
            <label class="poll-label">Expected Values (comma separated)</label>
            <input class="detail-editable-input poll-input" data-poll="expected_values" value="${esc((p.expected_values||[]).join(", "))}" placeholder="e.g. APPROVED, COMPLETED">
            <label class="poll-label">Interval (seconds)</label>
            <input type="number" class="detail-editable-input poll-input" data-poll="interval" value="${p.interval||10}" min="1">
            <label class="poll-label">Max Timeout (seconds)</label>
            <input type="number" class="detail-editable-input poll-input" data-poll="max_timeout" value="${p.max_timeout||120}" min="1">
        </div>`;
    }

    function buildEvalFields(s) {
        const ek = s.eval_keys || {};
        return `<div class="eval-param">
            <label class="poll-label">Eval Keys (JSON: alias → path)</label>
            <textarea class="detail-editable eval-input" data-eval="eval_keys" spellcheck="false">${esc(Object.keys(ek).length ? JSON.stringify(ek, null, 2) : '{\n  "score": "features.SCORE"\n}')}</textarea>
            <label class="poll-label">Condition (Python expression)</label>
            <input class="detail-editable-input eval-input" data-eval="eval_condition" value="${esc(s.eval_condition || "")}" placeholder="e.g. score > 0.55">
            <label class="poll-label">Success Message</label>
            <input class="detail-editable-input eval-input" data-eval="success_message" value="${esc(s.success_message || "")}" placeholder="Scores above threshold">
            <label class="poll-label">Failure Message</label>
            <input class="detail-editable-input eval-input" data-eval="failure_message" value="${esc(s.failure_message || "")}" placeholder="Scores below threshold">
        </div>`;
    }

    function buildRetryFields(r) {
        const retryOn = (r && r.retry_on) || (r && r.on) || ["timeout", "connection", "5xx"];
        const opts = ["timeout", "connection", "5xx", "4xx"];
        return `<div class="retry-param">
            <label class="poll-label">Max Attempts</label>
            <input type="number" class="detail-editable-input poll-input" data-retry="max_attempts" value="${(r && r.max_attempts) || 3}" min="1" max="20">
            <label class="poll-label">Delay Between Retries (seconds)</label>
            <input type="number" class="detail-editable-input poll-input" data-retry="delay" value="${(r && r.delay) || 5}" min="0">
            <label class="poll-label">Retry On</label>
            <div class="retry-checks">${opts.map(o => `<label class="retry-check"><input type="checkbox" data-retry-on="${o}" ${retryOn.includes(o) ? "checked" : ""}> ${o}</label>`).join("")}</div>
        </div>`;
    }

    function readonlyRow(label, value) {
        return `<div class="detail-row"><div class="detail-label">${esc(label)}</div>
            <div class="detail-value readonly-value" data-raw-value="${esc(String(value))}">${esc(String(value))}</div></div>`;
    }

    function esc(str) { const d = document.createElement("div"); d.textContent = str; return d.innerHTML; }

    detailClose.addEventListener("click", () => detailOverlay.classList.add("hidden"));
    detailOverlay.addEventListener("click", (e) => {
        if (e.target === detailOverlay || e.target.classList.contains("step-detail-backdrop")) {
            detailOverlay.classList.add("hidden");
        }
    });

    async function saveStep(updates) {
        detailSaveStatus.textContent = "Saving...";
        detailSaveStatus.className = "detail-save-status";

        try {
            const endpoint = isCreatingStep
                ? `/api/flow/${FLOW_PATH}/step`
                : `/api/flow/${FLOW_PATH}/step/${currentStepIndex}`;
            const body = isCreatingStep ? { step: updates, position: insertPosition } : { updates };
            const res = await fetch(endpoint, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(body),
            });
            const data = await res.json();
            if (data.success) {
                detailSaveStatus.textContent = isCreatingStep ? "✓ Step added" : "✓ Saved";
                detailSaveStatus.className = "detail-save-status success";
                setTimeout(() => location.reload(), 1200);
            } else {
                detailSaveStatus.textContent = "✗ " + (data.error || "Failed");
                detailSaveStatus.className = "detail-save-status error";
            }
        } catch (err) {
            detailSaveStatus.textContent = "✗ " + err.message;
            detailSaveStatus.className = "detail-save-status error";
        }
    }

    // ── Save step changes from drawer ────────────────────────
    detailSave.addEventListener("click", async () => {
        if (!isCreatingStep && currentStepIndex < 0) return;
        if (detailBody.querySelector("#browser-editor")) {
            try {
                await saveStep(window.ACRBrowserEditor.collect(detailBody));
            } catch (err) {
                detailSaveStatus.textContent = err.message;
                detailSaveStatus.className = "detail-save-status error";
                err.focus?.focus();
            }
            return;
        }
        const editables = detailBody.querySelectorAll(".detail-editable, .detail-editable-input, .detail-select");
        const updates = {};

        for (const el of editables) {
            const field = el.dataset.field;
            if (!field) continue;
            if (el.closest(".method-body-rows.hidden")) continue; // method has no body
            const raw = el.value.trim();

            if (!raw && !["method", "url", "delay", "continue_on_error", "instruction"].includes(field)) continue;

            if (["name", "url", "method", "instruction", "eval_condition", "success_message", "failure_message", "body_type"].includes(field)) {
                updates[field] = raw;
            } else if (field === "delay") {
                updates[field] = parseInt(raw) || 0;
            } else if (field === "continue_on_error") {
                updates[field] = raw === "true";
            } else {
                try {
                    updates[field] = JSON.parse(raw);
                } catch (err) {
                    detailSaveStatus.textContent = `Invalid JSON in ${field}`;
                    detailSaveStatus.className = "detail-save-status error";
                    return;
                }
            }
        }

        if (!updates.name || !updates.name.trim()) {
            detailSaveStatus.textContent = "Step name is required";
            detailSaveStatus.className = "detail-save-status error";
            detailBody.querySelector('[data-field="name"]')?.focus();
            return;
        }
        updates.name = updates.name.trim();
        if (isCreatingStep && detailBody.querySelector('#new-step-type .rp-seg-btn.active')?.dataset.type === "manual") {
            updates.manual = true;
            if (!(updates.instruction || "").trim()) {
                detailSaveStatus.textContent = "Instruction is required for a manual step";
                detailSaveStatus.className = "detail-save-status error";
                detailBody.querySelector('[data-field="instruction"]')?.focus();
                return;
            }
        }

        const authEditor = detailBody.querySelector("#auth-editor");
        if (authEditor) updates.auth = collectAuth(authEditor);
        // Collect manual-step inputs (key / label / secret per row)
        const inputsEditor = detailBody.querySelector("#inputs-editor");
        if (inputsEditor) {
            const items = [];
            const seen = new Set();
            for (const row of inputsEditor.querySelectorAll(".inputs-row")) {
                const keyEl = row.querySelector(".inputs-key");
                const key = keyEl.value.trim();
                const label = row.querySelector(".inputs-label").value.trim();
                if (!key && !label) continue; // ignore blank rows
                if (!/^[A-Za-z0-9_-]+$/.test(key) || seen.has(key)) {
                    detailSaveStatus.textContent = seen.has(key) ? `Input '${key}' is listed twice` : "Input keys use letters, digits, _ or - (no dots or spaces)";
                    detailSaveStatus.className = "detail-save-status error";
                    keyEl.focus();
                    return;
                }
                seen.add(key);
                const item = { key };
                if (label) item.label = label;
                if (row.querySelector(".inputs-secret-box").checked) item.secret = true;
                if (!row.querySelector(".inputs-required-box").checked) item.required = false;
                const def = row.querySelector(".inputs-default").value;
                if (def !== "") item.default = def;
                items.push(item);
            }
            updates.inputs = items.length ? items : null;
        }
        // Collect list fields (print_keys, print_ref)
        detailBody.querySelectorAll(".list-field").forEach(container => {
            const field = container.dataset.listField;
            const items = [];
            container.querySelectorAll(".list-input").forEach(input => {
                const v = input.value.trim();
                if (v) items.push(v);
            });
            updates[field] = items.length ? items : null;
        });

        // Collect structured conditions in DOM order. Empty rows are invalid;
        // removing the section intentionally submits an explicit empty list.
        const conditionSection = detailBody.querySelector("#condition-section");
        const conditionParam = conditionSection && conditionSection.querySelector(".condition-param");
        if (conditionParam) {
            const conditions = [];
            for (const entry of conditionParam.querySelectorAll(".condition-entry")) {
                const condition = {};
                for (const field of ["step", "key_path", "operator", "expected_value"]) {
                    const input = entry.querySelector(`[data-condition="${field}"]`);
                    condition[field] = input.value;
                    const optionalExpected = ["is_null", "is_not_null"].includes(condition.operator);
                    if (!input.value.trim() && !(field === "expected_value" && optionalExpected)) {
                        detailSaveStatus.textContent = `Condition ${field.replace("_", " ")} is required`;
                        detailSaveStatus.className = "detail-save-status error";
                        input.focus();
                        return;
                    }
                }
                conditions.push(condition);
            }
            updates.condition = conditions;
        } else if (conditionSection) {
            updates.condition = [];
        }

        // Collect polling
        const pollingParam = detailBody.querySelector(".polling-param");
        if (pollingParam) {
            const keyPath = pollingParam.querySelector('[data-poll="key_path"]').value.trim();
            const evRaw = pollingParam.querySelector('[data-poll="expected_values"]').value.trim();
            const interval = parseInt(pollingParam.querySelector('[data-poll="interval"]').value) || 10;
            const maxTimeout = parseInt(pollingParam.querySelector('[data-poll="max_timeout"]').value) || 120;
            const polling = { interval, max_timeout: maxTimeout };
            if (keyPath) {
                polling.key_path = keyPath;
                polling.expected_values = evRaw ? evRaw.split(",").map(s => s.trim()).filter(Boolean) : [];
            }
            updates.polling = polling;
        } else if (detailBody.querySelector("#polling-section .polling-empty")) {
            updates.polling = null;
        }

        // Collect eval fields
        const evalParam = detailBody.querySelector(".eval-param");
        if (evalParam) {
            const ekRaw = evalParam.querySelector('[data-eval="eval_keys"]').value.trim();
            try {
                updates.eval_keys = JSON.parse(ekRaw);
            } catch (err) {
                detailSaveStatus.textContent = "Invalid JSON in Eval Keys";
                detailSaveStatus.className = "detail-save-status error";
                return;
            }
            updates.eval_condition = evalParam.querySelector('[data-eval="eval_condition"]').value.trim();
            updates.success_message = evalParam.querySelector('[data-eval="success_message"]').value.trim();
            updates.failure_message = evalParam.querySelector('[data-eval="failure_message"]').value.trim();
        } else if (detailBody.querySelector("#eval-section .polling-empty")) {
            updates.eval_keys = null;
            updates.eval_condition = null;
            updates.success_message = null;
            updates.failure_message = null;
        }

        // Collect retry fields
        const retryParam = detailBody.querySelector(".retry-param");
        if (retryParam) {
            const maxAttempts = parseInt(retryParam.querySelector('[data-retry="max_attempts"]').value) || 3;
            const retryDelay = parseInt(retryParam.querySelector('[data-retry="delay"]').value) || 5;
            const retryOn = [];
            retryParam.querySelectorAll('[data-retry-on]').forEach(cb => {
                if (cb.checked) retryOn.push(cb.dataset.retryOn);
            });
            updates.retry = { max_attempts: maxAttempts, delay: retryDelay, on: retryOn };
        } else if (detailBody.querySelector("#retry-section .polling-empty")) {
            updates.retry = false;
        }

        await saveStep(updates);
    });

    detailDelete.addEventListener("click", () => {
        if (isCreatingStep || currentStepIndex < 0) return;
        deleteConfirmStepName.textContent = steps[currentStepIndex].name;
        deleteConfirmModal.classList.remove("hidden");
        deleteConfirmOk.focus();
    });

    function closeDeleteConfirmation() {
        deleteConfirmModal.classList.add("hidden");
    }

    deleteConfirmClose.addEventListener("click", closeDeleteConfirmation);
    deleteConfirmCancel.addEventListener("click", closeDeleteConfirmation);
    deleteConfirmModal.addEventListener("click", (event) => {
        if (event.target === deleteConfirmModal) closeDeleteConfirmation();
    });

    deleteConfirmOk.addEventListener("click", async () => {
        if (isCreatingStep || currentStepIndex < 0) return;
        closeDeleteConfirmation();
        detailDelete.disabled = true;
        deleteConfirmOk.disabled = true;
        detailSaveStatus.textContent = "Deleting...";
        detailSaveStatus.className = "detail-save-status";
        try {
            const res = await fetch(`/api/flow/${FLOW_PATH}/step/${currentStepIndex}`, { method: "DELETE" });
            const data = await res.json();
            if (!data.success) throw new Error(data.error || "Failed to delete step");
            detailSaveStatus.textContent = "✓ Deleted";
            detailSaveStatus.className = "detail-save-status success";
            setTimeout(() => location.reload(), 700);
        } catch (err) {
            detailDelete.disabled = false;
            deleteConfirmOk.disabled = false;
            detailSaveStatus.textContent = "✗ " + err.message;
            detailSaveStatus.className = "detail-save-status error";
        }
    });

    // ── Run chain ────────────────────────────────────────────
    let pollTimer = null;
    let currentRunId = null;

    runBtn.addEventListener("click", () => {
        if (selectedSteps.size) openRunInputs();
        else startRun({});
    });

    async function startRun(extraBody, uploads = []) {
        leaveBatchView();
        runBtn.disabled = true;
        runStatus.textContent = "Starting...";
        runStatus.className = "run-status-badge running";
        pauseBtn.classList.add("hidden");
        resumeBtn.classList.add("hidden");
        stopBtn.classList.add("hidden");

        stepBoxes.forEach(box => {
            box.className = box.className.replace(/\bstate-\w+/g, "");
            const ind = box.querySelector(".step-result-indicator"); if (ind) ind.remove();
            const sc = box.querySelector(".step-status-code"); if (sc) sc.remove();
            const row = box.parentElement;
            row.querySelectorAll(".side-connector, .eval-side-connector, .retry-side-connector").forEach(panel => panel.remove());
        });
        responsePanel.classList.add("hidden");
        responseList.innerHTML = "";
        currentResponseResults = [];

        try {
            let init;
            if (uploads.length) {
                const fd = new FormData();
                fd.append("meta", JSON.stringify({ flow_path: FLOW_PATH, ...extraBody }));
                uploads.forEach((file, n) => fd.append(`file_${n}`, file, file.name));
                init = { method: "POST", headers: { "X-ACR-Request": "1" }, body: fd };
            } else {
                init = { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ flow_path: FLOW_PATH, ...extraBody }) };
            }
            const res = await fetch("/api/run", init);
            const data = await res.json();
            if (data.error) {
                runStatus.textContent = `Error: ${data.error}`;
                runStatus.className = "run-status-badge error";
                runBtn.disabled = false;
                return;
            }
            currentRunId = data.run_id;
            pauseBtn.classList.remove("hidden");
            showStopButton();
            pollRunStatus(data.run_id);
        } catch (err) {
            runStatus.textContent = `Error: ${err.message}`;
            runStatus.className = "run-status-badge error";
            runBtn.disabled = false;
        }
    }

    pauseBtn.addEventListener("click", async () => {
        const base = controlBase();
        if (!base) return;
        await fetch(`${base}/pause`, { method: "POST" });
        pauseBtn.classList.add("hidden");
        resumeBtn.classList.remove("hidden");
        runStatus.textContent = "Paused";
        runStatus.className = "run-status-badge running";
    });

    resumeBtn.addEventListener("click", async () => {
        const base = controlBase();
        if (!base) return;
        await fetch(`${base}/resume`, { method: "POST" });
        resumeBtn.classList.add("hidden");
        pauseBtn.classList.remove("hidden");
        runStatus.className = "run-status-badge running";
    });

    function showStopButton() {
        stopBtn.disabled = false;
        stopBtn.lastChild.textContent = " Stop";
        stopBtn.classList.remove("hidden");
    }
    // Stop confirmation popup (replaces the browser's native confirm box)
    const stopConfirmModal = document.getElementById("stop-confirm-modal");
    const stopConfirmOk = document.getElementById("stop-confirm-ok");
    function closeStopConfirm() { stopConfirmModal.classList.add("hidden"); }
    function stopRun() {
        if (!controlBase() || stopBtn.disabled) return;
        stopConfirmModal.classList.remove("hidden");
        stopConfirmOk.focus();
    }
    async function confirmStopRun() {
        closeStopConfirm();
        const base = controlBase();
        if (!base) return;
        stopBtn.disabled = true;
        stopBtn.lastChild.textContent = " Stopping...";
        runStatus.textContent = "Stopping...";
        runStatus.className = "run-status-badge running";
        try {
            const res = await fetch(`${base}/stop`, { method: "POST" });
            if (!res.ok) throw new Error("run already finished");
        } catch (e) {
            showStopButton();   // the poll reports the final state
        }
    }
    stopConfirmOk.addEventListener("click", confirmStopRun);
    document.getElementById("stop-confirm-cancel").addEventListener("click", closeStopConfirm);
    document.getElementById("stop-confirm-close").addEventListener("click", closeStopConfirm);
    stopConfirmModal.addEventListener("click", (e) => { if (e.target === stopConfirmModal) closeStopConfirm(); });
    document.addEventListener("keydown", (e) => {
        if (e.key === "Escape" && !stopConfirmModal.classList.contains("hidden")) {
            e.stopImmediatePropagation();
            closeStopConfirm();
        }
    }, true);
    stopBtn.addEventListener("click", stopRun);
    function pollRunStatus(runId) {
        if (pollTimer) clearInterval(pollTimer);
        pollTimer = setInterval(async () => {
            try {
                const res = await fetch(`/api/run/${runId}`);
                const data = await res.json();
                updateStepStates(data, runId);
                window.ACRBrowserProgress.update(runId, data);

                if (data.status === "running") {
                    const done = data.results.length;

                    if (data.waiting_manual) {
                        // Show manual step overlay
                        runStatus.textContent = `Manual Step — waiting`;
                        runStatus.className = "run-status-badge running";
                        pauseBtn.classList.add("hidden");
                        resumeBtn.classList.add("hidden");
                        showManualOverlay(runId, data);
                    } else if (data.paused) {
                        hideManualOverlay();
                        runStatus.textContent = `Paused (${done}/${steps.length})`;
                        pauseBtn.classList.add("hidden");
                        resumeBtn.classList.remove("hidden");
                    } else {
                        hideManualOverlay();
                        runStatus.textContent = `Running ${done}/${steps.length}`;
                        pauseBtn.classList.remove("hidden");
                        resumeBtn.classList.add("hidden");
                    }
                    runStatus.className = "run-status-badge running";
                } else {
                    clearInterval(pollTimer); pollTimer = null; runBtn.disabled = false;
                    currentRunId = null;
                    pauseBtn.classList.add("hidden");
                    resumeBtn.classList.add("hidden");
                    stopBtn.classList.add("hidden");
                    closeStopConfirm();
                    hideManualOverlay();
                    const passed = data.results.filter(r => r.success).length;
                    const failed = data.results.filter(r => !r.success && !r.stopped).length;
                    if (data.status === "completed") {
                        runStatus.textContent = `✓ ${passed} passed, ${failed} failed`;
                        runStatus.className = "run-status-badge done";
                    } else if (data.status === "stopped") {
                        runStatus.textContent = `■ Stopped at ${data.results.length}/${steps.length}: ${passed} passed, ${failed} failed`;
                        runStatus.className = "run-status-badge stopped";
                    } else {
                        runStatus.textContent = data.error || "Error";
                        runStatus.className = "run-status-badge error";
                    }
                    showResponses(data.results);
                }
            } catch (err) {
                clearInterval(pollTimer); pollTimer = null; runBtn.disabled = false;
                clearDelayTimer();
                currentRunId = null;
                pauseBtn.classList.add("hidden");
                resumeBtn.classList.add("hidden");
                stopBtn.classList.add("hidden");
                hideManualOverlay();
                runStatus.textContent = "Poll error";
                runStatus.className = "run-status-badge error";
            }
        }, 1000);
    }

    // ── Test cases: variants of this flow, run together ──────
    const casesTabs = document.getElementById("cases-tabs");
    let batchId = null;
    let batchView = null;
    let activeRunId = null;
    let tabPinned = false;
    let batchTimer = null;
    let batchBusy = false;
    let tabsSignature = "";

    let wantedRunLabel = null;    // ?run=<label>: the case to show first when the chart opens a test run

    function updateRunLabel() {
        runBtnLabel.textContent = selectedSteps.size ? `Run Selected (${selectedSteps.size})` : "Run Chain";
    }

    function controlBase() {
        if (batchId && batchView && batchView.active) return `/api/cases/${batchId}`;
        return currentRunId ? `/api/run/${currentRunId}` : null;
    }

    function allBatchRuns() {
        return batchView ? [...(batchView.setup ? [batchView.setup] : []), ...batchView.runs] : [];
    }

    function activeRunEntry() {
        return allBatchRuns().find(r => r.run_id === activeRunId) || null;
    }

    function resetRunView() {
        stepBoxes.forEach(box => {
            box.className = box.className.replace(/\bstate-\w+/g, "");
            const ind = box.querySelector(".step-result-indicator"); if (ind) ind.remove();
            const sc = box.querySelector(".step-status-code"); if (sc) sc.remove();
            box.parentElement.querySelectorAll(".side-connector, .eval-side-connector, .retry-side-connector").forEach(panel => panel.remove());
        });
        responsePanel.classList.add("hidden");
        responseList.innerHTML = "";
        currentResponseResults = [];
    }

    function leaveBatchView() {
        if (batchTimer) { clearInterval(batchTimer); batchTimer = null; }
        batchId = null; batchView = null; activeRunId = null; tabPinned = false;
        tabsSignature = "";
        casesTabs.classList.add("hidden"); casesTabs.innerHTML = "";
    }

    // Test cases run from the Test cases page. /flow/<f>?batch=<id> draws that run's cases on this chart.
    function attachBatch(id, label) {
        leaveBatchView();
        resetRunView();
        batchId = id;
        currentRunId = null;
        wantedRunLabel = label || null;
        runBtn.disabled = true;
        runStatus.textContent = "Loading the test run...";
        runStatus.className = "run-status-badge running";
        showStopButton();
        pollBatch();
    }

    const TAB_ICON = { queued: "○", running: "●", completed: "✓", aborted: "✗", stopped: "■", error: "!" };

    function renderTabs() {
        const runs = allBatchRuns();
        const sig = JSON.stringify([runs.map(r => [r.run_id, r.status, r.waiting_manual]), activeRunId, batchView.cases.map(c => c.outcome)]);
        casesTabs.classList.toggle("hidden", runs.length < 2 && !batchView.setup);
        if (sig === tabsSignature) return;
        tabsSignature = sig;
        casesTabs.innerHTML = "";
        runs.forEach(run => {
            const isSetup = run.label === "setup";
            const grades = batchView.cases.filter(c => run.case_ids.includes(c.id));
            const bad = grades.some(g => ["FAIL", "ERROR", "NOT_RUN"].includes(g.outcome));
            const tab = document.createElement("button");
            tab.type = "button";
            tab.setAttribute("role", "tab");
            tab.className = `case-tab status-${run.status}` + (run.run_id === activeRunId ? " active" : "") + (bad ? " has-bad" : "");
            tab.title = isSetup ? "Shared setup (runs once)" : (run.changes || "Source flow, unchanged");
            tab.innerHTML = `<span class="case-tab-icon">${run.waiting_manual ? "✋" : TAB_ICON[run.status] || "○"}</span>
                <span class="case-tab-label">${esc(isSetup ? "Setup (shared)" : run.label)}</span>`;
            tab.addEventListener("click", () => selectTab(run.run_id));
            casesTabs.appendChild(tab);
        });
    }

    async function selectTab(runId) {
        activeRunId = runId;
        tabPinned = true;
        tabsSignature = "";
        if (batchView) renderTabs();
        try {
            const res = await fetch(`/api/run/${runId}`);
            const data = await res.json();
            if (!res.ok) return;
            resetRunView();
            updateStepStates(data, runId);
            if (!batchView.active) showResponses(data.results);
        } catch (e) { /* the next poll refreshes */ }
    }

    function pollBatch() {
        if (batchTimer) clearInterval(batchTimer);
        const tick = async () => {
            if (batchBusy || !batchId) return;
            batchBusy = true;
            try {
                const res = await fetch(`/api/cases/${batchId}`);
                const view = await res.json();
                if (!res.ok) throw new Error(view.error || "batch not found");
                batchView = view;
                const runs = allBatchRuns();
                if (wantedRunLabel) {
                    const want = runs.find(r => r.label === wantedRunLabel || (r.case_ids || []).includes(wantedRunLabel));
                    if (want) { activeRunId = want.run_id; tabPinned = true; }
                    wantedRunLabel = null;
                }
                if (!tabPinned || !runs.some(r => r.run_id === activeRunId)) {
                    const first = view.setup && (view.status === "setup" || view.status === "setup_failed") ? view.setup : view.runs[0];
                    activeRunId = first ? first.run_id : null;
                }
                renderTabs();
                let data = null;
                if (activeRunId) {
                    const r = await fetch(`/api/run/${activeRunId}`);
                    if (r.ok) { data = await r.json(); updateStepStates(data, activeRunId); }
                }
                const waiting = runs.filter(r => r.waiting_manual);
                if (waiting.length) {
                    const w = waiting[0];
                    showManualOverlay(w.run_id, { ...w.manual, case_label: w.label === "setup" ? "Setup" : w.label, more_waiting: waiting.length - 1 });
                } else {
                    hideManualOverlay();
                }
                const finished = view.runs.filter(r => ["completed", "aborted", "stopped", "error"].includes(r.status)).length;
                if (view.active) {
                    runStatus.className = "run-status-badge running";
                    if (waiting.length) runStatus.textContent = `${waiting.length} case${waiting.length === 1 ? "" : "s"} waiting for you`;
                    else if (view.status === "setup") runStatus.textContent = "Running the shared setup...";
                    else runStatus.textContent = `${view.paused ? "Paused" : "Running"} ${finished}/${view.runs.length} runs`;
                    pauseBtn.classList.toggle("hidden", view.paused);
                    resumeBtn.classList.toggle("hidden", !view.paused);
                } else {
                    clearInterval(batchTimer); batchTimer = null;
                    runBtn.disabled = false;
                    pauseBtn.classList.add("hidden"); resumeBtn.classList.add("hidden"); stopBtn.classList.add("hidden");
                    closeStopConfirm();
                    hideManualOverlay();
                    const c = view.summary || {};
                    if (view.status === "setup_failed") {
                        runStatus.textContent = "Setup did not finish, so no case was run";
                        runStatus.className = "run-status-badge error";
                    } else if (view.stop_requested) {
                        runStatus.textContent = "■ Stopped";
                        runStatus.className = "run-status-badge stopped";
                    } else if (view.cases.length) {
                        const bad = (c.fail || 0) + (c.error || 0) + (c.not_run || 0);
                        runStatus.textContent = `${bad ? "✗" : "✓"} ${c.pass || 0} passed, ${c.fail || 0} failed${c.not_run ? `, ${c.not_run} not run` : ""}`;
                        runStatus.className = `run-status-badge ${bad ? "error" : "done"}`;
                    } else {
                        const status = view.runs[0] ? view.runs[0].status : "completed";
                        runStatus.textContent = status === "completed" ? "✓ Source flow finished" : `Source flow ${status}`;
                        runStatus.className = `run-status-badge ${status === "completed" ? "done" : "error"}`;
                    }
                    if (data) showResponses(data.results);
                }
            } catch (err) {
                clearInterval(batchTimer); batchTimer = null;
                runBtn.disabled = false;
                pauseBtn.classList.add("hidden"); resumeBtn.classList.add("hidden"); stopBtn.classList.add("hidden");
                hideManualOverlay();
                runStatus.textContent = err.message === "batch not found" ? "That test run is no longer available" : "Poll error";
                runStatus.className = "run-status-badge error";
            } finally {
                batchBusy = false;
            }
        };
        batchTimer = setInterval(tick, 1000);
        tick();
    }

    function statusClass(code) {
        if (code >= 200 && code < 300) return "2xx";
        if (code >= 300 && code < 400) return "3xx";
        if (code >= 400 && code < 500) return "4xx";
        if (code >= 500) return "5xx";
        return "err";
    }

    // One "key | value" row of a print_keys box; clicking the value copies it.
    function buildPkEntry(k, v) {
        const entry = document.createElement("div");
        entry.className = "pk-entry";
        entry.innerHTML = `<span class="pk-key-name" title="${esc(k)}">${esc(k)}</span><span class="pk-key-val" title="Copy value">${esc(String(v))}</span>`;
        const keyValue = entry.querySelector(".pk-key-val");
        const rawValue = String(v);
        keyValue.dataset.tooltip = rawValue;
        keyValue.title = rawValue;
        attachFloatingTooltip(keyValue);
        let copyTimer;
        keyValue.addEventListener("click", function() {
            const clipboard = navigator.clipboard;
            if (!clipboard || typeof clipboard.writeText !== "function") {
                keyValue.dataset.tooltip = "Copy failed";
                keyValue.title = "Copy failed";
                keyValue._refreshTooltip();
                return;
            }
            clipboard.writeText(rawValue).then(() => {
                keyValue.classList.add("pk-copied");
                keyValue.dataset.tooltip = "Copied";
                keyValue.title = "Copied";
                keyValue._refreshTooltip();
                clearTimeout(copyTimer);
                copyTimer = setTimeout(() => {
                    keyValue.classList.remove("pk-copied");
                    keyValue.dataset.tooltip = rawValue;
                    keyValue.title = rawValue;
                    if (keyValue._refreshTooltip) keyValue._refreshTooltip();
                }, 1400);
            }).catch(() => {
                keyValue.dataset.tooltip = "Copy failed";
                keyValue.title = "Copy failed";
                keyValue._refreshTooltip();
            });
        });
    return entry;
    }
    // Live print_keys of the step that is running right now (updated on every polling attempt).
    function syncLivePrintKeys(row, live) {
        let wrap = row.querySelector(".live-pk");
        const sig = JSON.stringify([live.attempt, live.status_code, live.printed_keys]);
        if (wrap && wrap.dataset.sig === sig) return;
        if (!wrap) {
            wrap = document.createElement("div");
            wrap.className = "side-connector live-pk";
            wrap.addEventListener("click", (e) => e.stopPropagation());
            const line = document.createElement("div");
            line.className = "pk-line";
            wrap.appendChild(line);
            const content = document.createElement("div");
            content.className = "side-content";
            content.appendChild(document.createElement("div"));
            wrap.appendChild(content);
            row.appendChild(wrap);
        }
        wrap.dataset.sig = sig;
        const pkBox = document.createElement("div");
        pkBox.className = "pk-box pk-box-live";
        const pkHeader = document.createElement("div");
        pkHeader.className = "pk-header";
        const code = live.status_code > 0 ? `HTTP ${live.status_code}` : "Value";
        pkHeader.innerHTML = `<span><span class="pk-live-dot"></span>Live · #${esc(String(live.attempt))}</span><span>${esc(code)}</span>`;
        pkBox.appendChild(pkHeader);
        for (const [k, v] of Object.entries(live.printed_keys || {})) {
            const entry = buildPkEntry(k, v);
            if (v === "—" || v === undefined || v === null) entry.classList.add("pk-pending");
            pkBox.appendChild(entry);
        }
        wrap.querySelector(".side-content").replaceChildren(pkBox);
    }
    // ── Delay countdown on the waiting step's card ───────────
    // The server publishes data.delay = {step_index, seconds, remaining} while a step waits out its delay.
    // Between polls the ring and the number keep counting locally; a paused run freezes them.
    const RING_C = 2 * Math.PI * 19;
    let delayTimer = null;
    function clearDelayTimer() {
        if (!delayTimer) return;
        clearInterval(delayTimer.tick);
        delayTimer.el.remove();
        delayTimer.box.classList.remove("has-delay-timer");
        delayTimer = null;
    }
    function syncDelayTimer(data) {
        const d = data && data.status === "running" ? data.delay : null;
        const box = d && d.remaining > 0 && d.step_index === (data.results || []).length ? stepBoxes[d.step_index] : null;
        if (!box) { clearDelayTimer(); return; }
        if (!delayTimer || delayTimer.box !== box) {
            clearDelayTimer();
            const el = document.createElement("div");
            el.className = "step-delay-timer";
            el.setAttribute("role", "timer");
            el.innerHTML = `<svg viewBox="0 0 46 46" aria-hidden="true"><circle class="step-delay-track" cx="23" cy="23" r="19"/>` +
                `<circle class="step-delay-ring" cx="23" cy="23" r="19" stroke-dasharray="${RING_C}" stroke-dashoffset="0"/></svg>` +
                `<span class="step-delay-num"></span><span class="step-delay-label">delay</span>`;
            box.appendChild(el);
            box.classList.add("has-delay-timer");
            delayTimer = { box, el, shown: null, tick: setInterval(renderDelayTimer, 200) };
        }
        delayTimer.total = Math.max(Number(d.seconds) || 0, d.remaining);
        delayTimer.remaining = d.remaining;
        delayTimer.at = performance.now();
        delayTimer.paused = !!data.paused;
        renderDelayTimer();
    }
    function renderDelayTimer() {
        const t = delayTimer;
        if (!t) return;
        const left = Math.max(0, t.remaining - (t.paused ? 0 : (performance.now() - t.at) / 1000));
        const secs = Math.ceil(left);
        const label = secs >= 60 ? `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, "0")}` : String(secs);
        const num = t.el.querySelector(".step-delay-num");
        if (t.shown !== label) {
            num.textContent = label;
            num.classList.remove("tick");
            void num.offsetWidth; // restart the tick animation
            num.classList.add("tick");
            t.el.setAttribute("aria-label", `${secs} second${secs === 1 ? "" : "s"} until this step runs`);
            t.shown = label;
        }
        t.el.classList.toggle("is-long", secs >= 60);
        t.el.classList.toggle("is-paused", t.paused);
        t.el.querySelector(".step-delay-ring").setAttribute("stroke-dashoffset", String(RING_C * (1 - left / (t.total || 1))));
    }

    function updateStepStates(data, runId) {
        syncDelayTimer(data);
        const results = data.results;
        stepBoxes.forEach((box, i) => {
            box.className = box.className.replace(/\bstate-\w+/g, "");
            let el = box.querySelector(".step-result-indicator"); if (el) el.remove();
            el = box.querySelector(".step-status-code"); if (el) el.remove();

            const row = box.parentElement;
            row.querySelectorAll(".retry-side-connector").forEach(el => el.remove());
            row.parentElement.classList.remove("has-retry-stacked");
            // Side panels (printed keys / evaluation message) are kept between polls, but they must
            // be rebuilt when the step's data changes, e.g. after Retry, or dropped when the step has no result yet.
            const shown = i < results.length ? results[i] : null;
            const pkSig = shown && shown.printed_keys ? JSON.stringify(shown.printed_keys) : "";
            const evalSig = shown && shown.eval_message ? JSON.stringify(shown.eval_message) : "";
            row.querySelectorAll(".side-connector:not(.live-pk)").forEach(el => { if (el.dataset.sig !== pkSig) el.remove(); });
            row.querySelectorAll(".eval-side-connector").forEach(el => { if (el.dataset.sig !== evalSig) el.remove(); });
            const live = (data.status === "running" && data.live && data.live.step_index === i && i >= results.length) ? data.live : null;
            if (live) syncLivePrintKeys(row, live);
            else row.querySelectorAll(".live-pk").forEach(el => el.remove());

            if (i < results.length) {
                const r = results[i];
                if (r.stopped) { box.classList.add("state-skipped"); addIndicator(box, "■", "skipped"); }
                else if (r.skipped) { box.classList.add("state-skipped"); addIndicator(box, "—", "skipped"); }
                else if (r.success) { box.classList.add("state-passed"); addIndicator(box, "✓", "passed"); }
                else { box.classList.add("state-failed"); addIndicator(box, "✗", "failed"); }
                if (r.status_code && r.status_code > 0) {
                    const sc = document.createElement("span");
                    sc.className = `step-status-code status-${statusClass(r.status_code)}`;
                    sc.textContent = r.status_code;
                    box.appendChild(sc);
                }

                // Render evaluation messages to the left and printed keys to the right.
                // The two surfaces stay independent so each can be bounded and scrolled.
                const hasPK = r.printed_keys && Object.keys(r.printed_keys).some(k => {
                    const v = r.printed_keys[k];
                    return v !== undefined && v !== null && v !== "" && v !== "—" && v !== "null";
                });
                const hasMsg = r.eval_message;

                if (hasMsg && !row.querySelector(".eval-side-connector")) {
                    const evalWrap = document.createElement("div");
                    evalWrap.className = "eval-side-connector";
                    evalWrap.dataset.sig = evalSig;
                    evalWrap.addEventListener("click", (e) => e.stopPropagation());
                    const evalContent = document.createElement("div");
                    evalContent.className = "eval-side-content";
                    const evalBox = document.createElement("div");
                    evalBox.className = "eval-box";
                    const msg = document.createElement("div");
                    msg.className = `eval-msg eval-msg-${r.eval_message.type}`;
                    msg.textContent = r.eval_message.text;
                    evalBox.appendChild(msg);
                    evalContent.appendChild(evalBox);
                    const evalLine = document.createElement("div");
                    evalLine.className = "eval-line";
                    evalWrap.appendChild(evalContent);
                    evalWrap.appendChild(evalLine);
                    row.insertBefore(evalWrap, box);
                }

                if (hasPK && !row.querySelector(".side-connector")) {
                    const wrap = document.createElement("div");
                    wrap.className = "side-connector";
                    wrap.dataset.sig = pkSig;
                    wrap.addEventListener("click", (e) => e.stopPropagation());

                    const line = document.createElement("div");
                    line.className = "pk-line";
                    wrap.appendChild(line);

                    const content = document.createElement("div");
                    content.className = "side-content";
                    const pkBox = document.createElement("div");
                    pkBox.className = "pk-box";
                    const pkHeader = document.createElement("div");
                    pkHeader.className = "pk-header";
                    pkHeader.innerHTML = "<span>Parameters</span><span>Value</span>";
                    pkBox.appendChild(pkHeader);

                    for (const [k, v] of Object.entries(r.printed_keys)) {
                        if (v === undefined || v === null || v === "—") continue;
                        const entry = buildPkEntry(k, v);
                        pkBox.appendChild(entry);
                    }
                    content.appendChild(pkBox);
                    wrap.appendChild(content);
                    row.appendChild(wrap);
                }

                if (data.retryable && runId && i === data.failed_step_index) {
                    const stacked = !!row.querySelector(".side-connector");
                    row.appendChild(buildRetryConnector(runId, stacked));
                    // A stacked Retry sits under the card; make room so it does not cover the "Step N" label or the Add Step pill.
                    row.parentElement.classList.toggle("has-retry-stacked", stacked);
                }
            } else if (data.status === "running" && i === results.length) {
                if (data.waiting_manual) {
                    box.classList.add("state-manual");
                    addIndicator(box, "✋", "manual");
                } else {
                    box.classList.add("state-running");
                }
            }
        });
    }

    // ── Retry a failed stop-on-fail step ─────────────────────
    function buildRetryConnector(runId, stacked) {
        const wrap = document.createElement("div");
        wrap.className = "retry-side-connector" + (stacked ? " retry-stacked" : "");
        wrap.addEventListener("click", (e) => e.stopPropagation());

        const line = document.createElement("div");
        line.className = "retry-line";
        wrap.appendChild(line);

        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "retry-btn";
        btn.title = "Retry this step and continue the chain with the existing context";
        btn.innerHTML = `<svg class="icon icon-sm" aria-hidden="true"><use href="#i-retry"/></svg><span>Retry</span>`;
        btn.addEventListener("click", async (e) => {
            e.stopPropagation();
            btn.disabled = true;
            btn.classList.add("retrying");
            try {
                const res = await fetch(`/api/run/${runId}/retry`, { method: "POST" });
                const data = await res.json();
                if (!res.ok || data.error) throw new Error(data.error || "Retry failed");
                resumeTrackingRun(runId);
            } catch (err) {
                btn.disabled = false;
                btn.classList.remove("retrying");
                runStatus.textContent = `Retry error: ${err.message}`;
                runStatus.className = "run-status-badge error";
            }
        });
        wrap.appendChild(btn);
        return wrap;
    }

    function resumeTrackingRun(runId) {
        if (batchId) {
            runBtn.disabled = true;
            responsePanel.classList.add("hidden");
            runStatus.textContent = "Retrying...";
            runStatus.className = "run-status-badge running";
            pauseBtn.classList.remove("hidden");
            resumeBtn.classList.add("hidden");
            showStopButton();
            pollBatch();
            return;
        }
        currentRunId = runId;
        runBtn.disabled = true;
        responsePanel.classList.add("hidden");
        runStatus.textContent = "Retrying...";
        runStatus.className = "run-status-badge running";
        pauseBtn.classList.remove("hidden");
        resumeBtn.classList.add("hidden");
        showStopButton();
        pollRunStatus(runId);
    }

    function addIndicator(box, text, cls) {
        const el = document.createElement("span");
        el.className = `step-result-indicator ${cls}`;
        el.textContent = text;
        box.appendChild(el);
    }

    // ── Response panel ───────────────────────────────────────
    function responseDisplayText(result) {
        return result.response_body || result.error || (result.manual ? "Manual step" : result.skipped ? "Skipped" : "—");
    }

    function responseDisplayTime(timestamp) {
        if (!timestamp) return "—";
        const date = new Date(timestamp);
        if (Number.isNaN(date.getTime())) return String(timestamp);
        return date.toLocaleString(undefined, {
            year: "numeric",
            month: "2-digit",
            day: "2-digit",
            hour: "2-digit",
            minute: "2-digit",
            second: "2-digit",
            hour12: false,
        });
    }

    function responseExportRows(results) {
        return results.map(result => [
            result.step_name || "",
            result.status_code > 0 ? result.status_code : (result.skipped ? "SKIP" : result.manual ? "—" : "ERR"),
            responseDisplayTime(result.executed_at),
            result.duration_ms > 0 ? `${result.duration_ms}ms` : "—",
            responseDisplayText(result),
        ]);
    }

    function csvCell(value) {
        return `"${String(value ?? "").replace(/"/g, '""')}"`;
    }

    function safeDownloadName(extension) {
        const name = String(CHAIN_DATA.name || "api-chain-run")
            .trim()
            .replace(/[^a-z0-9._-]+/gi, "-")
            .replace(/^-+|-+$/g, "") || "api-chain-run";
        const ctx = batchView ? activeRunEntry() : null;
        return `${name}${ctx ? "-" + String(ctx.label).replace(/[^a-z0-9._-]+/gi, "-") : ""}-step-responses.${extension}`;
    }

    function downloadResponseFile(content, filename, mimeType) {
        const blob = new Blob([content], { type: mimeType });
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = filename;
        document.body.appendChild(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 0);
    }

    function downloadResponsesCsv() {
        const ctx = batchView ? activeRunEntry() : null;
        const lead = ctx ? [ctx.label, ctx.changes || ""] : null;   // which case this is, and what it changed
        const rows = [
            [...(lead ? ["Case", "Changes"] : []), "Step", "Status", "Executed At", "Duration", "Response"],
            ...responseExportRows(currentResponseResults).map(row => (lead ? [...lead, ...row] : row)),
        ];
        const csv = rows.map(row => row.map(csvCell).join(",")).join("\r\n");
        downloadResponseFile(`\uFEFF${csv}`, safeDownloadName("csv"), "text/csv;charset=utf-8");
    }

    function showResponses(results) {
        currentResponseResults = Array.isArray(results) ? results : [];
        if (!currentResponseResults.length) return;
        responseList.innerHTML = "";
        const table = document.createElement("table");
        table.className = "response-table";
        table.innerHTML = `<thead><tr>
            <th class="col-step">Step</th>
            <th class="col-status">Status</th>
            <th class="col-executed">Executed At</th>
            <th class="col-time">Duration</th>
            <th>Response</th>
        </tr></thead>`;
        const tbody = document.createElement("tbody");
        results.forEach(r => {
            const sc = r.manual && !(r.status_code > 0) ? "none" : statusClass(r.status_code || -1);   // a manual step has no HTTP status
            const tr = document.createElement("tr");
            const tdStep = document.createElement("td");
            tdStep.className = "col-step";
            tdStep.textContent = r.step_name;
            tdStep.title = r.step_name;

            const tdStatus = document.createElement("td");
            tdStatus.className = `col-status s-${sc}`;
            tdStatus.textContent = r.status_code > 0 ? r.status_code : (r.skipped ? "SKIP" : "ERR");
            if (r.manual && !(r.status_code > 0)) tdStatus.textContent = "—";   // a manual step has no HTTP status

            const tdExecuted = document.createElement("td");
            tdExecuted.className = "col-executed";
            tdExecuted.textContent = responseDisplayTime(r.executed_at);
            tdExecuted.title = tdExecuted.textContent;

            const tdTime = document.createElement("td");
            tdTime.className = "col-time";
            tdTime.textContent = r.duration_ms > 0 ? r.duration_ms + "ms" : "—";

            const tdBody = document.createElement("td");
            tdBody.className = "col-body";
            const bodyText = responseDisplayText(r);
            tdBody.appendChild(renderBoundedValue(bodyText, { className: "response-value response-pre-wrap", label: "response" }));

            tr.appendChild(tdStep);
            tr.appendChild(tdStatus);
            tr.appendChild(tdExecuted);
            tr.appendChild(tdTime);
            tr.appendChild(tdBody);
            tbody.appendChild(tr);
        });
        table.appendChild(tbody);
        responseList.appendChild(table);
        responsePanel.classList.remove("hidden");
    }

    responseClose.addEventListener("click", () => responsePanel.classList.add("hidden"));
    responseDownloadCsv.addEventListener("click", downloadResponsesCsv);

    // ── Inline YAML Editor toggle ────────────────────────────
    const editToggleBtn = document.getElementById("edit-toggle-btn");
    const editorSaveBtn = document.getElementById("editor-save-btn");
    const editorCancelBtn = document.getElementById("editor-cancel-btn");
    const editorStatusEl = document.getElementById("editor-status");
    const flowViewSection = document.getElementById("flow-view-section");
    const editorSection = document.getElementById("editor-section");
    let editorMode = false;
    // ── Monaco Editor Setup ────────────────────────────
    let monacoEditor;
    const monacoContainer = document.getElementById("monaco-container");

    if (window.require) {
        require.config({ paths: { 'vs': 'https://cdnjs.cloudflare.com/ajax/libs/monaco-editor/0.45.0/min/vs' } });
        require(['vs/editor/editor.main'], function() {
            const isDark = document.documentElement.getAttribute('data-theme') === 'dark' || !document.documentElement.hasAttribute('data-theme');
            monacoEditor = monaco.editor.create(monacoContainer, {
                value: '',
                language: 'yaml',
                theme: isDark ? 'vs-dark' : 'vs',
                automaticLayout: true,
                fontSize: 13,
                fontFamily: "'SF Mono', 'Fira Code', 'Cascadia Code', monospace",
                lineHeight: 20,
                minimap: { enabled: false },
                scrollBeyondLastLine: false,
                padding: { top: 10 }
            });

            // Sync theme when data-theme attribute changes
            const observer = new MutationObserver(() => {
                const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
                monaco.editor.setTheme(isDark ? 'vs-dark' : 'vs');
            });
            observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
            window.addEventListener("keydown", (e) => {
                if ((e.ctrlKey || e.metaKey) && e.key === "s") {
                    if (editorMode) {
                        e.preventDefault();
                        editorSaveBtn.click();
                    }
                }
            });
        });
    }

    editToggleBtn.addEventListener("click", async () => {
        if (!editorMode) {
            try {
                const res = await fetch(`/api/flow/${FLOW_PATH}/raw`);
                const data = await res.json();
                if (monacoEditor) {
                  monacoEditor.setValue(data.content);
                }
            } catch (err) { return; }
            flowViewSection.classList.add("hidden");
            editorSection.classList.remove("hidden");
            editToggleBtn.classList.add("hidden");
            editorSaveBtn.classList.remove("hidden");
            editorCancelBtn.classList.remove("hidden");
            editorMode = true;
        }
    });

    editorCancelBtn.addEventListener("click", () => {
        editorSection.classList.add("hidden");
        flowViewSection.classList.remove("hidden");
        editToggleBtn.classList.remove("hidden");
        editorSaveBtn.classList.add("hidden");
        editorCancelBtn.classList.add("hidden");
        editorStatusEl.textContent = "";
        editorMode = false;
    });

    editorSaveBtn.addEventListener("click", async () => {
        if (!monacoEditor) return;
        editorStatusEl.textContent = "Saving...";
        editorStatusEl.className = "detail-save-status";
        try {
            const content = monacoEditor.getValue();
            const res = await fetch(`/api/flow/${FLOW_PATH}/save`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ content }),
            });
            const data = await res.json();
            if (data.success) {
                editorStatusEl.textContent = "Saved";
                editorStatusEl.className = "detail-save-status success";
                setTimeout(() => location.reload(), 1000);
            } else {
                editorStatusEl.textContent = data.error || "Failed";
                editorStatusEl.className = "detail-save-status error";
            }
        } catch (err) {
            editorStatusEl.textContent = err.message;
            editorStatusEl.className = "detail-save-status error";
        }
    });

    // Printed-key and evaluation panels hang beside their step and are taller than the gap between two steps.
    // Give a step with a panel enough height that its panel ends above the next step's panel.
    function fitSidePanels() {
        const nodes = [...document.querySelectorAll(".flow-canvas > .step-node")];
        const need = nodes.map((node) => {
            let h = 0;
            node.querySelectorAll(".side-connector, .eval-side-connector").forEach((panel) => {
                if (getComputedStyle(panel).position !== "absolute") return;   // stacked layout: the panel is in the flow
                const content = panel.querySelector(".side-content, .eval-side-content");
                const inner = content && content.firstElementChild;
                if (inner) h = Math.max(h, Math.min(content.offsetHeight, inner.offsetHeight));
            });
            const next = node.nextElementSibling;
            const arrow = next && next.classList.contains("step-arrow") ? next.offsetHeight : 0;
            return h ? Math.ceil(h + 14 - arrow) : 0;
        });
        nodes.forEach((node, i) => {
            const v = need[i] ? `${need[i]}px` : "";
            if (node.style.minHeight !== v) node.style.minHeight = v;
        });
    }
    (function watchSidePanels() {
        const canvas = document.querySelector(".flow-canvas");
        if (!canvas) return;
        let queued = false;
        new MutationObserver(() => {
            if (queued) return;
            queued = true;
            requestAnimationFrame(() => { queued = false; fitSidePanels(); });
        }).observe(canvas, { childList: true, subtree: true });
        window.addEventListener("resize", fitSidePanels);
    })();
    // ── Init ─────────────────────────────────────────────────
    renderFlow();
    renderSidebarSteps();
    const linked = new URLSearchParams(window.location.search);
    if (linked.get("batch")) attachBatch(linked.get("batch"), linked.get("run"));
    else if (linked.get("attach")) attachRun(linked.get("attach"));
    // ?attach=<run id>: follow a run that was started elsewhere (the Batch page), so it shows here as running.
    async function attachRun(runId) {
        try {
            const res = await fetch(`/api/run/${encodeURIComponent(runId)}`);
            if (!res.ok) return;
            const data = await res.json();
            currentRunId = runId;
            runBtn.disabled = true;
            runStatus.textContent = data.status === "running" ? "Running…" : "Loading results…";
            runStatus.className = "run-status-badge running";
            if (data.status === "running") { pauseBtn.classList.remove("hidden"); showStopButton(); }
            pollRunStatus(runId);
        } catch (_) { /* the flow opens as usual */ }
    }
})();
