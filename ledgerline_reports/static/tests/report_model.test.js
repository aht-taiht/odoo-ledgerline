import { describe, expect, test } from "@odoo/hoot";

import { growth, ReportTree, RequestSequencer } from "@ledgerline_reports/report_viewer/report_model";
import { optionsToState, stateToOptions } from "@ledgerline_reports/report_viewer/url_state";

function payload() {
    return {
        columns: [{ key: "p0:balance" }],
        lines: [
            { id: "A", parent: null, name: "A", foldable: true, depth: 1, v: [10], group: { count: 3, initial: 5 } },
            { id: "B", parent: null, name: "B", foldable: true, depth: 1, v: [0] },
            { id: "B1", parent: "B", name: "B child", depth: 2, v: [0] },
            { id: "T", parent: null, name: "Total", kind: "total", depth: 1, v: [10] },
        ],
    };
}

function page(ids, { hasPrev = false, hasNext = false } = {}) {
    return {
        rows: ids.map((id) => ({ id, v: [], rb: 0 })),
        cursor_prev: "p",
        cursor_next: "n",
        has_prev: hasPrev,
        has_next: hasNext,
    };
}

describe.current.tags("headless");

describe("ReportTree", () => {
    test("flatten follows the tree with an explicit stack and folding", () => {
        const tree = new ReportTree();
        tree.setPayload(payload());
        expect(tree.flatten().map((r) => r.id)).toEqual(["A", "B", "T"]);
        tree.unfolded.add("B");
        expect(tree.flatten().map((r) => r.id)).toEqual(["A", "B", "B1", "T"]);
    });

    test("unfolded group shows loader, then initial balance, rows and next loader", () => {
        const tree = new ReportTree();
        tree.setPayload(payload(), new Set(["A"]));
        expect(tree.flatten().map((r) => r.type)).toEqual(["line", "loader", "line", "line"]);
        tree.addPage("A", page(["a1", "a2"], { hasNext: true }), "first");
        expect(tree.flatten().map((r) => r.id)).toEqual(["A", "A#initial", "a1", "a2", "A#more", "B", "T"]);
        expect(tree.loadedCount("A")).toBe(2);
    });

    test("last page leaves a gap, next page closes it without duplicates", () => {
        const tree = new ReportTree();
        tree.setPayload(payload(), new Set(["A"]));
        tree.addPage("A", page(["a1"], { hasNext: true }), "first");
        tree.addPage("A", page(["a3"], { hasPrev: true }), "last");
        expect(tree.flatten().filter((r) => r.groupId === "A").map((r) => r.type)).toEqual([
            "initial", "detail", "gap", "detail",
        ]);
        tree.addPage("A", page(["a2", "a3"], { hasPrev: true, hasNext: true }), "next", 0);
        const ids = tree.flatten().filter((r) => r.type === "detail").map((r) => r.id);
        expect(ids).toEqual(["a1", "a2", "a3"]);
    });

    test("pages are capped (memory limit, BR-PG-05)", () => {
        const tree = new ReportTree();
        tree.setPayload(payload(), new Set(["A"]));
        tree.addPage("A", page(["x0"], { hasNext: true }), "first");
        for (let i = 1; i < 30; i++) {
            tree.addPage("A", page([`x${i}`], { hasPrev: true, hasNext: true }), "next", tree.group("A").pages.length - 1);
        }
        expect(tree.group("A").pages.length).toBe(20);
        const rows = tree.flatten();
        const gap = rows.find((r) => r.type === "gap");
        expect(gap.auto).toBe(true);
        // dropped rows keep their height: gap row + filler rows = rows dropped
        expect(gap.missing).toBe(10);
        expect(rows.filter((r) => r.type === "gapfill").length).toBe(9);
    });

    test("filters keep ancestors and hide zero lines", () => {
        const tree = new ReportTree();
        tree.setPayload(payload(), new Set(["B"]));
        expect(tree.flatten({ lineFilter: (l) => l.name === "B child" }).map((r) => r.id)).toEqual(["B", "B1"]);
        expect(tree.flatten({ hideLine: (l) => l.v.every((v) => !v) }).map((r) => r.id)).toEqual(["A", "T"]);
    });
});

describe("helpers", () => {
    test("growth column", () => {
        expect(growth(110, 100)).toEqual({ text: "10.0%", direction: 1 });
        expect(growth(90, -100).direction).toBe(1);
        expect(growth(5, 0).text).toBe("n/a");
    });

    test("stale results are ignored (BR-OP-05)", () => {
        const seq = new RequestSequencer();
        const first = seq.next();
        const second = seq.next();
        expect(seq.isLatest(first)).toBe(false);
        expect(seq.isLatest(second)).toBe(true);
    });

    test("URL state round trip and 2,000 characters limit", () => {
        const { options, display } = stateToOptions({
            period: "2026-01-01..2026-03-31", cmp: "ly:2", j: "1,4", draft: "1", q: "INV/1", zero: "hide",
            unfold: "A,B",
        });
        expect(options.period).toEqual({ preset: "custom", date_from: "2026-01-01", date_to: "2026-03-31" });
        expect(options.comparison).toEqual({ mode: "last_year", count: 2 });
        expect(options.journal_ids).toEqual([1, 4]);
        expect(display.unfolded).toEqual(["A", "B"]);
        const back = optionsToState(
            { period: { preset: "custom", mode: "range", date_from: "2026-01-01", date_to: "2026-03-31" },
              comparison: { mode: "last_year", count: 2 }, journal_ids: [1, 4], include_draft: true, search: "INV/1" },
            { hideZero: true, unfolded: ["A", "B"] }
        );
        expect(back.state.period).toBe("2026-01-01..2026-03-31");
        expect(back.state.cmp).toBe("ly:2");
        expect(back.state.unfold).toBe("A,B");
        const long = optionsToState({ period: { preset: "this_year" } }, { unfolded: Array(400).fill("H:gl/account_id:123") });
        expect(long.truncated).toBe(true);
        expect(long.state.unfold).toBe(undefined);
    });
});
