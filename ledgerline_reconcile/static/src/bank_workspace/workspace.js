// Part of Ledgerline. See LICENSE file for full copyright and licensing details.
import {
    Component,
    onMounted,
    onWillStart,
    onWillUnmount,
    onWillUpdateProps,
    proxy,
    signal,
    t,
    useProps,
} from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";
import { Layout } from "@web/search/layout";
import { SearchBar } from "@web/search/search_bar/search_bar";

import { RecordPicker } from "./record_picker";
import { ShortcutsDialog } from "./shortcuts_dialog";
import {
    buildInstructions,
    groupByDate,
    hasWork,
    isTypingTarget,
    LAST_JOURNAL_KEY,
    nextOpenIndex,
    storageGet,
    storageSet,
    workFromDetail,
} from "./workspace_model";

const MODEL = "account.bank.statement.line";
const PREVIEW_DEBOUNCE_MS = 150;
const SINGLE_KEYS_KEY = "ledgerline_reconcile.single_key_shortcuts";
const STATUS_FILTERS = ["to_reconcile", "suggested", "to_review", "reconciled"];

export class BankWorkspace extends Component {
    static template = "ledgerline_reconcile.BankWorkspace";
    static components = { Layout, SearchBar, Dropdown, DropdownItem, RecordPicker };
    props = useProps({
        domain: t.array(),
        info: t.object(),
        context: t.object().optional(() => ({})),
        action: t.object().optional(() => ({})),
    });
    listRef = signal.ref();
    candidateSearchRef = signal.ref();

    setup() {
        this.orm = useService("orm");
        this.actionService = useService("action");
        this.notification = useService("notification");
        this.dialog = useService("dialog");
        this.ui = useService("ui");
        this.bus = useService("bus_service");
        this.detailCache = new Map();
        this.previewTimer = null;
        this.previewSeq = 0;
        this.loadSeq = 0;
        const info = this.props.info;
        this.currentDomain = this.props.domain;
        this.state = proxy({
            journalId: info.journal_id,
            rows: [],
            nextCursor: false,
            counts: {},
            loading: true,
            loadingMore: false,
            selectedId: null,
            detail: null,
            detailLoading: false,
            work: null,
            candidates: { rows: [], nextCursor: null, total: 0, search: "", allPartners: false, loading: false },
            focusCandidate: 0,
            preview: null,
            validating: false,
            summary: null,
            quick: null,
            live: "",
            mobileDetail: false,
            singleKeys: storageGet(SINGLE_KEYS_KEY, "1") !== "0",
        });
        onWillStart(() => Promise.all([this.loadList({ reset: true }), this.loadSummary()]));
        onWillUpdateProps((next) => {
            if (JSON.stringify(next.domain) !== JSON.stringify(this.currentDomain)) {
                this.currentDomain = next.domain;
                return this.loadList({ reset: true });
            }
        });
        onMounted(() => {
            this.onKeydown = (ev) => this.handleKey(ev);
            browser.addEventListener("keydown", this.onKeydown);
            const message = this.props.action.context?.ledgerline_notification;
            if (message) {
                this.notification.add(message, { type: "success" });
            }
        });
        this.bus.subscribe("ledgerline/automatch", (payload) => this.onAutomatchDone(payload));
        onWillUnmount(() => {
            browser.removeEventListener("keydown", this.onKeydown);
            browser.clearTimeout(this.previewTimer);
        });
    }

