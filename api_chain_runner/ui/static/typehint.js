/* typehint.js — what type a response value has, and what a check does with it.
 *
 * Used under a check's key path (test cases) and a step's Conditions: after a run, it shows the value the
 * key path points at, its type, and a warning when the chosen operator would not do what it seems to.
 * Key paths follow the runner: dotted names, array positions as numbers, -1 for the last item.
 */
(function () {
    const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

    function bodyOf(result) {
        if (!result || typeof result.response_body !== "string" || !result.response_body.trim()) return null;
        try {
            const parsed = JSON.parse(result.response_body);
            return parsed !== null && typeof parsed === "object" ? parsed : null;
        } catch (e) { return null; }
    }

    // { found, value }: the same walk as the runner's key paths, so the hint shows what a check would read.
    function valueAt(data, path) {
        let cur = data;
        for (const key of String(path).split(".")) {
            if (cur && typeof cur === "object" && !Array.isArray(cur) && Object.prototype.hasOwnProperty.call(cur, key)) cur = cur[key];
            else if (Array.isArray(cur) && /^-?\d+$/.test(key) && Number(key) >= -cur.length && Number(key) < cur.length) cur = cur[Number(key) < 0 ? cur.length + Number(key) : Number(key)];
            else return { found: false, value: undefined };
        }
        return { found: true, value: cur };
    }

    function kindOf(v) {
        if (v === null) return "null";
        if (Array.isArray(v)) return "list";
        return ({ string: "text", number: "number", boolean: "boolean", object: "object" })[typeof v] || typeof v;
    }

    const article = (word) => (/^[aeiou]/i.test(word) ? "An" : "A");

    function shown(v) {
        const text = typeof v === "string" ? `"${v}"` : (v !== null && typeof v === "object") ? (Array.isArray(v) ? `[${v.length} item${v.length === 1 ? "" : "s"}]` : "{…}") : String(v);
        return text.length > 60 ? text.slice(0, 59) + "…" : text;
    }

    const COMPARE = ["greater_than", "greater_than_or_equal", "less_than", "less_than_or_equal"];
    const NUMBER_TEXT = /^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$/;      // the same rule as the runner

    // { text, warn, note } for a value read from the last response, the operator chosen and the expected value typed.
    // `warn` is something that will probably not do what it looks like; `note` just explains how it is compared.
    function describe(data, path, operator, expected) {
        const hit = valueAt(data, path);
        if (!hit.found) return { text: "", warn: "That key is not in the last response.", note: "" };
        const v = hit.value, kind = kindOf(v);
        const text = `Last run returned ${shown(v)} (${kind})`;
        const op = operator || "equals";
        // '10' and "10" (quotes mark a number as text) are compared like 10 for the purpose of this hint.
        const wanted = String(expected ?? "").trim().replace(/^(['"])(.*)\1$/, (all, q, inner) => NUMBER_TEXT.test(inner) ? inner : all);
        let warn = "", note = "";
        if ((op === "equals" || op === "not_equals") && kind === "null") warn = "null is only matched by is_null or is_not_null.";
        else if ((op === "equals" || op === "not_equals") && kind === "boolean") note = "true and false match in any letter case.";
        else if ((op === "equals" || op === "not_equals") && kind === "number") note = "Matches the same number, so 1 and 1.0 are equal.";
        else if (COMPARE.includes(op) && kind === "text") {
            const valueIsNumber = NUMBER_TEXT.test(v.trim()), wantedIsNumber = NUMBER_TEXT.test(wanted);
            if (valueIsNumber && (wanted === "" || wantedIsNumber)) note = "This text is a number, so it is compared as a number.";
            else if (valueIsNumber) warn = "This text is a number but the expected value is not, so they are compared as text, letter by letter.";
            else if (wantedIsNumber) warn = "The expected value is a number but this text is not, so they are compared as text, letter by letter.";
            else note = "Compared as text, letter by letter (works for dates like 2024-02-01 and for names).";
        } else if (COMPARE.includes(op) && !["number", "boolean"].includes(kind)) warn = `${article(kind)} ${kind} cannot be compared with > or <.`;
        else if ((op === "contains" || op === "not_contains") && kind === "null") warn = "null has nothing to search.";
        else if ((op === "contains" || op === "not_contains") && kind === "object") note = "contains looks for the name of a key in this object.";
        else if ((op === "contains" || op === "not_contains") && kind === "list") note = "contains looks for a matching item in the list.";
        else if ((op === "contains" || op === "not_contains") && (kind === "number" || kind === "boolean")) note = "The value is searched as text, so 500 contains 5.";
        else if ((op === "starts_with" || op === "ends_with") && !["text", "number", "boolean"].includes(kind)) warn = `${op} needs text or a number, but this value is ${article(kind).toLowerCase()} ${kind}.`;
        return { text, warn, note };
    }

    function html(data, path, operator, expected) {
        const d = describe(data, path, operator, expected);
        return `${d.text ? `<span>${esc(d.text)}</span>` : ""}${d.warn ? `<span class="type-warn">${esc(d.warn)}</span>` : ""}${d.note ? `<span class="type-note">${esc(d.note)}</span>` : ""}`;
    }

    window.ACRTypes = { bodyOf, valueAt, kindOf, describe, html };
})();
