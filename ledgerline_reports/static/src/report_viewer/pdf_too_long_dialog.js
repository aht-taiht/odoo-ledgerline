import { Component, t, useProps } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { _t } from "@web/core/l10n/translation";

/** S-18 "This PDF would be too long" (BR-EX-03). */
export class PdfTooLongDialog extends Component {
    static template = "ledgerline_reports.PdfTooLongDialog";
    static components = { Dialog };
    props = useProps({
        close: t.function(),
        rows: t.number(),
        max: t.number(),
        onExport: t.function(),
    });

    get message() {
        return _t(
            "This PDF would have about %(rows)s lines (limit: %(max)s). Export the same figures as XLSX or CSV instead, or fold some lines and try again.",
            { rows: this.props.rows, max: this.props.max }
        );
    }

    export(format) {
        this.props.close();
        this.props.onExport(format);
    }
}
