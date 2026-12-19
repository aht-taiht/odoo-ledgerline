import { Component, markRaw, onMounted, onWillStart, onWillUnmount, proxy, signal, useProps } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { router } from "@web/core/browser/router";
import { formatCurrency } from "@web/core/currency";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { _t } from "@web/core/l10n/translation";
import { deserializeDate, formatDate } from "@web/core/l10n/dates";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { formatFloat } from "@web/core/utils/numbers";
import { ControlPanel } from "@web/search/control_panel/control_panel";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

import { growth, ReportTree, RequestSequencer } from "./report_model";
import { ExplainDialog } from "./explain_dialog";
import { PdfTooLongDialog } from "./pdf_too_long_dialog";
import { ShortcutsDialog } from "./shortcuts_dialog";
import { optionsToState, stateToOptions, URL_KEYS } from "./url_state";

const DATA_DEBOUNCE_MS = 500; // BR-OP-05
const SEARCH_DEBOUNCE_MS = 300; // UX §5.1.5
const ROW_HEIGHT = { comfortable: 32, compact: 24 };
const BUFFER_ROWS = 12; // rows rendered above/below the viewport
const SLOW_NOTICE_MS = 10000;
const DENSITY_KEY = "ledgerline_reports.density";
const SINGLE_KEYS_KEY = "ledgerline_reports.single_key_shortcuts";

function randomToken() {
    return Math.random().toString(36).slice(2, 12) + Date.now().toString(36);
}

function storageGet(key, fallback) {
    try {
        return browser.localStorage.getItem(key) ?? fallback;
    } catch {
        return fallback;
    }
}

function storageSet(key, value) {
    try {
        browser.localStorage.setItem(key, value);
    } catch {
        // private mode / blocked storage: preference not kept
    }
}

export class LedgerlineReportAction extends Component {
    static template = "ledgerline_reports.ReportAction";
    static components = { ControlPanel, Dropdown, DropdownItem };

    props = useProps(standardActionServiceProps);
    gridRef = signal.ref();
    searchRef = signal.ref();

    setup() {
        this.orm = useService("orm");
        this.actionService = useService("action");
        this.notification = useService("notification");
        this.dialog = useService("dialog");
        this.tree = markRaw(new ReportTree());
        this.sequencer = new RequestSequencer();
        this.inflight = null;
        this.reportId = this.props.action.context?.ledgerline_report_id;

        const { options, display } = stateToOptions(this.initialUrlState());
        // "Export again" / "General Ledger for this account" open the viewer with options
        Object.assign(options, this.props.action.params?.ledgerline_options || {});
        this.pendingOptions = options; // raw options sent to the server
        this.state = proxy({
            version: 0,
            status: "computing", // computing | updating | ready | cancelled | error
            slow: false,
            cacheState: null,
            computedAt: null,
            error: null,
            ignored: [],
            notApplied: false,
            searchInput: options.search || "",
            clientFilter: options.search || "",
            searching: false,
            hideZero: Boolean(display.hideZero),
            rounding: display.rounding || "u",
            density: storageGet(DENSITY_KEY, "comfortable") === "compact" ? "compact" : "comfortable",
            singleKeys: storageGet(SINGLE_KEYS_KEY, "1") !== "0",
            focusIndex: 0,
            focusCol: -1,
            scrollTop: 0,
            viewportHeight: 600,
            customFrom: "",
            customTo: "",
            linkTruncated: false,
            detailSort: "date",
            editing: null, // {id, col, value}
            exportEstimate: null,
        });
        this.initialUnfolded = new Set(display.unfolded || []);
        this.debounceTimer = null;
        this.searchTimer = null;

        onWillStart(() => this.load({ initial: true }));
        onMounted(() => {
            this.measure();
            this.onDocumentKeydown = (ev) => this.handleGlobalKey(ev);
            browser.addEventListener("keydown", this.onDocumentKeydown);
            this.onResize = () => this.measure();
            browser.addEventListener("resize", this.onResize);
        });
        onWillUnmount(() => {
            browser.removeEventListener("keydown", this.onDocumentKeydown);
            browser.removeEventListener("resize", this.onResize);
            browser.clearTimeout(this.debounceTimer);
            browser.clearTimeout(this.searchTimer);
            this.abortInflight();
        });
    }

    // ------------------------------------------------------------------
    // URL
    // ------------------------------------------------------------------
    initialUrlState() {
        const current = router.current || {};
        const action = this.props.action;
        const sameAction = [action.path, action.id, action.xml_id].filter(Boolean).includes(current.action);
        const source = this.props.state && Object.keys(this.props.state).length ? this.props.state : sameAction ? current : {};
        const result = {};
        for (const key of URL_KEYS) {
            if (source[key] !== undefined && source[key] !== null) {
                result[key] = source[key];
            }
        }
        return result;
    }

    pushUrl() {
        const payload = this.tree.payload;
        if (!payload) {
            return;
        }
        const options = { ...payload.options };
        if (payload.report.id !== payload.report.root_id && payload.report.variants?.length) {
            options.variant_id = payload.report.id;
        }
        if (payload.report.sections?.length) {
            options.section_id = payload.report.id;
        }
        const unfolded = [...this.tree.unfolded].filter((id) => !this.tree.nodes.get(id)?.parent);
        const { state, truncated } = optionsToState(options, {
            hideZero: this.state.hideZero,
            rounding: this.state.rounding,
            unfolded,
        });
        this.state.linkTruncated = truncated;
        this.props.updateActionState?.(state);
    }

    // ------------------------------------------------------------------
    // Server calls
    // ------------------------------------------------------------------
    abortInflight() {
        if (this.inflight) {
            const { promise, token } = this.inflight;
            this.inflight = null;
            promise.abort?.(false);
            this.orm.silent.call("account.report", "ledgerline_cancel", [token]).catch(() => {});
        }
    }