    // ------------------------------------------------------------------
    // Getters
    // ------------------------------------------------------------------
    get journal() {
        return this.props.info.journals.find((j) => j.id === this.state.journalId) || null;
    }
    get canEdit() {
        return this.props.info.can_edit;
    }
    get groups() {
        return groupByDate(this.state.rows);
    }
    get selectedIndex() {
        return this.state.rows.findIndex((r) => r.id === this.state.selectedId);
    }
    get scopeDomain() {
        return this.state.journalId ? [["journal_id", "=", this.state.journalId]] : [];
    }
    get activeStatusFilters() {
        const searchModel = this.env.searchModel;
        if (!searchModel) {
            return [];
        }
        const active = new Set(searchModel.query.map((q) => q.searchItemId));
        return searchModel
            .getSearchItems((item) => STATUS_FILTERS.includes(item.name))
            .filter((item) => active.has(item.id))
            .map((item) => item.name);
    }
    get tabs() {
        const counts = this.state.counts;
        return [
            { name: "to_reconcile", label: _t("To reconcile"), count: counts.to_reconcile },
            { name: "suggested", label: _t("Suggested"), count: counts.suggested },
            { name: "to_review", label: _t("To review"), count: counts.to_review },
            { name: "all", label: _t("All"), count: counts.all },
        ];
    }
    isTabActive(name) {
        const active = this.activeStatusFilters;
        return name === "all" ? active.length === 0 : active.length === 1 && active[0] === name;
    }
    stateBadge(row) {
        switch (row.state) {
            case "reconciled":
                return { label: _t("Reconciled"), cls: "text-bg-success", icon: "✓" };
            case "to_review":
                return { label: _t("To review"), cls: "text-bg-warning", icon: "⚑" };
            case "partial":
                return { label: _t("Partially matched"), cls: "text-bg-warning", icon: "" };
            case "suggested":
                if (row.suggestion && row.suggestion.kind === "model") {
                    return { label: _t("Model: %s", row.suggestion.model_name), cls: "text-bg-info", icon: "" };
                }
                return {
                    label:
                        row.suggestion && row.suggestion.confidence === "high"
                            ? _t("Suggested · High")
                            : _t("Suggested · Medium"),
                    cls: "o_ll_badge_brand",
                    icon: "★",
                };
            default:
                return { label: _t("To reconcile"), cls: "text-bg-light", icon: "" };
        }
    }
    rowAriaLabel(row) {
        return [row.date_label, row.amount_formatted, row.payment_ref, row.partner_name || _t("No partner"),
            this.stateBadge(row).label].join(", ");
    }
    get work() {
        return this.state.work;
    }
    get differenceLabel() {
        const preview = this.state.preview;
        if (!preview) {
            return "";
        }
        return preview.difference_formatted;
    }
    get validateBlockedReason() {
        const preview = this.state.preview;
        if (!this.canEdit) {
            return _t("You can view the transactions but not reconcile them.");
        }
        if (!this.state.detail || this.state.detail.is_reconciled) {
            return "";
        }
        if (this.state.detail.lock_message) {
            return this.state.detail.lock_message;
        }
        if (!preview || !preview.has_work) {
            return _t("Select open items or choose an account.");
        }
        if (preview.lock_message) {
            return preview.lock_message;
        }
        if (preview.needs_choice) {
            return _t("Choose how to book the difference.");
        }
        if (preview.regex_failed) {
            return _t("The model could not extract an amount from the label. Enter the amount.");
        }
        return "";
    }
    get canValidate() {
        return Boolean(this.state.preview && this.state.preview.can_validate && this.canEdit && !this.state.validating);
    }
    isSelectedCandidate(row) {
        return Boolean(this.work && this.work.selected.some((item) => item.id === row.id));
    }
    candidateAllocation(row) {
        const item = this.work.selected.find((i) => i.id === row.id);
        return item && item.allocation !== undefined ? item.allocation : "";
    }
    get lastSelectedId() {
        const selected = this.work ? this.work.selected : [];
        return selected.length ? selected[selected.length - 1].id : null;
    }

    // ------------------------------------------------------------------
    // Left pane
    // ------------------------------------------------------------------
    async loadList({ reset = false } = {}) {
        const seq = ++this.loadSeq;
        if (reset) {
            this.state.loading = true;
        } else {
            this.state.loadingMore = true;
        }
        const domain = [...this.currentDomain, ...this.scopeDomain];
        const result = await this.orm.call(MODEL, "ledgerline_workspace_load", [], {
            domain,
            scope_domain: reset ? this.scopeDomain : null,
            cursor: reset ? false : this.state.nextCursor,
        });
        if (seq !== this.loadSeq) {
            return;
        }
        if (reset) {
            this.state.rows = result.rows;
            this.state.counts = result.counts || {};
        } else {
            this.state.rows.push(...result.rows);
        }
        this.state.nextCursor = result.next_cursor;
        this.state.loading = false;
        this.state.loadingMore = false;
        if (reset) {
            this.detailCache.clear();
            const keep = this.state.rows.find((r) => r.id === this.state.selectedId);
            const first = keep || this.state.rows.find((r) => !r.is_reconciled) || this.state.rows[0];
            if (first) {
                await this.select(first.id, { focusList: false, openDetail: false });
            } else {
                this.state.selectedId = null;
                this.state.detail = null;
                this.state.work = null;
            }
        }
    }

