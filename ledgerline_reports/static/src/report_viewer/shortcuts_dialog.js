import { Component, proxy, t, useProps } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";

/** S-21 Keyboard shortcuts dialog (opened with "?"). */
export class ShortcutsDialog extends Component {
    static template = "ledgerline_reports.ShortcutsDialog";
    static components = { Dialog };
    props = useProps({
        close: t.function(),
        singleKeys: t.boolean().optional(true),
        toggleSingleKeys: t.function().optional(),
    });

    setup() {
        this.state = proxy({ singleKeys: this.props.singleKeys });
    }

    toggle() {
        this.state.singleKeys = !this.state.singleKeys;
        this.props.toggleSingleKeys?.();
    }
}