    async load({ initial = false, refresh = false } = {}) {
        this.abortInflight();
        const seq = this.sequencer.next();
        const token = randomToken();
        this.state.status = this.tree.payload ? "updating" : "computing";
        this.state.error = null;
        this.state.slow = false;
        const slowTimer = browser.setTimeout(() => {
            if (this.sequencer.isLatest(seq)) {
                this.state.slow = true;
            }
        }, SLOW_NOTICE_MS);
        const promise = this.orm.call("account.report", "ledgerline_get_report", [[this.reportId]], {
            options: this.pendingOptions,
            token,
            refresh,
        });
        this.inflight = { promise, token };
        let payload;
        try {
            payload = await promise;
        } catch (error) {
            browser.clearTimeout(slowTimer);
            if (!this.sequencer.isLatest(seq)) {
                return;
            }
            this.inflight = null;
            if (error?.name === "ConnectionAbortedError") {
                return;
            }
            this.state.status = this.tree.payload ? "error" : "error";
            this.state.error = error?.data?.message || error?.message || _t("The server did not answer.");
            if (initial) {
                return;
            }
            throw error;
        }
        browser.clearTimeout(slowTimer);
        if (!this.sequencer.isLatest(seq)) {
            return; // stale result (BR-OP-05)
        }
        this.inflight = null;
        if (payload.cancelled) {
            this.state.status = "cancelled";
            this.state.notApplied = true;
            if (payload.reason === "timeout") {
                this.state.error = _t(
                    "The server did not answer (timeout after 120 s). Your previous figures are still shown."
                );
            }
            return;
        }
        const keep = initial ? this.initialUnfolded : new Set(this.tree.unfolded);
        this.tree.setPayload(payload, keep);
        this.pendingOptions = this.optionsFromPayload(payload);
        this.state.status = "ready";
        this.state.notApplied = false;
        this.state.cacheState = payload.cache_state;
        this.state.computedAt = payload.computed_at;
        this.state.ignored = payload.ignored_options || [];
        this.state.searching = false;
        this.state.focusIndex = Math.min(this.state.focusIndex, Math.max(this.flatRows.length - 1, 0));
        this.bump();
        this.pushUrl();
        const toLoad = [...this.tree.unfolded].filter((id) => this.tree.hasDetails(id));
        if (toLoad.length) {
            this.loadFirstPages(toLoad);
        }
        if (payload.cache_state === "stale") {
            // figures shown with "may be outdated" while recomputing (BR-CA-03)
            this.load({ refresh: true });
        }
    }

    optionsFromPayload(payload) {
        const options = { ...payload.options };
        delete options.report_id;
        delete options.root_report_id;
        delete options.company_ids;
        if (payload.report.variants?.length) {
            options.variant_id = payload.report.id;
        }
        if (payload.report.sections?.length) {
            options.section_id = payload.report.id;
        }
        return options;
    }

    /**
     * Change of a data option. Choices made in a menu or with a button apply at
     * once (the request in flight is cancelled, BR-OP-05); values typed by hand
     * pass ``{ debounce: true }`` and are grouped for 500 ms.
     */
    setOption(patch, { debounce = false } = {}) {
        this.pendingOptions = { ...this.pendingOptions, ...patch };
        this.state.status = this.tree.payload ? "updating" : "computing";
        browser.clearTimeout(this.debounceTimer);
        const run = () => this.load().catch(() => {});
        if (debounce) {
            this.debounceTimer = browser.setTimeout(run, DATA_DEBOUNCE_MS);
        } else {
            run();
        }
    }

    refresh() {
        browser.clearTimeout(this.debounceTimer);
        return this.load({ refresh: true }).catch(() => {});
    }

    cancel() {
        if (!this.inflight) {
            return false;
        }
        browser.clearTimeout(this.debounceTimer);
        this.abortInflight();
        this.sequencer.next();
        this.state.status = this.tree.payload ? "cancelled" : "cancelled";
        this.state.notApplied = true;
        return true;
    }

    async loadPage(groupId, direction, pageIndex) {
        const group = this.tree.group(groupId);
        if (group.loading) {
            return;
        }
        const node = this.tree.nodes.get(groupId);
        let cursor = null;
        if (direction === "first") {
            cursor = node.group.cursor_first;
        } else if (direction === "last") {
            cursor = node.group.cursor_last;
        } else if (direction === "next") {
            cursor = group.pages[pageIndex]?.cursorNext;
        } else if (direction === "prev") {
            cursor = group.pages[pageIndex]?.cursorPrev;
        }
        group.loading = direction;
        this.bump();
        const payloadSeq = this.sequencer.current;
        try {
            const page = await this.orm.call("account.report", "ledgerline_get_page", [[this.reportId]], {
                options: this.pendingOptions,
                line_id: groupId,
                cursor,
                direction,
                limit: this.tree.payload.report.load_more_limit,
                sort: this.state.detailSort,
            });
            if (payloadSeq !== this.sequencer.current || this.tree.nodes.get(groupId) !== node) {
                return; // the report was recomputed meanwhile
            }
            if (!page.cancelled) {
                this.tree.addPage(groupId, page, direction, pageIndex);
            }
        } catch (error) {
            group.error = true;
            throw error;
        } finally {
            group.loading = false;
            this.bump();
        }
    }

    async loadFirstPages(ids) {
        if (this.state.detailSort !== "date") {
            // windowed first pages are in date order only
            await Promise.all(ids.map((id) => this.loadPage(id, "first").catch(() => {})));
            return;
        }
        const groups = ids.map((id) => ({ line_id: id, cursor: this.tree.nodes.get(id)?.group?.cursor_first }));
        for (const id of ids) {
            this.tree.group(id).loading = "first";
        }
        this.bump();
        const payloadSeq = this.sequencer.current;
        try {
            const pages = await this.orm.call(
                "account.report",
                "ledgerline_get_group_summaries",
                [[this.reportId]],
                { options: this.pendingOptions, line_ids: groups, limit: this.tree.payload.report.load_more_limit }
            );
            if (payloadSeq !== this.sequencer.current || pages.cancelled) {
                return;
            }
            for (const [id, page] of Object.entries(pages)) {
                if (this.tree.nodes.has(id)) {
                    this.tree.addPage(id, page, "first");
                }
            }
        } finally {
            for (const id of ids) {
                this.tree.group(id).loading = false;
            }
            this.bump();
        }
    }

    bump() {
        this.state.version++;
    }

    // ------------------------------------------------------------------
    // Derived data
    // ------------------------------------------------------------------
    get payload() {
        void this.state.version;
        return this.tree.payload;
    }

    get report() {
        return this.payload?.report || {};
    }

    get filters() {
        return this.report.filters || {};
    }

    get columns() {
        void this.state.version;
        return this.tree.columns;
    }

    get visibleColumns() {
        return this.columns.map((col, index) => ({ col, index }));
    }

