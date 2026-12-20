/* folders.js — glass folder cards on the dashboard: assemble when scrolled into view, lean toward the pointer. */
(function () {
    const grid = document.getElementById("folder-grid");
    if (!grid) return;
    const cards = Array.from(grid.querySelectorAll(".folder-card"));
    const reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    // Assemble on scroll: cards stay hidden until they enter the viewport.
    if (!reduceMotion && "IntersectionObserver" in window) {
        grid.classList.add("folders-animate");
        const io = new IntersectionObserver((entries) => {
            entries.forEach((entry) => {
                if (!entry.isIntersecting) return;
                entry.target.classList.add("is-in");
                io.unobserve(entry.target);
            });
        }, { rootMargin: "0px 0px -8% 0px" });
        cards.forEach((card) => io.observe(card));
    }

    // Lean toward the pointer (a few degrees of tilt).
    if (reduceMotion) return;
    const MAX_TILT = 7;
    cards.forEach((card) => {
        card.addEventListener("pointermove", (e) => {
            if (e.pointerType === "touch") return;
            const r = card.getBoundingClientRect();
            const x = (e.clientX - r.left) / r.width - 0.5;
            const y = (e.clientY - r.top) / r.height - 0.5;
            card.style.setProperty("--ry", (x * MAX_TILT * 2).toFixed(2) + "deg");
            card.style.setProperty("--rx", (-y * MAX_TILT * 2).toFixed(2) + "deg");
            card.style.setProperty("--mx", ((x + 0.5) * 100).toFixed(1) + "%");
            card.style.setProperty("--my", ((y + 0.5) * 100).toFixed(1) + "%");
        });
        card.addEventListener("pointerleave", () => {
            ["--rx", "--ry", "--mx", "--my"].forEach((p) => card.style.removeProperty(p));
        });
    });
})();
