import { describe, expect, test } from "@odoo/hoot";

import {
    buildInstructions,
    groupByDate,
    hasWork,
    isTypingTarget,
    nextOpenIndex,
    workFromDetail,
} from "@ledgerline_reconcile/bank_workspace/workspace_model";

describe.current.tags("headless");

const detail = (extra = {}) => ({ id: 1, partner_id: false, partner_name: "", payment_ref: "LBL", ...extra });

describe("workspace model", () => {
    test("suggestion is pre-selected with its difference choice", () => {
        const work = workFromDetail(detail({
            suggestion: {
                kind: "items",
                items: [{ id: 7, move_name: "INV/1" }],
                instructions: [{ type: "aml", aml_id: 7 }, { type: "early_discount" }],
                partner: { id: 3, name: "P" },
            },
        }));
        expect(work.selected.map((i) => i.id)).toEqual([7]);
        expect(work.diffChoice).toBe("early_discount");
        expect(work.setPartnerId).toBe(3);
        expect(buildInstructions(work)).toEqual([
            { type: "set_partner", partner_id: 3 },
            { type: "aml", aml_id: 7 },
            { type: "early_discount" },
        ]);
    });

    test("model suggestion opens the Apply model tab", () => {
        const work = workFromDetail(detail({ suggestion: { kind: "model", model: { id: 4, name: "Fees" } } }));
        expect(work.tab).toBe("model");
        expect(buildInstructions(work)).toEqual([{ type: "model", model_id: 4 }]);
    });

    test("post to account: the last line takes the rest; write-off needs an account", () => {
        const work = workFromDetail(detail());
        work.tab = "post";
        expect(hasWork(work)).toBe(false);
        work.postLines = [
            { account: { id: 1 }, label: "A", taxes: [{ id: 9 }], amount: "-40" },
            { account: { id: 2 }, label: "", taxes: [], amount: "-1" },
        ];
        expect(hasWork(work)).toBe(true);
        expect(buildInstructions(work)).toEqual([
            { type: "account", account_id: 1, label: "A", tax_ids: [9], amount: -40 },
            { type: "account", account_id: 2, label: undefined, tax_ids: [] },
        ]);
        work.tab = "match";
        work.selected = [{ id: 5, allocation: "30" }];
        work.diffChoice = "write_off";
        expect(buildInstructions(work)).toEqual([{ type: "aml", aml_id: 5, amount: 30 }]);
        work.writeOff.account = { id: 8 };
        expect(buildInstructions(work).at(-1)).toEqual({ type: "write_off", account_id: 8, label: "LBL", tax_ids: [] });
    });

    test("next open transaction wraps around and skips reconciled ones", () => {
        const rows = [{ is_reconciled: false }, { is_reconciled: true }, { is_reconciled: false }];
        expect(nextOpenIndex(rows, 0)).toBe(2);
        expect(nextOpenIndex(rows, 2)).toBe(0);
        expect(nextOpenIndex([{ is_reconciled: true }], 0)).toBe(-1);
    });

    test("rows grouped by date, typing targets detected", () => {
        const groups = groupByDate([
            { id: 1, date: "2026-11-12", date_label: "11/12" },
            { id: 2, date: "2026-11-12", date_label: "11/12" },
            { id: 3, date: "2026-11-13", date_label: "11/13" },
        ]);
        expect(groups.map((g) => g.rows.length)).toEqual([2, 1]);
        expect(isTypingTarget(document.createElement("input"))).toBe(true);
        expect(isTypingTarget(document.createElement("div"))).toBe(false);
    });
});