    get columnGroups() {
        const groups = [];
        for (const { col, index } of this.visibleColumns) {
            const last = groups.at(-1);
            if (last && last.key === col.group_key) {
                last.span++;
            } else {
                groups.push({ key: col.group_key, label: col.group_label, span: 1, first: index });
            }
        }
        return groups;
    }

    get showGroupHeader() {
        return this.columnGroups.length > 1;
    }

    get growthIndexes() {
        // % column when exactly 2 periods and growth enabled (BR-CP-02)
        const groups = this.payload?.column_groups || [];
        if (groups.length !== 2 || !this.filters.growth_comparison) {
            return null;
        }
        const numeric = this.columns.filter((c) => c.group_key === groups[0].key && c.figure_type === "monetary");
        if (numeric.length !== 1) {
            return null;
        }
        const current = this.columns.indexOf(numeric[0]);
        const previous = this.columns.findIndex(
            (c) => c.group_key === groups[1].key && c.expression_label === numeric[0].expression_label
        );
        return previous >= 0 ? { current, previous } : null;
    }

    get flatRows() {
        // memoised: the grid, the sticky header, ARIA counts and the footer all read
        // it during one render; rebuild only when the tree or a display filter changes
        const version = this.state.version;
        const needle = this.state.clientFilter.trim().toLowerCase();
        const hideZero = this.state.hideZero;
        const memo = this._flatMemo;
        if (memo && memo.version === version && memo.needle === needle && memo.hideZero === hideZero) {
            return memo.rows;
        }
        const clientSearch = needle && this.report.search_mode !== "server";
        const rows = this.tree.flatten({
            lineFilter: clientSearch ? (line) => (line.name || "").toLowerCase().includes(needle) : undefined,
            hideLine: hideZero
                ? (line) => line.kind !== "total" && line.v.every((v) => typeof v !== "number" || Math.abs(v) < 1e-9)
                : undefined,
        });
        this._flatMemo = { version, needle, hideZero, rows };
        return rows;
    }

    get rowHeight() {
        return ROW_HEIGHT[this.state.density];
    }

    get windowRows() {
        const rows = this.flatRows;
        const height = this.rowHeight;
        const start = Math.max(0, Math.floor(this.state.scrollTop / height) - BUFFER_ROWS);
        const visible = Math.ceil(this.state.viewportHeight / height) + 2 * BUFFER_ROWS;
        const end = Math.min(rows.length, start + visible);
        return {
            top: start * height,
            bottom: (rows.length - end) * height,
            rows: rows.slice(start, end).map((row, offset) => ({ row, index: start + offset })),
            total: rows.length,
        };
    }

    get stickyGroup() {
        // group whose detail rows are under the header: shown as a sticky bar
        const rows = this.flatRows;
        const firstVisible = Math.floor(this.state.scrollTop / this.rowHeight);
        const row = rows[firstVisible];
        if (!row || !row.groupId || row.type === "line") {
            return null;
        }
        const node = this.tree.nodes.get(row.groupId);
        return node ? { node, row } : null;
    }

    get currencyId() {
        return this.report.currency_id;
    }

    get metaLine() {
        const parts = [];
        const report = this.report;
        if (report.company_names?.length) {
            parts.push(report.company_names.join(", "));
        }
        const currency = this.currencyName;
        if (this.state.rounding === "k") {
            parts.push(_t("Amounts in thousands of %s", currency));
        } else if (this.state.rounding === "m") {
            parts.push(_t("Amounts in millions of %s", currency));
        } else {
            parts.push(_t("Amounts in %s", currency));
        }
        parts.push(this.payload?.options?.include_draft ? _t("Includes draft entries") : _t("Posted entries only"));
        if (this.payload?.options?.search) {
            parts.push(_t('Filtered by search: "%s"', this.payload.options.search));
        }
        const accounts = (this.payload?.lines || []).filter((l) => l.kind === "account").length;
        if (accounts) {
            parts.push(_t("%s accounts", accounts));
        }
        return parts.join(" · ");
    }

    get currencyName() {
        return this.report.currency_name || "";
    }

    get periodLabel() {
        const period = this.payload?.options?.period;
        if (!period) {
            return _t("Period");
        }
        const from = formatDate(deserializeDate(period.date_from));
        const to = formatDate(deserializeDate(period.date_to));
        return period.mode === "single" ? _t("As of %s", to) : `${from} – ${to}`;
    }

    get periodPresets() {
        const single = this.payload?.options?.period?.mode === "single";
        if (single) {
            return [
                ["today", _t("Today")],
                ["previous_month", _t("End of last month")],
                ["previous_quarter", _t("End of last quarter")],
                ["previous_year", _t("End of last fiscal year")],
            ];
        }
        return [
            ["this_month", _t("This month")],
            ["this_quarter", _t("This quarter")],
            ["this_year", _t("This fiscal year")],
            ["previous_month", _t("Last month")],
            ["previous_quarter", _t("Last quarter")],
            ["previous_year", _t("Last fiscal year")],
        ];
    }

    get comparisonLabel() {
        const cmp = this.payload?.options?.comparison || {};
        if (!cmp.mode || cmp.mode === "none") {
            return _t("Compare: none");
        }
        const label = cmp.mode === "last_year" ? _t("same period last year") : _t("previous period");
        return cmp.count > 1 ? _t("Compare: %(label)s × %(count)s", { label, count: cmp.count }) : _t("Compare: %s", label);
    }

    get journalsLabel() {
        const ids = this.payload?.options?.journal_ids || [];
        return ids.length ? _t("Journals: %s selected", ids.length) : _t("Journals: All");
    }

    get statusInfo() {
        const s = this.state;
        const time = s.computedAt ? formatDate(deserializeDate(s.computedAt.slice(0, 10))) : "";
        const clock = s.computedAt ? this.formatClock(s.computedAt) : "";
        if (s.status === "computing") {
            return { cls: "computing", text: s.slow ? _t("Still computing — large period") : _t("Computing…"), cancel: true };
        }
        if (s.status === "updating") {
            return { cls: "computing", text: _t("Updating…"), cancel: true };
        }
        if (s.status === "cancelled") {
            return { cls: "cancelled", text: _t("Cancelled · figures from %s", clock), again: true };
        }
        if (s.status === "error") {
            return { cls: "error", text: _t("Not computed") };
        }
        if (s.cacheState === "stale") {
            return { cls: "stale", text: _t("Figures may be outdated — refreshing…"), title: time };
        }
        return { cls: "fresh", text: _t("Up to date · computed %s", clock), title: time };
    }

