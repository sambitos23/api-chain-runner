/* manual_overlay.js — the manual-step card and the value viewer inside it.
 *
 * One implementation for the flow page and the Test cases page, so a manual step looks and works the same
 * on both: instruction with links, referenced values (copy / expand), input fields, "Mark as Done & Continue"
 * and Stop run. The page passes what it needs: { onStop } always, { onLater } where several runs can wait.
 */
(function () {
    function esc(str) { const d = document.createElement("div"); d.textContent = str; return d.innerHTML; }
    // Only one floating tooltip exists at a time. It closes on scroll, resize, a click elsewhere,
    // or when its control loses hover/focus or is removed from the page (side panels are rebuilt while a run polls).
    let activeTooltip = null;
    function closeActiveTooltip() {
        if (activeTooltip) activeTooltip.hide();
    }
    window.addEventListener("scroll", closeActiveTooltip, true);
    window.addEventListener("resize", closeActiveTooltip);
    window.addEventListener("blur", closeActiveTooltip);
    document.addEventListener("pointerdown", (e) => {
        if (activeTooltip && !activeTooltip.control.contains(e.target)) closeActiveTooltip();
    }, true);

    function attachFloatingTooltip(control) {
        let tooltip = null;
        let watch = null;
        let engaged = false; // pointer over the control, or keyboard focus on it

        const hide = () => {
            clearInterval(watch);
            watch = null;
            if (tooltip) {
                tooltip.remove();
                tooltip = null;
            }
            if (activeTooltip && activeTooltip.control === control) activeTooltip = null;
        };

        const show = () => {
            hide();
            if (!control.isConnected) return;
            closeActiveTooltip();
            activeTooltip = { control, hide };
            // mouseleave never fires for an element that was removed or covered, so check now and then.
            watch = setInterval(() => {
                if (!control.isConnected || !(control.matches(":hover") || control === document.activeElement)) {
                    engaged = false;
                    hide();
                }
            }, 250);
            tooltip = document.createElement("div");
            tooltip.className = "response-floating-tooltip";
            tooltip.textContent = control.dataset.tooltip || control.title || "";
            document.body.appendChild(tooltip);

            const rect = control.getBoundingClientRect();
            const gap = 8;
            const tooltipRect = tooltip.getBoundingClientRect();
            const left = Math.min(
                Math.max(gap, rect.left + (rect.width - tooltipRect.width) / 2),
                window.innerWidth - tooltipRect.width - gap
            );
            const below = rect.bottom + gap;
            const top = below + tooltipRect.height <= window.innerHeight
                ? below
                : rect.top - tooltipRect.height - gap;
            tooltip.style.left = `${left}px`;
            tooltip.style.top = `${Math.max(gap, top)}px`;
            requestAnimationFrame(() => tooltip && tooltip.classList.add("visible"));
        };

        // Callers refresh the text (e.g. "Copied", then back to the value after a delay). Only redraw
        // while the user is still on the control; a late refresh must never bring the tooltip back.
        control._refreshTooltip = () => { if (engaged || tooltip) show(); };
        control.addEventListener("mouseenter", () => { engaged = true; show(); });
        control.addEventListener("mouseleave", () => { engaged = false; hide(); });
        control.addEventListener("focus", () => { engaged = true; show(); });
        control.addEventListener("blur", () => { engaged = false; hide(); });
    }

    // Shared bounded value renderer. The raw value is retained on the wrapper;
    // the preview is presentation-only and is never used for copy or expansion.
    function renderBoundedValue(value, options = {}) {
        const rawValue = value === undefined || value === null ? "" : String(value);
        const label = options.label || "value";
        const className = options.className || "bounded-value";
        const expandable = !options.truncate && (rawValue.length > 240 || rawValue.split("\\n").length > 8);
        const wrapper = document.createElement("div");
        wrapper.className = `${className} bounded-value-wrapper${expandable ? " is-expandable" : ""}`;
        wrapper.dataset.rawValue = rawValue;

        const region = document.createElement("div");
        region.className = "bounded-value-region";
        region.textContent = rawValue;
        region.setAttribute("aria-label", `${label} content`);
        wrapper.appendChild(region);

        const actions = document.createElement("div");
        actions.className = "bounded-value-actions";
        const isResponseControl = className.includes("response-value");
        const copyButton = document.createElement("button");
        copyButton.type = "button";
        copyButton.className = "value-copy btn btn-ghost btn-sm";
        copyButton.setAttribute("aria-label", `Copy ${label}`);
        copyButton.setAttribute("data-tooltip", "Copy");
        if (!isResponseControl) copyButton.title = "Copy";
        copyButton.innerHTML = '<span class="copy-icon" aria-hidden="true"></span>';
        if (isResponseControl) attachFloatingTooltip(copyButton);
        const feedback = document.createElement("span");
        feedback.className = "value-copy-feedback";
        feedback.setAttribute("role", "status");
        feedback.setAttribute("aria-live", "polite");

        let tooltipTimer;
        const showCopyTooltip = (text) => {
            copyButton.dataset.tooltip = text;
            if (!isResponseControl) copyButton.title = text;
            copyButton.dataset.tooltipVisible = "true";
            if (copyButton._refreshTooltip) copyButton._refreshTooltip();
            clearTimeout(tooltipTimer);
            tooltipTimer = setTimeout(() => {
                copyButton.dataset.tooltip = "Copy";
                if (!isResponseControl) copyButton.title = "Copy";
                delete copyButton.dataset.tooltipVisible;
            }, 1400);
        };

        copyButton.addEventListener("click", () => {
            const clipboard = navigator.clipboard;
            if (!clipboard || typeof clipboard.writeText !== "function") {
                feedback.textContent = "Clipboard unavailable";
                feedback.className = "value-copy-feedback error";
                showCopyTooltip("Copy failed");
                return;
            }
            Promise.resolve().then(() => clipboard.writeText(rawValue)).then(() => {
                feedback.textContent = "Copied";
                feedback.className = "value-copy-feedback success";
                showCopyTooltip("Copied");
            }).catch(() => {
                feedback.textContent = "Copy failed";
                feedback.className = "value-copy-feedback error";
                showCopyTooltip("Copy failed");
            });
        });
        actions.appendChild(copyButton);

        if (expandable) {
            const expandButton = document.createElement("button");
            expandButton.type = "button";
            expandButton.className = "value-expand btn btn-ghost btn-sm";
            expandButton.setAttribute("aria-label", `Expand ${label}`);
            expandButton.setAttribute("aria-expanded", "false");
            expandButton.setAttribute("data-tooltip", "Expand");
            if (!isResponseControl) expandButton.title = "Expand";
            expandButton.innerHTML = '<span class="expand-icon" aria-hidden="true"></span>';
            if (isResponseControl) attachFloatingTooltip(expandButton);
            expandButton.addEventListener("click", () => {
                const expanded = wrapper.classList.toggle("is-expanded");
                const action = expanded ? "Collapse" : "Expand";
                expandButton.setAttribute("aria-expanded", String(expanded));
                expandButton.setAttribute("aria-label", `${action} ${label}`);
                expandButton.setAttribute("data-tooltip", action);
                if (!isResponseControl) expandButton.title = action;
                if (expandButton._refreshTooltip) expandButton._refreshTooltip();
            });
            actions.appendChild(expandButton);
        }
        actions.appendChild(feedback);
        wrapper.appendChild(actions);
        return wrapper;
    }

    // ── Manual step overlay ──────────────────────────────────
    let manualOverlayEl = null;
    let manualOverlayKey = null;

    // Split text into plain pieces and http(s) links. Punctuation that ends a sentence stays outside the link.
    function splitLinks(text) {
        const parts = [];
        const re = /https?:\/\/[^\s<>"]+/g;
        let last = 0, m;
        while ((m = re.exec(text)) !== null) {
            let url = m[0];
            for (;;) {
                const c = url[url.length - 1];
                if (".,;:!?'\"]}".includes(c)) url = url.slice(0, -1);
                else if (c === ")" && (url.match(/\)/g) || []).length > (url.match(/\(/g) || []).length) url = url.slice(0, -1);
                else break;
            }
            if (/^https?:\/\/$/.test(url)) continue; // a bare scheme is not a link
            if (m.index > last) parts.push({ text: text.slice(last, m.index) });
            parts.push({ text: url, href: url });
            last = m.index + url.length;
            re.lastIndex = last;
        }
        if (last < text.length) parts.push({ text: text.slice(last) });
        return parts.length ? parts : [{ text }];
    }

    function showManualOverlay(runId, data, options = {}) {
        // Back-to-back manual steps (and parallel cases) can change between two polls, so compare the run and step number.
        const overlayKey = `${runId}:${data.manual_seq}`;
        if (manualOverlayEl) {
            if (manualOverlayKey === overlayKey) return; // same step, already showing
            hideManualOverlay();
        }
        manualOverlayKey = overlayKey;

        manualOverlayEl = document.createElement("div");
        manualOverlayEl.className = "manual-overlay";

        const card = document.createElement("div");
        card.className = "manual-card";

        const header = document.createElement("div");
        header.className = "manual-header";
        header.innerHTML = `<span class="manual-status-icon" aria-hidden="true"><span></span><span></span><span></span></span><span class="manual-title">${data.case_label ? `<span class="manual-case">${esc(data.case_label)}</span>` : ""}${data.manual_ask ? `Input needed - ${esc(data.manual_step_name)}` : `Manual Step - ${esc(data.manual_step_name)}`}</span>`;
        card.appendChild(header);
        if (data.more_waiting) {
            const queue = document.createElement("div");
            queue.className = "manual-queue";
            queue.textContent = `${data.more_waiting} more case${data.more_waiting === 1 ? " is" : "s are"} waiting for you after this one.`;
            card.appendChild(queue);
        }

        if (data.manual_instruction) {
            const instrBlock = document.createElement("div");
            instrBlock.className = "manual-instruction";
            const lines = data.manual_instruction.split("\n").filter(l => l.trim());
            lines.forEach(line => {
                const p = document.createElement("p");
                splitLinks(line).forEach(part => {
                    if (!part.href) { p.appendChild(document.createTextNode(part.text)); return; }
                    const a = document.createElement("a");
                    a.className = "manual-link";
                    a.href = part.href;
                    a.textContent = part.text;
                    a.target = "_blank";
                    a.rel = "noopener noreferrer";
                    a.title = "Opens in a new tab";
                    p.appendChild(a);
                });
                instrBlock.appendChild(p);
            });
            if (data.manual_unresolved && data.manual_unresolved.length) {
                const note = document.createElement("p");
                note.className = "manual-unresolved";
                note.textContent = `Not filled in yet: ${data.manual_unresolved.map(r => "${" + r + "}").join(", ")} (that step has not run or has no such key)`;
                instrBlock.appendChild(note);
            }
            card.appendChild(instrBlock);
        }

        // A browser step that fell back to manual: show how far the automation got.
        if (data.browser_progress && data.browser_progress.step_name === data.manual_step_name && window.ACRBrowserProgress) {
            card.appendChild(window.ACRBrowserProgress.list(data.browser_progress.items));
        }
        if (data.manual_print_ref && Object.keys(data.manual_print_ref).length) {
            const refBlock = document.createElement("div");
            refBlock.className = "manual-refs";
            for (const [k, v] of Object.entries(data.manual_print_ref)) {
                const row = document.createElement("div");
                row.className = "manual-ref-row";
                const key = document.createElement("div");
                key.className = "manual-ref-key";
                key.textContent = k;
                row.appendChild(key);
                row.appendChild(renderBoundedValue(v, { className: "manual-ref-val manual-ref-value", label: `reference ${k}`, truncate: true }));
                refBlock.appendChild(row);
            }
            card.appendChild(refBlock);
        }

        // Values the step asks for (e.g. an OTP). They are saved under this step's name,
        // so later steps can use them as ${step-name.key}.
        const inputSpecs = data.manual_inputs || [];
        const inputEls = [];
        let inputError = null;
        if (inputSpecs.length) {
            const form = document.createElement("div");
            form.className = "manual-inputs";
            inputSpecs.forEach((spec, n) => {
                const row = document.createElement("label");
                row.className = "manual-input-row";
                const label = document.createElement("span");
                label.className = "manual-input-label";
                label.textContent = spec.label || spec.key;
                if (spec.required !== false) {
                    const star = document.createElement("span");
                    star.className = "manual-input-req";
                    star.textContent = " *";
                    label.appendChild(star);
                }
                const input = document.createElement("input");
                input.type = spec.secret ? "password" : "text";
                input.className = "manual-input";
                input.value = spec.default || "";
                input.autocomplete = spec.secret ? "new-password" : "off";
                input.spellcheck = false;
                input.setAttribute("data-lpignore", "true");
                input.placeholder = spec.secret ? "Hidden as you type" : `Enter ${spec.label || spec.key}`;
                input.dataset.key = spec.key;
                const ref = document.createElement("span");
                ref.className = "manual-input-ref";
                ref.textContent = "${" + data.manual_step_name + "." + spec.key + "}";
                row.append(label, input);
                if (!data.manual_ask) row.append(ref); // an asked value is typed into the page, not stored
                form.appendChild(row);
                inputEls.push({ spec, input });
                if (n === 0) setTimeout(() => input.focus(), 50);
            });
            inputError = document.createElement("div");
            inputError.className = "manual-input-error hidden";
            form.appendChild(inputError);
            card.appendChild(form);
        }

        const btn = document.createElement("button");
        btn.className = "btn btn-primary manual-done-btn";
        const idleLabel = inputSpecs.length ? "Submit & Continue" : "Mark as Done & Continue";
        btn.innerHTML = `<svg class="icon icon-sm" style="margin-right:0.4rem"><use href="#i-play"/></svg> ${idleLabel}`;
        const missingRequired = () => inputEls.some(({ spec, input }) => spec.required !== false && !input.value.trim() && !(spec.default));
        const refreshBtn = () => { btn.disabled = missingRequired(); };
        inputEls.forEach(({ input }) => {
            input.addEventListener("input", () => { refreshBtn(); inputError.classList.add("hidden"); });
            input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !btn.disabled) { e.preventDefault(); btn.click(); } });
        });
        refreshBtn();
        btn.addEventListener("click", async () => {
            btn.disabled = true;
            btn.textContent = "Continuing...";
            const values = {};
            inputEls.forEach(({ spec, input }) => { values[spec.key] = input.value; });
            try {
                const res = await fetch(`/api/run/${runId}/manual-done`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ seq: data.manual_seq, values }),
                });
                if (res.status === 400 && inputError) {
                    const err = await res.json();
                    inputError.textContent = err.error || "Check the values and try again";
                    inputError.classList.remove("hidden");
                    btn.innerHTML = `<svg class="icon icon-sm" style="margin-right:0.4rem"><use href="#i-play"/></svg> ${idleLabel}`;
                    refreshBtn();
                }
            } catch (e) { /* poll will pick up the state change */ }
        });
        card.appendChild(btn);
        if (options.onLater) {
            // Test cases: several cases can wait at once, so a card can be put off and reopened from the page's banner.
            const laterButton = document.createElement("button");
            laterButton.type = "button";
            laterButton.className = "btn btn-ghost manual-stop-btn";
            laterButton.textContent = "Later";
            laterButton.title = "Close this and keep the case waiting";
            laterButton.addEventListener("click", () => options.onLater(runId, data));
            card.appendChild(laterButton);
        }
        if (options.onStop) {
            const stopLink = document.createElement("button");
            stopLink.type = "button";
            stopLink.className = "btn btn-ghost manual-stop-btn";
            stopLink.textContent = options.stopLabel || "Stop run";
            stopLink.addEventListener("click", options.onStop);
            card.appendChild(stopLink);
        }
        manualOverlayEl.appendChild(card);
        document.querySelector(".main-content").appendChild(manualOverlayEl);
    }

    function hideManualOverlay() {
        if (manualOverlayEl) {
            manualOverlayEl.remove();
            manualOverlayEl = null;
        }
        manualOverlayKey = null;
    }

    window.ACRManual = {
        attachFloatingTooltip, renderBoundedValue, splitLinks, showManualOverlay, hideManualOverlay,
        isOpen: () => !!manualOverlayEl,
        currentKey: () => manualOverlayKey,
    };
})();
