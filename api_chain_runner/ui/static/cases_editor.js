/* cases_editor.js — add and edit test cases as a grid: one table per step, one row per payload */
(function () {
    const flow = window.ACRFlow;
    const modal = document.getElementById("cases-editor");
    const openBtn = document.getElementById("cases-edit");
    if (!flow || !modal || !openBtn) return;

    const { steps, flowPath, esc, setCasesInfo } = flow;
    const OPERATORS = ["equals", "not_equals", "contains", "not_contains", "greater_than", "greater_than_or_equal",
        "less_than", "less_than_or_equal", "starts_with", "ends_with", "is_null", "is_not_null"];
    const NO_VALUE = ["is_null", "is_not_null"];
    const OPERATOR_LABEL = { equals: "equals", not_equals: "does not equal", contains: "contains", not_contains: "does not contain",
        greater_than: ">", greater_than_or_equal: ">=", less_than: "<", less_than_or_equal: "<=", starts_with: "starts with",
        ends_with: "ends with", is_null: "is null", is_not_null: "is not null" };
    const KIND_LABEL = { query: "query", payload: "payload", files: "file", headers: "header" };

    const $ = (id) => document.getElementById(id);
    const stepsNav = $("ce-steps"), gridWrap = $("ce-grid"), stepTitle = $("ce-step-title");
    const setupSel = $("ce-setup"), setupNote = $("ce-setup-note"), statusEl = $("ce-status");
    const saveBtn = $("ce-save"), colMenu = $("ce-col-menu"), hintEl = $("ce-hint");

    let info = null;               // what the server last said about the cases file
    let setupCount = 0, savedSetupCount = 0;
    let model = {};                // step name -> { columns: [...], rows: [...] }
    let otherRows = [];            // cases that point at no known step: shown read-only
    let deleted = [];              // ids of existing cases the user removed
    let active = null;             // selected step name (or "__other__")
    let uid = 0;

    // ── field definitions of a step ──────────────────────────
    const decode = (t) => { try { return decodeURIComponent(t.replace(/\+/g, " ")); } catch (e) { return t; } };

    function fieldDefs(step) {
        const defs = [];
        const q = (step.url || "").indexOf("?");
        if (q >= 0) {
            const seen = new Set();
            step.url.slice(q + 1).split("#")[0].split("&").filter(Boolean).forEach(part => {
                const eq = part.indexOf("=");
                const name = decode(eq < 0 ? part : part.slice(0, eq));
                if (seen.has(name)) return;
                seen.add(name);
                defs.push({ kind: "query", name, original: eq < 0 ? "" : decode(part.slice(eq + 1)), type: "string" });
            });
        }
        const walk = (node, path) => {
            if (Array.isArray(node)) node.forEach((v, i) => walk(v, path.concat(i)));
            else if (node && typeof node === "object") Object.entries(node).forEach(([k, v]) => walk(v, path.concat(k)));
            else if (path.length) defs.push({
                kind: "payload", name: path.join("."),
                original: node === null || node === undefined ? "" : String(node),
                type: node === null || node === undefined ? "null" : typeof node,
            });
        };
        walk(step.payload, []);
        Object.entries(step.files || {}).forEach(([name, v]) => defs.push({
            kind: "files", name, original: Array.isArray(v) ? v.join(", ") : String(v), type: "string",
        }));
        Object.entries(step.headers || {}).forEach(([name, v]) => defs.push({ kind: "headers", name, original: String(v), type: "string" }));
        return defs;
    }

    const colId = (kind, name) => `${kind}:${name}`;

    function makeColumn(step, kind, name) {
        const def = fieldDefs(step).find(d => d.kind === kind && d.name === name);
        return { id: colId(kind, name), kind, name, original: def ? def.original : "", type: def ? def.type : "new" };
    }

    // ── text <-> value conversion ────────────────────────────
    function display(value) {
        if (value === null) return "null";
        if (typeof value === "string") return value;
        return JSON.stringify(value);
    }

    function coerce(col, text) {
        const t = text.trim();
        if (t === '""') return "";
        if (col.kind !== "payload") {
            if (col.kind === "files" && t.startsWith("[")) { try { return JSON.parse(t); } catch (e) { /* plain text */ } }
            return text.trim();
        }
        if (col.type === "string") return t;
        if (col.type === "boolean") return /^true$/i.test(t);
        if (col.type === "number") { const n = Number(t); return t !== "" && Number.isFinite(n) ? n : t; }
        // null / a field the payload does not have yet: take JSON-looking values as JSON
        if (/^(true|false|null)$/.test(t) || /^-?\d+(\.\d+)?$/.test(t) || /^[\[{]/.test(t)) { try { return JSON.parse(t); } catch (e) { /* plain text */ } }
        return t;
    }

    function parseStatus(text) {
        const t = text.trim();
        if (!t) return { value: null };
        const parts = t.split(/[\s,]+/).filter(Boolean);
        if (!parts.every(p => /^\d{3}$/.test(p))) return { error: "Status must be codes like 200 or 200, 201" };
        return { value: parts.map(Number) };
    }

    function checkText(c) {
        const op = OPERATOR_LABEL[c.operator] || c.operator;
        return `${c.key_path || "…"} ${op}${NO_VALUE.includes(c.operator) ? "" : " " + (c.value ?? "")}`.trim();
    }

    function checksCell(row) {
        const list = row.checkList;
        if (!list.length) return '<span class="ce-checks-empty">+ Add check</span>';
        return `<span class="ce-checks-text">${esc(checkText(list[0]))}</span>${list.length > 1 ? `<span class="ce-count">+${list.length - 1}</span>` : ""}`;
    }

    function checksFromRaw(raw) {
        return ((raw.expect || {}).body || []).map(b => ({
            key_path: String(b.key_path ?? ""), operator: b.operator || "equals", value: String(b.value ?? b.expected_value ?? ""),
        }));
    }

    function checksForSave(row) {
        const out = [];
        for (const c of row.checkList) {
            if (!c.key_path.trim() && !String(c.value).trim()) continue;      // an untouched entry
            if (!c.key_path.trim()) throw new Error("A body check needs a response key path");
            const check = { key_path: c.key_path.trim(), operator: c.operator };
            if (!NO_VALUE.includes(c.operator)) {
                if (!String(c.value).trim()) throw new Error(`Body check "${c.key_path.trim()}" needs an expected value`);
                check.value = String(c.value).trim();
            }
            out.push(check);
        }
        return out;
    }

    // ── cases <-> grid rows ──────────────────────────────────
    function rowFromCase(stepName, raw) {
        const own = (raw.changes && raw.changes[stepName]) || {};
        const touchesOthers = Object.keys(raw.changes || {}).some(k => k !== stepName);
        const odd = touchesOthers || !raw.step;   // a `steps` list is kept as written, so such rows stay editable
        const cells = {};
        ["query", "payload", "files", "headers"].forEach(kind => Object.entries(own[kind] || {}).forEach(([name, v]) => {
            cells[colId(kind, name)] = Array.isArray(v) ? JSON.stringify(v) : display(v);
        }));
        const expect = raw.expect || {};
        const status = Array.isArray(expect.status) ? expect.status.join(", ") : (expect.status === undefined ? "" : String(expect.status));
        const row = {
            uid: ++uid, id: String(raw.id), existing: true, locked: odd, title: raw.title || "", type: raw.type || "",
            cells, status, checkList: checksFromRaw(raw), error: "",
        };
        row.orig = snapshot(row);
        return row;
    }

    function snapshot(row) {
        return JSON.stringify([row.title, row.type, row.cells, row.status, row.checkList]);
    }

    function newRow() {
        return { uid: ++uid, id: "", existing: false, locked: false, title: "", type: "", cells: {}, status: "", checkList: [], error: "", orig: "" };
    }

    function isBlank(row) {
        return !row.title.trim() && !row.type && !row.status.trim() && !row.checkList.length
            && !Object.values(row.cells).some(v => v.trim());
    }

    function isDirty(row) {
        if (row.locked) return false;
        return row.existing ? snapshot(row) !== row.orig : !isBlank(row);
    }

    function rowToCase(stepName, row) {
        const cols = model[stepName].columns;
        const ch = {};
        for (const col of cols) {
            const text = row.cells[col.id];
            if (text === undefined || !text.trim()) continue;
            (ch[col.kind] || (ch[col.kind] = {}))[col.name] = coerce(col, text);
        }
        const st = parseStatus(row.status);
        if (st.error) throw new Error(st.error);
        const checks = checksForSave(row);
        const out = { step: stepName };
        if (row.id) out.id = row.id;
        if (row.title.trim()) out.title = row.title.trim();
        if (row.type) out.type = row.type;
        if (Object.keys(ch).length) out.changes = { [stepName]: ch };
        const expect = {};
        if (st.value) expect.status = st.value;
        if (checks.length) expect.body = checks;
        if (Object.keys(expect).length) out.expect = expect;
        return out;
    }

    // ── model ────────────────────────────────────────────────
    function buildModel() {
        setupCount = savedSetupCount = (info.setup || []).length;
        model = {};
        otherRows = [];
        deleted = [];
        steps.forEach(step => { model[step.name] = { columns: [], rows: [] }; });
        (info.raw || []).forEach(raw => {
            const stepName = raw.step;
            if (stepName && model[stepName]) {
                const row = rowFromCase(stepName, raw);
                model[stepName].rows.push(row);
                // every changed field becomes a column
                Object.keys(row.cells).forEach(id => {
                    const [kind, ...rest] = id.split(":");
                    const cols = model[stepName].columns;
                    if (!cols.some(c => c.id === id)) cols.push(makeColumn(steps.find(s => s.name === stepName), kind, rest.join(":")));
                });
            } else {
                const row = rowFromCase(stepName || "", raw);
                row.locked = true;
                otherRows.push(row);
            }
        });
    }

    const stepList = () => steps.slice(setupCount).filter(s => !s.manual);

    function activeEntry() {
        return active === "__other__" ? null : model[active];
    }

    // ── rendering ────────────────────────────────────────────
    function renderSetup() {
        const names = steps.map(s => s.name);
        setupSel.innerHTML = names.map((_, n) => `<option value="${n}">${n === 0 ? "None" : `First ${n} step${n === 1 ? "" : "s"}`}</option>`).join("");
        setupSel.value = String(Math.min(setupCount, names.length - 1));
        setupNote.textContent = setupCount
            ? `${names.slice(0, setupCount).join(", ")} run once and every case starts from their responses.`
            : "No shared setup: every case runs all the steps itself.";
    }

    function renderSteps() {
        stepsNav.innerHTML = "";
        const add = (name, label, method, count) => {
            const b = document.createElement("button");
            b.type = "button";
            b.className = "ce-step" + (name === active ? " active" : "");
            b.innerHTML = `<span class="nav-step-method method-${esc(method)}">${esc(method)}</span><span class="ce-step-name">${esc(label)}</span>${count ? `<span class="ce-count">${count}</span>` : ""}`;
            b.addEventListener("click", () => { active = name; renderAll(); });
            stepsNav.appendChild(b);
        };
        stepList().forEach(s => add(s.name, s.name, (s.method || "GET").toUpperCase(), (model[s.name] ? model[s.name].rows.length : 0)));
        if (otherRows.length) add("__other__", "Other cases", "", otherRows.length);
    }

    function inputHtml(row, col, locked) {
        const value = row.cells[col.id] || "";
        const ph = col.original !== "" ? col.original : (col.type === "new" ? "new value" : "");
        return `<td class="ce-td"><input class="ce-cell${value.trim() ? " is-changed" : ""}" data-uid="${row.uid}" data-col="${esc(col.id)}" value="${esc(value)}" placeholder="${esc(ph)}" title="${esc(ph ? "Source value: " + ph + ". Leave empty to keep it." : "Leave empty to keep the source value.")}" ${locked ? "disabled" : ""} spellcheck="false" autocomplete="off"></td>`;
    }

    function renderGrid() {
        const entry = activeEntry();
        const rows = active === "__other__" ? otherRows : (entry ? entry.rows : []);
        const cols = entry ? entry.columns : [];
        stepTitle.textContent = active === "__other__" ? "Cases that point at no step of this flow (edit them in the file)" : (active || "");
        $("ce-add-row").disabled = active === "__other__" || !active;
        $("ce-add-col").disabled = active === "__other__" || !active;
        if (!active) { gridWrap.innerHTML = '<div class="ce-empty">This flow has no steps after the shared setup.</div>'; hintEl.textContent = ""; return; }

        const head = `<tr><th class="ce-th ce-th-id">ID</th><th class="ce-th ce-th-title">Title</th><th class="ce-th">Type</th>
            ${cols.map(c => `<th class="ce-th ce-th-field"><span class="ce-kind ce-kind-${c.kind}">${KIND_LABEL[c.kind]}</span><span class="ce-colname" title="${esc(c.name)}">${esc(c.name)}</span><button type="button" class="ce-col-x" data-col="${esc(c.id)}" aria-label="Remove column ${esc(c.name)}">×</button></th>`).join("")}
            <th class="ce-th ce-th-status">Expected status</th><th class="ce-th ce-th-checks">Body checks</th><th class="ce-th ce-th-actions"></th></tr>`;
        const body = rows.map(r => `<tr class="ce-row${r.locked ? " is-locked" : ""}${r.error ? " has-error" : ""}" data-uid="${r.uid}">
            <td class="ce-td ce-td-id"><span class="ce-id">${r.id ? esc(r.id) : '<em>auto</em>'}</span></td>
            <td class="ce-td"><input class="ce-title-input" data-uid="${r.uid}" data-field="title" value="${esc(r.title)}" placeholder="What this payload tests" ${r.locked ? "disabled" : ""}></td>
            <td class="ce-td"><select class="ce-type" data-uid="${r.uid}" data-field="type" ${r.locked ? "disabled" : ""}>
                ${["", "positive", "negative"].map(t => `<option value="${t}"${r.type === t ? " selected" : ""}>${t || "—"}</option>`).join("")}</select></td>
            ${cols.map(c => inputHtml(r, c, r.locked)).join("")}
            <td class="ce-td"><input class="ce-cell ce-status-in" data-uid="${r.uid}" data-field="status" value="${esc(r.status)}" placeholder="200" ${r.locked ? "disabled" : ""}></td>
            <td class="ce-td"><button type="button" class="ce-checks-btn" data-uid="${r.uid}" ${r.locked ? "disabled" : ""} title="Click to add or change the checks on the response body">${checksCell(r)}</button></td>
            <td class="ce-td ce-td-actions">${r.locked ? '<span class="ce-lock" title="Changes steps other than this one. Edit it in the cases file.">file</span>' : `
                <button type="button" class="ce-act" data-act="dup" data-uid="${r.uid}" title="Duplicate this payload" aria-label="Duplicate"><svg class="icon icon-sm"><use href="#i-copy"/></svg></button>
                <button type="button" class="ce-act ce-act-del" data-act="del" data-uid="${r.uid}" title="Delete this payload" aria-label="Delete"><svg class="icon icon-sm"><use href="#i-trash"/></svg></button>`}</td>
        </tr>${r.error ? `<tr class="ce-error-row"><td colspan="99">${esc(r.error)}</td></tr>` : ""}`).join("");
        gridWrap.innerHTML = rows.length
            ? `<table class="ce-table"><thead>${head}</thead><tbody>${body}</tbody></table>`
            : `<div class="ce-empty">No payloads for <strong>${esc(active)}</strong> yet. Click <strong>Add payload</strong>, then use <strong>Column</strong> to pick the query params, payload fields or files this step's payloads change.</div>`;
        hintEl.textContent = active === "__other__" ? "" : "Empty cells keep the source value. Typed values replace it for that row only. Click a Body checks cell to add checks; all of them must pass.";
        wireGrid();
    }

    function renderAll() {
        if (!active || (active !== "__other__" && !stepList().some(s => s.name === active))) {
            active = stepList()[0] ? stepList()[0].name : (otherRows.length ? "__other__" : null);
        }
        renderSetup();
        renderSteps();
        renderGrid();
        refresh();
    }

    function wireGrid() {
        gridWrap.querySelectorAll("input[data-uid], select[data-uid]").forEach(el => {
            const onChange = () => {
                const row = findRow(Number(el.dataset.uid));
                if (!row) return;
                if (el.dataset.col) row.cells[el.dataset.col] = el.value;
                else row[el.dataset.field] = el.value;
                row.error = "";
                if (statusEl.classList.contains("bad")) setStatus("");
                el.classList.toggle("is-changed", !!(el.dataset.col && el.value.trim()));
                refresh();
            };
            el.addEventListener("input", onChange);
            el.addEventListener("change", onChange);
        });
        gridWrap.querySelectorAll(".ce-checks-btn").forEach(btn => btn.addEventListener("click", (e) => {
            e.stopPropagation();
            const row = findRow(Number(btn.dataset.uid));
            if (row) openChecks(row, btn);
        }));
        gridWrap.onscroll = closeChecks;
        gridWrap.querySelectorAll("[data-act]").forEach(btn => btn.addEventListener("click", () => {
            const row = findRow(Number(btn.dataset.uid));
            if (!row) return;
            const entry = activeEntry();
            if (btn.dataset.act === "del") {
                entry.rows = entry.rows.filter(r => r !== row);
                if (row.existing) deleted.push(row.id);
            } else {
                const copy = { ...newRow(), title: row.title, type: row.type, cells: { ...row.cells }, status: row.status,
                    checkList: row.checkList.map(c => ({ ...c })) };
                entry.rows.splice(entry.rows.indexOf(row) + 1, 0, copy);
            }
            renderAll();
        }));
        gridWrap.querySelectorAll(".ce-col-x").forEach(btn => btn.addEventListener("click", () => {
            const entry = activeEntry();
            entry.columns = entry.columns.filter(c => c.id !== btn.dataset.col);
            entry.rows.forEach(r => { delete r.cells[btn.dataset.col]; });
            renderAll();
        }));
    }

    function findRow(id) {
        for (const e of Object.values(model)) { const r = e.rows.find(x => x.uid === id); if (r) return r; }
        return otherRows.find(x => x.uid === id) || null;
    }

    // ── body checks: the same entries as a step's Conditions ──
    const pop = $("ce-checks-pop");
    let popRow = null, popBtn = null;

    function checkEntryHtml(c, i) {
        const needsValue = !NO_VALUE.includes(c.operator);
        return `<div class="ce-check-entry" data-i="${i}">
            <label class="poll-label">Response Key Path</label>
            <input class="detail-editable-input" data-f="key_path" value="${esc(c.key_path)}" placeholder="e.g. status.value" spellcheck="false" autocomplete="off">
            <label class="poll-label">Operator</label>
            <select class="detail-select" data-f="operator">${flow.operatorOptions(c.operator)}</select>
            <label class="poll-label"${needsValue ? "" : " hidden"}>Expected Value</label>
            <input class="detail-editable-input" data-f="value" value="${esc(c.value)}" placeholder="e.g. SUCCESS" spellcheck="false" autocomplete="off"${needsValue ? "" : " hidden"}>
            <button type="button" class="btn-icon-only condition-remove ce-check-x" data-rm="${i}" title="Remove check" aria-label="Remove check">×</button>
        </div>`;
    }

    function renderChecks() {
        const list = popRow.checkList;
        pop.innerHTML = `<div class="ce-pop-head"><strong>Body checks</strong><span>${esc(popRow.id || "new payload")} · every check must pass</span></div>
            <div class="toggle-section ce-pop-body">
                ${list.length ? list.map(checkEntryHtml).join("") : '<div class="polling-empty">Not configured</div>'}
                <button type="button" class="btn btn-ghost btn-sm ce-check-add" style="margin-top:0.4rem">+ Add Check</button>
            </div>
            <div class="ce-pop-foot"><button type="button" class="rp-btn rp-btn-sm ce-pop-done">Done</button></div>`;
        pop.querySelectorAll(".ce-check-entry").forEach(entry => {
            const c = list[Number(entry.dataset.i)];
            entry.querySelectorAll("[data-f]").forEach(el => {
                const apply = () => {
                    c[el.dataset.f] = el.value;
                    if (el.dataset.f === "operator") { renderChecks(); }
                    popRow.error = "";
                    popBtn.innerHTML = checksCell(popRow);
                    if (statusEl.classList.contains("bad")) setStatus("");
                    refresh();
                };
                el.addEventListener(el.tagName === "SELECT" ? "change" : "input", apply);
            });
        });
        pop.querySelectorAll("[data-rm]").forEach(b => b.addEventListener("click", () => {
            list.splice(Number(b.dataset.rm), 1);
            popBtn.innerHTML = checksCell(popRow);
            renderChecks();
            refresh();
        }));
        pop.querySelector(".ce-check-add").addEventListener("click", () => {
            list.push({ key_path: "", operator: "equals", value: "" });
            popBtn.innerHTML = checksCell(popRow);
            renderChecks();
            refresh();
            const inputs = pop.querySelectorAll('[data-f="key_path"]');
            inputs[inputs.length - 1].focus();
        });
        pop.querySelector(".ce-pop-done").addEventListener("click", closeChecks);
    }

    function placeChecks() {
        const r = popBtn.getBoundingClientRect();
        const width = 330;
        pop.style.width = `${width}px`;
        pop.style.left = `${Math.max(8, Math.min(r.left, window.innerWidth - width - 8))}px`;
        const below = window.innerHeight - r.bottom;
        if (below < 300 && r.top > below) { pop.style.top = "auto"; pop.style.bottom = `${window.innerHeight - r.top + 4}px`; pop.style.maxHeight = `${r.top - 16}px`; }
        else { pop.style.bottom = "auto"; pop.style.top = `${r.bottom + 4}px`; pop.style.maxHeight = `${Math.max(220, below - 16)}px`; }
    }

    function openChecks(row, btn) {
        if (popRow === row && !pop.classList.contains("hidden")) { closeChecks(); return; }
        popRow = row; popBtn = btn;
        renderChecks();
        pop.classList.remove("hidden");
        placeChecks();
        const first = pop.querySelector('[data-f="key_path"]') || pop.querySelector(".ce-check-add");
        if (first) first.focus();
    }

    function closeChecks() {
        pop.classList.add("hidden");
        popRow = popBtn = null;
    }
    document.addEventListener("mousedown", (e) => {
        if (!pop.classList.contains("hidden") && !e.target.closest("#ce-checks-pop") && !e.target.closest(".ce-checks-btn")) closeChecks();
    });
    window.addEventListener("resize", () => { if (!pop.classList.contains("hidden")) placeChecks(); });

    // ── columns menu ─────────────────────────────────────────
    function openColMenu() {
        const step = steps.find(s => s.name === active);
        const entry = activeEntry();
        if (!step || !entry) return;
        const used = new Set(entry.columns.map(c => c.id));
        const defs = fieldDefs(step).filter(d => !used.has(colId(d.kind, d.name)));
        const groups = ["query", "payload", "files", "headers"].map(kind => {
            const items = defs.filter(d => d.kind === kind);
            return items.length ? `<div class="ce-menu-group">${KIND_LABEL[kind]}</div>${items.map(d => `<button type="button" class="ce-menu-item" data-kind="${kind}" data-name="${esc(d.name)}"><span>${esc(d.name)}</span><small>${esc(d.original.length > 28 ? d.original.slice(0, 27) + "…" : d.original)}</small></button>`).join("")}` : "";
        }).join("");
        colMenu.innerHTML = `${groups || '<div class="ce-menu-empty">Every field of this step is already a column.</div>'}
            <div class="ce-menu-group">Custom field</div>
            <div class="ce-menu-custom"><select id="ce-custom-kind"><option value="payload">payload</option><option value="query">query</option><option value="headers">header</option><option value="files">file</option></select>
            <input id="ce-custom-name" type="text" placeholder="path, e.g. owner.age" autocomplete="off" spellcheck="false"><button type="button" id="ce-custom-add" class="rp-btn rp-btn-sm">Add</button></div>`;
        colMenu.classList.remove("hidden");
        colMenu.querySelectorAll(".ce-menu-item").forEach(b => b.addEventListener("click", () => addColumn(b.dataset.kind, b.dataset.name)));
        const addCustom = () => {
            const name = $("ce-custom-name").value.trim();
            if (name) addColumn($("ce-custom-kind").value, name);
        };
        $("ce-custom-add").addEventListener("click", addCustom);
        $("ce-custom-name").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); addCustom(); } });
    }

    function addColumn(kind, name) {
        const entry = activeEntry();
        const step = steps.find(s => s.name === active);
        if (!entry.columns.some(c => c.id === colId(kind, name))) entry.columns.push(makeColumn(step, kind, name));
        colMenu.classList.add("hidden");
        renderAll();
    }

    function closeColMenu() { colMenu.classList.add("hidden"); }

    // ── saving ───────────────────────────────────────────────
    function collect() {
        const upserts = [];
        let bad = false;
        Object.entries(model).forEach(([stepName, entry]) => {
            entry.rows.forEach(row => {
                if (!isDirty(row)) return;
                try { upserts.push(rowToCase(stepName, row)); row.error = ""; }
                catch (e) { row.error = e.message; bad = true; }
            });
        });
        return { upserts, bad };
    }

    function pendingCount() {
        let n = deleted.length + (setupCount !== savedSetupCount ? 1 : 0);
        Object.values(model).forEach(e => e.rows.forEach(r => { if (isDirty(r)) n++; }));
        return n;
    }

    function refresh() {
        const n = pendingCount();
        saveBtn.disabled = n === 0;
        if (!statusEl.classList.contains("ok") && !statusEl.classList.contains("bad")) {
            statusEl.textContent = n ? `${n} unsaved change${n === 1 ? "" : "s"}` : "";
            statusEl.className = "env-status" + (n ? " warn" : "");
        }
    }

    function setStatus(text, kind) {
        statusEl.textContent = text;
        statusEl.className = "env-status" + (kind ? ` ${kind}` : "");
    }

    async function save() {
        if (saveBtn.disabled) return;
        const { upserts, bad } = collect();
        if (bad) { renderGrid(); setStatus("Fix the highlighted rows first", "bad"); return; }
        const body = { upsert: upserts, delete: deleted };
        if (setupCount !== savedSetupCount) body.setup = steps.slice(0, setupCount).map(s => s.name);
        saveBtn.disabled = true;
        setStatus("Saving…");
        try {
            const res = await fetch(`/api/flow/${flowPath}/cases/save`, {
                method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.error || "Could not save");
            const n = upserts.length + deleted.length;
            info = data;
            buildModel();
            setCasesInfo(data);
            renderAll();
            setStatus(`Saved ${n || "the"} change${n === 1 ? "" : "s"}${data.saved_ids && data.saved_ids.length ? ` (${data.saved_ids.join(", ")})` : ""}`, "ok");
            setTimeout(() => { if (statusEl.classList.contains("ok")) { setStatus(""); refresh(); } }, 4000);
        } catch (err) {
            setStatus(err.message, "bad");
            saveBtn.disabled = false;
        }
    }

    // ── open / close ─────────────────────────────────────────
    async function open() {
        setStatus("Loading…");
        modal.classList.remove("hidden");
        try {
            const res = await fetch(`/api/flow/${flowPath}/cases`);
            info = await res.json();
            if (!res.ok) throw new Error(info.error || "Could not load the cases");
        } catch (err) {
            setStatus(err.message, "bad");
            return;
        }
        $("ce-file").textContent = info.file || "";
        buildModel();
        active = null;
        setStatus("");
        renderAll();
    }

    function close(force) {
        if (!force && info && pendingCount() && !window.confirm("Discard your unsaved changes?")) return;
        modal.classList.add("hidden");
        closeColMenu();
        closeChecks();
    }

    openBtn.addEventListener("click", open);
    $("ce-close").addEventListener("click", () => close(false));
    $("ce-cancel").addEventListener("click", () => close(false));
    modal.addEventListener("mousedown", (e) => { if (e.target === modal) close(false); });
    saveBtn.addEventListener("click", save);
    $("ce-add-row").addEventListener("click", () => {
        const entry = activeEntry();
        if (!entry) return;
        entry.rows.push(newRow());
        renderAll();
        const inputs = gridWrap.querySelectorAll(".ce-title-input");
        if (inputs.length) inputs[inputs.length - 1].focus();
    });
    $("ce-add-col").addEventListener("click", (e) => {
        e.stopPropagation();
        if (colMenu.classList.contains("hidden")) openColMenu(); else closeColMenu();
    });
    document.addEventListener("click", (e) => { if (!colMenu.classList.contains("hidden") && !e.target.closest(".ce-menu-wrap")) closeColMenu(); });
    setupSel.addEventListener("change", () => { setupCount = Number(setupSel.value); active = null; renderAll(); });

    window.addEventListener("keydown", (e) => {
        if (modal.classList.contains("hidden")) return;
        if (e.key === "Escape") {
            e.preventDefault(); e.stopImmediatePropagation();
            if (!pop.classList.contains("hidden")) closeChecks();
            else if (!colMenu.classList.contains("hidden")) closeColMenu(); else close(false);
        } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
            e.preventDefault(); e.stopImmediatePropagation(); save();
        }
    }, true);
})();