    onListScroll(ev) {
        const el = ev.currentTarget;
        if (this.state.nextCursor && !this.state.loadingMore && el.scrollTop + el.clientHeight > el.scrollHeight - 200) {
            this.loadList();
        }
    }

    async loadSummary() {
        if (!this.state.journalId) {
            this.state.summary = null;
            return;
        }
        this.state.summary = await this.orm.call(MODEL, "ledgerline_statement_summary", [this.state.journalId], {
            statement_id: this.props.info.statement ? this.props.info.statement.id : false,
        });
    }

    async switchJournal(journalId) {
        this.state.journalId = journalId;
        storageSet(LAST_JOURNAL_KEY, String(journalId));
        this.state.selectedId = null;
        await Promise.all([this.loadList({ reset: true }), this.loadSummary()]);
    }

    toggleStatusTab(name) {
        const searchModel = this.env.searchModel;
        const items = searchModel.getSearchItems((item) => STATUS_FILTERS.includes(item.name));
        const active = new Set(searchModel.query.map((q) => q.searchItemId));
        for (const item of items) {
            const shouldBeActive = item.name === name;
            if (active.has(item.id) !== shouldBeActive) {
                searchModel.toggleSearchItem(item.id);
            }
        }
    }

    // ------------------------------------------------------------------
    // Selection and right pane
    // ------------------------------------------------------------------
    async fetchDetail(id) {
        if (!this.detailCache.has(id)) {
            this.detailCache.set(id, this.orm.call(MODEL, "ledgerline_get_detail", [[id]]));
        }
        try {
            return await this.detailCache.get(id);
        } catch (error) {
            this.detailCache.delete(id);
            throw error;
        }
    }

    async select(id, { focusList = true, openDetail = true } = {}) {
        this.state.selectedId = id;
        this.state.detailLoading = true;
        this.state.preview = null;
        if (this.ui.isSmall && openDetail) {
            this.state.mobileDetail = true;
        }
        const detail = await this.fetchDetail(id);
        if (this.state.selectedId !== id) {
            return;
        }
        this.state.detail = detail;
        this.state.work = workFromDetail(detail);
        const row = this.state.rows.find((r) => r.id === id);
        if (row && (row.state !== detail.state || Boolean(row.suggestion) !== Boolean(detail.suggestion))) {
            row.state = detail.state;
            row.suggestion = detail.suggestion
                ? { confidence: detail.suggestion.confidence, kind: detail.suggestion.kind,
                    model_name: detail.suggestion.model ? detail.suggestion.model.name : "" }
                : false;
        }
        this.state.detailLoading = false;
        this.state.candidates.search = "";
        this.state.candidates.allPartners = !detail.partner_id && !(detail.suggestion && detail.suggestion.partner);
        this.state.focusCandidate = 0;
        if (!detail.is_reconciled) {
            this.loadCandidates();
            this.schedulePreview(0);
        }
        // prefetch the next transaction (≤ 300 ms to the next one, UXM-02)
        const next = nextOpenIndex(this.state.rows, this.selectedIndex);
        if (next >= 0 && this.state.rows[next].id !== id) {
            this.fetchDetail(this.state.rows[next].id).catch(() => {});
        }
        if (focusList) {
            this.scrollRowIntoView(id);
        }
    }

    scrollRowIntoView(id) {
        const list = this.listRef();
        const el = list && list.querySelector(`[data-id="${id}"]`);
        if (el && el.scrollIntoView) {
            el.scrollIntoView({ block: "nearest" });
        }
    }

    moveSelection(delta) {
        const rows = this.state.rows;
        if (!rows.length) {
            return;
        }
        const index = Math.min(Math.max(this.selectedIndex + delta, 0), rows.length - 1);
        this.select(rows[index].id);
        if (index >= rows.length - 5 && this.state.nextCursor) {
            this.loadList();
        }
    }

