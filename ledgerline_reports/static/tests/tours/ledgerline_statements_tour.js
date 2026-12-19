import { registry } from "@web/core/registry";

/** Balance Sheet: comparison + % column, "How this figure is computed" (S-02); Aged: aging option. */
registry.category("web_tour.tours").add("ledgerline_statements_tour", {
    steps: () => [
        {
            content: "Balance sheet computed",
            trigger: ".o_ledgerline_report .o_ll_status:contains(Up to date)",
        },
        {
            content: "Growth column shown with a comparison period",
            trigger: ".o_ll_header .o_ll_cell:contains(%)",
        },
        {
            content: "Open the explanation of Assets",
            trigger: ".o_ll_row:has(.o_ll_name:contains(Assets)) .o_ll_audit",
            run: "click",
        },
        {
            content: "Terms are listed",
            trigger: ".modal:contains(How this figure is computed) td:contains(Current Assets)",
        },
        {
            content: "Close",
            trigger: ".modal .modal-footer .btn-primary",
            run: "click",
        },
        {
            content: "Dialog closed",
            trigger: ".o_ledgerline_report:not(:has(.modal))",
        },
        {
            content: "Open the Compare menu",
            trigger: ".o_ll_options button:contains(Compare)",
            run: "click",
        },
        {
            content: "Type 3 periods (typed value: debounced, no error)",
            trigger: "#ll_cmp_count",
            run() {
                const input = document.querySelector("#ll_cmp_count");
                input.value = "3";
                input.dispatchEvent(new Event("input", { bubbles: true }));
                input.dispatchEvent(new Event("change", { bubbles: true }));
            },
        },
        {
            content: "Three comparison periods + the current one",
            trigger: ".o_ll_options button:contains(× 3)",
        },
        {
            content: "No error dialog",
            trigger: "body:not(:has(.o_error_dialog))",
        },
        {
            content: "A preset applies at once (no 500 ms wait): open the period menu",
            trigger: ".o_ll_options button:has([data-icon=calendar_today])",
            run: "click",
        },
        {
            content: "Choose End of last fiscal year",
            trigger: ".o-dropdown-item:contains(End of last fiscal year)",
            run: "click",
        },
        {
            content: "Recomputed",
            trigger: ".o_ledgerline_report .o_ll_status:contains(Up to date)",
        },
    ],
});

registry.category("web_tour.tours").add("ledgerline_aged_tour", {
    steps: () => [
        {
            content: "Aged receivable computed",
            trigger: ".o_ledgerline_report .o_ll_status:contains(Up to date)",
        },
        {
            content: "Open the period length option",
            trigger: ".o_ll_options button:contains(30 days)",
            run: "click",
        },
        {
            content: "Choose 15 days",
            trigger: ".o-dropdown-item:contains(15 days)",
            run: "click",
        },
        {
            content: "Columns follow the option",
            trigger: ".o_ll_header .o_ll_cell:contains(16–30)",
        },
    ],
});
