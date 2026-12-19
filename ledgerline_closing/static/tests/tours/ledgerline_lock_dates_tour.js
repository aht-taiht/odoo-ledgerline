// Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import { registry } from "@web/core/registry";

const lines = ".o_field_one2many[name=line_ids]";

registry.category("web_tour.tours").add("ledgerline_lock_dates_tour", {
    steps: () => [
        {
            content: "Lock Dates screen is open",
            trigger: ".o_form_view h1:contains(Lock dates)",
        },
        {
            content: "Five lock dates are listed",
            trigger: `${lines} .o_data_row:nth-child(5):contains(Hard lock)`,
        },
        {
            content: "Edit the Global lock date",
            trigger: `${lines} .o_data_row:nth-child(4) td[name=new_date]`,
            run: "click",
        },
        {
            content: "Type the new Global date",
            trigger: `${lines} .o_data_row:nth-child(4) td[name=new_date] input`,
            run: "edit 10/31/2025 && press Enter",
        },
        {
            content: "Leave the cell",
            trigger: ".o_form_view h1:contains(Lock dates)",
            run: "click",
        },
        {
            content: "Pre-lock check lists the unreconciled transaction",
            trigger: ".o_field_one2many[name=check_ids] .o_data_row:contains(bank transactions not reconciled)",
        },
        {
            content: "Save is disabled and explained",
            trigger: ".o_form_statusbar .text-danger:contains(1 blocking check)",
        },
        {
            content: "Save button is disabled",
            trigger: ".o_form_statusbar button:disabled:contains(Save)",
        },
        {
            content: "Discard the unsaved dates",
            trigger: ".o_form_button_cancel",
            run: "click",
        },
        {
            content: "Back to a clean screen",
            trigger: ".o_form_statusbar span:contains(Enter a new date to lock a period)",
        },
    ],
});