    backToList() {
        this.state.mobileDetail = false;
    }

    // ------------------------------------------------------------------
    // Candidates (Match open items)
    // ------------------------------------------------------------------
    get candidatePartner() {
        const detail = this.state.detail;
        if (!detail || this.state.candidates.allPartners) {
            return null;
        }
        if (detail.partner_id) {
            return { id: detail.partner_id, display_name: detail.partner_name };
        }
        return detail.suggestion && detail.suggestion.partner
            ? { id: detail.suggestion.partner.id, display_name: detail.suggestion.partner.name }
            : null;
    }

    async loadCandidates({ more = false } = {}) {
        const detail = this.state.detail;
        if (!detail) {
            return;
        }
        const candidates = this.state.candidates;
        candidates.loading = true;
        const partner = this.candidatePartner;
        const result = await this.orm.call(MODEL, "ledgerline_get_candidates", [[detail.id]], {
            search: candidates.search,
            partner_id: partner ? partner.id : false,
            cursor: more ? candidates.nextCursor : null,
        });
        if (!this.state.detail || this.state.detail.id !== detail.id) {
            return;
        }
        candidates.rows = more ? [...candidates.rows, ...result.rows] : result.rows;
        candidates.nextCursor = result.next_cursor;
        if (!more) {
            candidates.total = result.total;
            candidates.likelyOnly = result.likely_only;
        }
        candidates.loading = false;
    }

    onCandidateSearch(ev) {
        this.state.candidates.search = ev.target.value;
        browser.clearTimeout(this.candidateTimer);
        this.candidateTimer = browser.setTimeout(() => this.loadCandidates(), 300);
    }

    clearPartnerFacet() {
        this.state.candidates.allPartners = true;
        this.loadCandidates();
    }

    toggleCandidate(row) {
        const work = this.work;
        if (!work || !this.canEdit) {
            return;
        }
        const index = work.selected.findIndex((i) => i.id === row.id);
        if (index >= 0) {
            work.selected.splice(index, 1);
        } else {
            work.selected.push({ ...row });
            const detail = this.state.detail;
            if (detail && detail.partner_id && row.partner_id && row.partner_id !== detail.partner_id) {
                this.askSetPartner(row);
            }
        }
        if (work.diffChoice === "early_discount" || !work.selected.length) {
            work.diffChoice = null;
        }
        this.schedulePreview();
    }

    askSetPartner(row) {
        this.notification.add(_t("Selected items belong to different partners."), {
            type: "warning",
            buttons: [
                {
                    name: _t("Set %s as partner", row.partner_name),
                    onClick: () => this.setPartner({ id: row.partner_id, display_name: row.partner_name }),
                },
            ],
        });
    }

    setAllocation(row, value) {
        const item = this.work.selected.find((i) => i.id === row.id);
        if (item) {
            item.allocation = value === "" ? undefined : value;
            this.schedulePreview();
        }
    }

    notThisOne() {
        if (!this.work) {
            return;
        }
        this.work.selected = [];
        this.work.diffChoice = null;
        this.work.dismissed = true;
        this.work.tab = "match";
        this.schedulePreview();
        browser.setTimeout(() => this.candidateSearchRef()?.focus(), 0);
    }

    setTab(tab) {
        if (!this.work) {
            return;
        }
        this.work.tab = tab;
        this.work.diffChoice = null;
        this.schedulePreview();
        if (tab === "match") {
            browser.setTimeout(() => this.candidateSearchRef()?.focus(), 0);
        }
    }

    // Post to account
    addPostLine() {
        this.work.postLines.push({ account: null, label: "", taxes: [], amount: "" });
    }
    removePostLine(index) {
        this.work.postLines.splice(index, 1);
        if (!this.work.postLines.length) {
            this.addPostLine();
        }
        this.schedulePreview();
    }
    setPostLine(index, key, value) {
        this.work.postLines[index][key] = value;
        this.schedulePreview();
    }
    addPostTax(index, tax) {
        if (tax && !this.work.postLines[index].taxes.some((t) => t.id === tax.id)) {
            this.work.postLines[index].taxes.push(tax);
            this.schedulePreview();
        }
    }
    removePostTax(index, taxId) {
        const line = this.work.postLines[index];
        line.taxes = line.taxes.filter((tax) => tax.id !== taxId);
        this.schedulePreview();
    }

