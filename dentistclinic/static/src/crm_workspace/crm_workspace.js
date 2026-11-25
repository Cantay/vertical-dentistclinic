/** @odoo-module **/

import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { useDebounced } from "@web/core/utils/timing";
import { Component, onWillStart, useState } from "@odoo/owl";

const NAV = [
    { key: "overview", label: "Genel Bakış", icon: "fa-th-large" },
    { key: "pipeline", label: "Fırsatlar", icon: "fa-columns" },
    { key: "activities", label: "Aktiviteler", icon: "fa-calendar-check-o" },
    { key: "customer", label: "Müşteri 360°", icon: "fa-user-circle-o" },
];

const QUICK_FILTERS = [
    { key: "mine", label: "Benim kayıtlarım", icon: "fa-user" },
    { key: "first", label: "İlk öncelik", icon: "fa-bolt", tone: "first" },
    { key: "hot", label: "Sıcak", icon: "fa-fire", tone: "hot" },
    { key: "warm", label: "Ilık", icon: "fa-sun-o", tone: "warm" },
    { key: "cold", label: "Soğuk", icon: "fa-snowflake-o", tone: "cold" },
    { key: "overdue", label: "Geciken aktivite", icon: "fa-exclamation-circle", tone: "first" },
    { key: "today", label: "Bugün yapılacak", icon: "fa-clock-o" },
    { key: "no_activity", label: "Aktivitesi yok", icon: "fa-calendar-times-o" },
    { key: "unassigned", label: "Atanmamış", icon: "fa-user-times" },
    { key: "this_month", label: "Bu ay açılan", icon: "fa-calendar" },
    { key: "web", label: "Web formlarından", icon: "fa-globe" },
    { key: "tourism", label: "Sağlık turizmi", icon: "fa-plane" },
];

const SEARCH_FIELDS = [
    { key: "all", label: "Tümü", placeholder: "Şirket, kişi, e-posta veya telefon ara…" },
    { key: "company", label: "Şirket", placeholder: "Şirket veya fırsat adı…" },
    { key: "person", label: "Kişi", placeholder: "Kişi, e-posta veya telefon…" },
    { key: "amount", label: "Tutar", placeholder: "Örn. 5000, >10000, 2000-8000" },
];

const SHOW = [
    { key: "open", label: "Açık" },
    { key: "won", label: "Kazanılan" },
    { key: "lost", label: "Kaybedilen" },
    { key: "all", label: "Tümü" },
];

const PRIORITIES = [
    { value: "3", key: "first", label: "İlk öncelik", short: "İlk" },
    { value: "2", key: "hot", label: "Sıcak", short: "Sıcak" },
    { value: "1", key: "warm", label: "Ilık", short: "Ilık" },
    { value: "0", key: "cold", label: "Soğuk", short: "Soğuk" },
];