    formatClock(datetimeString) {
        // server datetimes are UTC "YYYY-MM-DD HH:MM:SS"
        const date = new Date(datetimeString.replace(" ", "T") + "Z");
        return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    }

    get ignoredMessage() {
        const ignored = this.state.ignored;
        if (!ignored?.length) {
            return "";
        }
        return _t("Some filters from the link were ignored: %s.", ignored.join(", "));
    }

    // ------------------------------------------------------------------
    // Formatting
    // ------------------------------------------------------------------
    formatValue(value, column, extra = {}) {
        if (value === null || value === undefined || value === "") {
            return "";
        }
        const type = extra.figureType || column.figure_type;
        if (type === "date") {
            return formatDate(deserializeDate(value));
        }
        if (typeof value !== "number") {
            return String(value);
        }
        if (column.blank_if_zero && Math.abs(value) < 1e-9) {
            return "";
        }
        if (type === "integer") {
            return formatFloat(value, { digits: [69, 0] });
        }
        if (type === "percentage") {
            return `${formatFloat(value * 100, { digits: [69, 1] })}%`;
        }
        if (type === "float") {
            return formatFloat(value, { digits: [69, 2] });
        }
        if (extra.currencyId) {
            return formatCurrency(value, extra.currencyId);
        }
        if (this.state.rounding === "k") {
            return formatFloat(value / 1000, { digits: [69, 0] });
        }
        if (this.state.rounding === "m") {
            return formatFloat(value / 1000000, { digits: [69, 1] });
        }
        return formatCurrency(value, this.currencyId, { noSymbol: true });
    }

    exactValue(value) {
        return typeof value === "number" && this.state.rounding !== "u"
            ? _t("Exact: %s", formatCurrency(value, this.currencyId, { noSymbol: true }))
            : "";
    }

    cellText(entry, column, index) {
        if (entry.type === "detail") {
            const row = entry.row;
            if (column.expression_label === "balance") {
                return row.rb === null || row.rb === undefined ? "—" : this.formatValue(row.rb, column);
            }
            if (column.expression_label === "amount_currency") {
                return this.formatValue(row.v[index], column, { currencyId: row.m?.currency_id });
            }
            return this.formatValue(row.v[index], column);
        }
        if (entry.type === "initial") {
            const initial = entry.node.group.initial || 0;
            const label = column.expression_label;
            if (label === "debit") {
                return initial > 0 ? this.formatValue(initial, column) : "";
            }
            if (label === "credit") {
                return initial < 0 ? this.formatValue(-initial, column) : "";
            }
            if (label === "balance") {
                return this.formatValue(initial, column);
            }
            return "";
        }
        return this.formatValue(entry.node.v[index], column, { figureType: entry.node.ft?.[index] });
    }

    cellFlags(entry, index) {
        if (entry.type !== "line") {
            return null;
        }
        const flags = entry.node.fl?.[index];
        if (!flags?.length) {
            return null;
        }
        const texts = flags.map(([flag, detail]) => {
            switch (flag) {
                case "not_supported":
                    return _t("Not supported by this version: %s. Other lines are computed normally.", detail || "");
                case "circular_reference":
                    return _t("Formula error: circular reference");
                case "division_by_zero":
                    return _t("Formula error: division by zero (shown as 0)");
                default:
                    return _t("Formula error: %s", detail || "");
            }
        });
        const blocking = flags.some(([flag]) => flag !== "division_by_zero");
        return { text: texts.join("\n"), blocking };
    }

    isAuditable(entry, index) {
        return entry.type === "line" && Boolean(entry.node.audit?.[index]) && typeof entry.node.v[index] === "number";
    }

    highlight(text) {
        // returns [{text, mark}] segments for <mark> rendering
        const needle = (this.payload?.options?.search || this.state.clientFilter || "").trim();
        if (!needle || !text) {
            return [{ text: text || "", mark: false }];
        }
        const lower = String(text).toLowerCase();
        const n = needle.toLowerCase();
        const parts = [];
        let pos = 0;
        let found = lower.indexOf(n, pos);
        while (found >= 0) {
            if (found > pos) {
                parts.push({ text: text.slice(pos, found), mark: false });
            }
            parts.push({ text: text.slice(found, found + n.length), mark: true });
            pos = found + n.length;
            found = lower.indexOf(n, pos);
        }
        if (pos < text.length) {
            parts.push({ text: text.slice(pos), mark: false });
        }
        return parts;
    }

    growthCell(entry) {
        const g = this.growthIndexes;
        if (!g || entry.type !== "line") {
            return null;
        }
        return growth(entry.node.v[g.current], entry.node.v[g.previous]);
    }

    groupProgress(node) {
        const loaded = this.tree.loadedCount(node.id);
        const total = node.group?.count || 0;
        return {
            loaded,
            total,
            text: _t("Loaded %(loaded)s of %(total)s lines", {
                loaded: formatFloat(loaded, { digits: [69, 0] }),
                total: formatFloat(total, { digits: [69, 0] }),
            }),
            percent: total ? Math.min(100, Math.round((loaded / total) * 100)) : 100,
        };
    }

    loaderText(entry) {
        const loaded = this.tree.loadedCount(entry.groupId);
        const limit = this.report.load_more_limit || 80;
        return _t("Loading lines %(from)s–%(to)s…", { from: loaded + 1, to: loaded + limit });
    }

    gapText(entry) {
        return _t("… %s lines not loaded", formatFloat(entry.missing, { digits: [69, 0] }));
    }

    // ------------------------------------------------------------------
    // Events: options
    // ------------------------------------------------------------------
    selectPreset(preset) {
        this.setOption({ period: { preset } });
    }

    applyCustomPeriod() {
        const single = this.payload?.options?.period?.mode === "single";
        const to = this.state.customTo || this.payload?.options?.period?.date_to;
        const from = this.state.customFrom || this.payload?.options?.period?.date_from;
        if (!to || (!single && !from)) {
            return;
        }
        this.setOption({ period: { preset: "custom", date_from: from, date_to: to } });
    }

    selectComparison(mode, count) {
        const current = this.payload?.options?.comparison || {};
        this.setOption({ comparison: { mode, count: count || current.count || 1 } });
    }

