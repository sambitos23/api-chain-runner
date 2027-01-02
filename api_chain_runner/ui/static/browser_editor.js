/* browser_editor.js — the editable drawer for a browser step: settings plus one row per action. */
(function () {
    function esc(value) {
        return String(value).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
    }

    const TYPES = [
        ["click", "Click"], ["dblclick", "Double click"], ["fill", "Type text"], ["select", "Choose option"],
        ["press", "Press key"], ["ask", "Ask me for a value"], ["check", "Tick checkbox"], ["uncheck", "Untick checkbox"], ["goto", "Open URL"], ["upload", "Upload file"], ["download", "Download file"], ["open_tab", "Open new tab"], ["switch_tab", "Switch tab"], ["close_tab", "Close tab"],
        ["wait_for", "Wait for"], ["screenshot", "Screenshot"], ["expect_visible", "Assert visible"],
        ["expect_text", "Assert text"], ["expect_value", "Assert field value"], ["expect_checked", "Assert ticked"],
    ];
    const NEEDS_VALUE = { fill: "Text to type", select: "Option value", expect_value: "Expected value" };

    const CLICKS = { click: true, dblclick: true };

    // ── reading an action into the row's fields ──────────────
    function fieldsOf(type, raw) {
        const obj = raw && typeof raw === "object" ? raw : {};
        const text = typeof raw === "string" ? raw : "";
        if (type === "goto") return { target: text || obj.url || "" };
        if (type === "screenshot") return { target: text || obj.path || "" };
        if (type === "open_tab") return { target: text };
        if (type === "switch_tab" || type === "close_tab") return { target: String(raw || "") };
        if (type === "wait_for") {
            const mode = obj.selector !== undefined ? "selector" : obj.url_contains !== undefined ? "url_contains" : "ms";
            const ms = typeof raw === "number" ? raw : obj.ms;
            return { mode, target: String((mode === "ms" ? ms : obj[mode]) ?? "") };
        }
        const out = { target: text || obj.selector || "" };
        if (CLICKS[type] && obj.position) out.position = `${obj.position.x}, ${obj.position.y}`;
        if (NEEDS_VALUE[type]) out.value = String(obj.value ?? "");
        if (type === "upload") out.value = [].concat(obj.file || []).join(" | ");
        if (type === "download") out.value = String(obj.path ?? "");
        if (type === "ask") {
            out.value = String(obj.label ?? "");
            out.mode = obj.secret ? "hidden" : "shown";
        }
        if (type === "press") out.value = String(obj.key ?? "Enter");
        if (type === "expect_text") {
            out.mode = obj.equals !== undefined ? "equals" : "contains";
            out.value = String(obj[out.mode] ?? "");
        }
        return out;
    }

    // ── and back again, keeping keys the row doesn't show (timeout, state, …) ──
    function actionOf(type, fields, original) {
        const keep = original && original.type === type && original.raw && typeof original.raw === "object" ? { ...original.raw } : {};
        const { target, value, mode, position } = fields;
        if (type === "open_tab") return target;
        if (type === "switch_tab" || type === "close_tab") return Number(target);
        if (CLICKS[type]) {
            delete keep.position;
            if (position) return { ...keep, selector: target, position };
        }
        if (type === "goto") return Object.keys(keep).length ? { ...keep, url: target } : target;
        if (type === "screenshot") return Object.keys(keep).length ? { ...keep, path: target } : target;
        if (type === "wait_for") {
            delete keep.selector; delete keep.url_contains; delete keep.ms;
            return { ...keep, [mode]: mode === "ms" ? Number(target) : target };
        }
        if (NEEDS_VALUE[type]) return { ...keep, selector: target, value };
        if (type === "upload") {
            const files = value.split("|").map((f) => f.trim()).filter(Boolean);
            return { ...keep, selector: target, file: files.length > 1 ? files : files[0] || "" };
        }
        if (type === "download") {
            delete keep.path;
            return value.trim() || Object.keys(keep).length ? { ...keep, selector: target, ...(value.trim() ? { path: value.trim() } : {}) } : target;
        }
        if (type === "ask") {
            delete keep.label; delete keep.secret;
            return { ...keep, selector: target, ...(value ? { label: value } : {}), ...(mode === "hidden" ? { secret: true } : {}) };
        }
        if (type === "press") return { ...keep, selector: target, key: value };
        if (type === "expect_text") {
            delete keep.contains; delete keep.equals;
            return { ...keep, selector: target, [mode]: value };
        }
        return Object.keys(keep).length ? { ...keep, selector: target } : target;
    }

    function input(cls, value, placeholder, label) {
        return `<input class="detail-editable-input ${cls}" value="${esc(value)}" placeholder="${esc(placeholder)}" aria-label="${esc(label)}" spellcheck="false" autocomplete="off">`;
    }

    function select(cls, options, current, label) {
        return `<select class="detail-select ${cls}" aria-label="${esc(label)}">${options.map(([v, text]) =>
            `<option value="${esc(v)}"${String(v) === String(current) ? " selected" : ""}>${esc(text)}</option>`).join("")}</select>`;
    }

    function rowBody(type, f) {
        if (type === "goto") return input("ba-target", f.target, "https://…", "URL");
        if (type === "open_tab") return input("ba-target", f.target || "", "https://…", "URL");
        if (type === "switch_tab" || type === "close_tab") return input("ba-target", f.target || "", "Tab number (1 is the first)", "Tab number");
        if (type === "screenshot") return input("ba-target", f.target, "shots/page.png", "File path");
        if (type === "wait_for") {
            return select("ba-mode", [["selector", "element"], ["url_contains", "URL contains"], ["ms", "milliseconds"]], f.mode || "selector", "Wait for what")
                + input("ba-target", f.target || "", "selector, part of the URL, or ms", "Wait for");
        }
        let html = input("ba-target", f.target || "", "Selector", "Selector");
        if (type === "expect_text") html += select("ba-mode", [["contains", "contains"], ["equals", "is exactly"]], f.mode || "contains", "Match") + input("ba-value", f.value || "", "Expected text", "Expected text");
        else if (type === "upload") html += input("ba-value", f.value || "", "Full path of the file (several: a | b)", "File path");
        else if (type === "download") html += input("ba-value", f.value || "", "Save to (optional, default downloads/)", "Save to");
        else if (type === "ask") html += input("ba-value", f.value || "", "What to ask, e.g. OTP", "Question") + select("ba-mode", [["shown", "show what I type"], ["hidden", "hide what I type"]], f.mode || "shown", "Visibility");
        else if (NEEDS_VALUE[type]) html += input("ba-value", f.value || "", NEEDS_VALUE[type], NEEDS_VALUE[type]);
        else if (CLICKS[type]) html += input("ba-position", f.position || "", "Click at x, y (optional, default: centre)", "Click position");
        else if (type === "press") html += input("ba-value", f.value || "Enter", "Key, e.g. Enter", "Key");
        return html;
    }

    function makeRow(type, raw) {
        const row = document.createElement("div");
        row.className = "ba-row";
        row.original = { type, raw };
        row.innerHTML = `<div class="ba-head"><span class="ba-num"></span>${select("ba-type", TYPES, type, "Action")}
            <button type="button" class="btn-icon-only ba-up" title="Move up" aria-label="Move up">↑</button>
            <button type="button" class="btn-icon-only ba-down" title="Move down" aria-label="Move down">↓</button>
            <button type="button" class="btn-icon-only ba-del" title="Remove action" aria-label="Remove action">×</button></div>
            <div class="ba-fields">${rowBody(type, fieldsOf(type, raw))}</div>`;
        return row;
    }

    function html(step) {
        const yesNo = (cls, value, yes, no) => select(cls, [["true", yes], ["false", no]], value, cls);
        const row = (label, control) => `<div class="detail-row"><div class="detail-label">${esc(label)}</div>${control}</div>`;
        return `<div id="browser-editor">`
            + row("Type", `<div class="detail-value">Browser Step (Playwright)</div>`)
            + row("Step Name", input("be-name", step.name || "", "Step name", "Step Name"))
            + row("URL", input("be-url", step.url || "", "https://…", "URL"))
            + row("Browser window", yesNo("be-headless", step.headless !== false, "Hidden (headless)", "Visible"))
            + row("If it fails", yesNo("be-fallback", !!step.fallback_to_manual, "Finish it as a manual step", "Mark the step failed"))
            + row("Instruction for the manual step", `<textarea class="detail-editable be-instruction" spellcheck="false">${esc(step.instruction || "")}</textarea>`)
            + row("Timeout per action (seconds)", `<input type="number" min="1" class="detail-editable-input be-timeout" value="${esc(step.timeout || 30)}">`)
            + row("Delay (seconds)", `<input type="number" min="0" class="detail-editable-input be-delay" value="${esc(step.delay || 0)}">`)
            + row("Continue on Error", yesNo("be-continue", step.continue_on_error !== false, "true", "false"))
            + row("Session state file", input("be-state", step.storage_state || "", ".auth/site.json (optional)", "Session state file"))
            + row("Actions", `<div class="ba-list"></div><button type="button" class="btn btn-ghost btn-sm ba-add">+ Add action</button>`)
            + row("Extract values (JSON)", `<textarea class="detail-editable be-extract" spellcheck="false" placeholder='{"ref_id": {"from": "text", "selector": ".ref-id"}}'>${esc(step.extract ? JSON.stringify(step.extract, null, 2) : "")}</textarea>`)
            + `</div>`;
    }

    function wire(container, step) {
        const root = container.querySelector("#browser-editor");
        if (!root) return;
        const list = root.querySelector(".ba-list");
        const renumber = () => list.querySelectorAll(".ba-num").forEach((el, i) => { el.textContent = `${i + 1}.`; });
        (step.actions || []).forEach((action) => {
            const [type, raw] = Object.entries(action)[0];
            list.appendChild(makeRow(type, raw));
        });
        renumber();
        root.querySelector(".ba-add").addEventListener("click", () => {
            const row = makeRow("click", "");
            list.appendChild(row);
            renumber();
            row.querySelector(".ba-target").focus();
        });
        list.addEventListener("click", (e) => {
            const row = e.target.closest(".ba-row");
            if (!row) return;
            if (e.target.closest(".ba-del")) row.remove();
            else if (e.target.closest(".ba-up") && row.previousElementSibling) list.insertBefore(row, row.previousElementSibling);
            else if (e.target.closest(".ba-down") && row.nextElementSibling) list.insertBefore(row.nextElementSibling, row);
            renumber();
        });
        list.addEventListener("change", (e) => {
            if (!e.target.classList.contains("ba-type")) return;
            const row = e.target.closest(".ba-row");
            const target = row.querySelector(".ba-target")?.value || "";
            row.querySelector(".ba-fields").innerHTML = rowBody(e.target.value, { target });
        });
    }

    // Returns the updates to save; throws an Error (with .focus) on the first thing that's missing.
    function collect(container) {
        const root = container.querySelector("#browser-editor");
        const q = (cls) => root.querySelector(cls);
        const fail = (message, el) => { const err = new Error(message); err.focus = el; throw err; };
        const name = q(".be-name").value.trim();
        if (!name) fail("Step name is required", q(".be-name"));
        const actions = [...root.querySelectorAll(".ba-row")].map((row, i) => {
            const type = row.querySelector(".ba-type").value;
            const targetEl = row.querySelector(".ba-target");
            const fields = {
                target: targetEl.value.trim(),
                value: row.querySelector(".ba-value")?.value ?? "",
                mode: row.querySelector(".ba-mode")?.value,
            };
            const spotEl = row.querySelector(".ba-position");
            if (spotEl && spotEl.value.trim()) {
                const spot = /^\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*$/.exec(spotEl.value);
                if (!spot) fail(`Action ${i + 1}: write the click position as x, y`, spotEl);
                fields.position = { x: Number(spot[1]), y: Number(spot[2]) };
            }
            if (type === "upload" && !fields.value.trim()) fail(`Action ${i + 1}: fill in File path`, row.querySelector(".ba-value"));
            if (!fields.target) fail(`Action ${i + 1}: fill in ${targetEl.getAttribute("aria-label")}`, targetEl);
            if ((type === "switch_tab" || type === "close_tab") && !/^[1-9]\d*$/.test(fields.target)) fail(`Action ${i + 1}: the tab number is 1, 2, 3…`, targetEl);
            if (fields.mode === "ms" && !(Number(fields.target) >= 0)) fail(`Action ${i + 1}: milliseconds must be a number`, targetEl);
            return { [type]: actionOf(type, fields, row.original) };
        });
        let extract = null;
        const extractText = q(".be-extract").value.trim();
        if (extractText) {
            try { extract = JSON.parse(extractText); } catch (e) { fail("Invalid JSON in Extract values", q(".be-extract")); }
        }
        return {
            name,
            url: q(".be-url").value.trim(),
            headless: q(".be-headless").value === "true",
            fallback_to_manual: q(".be-fallback").value === "true",
            instruction: q(".be-instruction").value.trim(),
            timeout: Number(q(".be-timeout").value) || 30,
            delay: parseInt(q(".be-delay").value, 10) || 0,
            continue_on_error: q(".be-continue").value === "true",
            storage_state: q(".be-state").value.trim(),
            actions,
            extract,
        };
    }

    window.ACRBrowserEditor = { html, wire, collect };
})();
