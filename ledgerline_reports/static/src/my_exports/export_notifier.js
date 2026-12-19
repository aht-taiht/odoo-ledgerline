import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";

/**
 * Background export notifications (BR-NT-01, UX §5.1.9): one listener per tab on
 * the bus channel of the user; no polling.
 */
export const ledgerlineExportNotifier = {
    dependencies: ["bus_service", "notification", "action"],

    start(env, { bus_service, notification, action }) {
        const listeners = new Set();
        bus_service.subscribe("ledgerline/export", (payload) => {
            for (const listener of listeners) {
                listener(payload);
            }
            const myExports = () => action.doAction("ledgerline_reports.ledgerline_export_job_action");
            if (payload.state === "done") {
                notification.add(
                    _t("Your export is ready — %(name)s · %(rows)s rows", { name: payload.name, rows: payload.rows }),
                    {
                        type: "success",
                        sticky: true,
                        buttons: [
                            {
                                name: _t("Download"),
                                primary: true,
                                onClick: () =>
                                    action.doAction({
                                        type: "ir.actions.act_url",
                                        url: `/web/content/${payload.attachment_id}?download=true`,
                                        target: "self",
                                    }),
                            },
                            { name: _t("My Exports"), onClick: myExports },
                        ],
                    }
                );
            } else if (payload.state === "failed") {
                notification.add(_t("Export failed: %s", payload.error || payload.name), {
                    type: "danger",
                    sticky: true,
                    buttons: [{ name: _t("My Exports"), onClick: myExports }],
                });
            }
        });
        return {
            /** @param {(payload: Object) => void} callback */
            onUpdate(callback) {
                listeners.add(callback);
                return () => listeners.delete(callback);
            },
        };
    },
};

registry.category("services").add("ledgerline_export_notifier", ledgerlineExportNotifier);
