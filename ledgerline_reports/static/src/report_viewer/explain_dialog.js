import { Component, t, useProps } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";

/** S-02 "How this figure is computed" (BR-AU-02): terms of an aggregation, each can be traced further. */
export class ExplainDialog extends Component {
    static template = "ledgerline_reports.ExplainDialog";
    static components = { Dialog };
    props = useProps({
        close: t.function(),
        data: t.object(),
        periodLabel: t.string().optional(""),
        format: t.function(),
        onAudit: t.function(),
    });

    audit(term) {
        this.props.close();
        this.props.onAudit(term.line_id);
    }
}