export class DentalCrmWorkspace extends Component {
    static template = "dentistclinic.CrmWorkspace";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.nav = NAV;
        this.quickFilters = QUICK_FILTERS;
        this.searchFields = SEARCH_FIELDS;
        this.showOptions = SHOW;
        this.priorities = PRIORITIES;
        this.state = useState({
            loading: true,
            data: null,
            section: "overview",
            view: "kanban",
            search: "",
            searchField: "all",
            filters: [],
            source: null,
            show: "open",
            focusId: null,
            customer: null,
            customerLoading: false,
            dragId: null,
            dropStage: null,
            sort: { key: "priority", asc: false },
        });
        this.debouncedReload = useDebounced(() => this.reload(), 350);
        onWillStart(() => this.reload());
    }

    // ------------------------------------------------------------------
    // Data
    // ------------------------------------------------------------------
    async reload() {
        const s = this.state;
        s.loading = !s.data;
        s.data = await this.orm.call("dental.crm.workspace", "get_workspace", [{
            search: s.search,
            search_field: s.searchField,
            filters: s.filters,
            source: s.source,
            show: s.show,
            focus_id: s.focusId,
        }]);
        if (!s.focusId || !this.leadById(s.focusId)) {
            s.focusId = s.data.focus_id;
        }
        s.loading = false;
        if (s.section === "customer") {
            await this.loadCustomer();
        }
    }

    async loadCustomer() {
        if (!this.state.focusId) {
            this.state.customer = null;
            return;
        }
        this.state.customerLoading = true;
        this.state.customer = await this.orm.call("dental.crm.workspace", "get_customer_360", [this.state.focusId]);
        this.state.customerLoading = false;
    }

    leadById(id) {
        return this.state.data?.leads.find((l) => l.id === id);
    }

    get focus() {
        return this.leadById(this.state.focusId) || (this.state.customer && this.state.customer.lead);
    }

    get currentSearchField() {
        return SEARCH_FIELDS.find((f) => f.key === this.state.searchField);
    }

    get activeFilterCount() {
        return this.state.filters.length + (this.state.source ? 1 : 0) + (this.state.search ? 1 : 0);
    }

    hueFor(stageId) {
        const stage = this.state.data?.stages.find((s) => s.id === stageId);
        return stage ? stage.hue : 0;
    }

    leadsForStage(stageId) {
        return this.state.data.leads.filter((l) => l.stage_id === stageId);
    }

    get sortedLeads() {
        const { key, asc } = this.state.sort;
        const val = (l) => {
            switch (key) {
                case "amount": return l.amount || 0;
                case "priority": return Number(l.priority_value || 0);
                case "stage": return this.state.data.stages.findIndex((s) => s.id === l.stage_id);
                case "activity": return l.activity ? l.activity.days : 99999;
                case "created": return -l.age_days;
                default: return (l[key] || "").toString().toLowerCase();
            }
        };
        return [...this.state.data.leads].sort((a, b) => {
            const va = val(a), vb = val(b);
            const cmp = va < vb ? -1 : va > vb ? 1 : 0;
            return asc ? cmp : -cmp;
        });
    }

    // ------------------------------------------------------------------
    // Navigation, search and filters
    // ------------------------------------------------------------------
    async setSection(key) {
        this.state.section = key;
        if (key === "customer") {
            await this.loadCustomer();
        }
    }

    setView(view) {
        this.state.view = view;
        if (this.state.section !== "pipeline") {
            this.state.section = "pipeline";
        }
    }

    onSearchInput(ev) {
        this.state.search = ev.target.value;
        this.debouncedReload();
    }

    onSearchKeydown(ev) {
        if (ev.key === "Enter") {
            this.reload();
        } else if (ev.key === "Escape") {
            this.state.search = "";
            this.reload();
        }
    }

    onSearchFieldChange(ev) {
        this.setSearchField(ev.target.value);
    }

    setSearchField(key) {
        this.state.searchField = key;
        if (this.state.search) {
            this.reload();
        }
    }

    toggleFilter(key) {
        const f = this.state.filters;
        const i = f.indexOf(key);
        if (i >= 0) {
            f.splice(i, 1);
        } else {
            // Temperature filters are exclusive with each other.
            const temps = ["first", "hot", "warm", "cold"];
            if (temps.includes(key)) {
                this.state.filters = f.filter((k) => !temps.includes(k));
            }
            this.state.filters.push(key);
        }
        if (this.state.section === "overview" || this.state.section === "customer") {
            this.state.section = "pipeline";
        }
        this.reload();
    }

    toggleSource(key) {
        this.state.source = this.state.source === key ? null : key;
        this.state.section = "pipeline";
        this.reload();
    }

    setShow(key) {
        this.state.show = key;
        this.reload();
    }

    clearFilters() {
        Object.assign(this.state, { filters: [], source: null, search: "", searchField: "all" });
        this.reload();
    }

    sortBy(key) {
        const s = this.state.sort;
        this.state.sort = { key, asc: s.key === key ? !s.asc : key === "name" || key === "stage" };
    }

    // ------------------------------------------------------------------
    // Focus and quick actions
    // ------------------------------------------------------------------
    async focusLead(id, openCustomer = false) {
        this.state.focusId = id;
        if (openCustomer) {
            this.state.section = "customer";
        }
        if (this.state.section === "customer") {
            await this.loadCustomer();
        }
    }

    _afterDialog() {
        return { onClose: () => this.reload() };
    }

    openLead(id) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "crm.lead",
            res_id: id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    newLead() {
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "Yeni fırsat",
            res_model: "crm.lead",
            views: [[false, "form"]],
            target: "new",
            context: { default_type: "opportunity", default_user_id: this.state.data.user_id },
        }, this._afterDialog());
    }

    scheduleActivity(id) {
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "Aktivite planla",
            res_model: "mail.activity.schedule",
            views: [[false, "form"]],
            target: "new",
            context: { active_model: "crm.lead", active_id: id, active_ids: [id] },
        }, this._afterDialog());
    }

    async markActivityDone(activityId) {
        await this.orm.call("mail.activity", "action_done", [[activityId]]);
        this.notification.add("Aktivite tamamlandı.", { type: "success" });
        await this.reload();
    }

    openActivityLead(row) {
        this.focusLead(row.res_id, true);
    }

    async markWon(id) {
        const result = await this.orm.call("crm.lead", "action_set_won_rainbowman", [[id]]);
        if (result && typeof result === "object" && result.type) {
            await this.action.doAction(result);
        }
        await this.reload();
    }

    markLost(id) {
        this.action.doAction("crm.crm_lead_lost_action", {
            additionalContext: { active_id: id, active_ids: [id], active_model: "crm.lead" },
            ...this._afterDialog(),
        });
    }

    async setPriority(id, value) {
        await this.orm.write("crm.lead", [id], { priority: value });
        await this.reload();
    }

    async setStage(id, stageId) {
        await this.orm.write("crm.lead", [id], { stage_id: stageId });
        await this.reload();
    }

    createTreatmentPlan(id) {
        this.orm.call("crm.lead", "action_create_treatment_plan", [[id]]).then((action) => {
            if (action) {
                this.action.doAction(action);
            }
        });
    }

    openRecord(model, id) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: model,
            res_id: id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    whatsappUrl(phone) {
        return `https://wa.me/${(phone || "").replace(/[^\d]/g, "")}`;
    }

    // ------------------------------------------------------------------
    // Drag & drop between stages
    // ------------------------------------------------------------------
    onDragStart(ev, lead) {
        this.state.dragId = lead.id;
        ev.dataTransfer.effectAllowed = "move";
        ev.dataTransfer.setData("text/plain", String(lead.id));
    }

    onDragEnd() {
        this.state.dragId = null;
        this.state.dropStage = null;
    }

    onDragOver(ev, stageId) {
        if (this.state.dragId) {
            ev.preventDefault();
            this.state.dropStage = stageId;
        }
    }

    async onDrop(ev, stageId) {
        ev.preventDefault();
        const id = this.state.dragId;
        this.onDragEnd();
        const lead = this.leadById(id);
        if (lead && lead.stage_id !== stageId) {
            lead.stage_id = stageId; // optimistic move
            await this.setStage(id, stageId);
        }
    }

    // ------------------------------------------------------------------
    // Formatting
    // ------------------------------------------------------------------
    initials(name) {
        return (name || "?").split(/\s+/).filter(Boolean).slice(0, 2).map((p) => p[0]).join("").toUpperCase();
    }

    activityText(a) {
        if (!a) {
            return "Planlı aktivite yok";
        }
        if (a.days < 0) {
            return `${-a.days} gün gecikti`;
        }
        if (a.days === 0) {
            return "Bugün";
        }
        if (a.days === 1) {
            return "Yarın";
        }
        return `${a.days} gün sonra · ${a.date}`;
    }

    countFor(key) {
        return this.state.data?.counts?.[key] ?? 0;
    }
}

registry.category("actions").add("dentistclinic_crm_workspace", DentalCrmWorkspace);
