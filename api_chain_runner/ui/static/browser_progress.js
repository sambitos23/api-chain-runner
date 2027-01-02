/* browser_progress.js — live checklist of a running browser step, showing where it broke. */
(function () {
    const ICONS = { done: "✓", failed: "✕", running: "●", pending: "○" };
    let panel = null;
    let closedKey = null;
    let signature = "";

    function list(items) {
        const ol = document.createElement("ol");
        ol.className = "bp-list";
        items.forEach((item) => {
            const li = document.createElement("li");
            li.className = `bp-item is-${item.status}`;
            const icon = document.createElement("span");
            icon.className = "bp-icon";
            icon.textContent = ICONS[item.status] || "○";
            const text = document.createElement("span");
            text.textContent = item.number ? `${item.number}. ${item.label}` : item.label;
            if (item.error) {
                const why = document.createElement("span");
                why.className = "bp-error";
                why.textContent = item.error;
                text.appendChild(why);
            }
            li.append(icon, text);
            ol.appendChild(li);
        });
        return ol;
    }

    function hide() {
        panel?.remove();
        panel = null;
        signature = "";
    }

    // Called on every poll. While a manual card is open it carries the list itself.
    function update(runId, data) {
        const progress = data.browser_progress;
        if (!progress || data.waiting_manual) return hide();
        const key = `${runId}:${progress.seq}`;
        const failed = progress.items.some((i) => i.status === "failed");
        const finished = progress.items.every((i) => i.status === "done");
        if (key === closedKey || finished || (!failed && data.status !== "running")) return hide();
        const next = key + JSON.stringify(progress.items);
        if (next === signature) return;
        hide();
        signature = next;
        panel = document.createElement("div");
        panel.className = "bp-panel";
        panel.setAttribute("role", "status");
        const head = document.createElement("div");
        head.className = "bp-head";
        const title = document.createElement("strong");
        title.textContent = `${failed ? "Browser step failed" : "Browser step running"} - ${progress.step_name}`;
        const close = document.createElement("button");
        close.type = "button";
        close.className = "btn-icon-only";
        close.setAttribute("aria-label", "Close");
        close.textContent = "×";
        close.addEventListener("click", () => { closedKey = key; hide(); });
        head.append(title, close);
        panel.append(head, list(progress.items));
        document.body.appendChild(panel);
        panel.querySelector(".is-failed, .is-running")?.scrollIntoView({ block: "nearest" });
    }

    window.ACRBrowserProgress = { update, list };
})();