    // Receivable / payable, model
    setRpPartner(partner) {
        this.work.rpPartner = partner;
        this.schedulePreview();
    }
    applyModel(modelId) {
        this.work.tab = "model";
        this.work.modelId = modelId;
        this.work.modelAmount = "";
        this.work.diffChoice = null;
        this.schedulePreview();
    }
    setModelAmount(value) {
        this.work.modelAmount = value;
        this.schedulePreview();
    }

    // Difference
    setDiffChoice(choice) {
        this.work.diffChoice = choice;
        this.schedulePreview();
    }
    setWriteOff(key, value) {
        this.work.writeOff[key] = value;
        if (this.work.diffChoice !== "write_off") {
            this.work.diffChoice = "write_off";
        }
        this.schedulePreview();
    }
    addWriteOffTax(tax) {
        if (tax && !this.work.writeOff.taxes.some((t) => t.id === tax.id)) {
            this.work.writeOff.taxes.push(tax);
            this.schedulePreview();
        }
    }
    removeWriteOffTax(taxId) {
        this.work.writeOff.taxes = this.work.writeOff.taxes.filter((t) => t.id !== taxId);
        this.schedulePreview();
    }

    // ------------------------------------------------------------------
    // Preview / validate / undo
    // ------------------------------------------------------------------
    schedulePreview(delay = PREVIEW_DEBOUNCE_MS) {
        browser.clearTimeout(this.previewTimer);
        this.previewTimer = browser.setTimeout(() => this.refreshPreview(), delay);
    }

    async refreshPreview() {
        const detail = this.state.detail;
        const work = this.work;
        if (!detail || !work || detail.is_reconciled) {
            return;
        }
        if (!hasWork(work)) {
            this.state.preview = { has_work: false, can_validate: false, options: {}, rows: [],
                difference_formatted: detail.open_amount_formatted, selected: 0 };
            return;
        }
        const seq = ++this.previewSeq;
        try {
            const preview = await this.orm.call(MODEL, "ledgerline_preview", [[detail.id]], {
                instructions: buildInstructions(work),
            });
            if (seq !== this.previewSeq || !this.state.detail || this.state.detail.id !== detail.id) {
                return;
            }
            this.state.preview = preview;
            if (!work.diffChoice && preview.choice) {
                work.diffChoice = preview.choice;
            }
        } catch (error) {
            if (seq === this.previewSeq) {
                this.state.preview = null;
            }
            throw error;
        }
    }

    async validate() {
        if (!this.state.detail || this.state.detail.is_reconciled) {
            return;
        }
        if (!this.canValidate) {
            const reason = this.validateBlockedReason;
            if (reason) {
                this.notification.add(reason, { type: "warning" });
            }
            return;
        }
        const detail = this.state.detail;
        const instructions = buildInstructions(this.work);
        this.state.validating = true;
        let result;
        try {
            result = await this.orm.call(MODEL, "ledgerline_validate", [[detail.id]], { instructions });
        } catch (error) {
            this.state.validating = false;
            this.detailCache.delete(detail.id);
            if (String(error.data?.message || "").includes("reconciled by")) {
                await this.refreshRow(detail.id);
            }
            throw error;
        }
        this.state.validating = false;
        this.replaceRow(result.row);
        this.detailCache.delete(detail.id);
        if (result.reconciled) {
            this.state.counts.to_reconcile = Math.max((this.state.counts.to_reconcile || 1) - 1, 0);
            this.state.counts.reconciled = (this.state.counts.reconciled || 0) + 1;
        }
        this.notification.add(result.message, {
            type: "success",
            buttons: [{ name: _t("Undo"), onClick: () => this.undo(detail.id) }],
        });
        const next = nextOpenIndex(this.state.rows, this.selectedIndex);
        if (next >= 0) {
            const row = this.state.rows[next];
            this.state.live = _t("Reconciled. Next: %(date)s, %(amount)s, %(label)s", {
                date: row.date_label,
                amount: row.amount_formatted,
                label: row.payment_ref,
            });
            await this.select(row.id);
        } else {
            this.state.live = _t("Reconciled. Nothing left to reconcile.");
            await this.select(detail.id);
        }
        this.loadSummary();
    }

