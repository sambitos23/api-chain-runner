/* batch.js — the Batch page: tick flows, run them together and watch each one pass or fail.
 *
 * Flows come from /api/flows. Each ticked flow is started with POST /api/run (the same call the flow page
 * makes) and followed through GET /api/run/<id>. "Parallel" limits how many flows run at once (All by default);
 * the rest wait in a queue. Manual steps open the same card as the flow page (manual_overlay.js).
 *
 * The runs live on the server, so leaving this page does not stop them. The batch (flows, run ids, queue) is kept
 * in localStorage and picked up again when the page opens, so coming back from a flow shows the run where it is. */
(function () {
    const $ = (id) => document.getElementById(id);
    const els = {
        list: $("bt-list"), all: $("bt-all"), search: $("bt-search"), run: $("bt-run"), runLabel: $("bt-run-label"),
        stop: $("bt-stop"), pickFailed: $("bt-pick-failed"), parallel: $("bt-parallel"), summary: $("bt-summary"),
        live: $("bt-live"), liveText: $("bt-live-text"), overall: $("bt-overall"), overallBar: $("bt-overall-bar"),
        nSelected: $("bt-n-selected"), nPass: $("bt-n-pass"), nFail: $("bt-n-fail"), nRun: $("bt-n-run"),
        banner: $("bt-manual-banner"),
    };
    const KEY = "acr-sanity-selected";
    const BATCH_KEY = "acr-sanity-batch";
    const FINAL = ["completed", "aborted", "stopped", "error"];
    const LABEL = {
        idle: "Not run", queued: "Queued", running: "Running", waiting: "Manual step",
        pass: "Passed", warn: "Passed with errors", fail: "Failed", stopped: "Stopped",
    };
    let flows = [];
    let selected = new Set();
    const runs = new Map();            // flow path -> { state, runId, done, results, error, startedAt, endedAt, expanded, manual, paused }
    let batch = null;                  // { queue: [paths], members: [paths], running: n, stop: bool } while a run is active
    let lastMembers = [];              // the flows of the latest batch (kept after it ends so a reload can show the result)
    const later = new Set();           // manual steps put off for now ("runId:seq")
    let shownManual = null;            // the flow whose manual card is open

    const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
    const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
    const flowHref = (f, r) => {
        const base = "/flow/" + f.path.replace(/\\/g, "/").split("/").map(encodeURIComponent).join("/");
        return r && r.runId ? `${base}?attach=${encodeURIComponent(r.runId)}` : base;   // the flow page then follows this run
    };
    const stateOf = (p) => (runs.get(p) || {}).state || "idle";
    const isBusy = (s) => s === "queued" || s === "running" || s === "waiting";
    const manualKey = (r) => `${r.runId}:${r.manual.manual_seq}`;
    const limit = () => Number(els.parallel.value) || Infinity;   // "All" is 0

    function readSelected() {
        try { const v = JSON.parse(localStorage.getItem(KEY) || "[]"); return Array.isArray(v) ? v.filter((x) => typeof x === "string") : []; }
        catch (_) { return []; }
    }
    function saveSelected() {
        try { localStorage.setItem(KEY, JSON.stringify([...selected])); } catch (_) { /* private mode: not remembered */ }
    }
    // The batch is saved without response bodies; they are read from the server again when the page opens.
    function persist() {
        if (!lastMembers.length) return;
        const saved = { members: lastMembers, queue: batch ? batch.queue : [], active: !!batch, stop: !!(batch && batch.stop), parallel: els.parallel.value, runs: {} };
        lastMembers.forEach((p) => {
            const r = runs.get(p) || {};
            saved.runs[p] = { state: r.state || "idle", runId: r.runId || null, done: r.done || 0, error: r.error || null, startedAt: r.startedAt || null, endedAt: r.endedAt || null, expanded: !!r.expanded };
        });
        try { localStorage.setItem(BATCH_KEY, JSON.stringify(saved)); } catch (_) { /* private mode: not remembered */ }
    }
    function fmtTime(ms) {
        if (!(ms >= 0)) return "";
        if (ms < 1000) return `${Math.round(ms)} ms`;
        const s = ms / 1000;
        return s < 60 ? `${s.toFixed(1)} s` : `${Math.floor(s / 60)}m ${String(Math.round(s % 60)).padStart(2, "0")}s`;
    }
    function elapsed(r) {
        if (!r || !r.startedAt) return "";
        return fmtTime((r.endedAt || Date.now()) - r.startedAt);
    }
    function visible() {
        const q = els.search.value.trim().toLowerCase();
        return q ? flows.filter((f) => f.path.toLowerCase().includes(q) || f.name.toLowerCase().includes(q)) : flows;
    }

    // ── Rendering ─────────────────────────────────────────────────
    function progressOf(f) {
        const r = runs.get(f.path);
        const s = stateOf(f.path);
        if (s === "idle" || s === "queued") return 0;
        if (s === "running" || s === "waiting") return f.step_count ? Math.min(0.95, (r.done || 0) / f.step_count) : 0.5;
        return 1;
    }
    function detailHtml(f, r) {
        const rows = (r.results || []).map((x) => {
            const bad = x.success === false && !x.skipped;
            const note = x.skipped ? (x.error || "Skipped") : (x.error || "");
            const code = x.skipped || x.manual ? "—" : (x.status_code > 0 ? x.status_code : "ERR");
            return `<li class="bt-step ${bad ? "is-bad" : x.skipped ? "is-skip" : "is-ok"}">
                <span class="bt-step-dot" aria-hidden="true"></span>
                <span class="bt-step-name">${esc(x.step_name)}</span>
                <span class="bt-step-code">${esc(code)}</span>
                <span class="bt-step-time">${x.duration_ms ? esc(fmtTime(x.duration_ms)) : ""}</span>
                ${note ? `<span class="bt-step-note">${esc(note)}</span>` : ""}
            </li>`;
        }).join("");
        const head = r.error ? `<p class="bt-run-error">${esc(r.error)}</p>` : "";
        return `<div class="bt-detail${r.opening ? " is-opening" : ""}">${head}${rows ? `<ul class="bt-steps">${rows}</ul>` : ""}</div>`;
    }
    function rowHtml(f, index, fresh) {
        const r = runs.get(f.path) || {};
        const s = stateOf(f.path);
        const on = selected.has(f.path);
        const busy = !!batch;
        const pct = Math.round(progressOf(f) * 100);
        const folder = f.folder ? `${esc(f.folder)}/` : "";
        let actions = "";
        if (s === "waiting" && r.manual) {
            actions += `<button type="button" class="rq-btn bt-done" data-act="respond" title="Open the manual step"><svg class="icon icon-sm"><use href="#i-play"/></svg><span>Respond</span></button>`;
        } else if (s === "running") {
            actions += `<button type="button" class="rq-btn" data-act="stop-one" title="Stop this flow" aria-label="Stop ${esc(f.name)}"><svg class="icon icon-sm"><use href="#i-stop"/></svg></button>`;
        }
        if ((r.results && r.results.length) || r.error) {
            actions += `<button type="button" class="rq-btn bt-more${r.expanded ? " is-on" : ""}" data-act="details" aria-expanded="${!!r.expanded}" aria-label="Details for ${esc(f.name)}"><svg class="icon icon-sm"><use href="#i-chevron-down"/></svg></button>`;
        }
        actions += `<a class="rq-btn" href="${esc(flowHref(f, r))}" title="${r.runId ? "Open this flow and follow the run" : "Open this flow"}" aria-label="Open ${esc(f.name)}"><svg class="icon icon-sm"><use href="#i-arrow-right"/></svg></a>`;
        const sub = s === "waiting" && r.manual
            ? `Waiting for you: ${r.manual.manual_step_name || "manual step"}`
            : s === "running" ? `${r.paused ? "Paused" : "Step"} ${Math.min((r.done || 0) + 1, f.step_count || 1)} of ${f.step_count}`
            : (s === "fail" || s === "stopped") && r.error ? r.error : "";
        return `<div class="bt-row st-${s}${on ? " is-on" : ""}${fresh ? " is-fresh" : ""}${r.flash ? " is-flash" : ""}" data-path="${esc(f.path)}" data-sig="${esc(sigOf(f.path))}" style="--i:${Math.min(index, 24)}">
            <div class="bt-line">
                <label class="bt-check" title="${on ? "Remove from this run" : "Add to this run"}">
                    <input type="checkbox" data-act="pick" ${on ? "checked" : ""} ${busy ? "disabled" : ""} aria-label="Select ${esc(f.name)}">
                    <span class="bt-box" aria-hidden="true"><svg class="icon"><use href="#i-check"/></svg></span>
                </label>
                <div class="bt-flow">
                    <span class="bt-name">${esc(f.name)}</span>
                    <span class="bt-path">${folder}${esc(f.name)}.yaml</span>
                </div>
                <span class="bt-col-steps">${f.step_count}</span>
                <div class="bt-state">
                    <span class="bt-chip"><span class="bt-chip-dot" aria-hidden="true"></span>${esc(LABEL[s])}</span>
                    <span class="bt-prog" aria-hidden="true"><span class="bt-prog-bar" style="width:${pct}%"></span></span>
                    ${sub ? `<span class="bt-sub" title="${esc(sub)}">${esc(sub)}</span>` : ""}
                </div>
                <span class="bt-col-time">${esc(elapsed(r))}</span>
                <div class="bt-actions">${actions}</div>
            </div>
            ${r.expanded ? detailHtml(f, r) : ""}
        </div>`;
    }
    function renderList() {
        const shown = visible();
        if (!flows.length) {
            els.list.innerHTML = `<div class="rq-empty-box"><p>No flows found.</p><a class="btn btn-subtle btn-sm" href="/">Go to the dashboard</a></div>`;
        } else if (!shown.length) {
            els.list.innerHTML = `<p class="rq-col-empty">Nothing matches “${esc(els.search.value.trim())}”.</p>`;
        } else {
            els.list.innerHTML = shown.map((f, i) => rowHtml(f, i, true)).join("");
        }
        renderChrome();
    }
    // What a row shows, apart from its running clock (a timer updates that). A row is redrawn only when this changes,
    // so a poll that brings nothing new leaves the list, its scroll position and the open details alone.
    function sigOf(path) {
        const r = runs.get(path) || {};
        return JSON.stringify([r.state, r.done, r.paused, r.error, !!r.expanded, !!r.flash, r.runId, (r.results || []).length,
            r.manual && r.manual.manual_seq, selected.has(path), !!batch]);
    }
    function renderRow(path) {
        const f = flows.find((x) => x.path === path);
        const old = [...els.list.querySelectorAll(".bt-row")].find((n) => n.dataset.path === path);
        if (!f || !old) return renderChrome();
        if (old.dataset.sig === sigOf(path)) return renderChrome();
        const index = visible().indexOf(f);
        const tmp = document.createElement("div");
        tmp.innerHTML = rowHtml(f, index, false);
        old.replaceWith(tmp.firstElementChild);
        const r = runs.get(path);
        if (r) r.opening = false;
        renderChrome();
    }
    function renderChrome() {
        const states = flows.map((f) => stateOf(f.path));
        const count = (...k) => flows.filter((f, i) => k.includes(states[i]) && selected.has(f.path)).length;
        const pass = count("pass", "warn"), fail = count("fail"), running = count("running", "waiting");
        els.nSelected.textContent = String(selected.size);
        els.nPass.textContent = String(pass);
        els.nFail.textContent = String(fail);
        els.nRun.textContent = String(running);
        els.summary.textContent = `${flows.length} flow${flows.length === 1 ? "" : "s"} · ${selected.size} selected`;
        els.runLabel.textContent = selected.size ? `Run selected (${selected.size})` : "Run selected";
        els.run.disabled = !!batch || !selected.size;
        els.stop.disabled = !batch;
        els.parallel.disabled = !!batch;
        els.pickFailed.disabled = !!batch || !flows.some((f) => ["fail", "warn", "stopped"].includes(stateOf(f.path)));
        const shown = visible();
        const ticked = shown.filter((f) => selected.has(f.path)).length;
        els.all.checked = !!shown.length && ticked === shown.length;
        els.all.indeterminate = ticked > 0 && ticked < shown.length;
        els.all.disabled = !!batch || !shown.length;
        let pct = 0;
        if (batch && batch.members.length) {
            pct = Math.round((batch.members.reduce((sum, p) => sum + progressOf(flows.find((f) => f.path === p)), 0) / batch.members.length) * 100);
        } else if (!batch && (pass || fail)) {
            pct = 100;
        }
        els.overallBar.style.width = `${pct}%`;
        els.overall.setAttribute("aria-valuenow", String(pct));
        els.overall.classList.toggle("is-running", !!batch);
        els.overall.classList.toggle("is-bad", !batch && fail > 0);
        persist();
    }
    function setLive(kind, text) {
        els.live.className = `rq-live${kind ? ` is-${kind}` : ""}`;
        els.liveText.textContent = text;
    }

    // ── Manual steps: the flow page's card, one flow at a time ────
    const flowOf = (p) => flows.find((f) => f.path === p);
    const waitingRuns = () => lastMembers.filter((p) => stateOf(p) === "waiting" && runs.get(p).manual);
    function showManual(path) {
        const r = runs.get(path), f = flowOf(path);
        shownManual = path;
        window.ACRManual.showManualOverlay(r.runId, { ...r.manual, case_label: f.name, more_waiting: waitingRuns().length - 1 }, {
            onLater: dismissManual,
            onStop: () => { post(`/api/run/${r.runId}/stop`); dismissManual(); },
            stopLabel: `Stop ${f.name}`,
        });
    }
    function dismissManual() {
        const r = shownManual && runs.get(shownManual);
        if (r && r.manual) later.add(manualKey(r));    // the flow keeps waiting; the banner and its row bring the card back
        shownManual = null;
        window.ACRManual.hideManualOverlay();
    }
    function updateManual() {
        const waiting = waitingRuns();
        if (!waiting.length) {
            els.banner.classList.add("hidden");
            shownManual = null;
            window.ACRManual.hideManualOverlay();
            return;
        }
        const first = waiting[0];
        const f = flowOf(first), r = runs.get(first);
        els.banner.classList.remove("hidden");
        const bannerHtml = `<span class="tc-wait-dot" aria-hidden="true"></span><span><b>${esc(f.name)}</b> is waiting at <b>${esc(r.manual.manual_step_name)}</b>${waiting.length > 1 ? ` · ${waiting.length - 1} more waiting` : ""}. The run continues when you finish the step.</span>
            <button type="button" class="btn btn-primary btn-sm" data-path="${esc(first)}">Respond</button>`;
        if (els.banner.dataset.html !== bannerHtml) { els.banner.innerHTML = bannerHtml; els.banner.dataset.html = bannerHtml; }
        // Show the first waiting flow that was not put off. The card is rebuilt only when the step changes.
        const next = waiting.find((p) => !later.has(manualKey(runs.get(p))));
        if (next) showManual(next);
        else { shownManual = null; window.ACRManual.hideManualOverlay(); }
    }
    function openManual(path) {
        const r = runs.get(path);
        if (!r || stateOf(path) !== "waiting" || !r.manual) return;
        later.delete(manualKey(r));
        showManual(path);
    }
    els.banner.addEventListener("click", (e) => { const b = e.target.closest("button[data-path]"); if (b) openManual(b.dataset.path); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && window.ACRManual.isOpen()) dismissManual(); });

    // ── Selection ─────────────────────────────────────────────────
    els.list.addEventListener("change", (e) => {
        const box = e.target.closest('input[data-act="pick"]');
        if (!box || batch) return;
        const path = box.closest(".bt-row").dataset.path;
        box.checked ? selected.add(path) : selected.delete(path);
        saveSelected();
        box.closest(".bt-row").classList.toggle("is-on", box.checked);
        renderChrome();
    });
    els.all.addEventListener("change", () => {
        if (batch) return;
        visible().forEach((f) => (els.all.checked ? selected.add(f.path) : selected.delete(f.path)));
        saveSelected();
        renderList();
    });
    els.search.addEventListener("input", renderList);
    els.pickFailed.addEventListener("click", () => {
        selected = new Set(flows.filter((f) => ["fail", "warn", "stopped"].includes(stateOf(f.path))).map((f) => f.path));
        saveSelected();
        renderList();
    });
    els.parallel.addEventListener("change", persist);

    // ── Row actions ───────────────────────────────────────────────
    els.list.addEventListener("click", (e) => {
        const row = e.target.closest(".bt-row");
        if (!row) return;
        const path = row.dataset.path;
        const r = runs.get(path);
        const btn = e.target.closest("[data-act]");
        const act = btn && btn.dataset.act;
        if (act === "details") { r.expanded = !r.expanded; r.opening = r.expanded; return renderRow(path); }
        if (act === "stop-one") { if (r && r.runId) post(`/api/run/${r.runId}/stop`); return; }
        if (act === "respond") return openManual(path);
        // A click on the empty part of a row ticks it.
        if (!batch && !e.target.closest("a, button, input, label")) {
            if (selected.has(path)) selected.delete(path); else selected.add(path);
            saveSelected();
            renderRow(path);
        }
    });
    function post(url, body) {
        return fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) }).catch(() => null);
    }

    // ── Running ───────────────────────────────────────────────────
    function start() {
        if (batch) return;
        const members = flows.filter((f) => selected.has(f.path)).map((f) => f.path);
        if (!members.length) return;
        members.forEach((p) => runs.set(p, { state: "queued", done: 0, results: [], error: null }));
        later.clear();
        lastMembers = members;
        batch = { queue: [...members], members, running: 0, stop: false };
        setLive("sending", `Running ${members.length} flow${members.length === 1 ? "" : "s"}`);
        renderList();
        pump();
    }
    function pump() {
        while (batch && !batch.stop && batch.running < limit() && batch.queue.length) {
            const path = batch.queue.shift();
            batch.running += 1;
            runOne(path).finally(() => { batch.running -= 1; pump(); });
        }
        if (batch && batch.running === 0 && (batch.stop || !batch.queue.length)) finish();
    }
    async function runOne(path) {
        const r = runs.get(path);
        r.state = "running"; r.startedAt = Date.now();
        renderRow(path);
        try {
            const res = await fetch("/api/run", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ flow_path: path }) });
            const data = await res.json().catch(() => ({}));
            if (!res.ok || data.error || !data.run_id) throw new Error(data.error || `Could not start (${res.status})`);
            r.runId = data.run_id;
            persist();                          // from here a reload can follow the run
        } catch (err) {
            return conclude(path, "fail", err.message);
        }
        return track(path);
    }
    // One timer asks the server about every running flow in a single call, once a second. track() gives back a
    // promise that settles when its flow ends; it is used for a run just started and for one picked up after a reload.
    let pollTimer = null, polling = false;
    function track(path) {
        const r = runs.get(path);
        r.misses = 0;
        return new Promise((resolve) => {
            r.settle = resolve;
            if (!pollTimer) pollTimer = setInterval(pollAll, 1000);
            pollAll();
        });
    }
    async function pollAll() {
        if (polling) return;
        const active = lastMembers.filter((p) => runs.get(p).settle);
        if (!active.length) { clearInterval(pollTimer); pollTimer = null; return; }
        polling = true;
        let views = null;
        try {
            const ids = active.map((p) => encodeURIComponent(runs.get(p).runId)).join(",");
            const res = await fetch(`/api/runs?ids=${ids}`);
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            views = (await res.json()).runs || {};
        } catch (err) {
            active.forEach((p) => {
                const r = runs.get(p);
                if (r.settle && ++r.misses > 5) conclude(p, "fail", `Lost contact with the run: ${err.message}`);
            });
        }
        polling = false;
        if (!views) return;
        active.forEach((p) => {
            const r = runs.get(p);
            if (r.settle) apply(p, r, views[r.runId]);
        });
    }
    function apply(path, r, data) {
        r.misses = 0;
        if (!data) return conclude(path, "stopped", "This run is no longer available (the app was restarted).");
        r.results = data.results || [];
        r.done = r.results.length;
        r.error = data.error || null;
        if (FINAL.includes(data.status)) {
            const state = finalState(data);
            return conclude(path, state, data.error || (state === "fail" ? failedSteps(data.results) : null));
        }
        r.paused = !!data.paused;
        if (data.waiting_manual) {
            r.state = "waiting";
            r.manual = { manual_seq: data.manual_seq, manual_step_name: data.manual_step_name, manual_instruction: data.manual_instruction,
                manual_unresolved: data.manual_unresolved, manual_print_ref: data.manual_print_ref, manual_inputs: data.manual_inputs };
        } else {
            r.state = "running";
            r.manual = null;
        }
        renderRow(path);
        updateManual();
    }
    function finalState(data) {
        if (data.status === "stopped") return "stopped";
        if (data.status !== "completed") return "fail";
        // Flows carry on after a failed step by default, but a sanity check counts any failed step as a failure.
        return (data.results || []).some((x) => x.success === false && !x.skipped) ? "fail" : "pass";
    }
    function failedSteps(results) {
        const bad = (results || []).filter((x) => x.success === false && !x.skipped);
        return `${bad.length} step${bad.length === 1 ? "" : "s"} failed: ${bad.map((x) => x.step_name).join(", ")}`;
    }
    function conclude(path, state, error) {
        const r = runs.get(path);
        r.state = state; r.endedAt = Date.now(); r.manual = null; r.paused = false;
        const settle = r.settle;
        r.settle = null;
        if (error) r.error = error;
        if (state === "fail" || state === "warn") r.expanded = true;
        r.flash = true;                       // a one-time sweep of light across the row
        setTimeout(() => { r.flash = false; }, 1000);
        renderRow(path);
        updateManual();
        if (settle) settle();
    }
    function stopAll() {
        if (!batch) return;
        batch.stop = true;
        batch.queue.splice(0).forEach((p) => {
            const r = runs.get(p);
            r.state = "stopped"; r.error = "Not started: the run was stopped";
            renderRow(p);
        });
        runs.forEach((r) => { if (isBusy(r.state) && r.runId) post(`/api/run/${r.runId}/stop`); });
        setLive("sending", "Stopping…");
        pump();
    }
    function finish() {
        const members = batch.members;
        const was = batch;
        batch = null;
        const count = (...k) => members.filter((p) => k.includes(stateOf(p))).length;
        const bad = count("fail"), ok = count("pass", "warn"), stopped = count("stopped");
        const bits = [`${ok} passed`];
        if (bad) bits.push(`${bad} failed`);
        if (stopped) bits.push(`${stopped} stopped`);
        setLive(bad ? "bad" : was.stop ? "" : "ok", `${was.stop ? "Stopped" : "Finished"}: ${bits.join(", ")}`);
        renderList();
    }
    els.run.addEventListener("click", start);
    els.stop.addEventListener("click", stopAll);

    // Keep the elapsed times of running rows ticking between polls.
    setInterval(() => {
        if (!batch) return;
        els.list.querySelectorAll(".bt-row.st-running .bt-col-time, .bt-row.st-waiting .bt-col-time").forEach((n) => {
            n.textContent = elapsed(runs.get(n.closest(".bt-row").dataset.path));
        });
    }, 500);
    window.addEventListener("pagehide", persist);

    // ── Picking up the batch from before ──────────────────────────
    function restore() {
        let saved = null;
        try { saved = JSON.parse(localStorage.getItem(BATCH_KEY) || "null"); } catch (_) { /* ignore a damaged record */ }
        if (!saved || !Array.isArray(saved.members) || typeof saved.runs !== "object" || !saved.runs) return;
        const known = new Set(flows.map((f) => f.path));
        const members = saved.members.filter((p) => known.has(p));
        if (!members.length) return;
        if ([...els.parallel.options].some((o) => o.value === saved.parallel)) els.parallel.value = saved.parallel;
        members.forEach((p) => {
            const s = saved.runs[p] || {};
            const state = LABEL[s.state] ? s.state : "idle";
            runs.set(p, { state, runId: s.runId || null, done: s.done || 0, error: s.error || null, startedAt: s.startedAt || null, endedAt: s.endedAt || null, expanded: !!s.expanded, results: [] });
        });
        lastMembers = members;
        const follow = members.filter((p) => ["running", "waiting"].includes(stateOf(p)) && runs.get(p).runId);
        const queue = members.filter((p) => stateOf(p) === "queued" || (stateOf(p) === "running" && !runs.get(p).runId));
        queue.forEach((p) => { runs.get(p).state = "queued"; });
        const back = [...new Set([...(Array.isArray(saved.queue) ? saved.queue : []).filter((p) => members.includes(p)), ...queue])];
        if (follow.length || (saved.active && back.length)) {
            batch = { queue: back, members, running: 0, stop: !!saved.stop };
            setLive("sending", `Running ${members.length} flow${members.length === 1 ? "" : "s"}`);
        } else {
            back.forEach((p) => { runs.get(p).state = "stopped"; });
            const bad = members.filter((p) => stateOf(p) === "fail").length;
            const ok = members.filter((p) => ["pass", "warn"].includes(stateOf(p))).length;
            if (ok || bad) setLive(bad ? "bad" : "ok", `Last run: ${ok} passed${bad ? `, ${bad} failed` : ""}`);
        }
        renderList();
        // Finished flows lose their step details in the saved copy; read them from the server again.
        members.filter((p) => runs.get(p).runId && !follow.includes(p)).forEach(async (p) => {
            const r = runs.get(p);
            try {
                const res = await fetch(`/api/run/${encodeURIComponent(r.runId)}?brief=1`);
                if (!res.ok) return;
                r.results = (await res.json()).results || [];
                renderRow(p);
            } catch (_) { /* the summary stays without details */ }
        });
        follow.forEach((p) => {
            batch.running += 1;
            track(p).finally(() => { batch.running -= 1; pump(); });
        });
        if (batch) pump();
    }

    // ── Start up ──────────────────────────────────────────────────
    (async function init() {
        try {
            const res = await fetch("/api/flows");
            const data = await res.json();
            flows = (Array.isArray(data) ? data : []).map((f) => ({ ...f, path: String(f.path).replace(/\\/g, "/") }));
        } catch (err) {
            els.summary.textContent = "Could not load the flows";
            setLive("bad", "Error");
            return;
        }
        const known = new Set(flows.map((f) => f.path));
        selected = new Set(readSelected().filter((p) => known.has(p)));
        setLive("", "Ready");
        renderList();
        restore();
    })();
})();
