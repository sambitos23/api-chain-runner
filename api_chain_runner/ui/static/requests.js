/* requests.js — the Requests page: send single API requests and save them in collections.
 *
 * Collections and history come from /api/collections and /api/requests/history; they are stored
 * outside the flow directory (see ui/requests_space.py). The editor keeps one request in `cur`;
 * `cur.colId`/`cur.reqId` are null until it is saved. */
(function () {
    const $ = (id) => document.getElementById(id);
    const els = {
        summary: $("rq-summary"), storeNote: $("rq-store-note"), search: $("rq-search"),
        collections: $("rq-collections"), history: $("rq-history"),
        where: $("rq-where"), dirty: $("rq-dirty"), name: $("rq-name"), method: $("rq-method"), url: $("rq-url"),
        send: $("rq-send"), sendLabel: $("rq-send-label"), save: $("rq-save"), duplicate: $("rq-duplicate"),
        del: $("rq-delete"), curl: $("rq-curl"), body: $("rq-body"), jsonState: $("rq-json-state"),
        beautify: $("rq-beautify"), rawType: $("rq-raw-type"),
        setTimeout: $("rq-set-timeout"), setRedirects: $("rq-set-redirects"), setSsl: $("rq-set-ssl"),
        status: $("rq-stat-status"), statusText: $("rq-stat-status-text"),
        time: $("rq-stat-time"), timeUnit: $("rq-stat-time-unit"), size: $("rq-stat-size"), sizeUnit: $("rq-stat-size-unit"),
        resolved: $("rq-resolved"), response: $("rq-response"),
        respHeaders: $("rq-resp-headers"), respCookies: $("rq-resp-cookies"),
        respRaw: $("rq-resp-raw"), respDownload: $("rq-resp-download"),
        respSearchBar: $("rq-resp-search-bar"), respSearch: $("rq-resp-search"), respMatches: $("rq-resp-matches"),
        wrap: $("rq-wrap"), copy: $("rq-copy"), toast: $("rq-toast"),
        live: $("rq-live"), liveText: $("rq-live-text"), scope: $("rq-scope"), scopeLabel: $("rq-scope-label"),
    };
    const METHOD_CLASS = (m) => `m-${String(m || "GET").toUpperCase()}`;
    const STATUS_TEXT = {
        200: "OK", 201: "Created", 202: "Accepted", 204: "No Content", 301: "Moved Permanently", 302: "Found",
        304: "Not Modified", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden", 404: "Not Found",
        405: "Method Not Allowed", 409: "Conflict", 415: "Unsupported Media Type", 422: "Unprocessable Entity",
        429: "Too Many Requests", 500: "Internal Server Error", 502: "Bad Gateway", 503: "Service Unavailable",
        504: "Gateway Timeout",
    };
    const LAST_KEY = "acr-rq-last";
    const COLLAPSED_KEY = "acr-rq-collapsed";

    let collections = [];
    let history = [];
    let storePath = "";
    let cur = { colId: null, reqId: null, data: blank(), snapshot: "" };
    let lastResult = null;
    let respRawMode = false;
    let sending = false;
    let collapsed = new Set(readJSON(COLLAPSED_KEY, []));
    let picked = new WeakMap(); // form-data row -> File chosen in the browser

    function blank() {
        return { name: "Untitled request", method: "GET", url: "", params: [], headers: [], body_mode: "none", raw_type: "text", body: "", fields: [] };
    }
    function readJSON(key, fallback) {
        try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch (_) { return fallback; }
    }
    function esc(s) {
        return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
    }
    function clone(o) { return JSON.parse(JSON.stringify(o)); }

    async function api(method, url, body) {
        const opts = { method, headers: { "X-ACR-Request": "1" } };
        if (body !== undefined) {
            opts.headers["Content-Type"] = "application/json";
            opts.body = JSON.stringify(body);
        }
        const res = await fetch(url, opts);
        let data = {};
        try { data = await res.json(); } catch (_) { /* empty body */ }
        if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
        return data;
    }

    let toastTimer = null;
    function toast(msg, kind = "ok") {
        els.toast.textContent = msg;
        els.toast.className = `rq-toast is-${kind}`;
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => els.toast.classList.add("hidden"), kind === "error" ? 5000 : 2200);
    }

    // ── Dialog (prompt / pick collection / confirm) ───────────────
    const dlg = { el: $("rq-dialog"), title: $("rq-dialog-title"), body: $("rq-dialog-body"), ok: $("rq-dialog-ok"),
                  cancel: $("rq-dialog-cancel"), close: $("rq-dialog-close"), done: null };
    function openDialog({ title, okLabel = "OK", danger = false, html = "", wide = false, read = () => true }) {
        if (dlg.done) dlg.done(null);
        dlg.el.querySelector(".rq-dialog-panel").classList.toggle("is-wide", wide);
        dlg.title.textContent = title;
        dlg.body.innerHTML = html;
        dlg.ok.textContent = okLabel;
        dlg.ok.classList.toggle("delete-confirm-btn", danger);
        dlg.ok.classList.toggle("btn-primary", !danger);
        dlg.el.classList.remove("hidden");
        const first = dlg.body.querySelector("input, select");
        (first || dlg.ok).focus();
        if (first && first.select) first.select();
        return new Promise((resolve) => {
            dlg.done = (value) => { dlg.done = null; dlg.el.classList.add("hidden"); resolve(value); };
            dlg.read = read;
        });
    }
    function confirmDialog() {
        if (!dlg.done) return;
        const value = dlg.read(dlg.body);
        if (value === undefined) return; // read() reported a problem and keeps the dialog open
        dlg.done(value);
    }
    dlg.ok.addEventListener("click", confirmDialog);
    [dlg.cancel, dlg.close].forEach((b) => b.addEventListener("click", () => dlg.done && dlg.done(null)));
    dlg.el.addEventListener("click", (e) => { if (e.target === dlg.el && dlg.done) dlg.done(null); });
    dlg.el.addEventListener("keydown", (e) => {
        if (e.key === "Escape") { e.preventDefault(); dlg.done && dlg.done(null); }
        if (e.key === "Enter" && e.target.tagName !== "TEXTAREA") { e.preventDefault(); confirmDialog(); }
    });
    function askText(title, label, value, okLabel) {
        return openDialog({
            title, okLabel,
            html: `<label class="form-label">${esc(label)}</label><input type="text" class="form-input" id="rq-dlg-text" maxlength="120" value="${esc(value || "")}">`,
            read: (body) => {
                const v = body.querySelector("#rq-dlg-text").value.trim();
                if (!v) { body.querySelector("#rq-dlg-text").focus(); return undefined; }
                return v;
            },
        });
    }
    function askConfirm(title, message, okLabel) {
        return openDialog({ title, okLabel, danger: true, html: `<p>${message}</p>` });
    }
    async function confirmDiscard() {
        if (!isDirty()) return true;
        return !!(await askConfirm("Discard changes?", "This request has unsaved changes. They will be lost.", "Discard"));
    }

    // ── Key/value row editors ─────────────────────────────────────
    // With `files: true` (form-data) each row is Text or File. A File row takes a path on this computer
    // or a file picked in the browser; the picked File is kept in `picked`, its name in row.file_name.
    function kvEditor(container, { toggle = true, files = false, keyPh = "Key", valPh = "Value", onChange }) {
        let rows = [];
        function rowEl(row) {
            const el = document.createElement("div");
            el.className = "rq-kv-row" + (files ? " has-type" : "") + (row ? "" : " is-blank");
            el.innerHTML = (toggle ? `<input type="checkbox" class="rq-kv-on" aria-label="Send this row" checked>` : `<span class="rq-kv-pad"></span>`) +
                `<input type="text" class="rq-kv-key" placeholder="${esc(keyPh)}" aria-label="${esc(keyPh)}" spellcheck="false">` +
                (files ? `<select class="rq-kv-type" aria-label="Field type"><option value="text">Text</option><option value="file">File</option></select>` : "") +
                `<span class="rq-kv-value">
                    <input type="text" class="rq-kv-val" placeholder="${esc(valPh)}" aria-label="${esc(valPh)}" spellcheck="false">
                    ${files ? `<span class="rq-file-chip hidden"><svg class="icon icon-sm"><use href="#i-file"/></svg><span class="rq-file-name"></span><button type="button" class="rq-file-clear" aria-label="Remove chosen file" title="Remove chosen file">&times;</button></span>
                    <button type="button" class="rq-btn rq-file-pick hidden" title="Choose a file to upload"><svg class="icon icon-sm"><use href="#i-plus"/></svg><span>Choose file</span></button>
                    <input type="file" class="rq-file-input" hidden>` : ""}
                </span>` +
                `<button type="button" class="rq-kv-del" aria-label="Remove row" title="Remove row">&times;</button>`;
            const on = el.querySelector(".rq-kv-on"), key = el.querySelector(".rq-kv-key"), val = el.querySelector(".rq-kv-val");
            const type = el.querySelector(".rq-kv-type"), chip = el.querySelector(".rq-file-chip"), pick = el.querySelector(".rq-file-pick");
            const fileInput = el.querySelector(".rq-file-input");
            let r = row;
            if (r) { key.value = r.key; val.value = r.value; if (on) on.checked = r.enabled !== false; if (type) type.value = r.type === "file" ? "file" : "text"; }
            el.classList.toggle("is-off", !!(r && r.enabled === false));
            const ensure = () => {
                if (r) return;
                r = { key: "", value: "", enabled: true };
                if (type && type.value === "file") r.type = "file";
                rows.push(r);
                el.classList.remove("is-blank");
                container.appendChild(rowEl(null)); // keep one empty row at the end for typing
            };
            const paintFile = () => {
                if (!files) return;
                const isFile = type.value === "file";
                el.classList.toggle("is-file", isFile);
                const file = r && picked.get(r);
                const name = file ? file.name : (r && r.file_name) || "";
                chip.classList.toggle("hidden", !isFile || !name);
                chip.classList.toggle("is-missing", !!(isFile && name && !file));
                chip.querySelector(".rq-file-name").textContent = file ? `${name} · ${formatSize(file.size).join(" ")}` : name ? `${name} (choose again)` : "";
                chip.title = file ? name : name ? "Picked files are not kept after a reload. Choose the file again." : "";
                val.classList.toggle("hidden", isFile && !!file);
                val.placeholder = isFile ? "Path on this computer, or choose a file" : valPh;
                pick.classList.toggle("hidden", !isFile);
                pick.querySelector("span").textContent = name ? "Change" : "Choose file";
            };
            key.addEventListener("input", () => { ensure(); r.key = key.value; onChange(rows); });
            val.addEventListener("input", () => { ensure(); r.value = val.value; onChange(rows); });
            if (on) on.addEventListener("change", () => { ensure(); r.enabled = on.checked; el.classList.toggle("is-off", !on.checked); onChange(rows); });
            if (files) {
                type.addEventListener("change", () => {
                    ensure();
                    if (type.value === "file") r.type = "file";
                    else { delete r.type; delete r.file_name; picked.delete(r); }
                    paintFile(); onChange(rows);
                });
                pick.addEventListener("click", () => fileInput.click());
                fileInput.addEventListener("change", () => {
                    const file = fileInput.files && fileInput.files[0];
                    fileInput.value = "";
                    if (!file) return;
                    ensure();
                    r.type = "file";
                    picked.set(r, file);
                    r.file_name = file.name;
                    if (!r.key.trim()) { r.key = "file"; key.value = "file"; }
                    paintFile(); onChange(rows);
                });
                chip.querySelector(".rq-file-clear").addEventListener("click", () => {
                    if (!r) return;
                    picked.delete(r); delete r.file_name;
                    paintFile(); onChange(rows);
                });
                paintFile();
            }
            el.querySelector(".rq-kv-del").addEventListener("click", () => {
                if (!r) { key.value = ""; val.value = ""; return; }
                rows.splice(rows.indexOf(r), 1);
                picked.delete(r);
                el.remove();
                onChange(rows);
            });
            return el;
        }
        return {
            set(list) { rows = list || []; container.replaceChildren(...rows.map(rowEl), rowEl(null)); },
            get: () => rows,
        };
    }

    // Params mirror the URL's query string, so either can be edited.
    function splitUrl(url) {
        const hashAt = url.indexOf("#");
        const hash = hashAt >= 0 ? url.slice(hashAt) : "";
        const rest = hashAt >= 0 ? url.slice(0, hashAt) : url;
        const q = rest.indexOf("?");
        return { base: q >= 0 ? rest.slice(0, q) : rest, query: q >= 0 ? rest.slice(q + 1) : "", hash };
    }
    const safeDecode = (s) => { try { return decodeURIComponent(s.replace(/\+/g, " ")); } catch (_) { return s; } };
    // Light encoding only: ${ENV:NAME} placeholders must survive in the URL as typed.
    const encPart = (s, isKey) => s.replace(/%(?![0-9A-Fa-f]{2})/g, "%25").replace(/&/g, "%26").replace(/#/g, "%23")
        .replace(/ /g, "%20").replace(isKey ? /=/g : /(?!)/g, "%3D");
    function paramsFromUrl(url) {
        const { query } = splitUrl(url);
        if (!query) return [];
        return query.split("&").filter(Boolean).map((part) => {
            const i = part.indexOf("=");
            return { key: safeDecode(i >= 0 ? part.slice(0, i) : part), value: i >= 0 ? safeDecode(part.slice(i + 1)) : "", enabled: true };
        });
    }
    function urlWithParams(url, rows) {
        const { base, hash } = splitUrl(url);
        const q = rows.filter((r) => r.enabled !== false && (r.key || r.value))
            .map((r) => encPart(r.key, true) + (r.value || r.key ? "=" + encPart(r.value, false) : "")).join("&");
        return base + (q ? "?" + q : "") + hash;
    }

    const params = kvEditor($("rq-params"), {
        toggle: true, keyPh: "Query parameter", onChange: (rows) => {
            cur.data.params = rows;
            cur.data.url = urlWithParams(cur.data.url, rows);
            els.url.value = cur.data.url;
            changed();
        },
    });
    const headers = kvEditor($("rq-headers"), { keyPh: "Header", onChange: (rows) => { cur.data.headers = rows; changed(); } });
    const fields = kvEditor($("rq-fields"), { files: true, keyPh: "Field", onChange: (rows) => { cur.data.fields = rows; changed(); } });

    // ── Editor ────────────────────────────────────────────────────
    function snapshotOf(data) { return JSON.stringify(normalize(data)); }
    function cleanAuth(a) {
        if (!a || !a.type) return null;
        if (a.type === "inherit") return { type: "inherit" };
        const keep = { bearer: ["token"], basic: ["username", "password"], digest: ["username", "password"], apikey: ["key", "value", "in"] }[a.type] || [];
        const out = { type: a.type };
        keep.forEach((k) => { out[k] = a[k] == null ? (k === "in" ? "header" : "") : String(a[k]); });
        return out;
    }
    function cleanSettings(s) {
        if (!s) return null;
        const timeout = Math.min(300, Math.max(1, Number(s.timeout) || 30));
        const follow_redirects = s.follow_redirects !== false;
        const verify_ssl = s.verify_ssl !== false;
        if (timeout === 30 && follow_redirects && verify_ssl) return null;
        return { timeout, follow_redirects, verify_ssl };
    }
    function normalize(d) {
        const rows = (list) => (list || []).filter((r) => r.key.trim() || r.value.trim() || r.file_name).map((r) => {
            const out = { key: r.key, value: r.value, enabled: r.enabled !== false };
            if (r.type === "file") { out.type = "file"; if (r.file_name) out.file_name = r.file_name; }
            return out;
        });
        const out = { name: d.name.trim() || "Untitled request", method: d.method, url: d.url.trim(), headers: rows(d.headers),
                      body_mode: d.body_mode, body: d.body, fields: rows(d.fields) };
        if (d.body_mode === "raw") out.raw_type = d.raw_type || "text";
        const pRows = rows(d.params);
        if (pRows.some((r) => r.enabled === false)) out.params = pRows;
        const auth = cleanAuth(d.auth);
        if (auth) out.auth = auth;
        const settings = cleanSettings(d.settings);
        if (settings) out.settings = settings;
        return out;
    }
    function isDirty() { return snapshotOf(cur.data) !== cur.snapshot; }
    function findSaved(colId, reqId) {
        const col = collections.find((c) => c.id === colId);
        return col ? { col, req: col.requests.find((r) => r.id === reqId) } : { col: null, req: null };
    }

    function loadIntoEditor(data, colId = null, reqId = null) {
        cur = { colId, reqId, data: clone(data), snapshot: "" };
        if (!cur.data.raw_type) cur.data.raw_type = "text";
        const urlParams = paramsFromUrl(cur.data.url);
        const disabledParams = (cur.data.params || []).filter((p) => p.enabled === false);
        cur.data.params = [...urlParams, ...disabledParams];
        cur.snapshot = snapshotOf(cur.data); // history entries are already stored, so they start clean
        els.name.value = cur.data.name;
        els.method.value = cur.data.method;
        els.url.value = cur.data.url;
        params.set(cur.data.params);
        headers.set(cur.data.headers);
        picked = new WeakMap();
        fields.set(cur.data.fields);
        els.body.value = cur.data.body;
        els.rawType.value = cur.data.raw_type || "text";
        const st = cur.data.settings || {};
        els.setTimeout.value = st.timeout ?? 30;
        els.setRedirects.checked = st.follow_redirects !== false;
        els.setSsl.checked = st.verify_ssl !== false;
        setBodyMode(cur.data.body_mode, false);
        paintAuth();
        localStorage.setItem(LAST_KEY, JSON.stringify(colId ? { colId, reqId } : {}));
        changed();
        renderCollections();
    }

    function changed() {
        const { col } = findSaved(cur.colId, cur.reqId);
        els.where.innerHTML = col ? `in <b>${esc(col.name)}</b>` : "Not saved";
        els.dirty.classList.toggle("hidden", !isDirty() || !cur.colId);
        els.duplicate.disabled = els.del.disabled = !cur.reqId;
        els.method.className = `rq-method ${METHOD_CLASS(cur.data.method)}`;
        const on = (rows) => rows.filter((r) => r.enabled !== false && r.key.trim()).length;
        setCount("rq-count-params", (cur.data.params || paramsFromUrl(cur.data.url)).filter((r) => r.enabled !== false && r.key).length);
        setCount("rq-count-headers", on(cur.data.headers));
        $("rq-count-auth").textContent = cur.data.auth && cur.data.auth.type ? "•" : "";
        $("rq-count-body").textContent = cur.data.body_mode === "none" ? "" : "•";
        $("rq-count-settings").textContent = cleanSettings(cur.data.settings) ? "•" : "";
        validateJson();
    }
    function setCount(id, n) { $(id).textContent = n ? String(n) : ""; }

    els.name.addEventListener("input", () => { cur.data.name = els.name.value; changed(); });
    els.method.addEventListener("change", () => { cur.data.method = els.method.value; changed(); });
    els.url.addEventListener("input", () => {
        cur.data.url = els.url.value;
        const disabled = (cur.data.params || []).filter((p) => p.enabled === false);
        cur.data.params = [...paramsFromUrl(cur.data.url), ...disabled];
        params.set(cur.data.params);
        changed();
    });
    const readSettings = () => {
        cur.data.settings = {
            timeout: Math.min(300, Math.max(1, Number(els.setTimeout.value) || 30)),
            follow_redirects: els.setRedirects.checked,
            verify_ssl: els.setSsl.checked,
        };
        changed();
    };
    els.setTimeout.addEventListener("input", readSettings);
    [els.setRedirects, els.setSsl].forEach((el) => el.addEventListener("change", readSettings));
    els.body.addEventListener("input", () => { cur.data.body = els.body.value; changed(); });
    els.body.addEventListener("keydown", (e) => {
        if (e.key !== "Tab" || e.shiftKey) return;
        e.preventDefault();
        els.body.setRangeText("  ", els.body.selectionStart, els.body.selectionEnd, "end");
        cur.data.body = els.body.value;
        changed();
    });

    // Auth tab: the type picks which fields show; cur.data.auth holds only the fields of that type.
    const authBox = $("rq-auth");
    const inheritBox = $("rq-auth-inherit-box");
    const inheritText = $("rq-auth-inherit-text");
    const AUTH_LABELS = { bearer: "Bearer token", basic: "Basic auth", apikey: "API key", digest: "Digest auth" };
    function paintAuth() {
        const a = cur.data.auth || {};
        authBox.querySelector("#rq-auth-type").value = a.type || "";
        authBox.querySelectorAll("[data-auth]").forEach((el) => { el.value = a[el.dataset.auth] == null ? (el.dataset.auth === "in" ? "header" : "") : a[el.dataset.auth]; });
        authBox.querySelectorAll(".rq-auth-field").forEach((f) => f.classList.toggle("hidden", !(a.type && f.dataset.kinds.split(" ").includes(a.type))));
        const isInherit = a.type === "inherit";
        $("rq-auth-none-note").classList.toggle("hidden", !!a.type);
        inheritBox.classList.toggle("hidden", !isInherit);
        if (isInherit) {
            const { col } = findSaved(cur.colId, cur.reqId);
            if (!col) {
                inheritText.textContent = "Save this request to a collection to inherit its authorization.";
                $("rq-edit-col-auth").classList.add("hidden");
            } else {
                const ca = col.auth;
                inheritText.innerHTML = ca && ca.type
                    ? `Using <b>${esc(AUTH_LABELS[ca.type] || ca.type)}</b> from <b>${esc(col.name)}</b>.`
                    : `<b>${esc(col.name)}</b> has no authorization set yet.`;
                $("rq-edit-col-auth").classList.remove("hidden");
            }
        }
    }
    $("rq-edit-col-auth").addEventListener("click", () => {
        const { col } = findSaved(cur.colId, cur.reqId);
        if (col) openCollectionSettings(col, "auth");
    });
    function readAuth() {
        const type = authBox.querySelector("#rq-auth-type").value;
        if (!type) return null;
        if (type === "inherit") return { type: "inherit" };
        const auth = { type };
        authBox.querySelectorAll(".rq-auth-field").forEach((f) => {
            if (!f.dataset.kinds.split(" ").includes(type)) return;
            const el = f.querySelector("[data-auth]");
            auth[el.dataset.auth] = el.value;
        });
        return auth;
    }
    authBox.addEventListener("input", (e) => { if (e.target.id !== "rq-auth-type") { cur.data.auth = readAuth(); changed(); } });
    authBox.addEventListener("change", (e) => { cur.data.auth = readAuth(); paintAuth(); changed(); if (e.target.id === "rq-auth-type") { const f = authBox.querySelector(".rq-auth-field:not(.hidden) input"); if (f) f.focus(); } });
    const RAW_CTYPES = { text: "text/plain", xml: "application/xml", html: "text/html", javascript: "application/javascript" };
    function setBodyMode(mode, mark = true) {
        cur.data.body_mode = mode;
        document.querySelectorAll("#rq-body-modes .rq-seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.mode === mode));
        const pane = mode === "form" || mode === "urlencoded" ? "fields" : mode === "raw" ? "json" : mode;
        document.querySelectorAll(".rq-bodymode").forEach((p) => p.classList.toggle("hidden", p.dataset.bodymode !== pane));
        els.beautify.classList.toggle("hidden", mode !== "json");
        els.rawType.classList.toggle("hidden", mode !== "raw");
        els.jsonState.classList.toggle("hidden", mode !== "json");
        els.body.placeholder = mode === "raw" ? "Enter raw request body…" : '{ "key": "value" }';
        if (mode === "json" && !cur.data.headers.some((h) => h.key.trim().toLowerCase() === "content-type") && mark) {
            cur.data.headers.push({ key: "Content-Type", value: "application/json", enabled: true });
            headers.set(cur.data.headers);
        }
        if (mode === "raw" && !cur.data.headers.some((h) => h.key.trim().toLowerCase() === "content-type") && mark) {
            cur.data.headers.push({ key: "Content-Type", value: RAW_CTYPES[cur.data.raw_type || "text"] || "text/plain", enabled: true });
            headers.set(cur.data.headers);
        }
        if (mark) changed();
    }
    els.rawType.addEventListener("change", () => {
        const prev = RAW_CTYPES[cur.data.raw_type || "text"];
        cur.data.raw_type = els.rawType.value;
        const next = RAW_CTYPES[cur.data.raw_type] || "text/plain";
        const ct = cur.data.headers.find((h) => h.key.trim().toLowerCase() === "content-type");
        if (ct && ct.value === prev) { ct.value = next; headers.set(cur.data.headers); }
        changed();
    });
    document.querySelectorAll("#rq-body-modes .rq-seg-btn").forEach((b) => b.addEventListener("click", () => setBodyMode(b.dataset.mode)));

    function validateJson() {
        if (cur.data.body_mode !== "json" || !cur.data.body.trim()) { els.jsonState.textContent = ""; els.jsonState.className = "rq-json-state"; return; }
        if (/\$\{[^}]+\}/.test(cur.data.body)) { els.jsonState.textContent = "Contains ${…} placeholders; checked when sent"; els.jsonState.className = "rq-json-state"; return; }
        try { JSON.parse(cur.data.body); els.jsonState.textContent = "Valid JSON"; els.jsonState.className = "rq-json-state is-ok"; }
        catch (e) { els.jsonState.textContent = e.message; els.jsonState.className = "rq-json-state is-bad"; }
    }
    els.beautify.addEventListener("click", () => {
        try {
            els.body.value = JSON.stringify(JSON.parse(els.body.value), null, 2);
            cur.data.body = els.body.value;
            changed();
        } catch (e) { toast("Body is not valid JSON: " + e.message, "error"); }
    });

    // Tabs (request and response groups)
    document.querySelectorAll(".rq-tabs").forEach((group) => {
        const section = group.closest(".rq-tile");
        group.querySelectorAll(".rq-tab").forEach((tab) => tab.addEventListener("click", () => {
            group.querySelectorAll(".rq-tab").forEach((t) => t.classList.toggle("active", t === tab));
            section.querySelectorAll(":scope > .rq-pane").forEach((p) => p.classList.toggle("hidden", p.dataset.pane !== tab.dataset.tab));
        }));
    });

    // ── Collections and history lists ─────────────────────────────
    const sideTabs = document.querySelectorAll(".rq-side-tab");
    let sideView = "collections";
    sideTabs.forEach((t) => t.addEventListener("click", () => {
        sideView = t.dataset.side;
        sideTabs.forEach((x) => { x.classList.toggle("active", x === t); x.setAttribute("aria-selected", String(x === t)); });
        els.collections.classList.toggle("hidden", sideView !== "collections");
        els.history.classList.toggle("hidden", sideView !== "history");
        $("rq-side-title").textContent = sideView === "history" ? "History" : "Collections";
        els.search.placeholder = sideView === "history" ? "Filter history" : "Filter requests";
        if (sideView === "history") refreshHistory();
    }));
    // Re-read the history (it also changes from other tabs) so the list and its "x min ago" labels are current.
    async function refreshHistory() {
        try { history = (await api("GET", "/api/requests/history")).history || []; } catch (_) { /* keep the old list */ }
        renderHistory();
        renderCollections();
    }
    els.search.addEventListener("input", () => { renderCollections(); renderHistory(); });

    const matches = (q, ...parts) => !q || parts.some((p) => String(p || "").toLowerCase().includes(q));

    function renderCollections() {
        const q = els.search.value.trim().toLowerCase();
        if (!collections.length) {
            els.collections.innerHTML = `<div class="rq-empty-box"><p>No collections yet.</p><button type="button" class="btn btn-subtle btn-sm" data-act="new-col"><svg class="icon icon-sm"><use href="#i-folder"/></svg> New collection</button></div>`;
            return;
        }
        const lastStatus = new Map();
        history.forEach((h) => {
            const key = `${h.request.method} ${h.request.url}`;
            if (!lastStatus.has(key)) lastStatus.set(key, Math.max(0, h.status_code || 0));
        });
        const led = (r) => {
            const key = `${r.method} ${r.url}`;
            if (!lastStatus.has(key)) return `<span class="rq-led" title="Not sent yet"></span>`;
            const code = lastStatus.get(key);
            return `<span class="rq-led ${statusClass(code)}" title="Last send: ${code || "no response"}"></span>`;
        };
        const out = [];
        collections.forEach((col) => {
            const colHit = matches(q, col.name);
            const reqs = col.requests.filter((r) => colHit || matches(q, r.name, r.url, r.method));
            if (q && !colHit && !reqs.length) return;
            const open = q ? true : !collapsed.has(col.id);
            out.push(`<div class="rq-col${open ? " is-open" : ""}" data-col="${col.id}">
                <div class="rq-col-head">
                    <button type="button" class="rq-col-toggle" data-act="toggle" aria-expanded="${open}">
                        <svg class="icon icon-sm rq-chev"><use href="#i-chevron-down"/></svg>
                        <svg class="icon icon-sm"><use href="#i-folder"/></svg>
                        <span class="rq-col-name">${esc(col.name)}</span>
                        <span class="rq-col-count">${col.requests.length}</span>
                    </button>
                    <span class="rq-col-actions">
                        <button type="button" class="rq-icon" data-act="add" title="New request in ${esc(col.name)}" aria-label="New request in ${esc(col.name)}"><svg class="icon icon-sm"><use href="#i-plus"/></svg></button>
                        <button type="button" class="rq-icon${col.auth && col.auth.type ? " is-set" : ""}" data-act="settings" title="Collection settings (Auth, Variables, Headers, Export)" aria-label="Settings for ${esc(col.name)}"><svg class="icon icon-sm"><use href="#i-sliders"/></svg></button>
                        <button type="button" class="rq-icon" data-act="to-flow" title="Turn into a flow" aria-label="Turn ${esc(col.name)} into a flow"><svg class="icon icon-sm"><use href="#i-flow"/></svg></button>
                        <button type="button" class="rq-icon rq-icon-danger" data-act="delete-col" title="Delete collection" aria-label="Delete ${esc(col.name)}"><svg class="icon icon-sm"><use href="#i-trash"/></svg></button>
                    </span>
                </div>
                <div class="rq-col-body">${reqs.length ? reqs.map((r) => `
                    <button type="button" class="rq-item${cur.reqId === r.id ? " active" : ""}" data-act="open" data-req="${r.id}" title="${esc(r.url || r.name)}">
                        <span class="rq-m ${METHOD_CLASS(r.method)}">${esc(r.method)}</span><span class="rq-item-name">${esc(r.name)}</span>${led(r)}
                    </button>`).join("") : `<p class="rq-col-empty">No requests yet</p>`}
                </div>
            </div>`);
        });
        els.collections.innerHTML = out.join("") || `<p class="rq-col-empty">Nothing matches “${esc(q)}”.</p>`;
    }

    function timeAgo(iso) {
        const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
        if (!isFinite(s)) return "";
        if (s < 60) return "just now";
        if (s < 3600) return `${Math.floor(s / 60)}m ago`;
        if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
        return `${Math.floor(s / 86400)}d ago`;
    }
    function statusClass(code) {
        if (!(code > 0)) return "s-err";
        return code < 300 ? "s-2xx" : code < 400 ? "s-3xx" : code < 500 ? "s-4xx" : "s-5xx";
    }
    function renderHistory() {
        const q = els.search.value.trim().toLowerCase();
        const items = history.filter((h) => matches(q, h.request && h.request.name, h.request && h.request.url, h.request && h.request.method, h.status_code));
        if (!history.length) { els.history.innerHTML = `<div class="rq-empty-box"><p>Requests you send show up here.</p></div>`; return; }
        els.history.innerHTML = items.map((h) => `
            <div class="rq-hist-row">
            <button type="button" class="rq-item rq-hist" data-act="history" data-hist="${esc(h.id)}" title="${esc(h.request.url)}">
                <span class="rq-m ${METHOD_CLASS(h.request.method)}">${esc(h.request.method)}</span>
                <span class="rq-item-name">${esc(h.request.url.replace(/^https?:\/\//, "") || h.request.name)}</span>
                <span class="rq-hist-meta"><span class="rq-code ${statusClass(h.status_code)}" title="${esc(h.error || "")}">${h.status_code > 0 ? h.status_code : "ERR"}</span><span>${esc(timeAgo(h.at))}</span></span>
            </button>
            <button type="button" class="rq-icon rq-icon-danger rq-hist-del" data-act="delete-history" data-hist="${esc(h.id)}" title="Remove from history" aria-label="Remove from history"><svg class="icon icon-sm"><use href="#i-trash"/></svg></button>
            </div>`).join("") + (items.length ? "" : `<p class="rq-col-empty">Nothing matches “${esc(q)}”.</p>`) +
            `<button type="button" class="rq-clear-history" data-act="clear-history"><svg class="icon icon-sm"><use href="#i-trash"/></svg> Clear history</button>`;
    }

    els.collections.addEventListener("click", async (e) => {
        const btn = e.target.closest("[data-act]");
        if (!btn) return;
        const colEl = btn.closest(".rq-col");
        const colId = colEl && colEl.dataset.col;
        const col = collections.find((c) => c.id === colId);
        switch (btn.dataset.act) {
            case "new-col": return newCollection();
            case "settings": return openCollectionSettings(col);
            case "to-flow": return convertToFlow(col);
            case "toggle":
                collapsed.has(colId) ? collapsed.delete(colId) : collapsed.add(colId);
                localStorage.setItem(COLLAPSED_KEY, JSON.stringify([...collapsed]));
                return renderCollections();
            case "open": {
                const req = col.requests.find((r) => r.id === btn.dataset.req);
                if (!req || (cur.reqId === req.id)) return;
                if (await confirmDiscard()) loadIntoEditor(req, col.id, req.id);
                return;
            }
            case "add": {
                if (!(await confirmDiscard())) return;
                const fresh = { ...blank() };
                if (col.auth && col.auth.type) fresh.auth = { type: "inherit" };
                return createInCollection(col, fresh);
            }
            case "rename": {
                const name = await askText("Rename collection", "Collection name", col.name, "Rename");
                if (!name) return;
                try { Object.assign(col, await api("PATCH", `/api/collections/${col.id}`, { name })); sortCollections(); renderAll(); }
                catch (err) { toast(err.message, "error"); }
                return;
            }
            case "delete-col": {
                const n = col.requests.length;
                const ok = await askConfirm("Delete collection?", `<b>${esc(col.name)}</b> and its ${n} saved request${n === 1 ? "" : "s"} will be deleted. This cannot be undone.`, "Delete collection");
                if (!ok) return;
                try {
                    await api("DELETE", `/api/collections/${col.id}`);
                    collections = collections.filter((c) => c.id !== col.id);
                    if (cur.colId === col.id) { cur.colId = null; cur.reqId = null; cur.snapshot = snapshotOf(blank()); }
                    renderAll(); changed();
                    toast("Collection deleted");
                } catch (err) { toast(err.message, "error"); }
            }
        }
    });
    els.history.addEventListener("click", async (e) => {
        const btn = e.target.closest("[data-act]");
        if (!btn) return;
        if (btn.dataset.act === "clear-history") {
            if (!(await askConfirm("Clear history?", "All recent sends will be removed from the list.", "Clear history"))) return;
            try { await api("DELETE", "/api/requests/history"); history = []; renderHistory(); }
            catch (err) { toast(err.message, "error"); }
            return;
        }
        if (btn.dataset.act === "delete-history") {
            try { await api("DELETE", `/api/requests/history/${encodeURIComponent(btn.dataset.hist)}`); history = history.filter((x) => x.id !== btn.dataset.hist); renderHistory(); }
            catch (err) { toast(err.message, "error"); }
            return;
        }
        const h = history.find((x) => x.id === btn.dataset.hist);
        if (h && (await confirmDiscard())) {
            loadIntoEditor({ ...blank(), ...h.request });
            if ("response_body" in h || h.error || h.status_code > 0) {
                showResult(h, { fromHistory: true, at: h.at });
            }
        }
    });

    async function openCollectionSettings(col, startTab = "auth") {
        const auth = col.auth || {};
        const promise = openDialog({
            title: `${col.name} — Collection settings`,
            okLabel: "Save settings",
            wide: true,
            html: `
                <div class="rq-tabs rq-dlg-tabs" role="tablist">
                    <button type="button" class="rq-tab${startTab === "auth" ? " active" : ""}" data-ctab="auth">Authorization</button>
                    <button type="button" class="rq-tab${startTab === "vars" ? " active" : ""}" data-ctab="vars">Variables</button>
                    <button type="button" class="rq-tab${startTab === "headers" ? " active" : ""}" data-ctab="headers">Common headers</button>
                    <button type="button" class="rq-tab${startTab === "general" ? " active" : ""}" data-ctab="general">General &amp; Export</button>
                </div>
                <div class="rq-cpane${startTab !== "auth" ? " hidden" : ""}" data-cpane="auth">
                    <div class="rq-auth" id="rq-col-auth">
                        <div class="rq-auth-left">
                            <label class="rq-auth-label" for="rq-col-auth-type">Auth Type</label>
                            <select id="rq-col-auth-type" class="form-input rq-auth-input">
                                <option value="">No auth</option><option value="bearer">Bearer token</option>
                                <option value="basic">Basic</option><option value="apikey">API key</option><option value="digest">Digest</option>
                            </select>
                            <p class="rq-hint rq-auth-note">Requests set to <b>Inherit auth from collection</b> will use this authorization automatically.</p>
                        </div>
                        <div class="rq-auth-right">
                            <p class="rq-empty rq-auth-none" id="rq-col-auth-none">No collection-level authorization configured.</p>
                            <div class="rq-auth-field" data-kinds="bearer"><label class="rq-auth-label">Token</label><input class="form-input rq-auth-input" data-auth="token" placeholder="{{token}} or \${ENV:API_TOKEN}" autocomplete="off" spellcheck="false"></div>
                            <div class="rq-auth-field" data-kinds="basic digest"><label class="rq-auth-label">Username</label><input class="form-input rq-auth-input" data-auth="username" autocomplete="off" spellcheck="false"></div>
                            <div class="rq-auth-field" data-kinds="basic digest"><label class="rq-auth-label">Password</label><input class="form-input rq-auth-input" data-auth="password" placeholder="{{password}} or \${ENV:API_PASSWORD}" autocomplete="off" spellcheck="false"></div>
                            <div class="rq-auth-field" data-kinds="apikey"><label class="rq-auth-label">Name</label><input class="form-input rq-auth-input" data-auth="key" placeholder="X-API-Key" autocomplete="off" spellcheck="false"></div>
                            <div class="rq-auth-field" data-kinds="apikey"><label class="rq-auth-label">Value</label><input class="form-input rq-auth-input" data-auth="value" placeholder="{{apiKey}} or \${ENV:API_KEY}" autocomplete="off" spellcheck="false"></div>
                            <div class="rq-auth-field" data-kinds="apikey"><label class="rq-auth-label">Send in</label>
                                <select class="form-input rq-auth-input" data-auth="in"><option value="header">Header</option><option value="query">Query parameter</option><option value="cookie">Cookie</option></select></div>
                        </div>
                    </div>
                </div>
                <div class="rq-cpane${startTab !== "vars" ? " hidden" : ""}" data-cpane="vars">
                    <div id="rq-col-vars" class="rq-kv"></div>
                    <p class="rq-hint">Use <code>&#123;&#123;name&#125;&#125;</code> anywhere in this collection's URLs, headers, auth, or body.</p>
                </div>
                <div class="rq-cpane${startTab !== "headers" ? " hidden" : ""}" data-cpane="headers">
                    <div id="rq-col-headers" class="rq-kv"></div>
                    <p class="rq-hint">Sent with every request in this collection. Request-level headers with the same name override these.</p>
                </div>
                <div class="rq-cpane${startTab !== "general" ? " hidden" : ""}" data-cpane="general">
                    <label class="form-label" for="rq-col-name">Collection name</label>
                    <input type="text" class="form-input" id="rq-col-name" maxlength="120" value="${esc(col.name)}">
                    <label class="form-label" for="rq-col-desc" style="margin-top:0.75rem">Description</label>
                    <textarea id="rq-col-desc" class="form-input" rows="3" maxlength="1000" placeholder="Optional notes about this API collection">${esc(col.description || "")}</textarea>
                    <div class="rq-col-export-row">
                        <a class="btn btn-subtle btn-sm" href="/api/collections/${encodeURIComponent(col.id)}/export?download=1" download><svg class="icon icon-sm"><use href="#i-download"/></svg> Export Postman v2.1 JSON</a>
                        <button type="button" class="btn btn-subtle btn-sm" id="rq-col-to-flow"><svg class="icon icon-sm"><use href="#i-flow"/></svg> Turn into a flow</button>
                    </div>
                </div>`,
            read: (body) => {
                const name = body.querySelector("#rq-col-name").value.trim();
                if (!name) { body.querySelector("#rq-col-name").focus(); return undefined; }
                const cAuthBox = body.querySelector("#rq-col-auth");
                const type = cAuthBox.querySelector("#rq-col-auth-type").value;
                let nextAuth = null;
                if (type) {
                    nextAuth = { type };
                    cAuthBox.querySelectorAll(".rq-auth-field").forEach((f) => {
                        if (!f.dataset.kinds.split(" ").includes(type)) return;
                        const el = f.querySelector("[data-auth]");
                        nextAuth[el.dataset.auth] = el.value;
                    });
                }
                const cleanRows = (list) => (list || []).filter((r) => r.key.trim() || r.value.trim())
                    .map((r) => ({ key: r.key, value: r.value, enabled: r.enabled !== false }));
                return {
                    name,
                    description: body.querySelector("#rq-col-desc").value.trim(),
                    auth: nextAuth,
                    variables: cleanRows(colVarsEditor.get()),
                    headers: cleanRows(colHdrsEditor.get()),
                };
            },
        });
        const body = dlg.body;
        body.querySelectorAll("[data-ctab]").forEach((t) => t.addEventListener("click", () => {
            body.querySelectorAll("[data-ctab]").forEach((x) => x.classList.toggle("active", x === t));
            body.querySelectorAll("[data-cpane]").forEach((p) => p.classList.toggle("hidden", p.dataset.cpane !== t.dataset.ctab));
        }));
        const cAuthBox = body.querySelector("#rq-col-auth");
        const paintColAuth = () => {
            const t = cAuthBox.querySelector("#rq-col-auth-type").value;
            cAuthBox.querySelector("#rq-col-auth-none").classList.toggle("hidden", !!t);
            cAuthBox.querySelectorAll(".rq-auth-field").forEach((f) => f.classList.toggle("hidden", !(t && f.dataset.kinds.split(" ").includes(t))));
        };
        cAuthBox.querySelector("#rq-col-auth-type").value = auth.type || "";
        cAuthBox.querySelectorAll("[data-auth]").forEach((el) => {
            el.value = auth[el.dataset.auth] == null ? (el.dataset.auth === "in" ? "header" : "") : auth[el.dataset.auth];
        });
        paintColAuth();
        cAuthBox.querySelector("#rq-col-auth-type").addEventListener("change", paintColAuth);

        const colVarsEditor = kvEditor(body.querySelector("#rq-col-vars"), { keyPh: "Variable name (e.g. baseUrl)", valPh: "Value", onChange: () => {} });
        colVarsEditor.set(clone(col.variables || []));
        const colHdrsEditor = kvEditor(body.querySelector("#rq-col-headers"), { keyPh: "Header", valPh: "Value", onChange: () => {} });
        colHdrsEditor.set(clone(col.headers || []));

        body.querySelector("#rq-col-to-flow").addEventListener("click", () => {
            dlg.done && dlg.done(null);
            convertToFlow(col);
        });

        const updated = await promise;
        if (!updated) return;
        try {
            const saved = await api("PATCH", `/api/collections/${col.id}`, updated);
            Object.assign(col, saved);
            if (!saved.auth) delete col.auth;
            sortCollections();
            renderAll();
            if (cur.colId === col.id) { changed(); paintAuth(); }
            toast("Collection settings saved");
        } catch (err) { toast(err.message, "error"); }
    }

    function sortCollections() { collections.sort((a, b) => a.name.toLowerCase().localeCompare(b.name.toLowerCase())); }
    function renderAll() {
        renderCollections();
        renderHistory();
        const n = collections.reduce((s, c) => s + c.requests.length, 0);
        els.summary.textContent = `${collections.length} collection${collections.length === 1 ? "" : "s"} · ${n} saved request${n === 1 ? "" : "s"}`;
        els.storeNote.textContent = storePath ? `Saved on this computer in ${storePath}` : "";
    }

    async function newCollection() {
        const name = await askText("New collection", "Collection name", "", "Create");
        if (!name) return null;
        try {
            const col = await api("POST", "/api/collections", { name });
            collections.push(col);
            sortCollections();
            collapsed.delete(col.id);
            renderAll();
            return col;
        } catch (err) { toast(err.message, "error"); return null; }
    }
    async function createInCollection(col, data) {
        try {
            const saved = await api("POST", `/api/collections/${col.id}/requests`, normalize(data));
            col.requests.push(saved);
            collapsed.delete(col.id);
            loadIntoEditor(saved, col.id, saved.id);
            renderAll();
            return saved;
        } catch (err) { toast(err.message, "error"); return null; }
    }

    // ── Save / duplicate / delete ─────────────────────────────────
    async function save() {
        const data = normalize(cur.data);
        if (cur.colId && cur.reqId) {
            const { col, req } = findSaved(cur.colId, cur.reqId);
            if (col && req) {
                try {
                    const saved = await api("PUT", `/api/collections/${col.id}/requests/${req.id}`, data);
                    col.requests[col.requests.indexOf(req)] = saved;
                    cur.data.name = saved.name;
                    els.name.value = saved.name;
                    cur.snapshot = snapshotOf(cur.data);
                    changed(); renderAll();
                    toast("Saved");
                } catch (err) { toast(err.message, "error"); }
                return;
            }
        }
        // Not saved yet: pick a collection (or make one) and a name.
        const options = collections.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("");
        const picked = await openDialog({
            title: "Save request", okLabel: "Save",
            html: `<label class="form-label">Request name</label>
                   <input type="text" class="form-input" id="rq-dlg-name" maxlength="120" value="${esc(data.name)}">
                   <label class="form-label" style="margin-top:0.75rem">Collection</label>
                   <select class="form-input" id="rq-dlg-col">${options}<option value="__new">+ New collection…</option></select>
                   <input type="text" class="form-input${collections.length ? " hidden" : ""}" id="rq-dlg-newcol" maxlength="120" placeholder="New collection name" style="margin-top:0.5rem">`,
            read: (body) => {
                const name = body.querySelector("#rq-dlg-name").value.trim();
                const colId = body.querySelector("#rq-dlg-col").value;
                const newName = body.querySelector("#rq-dlg-newcol").value.trim();
                if (!name) { body.querySelector("#rq-dlg-name").focus(); return undefined; }
                if (colId === "__new" && !newName) { body.querySelector("#rq-dlg-newcol").focus(); return undefined; }
                return { name, colId, newName };
            },
        });
        if (!picked) return;
        let col = collections.find((c) => c.id === picked.colId);
        if (picked.colId === "__new") {
            try { col = await api("POST", "/api/collections", { name: picked.newName }); collections.push(col); sortCollections(); }
            catch (err) { toast(err.message, "error"); return; }
        }
        if (!col) return;
        cur.data.name = picked.name;
        const saved = await createInCollection(col, cur.data);
        if (saved) toast(`Saved to ${col.name}`);
    }
    dlg.body.addEventListener("change", (e) => {
        if (e.target.id !== "rq-dlg-col") return;
        const extra = dlg.body.querySelector("#rq-dlg-newcol");
        extra.classList.toggle("hidden", e.target.value !== "__new");
        if (e.target.value === "__new") extra.focus();
    });
    els.save.addEventListener("click", save);

    els.duplicate.addEventListener("click", async () => {
        const { col } = findSaved(cur.colId, cur.reqId);
        if (!col || !(await confirmDiscard())) return;
        const { req } = findSaved(cur.colId, cur.reqId);
        const copy = await createInCollection(col, { ...req, name: `${req.name} copy`.slice(0, 120) });
        if (copy) toast("Duplicated");
    });
    els.del.addEventListener("click", async () => {
        const { col, req } = findSaved(cur.colId, cur.reqId);
        if (!col || !req) return;
        if (!(await askConfirm("Delete request?", `<b>${esc(req.name)}</b> will be removed from ${esc(col.name)}.`, "Delete request"))) return;
        try {
            await api("DELETE", `/api/collections/${col.id}/requests/${req.id}`);
            col.requests = col.requests.filter((r) => r.id !== req.id);
            loadIntoEditor(blank());
            renderAll();
            toast("Request deleted");
        } catch (err) { toast(err.message, "error"); }
    });
    $("rq-new-request").addEventListener("click", async () => { if (await confirmDiscard()) { loadIntoEditor(blank()); els.url.focus(); } });
    $("rq-new-collection").addEventListener("click", newCollection);
    $("rq-import").addEventListener("click", importRequests);
    // ── Import (Postman, OpenAPI, cURL) ───────────────────────────
    function askImport(text) {
        const promise = openDialog({
            title: "Import", okLabel: "Import", wide: true,
            html: `<label class="form-label" for="rq-dlg-import">Paste a Postman collection (v2.x), an OpenAPI / Swagger spec (JSON or YAML) or a cURL command</label>
                <textarea id="rq-dlg-import" class="form-input rq-import-text" rows="12" spellcheck="false" placeholder="curl https://api.example.com/items -H 'Accept: application/json'"></textarea>
                <label class="rq-import-file"><svg class="icon icon-sm"><use href="#i-file"/></svg> Choose a file
                    <input type="file" id="rq-dlg-import-file" accept=".json,.yaml,.yml,.txt,.sh" hidden></label>`,
            read: (body) => {
                const v = body.querySelector("#rq-dlg-import").value.trim();
                if (!v) { body.querySelector("#rq-dlg-import").focus(); return undefined; }
                return v;
            },
        });
        const box = dlg.body.querySelector("#rq-dlg-import");
        box.value = text || "";
        box.focus();
        dlg.body.querySelector("#rq-dlg-import-file").addEventListener("change", async (e) => {
            const file = e.target.files[0];
            if (file) box.value = await file.text();
        });
        return promise;
    }
    function showNotes(title, intro, items) {
        const list = items.length ? `<ul class="rq-notes">${items.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>` : "";
        return openDialog({ title, okLabel: "OK", html: `<p>${intro}</p>${list}` });
    }
    async function importRequests() {
        let text = "";
        for (;;) {
            text = await askImport(text);
            if (text === null) return;
            let out;
            try { out = await api("POST", "/api/requests/import", { text }); }
            catch (err) { toast(err.message, "error"); continue; } // keep what was pasted so it can be fixed
            const notes = [...out.warnings];
            if (out.variables.length) notes.push(`Set these in the Environment: ${out.variables.join(", ")}`);
            if (out.kind === "curl") {
                if (await confirmDiscard()) { loadIntoEditor({ ...blank(), ...out.request }); toast("Imported the cURL command"); }
            } else {
                collections.push(out.collection);
                sortCollections();
                collapsed.delete(out.collection.id);
                renderAll();
                const n = out.collection.requests.length;
                toast(`Imported “${out.collection.name}” (${n} request${n === 1 ? "" : "s"})`);
            }
            if (notes.length) await showNotes("Imported", out.kind === "curl" ? "The request is in the editor." : "Check these before you send:", notes);
            return;
        }
    }
    // ── Collection -> flow ────────────────────────────────────────
    async function flowFolders() {
        try {
            const flows = await (await fetch("/api/flows")).json();
            const set = new Set();
            flows.forEach((f) => { const parts = (f.folder || "").split("/").filter(Boolean); parts.forEach((_, i) => set.add(parts.slice(0, i + 1).join("/"))); });
            return [...set].sort();
        } catch (_) { return []; }
    }
    async function convertToFlow(col) {
        if (!col.requests.length) { toast("This collection has no requests yet", "error"); return; }
        const folders = await flowFolders();
        const picked = await openDialog({
            title: "Turn into a flow", okLabel: "Create flow",
            html: `<p>Each request in <b>${esc(col.name)}</b> becomes a step, in the order shown. The collection stays as it is.</p>
                <label class="form-label" for="rq-dlg-flow-name">Flow name</label>
                <input type="text" class="form-input" id="rq-dlg-flow-name" maxlength="80" value="${esc(col.name)}">
                <label class="form-label" for="rq-dlg-flow-folder" style="margin-top:0.7rem">Folder</label>
                <select class="form-input" id="rq-dlg-flow-folder"><option value="">Top level</option>${folders.map((f) => `<option value="${esc(f)}">${esc(f)}</option>`).join("")}</select>`,
            read: (body) => {
                const name = body.querySelector("#rq-dlg-flow-name").value.trim();
                if (!name) { body.querySelector("#rq-dlg-flow-name").focus(); return undefined; }
                return { name, folder: body.querySelector("#rq-dlg-flow-folder").value };
            },
        });
        if (!picked) return;
        try {
            const out = await api("POST", `/api/collections/${col.id}/flow`, picked);
            const go = await openDialog({
                title: "Flow created", okLabel: "Open flow",
                html: `<p><b>${esc(out.path)}</b> has ${out.steps} step${out.steps === 1 ? "" : "s"}.</p>` +
                    (out.warnings.length ? `<ul class="rq-notes">${out.warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>` : ""),
            });
            if (go) window.location.href = "/flow/" + out.path.split("/").map(encodeURIComponent).join("/");
        } catch (err) { toast(err.message, "error"); }
    }

    // ── cURL ──────────────────────────────────────────────────────
    const sq = (s) => `'${String(s).replace(/'/g, `'\\''`)}'`;
    function buildCurl() {
        const d = normalize(cur.data);
        const { col } = findSaved(cur.colId, cur.reqId);
        const parts = [`curl -X ${d.method} ${sq(d.url)}`];
        const isForm = d.body_mode === "form" || d.body_mode === "urlencoded";
        const mergedHeaders = [];
        const seenHdr = new Set();
        [...((col && col.headers) || []), ...d.headers].forEach((h) => {
            if (!h.enabled || !h.key.trim()) return;
            const low = h.key.trim().toLowerCase();
            if (isForm && low === "content-type") return;
            if (seenHdr.has(low)) {
                const idx = mergedHeaders.findIndex((x) => x.key.trim().toLowerCase() === low);
                if (idx >= 0) mergedHeaders[idx] = h;
            } else {
                seenHdr.add(low);
                mergedHeaders.push(h);
            }
        });
        mergedHeaders.forEach((h) => parts.push(`-H ${sq(`${h.key.trim()}: ${h.value}`)}`));
        let a = d.auth;
        if (a && a.type === "inherit") a = col ? col.auth : null;
        if (a && a.type === "bearer") parts.push(`-H ${sq(`Authorization: Bearer ${a.token}`)}`);
        if (a && (a.type === "basic" || a.type === "digest")) parts.push(`${a.type === "digest" ? "--digest " : ""}-u ${sq(`${a.username}:${a.password}`)}`);
        if (a && a.type === "apikey" && a.in === "header") parts.push(`-H ${sq(`${a.key}: ${a.value}`)}`);
        if (a && a.type === "apikey" && a.in === "cookie") parts.push(`-b ${sq(`${a.key}=${a.value}`)}`);
        if (a && a.type === "apikey" && a.in === "query") parts[0] = `curl -X ${d.method} ${sq(d.url + (d.url.includes("?") ? "&" : "?") + `${encodeURIComponent(a.key)}=${encodeURIComponent(a.value)}`)}`;
        if ((d.body_mode === "json" || d.body_mode === "raw") && d.body.trim()) parts.push(`--data-raw ${sq(d.body)}`);
        if (d.settings && d.settings.verify_ssl === false) parts.push("-k");
        if (d.settings && d.settings.follow_redirects === false) { /* curl does not follow redirects by default */ }
        else if (d.settings && d.settings.follow_redirects) parts.push("-L");
        d.fields.filter((f) => f.enabled && f.key.trim()).forEach((f) => {
            if (d.body_mode === "form") parts.push(`-F ${sq(`${f.key.trim()}=${f.type === "file" ? "@" + (f.value.trim() || f.file_name || "") : f.value}`)}`);
            if (d.body_mode === "urlencoded") parts.push(`--data-urlencode ${sq(`${f.key.trim()}=${f.value}`)}`);
        });
        return parts.join(" \\\n  ");
    }
    async function copyText(text, done) {
        try { await navigator.clipboard.writeText(text); }
        catch (_) {
            const ta = document.createElement("textarea");
            ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
            document.body.appendChild(ta); ta.select(); document.execCommand("copy"); ta.remove();
        }
        toast(done);
    }
    els.curl.addEventListener("click", () => copyText(buildCurl(), "cURL copied"));

    // ── Send and show the response ────────────────────────────────
    function sendOptions() {
        const spec = normalize(cur.data);
        if (cur.colId) spec.collection_id = cur.colId;
        const form = new FormData();
        let n = 0;
        if (spec.body_mode === "form") {
            const live = (cur.data.fields || []).filter((r) => r.key.trim() || r.value.trim() || r.file_name);
            live.forEach((row, i) => {
                const file = picked.get(row);
                if (row.type !== "file" || !file || !spec.fields[i]) return;
                const part = `file_${n++}`;
                spec.fields[i].upload = part;
                form.append(part, file, file.name);
            });
        }
        if (!n) return { method: "POST", headers: { "Content-Type": "application/json", "X-ACR-Request": "1" }, body: JSON.stringify(spec) };
        form.append("meta", JSON.stringify(spec));
        return { method: "POST", headers: { "X-ACR-Request": "1" }, body: form };
    }

    async function sendRequest() {
        if (sending) return;
        if (!cur.data.url.trim()) { toast("Enter a URL to send", "error"); els.url.focus(); return; }
        sending = true;
        if (!cur.colId) cur.snapshot = snapshotOf(cur.data); // a sent request is kept in history, so nothing is lost
        els.send.disabled = true;
        els.send.classList.add("is-busy");
        els.sendLabel.textContent = "Sending…";
        setLive("sending", `Sending ${cur.data.method}`);
        setScope("sending");
        try {
            const res = await fetch("/api/requests/send", sendOptions());
            const data = await res.json().catch(() => ({ error: `Send failed (${res.status})` }));
            if (!res.ok) showResult({ status_code: 0, error: data.error, response_body: "", response_headers: {}, size_bytes: 0, duration_ms: null });
            else showResult(data);
            await refreshHistory();
        } catch (err) {
            showResult({ status_code: 0, error: err.message, response_body: "", response_headers: {}, size_bytes: 0, duration_ms: null });
            await refreshHistory();
        } finally {
            sending = false;
            els.send.disabled = false;
            els.send.classList.remove("is-busy");
            els.sendLabel.textContent = "Send";
        }
    }
    els.send.addEventListener("click", sendRequest);
    els.url.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); sendRequest(); } });

    function highlightJson(text) {
        const safe = text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
        return safe.replace(/("(?:\\u[a-fA-F0-9]{4}|\\[^u]|[^\\"])*"(\s*:)?|\b(?:true|false)\b|\bnull\b|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/g, (m) => {
            let cls = "j-num";
            if (m[0] === '"') cls = /:$/.test(m) ? "j-key" : "j-str";
            else if (m === "true" || m === "false") cls = "j-bool";
            else if (m === "null") cls = "j-null";
            return `<span class="${cls}">${m}</span>`;
        });
    }
    function formatSize(bytes) {
        if (bytes < 1024) return [String(bytes), "B"];
        if (bytes < 1024 * 1024) return [(bytes / 1024).toFixed(bytes < 10240 ? 1 : 0), "KB"];
        return [(bytes / 1024 / 1024).toFixed(1), "MB"];
    }
    function renderResponseBody() {
        if (!lastResult) return;
        const r = lastResult;
        const code = r.status_code || 0;
        const q = (els.respSearch.value || "").trim();
        els.respSearchBar.classList.toggle("hidden", !code && !r.response_body);
        if (r.error && !code) {
            els.response.innerHTML = `<span class="rq-error">${esc(r.error)}</span>`;
            els.respMatches.textContent = "";
            return;
        }
        const text = r.response_body || "";
        let shown = text;
        if (!respRawMode) {
            try { if (/^\s*[[{]/.test(text)) shown = JSON.stringify(JSON.parse(text), null, 2); } catch (_) { /* not JSON */ }
        }
        if (!text) {
            els.response.innerHTML = `<span class="rq-empty">Empty response body</span>`;
            els.respMatches.textContent = "";
        } else if (q) {
            const re = new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "gi");
            let count = 0;
            els.response.innerHTML = esc(shown).replace(re, (m) => { count++; return `<mark class="rq-hl">${m}</mark>`; });
            els.respMatches.textContent = count ? `${count} match${count === 1 ? "" : "es"}` : "0 matches";
        } else {
            els.respMatches.textContent = "";
            els.response.innerHTML = !respRawMode && shown.length < 300000 && /^\s*[[{]/.test(shown)
                ? highlightJson(shown) : esc(shown);
        }
        if (r.error) els.response.insertAdjacentHTML("afterbegin", `<span class="rq-error">${esc(r.error)}</span>\n`);
    }
    function parseCookies(hdrs) {
        const out = [];
        hdrs.forEach(([k, v]) => {
            if (k.toLowerCase() !== "set-cookie") return;
            const parts = String(v).split(";").map((s) => s.trim()).filter(Boolean);
            if (!parts.length) return;
            const eq = parts[0].indexOf("=");
            const name = eq >= 0 ? parts[0].slice(0, eq) : parts[0];
            const value = eq >= 0 ? parts[0].slice(eq + 1) : "";
            out.push({ name, value, attrs: parts.slice(1).join("; ") });
        });
        return out;
    }
    function showResult(r, opts = {}) {
        lastResult = r;
        const code = r.status_code || 0;
        const okish = code > 0 && code < 400;
        const prefix = opts.fromHistory ? `From history${opts.at ? ` (${timeAgo(opts.at)})` : ""} · ` : "";
        setLive(okish ? "ok" : "bad", prefix + (code ? `${code} ${STATUS_TEXT[code] || ""}`.trim() + (r.duration_ms != null ? ` · ${Math.round(r.duration_ms)} ms` : "") : "No response"));
        setScope("done", code, r.duration_ms);
        els.status.textContent = code ? String(code) : "ERR";
        els.status.className = `rq-dots ${statusClass(code)}`;
        els.time.classList.toggle("is-empty", r.duration_ms == null);
        els.statusText.textContent = code ? (STATUS_TEXT[code] || (r.success ? "Success" : "")) : "No response";
        if (r.duration_ms == null) { els.time.textContent = "—"; els.timeUnit.textContent = "ms"; }
        else {
            const ms = Math.round(r.duration_ms);
            els.time.textContent = ms >= 10000 ? (ms / 1000).toFixed(1) : String(ms);
            els.timeUnit.textContent = ms >= 10000 ? "s" : "ms";
            els.time.classList.toggle("is-slow", ms > 1500);
        }
        const [size, unit] = formatSize(r.size_bytes || 0);
        els.size.textContent = code ? size : "—";
        els.size.classList.toggle("is-empty", !code);
        els.sizeUnit.textContent = code ? unit : "B";
        els.resolved.textContent = (r.resolved_url && r.resolved_url !== cur.data.url ? r.resolved_url : "")
            + (r.response_truncated ? (r.resolved_url ? " · " : "") + "Truncated to 64 KB in history" : "");
        els.resolved.title = els.resolved.textContent;
        renderResponseBody();
        const hdrs = Object.entries(r.response_headers || {});
        setCount("rq-count-resp-headers", hdrs.length);
        els.respHeaders.innerHTML = hdrs.length ? hdrs.map(([k, v]) => `<div class="rq-hdr"><span class="rq-hdr-key">${esc(k)}</span><span class="rq-hdr-val">${esc(v)}</span></div>`).join("")
            : `<p class="rq-empty">No headers</p>`;
        const cookies = parseCookies(hdrs);
        setCount("rq-count-resp-cookies", cookies.length);
        els.respCookies.innerHTML = cookies.length
            ? cookies.map((c) => `<div class="rq-hdr"><span class="rq-hdr-key">${esc(c.name)}</span><span class="rq-hdr-val">${esc(c.value)}${c.attrs ? ` <span class="rq-cookie-attrs">(${esc(c.attrs)})</span>` : ""}</span></div>`).join("")
            : `<p class="rq-empty">No cookies in response</p>`;
    }
    function setLive(state, text) {
        els.live.className = `rq-live is-${state}`;
        els.liveText.textContent = text;
    }

    // Signal trace: 72 dots. A heartbeat shape is placed along the trace by response time (0-2 s).
    const SCOPE_DOTS = 72;
    const BEAT = { "-3": 0.12, "-2": -0.18, "-1": 0.35, "0": 1, "1": -0.55, "2": 0.2, "5": 0.22, "6": 0.3, "7": 0.22 };
    (function buildScope() {
        const frag = document.createDocumentFragment();
        for (let i = 0; i < SCOPE_DOTS; i++) {
            const d = document.createElement("i");
            d.style.setProperty("--x", i);
            frag.appendChild(d);
        }
        els.scope.appendChild(frag);
    })();
    function setScope(state, code, ms) {
        const dots = els.scope.children;
        els.scope.className = `rq-scope${state === "idle" ? "" : " is-" + state}`;
        if (state === "done") els.scope.classList.add(statusClass(code));
        const peak = code && ms != null ? Math.round(6 + Math.min(ms / 2000, 1) * (SCOPE_DOTS - 16)) : -99;
        for (let i = 0; i < dots.length; i++) {
            const y = state === "done" && code ? (BEAT[String(i - peak)] || 0) : 0;
            dots[i].style.setProperty("--y", y);
            dots[i].classList.toggle("peak", y === 1);
        }
        els.scopeLabel.textContent = state === "sending" ? "Sending" : state === "done"
            ? (code ? (ms > 2000 ? "> 2 s" : `${Math.round(ms)} ms`) : "No signal") : "Idle";
    }

    els.respRaw.addEventListener("click", () => {
        respRawMode = !respRawMode;
        els.respRaw.classList.toggle("is-on", respRawMode);
        els.respRaw.querySelector("span").textContent = respRawMode ? "Pretty" : "Raw";
        renderResponseBody();
    });
    els.respSearch.addEventListener("input", renderResponseBody);
    els.respDownload.addEventListener("click", () => {
        if (!lastResult || !lastResult.response_body) return toast("Nothing to download yet", "error");
        const text = lastResult.response_body;
        const isJson = /^\s*[[{]/.test(text);
        const blob = new Blob([text], { type: isJson ? "application/json" : "text/plain" });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        const safe = (cur.data.name || "response").replace(/[^A-Za-z0-9_.-]+/g, "_");
        a.download = `${safe}.${isJson ? "json" : "txt"}`;
        a.click();
        URL.revokeObjectURL(a.href);
    });
    els.wrap.addEventListener("click", () => {
        const on = !els.response.classList.contains("is-wrapped");
        els.response.classList.toggle("is-wrapped", on);
        els.wrap.classList.toggle("is-on", on);
    });
    els.copy.addEventListener("click", () => {
        if (!lastResult) return toast("Nothing to copy yet", "error");
        copyText(lastResult.response_body || lastResult.error || "", "Response copied");
    });

    // ── Keyboard shortcuts ────────────────────────────────────────
    document.addEventListener("keydown", (e) => {
        if (!(e.ctrlKey || e.metaKey) || !dlg.el.classList.contains("hidden")) return;
        if (e.key === "Enter") { e.preventDefault(); sendRequest(); }
        else if (e.key.toLowerCase() === "s") { e.preventDefault(); save(); }
    });
    window.addEventListener("beforeunload", (e) => { if (isDirty() && cur.colId) { e.preventDefault(); e.returnValue = ""; } });

    // ── Start ─────────────────────────────────────────────────────
    async function init() {
        const last = readJSON(LAST_KEY, {}); // read before loadIntoEditor() overwrites it
        loadIntoEditor(blank());
        try {
            const [cols, hist] = await Promise.all([api("GET", "/api/collections"), api("GET", "/api/requests/history")]);
            collections = cols.collections || [];
            storePath = cols.store || "";
            history = hist.history || [];
        } catch (err) {
            toast(err.message, "error");
        }
        renderAll();
        const { col, req } = findSaved(last.colId, last.reqId);
        if (col && req) loadIntoEditor(req, col.id, req.id);
    }
    init();
})();