    replaceRow(row) {
        const index = this.state.rows.findIndex((r) => r.id === row.id);
        if (index >= 0) {
            this.state.rows[index] = row;
        }
    }

    async refreshRow(id) {
        this.detailCache.delete(id);
        const detail = await this.fetchDetail(id);
        this.replaceRow(detail);
        if (this.state.selectedId === id) {
            this.state.detail = detail;
            this.state.work = workFromDetail(detail);
        }
    }

    async undo(id = this.state.selectedId) {
        const row = await this.orm.call(MODEL, "ledgerline_undo", [[id]]);
        this.replaceRow(row);
        this.state.counts.to_reconcile = (this.state.counts.to_reconcile || 0) + 1;
        this.state.counts.reconciled = Math.max((this.state.counts.reconciled || 1) - 1, 0);
        this.detailCache.delete(id);
        await this.select(id);
        this.loadSummary();
    }

    async toggleReview() {
        const detail = this.state.detail;
        if (!detail || !this.canEdit || detail.is_reconciled) {
            return;
        }
        const [row] = await this.orm.call(MODEL, "ledgerline_toggle_review", [[detail.id]]);
        this.replaceRow(row);
        this.detailCache.delete(detail.id);
        await this.select(detail.id);
    }

    async setPartner(partner, remember) {
        const detail = this.state.detail;
        if (!detail || !this.canEdit) {
            return;
        }
        const rememberAccount = remember === undefined ? detail.remember_bank_account : remember;
        const newDetail = await this.orm.call(MODEL, "ledgerline_set_partner", [[detail.id], partner ? partner.id : false], {
            remember_bank_account: rememberAccount,
        });
        this.detailCache.set(detail.id, Promise.resolve(newDetail));
        this.replaceRow(newDetail);
        await this.select(detail.id);
    }

    toggleRemember(ev) {
        this.state.detail.remember_bank_account = ev.target.checked;
    }

    async deleteTransaction() {
        const detail = this.state.detail;
        await this.orm.call(MODEL, "ledgerline_delete", [[detail.id]]);
        this.state.rows = this.state.rows.filter((r) => r.id !== detail.id);
        this.detailCache.delete(detail.id);
        const next = this.state.rows.find((r) => !r.is_reconciled) || this.state.rows[0];
        if (next) {
            await this.select(next.id);
        } else {
            this.state.detail = null;
        }
    }

    openRecord(model, id) {
        this.actionService.doAction({ type: "ir.actions.act_window", res_model: model, res_id: id,
            views: [[false, "form"]] });
    }

    // ------------------------------------------------------------------
    // Control panel actions
    // ------------------------------------------------------------------
    importStatement() {
        this.actionService.doAction("ledgerline_reconcile.ledgerline_statement_import_action", {
            additionalContext: { default_journal_id: this.state.journalId },
        });
    }

    async runAutomatch() {
        await this.orm.call(MODEL, "ledgerline_run_automatch", [], {
            journal_ids: this.state.journalId ? [this.state.journalId] : [],
        });
        this.notification.add(_t("Auto-match is running… The list refreshes when it is done."), { type: "info" });
    }

    onAutomatchDone(payload) {
        const buttons = [];
        if (payload.errors) {
            buttons.push({
                name: _t("View errors"),
                onClick: () =>
                    this.actionService.doAction({
                        type: "ir.actions.act_window",
                        res_model: "ledgerline.automatch.run",
                        res_id: payload.id,
                        views: [[false, "form"]],
                    }),
            });
        }
        this.notification.add(payload.message, { type: payload.errors ? "warning" : "success", buttons });
        this.loadList({ reset: true });
    }

