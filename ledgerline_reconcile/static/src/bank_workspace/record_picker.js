// Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import { Component, t, useProps } from "@odoo/owl";
import { AutoComplete } from "@web/core/autocomplete/autocomplete";
import { useService } from "@web/core/utils/hooks";

/** Small many2one picker (account, tax, partner) on top of the standard AutoComplete. */
export class RecordPicker extends Component {
    static template = "ledgerline_reconcile.RecordPicker";
    static components = { AutoComplete };
    props = useProps({
        resModel: t.string(),
        domain: t.array().optional(() => []),
        value: t.any().optional(null),
        onSelect: t.function(),
        placeholder: t.string().optional(""),
        id: t.string().optional(),
        ariaLabel: t.string().optional(""),
        allowClear: t.boolean().optional(false),
    });

    setup() {
        this.orm = useService("orm");
    }

    get displayValue() {
        return this.props.value ? this.props.value.display_name || "" : "";
    }

    get sources() {
        return [
            {
                options: async (request) => {
                    const records = await this.orm.call(this.props.resModel, "name_search", [], {
                        name: request,
                        domain: this.props.domain,
                        limit: 8,
                    });
                    const options = records.map(([id, name]) => ({
                        label: name,
                        onSelect: () => this.props.onSelect({ id, display_name: name }),
                    }));
                    if (this.props.allowClear && this.props.value) {
                        options.push({ label: "—", onSelect: () => this.props.onSelect(null) });
                    }
                    return options;
                },
            },
        ];
    }
}
