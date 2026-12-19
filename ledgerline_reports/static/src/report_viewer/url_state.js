/**
 * Report options <-> URL keys (BR-OP-06, `05` §5.5.1).
 *
 * Data keys: period, cmp, j, p, at, draft, unrec, hier, variant, section, q
 * Display keys: zero, round, unfold
 * Cursors never go into the URL.
 */

export const URL_KEYS = [
    "period", "cmp", "j", "p", "at", "draft", "unrec", "hier", "variant", "section", "q",
    "zero", "round", "unfold",
];
export const MAX_URL_LENGTH = 2000;

const PRESETS = new Set([
    "today", "this_month", "this_quarter", "this_year", "previous_month", "previous_quarter",
    "previous_year", "this_return_period", "previous_return_period",
]);
const ISO = /^\d{4}-\d{2}-\d{2}$/;

function ids(value) {
    if (!value) {
        return [];
    }
    return String(value)
        .split(",")
        .map((v) => parseInt(v, 10))
        .filter((v) => Number.isInteger(v) && v > 0);
}

/**
 * @param {Object} state router/action state (string values)
 * @returns {{ options: Object, display: Object }}
 */
export function stateToOptions(state = {}) {
    const options = {};
    const display = {};
    const period = state.period;
    if (period) {
        if (PRESETS.has(period)) {
            options.period = { preset: period };
        } else if (period.startsWith("@") && ISO.test(period.slice(1))) {
            options.period = { preset: "custom", date_to: period.slice(1) };
        } else if (period.includes("..")) {
            const [from, to] = period.split("..");
            if (ISO.test(from) && ISO.test(to)) {
                options.period = { preset: "custom", date_from: from, date_to: to };
            }
        }
    }
    if (state.cmp) {
        const [mode, count] = String(state.cmp).split(":");
        const modes = { prev: "previous", ly: "last_year" };
        if (modes[mode]) {
            options.comparison = { mode: modes[mode], count: parseInt(count, 10) || 1 };
        }
    }
    if (state.j) {
        options.journal_ids = ids(state.j);
    }
    if (state.p) {
        options.partner_ids = ids(state.p);
    }
    if (state.at) {
        options.account_type = { rec: "receivable", pay: "payable", both: "both" }[state.at];
    }
    for (const [key, option] of [["draft", "include_draft"], ["unrec", "unreconciled_only"], ["hier", "hierarchy"]]) {
        if (state[key] !== undefined) {
            options[option] = String(state[key]) === "1";
        }
    }
    if (state.variant) {
        options.variant_id = parseInt(state.variant, 10) || undefined;
    }
    if (state.section) {
        options.section_id = parseInt(state.section, 10) || undefined;
    }
    if (state.q) {
        options.search = String(state.q);
    }
    if (state.zero) {
        display.hideZero = state.zero === "hide";
    }
    if (state.round && ["u", "k", "m"].includes(state.round)) {
        display.rounding = state.round;
    }
    if (state.unfold) {
        display.unfolded = String(state.unfold).split(",").filter(Boolean);
    }
    return { options, display };
}

/**
 * @param {Object} options normalised options returned by the server (`to_client`)
 * @param {Object} display client display options
 * @returns {{ state: Object, truncated: boolean }}
 */
export function optionsToState(options, display = {}) {
    const state = {};
    const period = options.period || {};
    if (period.preset && period.preset !== "custom") {
        state.period = period.preset;
    } else if (period.mode === "single") {
        state.period = `@${period.date_to}`;
    } else if (period.date_from) {
        state.period = `${period.date_from}..${period.date_to}`;
    }
    const comparison = options.comparison || {};
    if (comparison.mode && comparison.mode !== "none") {
        state.cmp = `${comparison.mode === "last_year" ? "ly" : "prev"}:${comparison.count || 1}`;
    }
    if (options.journal_ids?.length) {
        state.j = options.journal_ids.join(",");
    }
    if (options.partner_ids?.length) {
        state.p = options.partner_ids.join(",");
    }
    if (options.account_type) {
        state.at = { receivable: "rec", payable: "pay", both: "both" }[options.account_type];
    }
    if (options.include_draft) {
        state.draft = "1";
    }
    if (options.unreconciled_only) {
        state.unrec = "1";
    }
    if (options.hierarchy) {
        state.hier = "1";
    }
    if (options.variant_id) {
        state.variant = String(options.variant_id);
    }
    if (options.section_id) {
        state.section = String(options.section_id);
    }
    if (options.search) {
        state.q = options.search;
    }
    if (display.hideZero) {
        state.zero = "hide";
    }
    if (display.rounding && display.rounding !== "u") {
        state.round = display.rounding;
    }
    let truncated = false;
    if (display.unfolded?.length) {
        const unfold = display.unfolded.join(",");
        const length = JSON.stringify(state).length + unfold.length;
        if (length <= MAX_URL_LENGTH) {
            state.unfold = unfold;
        } else {
            truncated = true;
        }
    }
    // keys absent from the new state must be cleared from the URL
    for (const key of URL_KEYS) {
        if (!(key in state)) {
            state[key] = undefined;
        }
    }
    return { state, truncated };
}
