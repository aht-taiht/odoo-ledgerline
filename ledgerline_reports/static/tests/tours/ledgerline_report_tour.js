import { registry } from "@web/core/registry";

/**
 * UC-01/02/03 smoke tour: open the General Ledger, unfold an account with the
 * keyboard, scroll to load the next page, search on the server, clear it.
 */
registry.category("web_tour.tours").add("ledgerline_general_ledger_tour", {
    steps: () => [
        {
            content: "The report is computed",
            trigger: ".o_ledgerline_report .o_ll_status:contains(Up to date)",
        },
        {
            content: "Focus the grid (first account is the active row)",
            trigger: ".o_ll_grid",
            run() {
                document.querySelector(".o_ll_grid").focus();
            },
        },
        {
            content: "Unfold with the right arrow",
            trigger: ".o_ll_grid",
            run: "press ArrowRight",
        },
        {
            content: "Journal items and the initial balance are shown",
            trigger: ".o_ll_row.o_ll_initial",
        },
        {
            content: "Loaded counter in the sticky group header",
            trigger: ".o_ll_grid",
            run() {
                const grid = document.querySelector(".o_ll_grid");
                grid.scrollTop = grid.scrollHeight;
                grid.dispatchEvent(new Event("scroll"));
            },
        },
        {
            content: "Next page loaded (more than 80 lines)",
            trigger: ".o_ll_sticky_group:contains(Loaded 160 of)",
        },
        {
            content: "Open the Export menu (estimate shown before choosing)",
            trigger: ".o_ll_export",
            run: "click",
        },
        {
            content: "Estimate is shown",
            trigger: ".dropdown-header:contains(Export with current options)",
        },
        {
            content: "Close the menu",
            trigger: ".o_ll_export",
            run: "click",
        },
        {
            content: "Search on the server",
            trigger: ".o_ll_search input",
            run: "edit LLTOUR42",
        },
        {
            content: "Only matching lines remain",
            trigger: ".o_ll_banners .alert-info:contains(matching lines)",
        },
        {
            content: "Clear the search with Escape",
            trigger: ".o_ll_search input",
            run: "press Escape",
        },
        {
            content: "Back to the full ledger",
            trigger: ".o_ledgerline_report:not(:has(.o_ll_banners .alert-info))",
        },
    ],
});
