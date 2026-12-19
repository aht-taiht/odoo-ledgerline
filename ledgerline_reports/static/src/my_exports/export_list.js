import { onWillUnmount } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { kanbanView } from "@web/views/kanban/kanban_view";
import { KanbanController } from "@web/views/kanban/kanban_controller";
import { listView } from "@web/views/list/list_view";
import { ListController } from "@web/views/list/list_controller";

/** My Exports (S-03) refreshes itself when a job of the user changes (Q-UX-11, ADR-T17). */
function useExportRefresh(controller) {
    const notifier = useService("ledgerline_export_notifier");
    const stop = notifier.onUpdate(() => controller.model.load());
    onWillUnmount(stop);
}

export class LedgerlineExportListController extends ListController {
    setup() {
        super.setup();
        useExportRefresh(this);
    }
}

export class LedgerlineExportKanbanController extends KanbanController {
    setup() {
        super.setup();
        useExportRefresh(this);
    }
}

registry.category("views").add("ledgerline_export_list", { ...listView, Controller: LedgerlineExportListController });
registry.category("views").add("ledgerline_export_kanban", {
    ...kanbanView,
    Controller: LedgerlineExportKanbanController,
});