    /** "Number of periods": applied when the value is committed (Enter or leaving the field), no delay. */
    onComparisonCountChange(ev) {
        const count = Math.max(1, Math.min(12, parseInt(ev.target.value, 10) || 1));
        const current = this.payload?.options?.comparison || {};
        if (current.mode && current.mode !== "none" && current.count === count) {
            return;
        }
        const mode = !current.mode || current.mode === "none" ? "previous" : current.mode;
        this.setOption({ comparison: { mode, count } });
    }

    onComparisonCountKeydown(ev) {
        if (ev.key === "Enter") {
            ev.preventDefault();
            this.onComparisonCountChange(ev);
        }
    }

    toggleOption(name) {
        const current = Boolean(this.payload?.options?.[name]);
        this.setOption({ [name]: !current });
    }

    get journals() {
        return this.journalChoices || [];
    }

    async onJournalsOpened() {
        if (!this.journalChoices) {
            this.journalChoices = await this.orm.searchRead(
                "account.journal",
                [],
                ["id", "name", "type", "code"],
                { order: "type, sequence, id" }
            );
            this.bump();
        }
    }

    toggleJournal(id) {
        const ids = new Set(this.pendingOptions.journal_ids || this.payload?.options?.journal_ids || []);
        if (ids.has(id)) {
            ids.delete(id);
        } else {
            ids.add(id);
        }
        this.setOption({ journal_ids: [...ids] });
    }

    isJournalSelected(id) {
        return (this.pendingOptions.journal_ids || []).includes(id);
    }

    clearJournals() {
        this.setOption({ journal_ids: [] });
    }

    resetOptions() {
        this.pendingOptions = {};
        this.state.hideZero = false;
        this.state.rounding = "u";
        this.state.searchInput = "";
        this.state.clientFilter = "";
        this.tree.unfolded = new Set();
        this.setOption({});
    }

    get isModified() {
        const o = this.payload?.options || {};
        const defaultPreset = this.report.default_preset;
        return Boolean(
            (o.period && o.period.preset !== defaultPreset) ||
                (o.comparison && o.comparison.mode !== "none") ||
                o.journal_ids?.length ||
                o.partner_ids?.length ||
                o.include_draft ||
                o.unreconciled_only ||
                this.state.hideZero ||
                this.state.rounding !== "u"
        );
    }

    // display options: 0 server call (BR-OP-04)
    setHideZero(value) {
        this.state.hideZero = value;
        this.pushUrl();
    }

    setRounding(value) {
        this.state.rounding = value;
        this.pushUrl();
    }

    setDensity(value) {
        this.state.density = value;
        storageSet(DENSITY_KEY, value);
        this.measure();
    }

    toggleSingleKeys() {
        this.state.singleKeys = !this.state.singleKeys;
        storageSet(SINGLE_KEYS_KEY, this.state.singleKeys ? "1" : "0");
    }

    unfoldAll() {
        const ids = [];
        for (const [id, node] of this.tree.nodes) {
            if (node.foldable && !this.tree.unfolded.has(id)) {
                this.tree.unfolded.add(id);
                if (this.tree.hasDetails(id) && !this.tree.group(id).pages.length) {
                    ids.push(id);
                }
            }
        }
        this.bump();
        this.pushUrl();
        // only the groups in view get their first page now (lazy unfold-all, ADR-T15);
        // the others load when scrolled to.
        this.loadVisibleLoaders();
    }

    foldAll() {
        this.tree.unfolded = new Set();
        this.bump();
        this.pushUrl();
    }

    // ------------------------------------------------------------------
    // Events: search
    // ------------------------------------------------------------------
    onSearchInput(ev) {
        const value = ev.target.value;
        this.state.searchInput = value;
        this.state.clientFilter = value; // instant filter on loaded lines
        browser.clearTimeout(this.searchTimer);
        if (this.report.search_mode === "server") {
            this.state.searching = true;
            this.searchTimer = browser.setTimeout(() => {
                this.setOption({ search: value.trim() });
            }, SEARCH_DEBOUNCE_MS);
        }
    }

    clearSearch() {
        this.state.searchInput = "";
        this.state.clientFilter = "";
        browser.clearTimeout(this.searchTimer);
        if (this.payload?.options?.search) {
            this.setOption({ search: "" });
        }
    }

    onSearchKeydown(ev) {
        if (ev.key === "Escape") {
            ev.preventDefault();
            ev.stopPropagation();
            if (this.state.searchInput) {
                this.clearSearch();
            } else {
                this.focusGrid();
            }
        } else if (ev.key === "Enter") {
            browser.clearTimeout(this.searchTimer);
            if (this.report.search_mode === "server") {
                this.setOption({ search: this.state.searchInput.trim() });
            }
        } else if (ev.key === "ArrowDown") {
            ev.preventDefault();
            this.focusGrid();
        }
    }

    get searchSummary() {
        const search = this.payload?.search;
        if (!search || !this.payload?.options?.search) {
            return "";
        }
        return _t(
            "%(lines)s matching lines in %(groups)s accounts · searched every journal item of the period.",
            {
                lines: formatFloat(search.matched_lines, { digits: [69, 0] }),
                groups: formatFloat(search.matched_groups, { digits: [69, 0] }),
            }
        );
    }

    get footerCount() {
        return _t("%(lines)s lines · %(unfolded)s unfolded", {
            lines: this.flatRows.length,
            unfolded: this.tree.unfolded.size,
        });
    }

    get noMatchText() {
        return _t('No lines match "%(search)s" in %(period)s', {
            search: this.payload?.options?.search || "",
            period: this.periodLabel,
        });
    }

    get noDataText() {
        return _t("No posted journal items in %s.", this.periodLabel);
    }

    get isEmpty() {
        return this.state.status === "ready" && this.flatRows.length <= 1;
    }

    // ------------------------------------------------------------------
    // Grid: scrolling, virtualisation, folding
    // ------------------------------------------------------------------
    measure() {
        const el = this.gridRef();
        if (el) {
            this.state.viewportHeight = el.clientHeight || 600;
        }
    }

    onScroll(ev) {
        this.state.scrollTop = ev.target.scrollTop;
        this.loadVisibleLoaders();
    }

