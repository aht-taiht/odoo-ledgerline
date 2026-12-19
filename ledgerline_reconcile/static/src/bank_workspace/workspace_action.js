// Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import { Component, markRaw, onWillStart, proxy, useProps } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { WithSearch } from "@web/search/with_search/with_search";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

import { BankWorkspace } from "./workspace";
import { LAST_JOURNAL_KEY, storageGet } from "./workspace_model";

const SEARCH_VIEW = "ledgerline_reconcile.ledgerline_bank_statement_line_view_search";

/**
 * S-04 Bank Reconciliation (client action "ledgerline_bank_reconcile"): standard search model
 * on the transactions (facets, filters, favorites) + the two-pane workspace.
 */
export class LedgerlineBankReconcileAction extends Component {
    static template = "ledgerline_reconcile.BankReconcileAction";
    static components = { WithSearch, BankWorkspace };
    props = useProps(standardActionServiceProps);

    setup() {
        this.orm = useService("orm");
        this.viewService = useService("view");
        this.state = proxy({ ready: false });
        const context = this.props.action.context || {};
        const urlState = this.props.state || {};
        onWillStart(async () => {
            const journalId =
                context.ledgerline_journal_id ||
                Number(urlState.journal_id) ||
                Number(storageGet(LAST_JOURNAL_KEY)) ||
                false;
            const statementId = context.ledgerline_statement_id || Number(urlState.statement_id) || false;
            const [info, views] = await Promise.all([
                this.orm.call("account.bank.statement.line", "ledgerline_workspace_info", [], {
                    journal_id: journalId,
                    statement_id: statementId,
                }),
                this.viewService.loadViews(
                    {
                        resModel: "account.bank.statement.line",
                        views: [[false, "search"]],
                        context: { search_view_ref: SEARCH_VIEW },
                    },
                    { loadIrFilters: true }
                ),
            ]);
            if (info.journal_id && !info.journals.some((j) => j.id === info.journal_id)) {
                info.journal_id = info.journals[0]?.id || false;
            }
            this.info = markRaw(info);
            const searchContext = {};
            if (context.ledgerline_st_line_ids) {
                // Opened from a selection of transactions (S-06): no status filter.
            } else {
                searchContext.search_default_to_reconcile = 1;
            }
            if (info.statement) {
                searchContext.search_default_statement_id = info.statement.id;
            }
            this.withSearchProps = {
                resModel: "account.bank.statement.line",
                searchViewArch: views.views.search.arch,
                searchViewFields: views.fields,
                searchViewId: views.views.search.id,
                irFilters: views.views.search.irFilters || [],
                context: searchContext,
                domain: context.ledgerline_st_line_ids ? [["id", "in", context.ledgerline_st_line_ids]] : [],
                searchMenuTypes: ["filter", "groupBy", "favorite"],
            };
            this.state.ready = true;
        });
    }
}

registry.category("actions").add("ledgerline_bank_reconcile", LedgerlineBankReconcileAction);
