// Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import { registry } from "@web/core/registry";

/** UC-23 / NFR-U-09: Enter on pre-selected suggestions, write-off of a difference, Undo. */
registry.category("web_tour.tours").add("ledgerline_bank_reconcile_tour", {
    steps: () => [
        {
            content: "Workspace open on the first transaction with a high-confidence suggestion",
            trigger: ".o_ll_suggestion:contains(High confidence)",
        },
        {
            content: "Preview ready",
            trigger: ".o_ll_validate:enabled",
        },
        {
            content: "Validate with Enter",
            trigger: ".o_ll_header:contains(LLTOUR-A)",
            run: "press Enter",
        },
        {
            content: "Next transaction selected automatically",
            trigger: ".o_ll_row_done:contains(LLTOUR-A)",
        },
        {
            content: "Second transaction ready",
            trigger: ".o_ll_header:contains(LLTOUR-B) .o_ll_label_full",
        },
        {
            content: "Preview of the second one ready",
            trigger: ".o_ll_footer .o_ll_footer_diff:contains(0 ✓)",
        },
        {
            content: "Validate the second one with Enter",
            trigger: ".o_ll_header:contains(LLTOUR-B)",
            run: "press Enter",
        },
        {
            content: "Third transaction: the amount differs",
            trigger: ".o_ll_header:contains(LLTOUR-C)",
        },
        {
            content: "Choose Write off",
            trigger: "#o_ll_diff_wo",
            run: "click",
        },
        {
            content: "Pick the write-off account",
            trigger: "input[title='Write-off account']",
            run: "edit LLTOUR expense",
        },
        {
            content: "Select it",
            trigger: ".o-autocomplete--dropdown-item:contains(LLTOUR expense)",
            run: "click",
        },
        {
            content: "Entry preview shows the write-off",
            trigger: ".o_ll_entry_preview:contains(LLTOUR expense)",
        },
        {
            content: "Validate",
            trigger: ".o_ll_validate:enabled",
            run: "click",
        },
        {
            content: "Undo from the notification",
            trigger: ".o_notification:contains(LLTOUR-C) button:contains(Undo)",
            run: "click",
        },
        {
            content: "The transaction is open again",
            trigger: ".o_ll_row[aria-selected=true]:contains(LLTOUR-C):contains(Suggested)",
        },
        {
            content: "Counter shows one left",
            trigger: ".o_ll_counts:contains(1 to reconcile)",
        },
    ],
});