    loadVisibleLoaders() {
        const { rows } = this.windowRows;
        const firstLoads = [];
        for (const { row } of rows) {
            if ((row.type === "gap" && row.auto) || row.type === "gapfill") {
                const group = this.tree.group(row.groupId);
                if (!group.loading && group.pages[row.pageIndex]) {
                    this.loadPage(row.groupId, "prev", row.pageIndex).catch(() => {});
                }
                continue;
            }
            if (row.type !== "loader") {
                continue;
            }
            const group = this.tree.group(row.groupId);
            if (group.loading || group.error) {
                continue;
            }
            if (row.direction === "first") {
                firstLoads.push(row.groupId);
            } else {
                this.loadPage(row.groupId, "next", row.pageIndex).catch(() => {});
            }
        }
        if (firstLoads.length === 1) {
            this.loadPage(firstLoads[0], "first").catch(() => {});
        } else if (firstLoads.length > 1) {
            this.loadFirstPages(firstLoads).catch(() => {});
        }
    }

    toggleLine(id) {
        const node = this.tree.nodes.get(id);
        if (!node?.foldable) {
            return;
        }
        if (this.tree.unfolded.has(id)) {
            this.tree.unfolded.delete(id);
        } else {
            this.tree.unfolded.add(id);
            if (this.tree.hasDetails(id) && !this.tree.group(id).pages.length) {
                this.loadPage(id, "first").catch(() => {});
            }
        }
        this.bump();
        this.pushUrl();
    }

    unfoldChildren(id) {
        const stack = [id];
        while (stack.length) {
            const current = stack.pop();
            if (this.tree.isFoldable(current)) {
                this.tree.unfolded.add(current);
            }
            stack.push(...(this.tree.children.get(current) || []));
        }
        this.bump();
        this.pushUrl();
        this.loadVisibleLoaders();
    }

    onGapClick(entry) {
        const group = this.tree.group(entry.groupId);
        if (entry.pageIndex > 0) {
            this.loadPage(entry.groupId, "next", entry.pageIndex - 1).catch(() => {});
        } else if (group.pages[entry.pageIndex]) {
            this.loadPage(entry.groupId, "prev", entry.pageIndex).catch(() => {});
        }
    }

    async goGroupEdge(groupId, edge) {
        const node = this.tree.nodes.get(groupId);
        if (!node) {
            return;
        }
        if (edge === "last") {
            const last = this.tree.group(groupId).pages.at(-1);
            if (!last || last.hasNext) {
                await this.loadPage(groupId, "last");
            }
        } else {
            const first = this.tree.group(groupId).pages[0];
            if (!first || first.hasPrev) {
                await this.loadPage(groupId, "first");
            }
        }
        const rows = this.flatRows;
        let index;
        if (edge === "last") {
            index = rows.findLastIndex((r) => r.groupId === groupId && r.type === "detail");
        } else {
            index = rows.findIndex((r) => r.groupId === groupId && r.type !== "line");
        }
        if (index >= 0) {
            this.setFocus(index);
        }
    }

    onRowClick(entry, index) {
        this.state.focusIndex = index;
        if (entry.type === "line" && entry.node.foldable) {
            this.toggleLine(entry.id);
        } else if (entry.type === "gap") {
            this.onGapClick(entry);
        }
    }

    onCellClick(ev, entry, index, colIndex) {
        if (this.isExplainable(entry, colIndex)) {
            ev.stopPropagation();
            this.state.focusIndex = index;
            this.state.focusCol = colIndex;
            this.explain(entry, colIndex);
            return;
        }
        if (this.isAuditable(entry, colIndex)) {
            ev.stopPropagation();
            this.state.focusIndex = index;
            this.state.focusCol = colIndex;
            this.audit(entry, colIndex, ev.ctrlKey || ev.metaKey);
        }
    }

    async audit(entry, colIndex, newWindow = false) {
        const column = this.columns[colIndex];
        const action = await this.orm.call("account.report", "ledgerline_audit", [[this.reportId]], {
            options: this.pendingOptions,
            line_id: entry.id,
            column_key: column.key,
        });
        return this.actionService.doAction(action, { newWindow });
    }

    isExplainable(entry, index) {
        return entry.type === "line" && Boolean(entry.node.explain?.[index]);
    }

    isEditable(entry, index) {
        return entry.type === "line" && this.report.can_edit_external && Boolean(entry.node.edit?.[index]);
    }

    async explain(entry, colIndex) {
        const column = this.columns[colIndex];
        const data = await this.orm.call("account.report", "ledgerline_explain", [[this.reportId]], {
            options: this.pendingOptions,
            line_id: entry.id,
            column_key: column.key,
        });
        this.dialog.add(ExplainDialog, {
            data,
            periodLabel: column.group_label,
            format: (value) => this.formatValue(value, column),
            onAudit: (lineId) => this.audit({ id: lineId }, colIndex),
        });
    }

    startEdit(entry, colIndex) {
        const value = entry.node.v[colIndex];
        this.state.editing = { id: entry.id, col: colIndex, value: value ?? "" };
        browser.setTimeout(() => browser.document.querySelector(".o_ll_edit")?.select(), 0);
    }

    allLinesText(node) {
        const index = this.columns.findIndex((c) => c.expression_label === "balance");
        if (index < 0 || !node.all_v) {
            return "";
        }
        return _t("all lines: %s", this.formatValue(node.all_v[index], this.columns[index]));
    }

    async saveEdit(value) {
        const editing = this.state.editing;
        if (!editing) {
            return;
        }
        this.state.editing = null;
        await this.orm.call("account.report", "ledgerline_set_external_value", [[this.reportId]], {
            options: this.pendingOptions,
            line_id: editing.id,
            column_key: this.columns[editing.col].key,
            value,
        });
        await this.refresh();
        this.focusGrid();
    }

    onEditKeydown(ev) {
        ev.stopPropagation();
        if (ev.key === "Enter") {
            ev.preventDefault();
            this.saveEdit(ev.target.value);
        } else if (ev.key === "Escape") {
            ev.preventDefault();
            this.state.editing = null;
            this.focusGrid();
        }
    }

    async runLineAction(entry, key) {
        const action = await this.orm.call("account.report", "ledgerline_line_action", [[this.reportId]], {
            options: this.pendingOptions,
            line_id: entry.id,
            key,
        });
        if (action) {
            await this.actionService.doAction(action);
        }
    }

