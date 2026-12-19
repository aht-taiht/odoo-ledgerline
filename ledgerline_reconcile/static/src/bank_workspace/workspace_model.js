// Part of Ledgerline. See LICENSE file for full copyright and licensing details.
/**
 * Pure helpers of the S-04 workspace (no RPC, no DOM): instructions sent to the server,
 * keyboard navigation and list grouping. Unit-tested with Hoot.
 */
import { browser } from "@web/core/browser/browser";

export const LAST_JOURNAL_KEY = "ledgerline_reconcile.last_journal";

export function storageGet(key, fallback = null) {
    try {
        return browser.localStorage.getItem(key) ?? fallback;
    } catch {
        return fallback;
    }
}

export function storageSet(key, value) {
    try {
        browser.localStorage.setItem(key, value);
    } catch {
        // private mode / blocked storage: preference not kept
    }
}

export const TABS = ["match", "post", "rp", "model"];

/** Instructions for `ledgerline_validate` / `ledgerline_preview` from the right-pane state. */
export function buildInstructions(work) {
    const instructions = [];
    if (work.setPartnerId) {
        instructions.push({ type: "set_partner", partner_id: work.setPartnerId });
    }
    if (work.tab === "match") {
        for (const item of work.selected) {
            const ins = { type: "aml", aml_id: item.id };
            if (item.allocation !== undefined && item.allocation !== null && item.allocation !== "") {
                ins.amount = Number(item.allocation);
            }
            instructions.push(ins);
        }
    } else if (work.tab === "post") {
        work.postLines.forEach((line, index) => {
            if (!line.account) {
                return;
            }
            const ins = {
                type: "account",
                account_id: line.account.id,
                label: line.label || undefined,
                tax_ids: (line.taxes || []).map((tax) => tax.id),
            };
            const isLast = index === work.postLines.length - 1;
            if (!isLast && line.amount !== "" && line.amount !== undefined && line.amount !== null) {
                ins.amount = Number(line.amount);
            }
            instructions.push(ins);
        });
    } else if (work.tab === "rp" && work.rpPartner) {
        instructions.push({ type: "receivable_payable", partner_id: work.rpPartner.id });
    } else if (work.tab === "model" && work.modelId) {
        const ins = { type: "model", model_id: work.modelId };
        if (work.modelAmount !== "" && work.modelAmount !== undefined && work.modelAmount !== null) {
            ins.amount = Number(work.modelAmount);
        }
        instructions.push(ins);
    }
    if (work.diffChoice) {
        const ins = { type: work.diffChoice };
        if (work.diffChoice === "write_off") {
            if (!work.writeOff.account) {
                return instructions;
            }
            ins.account_id = work.writeOff.account.id;
            ins.label = work.writeOff.label || undefined;
            ins.tax_ids = (work.writeOff.taxes || []).map((tax) => tax.id);
        }
        instructions.push(ins);
    }
    return instructions;
}

/** Whether the work done in the right pane is enough to ask the server for a preview. */
export function hasWork(work) {
    if (work.tab === "match") {
        return work.selected.length > 0;
    }
    if (work.tab === "post") {
        return work.postLines.some((line) => line.account);
    }
    if (work.tab === "rp") {
        return Boolean(work.rpPartner);
    }
    return Boolean(work.modelId);
}

/** Index of the next row still to reconcile after `index` (wraps to the first one). */
export function nextOpenIndex(rows, index) {
    for (let i = index + 1; i < rows.length; i++) {
        if (!rows[i].is_reconciled) {
            return i;
        }
    }
    for (let i = 0; i < Math.min(index, rows.length); i++) {
        if (!rows[i].is_reconciled) {
            return i;
        }
    }
    return -1;
}

/** Rows grouped by date for the left pane headers. */
export function groupByDate(rows) {
    const groups = [];
    let current = null;
    for (const row of rows) {
        if (!current || current.date !== row.date) {
            current = { date: row.date, label: row.date_label, rows: [] };
            groups.push(current);
        }
        current.rows.push(row);
    }
    return groups;
}

/** Single-key shortcuts only outside inputs (WCAG 2.1.4, `04` §5.4.7). */
export function isTypingTarget(target) {
    if (!target || !target.tagName) {
        return false;
    }
    const tag = target.tagName.toLowerCase();
    return ["input", "textarea", "select"].includes(tag) || Boolean(target.isContentEditable);
}

/** Work state when a transaction is selected: suggestion pre-selected (BR-AM-07). */
export function workFromDetail(detail) {
    const work = {
        tab: "match",
        selected: [],
        postLines: [{ account: null, label: "", taxes: [], amount: "" }],
        rpPartner: detail.partner_id ? { id: detail.partner_id, display_name: detail.partner_name } : null,
        modelId: null,
        modelAmount: "",
        diffChoice: null,
        writeOff: { account: null, label: detail.payment_ref || "", taxes: [] },
        setPartnerId: null,
        dismissed: false,
    };
    const suggestion = detail.suggestion;
    if (suggestion) {
        if (suggestion.kind === "model" && suggestion.model) {
            work.tab = "model";
            work.modelId = suggestion.model.id;
        } else {
            work.selected = (suggestion.items || []).map((item) => ({ ...item }));
        }
        for (const ins of suggestion.instructions || []) {
            if (["partial", "early_discount", "keep_open"].includes(ins.type)) {
                work.diffChoice = ins.type;
            }
        }
        if (suggestion.partner && !detail.partner_id) {
            work.setPartnerId = suggestion.partner.id;
        }
    }
    return work;
}
