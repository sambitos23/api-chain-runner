/* cases_page.js — the Test cases page: one row per test case, one column per step.
 *
 * A cell holds what that case changes in that step (query, payload, files, headers). One cell per row can
 * also hold the check: the expected status and body checks for that step's response. Ticked rows run as a
 * batch (POST /api/cases/run); while they run, every cell shows that step's live result for its case.
 */
(function () {
    const table = document.getElementById("tc-table");
    if (!table || typeof CHAIN_DATA === "undefined") return;

    const steps = CHAIN_DATA.steps || [];
    const stepByName = Object.fromEntries(steps.map((s, i) => [s.name, { ...s, index: i }]));
    const $ = (id) => document.getElementById(id);
    const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

    const OPERATORS = [
        ["equals", "Equals"], ["not_equals", "Not equals"], ["contains", "Contains"], ["not_contains", "Does not contain"],
        ["greater_than", "Greater than"], ["greater_than_or_equal", "Greater than or equal"], ["less_than", "Less than"],
        ["less_than_or_equal", "Less than or equal"], ["starts_with", "Starts with"], ["ends_with", "Ends with"],
        ["is_null", "Is null"], ["is_not_null", "Is not null"],
    ];
    const OP_SHORT = { equals: "=", not_equals: "≠", contains: "contains", not_contains: "lacks", greater_than: ">",
        greater_than_or_equal: "≥", less_than: "<", less_than_or_equal: "≤", starts_with: "starts", ends_with: "ends",
        is_null: "is null", is_not_null: "not null" };
    const NO_VALUE = ["is_null", "is_not_null"];
    const KINDS = ["query", "payload", "files", "headers"];
    const KIND_LABEL = { query: "query", payload: "payload", files: "file", headers: "header" };
    const KIND_GROUP = { query: "Query params", payload: "Payload", files: "Files", headers: "Headers" };
    const OUTCOME_LABEL = { pass: "Pass", fail: "Fail", not_run: "Not run", error: "Error", done: "Ran", pending: "Running" };
    const BATCH_KEY = `acr-tc-batch:${FLOW_PATH}`;

    // ── state ────────────────────────────────────────────────
    let info = null;                 // last GET /api/flow/<f>/cases
    let rows = [];                   // one per case, in file order
    let deleted = [];                // ids of saved cases removed here (sent on save)
    let setupCount = 0, savedSetupCount = 0;
    let uid = 0;
    const selected = new Set();      // row uids
    const picked = new Set();        // "uid:stepIndex": cells picked with Ctrl/Cmd (run only these steps, this time only)
    let lastTicked = null;
    let drawer = null;               // { uid, step, tab }
    // Changes tab shows the step's whole request as one JSON document. The choice is kept in the browser, so it
    // stays the same for every case and step and after a reload, until it is switched again.
    const JSON_MODE_KEY = "acr-tc-json-mode";
    let jsonMode = false;
    try { jsonMode = localStorage.getItem(JSON_MODE_KEY) === "1"; } catch (e) { /* storage blocked: the choice lasts until reload */ }
    function setJsonMode(on) {
        jsonMode = on;
        try { localStorage.setItem(JSON_MODE_KEY, on ? "1" : "0"); } catch (e) { /* ignore */ }
    }
    let batch = null;                // { id, view, started, setupCount }
    let pollTimer = null, polling = false;
    let filter = "all";
    const bodyCache = new Map();     // run_id -> { sig, results }
    const later = new Set();         // manual steps the user put off ("run:seq")
    let cellEls = {}, rowEls = {};

    // ── fields of a step (same rules as the run-values popup) ─
    const decode = (t) => { try { return decodeURIComponent(t.replace(/\+/g, " ")); } catch (e) { return t; } };
    const defsCache = new Map();
    function fieldDefs(step) {
        if (defsCache.has(step.name)) return defsCache.get(step.name);
        const defs = [];
        const url = step.url || "";
        const q = url.indexOf("?");
        if (q >= 0) {
            const seen = new Set();
            url.slice(q + 1).split("#")[0].split("&").filter(Boolean).forEach(part => {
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
        Object.entries(step.files || {}).forEach(([name, v]) => defs.push({ kind: "files", name, original: Array.isArray(v) ? v.join(", ") : String(v), type: "string" }));
        Object.entries(step.headers || {}).forEach(([name, v]) => defs.push({ kind: "headers", name, original: String(v), type: "string" }));
        defsCache.set(step.name, defs);
        return defs;
    }
    const isSetup = (i) => i < setupCount;
    const pickKey = (uid, i) => `${uid}:${i}`;
    const isManual = (step) => !!step.manual;
    const canChange = (i) => !isSetup(i) && !isManual(steps[i]);

    // ── text <-> values ──────────────────────────────────────
    function display(value) {
        if (value === null) return "null";
        if (typeof value === "string") return value;
        return JSON.stringify(value);
    }
    // A value typed in the JSON editor keeps its exact JSON type (a "30" stays text, a 30 stays a number);
    // r.exact remembers it for as long as the cell text is unchanged.
    const exactKey = (stepName, key) => stepName + "\u0000" + key;
    const cellText = (v) => v === "" ? '""' : display(v);
    function cellValue(r, stepName, key, def, text) {
        const ex = r.exact && r.exact[exactKey(stepName, key)];
        if (ex && ex.text === String(text)) return ex.value;
        return coerce(key.split(":")[0], def ? def.type : "new", String(text));
    }
    function coerce(kind, type, text) {
        const t = text.trim();
        if (t === '""') return "";
        if (kind !== "payload") {
            if (kind === "files" && t.startsWith("[")) { try { return JSON.parse(t); } catch (e) { /* plain text */ } }
            return t;
        }
        if (type === "string") return t;
        if (type === "boolean") return /^true$/i.test(t);
        if (type === "number") { const n = Number(t); return t !== "" && Number.isFinite(n) ? n : t; }
        if (/^(true|false|null)$/.test(t) || /^-?\d+(\.\d+)?$/.test(t) || /^[[{]/.test(t)) { try { return JSON.parse(t); } catch (e) { /* plain text */ } }
        return t;
    }
    function parseStatus(text) {
        const t = String(text || "").trim();
        if (!t) return { value: null };
        const parts = t.split(/[\s,]+/).filter(Boolean);
        if (!parts.every(p => /^\d{3}$/.test(p))) return { error: "Expected status must be codes like 200 or 400, 422" };
        return { value: parts.map(Number) };
    }

    // ── rows <-> cases ───────────────────────────────────────
    function snap(r) { return JSON.stringify([r.title, r.type, r.changes, r.graded, r.status, r.checks]); }
    function blankRow() {
        return { uid: ++uid, id: "", existing: false, title: "", type: "", changes: {}, graded: "", status: "", checks: [], only: null, error: "", orig: "" };
    }
    function rowFromRaw(raw) {
        const changes = {}, exact = {};
        Object.entries(raw.changes || {}).forEach(([stepName, spec]) => {
            const cells = {};
            KINDS.forEach(kind => Object.entries((spec || {})[kind] || {}).forEach(([name, v]) => {
                const key = `${kind}:${name}`;
                cells[key] = Array.isArray(v) ? JSON.stringify(v) : cellText(v);
                exact[exactKey(stepName, key)] = { text: cells[key], value: v };      // saved back as written until the cell is edited
            }));
            if (Object.keys(cells).length) changes[stepName] = cells;
        });
        const expect = raw.expect || {};
        const status = Array.isArray(expect.status) ? expect.status.join(", ") : (expect.status == null ? "" : String(expect.status));
        const checks = (expect.body || []).map(b => ({ key_path: String(b.key_path ?? ""), operator: b.operator || "equals", value: String(b.value ?? b.expected_value ?? "") }));
        const row = {
            uid: ++uid, id: String(raw.id), existing: true, title: raw.title ? String(raw.title) : "", type: raw.type ? String(raw.type) : "",
            changes, exact, graded: raw.step ? String(raw.step) : "", status, checks, only: Array.isArray(raw.steps) ? raw.steps.map(String) : null, error: "",
        };
        row.orig = snap(row);
        return row;
    }
    const isDirty = (r) => !r.existing || snap(r) !== r.orig;
    function checksForSave(r) {
        const out = [];
        for (const c of r.checks) {
            if (!c.key_path.trim() && !String(c.value).trim()) continue;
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
    function rowToCase(r) {
        const out = {};
        if (r.id) out.id = r.id;
        if (r.title.trim()) out.title = r.title.trim();
        if (r.type) out.type = r.type;
        if (r.graded) out.step = r.graded;
        const ch = {};
        Object.entries(r.changes).forEach(([stepName, cells]) => {
            const step = stepByName[stepName];
            const defs = step ? fieldDefs(step) : [];
            Object.entries(cells).forEach(([key, text]) => {
                if (text === undefined || !String(text).trim()) return;
                const [kind, ...rest] = key.split(":");
                const name = rest.join(":");
                const def = defs.find(d => d.kind === kind && d.name === name);
                ((ch[stepName] ||= {})[kind] ||= {})[name] = cellValue(r, stepName, key, def, text);
            });
        });
        if (Object.keys(ch).length) out.changes = ch;
        const st = parseStatus(r.status);
        if (st.error) throw new Error(st.error);
        const checks = checksForSave(r);
        if ((st.value || checks.length) && !r.graded) throw new Error("Pick the step whose response this case checks");
        const expect = {};
        if (st.value) expect.status = st.value;
        if (checks.length) expect.body = checks;
        if (Object.keys(expect).length) out.expect = expect;
        return out;
    }
    const changeCount = (r, stepName) => Object.values(r.changes[stepName] || {}).filter(v => String(v).trim()).length;
    const rowLabel = (r) => r.id || "New case";

    function buildRows() {
        setupCount = savedSetupCount = (info.setup || []).length;
        rows = (info.raw || []).map(rowFromRaw);
        deleted = [];
    }

    // ── table ────────────────────────────────────────────────
    function methodOf(step) { return step.manual ? "MANUAL" : (step.browser ? "BROWSER" : String(step.method || "GET").toUpperCase()); }

    function headHtml() {
        const all = rows.length && rows.every(r => selected.has(r.uid));
        return `<thead><tr>
            <th class="tc-th tc-th-case" scope="col"><label class="tc-all"><input type="checkbox" id="tc-all" class="rp-check" ${all ? "checked" : ""} aria-label="Tick every test case"><span>Test Cases</span></label></th>
            ${steps.map((s, i) => `<th class="tc-th tc-th-step${isSetup(i) ? " is-setup" : ""}${isManual(s) ? " is-manual" : ""}" scope="col" data-step="${i}" title="${esc(s.name)}${s.url ? "\n" + esc(s.url) : ""}${isSetup(i) ? "" : "\nCtrl/Cmd + click to run only this step"}">
                <span class="tc-th-top"><span class="tc-th-n">${i + 1}</span><span class="nav-step-method method-${esc(methodOf(s))}">${esc(methodOf(s))}</span>${isSetup(i) ? '<span class="tc-th-tag">setup</span>' : ""}</span>
                <span class="tc-th-name">${esc(s.name)}</span></th>`).join("")}
        </tr></thead>`;
    }

    function chipsHtml(r, i) {
        const step = steps[i];
        if (isSetup(i)) return '<span class="tc-cell-note">shared setup</span>';
        if (isManual(step)) return '<span class="tc-cell-note">manual</span>';
        const cells = r.changes[step.name] || {};
        const entries = Object.entries(cells).filter(([, v]) => String(v).trim());
        let html = "";
        if (r.only && !r.only.includes(step.name)) html += '<span class="tc-cell-note" title="This case runs only some steps (steps: in the file)">not in this case</span>';
        entries.slice(0, 3).forEach(([key, v]) => {
            const [kind, ...rest] = key.split(":");
            const name = rest.join(":");
            const short = name.split(".").slice(-1)[0];
            html += `<span class="tc-chip kind-${esc(kind)}" title="${esc(KIND_LABEL[kind] || kind)} ${esc(name)} = ${esc(v)}"><b>${esc(short)}</b><span>${esc(String(v).length > 18 ? String(v).slice(0, 17) + "…" : v)}</span></span>`;
        });
        if (entries.length > 3) html += `<span class="tc-chip tc-chip-more">+${entries.length - 3}</span>`;
        if (r.graded === step.name) {
            const parts = [];
            const st = parseStatus(r.status);
            if (st.value) parts.push(st.value.join("/"));
            const n = r.checks.filter(c => c.key_path.trim()).length;
            if (n) parts.push(`${n} check${n === 1 ? "" : "s"}`);
            html += `<span class="tc-target" title="This case is checked on this step"><svg class="icon icon-sm"><use href="#i-target"/></svg>${esc(parts.length ? "expects " + parts.join(" · ") : "checked here")}</span>`;
        }
        if (!html) html = '<span class="tc-cell-empty" aria-hidden="true">+ change</span>';
        return html;
    }

    function rowHtml(r, n) {
        const dirty = isDirty(r);
        const type = (r.type || "").toLowerCase();
        return `<tr class="tc-row${selected.has(r.uid) ? " is-selected" : ""}${r.error ? " has-error" : ""}" data-uid="${r.uid}">
            <td class="tc-td tc-td-case">
                <div class="tc-case">
                    <input type="checkbox" class="rp-check tc-check" data-uid="${r.uid}" ${selected.has(r.uid) ? "checked" : ""} aria-label="Run ${esc(rowLabel(r))}">
                    <div class="tc-case-main">
                        <div class="tc-case-top">
                            <span class="tc-id${r.id ? "" : " is-new"}">${esc(rowLabel(r))}</span>
                            <button type="button" class="tc-type${type ? " type-" + esc(type) : ""}" data-uid="${r.uid}" title="Click to mark it positive, negative or neither">${esc(r.type || "type")}</button>
                            <span class="tc-dirty${dirty ? "" : " hidden"}" title="Not saved yet">●</span>
                        </div>
                        <input class="tc-title" data-uid="${r.uid}" value="${esc(r.title)}" placeholder="What this case tests" spellcheck="false" autocomplete="off" aria-label="Title of ${esc(rowLabel(r))}">
                        ${r.error ? `<div class="tc-row-error">${esc(r.error)}</div>` : ""}
                    </div>
                    <div class="tc-row-acts">
                        <button type="button" class="tc-act" data-act="dup" data-uid="${r.uid}" title="Duplicate this case" aria-label="Duplicate"><svg class="icon icon-sm"><use href="#i-copy"/></svg></button>
                        <button type="button" class="tc-act tc-act-del" data-act="del" data-uid="${r.uid}" title="Delete this case" aria-label="Delete"><svg class="icon icon-sm"><use href="#i-trash"/></svg></button>
                    </div>
                </div>
            </td>
            ${steps.map((s, i) => `<td class="tc-td tc-cell${isSetup(i) ? " is-setup" : ""}${isManual(s) ? " is-manual" : ""}${changeCount(r, s.name) ? " has-changes" : ""}${r.graded === s.name ? " is-graded" : ""}${picked.has(pickKey(r.uid, i)) ? " is-picked" : ""}" data-uid="${r.uid}" data-step="${i}">
                <button type="button" class="tc-cell-btn" data-uid="${r.uid}" data-step="${i}" data-r="${n}" data-c="${i}" aria-label="${esc(rowLabel(r))}, ${esc(s.name)}">
                    <span class="tc-cell-edit">${chipsHtml(r, i)}</span>
                    <span class="tc-run"></span>
                </button></td>`).join("")}
        </tr>`;
    }

    function renderTable() {
        const empty = !rows.length;
        $("tc-empty").classList.toggle("hidden", !empty);
        $("tc-table-wrap").classList.toggle("hidden", empty);
        $("tc-hint").classList.toggle("hidden", empty);
        table.innerHTML = empty ? "" : `${headHtml()}<tbody>${rows.map(rowHtml).join("")}</tbody>`;
        cellEls = {}; rowEls = {};
        table.querySelectorAll("tr.tc-row").forEach(tr => { rowEls[tr.dataset.uid] = tr; });
        table.querySelectorAll("td.tc-cell").forEach(td => { (cellEls[td.dataset.uid] ||= [])[Number(td.dataset.step)] = td; });
        syncAllBox();
        updateRunOverlay();
        applyFilter();
        markOpenCell();
        updatePickUI();
    }

    function refreshRow(r) {
        const tr = rowEls[r.uid];
        if (!tr) return;
        const idx = rows.indexOf(r);
        const tmp = document.createElement("tbody");
        tmp.innerHTML = rowHtml(r, idx);
        const fresh = tmp.firstElementChild;
        const focusedTitle = document.activeElement && document.activeElement.classList.contains("tc-title") && tr.contains(document.activeElement);
        tr.replaceWith(fresh);
        rowEls[r.uid] = fresh;
        cellEls[r.uid] = [];
        fresh.querySelectorAll("td.tc-cell").forEach(td => { cellEls[r.uid][Number(td.dataset.step)] = td; });
        if (focusedTitle) { const t = fresh.querySelector(".tc-title"); t.focus(); t.setSelectionRange(t.value.length, t.value.length); }
        updateRowRun(r);
        applyFilter();
        markOpenCell();
    }

    function refreshCell(r, i) {
        const td = cellEls[r.uid] && cellEls[r.uid][i];
        if (!td) return;
        td.classList.toggle("has-changes", !!changeCount(r, steps[i].name));
        td.classList.toggle("is-graded", r.graded === steps[i].name);
        td.querySelector(".tc-cell-edit").innerHTML = chipsHtml(r, i);
    }

    function markDirty(r) {
        if (r) {
            r.error = "";
            const dot = rowEls[r.uid] && rowEls[r.uid].querySelector(".tc-dirty");
            if (dot) dot.classList.toggle("hidden", !isDirty(r));
        }
        updateCounts();
    }

    // ── counts, save button, run button ──────────────────────
    function pendingCount() {
        return rows.filter(isDirty).length + deleted.length + (setupCount !== savedSetupCount ? 1 : 0);
    }
    function updateCounts() {
        const n = rows.length;
        $("tc-count").textContent = `${n} test case${n === 1 ? "" : "s"}${setupCount ? ` · setup: ${steps.slice(0, setupCount).map(s => s.name).join(", ")}` : ""}`;
        const p = pendingCount();
        $("tc-save").disabled = !p;
        $("tc-save-label").textContent = p ? `Save ${p} change${p === 1 ? "" : "s"}` : "Saved";
        const status = $("tc-save-status");
        if (!status.classList.contains("error") && !status.classList.contains("success") && status.textContent !== "Saving…") status.textContent = "";
        const k = [...selected].filter(id => rows.some(r => r.uid === id)).length;
        const active = !!(batch && batch.view && batch.view.active);
        const run = $("tc-run");
        run.disabled = !k || active || !!(info && info.error && !rows.length);
        run.title = k ? (p ? "Saves your changes, then runs the ticked cases" : "Run the ticked cases") : "Tick the test cases you want to run";
        const cells = rows.filter(r => selected.has(r.uid)).reduce((n, r) => n + pickedSteps(r).length, 0);
        $("tc-run-label").textContent = k ? `Run ${k} case${k === 1 ? "" : "s"}${cells ? ` · ${cells} picked cell${cells === 1 ? "" : "s"}` : ""}` : "Run cases";
    }
    function syncAllBox() {
        const box = $("tc-all");
        if (!box) return;
        const k = rows.filter(r => selected.has(r.uid)).length;
        box.checked = !!rows.length && k === rows.length;
        box.indeterminate = k > 0 && k < rows.length;
    }
    function setSaveStatus(text, kind) {
        const el = $("tc-save-status");
        el.textContent = text || "";
        el.className = "detail-save-status" + (kind ? ` ${kind}` : "");
    }

    // ── selection ────────────────────────────────────────────
    function tick(r, on, shift) {
        if (shift && lastTicked !== null) {
            const a = rows.findIndex(x => x.uid === lastTicked), b = rows.indexOf(r);
            if (a >= 0 && b >= 0) {
                rows.slice(Math.min(a, b), Math.max(a, b) + 1).forEach(x => { if (on) selected.add(x.uid); else selected.delete(x.uid); });
            }
        } else if (on) selected.add(r.uid); else selected.delete(r.uid);
        lastTicked = r.uid;
        rows.forEach(x => {
            const tr = rowEls[x.uid];
            if (!tr) return;
            tr.classList.toggle("is-selected", selected.has(x.uid));
            tr.querySelector(".tc-check").checked = selected.has(x.uid);
        });
        syncAllBox();
        updateCounts();
    }

    // ── table events (delegated once) ────────────────────────
    table.addEventListener("click", (e) => {
        const t = e.target;
        if (suppressClick) { suppressClick = false; e.preventDefault(); return; }
        if (e.ctrlKey || e.metaKey) {
            const target = pickTarget(t);
            if (target) { e.preventDefault(); togglePickFromEvent(target); return; }
        }
        if (t.id === "tc-all") {
            const on = t.checked;
            selected.clear();
            if (on) rows.forEach(r => selected.add(r.uid));
            rows.forEach(r => { const tr = rowEls[r.uid]; if (tr) { tr.classList.toggle("is-selected", on); tr.querySelector(".tc-check").checked = on; } });
            syncAllBox(); updateCounts();
            return;
        }
        if (t.classList.contains("tc-check")) {
            const r = findRow(t.dataset.uid);
            if (r) tick(r, t.checked, e.shiftKey);
            return;
        }
        const typeBtn = t.closest(".tc-type");
        if (typeBtn) {
            const r = findRow(typeBtn.dataset.uid);
            const order = ["", "positive", "negative"];
            const cur = order.indexOf((r.type || "").toLowerCase());
            r.type = order[(cur + 1) % order.length];
            typeBtn.textContent = r.type || "type";
            typeBtn.className = "tc-type" + (r.type ? " type-" + r.type : "");
            markDirty(r);
            return;
        }
        const act = t.closest(".tc-act");
        if (act) {
            const r = findRow(act.dataset.uid);
            if (act.dataset.act === "dup") duplicateRow(r); else deleteRow(r);
            return;
        }
        const wait = t.closest(".tc-wait-btn");
        if (wait) { e.stopPropagation(); openManual(wait.dataset.run); return; }
        const cell = t.closest(".tc-cell-btn");
        if (cell) { openDrawer(Number(cell.dataset.uid), Number(cell.dataset.step)); return; }
    });
    table.addEventListener("input", (e) => {
        if (!e.target.classList.contains("tc-title")) return;
        const r = findRow(e.target.dataset.uid);
        if (!r) return;
        r.title = e.target.value;
        markDirty(r);
        if (drawer && drawer.uid === r.uid) $("tc-drawer-case").textContent = caseHeading(r);
    });
    table.addEventListener("keydown", (e) => {
        const cell = e.target.closest && e.target.closest(".tc-cell-btn");
        if (!cell) return;
        const moves = { ArrowLeft: [0, -1], ArrowRight: [0, 1], ArrowUp: [-1, 0], ArrowDown: [1, 0] };
        const m = moves[e.key];
        if (!m) return;
        e.preventDefault();
        const next = table.querySelector(`.tc-cell-btn[data-r="${Number(cell.dataset.r) + m[0]}"][data-c="${Number(cell.dataset.c) + m[1]}"]`);
        if (next) { next.focus(); if (drawer) openDrawer(Number(next.dataset.uid), Number(next.dataset.step), drawer.tab); }
    });

    const findRow = (id) => rows.find(r => r.uid === Number(id)) || null;

    // ── picking steps (Ctrl/Cmd + click or drag): run only those steps, this time only ──
    // Nothing here is saved to the cases file. A case with picked cells runs just those steps after the
    // shared setup; ticked cases without picks run every step.
    let suppressClick = false;
    let lastPickToggle = 0;
    const pickedSteps = (r) => steps.map((_, i) => i).filter(i => picked.has(pickKey(r.uid, i)));
    function pickTarget(el) {
        const cell = el.closest && el.closest(".tc-cell-btn");
        if (cell) return { cell: { uid: Number(cell.dataset.uid), step: Number(cell.dataset.step) } };
        const th = el.closest && el.closest("th.tc-th-step");
        if (th) return { column: Number(th.dataset.step) };
        return null;
    }
    function ensureTicked(r) {
        if (selected.has(r.uid)) return;
        selected.add(r.uid);
        const tr = rowEls[r.uid];
        if (tr) { tr.classList.add("is-selected"); tr.querySelector(".tc-check").checked = true; }
    }
    function togglePickFromEvent(target) {
        const now = Date.now();
        if (now - lastPickToggle < 300) return;       // macOS sends Ctrl+click as a context menu and a click
        lastPickToggle = now;
        if (target.cell) {
            const r = findRow(target.cell.uid), i = target.cell.step;
            if (!r) return;
            if (isSetup(i)) { toast(`${steps[i].name} is part of the shared setup. It runs once for everyone, so it cannot be picked.`); return; }
            const key = pickKey(r.uid, i);
            if (picked.has(key)) picked.delete(key); else { picked.add(key); ensureTicked(r); }
        } else {
            const i = target.column;
            if (isSetup(i)) { toast(`${steps[i].name} is part of the shared setup. It runs once for everyone, so it cannot be picked.`); return; }
            const visible = rows.filter(r => rowEls[r.uid] && !rowEls[r.uid].classList.contains("hidden"));
            const all = visible.length > 0 && visible.every(r => picked.has(pickKey(r.uid, i)));
            visible.forEach(r => { if (all) picked.delete(pickKey(r.uid, i)); else { picked.add(pickKey(r.uid, i)); ensureTicked(r); } });
        }
        syncAllBox();
        updatePickUI();
    }
    function clearPicks() { picked.clear(); updatePickUI(); }

    // What the picked steps need that is not picked: values from earlier steps, and the step the case is checked on.
    const refCache = new Map();
    function refsOf(step) {
        if (!refCache.has(step.name)) {
            const text = JSON.stringify([step.url, step.headers, step.payload, step.files, step.condition, step.instruction]);
            const out = new Set();
            for (const m of text.matchAll(/\$\{([A-Za-z0-9_-]+)\./g)) if (m[1] !== "vars" && stepByName[m[1]]) out.add(m[1]);
            refCache.set(step.name, [...out]);
        }
        return refCache.get(step.name);
    }
    function pickWarnings() {
        const notes = new Map();
        rows.forEach(r => {
            const set = new Set(pickedSteps(r));
            if (!set.size) return;
            set.forEach(i => refsOf(steps[i]).forEach(name => {
                const j = stepByName[name].index;
                if (j < i && j >= setupCount && !set.has(j)) {
                    const key = `${steps[i].name}|${name}`;
                    (notes.get(key) || notes.set(key, { text: `${steps[i].name} reads a value from ${name}, which is not picked`, who: [] }).get(key)).who.push(rowLabel(r));
                }
            }));
            const g = r.graded && stepByName[r.graded];
            if (g && g.index >= setupCount && !set.has(g.index)) {
                const key = `check|${r.graded}`;
                (notes.get(key) || notes.set(key, { text: `the check is on ${r.graded}, which is not picked, so it reports Not run`, who: [] }).get(key)).who.push(rowLabel(r));
            }
        });
        return [...notes.values()].map(n => `${n.who.slice(0, 3).join(", ")}${n.who.length > 3 ? ` +${n.who.length - 3}` : ""}: ${n.text}`);
    }

    function updatePickUI() {
        const live = new Set(rows.map(r => r.uid));
        [...picked].forEach(k => { const [u, i] = k.split(":").map(Number); if (!live.has(u) || isSetup(i)) picked.delete(k); });
        rows.forEach(r => (cellEls[r.uid] || []).forEach((td, i) => { if (td) td.classList.toggle("is-picked", picked.has(pickKey(r.uid, i))); }));
        const visible = rows.filter(r => rowEls[r.uid] && !rowEls[r.uid].classList.contains("hidden"));
        table.querySelectorAll("th.tc-th-step").forEach(th => {
            const i = Number(th.dataset.step);
            th.classList.toggle("is-picked", !isSetup(i) && visible.length > 0 && visible.every(r => picked.has(pickKey(r.uid, i))));
        });
        const bar = $("tc-pickbar");
        const withPicks = rows.filter(r => pickedSteps(r).length);
        document.body.classList.toggle("tc-has-picks", withPicks.length > 0);
        if (!withPicks.length) { bar.classList.add("hidden"); bar.innerHTML = ""; updateCounts(); return; }
        const cells = withPicks.reduce((n, r) => n + pickedSteps(r).length, 0);
        const names = [...new Set(withPicks.flatMap(r => pickedSteps(r).map(i => steps[i].name)))];
        const warns = pickWarnings();
        bar.classList.remove("hidden");
        bar.innerHTML = `<span class="tc-pick-main"><b>${cells} cell${cells === 1 ? "" : "s"} picked</b> · ${withPicks.length} case${withPicks.length === 1 ? "" : "s"} will run only ${names.length === 1 ? "this step" : "these steps"} (after the shared setup): ${esc(names.slice(0, 4).join(", "))}${names.length > 4 ? ` +${names.length - 4}` : ""}. Ticked cases with nothing picked run every step. Nothing is saved to the file.</span>
            <button type="button" class="btn btn-ghost btn-sm" id="tc-pick-clear">Clear <kbd>Esc</kbd></button>
            ${warns.length ? `<span class="tc-pick-warn"><svg class="icon icon-sm"><use href="#i-alert"/></svg><span>${warns.slice(0, 3).map(esc).join(" · ")}${warns.length > 3 ? ` · +${warns.length - 3} more` : ""}</span></span>` : ""}`;
        bar.querySelector("#tc-pick-clear").addEventListener("click", clearPicks);
        updateCounts();
    }

    // Ctrl/Cmd + drag draws a box; every step cell it touches is picked (added to what is picked already).
    (function setupMarquee() {
        const wrap = $("tc-table-wrap");
        const SKIP = "input, select, textarea, a, .tc-type, .tc-act, .tc-check, .tc-all, .tc-wait-btn";
        let press = null, start = null, last = null, box = null, base = null, active = false, scroller = null;
        // The box is anchored in the table's own coordinates (start), not on screen, so it keeps its corner
        // while the table scrolls under it and the cells that scrolled out of view stay picked.
        // visible() is the part of the table you can see: not under the sticky case column or header, nor past the scrollbars.
        function visible() {
            const wr = wrap.getBoundingClientRect();
            const caseTh = table.querySelector("th.tc-th-case"), head = table.querySelector("thead");
            return {
                left: Math.max(wr.left + wrap.clientLeft, caseTh ? caseTh.getBoundingClientRect().right : -Infinity),
                right: wr.left + wrap.clientLeft + wrap.clientWidth,
                top: Math.max(wr.top + wrap.clientTop, head ? head.getBoundingClientRect().bottom : -Infinity),
                bottom: wr.top + wrap.clientTop + wrap.clientHeight,
            };
        }
        const clampTo = (p, v) => ({ x: Math.min(Math.max(p.x, v.left), v.right), y: Math.min(Math.max(p.y, v.top), v.bottom) });
        function toContent(p) {
            const wr = wrap.getBoundingClientRect();
            return { x: p.x - wr.left + wrap.scrollLeft, y: p.y - wr.top + wrap.scrollTop };
        }
        function hits(r) {                                  // r is in table coordinates
            const out = [];
            const wr = wrap.getBoundingClientRect();
            table.querySelectorAll("td.tc-cell").forEach(td => {
                const i = Number(td.dataset.step);
                if (isSetup(i) || td.parentElement.classList.contains("hidden")) return;
                const b = td.getBoundingClientRect();
                const l = b.left - wr.left + wrap.scrollLeft, t = b.top - wr.top + wrap.scrollTop;
                if (l + b.width > r.left && l < r.right && t + b.height > r.top && t < r.bottom) out.push(pickKey(td.dataset.uid, i));
            });
            return out;
        }
        function update() {
            if (!active || !last) return;
            const vis = visible();
            const a = start, b = toContent(clampTo(last, vis));
            const r = { left: Math.min(a.x, b.x), top: Math.min(a.y, b.y), right: Math.max(a.x, b.x), bottom: Math.max(a.y, b.y) };
            // Draw only the part of the box that is on screen.
            const wr = wrap.getBoundingClientRect();
            const sx = wr.left - wrap.scrollLeft, sy = wr.top - wrap.scrollTop;
            const l = Math.max(r.left + sx, vis.left), t = Math.max(r.top + sy, vis.top);
            const rt = Math.min(r.right + sx, vis.right), bt = Math.min(r.bottom + sy, vis.bottom);
            Object.assign(box.style, { left: l + "px", top: t + "px", width: Math.max(0, rt - l) + "px", height: Math.max(0, bt - t) + "px" });
            picked.clear();
            base.forEach(k => picked.add(k));
            hits(r).forEach(k => picked.add(k));
            updatePickUI();
        }
        function edgeScroll() {
            if (!active || !last) return;
            const vis = visible(), m = 40, step = 18;
            if (last.x > vis.right - m) wrap.scrollLeft += step; else if (last.x < vis.left + m) wrap.scrollLeft -= step;
            if (last.y > vis.bottom - m) wrap.scrollTop += step; else if (last.y < vis.top + m) wrap.scrollTop -= step;
            update();
        }
        function move(e) {
            if (!start) return;
            last = { x: e.clientX, y: e.clientY };
            if (!active) {
                if (Math.hypot(last.x - press.x, last.y - press.y) < 5) return;
                active = true;
                box = document.createElement("div");
                box.className = "select-marquee";
                document.body.appendChild(box);
                document.addEventListener("selectstart", noSelect);
                wrap.addEventListener("scroll", update);          // wheel or trackpad scrolling while dragging
                scroller = setInterval(edgeScroll, 40);
            }
            update();
            const sel = window.getSelection && window.getSelection();
            if (sel && sel.removeAllRanges) sel.removeAllRanges();
        }
        const noSelect = (e) => e.preventDefault();
        function finish() {
            if (!start) return;
            window.removeEventListener("pointermove", move);
            window.removeEventListener("pointerup", finish);
            window.removeEventListener("pointercancel", finish);
            document.removeEventListener("selectstart", noSelect);
            wrap.removeEventListener("scroll", update);
            clearInterval(scroller);
            if (active) {
                suppressClick = true;                   // the click that follows a drag must not open a cell
                setTimeout(() => { suppressClick = false; }, 50);
                rows.forEach(r => { if (pickedSteps(r).length) ensureTicked(r); });
                syncAllBox();
                updatePickUI();
            }
            if (box) box.remove();
            press = start = last = box = base = scroller = null; active = false;
        }
        wrap.addEventListener("pointerdown", (e) => {
            if (e.button !== 0 || !(e.ctrlKey || e.metaKey) || e.target.closest(SKIP)) return;
            press = last = { x: e.clientX, y: e.clientY };
            start = toContent(clampTo(press, visible()));
            base = new Set(picked);
            window.addEventListener("pointermove", move);
            window.addEventListener("pointerup", finish);
            window.addEventListener("pointercancel", finish);
        });
        // macOS reports Ctrl+click as a right click: pick instead of opening the browser menu.
        wrap.addEventListener("contextmenu", (e) => {
            if (!e.ctrlKey) return;
            const target = pickTarget(e.target);
            if (!target) return;
            e.preventDefault();
            togglePickFromEvent(target);
        });
    })();

    function addRow(focus = true) {
        const r = blankRow();
        rows.push(r);
        selected.add(r.uid);
        renderTable();
        if (focus) {
            const input = rowEls[r.uid] && rowEls[r.uid].querySelector(".tc-title");
            if (input) { input.focus(); input.scrollIntoView({ block: "nearest" }); }
        }
        return r;
    }
    function duplicateRow(r) {
        const copy = { ...blankRow(), title: r.title ? `${r.title} (copy)` : "", type: r.type, changes: JSON.parse(JSON.stringify(r.changes)), exact: { ...(r.exact || {}) },
            graded: r.graded, status: r.status, checks: r.checks.map(c => ({ ...c })) };
        rows.splice(rows.indexOf(r) + 1, 0, copy);
        renderTable();
        toast(`Duplicated ${rowLabel(r)}. Change a cell to make the copy different.`);
    }
    function deleteRow(r) {
        const at = rows.indexOf(r);
        rows.splice(at, 1);
        selected.delete(r.uid);
        if (r.existing) deleted.push(r.id);
        if (drawer && drawer.uid === r.uid) closeDrawer();
        renderTable();
        toast(`Deleted ${rowLabel(r)}. It leaves the file when you save.`, "Undo", () => {
            rows.splice(Math.min(at, rows.length), 0, r);
            if (r.existing) deleted = deleted.filter(id => id !== r.id);
            renderTable();
        });
    }

    // ── shared setup ─────────────────────────────────────────
    function renderSetup() {
        const sel = $("tc-setup");
        const callable = steps.findIndex(s => s.manual);  // setup stops before the first manual step
        const max = Math.max(0, Math.min(steps.length - 1, callable < 0 ? steps.length - 1 : callable));
        let html = '<option value="0">None</option>';
        for (let n = 1; n <= Math.max(max, setupCount); n++) html += `<option value="${n}">First ${n}: ${esc(steps.slice(0, n).map(s => s.name).join(", "))}</option>`;
        sel.innerHTML = html;
        sel.value = String(setupCount);
    }
    $("tc-setup").addEventListener("change", (e) => {
        const n = Number(e.target.value);
        const clash = rows.filter(r => steps.slice(0, n).some(s => changeCount(r, s.name) || r.graded === s.name));
        setupCount = n;
        renderTable();
        if (drawer) renderDrawer();
        setSaveStatus(clash.length ? `${clash.map(rowLabel).join(", ")} change${clash.length === 1 ? "s" : ""} a step that is now shared setup; clear those cells before saving` : "", clash.length ? "error" : "");
    });

    // ── drawer: one case × one step ──────────────────────────
    const drawerEl = $("tc-drawer");
    function caseHeading(r) { return `${rowLabel(r)}${r.title ? " · " + r.title : ""}`; }

    function openDrawer(rowUid, stepIdx, tab) {
        const r = findRow(rowUid);
        if (!r || !steps[stepIdx]) return;
        const st = runStateFor(r, stepIdx);
        const hasResult = !!(st && st.result);
        drawer = { uid: r.uid, step: stepIdx, tab: tab || (hasResult ? "response" : canChange(stepIdx) ? "changes" : "response") };
        if (!canChange(stepIdx) && drawer.tab !== "response") drawer.tab = "response";
        drawerEl.classList.remove("hidden");
        document.body.classList.add("tc-drawer-open");
        renderDrawer();
        markOpenCell();
        // The drawer narrows the table, so wait for that layout before scrolling the cell into view.
        requestAnimationFrame(() => {
            const td = cellEls[r.uid] && cellEls[r.uid][stepIdx];
            if (td) td.scrollIntoView({ block: "nearest", inline: "nearest" });
        });
    }
    function closeDrawer() {
        drawer = null;
        drawerEl.classList.add("hidden");
        document.body.classList.remove("tc-drawer-open");
        markOpenCell();
    }
    function markOpenCell() {
        table.querySelectorAll("td.tc-cell.is-open").forEach(td => td.classList.remove("is-open"));
        if (!drawer) return;
        const td = cellEls[drawer.uid] && cellEls[drawer.uid][drawer.step];
        if (td) td.classList.add("is-open");
    }
    $("tc-drawer-close").addEventListener("click", closeDrawer);
    $("tc-drawer-prev").addEventListener("click", () => drawer && openDrawer(drawer.uid, Math.max(0, drawer.step - 1), drawer.tab));
    $("tc-drawer-next").addEventListener("click", () => drawer && openDrawer(drawer.uid, Math.min(steps.length - 1, drawer.step + 1), drawer.tab));
    drawerEl.querySelectorAll(".tc-drawer-tabs .rp-tab").forEach(btn => btn.addEventListener("click", () => {
        if (!drawer) return;
        drawer.tab = btn.dataset.tab;
        renderDrawer();
    }));

    function renderDrawer() {
        if (!drawer) return;
        const r = findRow(drawer.uid);
        if (!r) { closeDrawer(); return; }
        const i = drawer.step, step = steps[i];
        $("tc-drawer-case").textContent = caseHeading(r);
        $("tc-drawer-title").innerHTML = `<span class="nav-step-method method-${esc(methodOf(step))}">${esc(methodOf(step))}</span> ${esc(step.name)}`;
        $("tc-drawer-prev").disabled = i === 0;
        $("tc-drawer-next").disabled = i === steps.length - 1;
        drawerEl.querySelectorAll(".tc-drawer-tabs .rp-tab").forEach(b => b.classList.toggle("active", b.dataset.tab === drawer.tab));
        const n = changeCount(r, step.name);
        $("tc-tab-changes").textContent = n ? String(n) : "";
        $("tc-tab-check").classList.toggle("on", r.graded === step.name);
        const st = runStateFor(r, i);
        $("tc-tab-response").classList.toggle("on", !!(st && st.result));
        const body = $("tc-drawer-body");
        if (drawer.tab === "changes") body.innerHTML = changesHtml(r, i);
        else if (drawer.tab === "check") body.innerHTML = checkHtml(r, i);
        else { body.innerHTML = responseShellHtml(r, i); loadResponse(r, i); }
        wireDrawer(r, i);
    }

    function lockedNote(i) {
        if (isSetup(i)) return `<div class="tc-note"><b>${esc(steps[i].name)}</b> is part of the shared setup. It runs once and every case starts from its response, so a case cannot change or check it. Lower <b>Shared setup</b> at the top to make it a case step, so each case runs it again and gets its own result.</div>`;
        return `<div class="tc-note"><b>${esc(steps[i].name)}</b> is a manual step. It has no request to change; while a case runs, you continue it from the table.</div>`;
    }

    // ── Changes tab as one JSON document ─────────────────────
    const isObj = (v) => !!v && typeof v === "object" && !Array.isArray(v);
    function deepEqual(a, b) {
        if (a === b) return true;
        if (Array.isArray(a)) return Array.isArray(b) && a.length === b.length && a.every((v, n) => deepEqual(v, b[n]));
        if (isObj(a)) return isObj(b) && Object.keys(a).length === Object.keys(b).length && Object.keys(a).every(k => k in b && deepEqual(a[k], b[k]));
        return false;
    }
    function setIn(root, dotted, value) {
        const segs = String(dotted).split(".");
        let node = root;
        segs.slice(0, -1).forEach((seg, n) => {
            const k = Array.isArray(node) ? Number(seg) : seg;
            if (node[k] === null || typeof node[k] !== "object") node[k] = /^\d+$/.test(segs[n + 1]) ? [] : {};
            node = node[k];
        });
        const last = segs[segs.length - 1];
        node[Array.isArray(node) ? Number(last) : last] = value;
    }
    // The step's request as the case would send it: the flow's values with this case's changes on top.
    function effectiveRequest(r, step) {
        const defs = fieldDefs(step);
        const query = {};
        defs.filter(d => d.kind === "query").forEach(d => { query[d.name] = d.original; });
        const payload = step.payload && typeof step.payload === "object" ? JSON.parse(JSON.stringify(step.payload)) : null;
        const files = JSON.parse(JSON.stringify(step.files || {})), headers = { ...(step.headers || {}) };
        Object.entries(r.changes[step.name] || {}).forEach(([key, text]) => {
            if (!String(text).trim()) return;
            const [kind, ...rest] = key.split(":");
            const name = rest.join(":");
            const value = cellValue(r, step.name, key, defs.find(d => d.kind === kind && d.name === name), text);
            if (kind === "query") query[name] = value;
            else if (kind === "files") files[name] = value;
            else if (kind === "headers") headers[name] = value;
            else if (payload) setIn(payload, name, value);
        });
        const out = {};
        if (Object.keys(query).length) out.query = query;
        if (payload) out.payload = payload;
        if (Object.keys(files).length) out.files = files;
        if (Object.keys(headers).length) out.headers = headers;
        return out;
    }
    // Turn the edited JSON back into per-field changes: every value that differs from the flow.
    function changesFromJson(step, text) {
        let doc;
        try { doc = JSON.parse(text); } catch (e) { throw new Error("Not valid JSON yet: " + e.message); }
        if (!isObj(doc)) throw new Error('Use one object with the sections "query", "payload", "files" and "headers".');
        const bad = Object.keys(doc).filter(k => !KINDS.includes(k));
        if (bad.length) throw new Error(`Unknown section ${bad.map(b => `"${b}"`).join(", ")}. Use ${KINDS.join(", ")}.`);
        const defs = fieldDefs(step);
        const found = [], removed = [];            // found: [kind, name, value]
        const section = (kind) => {
            if (doc[kind] === undefined) return null;
            if (!isObj(doc[kind])) throw new Error(`"${kind}" must be an object of name: value.`);
            return doc[kind];
        };
        const q = section("query");
        if (q) {
            const orig = {};
            defs.filter(d => d.kind === "query").forEach(d => { orig[d.name] = d.original; });
            Object.entries(q).forEach(([k, v]) => {
                if (!(k in orig)) throw new Error(`This step has no query param "${k}" (it has: ${Object.keys(orig).join(", ") || "none"}).`);
                if (v !== null && typeof v === "object") throw new Error(`Query "${k}" must be a single value.`);
                if (display(v) !== orig[k]) found.push(["query", k, v]);
            });
            Object.keys(orig).forEach(k => { if (!(k in q)) removed.push("query." + k); });
        }
        const h = section("headers");
        if (h) {
            Object.entries(h).forEach(([k, v]) => {
                if (typeof v !== "string" && typeof v !== "number") throw new Error(`Header "${k}" must be text.`);
                if (!step.headers || String(step.headers[k]) !== String(v)) found.push(["headers", k, String(v)]);
            });
            Object.keys(step.headers || {}).forEach(k => { if (!(k in h)) removed.push("headers." + k); });
        }
        const f = section("files");
        if (f) {
            Object.entries(f).forEach(([k, v]) => {
                if (typeof v !== "string" && !Array.isArray(v)) throw new Error(`File "${k}" must be a path or a list of paths.`);
                if (!step.files || !deepEqual(step.files[k], v)) found.push(["files", k, v]);
            });
            Object.keys(step.files || {}).forEach(k => { if (!(k in f)) removed.push("files." + k); });
        }
        if (doc.payload !== undefined) {
            if (!step.payload || typeof step.payload !== "object") throw new Error("This step has no payload in the flow, so there is nothing to change. Remove the payload section.");
            const out = [];
            (function walk(a, b, path) {
                if (deepEqual(a, b)) return;
                if (isObj(a) && isObj(b)) {
                    Object.keys(b).forEach(k => (k in a) ? walk(a[k], b[k], path.concat(k)) : out.push([path.concat(k), b[k]]));
                    Object.keys(a).forEach(k => { if (!(k in b)) removed.push(["payload"].concat(path, k).join(".")); });
                } else if (Array.isArray(a) && Array.isArray(b) && a.length === b.length) {
                    b.forEach((v, n) => walk(a[n], v, path.concat(n)));
                } else if (!path.length) {
                    throw new Error("The payload must keep its top-level shape (an object stays an object, a list keeps its length). Change values inside it.");
                } else out.push([path, b]);
            })(step.payload, doc.payload, []);
            out.forEach(([path, value]) => {
                const bad = path.find(seg => typeof seg === "string" && seg.includes("."));
                if (bad) throw new Error(`The key "${bad}" has a dot in its name, which a case cannot address.`);
                found.push(["payload", path.join("."), value]);
            });
        }
        const cells = {}, exact = {};
        found.forEach(([kind, name, value]) => {
            const key = `${kind}:${name}`;
            cells[key] = cellText(value);
            exact[exactKey(step.name, key)] = { text: cells[key], value };
        });
        return { cells, exact, removed };
    }
    function requestJsonHtml(r, i) {
        const step = steps[i];
        return `<p class="tc-lead">The whole request of <b>${esc(step.name)}</b> as JSON, with <b>${esc(rowLabel(r))}</b>'s changes applied. Edit it freely: every value that differs from the flow becomes a change for this case.</p>
            <textarea id="tc-json" class="rp-textarea tc-json-edit" spellcheck="false" autocomplete="off" aria-label="Request as JSON">${esc(JSON.stringify(effectiveRequest(r, step), null, 2))}</textarea>
            <div id="tc-json-status" class="tc-json-status" role="status"></div>
            <p class="tc-tip">You can change values and add keys. Removing a key does not remove it from the request: set it to <code>null</code> instead. Values keep the JSON type you type.</p>`;
    }
    function changesHtml(r, i) {
        if (!canChange(i)) return lockedNote(i);
        const step = steps[i];
        const toggle = `<label class="tc-switch"><input type="checkbox" id="tc-json-toggle" ${jsonMode ? "checked" : ""}><span class="tc-switch-ui" aria-hidden="true"></span>
            <span><b>Edit as JSON</b><small>Edit the whole request of ${esc(step.name)} as one JSON document.</small></span></label>`;
        if (jsonMode) return toggle + requestJsonHtml(r, i);
        const defs = fieldDefs(step);
        const cells = r.changes[step.name] || {};
        const known = new Set(defs.map(d => `${d.kind}:${d.name}`));
        const extra = Object.keys(cells).filter(k => !known.has(k));
        const fieldRow = (key, kind, name, original, isExtra) => {
            const value = cells[key] ?? "";
            const changed = String(value).trim() !== "";
            return `<div class="tc-frow${changed ? " is-changed" : ""}" data-search="${esc((kind + " " + name).toLowerCase())}">
                <div class="tc-fname"><span class="ce-kind ce-kind-${esc(kind)}">${esc(KIND_LABEL[kind] || kind)}</span><span class="tc-fname-text" title="${esc(name)}">${esc(name)}</span>${isExtra ? '<span class="tc-fnew">added</span>' : ""}</div>
                <div class="tc-finput-wrap">
                    <input class="detail-editable-input tc-finput" data-key="${esc(key)}" value="${esc(value)}" placeholder="${esc(original === "" ? (isExtra ? "new value" : "(empty)") : original)}" spellcheck="false" autocomplete="off" aria-label="${esc(name)}">
                    <button type="button" class="tc-freset" data-key="${esc(key)}" title="${isExtra ? "Remove this field" : "Back to the flow's value"}" aria-label="Reset ${esc(name)}">×</button>
                </div>
                ${original !== "" ? `<div class="tc-fsrc">flow: <code>${esc(original.length > 80 ? original.slice(0, 79) + "…" : original)}</code></div>` : ""}
            </div>`;
        };
        let html = `${toggle}<p class="tc-lead">Type a value to send instead of the flow's value, for <b>${esc(rowLabel(r))}</b> only. An empty field keeps the flow's value.</p>`;
        if (defs.length > 8) html += `<div class="env-search tc-fsearch"><svg class="icon icon-sm"><use href="#i-search"/></svg><input id="tc-fsearch" type="text" placeholder="Filter ${defs.length} fields" autocomplete="off" spellcheck="false"></div>`;
        if (!defs.length && !extra.length) html += '<div class="tc-note">This step has no query params, payload, files or headers in the flow. Add a field below.</div>';
        KINDS.forEach(kind => {
            const list = defs.filter(d => d.kind === kind);
            if (!list.length) return;
            html += `<div class="tc-fgroup">${KIND_GROUP[kind]}</div>${list.map(d => fieldRow(`${kind}:${d.name}`, kind, d.name, d.original, false)).join("")}`;
        });
        if (extra.length) {
            html += `<div class="tc-fgroup">Added fields</div>${extra.map(k => { const [kind, ...rest] = k.split(":"); return fieldRow(k, kind, rest.join(":"), "", true); }).join("")}`;
        }
        html += `<div class="tc-fgroup">Add a field</div>
            <div class="tc-fadd">
                <select id="tc-fadd-kind" class="detail-select"><option value="payload">payload</option><option value="query">query</option><option value="headers">header</option><option value="files">file</option></select>
                <input id="tc-fadd-name" class="detail-editable-input" placeholder="name or path, e.g. owner.age" spellcheck="false" autocomplete="off">
                <button type="button" id="tc-fadd-btn" class="btn btn-ghost btn-sm">+ Add</button>
            </div>
            <p class="tc-tip">Values keep the flow's type (numbers stay numbers). Type <code>""</code> for an empty string and <code>null</code> for null. <code>\${step.key}</code> references work too.</p>`;
        return html;
    }

    function operatorOptions(cur) {
        return OPERATORS.map(([v, l]) => `<option value="${v}"${(cur || "equals") === v ? " selected" : ""}>${l}</option>`).join("");
    }
    function checkEntryHtml(c, k) {
        const needs = !NO_VALUE.includes(c.operator);
        return `<div class="condition-entry tc-check-entry" data-k="${k}">
            <label class="poll-label">Response Key Path</label>
            <input class="detail-editable-input" data-f="key_path" value="${esc(c.key_path)}" placeholder="e.g. data.status" spellcheck="false" autocomplete="off">
            <label class="poll-label">Operator</label>
            <select class="detail-select" data-f="operator">${operatorOptions(c.operator)}</select>
            <label class="poll-label"${needs ? "" : " hidden"}>Expected Value</label>
            <input class="detail-editable-input" data-f="value" value="${esc(c.value)}" placeholder="e.g. APPROVED" spellcheck="false" autocomplete="off"${needs ? "" : " hidden"}>
            <div class="type-hint is-muted" data-hint="${k}"></div>
            <button type="button" class="btn-icon-only condition-remove" data-rm="${k}" title="Remove check" aria-label="Remove check">×</button>
        </div>`;
    }
    function checkHtml(r, i) {
        if (!canChange(i)) return lockedNote(i);
        const step = steps[i];
        const here = r.graded === step.name;
        const other = r.graded && !here ? r.graded : "";
        let html = `<label class="tc-switch"><input type="checkbox" id="tc-grade-here" ${here ? "checked" : ""}><span class="tc-switch-ui" aria-hidden="true"></span>
            <span><b>Check this step's response</b><small>The case passes when ${esc(step.name)} returns what you expect below.</small></span></label>`;
        if (other) html += `<div class="tc-note">${esc(rowLabel(r))} is checked on <b>${esc(other)}</b> now. A case is checked on one step, so turning this on moves the check here.</div>`;
        if (!here) {
            html += !r.graded ? '<div class="tc-note">Without a check the case still runs and shows each step\'s status, but it reports <b>Ran</b> instead of Pass or Fail.</div>' : "";
            return html;
        }
        html += `<label class="poll-label" for="tc-status">Expected status</label>
            <input id="tc-status" class="detail-editable-input" value="${esc(r.status)}" placeholder="e.g. 200 or 400, 422" spellcheck="false" autocomplete="off">
            <label class="poll-label">Response body checks <span class="tc-muted">(all must pass)</span></label>
            <div class="toggle-section tc-checks">
                ${r.checks.length ? r.checks.map(checkEntryHtml).join("") : '<div class="polling-empty">No body checks</div>'}
                <button type="button" class="btn btn-ghost btn-sm tc-check-add" style="margin-top:0.4rem">+ Add Check</button>
            </div>
            <p class="tc-tip">After a run, open <b>Response</b> and click any value to turn it into a check.</p>`;
        return html;
    }

    function wireDrawer(r, i) {
        const body = $("tc-drawer-body");
        const step = steps[i];
        if (drawer.tab === "changes" && canChange(i)) {
            $("tc-json-toggle").addEventListener("change", (e) => { setJsonMode(e.target.checked); renderDrawer(); });
        }
        if (drawer.tab === "changes" && canChange(i) && jsonMode) {
            const ta = $("tc-json"), status = $("tc-json-status");
            const show = (text, kind) => { status.textContent = text; status.className = "tc-json-status" + (kind ? " is-" + kind : ""); };
            const n0 = changeCount(r, step.name);
            if (n0) show(`${n0} value${n0 === 1 ? "" : "s"} differ${n0 === 1 ? "s" : ""} from the flow.`);
            ta.addEventListener("input", () => {
                let res;
                try { res = changesFromJson(step, ta.value); } catch (err) { show(err.message, "error"); return; }
                r.exact ||= {};
                const prefix = step.name + "\u0000";
                Object.keys(r.exact).forEach(k => { if (k.startsWith(prefix)) delete r.exact[k]; });
                Object.assign(r.exact, res.exact);
                if (Object.keys(res.cells).length) r.changes[step.name] = res.cells; else delete r.changes[step.name];
                refreshCell(r, i);
                markDirty(r);
                $("tc-tab-changes").textContent = changeCount(r, step.name) || "";
                const n = Object.keys(res.cells).length;
                if (res.removed.length) show(`${n} value${n === 1 ? "" : "s"} differ${n === 1 ? "s" : ""} from the flow. Removed keys still send the flow's value: ${res.removed.slice(0, 4).join(", ")}${res.removed.length > 4 ? ` +${res.removed.length - 4}` : ""}. Set them to null instead.`, "warn");
                else show(n ? `${n} value${n === 1 ? "" : "s"} differ${n === 1 ? "s" : ""} from the flow.` : "Same as the flow: nothing changes for this case.");
            });
        }
        if (drawer.tab === "changes" && canChange(i) && !jsonMode) {
            const setCell = (key, value) => {
                const cells = (r.changes[step.name] ||= {});
                if (String(value).trim() === "") delete cells[key]; else cells[key] = value;
                if (!Object.keys(cells).length) delete r.changes[step.name];
                refreshCell(r, i);
                markDirty(r);
                $("tc-tab-changes").textContent = changeCount(r, step.name) || "";
            };
            body.querySelectorAll(".tc-finput").forEach(inp => inp.addEventListener("input", () => {
                setCell(inp.dataset.key, inp.value);
                inp.closest(".tc-frow").classList.toggle("is-changed", inp.value.trim() !== "");
            }));
            body.querySelectorAll(".tc-freset").forEach(b => b.addEventListener("click", () => {
                const known = fieldDefs(step).some(d => `${d.kind}:${d.name}` === b.dataset.key);
                setCell(b.dataset.key, "");
                if (!known) renderDrawer();
                else { const inp = b.parentElement.querySelector("input"); inp.value = ""; inp.closest(".tc-frow").classList.remove("is-changed"); }
            }));
            const search = $("tc-fsearch");
            if (search) search.addEventListener("input", () => {
                const q = search.value.trim().toLowerCase();
                body.querySelectorAll(".tc-frow").forEach(row => { row.classList.toggle("hidden", !!q && !row.dataset.search.includes(q)); });
            });
            const add = () => {
                const name = $("tc-fadd-name").value.trim();
                if (!name) { $("tc-fadd-name").focus(); return; }
                const key = `${$("tc-fadd-kind").value}:${name}`;
                const cells = (r.changes[step.name] ||= {});
                if (!(key in cells)) cells[key] = cells[key] || "";
                renderDrawer();
                const inp = [...body.querySelectorAll(".tc-finput")].find(x => x.dataset.key === key);
                if (inp) inp.focus();
            };
            $("tc-fadd-btn").addEventListener("click", add);
            $("tc-fadd-name").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); add(); } });
        }
        if (drawer.tab === "check" && canChange(i)) {
            const toggle = $("tc-grade-here");
            toggle.addEventListener("change", () => {
                const prev = r.graded;
                if (toggle.checked) {
                    r.graded = step.name;
                    if (prev && prev !== step.name) toast(`${rowLabel(r)} is now checked on ${step.name} instead of ${prev}.`);
                } else { r.graded = ""; r.status = ""; r.checks = []; }
                if (prev && stepByName[prev]) refreshCell(r, stepByName[prev].index);
                refreshCell(r, i); markDirty(r); renderDrawer(); updateRowRun(r);
                if (toggle.checked) { const s = $("tc-status"); if (s) s.focus(); }
            });
            const status = $("tc-status");
            if (status) status.addEventListener("input", () => { r.status = status.value; refreshCell(r, i); markDirty(r); });
            body.querySelectorAll(".tc-check-entry").forEach(entry => {
                const c = r.checks[Number(entry.dataset.k)];
                entry.querySelectorAll("[data-f]").forEach(el => el.addEventListener(el.tagName === "SELECT" ? "change" : "input", () => {
                    c[el.dataset.f] = el.value;
                    refreshCell(r, i); markDirty(r);
                    if (el.dataset.f === "operator") renderDrawer();
                    else paintCheckHint(entry.querySelector(".type-hint"), c);
                }));
            });
            fillCheckHints(r, i);
            body.querySelectorAll("[data-rm]").forEach(b => b.addEventListener("click", () => {
                r.checks.splice(Number(b.dataset.rm), 1);
                refreshCell(r, i); markDirty(r); renderDrawer();
            }));
            const addBtn = body.querySelector(".tc-check-add");
            if (addBtn) addBtn.addEventListener("click", () => {
                r.checks.push({ key_path: "", operator: "equals", value: "" });
                renderDrawer();
                const inputs = body.querySelectorAll('[data-f="key_path"]');
                if (inputs.length) inputs[inputs.length - 1].focus();
            });
        }
    }

    // ── type hints: what the checked key returned in the last run, and what the operator does with it ──
    let hintCtx = null;      // { uid, step, body } for the drawer being shown (body = parsed response or null)
    async function runResultsFor(run) {
        const sig = `${run.status}:${run.steps.length}`;
        let cached = bodyCache.get(run.run_id);
        if (!cached || cached.sig !== sig) {
            const res = await fetch(`/api/run/${encodeURIComponent(run.run_id)}`);
            const data = await res.json();
            if (!res.ok) throw new Error(data.error || "not found");
            cached = { sig, results: data.results || [] };
            bodyCache.set(run.run_id, cached);
        }
        return cached.results;
    }
    function paintCheckHint(el, c) {
        if (!el) return;
        if (!c.key_path.trim()) { el.className = "type-hint is-muted"; el.textContent = "Type the key path of the value to check, for example data.status."; return; }
        if (!hintCtx || !hintCtx.body) { el.className = "type-hint is-muted"; el.textContent = "Run this case once and the type of this value shows here."; return; }
        const d = window.ACRTypes.describe(hintCtx.body, c.key_path.trim(), c.operator, c.value);
        el.className = "type-hint" + (d.warn ? " has-warn" : "");
        el.innerHTML = window.ACRTypes.html(hintCtx.body, c.key_path.trim(), c.operator, c.value);
    }
    async function fillCheckHints(r, i) {
        hintCtx = { uid: r.uid, step: i, body: null };
        const paintAll = () => $("tc-drawer-body").querySelectorAll(".type-hint[data-hint]").forEach(el => paintCheckHint(el, r.checks[Number(el.dataset.hint)] || { key_path: "", operator: "equals" }));
        paintAll();
        const st = runStateFor(r, i);
        if (!st || !st.result || !window.ACRTypes) return;
        try {
            const results = await runResultsFor(st.run);
            if (!drawer || drawer.uid !== r.uid || drawer.step !== i || drawer.tab !== "check") return;
            hintCtx = { uid: r.uid, step: i, body: window.ACRTypes.bodyOf(results[i]) };
            paintAll();
        } catch (e) { /* the hint stays generic */ }
    }

    // ── run state of a case's step ───────────────────────────
    function gradeFor(r) {
        if (!batch || !batch.view || !r.id) return null;
        return batch.view.cases.find(g => g.id === r.id) || null;
    }
    function runFor(r) {
        const g = gradeFor(r);
        if (!g) return null;
        return batch.view.runs.find(x => x.label === g.run) || null;
    }
    function runStateFor(r, i) {
        const run = runFor(r);
        if (!run) return null;
        const setup = batch.view.setup;
        let entry = run;
        if (!run.steps[i] && i < batch.setupCount && setup) entry = setup;
        const res = entry.steps[i];
        if (res) return { run: entry, result: res };
        if (entry.status === "running" && (entry.current_step ?? -1) === i) return { run: entry, state: entry.waiting_manual ? "wait" : "running" };
        if (entry.status === "queued" || entry.status === "running") return { run: entry, state: "queued" };
        return { run: entry, state: "none" };
    }
    function codeClass(code) {
        if (code >= 200 && code < 300) return "c2";
        if (code >= 300 && code < 400) return "c3";
        if (code >= 400 && code < 500) return "c4";
        if (code >= 500) return "c5";
        return "cx";
    }
    function stripHtml(st) {
        if (!st) return { cls: "", html: "" };
        if (st.result) {
            const s = st.result;
            if (s.not_selected) return { cls: "st-off", html: "not in case" };
            if (s.skipped) return { cls: "st-skip", html: "skipped" };
            if (s.stopped) return { cls: "st-stop", html: "stopped" };
            if (s.manual) return { cls: "st-manual", html: "✓ continued" };
            if (s.code > 0) return { cls: `st-code ${codeClass(s.code)}`, html: `<b>${s.code}</b>${s.ms != null ? `<span>${Math.round(s.ms)} ms</span>` : ""}` };
            return { cls: "st-code cx", html: `<b>ERR</b><span>${esc((s.error || "failed").slice(0, 28))}</span>` };
        }
        if (st.state === "running") return { cls: "st-running", html: '<span class="tc-spin" aria-hidden="true"></span>running' };
        if (st.state === "wait") return { cls: "st-wait", html: `<span class="tc-wait-btn" role="button" tabindex="-1" data-run="${esc(st.run.run_id)}">✋ Your turn</span>` };
        if (st.state === "queued") return { cls: "st-queued", html: "queued" };
        return { cls: "st-none", html: "—" };
    }

    function updateRowRun(r) {
        const tds = cellEls[r.uid] || [];
        tds.forEach((td, i) => {
            if (!td) return;
            const st = runStateFor(r, i);
            const strip = stripHtml(st);
            const el = td.querySelector(".tc-run");
            td.className = td.className.replace(/\s?run-\S+/g, "");
            if (strip.html) td.classList.add("run-" + (strip.cls.split(" ").pop() || "x"));
            el.className = "tc-run " + strip.cls;
            el.innerHTML = strip.html;
        });
        const tr = rowEls[r.uid];
        if (!tr) return;
        tr.className = tr.className.replace(/\s?outcome-\S+/g, "");
        const g = gradeFor(r);
        if (g) tr.classList.add("outcome-" + g.outcome.toLowerCase());
    }

    // The verdict of a case's last run: Pass / Fail with the reason, or its progress while it is still running.
    function verdictHtml(r) {
        const g = gradeFor(r);
        if (!g) return "";
        const run = runFor(r);
        const key = g.outcome.toLowerCase();
        let html = `<span class="case-out ${esc(key)}">${esc(OUTCOME_LABEL[key] || g.outcome)}</span>`;
        if (key === "pending" && run) {
            const total = run.total_steps || steps.length, done = Math.min(run.steps_done || 0, total);
            html += `<span class="tc-progress" title="${done} of ${total} steps"><span style="width:${Math.round(done / total * 100)}%"></span></span>`;
            html += `<span class="tc-reason tc-muted">${run.status === "queued" ? "waiting for a free slot" : `${done}/${total} steps`}</span>`;
        } else if (g.reason) html += `<span class="tc-reason" title="${esc(g.reason)}">${esc(g.reason)}</span>`;
        else if (g.actual) html += `<span class="tc-reason tc-muted" title="${esc(g.actual)}">${esc(g.actual)}</span>`;
        return html;
    }
    function updateRunOverlay() { rows.forEach(updateRowRun); renderResults(); }

    // ── Results panel: every response of the last run, one row per case, one column per step ──
    const resTable = $("tc-res-table");
    let previews = {};              // run_id -> [one-line preview of each step's response]
    let previewSig = "";
    let resHtml = "";
    function resCellHtml(r, i) {
        const st = runStateFor(r, i);
        if (!st) return '<span class="tc-res-note">—</span>';
        if (!st.result) {
            const t = { running: '<span class="tc-spin" aria-hidden="true"></span> running', wait: "✋ your turn", queued: "queued", none: "—" }[st.state];
            return `<span class="tc-res-note${st.state === "running" ? " is-run" : ""}">${t}</span>`;
        }
        const s = st.result;
        if (s.not_selected) return '<span class="tc-res-note">not in case</span>';
        if (s.skipped) return '<span class="tc-res-note">skipped</span>';
        if (s.stopped) return '<span class="tc-res-note">stopped</span>';
        const head = s.manual ? '<span class="tc-code c3">manual</span>' : s.code > 0 ? `<span class="tc-code ${codeClass(s.code)}">${s.code}</span>` : '<span class="tc-code c5">ERR</span>';
        const ms = s.ms != null ? `<span class="tc-muted">${Math.round(s.ms)} ms</span>` : "";
        const body = (s.code > 0 || s.manual) ? ((previews[st.run.run_id] || [])[i] || "") : (s.error || "");
        return `<span class="tc-res-top">${head}${ms}</span>${body ? `<code class="tc-res-body${s.code > 0 || s.manual ? "" : " is-err"}">${esc(body)}</code>` : ""}`;
    }
    // A step that did not go through (timeout, connection error, unexpected status) in a case that is not satisfied
    // can be run again; the case then continues with the steps after it.
    function canRetryCell(r, i) {
        const v = batch && batch.view, g = gradeFor(r), st = runStateFor(r, i);
        if (!v || v.stop_requested || !g || !st || !st.result || isSetup(i) || !st.run.can_retry) return false;
        if (g.outcome === "PASS" || g.outcome === "PENDING") return false;
        const s = st.result;
        return !(s.ok || s.skipped || s.manual || s.stopped || s.not_selected);
    }
    function renderResults() {
        const v = batch && batch.view;
        const shown = v ? rows.filter(r => gradeFor(r) && (filter === "all" || gradeFor(r).outcome.toLowerCase() === filter)) : [];
        const empty = !v || !v.cases.length;
        $("tc-res-empty").classList.toggle("hidden", !empty);
        $("tc-res-wrap").classList.toggle("hidden", empty);
        $("tc-res-count").textContent = v && v.cases.length ? String(v.cases.length) : "";
        const csv = $("tc-res-csv");
        csv.classList.toggle("hidden", empty);
        if (v) csv.href = `/api/cases/${encodeURIComponent(batch.id)}/results.csv`;
        $("tc-res-sub").textContent = empty ? "" : `${shown.length === v.cases.length ? "" : shown.length + " of "}${v.cases.length} case${v.cases.length === 1 ? "" : "s"}${v.active ? " · running" : ""}`;
        renderSummary();
        if (empty) { resTable.innerHTML = ""; resHtml = ""; return; }
        const head = `<thead><tr><th class="tc-th tc-th-case" scope="col">Test Cases</th>${steps.map((s, i) => `<th class="tc-th tc-th-step${isSetup(i) ? " is-setup" : ""}${isManual(s) ? " is-manual" : ""}" scope="col" title="${esc(s.name)}">
            <span class="tc-th-top"><span class="tc-th-n">${i + 1}</span><span class="nav-step-method method-${esc(methodOf(s))}">${esc(methodOf(s))}</span>${isSetup(i) ? '<span class="tc-th-tag">setup</span>' : ""}</span>
            <span class="tc-th-name">${esc(s.name)}</span></th>`).join("")}</tr></thead>`;
        const body = shown.map(r => {
            const g = gradeFor(r);
            return `<tr class="tc-row outcome-${esc(g.outcome.toLowerCase())}" data-uid="${r.uid}">
                <td class="tc-td tc-td-case"><div class="tc-res-case"><span class="tc-id">${esc(rowLabel(r))}</span><span class="tc-res-title">${esc(r.title)}</span>${verdictHtml(r)}</div></td>
                ${steps.map((s, i) => {
                    const st = runStateFor(r, i);
                    const code = st && st.result && st.result.code > 0 ? codeClass(st.result.code) : "";
                    return `<td class="tc-td tc-res-cell${isSetup(i) ? " is-setup" : ""}${r.graded === s.name ? " is-graded" : ""}${code ? " run-" + code : ""}" data-uid="${r.uid}" data-step="${i}"${r.graded === s.name ? ' title="This case is checked on this step"' : ""}>
                        <button type="button" class="tc-res-btn" data-uid="${r.uid}" data-step="${i}" aria-label="${esc(rowLabel(r))}, ${esc(s.name)} response">${resCellHtml(r, i)}</button>${canRetryCell(r, i) ? `<button type="button" class="tc-retry" data-uid="${r.uid}" data-step="${i}" title="Run ${esc(s.name)} again and continue from there" aria-label="Retry ${esc(rowLabel(r))} from ${esc(s.name)}"><svg class="icon icon-sm"><use href="#i-retry"/></svg>Retry</button>` : ""}</td>`;
                }).join("")}</tr>`;
        }).join("");
        const html = `${head}<tbody>${body}</tbody>`;
        if (html === resHtml) return;
        resHtml = html;
        resTable.innerHTML = html;
    }
    async function retryStep(uid, i, btn) {
        const r = findRow(uid), st = r && runStateFor(r, i);
        if (!batch || !st) return;
        btn.disabled = true;
        try {
            const res = await fetch(`/api/cases/${encodeURIComponent(batch.id)}/retry`, {
                method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ run_id: st.run.run_id, step_index: i }),
            });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) throw new Error(data.error || "Could not retry this step");
            toast(`Retrying ${rowLabel(r)} from ${steps[i].name}.`);
            startPolling();
        } catch (e) {
            toast(e.message);
            btn.disabled = false;
            poll();
        }
    }
    resTable.addEventListener("click", (e) => {
        const retry = e.target.closest(".tc-retry");
        if (retry) { retryStep(Number(retry.dataset.uid), Number(retry.dataset.step), retry); return; }
        const btn = e.target.closest(".tc-res-btn");
        if (btn) { openDrawer(Number(btn.dataset.uid), Number(btn.dataset.step), "response"); return; }
        const id = e.target.closest(".tc-res-case .tc-id");
        if (id) flashRow(id.textContent);
    });
    $("tc-res-wrap-text").addEventListener("change", (e) => resTable.classList.toggle("is-wrapped", e.target.checked));
    async function loadPreviews() {
        if (!batch || !batch.view) return;
        const sig = allRuns().map(x => `${x.run_id}:${x.steps.length}:${x.status}`).join("|");
        if (sig === previewSig) return;
        try {
            const res = await fetch(`/api/cases/${encodeURIComponent(batch.id)}/responses`);
            const data = await res.json();
            if (!res.ok) return;
            previews = data.previews || {};
            previewSig = sig;
            renderResults();
        } catch (e) { /* the next poll tries again */ }
    }

    // ── response tab ─────────────────────────────────────────
    function responseShellHtml(r, i) {
        const st = runStateFor(r, i);
        if (!r.id || !st) return `<div class="tc-blank"><svg class="icon icon-xl"><use href="#i-play"/></svg><p>Not run yet.</p><small>Tick ${esc(rowLabel(r))} and press <b>Run</b> to see what ${esc(steps[i].name)} returns for this case.</small></div>`;
        if (!st.result) {
            const text = { running: "This step is running now…", wait: "This manual step is waiting for you.", queued: "This case is waiting to start.", none: "The case ended before this step." }[st.state];
            return `<div class="tc-blank">${st.state === "running" ? '<span class="tc-spin tc-spin-lg" aria-hidden="true"></span>' : ""}<p>${esc(text)}</p>${st.state === "wait" ? `<button type="button" class="btn btn-primary btn-sm tc-wait-open" data-run="${esc(st.run.run_id)}">Continue it</button>` : ""}</div>`;
        }
        return '<div id="tc-resp" class="tc-resp"><div class="tc-blank"><span class="tc-spin tc-spin-lg" aria-hidden="true"></span></div></div>';
    }

    async function loadResponse(r, i) {
        const body = $("tc-drawer-body");
        const open = body.querySelector(".tc-wait-open");
        if (open) open.addEventListener("click", () => openManual(open.dataset.run));
        const st = runStateFor(r, i);
        if (!st || !st.result) return;
        const run = st.run;
        const sig = `${run.status}:${run.steps.length}`;
        let cached = bodyCache.get(run.run_id);
        if (!cached || cached.sig !== sig) {
            try {
                const res = await fetch(`/api/run/${encodeURIComponent(run.run_id)}`);
                const data = await res.json();
                if (!res.ok) throw new Error(data.error || "not found");
                cached = { sig, results: data.results || [] };
                bodyCache.set(run.run_id, cached);
            } catch (e) {
                const box = $("tc-resp");
                if (box) box.innerHTML = `<div class="tc-note">Could not load the response: ${esc(e.message)}</div>`;
                return;
            }
        }
        if (!drawer || drawer.uid !== r.uid || drawer.step !== i || drawer.tab !== "response") return;
        const box = $("tc-resp");
        if (!box) return;
        const result = cached.results[i] || {};
        const g = gradeFor(r);
        const step = steps[i];
        const code = result.status_code;
        let html = `<div class="tc-resp-head">
            ${code > 0 ? `<span class="tc-code ${codeClass(code)}">${code}</span>` : result.manual ? '<span class="tc-code c3">manual</span>' : result.skipped ? '<span class="tc-code cx">skipped</span>' : '<span class="tc-code c5">error</span>'}
            ${result.duration_ms != null ? `<span class="tc-muted">${Math.round(result.duration_ms)} ms</span>` : ""}
            ${result.executed_at ? `<span class="tc-muted">${esc(result.executed_at)}</span>` : ""}
            <span class="tc-resp-run" title="Run that produced this">${esc(run.label === "setup" ? "shared setup" : run.label === "source" ? "source flow" : "run " + run.label)}</span>
        </div>`;
        if (g && r.graded === step.name && g.outcome !== "PENDING") {
            const k = g.outcome.toLowerCase();
            html += `<div class="tc-verdict v-${esc(k)}"><span class="case-out ${esc(k)}">${esc(OUTCOME_LABEL[k] || g.outcome)}</span>
                <div>${g.expected ? `<div><span class="tc-muted">expected</span> ${esc(g.expected)}</div>` : ""}${g.actual ? `<div><span class="tc-muted">got</span> ${esc(g.actual)}</div>` : ""}${g.reason ? `<div class="tc-verdict-reason">${esc(g.reason)}</div>` : ""}</div></div>`;
        }
        if (run.changes && run.label !== "source" && run.label !== "setup") html += `<div class="tc-applied"><span class="tc-muted">this case sent</span> ${esc(run.changes)}</div>`;
        if (result.error) html += `<div class="tc-error-box">${esc(result.error)}</div>`;
        const raw = result.response_body;
        let parsed = null;
        if (typeof raw === "string" && raw.trim() && raw.length < 200000) { try { parsed = JSON.parse(raw); } catch (e) { parsed = null; } }
        html += `<div class="tc-body-bar"><span class="poll-label">Response body</span>
            <button type="button" class="rp-btn rp-btn-sm tc-copy"${raw ? "" : " disabled"}><svg class="icon icon-sm"><use href="#i-copy"/></svg><span>Copy</span></button></div>`;
        if (parsed !== null && typeof parsed === "object") {
            html += `<div class="tc-body-meta"><span class="tc-types" title="Text has quotes. Numbers and booleans do not."><span class="tc-types-label">types</span> <span class="j-string">"text"</span> <span class="j-number">number</span> <span class="j-boolean">true / false</span> <span class="j-null">null</span></span>${canChange(i) ? '<span class="tc-muted tc-body-hint">Click a value to check it</span>' : ""}</div>`;
        }
        html += parsed !== null && typeof parsed === "object"
            ? `<div class="tc-json">${jsonHtml(parsed, [], canChange(i))}</div>`
            : `<pre class="tc-pre">${esc(raw || "(empty)")}</pre>`;
        box.innerHTML = html;
        const copy = box.querySelector(".tc-copy");
        if (copy) copy.addEventListener("click", async () => {
            try { await navigator.clipboard.writeText(raw || ""); copy.querySelector("span").textContent = "Copied"; } catch (e) { copy.querySelector("span").textContent = "Copy failed"; }
            setTimeout(() => { copy.querySelector("span").textContent = "Copy"; }, 1500);
        });
        box.querySelectorAll(".j-leaf").forEach(leaf => leaf.addEventListener("click", () => addCheckFrom(r, i, leaf.dataset.path, JSON.parse(leaf.dataset.val))));
    }

    let jsonNodes = 0;
    function jsonHtml(value, path, clickable) {
        jsonNodes = 0;
        return jsonNode(value, path, clickable);
    }
    function jsonNode(v, path, clickable) {
        if (++jsonNodes > 4000) return '<span class="j-p">…</span>';
        if (Array.isArray(v)) {
            if (!v.length) return '<span class="j-p">[]</span>';
            return `<span class="j-p">[</span><div class="j-block">${v.map((x, k) => `<div class="j-line">${jsonNode(x, path.concat(k), clickable)}${k < v.length - 1 ? '<span class="j-p">,</span>' : ""}</div>`).join("")}</div><span class="j-p">]</span>`;
        }
        if (v && typeof v === "object") {
            const entries = Object.entries(v);
            if (!entries.length) return '<span class="j-p">{}</span>';
            return `<span class="j-p">{</span><div class="j-block">${entries.map(([k, x], n) => `<div class="j-line"><span class="j-key">"${esc(k)}"</span><span class="j-p">: </span>${jsonNode(x, path.concat(k), clickable)}${n < entries.length - 1 ? '<span class="j-p">,</span>' : ""}</div>`).join("")}</div><span class="j-p">}</span>`;
        }
        const type = v === null ? "null" : typeof v;
        const word = type === "string" ? "text" : type;
        const text = type === "string" ? `"${v}"` : String(v);
        if (!clickable || !path.length) return `<span class="j-${type}" title="${word}">${esc(text)}</span>`;
        return `<button type="button" class="j-leaf j-${type}" data-path="${esc(path.join("."))}" data-val="${esc(JSON.stringify(v))}" title="${word} · check that ${esc(path.join("."))} ${v === null ? "is null" : "equals " + esc(text)}">${esc(text)}</button>`;
    }

    function addCheckFrom(r, i, keyPath, value) {
        const step = steps[i];
        const prev = r.graded;
        r.graded = step.name;
        const check = value === null ? { key_path: keyPath, operator: "is_null", value: "" } : { key_path: keyPath, operator: "equals", value: String(value) };
        const same = r.checks.find(c => c.key_path === keyPath);
        if (same) Object.assign(same, check); else r.checks.push(check);
        if (prev && prev !== step.name && stepByName[prev]) refreshCell(r, stepByName[prev].index);
        refreshCell(r, i);
        markDirty(r);
        updateRowRun(r);
        $("tc-tab-check").classList.add("on");
        toast(`Check added: ${keyPath} ${value === null ? "is null" : "equals " + String(value)}${prev && prev !== step.name ? ` (moved from ${prev})` : ""}`, "Show", () => { if (drawer) { drawer.tab = "check"; renderDrawer(); } });
    }

    // ── saving ───────────────────────────────────────────────
    async function save() {
        const upserts = [], upRows = [];
        let bad = 0;
        rows.forEach(r => {
            r.error = "";
            if (!isDirty(r)) return;
            try { upserts.push(rowToCase(r)); upRows.push(r); } catch (e) { r.error = e.message; bad++; }
        });
        if (bad) { renderTable(); setSaveStatus(`Fix ${bad} highlighted case${bad === 1 ? "" : "s"} first`, "error"); return false; }
        const body = { upsert: upserts, delete: deleted };
        if (setupCount !== savedSetupCount) body.setup = steps.slice(0, setupCount).map(s => s.name);
        if (!upserts.length && !deleted.length && body.setup === undefined) return true;
        $("tc-save").disabled = true;
        setSaveStatus("Saving…");
        try {
            const res = await fetch(`/api/flow/${FLOW_PATH}/cases/save`, {
                method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.error || "Could not save");
            const keepIds = new Set(rows.filter(r => selected.has(r.uid) && r.id).map(r => r.id));
            upRows.forEach((r, n) => { if (selected.has(r.uid) && data.saved_ids && data.saved_ids[n]) keepIds.add(data.saved_ids[n]); });
            let drawerAt = null;
            if (drawer) {
                const dr = findRow(drawer.uid);
                const n = upRows.indexOf(dr);
                drawerAt = { id: dr && (dr.id || (n >= 0 && data.saved_ids ? data.saved_ids[n] : "")), step: drawer.step, tab: drawer.tab };
            }
            const pickIds = new Map();
            rows.forEach(r => {
                const ps = pickedSteps(r);
                const n = upRows.indexOf(r);
                const id = r.id || (n >= 0 && data.saved_ids ? data.saved_ids[n] : "");
                if (ps.length && id) pickIds.set(id, ps);
            });
            info = data;
            buildRows();
            selected.clear();
            picked.clear();
            rows.forEach(r => {
                if (keepIds.has(r.id)) selected.add(r.uid);
                (pickIds.get(r.id) || []).forEach(i => picked.add(pickKey(r.uid, i)));
            });
            renderSetup();
            renderTable();
            if (drawerAt && drawerAt.id) {
                const r = rows.find(x => x.id === drawerAt.id);
                if (r) openDrawer(r.uid, drawerAt.step, drawerAt.tab); else closeDrawer();
            }
            showFileError();
            setSaveStatus(`Saved to ${data.file}`, "success");
            setTimeout(() => { if ($("tc-save-status").classList.contains("success")) setSaveStatus(""); }, 3500);
            return true;
        } catch (e) {
            setSaveStatus(e.message, "error");
            updateCounts();
            return false;
        }
    }
    $("tc-save").addEventListener("click", save);

    // ── running ──────────────────────────────────────────────
    async function runCases(onlyIds) {
        if (pendingCount()) {
            const ok = await save();
            if (!ok) return;
        }
        const ids = onlyIds || rows.filter(r => selected.has(r.uid) && r.id).map(r => r.id);
        if (!ids.length) return;
        const rawParallel = $("tc-parallel").value.trim();
        const parallel = rawParallel === "" ? null : Math.max(1, parseInt(rawParallel, 10) || 1);
        const caseSteps = {};
        rows.forEach(r => { const p = pickedSteps(r); if (r.id && ids.includes(r.id) && p.length) caseSteps[r.id] = p.map(i => steps[i].name); });
        setRunStatus("Starting…", "running");
        $("tc-run").disabled = true;
        try {
            const res = await fetch("/api/cases/run", {
                method: "POST", headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ flow_path: FLOW_PATH, case_ids: ids, parallel, ...(Object.keys(caseSteps).length ? { case_steps: caseSteps } : {}) }),
            });
            const data = await res.json();
            if (!res.ok || data.error) throw new Error(data.error || "Could not start the cases");
            batch = { id: data.batch_id, view: null, started: Date.now(), setupCount: savedSetupCount };
            try { sessionStorage.setItem(BATCH_KEY, JSON.stringify({ id: batch.id, started: batch.started, setupCount: batch.setupCount })); } catch (e) { /* private mode */ }
            bodyCache.clear(); later.clear(); filter = "all"; previews = {}; previewSig = ""; resHtml = "";
            startPolling();
        } catch (e) {
            setRunStatus(`Error: ${e.message}`, "error");
            updateCounts();
        }
    }
    $("tc-run").addEventListener("click", () => runCases());

    function setRunStatus(text, kind) {
        const el = $("tc-run-status");
        el.textContent = text || "";
        el.className = "run-status-badge" + (kind ? ` ${kind}` : "");
    }
    function startPolling() {
        if (pollTimer) clearInterval(pollTimer);
        pollTimer = setInterval(poll, 1000);
        poll();
    }
    function stopPolling() { if (pollTimer) { clearInterval(pollTimer); pollTimer = null; } }

    async function poll(quietIfGone) {
        if (polling || !batch) return;
        polling = true;
        try {
            const res = await fetch(`/api/cases/${encodeURIComponent(batch.id)}`);
            const view = await res.json();
            if (!res.ok) throw new Error(view.error || "That test run is no longer available");
            batch.view = view;
            updateRunOverlay();
            loadPreviews();
            renderSummary();
            updateManual();
            updateControls();
            if (drawer && drawer.tab === "response") {
                const r = findRow(drawer.uid);
                const st = r && runStateFor(r, drawer.step);
                const sig = JSON.stringify(st && (st.result || st.state));
                if (sig !== drawer.sig) { drawer.sig = sig; renderDrawer(); }
            }
            if (!view.active) stopPolling();
        } catch (e) {
            stopPolling();
            if (quietIfGone === true) { batch = null; try { sessionStorage.removeItem(BATCH_KEY); } catch (x) { /* ignore */ } }
            else setRunStatus(e.message, "error");
            updateControls();
        } finally {
            polling = false;
        }
    }

    function updateControls() {
        const v = batch && batch.view;
        const active = !!(v && v.active);
        $("tc-pause").classList.toggle("hidden", !active || v.paused);
        $("tc-resume").classList.toggle("hidden", !active || !v.paused);
        $("tc-stop").classList.toggle("hidden", !active);
        updateCounts();
        if (!v) return;
        const c = v.summary || {};
        const waiting = allRuns().filter(x => x.waiting_manual).length;
        if (active) {
            const finished = v.runs.filter(x => ["completed", "aborted", "stopped", "error"].includes(x.status)).length;
            if (waiting) setRunStatus(`${waiting} waiting for you`, "running");
            else if (v.status === "setup") setRunStatus("Running the shared setup…", "running");
            else setRunStatus(`${v.paused ? "Paused" : "Running"} ${finished}/${v.runs.length}`, "running");
        } else if (v.status === "setup_failed") setRunStatus("Setup failed, no case ran", "error");
        else if (v.stop_requested) setRunStatus("■ Stopped", "stopped");
        else {
            const badN = (c.fail || 0) + (c.error || 0) + (c.not_run || 0);
            setRunStatus(`${badN ? "✗" : "✓"} ${c.pass || 0} passed${c.fail ? `, ${c.fail} failed` : ""}${c.error ? `, ${c.error} error` : ""}${c.not_run ? `, ${c.not_run} not run` : ""}`, badN ? "error" : "done");
        }
    }
    const allRuns = () => batch && batch.view ? [...(batch.view.setup ? [batch.view.setup] : []), ...batch.view.runs] : [];

    async function control(action) {
        if (!batch) return;
        try { await fetch(`/api/cases/${encodeURIComponent(batch.id)}/${action}`, { method: "POST" }); } catch (e) { /* next poll shows the state */ }
        poll();
    }
    $("tc-pause").addEventListener("click", () => control("pause"));
    $("tc-resume").addEventListener("click", () => control("resume"));
    // Stop has two scopes: the top-bar button ends every case; the Stop on a manual step's card ends only that case.
    const stopModal = $("tc-stop-modal");
    let stopTarget = null;      // null = every case, otherwise the run (case) to end
    const closeStop = () => stopModal.classList.add("hidden");
    function askStop(run) {
        stopTarget = run || null;
        $("tc-stop-title").textContent = run ? `Stop ${runLabelText(run)}?` : "Stop every case?";
        $("tc-stop-text").textContent = run
            ? `Only ${runLabelText(run)} ends, at its manual step "${run.manual ? run.manual.manual_step_name : "current step"}". The other cases keep running.`
            : "Running cases end at their current step and cases that have not started are skipped.";
        $("tc-stop-note").textContent = run ? "Its results so far stay in the table, and the case is marked Not run." : "The results so far stay in the table.";
        $("tc-stop-ok").lastChild.textContent = run ? ` Stop ${runLabelText(run)}` : " Stop";
        stopModal.classList.remove("hidden");
        $("tc-stop-cancel").focus();
    }
    async function stopOneCase(run) {
        try {
            const res = await fetch(`/api/run/${encodeURIComponent(run.run_id)}/stop`, { method: "POST" });
            if (!res.ok) { const data = await res.json().catch(() => ({})); toast(data.error || `Could not stop ${runLabelText(run)}`); }
        } catch (e) { toast(`Could not stop ${runLabelText(run)}`); }
        shownManual = null;
        window.ACRManual.hideManualOverlay();
        poll();
    }
    $("tc-stop").addEventListener("click", () => askStop(null));
    $("tc-stop-cancel").addEventListener("click", closeStop);
    $("tc-stop-close").addEventListener("click", closeStop);
    $("tc-stop-ok").addEventListener("click", () => {
        const run = stopTarget;
        closeStop();
        if (run) stopOneCase(run); else control("stop");
    });

    // ── outcome strip, filters and Re-run failed: the top of the Results panel ──
    function renderSummary() {
        const v = batch && batch.view;
        const bar = $("tc-res-bar");
        const has = !!(v && v.cases.length);
        const bad = has ? v.cases.filter(g => ["FAIL", "ERROR", "NOT_RUN"].includes(g.outcome)).map(g => g.id) : [];
        $("tc-rerun").classList.toggle("hidden", !(has && !v.active && bad.length));
        $("tc-rerun-label").textContent = `Re-run ${bad.length} failed`;
        for (const [id, path] of [["tc-chart", null], ["tc-sum-csv", "summary.csv"]]) {
            const el = $(id);
            el.classList.toggle("hidden", !has);
            if (has) el.href = path ? `/api/cases/${encodeURIComponent(batch.id)}/${path}` : `/flow/${FLOW_PATH}?batch=${encodeURIComponent(batch.id)}`;
        }
        bar.classList.toggle("hidden", !has);
        if (!has) { bar.innerHTML = ""; return; }
        const counts = v.summary || {};
        const segs = v.cases.map(g => `<button type="button" class="tc-seg o-${esc(g.outcome.toLowerCase())}" data-id="${esc(g.id)}" title="${esc(g.id)}${g.title ? " · " + esc(g.title) : ""}: ${esc(OUTCOME_LABEL[g.outcome.toLowerCase()] || g.outcome)}${g.reason ? "\n" + esc(g.reason) : ""}"></button>`).join("");
        const chip = (k, label, n) => `<button type="button" class="tc-filter${filter === k ? " active" : ""} f-${k}" data-filter="${k}">${label}<b>${n}</b></button>`;
        const chips = [chip("all", "All", v.cases.length)].concat(["pass", "fail", "error", "not_run", "done", "pending"].filter(k => counts[k]).map(k => chip(k, OUTCOME_LABEL[k], counts[k]))).join("");
        bar.innerHTML = `<div class="tc-strip" role="list" aria-label="One block per case">${segs}</div><div class="tc-filters" role="group" aria-label="Show cases">${chips}</div>`;
        bar.querySelectorAll(".tc-seg").forEach(b => b.addEventListener("click", () => flashRow(b.dataset.id)));
        bar.querySelectorAll(".tc-filter").forEach(b => b.addEventListener("click", () => { filter = b.dataset.filter; renderSummary(); applyFilter(); renderResults(); }));
    }
    $("tc-rerun").addEventListener("click", () => {
        const v = batch && batch.view;
        if (!v) return;
        const bad = v.cases.filter(g => ["FAIL", "ERROR", "NOT_RUN"].includes(g.outcome)).map(g => g.id);
        selected.clear();
        rows.forEach(r => { if (bad.includes(r.id)) selected.add(r.uid); });
        renderTable();
        runCases(bad);
    });
    function applyFilter() {
        rows.forEach(r => {
            const tr = rowEls[r.uid];
            if (!tr) return;
            const g = gradeFor(r);
            tr.classList.toggle("hidden", filter !== "all" && (!g || g.outcome.toLowerCase() !== filter));
        });
        if (typeof updatePickUI === "function" && table.querySelector("th.tc-th-step")) updatePickUI();
    }
    function flashRow(id) {
        const r = rows.find(x => x.id === id);
        const tr = r && rowEls[r.uid];
        if (!tr) return;
        if (tr.classList.contains("hidden")) { filter = "all"; renderSummary(); applyFilter(); renderResults(); }
        tr.scrollIntoView({ block: "center", behavior: "smooth" });
        tr.classList.remove("flash"); void tr.offsetWidth; tr.classList.add("flash");
    }

    // ── manual steps: the same card as the flow page (static/manual_overlay.js) ──
    let shownManual = null;      // the run whose card is open
    function runLabelText(run) {
        if (run.label === "setup") return "Shared setup";
        if (run.label === "source") return run.case_ids.length ? run.case_ids.join(", ") : "Source flow";
        return run.label;
    }
    const manualKeyOf = (run) => `${run.run_id}:${run.manual.manual_seq}`;
    function showManual(run) {
        shownManual = run;
        const waiting = allRuns().filter(x => x.waiting_manual);
        window.ACRManual.showManualOverlay(run.run_id, { ...run.manual, case_label: runLabelText(run), more_waiting: waiting.length - 1 }, {
            onLater: () => dismissManual(),
            onStop: () => askStop(run),
            stopLabel: `Stop ${runLabelText(run)}`,
        });
    }
    function dismissManual() {
        if (shownManual) later.add(manualKeyOf(shownManual));       // the case keeps waiting; the banner brings the card back
        shownManual = null;
        window.ACRManual.hideManualOverlay();
    }
    function updateManual() {
        const waiting = allRuns().filter(x => x.waiting_manual);
        const banner = $("tc-manual-banner");
        if (!waiting.length) {
            banner.classList.add("hidden");
            shownManual = null;
            window.ACRManual.hideManualOverlay();
            return;
        }
        const w = waiting[0];
        banner.classList.remove("hidden");
        banner.innerHTML = `<span class="tc-wait-dot" aria-hidden="true"></span><span><b>${esc(runLabelText(w))}</b> is waiting at <b>${esc(w.manual.manual_step_name)}</b>${waiting.length > 1 ? ` · ${waiting.length - 1} more waiting` : ""}</span>
            <button type="button" class="btn btn-primary btn-sm" data-run="${esc(w.run_id)}">Continue</button>`;
        banner.querySelector("button").addEventListener("click", () => openManual(w.run_id));
        // Show the first waiting case that has not been put off. The card is rebuilt only when the step changes.
        const next = waiting.find(x => !later.has(manualKeyOf(x)));
        if (next) showManual(next);
        else { shownManual = null; window.ACRManual.hideManualOverlay(); }
    }
    function openManual(runId) {
        const run = allRuns().find(x => x.run_id === runId);
        if (!run || !run.waiting_manual) return;
        later.delete(manualKeyOf(run));
        showManual(run);
    }
    // ── toast ────────────────────────────────────────────────
    let toastTimer = null;
    function toast(text, actionLabel, action) {
        const el = $("tc-toast");
        el.innerHTML = `<span>${esc(text)}</span>${actionLabel ? `<button type="button" class="tc-toast-btn">${esc(actionLabel)}</button>` : ""}`;
        el.classList.remove("hidden");
        if (actionLabel) el.querySelector("button").addEventListener("click", () => { el.classList.add("hidden"); action(); });
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => el.classList.add("hidden"), 6000);
    }

    // ── page-level keys and links ────────────────────────────
    $("tc-add").addEventListener("click", () => addRow());
    $("tc-add-first").addEventListener("click", () => addRow());
    document.addEventListener("keydown", (e) => {
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); if (pendingCount()) save(); return; }
        if (e.key === "Escape") {
            if (!stopModal.classList.contains("hidden")) { closeStop(); return; }
            if (window.ACRManual.isOpen()) { dismissManual(); return; }
            if (drawer && !document.querySelector(".request-overlay:not(.hidden)")) { closeDrawer(); return; }
            if (picked.size) { clearPicks(); return; }
        }
        if (drawer && e.altKey && (e.key === "ArrowLeft" || e.key === "ArrowRight")) {
            e.preventDefault();
            openDrawer(drawer.uid, Math.max(0, Math.min(steps.length - 1, drawer.step + (e.key === "ArrowLeft" ? -1 : 1))), drawer.tab);
        }
    });
    window.addEventListener("beforeunload", (e) => { if (pendingCount()) { e.preventDefault(); e.returnValue = ""; } });

    // Sidebar: every step; a click scrolls its column into view.
    function renderNavSteps() {
        const nav = $("tc-nav-steps");
        nav.innerHTML = "";
        steps.forEach((s, i) => {
            const b = document.createElement("button");
            b.type = "button";
            b.className = "nav-step";
            b.innerHTML = `<span class="nav-step-index">${i + 1}</span><span class="nav-step-method method-${esc(methodOf(s))}">${esc(methodOf(s))}</span><span class="nav-step-name">${esc(s.name)}</span>`;
            b.addEventListener("click", () => {
                const th = table.querySelector(`th.tc-th-step[data-step="${i}"]`);
                if (!th) return;
                th.scrollIntoView({ inline: "center", block: "nearest", behavior: "smooth" });
                table.querySelectorAll(`[data-step="${i}"]`).forEach(el => { el.classList.remove("flash-col"); void el.offsetWidth; el.classList.add("flash-col"); });
            });
            nav.appendChild(b);
        });
    }

    function showFileError() {
        const el = $("tc-error");
        if (info && info.error) {
            el.innerHTML = `<b>${esc(info.file)} has a problem:</b> ${esc(info.error)}<br><span class="tc-muted">You can still edit the cases here; saving checks them again.</span>`;
            el.classList.remove("hidden");
        } else el.classList.add("hidden");
    }

    // ── start ────────────────────────────────────────────────
    async function load() {
        renderNavSteps();
        try {
            const res = await fetch(`/api/flow/${FLOW_PATH}/cases`);
            info = await res.json();
            if (!res.ok) throw new Error(info.error || "Could not load the test cases");
        } catch (e) {
            info = { exists: false, file: "", setup: [], cases: [], raw: [], error: e.message };
        }
        $("tc-file").textContent = info.file || "";
        buildRows();
        renderSetup();
        showFileError();
        renderTable();
        // A run started before a reload: show it again (and keep following it if it is still going).
        let saved = null;
        try { saved = JSON.parse(sessionStorage.getItem(BATCH_KEY) || "null"); } catch (e) { saved = null; }
        if (saved && saved.id) {
            batch = { id: saved.id, view: null, started: saved.started, setupCount: saved.setupCount ?? savedSetupCount };
            await poll(true);
            if (batch && batch.view && batch.view.active) startPolling();
        }
    }
    load();
})();