    // detail lines sorted by amount (BR-PG-07); group lines are sorted client side
    toggleDetailSort(column) {
        const label = column.expression_label;
        if (!["debit", "credit"].includes(label) || !this.hasDetailGroups) {
            return;
        }
        const wanted = label === "debit" ? "balance_desc" : "balance_asc";
        this.state.detailSort = this.state.detailSort === wanted ? "date" : wanted;
        const ids = [...this.tree.unfolded].filter((id) => this.tree.hasDetails(id));
        for (const id of ids) {
            this.tree.clearPages(id);
        }
        this.bump();
        if (ids.length) {
            this.loadFirstPages(ids);
        }
    }

    get hasDetailGroups() {
        return (this.payload?.lines || []).some((l) => l.group);
    }

    sortIndicator(column) {
        if (this.state.detailSort === "balance_desc" && column.expression_label === "debit") {
            return "↓";
        }
        if (this.state.detailSort === "balance_asc" && column.expression_label === "credit") {
            return "↓";
        }
        return "";
    }

    // ------------------------------------------------------------------
    // Handler options (aging, bank journal...)
    // ------------------------------------------------------------------
    get extraChoices() {
        const choices = this.report.option_choices || {};
        const current = this.payload?.options?.extra || {};
        return Object.entries(choices).map(([key, values]) => ({
            key,
            values,
            current: current[key],
            label: (values.find((v) => v[0] === current[key]) || [null, ""])[1],
        }));
    }

    selectExtra(key, value) {
        const extra = { ...(this.payload?.options?.extra || {}), [key]: value };
        this.setOption({ extra });
    }

    // ------------------------------------------------------------------
    // Export (BR-EX-01..03, S-01d, S-18)
    // ------------------------------------------------------------------
    get exportDisplay() {
        return {
            unfolded: [...this.tree.unfolded],
            hide_zero: this.state.hideZero,
            rounding: this.state.rounding,
        };
    }

    get exportRows() {
        // same estimate as the server (BR-EX-01): visible lines + journal items of unfolded groups
        let rows = 0;
        for (const entry of this.tree.flatten({
            hideLine: this.state.hideZero
                ? (line) => line.kind !== "total" && line.v.every((v) => typeof v !== "number" || Math.abs(v) < 1e-9)
                : undefined,
        })) {
            if (entry.type === "line") {
                rows += 1;
                const group = entry.node.group;
                if (group && group.count && this.tree.unfolded.has(entry.id)) {
                    rows += group.count + (group.initial !== null && group.initial !== undefined ? 1 : 0);
                }
            }
        }
        return rows;
    }

    get exportInfo() {
        const rows = this.exportRows;
        const report = this.report;
        const background = rows > (report.export_threshold || 5000);
        const pdfAllowed = rows <= (report.pdf_max_rows || 10000);
        return {
            rows,
            title: _t("Export with current options · about %s rows", formatFloat(rows, { digits: [69, 0] })),
            mode: background ? _t("Runs in background") : _t("Instant download"),
            pdfAllowed,
            pdfText: pdfAllowed
                ? background ? _t("Runs in background") : _t("Instant download")
                : _t("Too large — max %s rows", formatFloat(report.pdf_max_rows || 10000, { digits: [69, 0] })),
        };
    }

    async runExport(format) {
        const result = await this.orm.call("account.report", "ledgerline_export", [[this.reportId]], {
            options: this.pendingOptions,
            file_format: format,
            display: this.exportDisplay,
        });
        if (result.mode === "instant") {
            await this.actionService.doAction(result.action);
        } else if (result.mode === "background") {
            this.notification.add(
                _t("Export started — %(name)s · about %(rows)s rows. Keep working — we will notify you when the file is ready.", {
                    name: result.name,
                    rows: formatFloat(result.rows, { digits: [69, 0] }),
                }),
                {
                    type: "info",
                    buttons: [{ name: _t("View in My Exports"), onClick: () => this.openMyExports() }],
                }
            );
        } else if (result.mode === "too_large_for_pdf") {
            this.dialog.add(PdfTooLongDialog, {
                rows: result.rows,
                max: result.pdf_max_rows,
                onExport: (fmt) => this.runExport(fmt),
            });
        }
    }

    openMyExports() {
        return this.actionService.doAction("ledgerline_reports.ledgerline_export_job_action");
    }

    openMove(row, newWindow = false) {
        if (!row?.m?.move_id) {
            return;
        }
        return this.actionService.doAction(
            {
                type: "ir.actions.act_window",
                res_model: "account.move",
                res_id: row.m.move_id,
                views: [[false, "form"]],
                target: "current",
            },
            { newWindow }
        );
    }

    async runHeaderAction(key) {
        const action = await this.orm.call("account.report", "ledgerline_header_action", [[this.reportId]], {
            options: this.pendingOptions,
            key,
        });
        if (action) {
            await this.actionService.doAction(action, { onClose: () => this.refresh() });
        }
    }

    async copyLink() {
        try {
            await browser.navigator.clipboard.writeText(browser.location.href);
            this.notification.add(
                _t("Link copied. People who open it see the same options, within their own access rights."),
                { type: "success" }
            );
            if (this.state.linkTruncated) {
                this.notification.add(_t("Unfolded lines were not saved in the link."), { type: "warning" });
            }
        } catch {
            this.notification.add(_t("The link could not be copied. Copy it from the address bar."), {
                type: "warning",
            });
        }
    }

    openShortcuts() {
        this.dialog.add(ShortcutsDialog, {
            singleKeys: this.state.singleKeys,
            toggleSingleKeys: () => this.toggleSingleKeys(),
        });
    }

    // ------------------------------------------------------------------
    // Keyboard (BR-AX-01, UX §5.1.11)
    // ------------------------------------------------------------------
    focusGrid() {
        const el = this.gridRef();
        el?.focus();
    }

    setFocus(index) {
        const rows = this.flatRows;
        if (!rows.length) {
            return;
        }
        index = Math.max(0, Math.min(rows.length - 1, index));
        this.state.focusIndex = index;
        const el = this.gridRef();
        if (el) {
            const height = this.rowHeight;
            const headerOffset = this.headerHeight + height; // header + sticky group bar
            const top = index * height;
            if (top < el.scrollTop) {
                el.scrollTop = Math.max(0, top - height);
            } else if (top + height + headerOffset > el.scrollTop + el.clientHeight) {
                el.scrollTop = top + height + headerOffset - el.clientHeight;
            }
            this.state.scrollTop = el.scrollTop;
            this.loadVisibleLoaders();
        }
    }