    // Quick create (Alt+C)
    startQuickCreate() {
        if (!this.canEdit || !this.state.journalId) {
            return;
        }
        const today = new Date();
        const iso = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
        this.state.quick = { date: iso, payment_ref: "", partner: null, amount: "" };
        browser.setTimeout(() => this.listRef()?.querySelector(".o_ll_quick input")?.focus(), 0);
    }
    setQuick(key, value) {
        this.state.quick[key] = value;
    }
    async saveQuick() {
        const quick = this.state.quick;
        if (!quick || !quick.payment_ref || quick.amount === "") {
            return;
        }
        const row = await this.orm.call(MODEL, "ledgerline_quick_create", [{
            journal_id: this.state.journalId,
            date: quick.date,
            payment_ref: quick.payment_ref,
            partner_id: quick.partner ? quick.partner.id : false,
            amount: Number(quick.amount),
            statement_id: this.props.info.statement ? this.props.info.statement.id : false,
        }]);
        this.state.rows.unshift(row);
        this.state.counts.to_reconcile = (this.state.counts.to_reconcile || 0) + 1;
        this.state.counts.all = (this.state.counts.all || 0) + 1;
        this.startQuickCreate();
    }
    onQuickKeydown(ev) {
        if (ev.key === "Enter") {
            ev.preventDefault();
            ev.stopPropagation();
            this.saveQuick();
        } else if (ev.key === "Escape") {
            ev.stopPropagation();
            this.state.quick = null;
        }
    }

    openShortcuts() {
        this.dialog.add(ShortcutsDialog, {
            singleKeys: this.state.singleKeys,
            toggleSingleKeys: () => {
                this.state.singleKeys = !this.state.singleKeys;
                storageSet(SINGLE_KEYS_KEY, this.state.singleKeys ? "1" : "0");
            },
        });
    }

    // ------------------------------------------------------------------
    // Keyboard (`04` §5.4.7)
    // ------------------------------------------------------------------
    handleKey(ev) {
        if (ev.defaultPrevented || document.querySelector(".modal.show, .o_dialog")) {
            return;
        }
        const typing = isTypingTarget(ev.target);
        const key = ev.key;
        if (key === "Enter" && (ev.ctrlKey || ev.metaKey)) {
            ev.preventDefault();
            this.validate();
            return;
        }
        if (ev.altKey && (key === "c" || key === "C")) {
            ev.preventDefault();
            this.startQuickCreate();
            return;
        }
        if (typing) {
            if (key === "Escape") {
                ev.target.blur();
                this.listRef()?.focus();
            }
            return;
        }
        if (ev.ctrlKey || ev.metaKey || ev.altKey) {
            return;
        }
        switch (key) {
            case "ArrowDown":
                ev.preventDefault();
                this.moveSelection(1);
                return;
            case "ArrowUp":
                ev.preventDefault();
                this.moveSelection(-1);
                return;
            case "Enter":
                if (ev.target.closest && ev.target.closest("button, a")) {
                    return;
                }
                ev.preventDefault();
                this.validate();
                return;
            case "Escape":
                this.listRef()?.focus();
                this.state.mobileDetail = false;
                return;
        }
        if (!this.state.singleKeys) {
            return;
        }
        const lower = key.toLowerCase();
        const actions = {
            n: () => this.notThisOne(),
            m: () => this.setTab("match"),
            p: () => this.setTab("post"),
            a: () => this.setTab("model"),
            r: () => this.toggleReview(),
            u: () => this.state.detail?.is_reconciled && this.undo(),
            "/": () => document.querySelector(".o_ledgerline_bank_reco .o_searchview_input")?.focus(),
            "?": () => this.openShortcuts(),
            " ": () => {
                const row = this.state.candidates.rows[this.state.focusCandidate];
                if (row && this.work?.tab === "match") {
                    this.toggleCandidate(row);
                }
            },
        };
        const action = actions[key === "?" || key === "/" || key === " " ? key : lower];
        if (action) {
            ev.preventDefault();
            action();
        }
    }

    onCandidateKeydown(ev, index) {
        if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
            ev.preventDefault();
            ev.stopPropagation();
            const rows = this.state.candidates.rows;
            const next = Math.min(Math.max(index + (ev.key === "ArrowDown" ? 1 : -1), 0), rows.length - 1);
            this.state.focusCandidate = next;
            ev.currentTarget.parentElement?.children[next]?.focus();
        } else if (ev.key === " ") {
            ev.preventDefault();
            ev.stopPropagation();
            this.toggleCandidate(this.state.candidates.rows[index]);
        }
    }
}
