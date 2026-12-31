/* flow-menu.js — the "…" menu of a flow: rename, duplicate, export and delete.
 *
 * Any element with data-flow-path (and data-flow-name) opens the menu when clicked: the flow cards on
 * the dashboard and the "…" button on the flow page. Writes go to /api/flow/<path>/... (flow_manage.py). */
(function () {
    const EXPORTS = [
        ["postman", "Postman collection", ".json"],
        ["openapi", "OpenAPI 3", ".json"],
        ["openapi-yaml", "OpenAPI 3", ".yaml"],
        ["curl", "cURL script", ".sh"],
        ["yaml", "Flow file", ".yaml"],
    ];
    let menu = null;
    let dialog = null;
    let toastEl = null;

    function esc(s) { return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;"); }
    function encodePath(p) { return p.split("/").map(encodeURIComponent).join("/"); }

    async function api(method, url, body) {
        const opts = { method, headers: { "X-ACR-Request": "1" } };
        if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
        const res = await fetch(url, opts);
        let data = {};
        try { data = await res.json(); } catch (_) { /* empty body */ }
        if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
        return data;
    }

    function toast(msg, kind) {
        if (!toastEl) {
            toastEl = document.createElement("div");
            toastEl.className = "flow-menu-toast hidden";
            toastEl.setAttribute("role", "status");
            document.body.appendChild(toastEl);
        }
        toastEl.textContent = msg;
        toastEl.className = `flow-menu-toast is-${kind || "ok"}`;
        clearTimeout(toast.timer);
        toast.timer = setTimeout(() => toastEl.classList.add("hidden"), kind === "error" ? 5000 : 2600);
    }

    // ── Small dialog (name prompt / confirmation / notes) ─────────────
    function openDialog({ title, html, okLabel, danger, read }) {
        closeDialog(null);
        const el = document.createElement("div");
        el.className = "modal-overlay";
        el.setAttribute("role", "dialog");
        el.setAttribute("aria-modal", "true");
        el.innerHTML = `<div class="modal-panel flow-menu-dialog">
            <div class="modal-header"><h3>${esc(title)}</h3><button type="button" class="btn-icon-only" data-dlg="cancel" aria-label="Close"><svg class="icon"><use href="#i-x"/></svg></button></div>
            <div class="modal-body">${html}</div>
            <div class="modal-footer"><button type="button" class="btn btn-ghost btn-sm" data-dlg="cancel">Cancel</button>
                <button type="button" class="btn btn-sm ${danger ? "delete-confirm-btn" : "btn-primary"}" data-dlg="ok">${esc(okLabel)}</button></div></div>`;
        document.body.appendChild(el);
        return new Promise((resolve) => {
            dialog = { el, resolve };
            const submit = () => {
                const value = read ? read(el) : true;
                if (value === undefined) return; // read() reported a problem
                closeDialog(value);
            };
            el.addEventListener("click", (e) => {
                if (e.target === el || e.target.closest('[data-dlg="cancel"]')) closeDialog(null);
                else if (e.target.closest('[data-dlg="ok"]')) submit();
            });
            el.addEventListener("keydown", (e) => {
                if (e.key === "Escape") { e.preventDefault(); closeDialog(null); }
                if (e.key === "Enter" && e.target.tagName === "INPUT") { e.preventDefault(); submit(); }
            });
            const first = el.querySelector("input");
            if (first) { first.focus(); first.select(); } else el.querySelector('[data-dlg="ok"]').focus();
        });
    }
    function closeDialog(value) {
        if (!dialog) return;
        const { el, resolve } = dialog;
        dialog = null;
        el.remove();
        resolve(value);
    }
    function askName(title, label, value, okLabel) {
        return openDialog({
            title, okLabel,
            html: `<label class="form-label" for="flow-menu-name">${esc(label)}</label><input type="text" id="flow-menu-name" class="form-input" maxlength="80" value="${esc(value)}" spellcheck="false" autocomplete="off">`,
            read: (el) => { const input = el.querySelector("#flow-menu-name"); const v = input.value.trim(); if (!v) { input.focus(); return undefined; } return v; },
        });
    }

    // ── Actions ───────────────────────────────────────────────────────
    const ctx = { path: "", name: "" };
    const API = () => `/api/flow/${encodePath(ctx.path)}`;
    const page = () => (location.pathname.startsWith("/flow/") ? "flow" : "dashboard");
    function goTo(path) { location.href = "/flow/" + encodePath(path); }
    function refresh() { location.reload(); }

    async function rename() {
        const name = await askName("Rename flow", "New name", ctx.name, "Rename");
        if (!name) return;
        try {
            const out = await api("POST", `${API()}/rename`, { name });
            if (page() === "flow") goTo(out.path); else refresh();
        } catch (err) { toast(err.message, "error"); }
    }
    async function duplicate() {
        try {
            const out = await api("POST", `${API()}/duplicate`, {});
            if (page() === "flow") goTo(out.path); else refresh();
        } catch (err) { toast(err.message, "error"); }
    }
    async function remove() {
        const ok = await openDialog({
            title: "Delete flow?", okLabel: "Delete flow", danger: true,
            html: `<p><b>${esc(ctx.name)}</b> will be deleted from disk, together with its documentation and test cases. This cannot be undone.</p>`,
        });
        if (!ok) return;
        try {
            await api("DELETE", API());
            if (page() === "flow") location.href = "/"; else refresh();
        } catch (err) { toast(err.message, "error"); }
    }
    function download(fmt) {
        const a = document.createElement("a");
        a.href = `${API()}/export/${fmt}`;
        a.download = "";
        document.body.appendChild(a);
        a.click();
        a.remove();
    }
    async function toCollection() {
        try {
            const out = await api("POST", `${API()}/to-collection`, {});
            const note = out.warnings.length ? ` (${out.warnings.length} note${out.warnings.length === 1 ? "" : "s"})` : "";
            toast(`Saved “${out.collection.name}” in Requests, ${out.collection.requests} request${out.collection.requests === 1 ? "" : "s"}${note}`);
        } catch (err) { toast(err.message, "error"); }
    }

    // ── Menu ──────────────────────────────────────────────────────────
    // Two dropdowns: the main menu, and Export, which opens beside it.
    const ICON = (id) => `<svg class="icon icon-sm"><use href="#${id}"/></svg>`;
    let sub = null;
    function makeMenu(extraClass, html) {
        const el = document.createElement("div");
        el.className = `flow-menu ${extraClass} hidden`;
        el.setAttribute("role", "menu");
        el.innerHTML = html;
        document.body.appendChild(el);
        return el;
    }
    function buildMenu() {
        const el = makeMenu("", `
            <button type="button" role="menuitem" data-act="rename">${ICON("i-edit")}<span>Rename</span></button>
            <button type="button" role="menuitem" data-act="duplicate">${ICON("i-copy")}<span>Duplicate</span></button>
            <button type="button" role="menuitem" data-act="export-menu" aria-haspopup="menu" aria-expanded="false">${ICON("i-download")}<span>Export</span><svg class="icon icon-sm flow-menu-caret"><use href="#i-chevron-down"/></svg></button>
            <div class="flow-menu-sep"></div>
            <button type="button" role="menuitem" class="is-danger" data-act="delete">${ICON("i-trash")}<span>Delete flow</span></button>`);
        sub = makeMenu("flow-submenu", `
            ${EXPORTS.map(([fmt, label, ext]) => `<button type="button" role="menuitem" data-act="export" data-fmt="${fmt}">${ICON("i-download")}<span>${label}</span><small>${ext}</small></button>`).join("")}
            <div class="flow-menu-sep"></div>
            <button type="button" role="menuitem" data-act="collection">${ICON("i-send")}<span>Save in Requests</span><small>collection</small></button>`);
        el.addEventListener("click", (e) => {
            const btn = e.target.closest("[data-act]");
            if (!btn) return;
            const act = btn.dataset.act;
            if (act === "export-menu") { subOpen() ? closeSub() : openSub(true); return; }
            closeMenu();
            if (act === "rename") rename();
            else if (act === "duplicate") duplicate();
            else if (act === "delete") remove();
        });
        el.addEventListener("mouseover", (e) => {
            const btn = e.target.closest("[data-act]");
            if (!btn) return;
            if (btn.dataset.act === "export-menu") openSub(false); else closeSub();
        });
        sub.addEventListener("click", (e) => {
            const btn = e.target.closest("[data-act]");
            if (!btn) return;
            closeMenu();
            if (btn.dataset.act === "export") download(btn.dataset.fmt);
            else if (btn.dataset.act === "collection") toCollection();
        });
        return el;
    }
    const subOpen = () => !!sub && !sub.classList.contains("hidden");
    const menuOpen = () => !!menu && !menu.classList.contains("hidden");
    function openSub(focusFirst) {
        const item = menu.querySelector('[data-act="export-menu"]');
        sub.classList.remove("hidden");
        const r = menu.getBoundingClientRect();
        const w = sub.offsetWidth, h = sub.offsetHeight;
        const itemTop = item.getBoundingClientRect().top;
        const left = r.right + w + 8 <= window.innerWidth ? r.right - 4 : Math.max(8, r.left - w + 4);
        sub.style.left = `${left}px`;
        sub.style.top = `${Math.max(8, Math.min(window.innerHeight - h - 8, itemTop - 5))}px`;
        item.setAttribute("aria-expanded", "true");
        if (focusFirst) sub.querySelector("button").focus();
    }
    function closeSub(refocus) {
        if (!subOpen()) return;
        sub.classList.add("hidden");
        const item = menu.querySelector('[data-act="export-menu"]');
        item.setAttribute("aria-expanded", "false");
        if (refocus) item.focus();
    }
    function openMenu(trigger) {
        ctx.path = trigger.dataset.flowPath;
        ctx.name = trigger.dataset.flowName || ctx.path;
        if (!menu) menu = buildMenu();
        closeSub();
        menu.classList.remove("hidden");
        const r = trigger.getBoundingClientRect();
        const w = menu.offsetWidth, h = menu.offsetHeight;
        const left = Math.max(8, Math.min(window.innerWidth - w - 8, r.right - w));
        const top = r.bottom + 6 + h > window.innerHeight ? Math.max(8, r.top - h - 6) : r.bottom + 6;
        menu.style.left = `${left}px`;
        menu.style.top = `${top}px`;
        trigger.setAttribute("aria-expanded", "true");
        menu._trigger = trigger;
        menu.querySelector("button").focus();
    }
    function closeMenu() {
        if (!menuOpen()) return;
        closeSub();
        menu.classList.add("hidden");
        if (menu._trigger) { menu._trigger.setAttribute("aria-expanded", "false"); menu._trigger.focus({ preventScroll: true }); }
    }

    document.addEventListener("click", (e) => {
        const trigger = e.target.closest("[data-flow-path]");
        if (trigger && trigger.matches(".flow-menu-btn")) {
            e.preventDefault();
            e.stopPropagation(); // a flow card opens the flow when clicked
            if (menuOpen() && menu._trigger === trigger) closeMenu(); else openMenu(trigger);
            return;
        }
        if (menuOpen() && !e.target.closest(".flow-menu")) closeMenu();
    }, true);
    document.addEventListener("keydown", (e) => {
        if (!menuOpen()) return;
        const active = subOpen() ? sub : menu;
        if (e.key === "Escape") { if (subOpen()) closeSub(true); else closeMenu(); return; }
        if (e.key === "ArrowDown" || e.key === "ArrowUp") {
            e.preventDefault();
            const items = [...active.querySelectorAll("button")];
            const at = items.indexOf(document.activeElement);
            items[(at + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length].focus();
        } else if (e.key === "ArrowRight" && document.activeElement && document.activeElement.dataset.act === "export-menu") {
            e.preventDefault();
            openSub(true);
        } else if (e.key === "ArrowLeft" && subOpen()) {
            e.preventDefault();
            closeSub(true);
        }
    });
    window.addEventListener("resize", () => closeMenu());
    window.addEventListener("scroll", () => closeMenu(), true);
})();