    get headerHeight() {
        return this.showGroupHeader ? 2 * this.rowHeight : this.rowHeight;
    }

    get focusedEntry() {
        return this.flatRows[this.state.focusIndex];
    }

    onGridKeydown(ev) {
        const rows = this.flatRows;
        const entry = rows[this.state.focusIndex];
        const pageRows = Math.max(1, Math.floor(this.state.viewportHeight / this.rowHeight) - 2);
        const key = ev.key;
        let handled = true;
        if (key === "ArrowDown") {
            this.setFocus(this.state.focusIndex + 1);
        } else if (key === "ArrowUp") {
            this.setFocus(this.state.focusIndex - 1);
        } else if (key === "PageDown") {
            this.setFocus(this.state.focusIndex + pageRows);
        } else if (key === "PageUp") {
            this.setFocus(this.state.focusIndex - pageRows);
        } else if (key === "Home" && (ev.ctrlKey || ev.metaKey)) {
            this.setFocus(0);
        } else if (key === "End" && (ev.ctrlKey || ev.metaKey)) {
            this.setFocus(rows.length - 1);
        } else if ((key === "Home" || key === "End") && entry) {
            const groupId = entry.groupId || (entry.type === "line" && this.tree.hasDetails(entry.id) ? entry.id : null);
            if (groupId) {
                this.goGroupEdge(groupId, key === "End" ? "last" : "first");
            } else {
                this.setFocus(key === "End" ? rows.length - 1 : 0);
            }
        } else if (key === "ArrowRight" && entry) {
            if (entry.type === "line" && entry.node.foldable && !this.tree.unfolded.has(entry.id)) {
                this.toggleLine(entry.id);
            } else if (entry.type === "line" && entry.node.foldable) {
                this.setFocus(this.state.focusIndex + 1);
            } else {
                this.moveCol(1);
            }
        } else if (key === "ArrowLeft" && entry) {
            if (entry.type === "line" && entry.node.foldable && this.tree.unfolded.has(entry.id)) {
                this.toggleLine(entry.id);
            } else if (this.state.focusCol >= 0 && entry.type !== "line") {
                this.moveCol(-1);
            } else {
                const parentId = entry.groupId || entry.node?.parent;
                const parentIndex = rows.findIndex((r) => r.id === parentId);
                if (parentIndex >= 0) {
                    this.setFocus(parentIndex);
                }
            }
        } else if (key === "Tab" && entry && this.columns.length) {
            // Tab / Shift+Tab move between figure cells of the row
            const moved = this.moveCol(ev.shiftKey ? -1 : 1, true);
            handled = moved;
        } else if (key === "Enter" && entry) {
            if (entry.type === "detail") {
                this.openMove(entry.row, ev.ctrlKey || ev.metaKey);
            } else if (entry.type === "gap") {
                this.onGapClick(entry);
            } else if (entry.type === "line") {
                const col = this.state.focusCol >= 0 ? this.state.focusCol : this.columns.findLastIndex((_c, i) => this.isAuditable(entry, i) || this.isExplainable(entry, i));
                if (col >= 0 && this.isEditable(entry, col)) {
                    this.startEdit(entry, col);
                } else if (col >= 0 && this.isExplainable(entry, col)) {
                    this.explain(entry, col);
                } else if (col >= 0 && this.isAuditable(entry, col)) {
                    this.audit(entry, col, ev.ctrlKey || ev.metaKey);
                } else if (entry.node.foldable) {
                    this.toggleLine(entry.id);
                }
            }
        } else if (key === "F10" && ev.shiftKey && entry?.type === "line" && entry.node.actions?.length) {
            browser.document.querySelector(`#ll-row-${this.domId(entry.id)} .o_ll_row_menu`)?.click();
        } else if (key === "*" && entry?.type === "line" && this.state.singleKeys) {
            this.unfoldChildren(entry.id);
        } else {
            handled = false;
        }
        if (handled) {
            ev.preventDefault();
            ev.stopPropagation();
        }
    }

    moveCol(delta, wrap = false) {
        const count = this.columns.length;
        let col = this.state.focusCol + delta;
        if (col >= count || col < -1) {
            if (!wrap) {
                return false;
            }
            return false; // leave the grid with Tab at the row edges
        }
        this.state.focusCol = col;
        return true;
    }

    handleGlobalKey(ev) {
        const target = ev.target;
        const inInput = target && (["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName) || target.isContentEditable);
        if (inInput || ev.ctrlKey || ev.metaKey || ev.altKey) {
            return;
        }
        if (document.querySelector(".modal.o_technical_modal, .o_dialog .modal")) {
            return;
        }
        if (ev.key === "Escape") {
            if (this.state.searchInput) {
                this.clearSearch();
                ev.preventDefault();
            } else if (this.cancel()) {
                ev.preventDefault();
            }
            return;
        }
        if (!this.state.singleKeys) {
            return;
        }
        if (ev.key === "/") {
            ev.preventDefault();
            this.searchRef()?.focus();
        } else if (ev.key === "?") {
            ev.preventDefault();
            this.openShortcuts();
        }
    }

    // ------------------------------------------------------------------
    // ARIA helpers
    // ------------------------------------------------------------------
    rowAria(entry, index) {
        const attrs = {
            "aria-rowindex": index + 2 + (this.showGroupHeader ? 1 : 0),
            "aria-level": entry.depth || 1,
            "aria-selected": index === this.state.focusIndex ? "true" : "false",
        };
        if (entry.type === "line" && entry.node.foldable) {
            attrs["aria-expanded"] = this.tree.unfolded.has(entry.id) ? "true" : "false";
        }
        return attrs;
    }

    get ariaRowCount() {
        // total known rows (virtual grid): visible rows + not yet loaded detail lines
        let total = this.flatRows.length + (this.showGroupHeader ? 2 : 1);
        for (const id of this.tree.unfolded) {
            const node = this.tree.nodes.get(id);
            if (node?.group) {
                total += Math.max(0, node.group.count - this.tree.loadedCount(id));
            }
        }
        return total;
    }

    get activeDescendant() {
        const entry = this.focusedEntry;
        return entry ? `ll-row-${this.domId(entry.id)}` : undefined;
    }

    domId(id) {
        return String(id).replace(/[^A-Za-z0-9_-]/g, "_");
    }
}

registry.category("actions").add("ledgerline_report", LedgerlineReportAction);
