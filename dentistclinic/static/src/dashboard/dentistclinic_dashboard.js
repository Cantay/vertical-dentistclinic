/** @odoo-module **/

import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { Component, onWillStart, useState } from "@odoo/owl";

const TABS = [
    { key: "clinic", label: "Klinik", icon: "fa-hospital-o" },
    { key: "leads", label: "Lead ve Formlar", icon: "fa-inbox" },
    { key: "funnel", label: "Satış Hunisi", icon: "fa-filter" },
    { key: "revenue", label: "Gelir ve Teklifler", icon: "fa-money" },
    { key: "tourism", label: "Sağlık Turizmi", icon: "fa-plane" },
    { key: "consultations", label: "Online Görüşmeler", icon: "fa-video-camera" },
    { key: "efficiency", label: "Klinik Verimliliği", icon: "fa-tachometer" },
];

export class DentistClinicDashboard extends Component {
    static template = "dentistclinic.Dashboard";

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.tabs = TABS;
        this.state = useState({
            data: null,
            loading: true,
            selectedCompanyId: null,
            tab: "clinic",
            sections: {},
            sectionLoading: false,
        });

        onWillStart(async () => {
            await this._loadData();
        });
    }

    async _loadData() {
        this.state.loading = true;
        this.state.data = await this.orm.call(
            "dental.dashboard",
            "get_dashboard_data",
            [],
            { company_id: this.state.selectedCompanyId || false }
        );
        this.state.loading = false;
    }

    async _loadSection(key) {
        if (key === "clinic") {
            return;
        }
        this.state.sectionLoading = true;
        this.state.sections[key] = await this.orm.call(
            "dental.dashboard",
            "get_dashboard_section",
            [key],
            { company_id: this.state.selectedCompanyId || false }
        );
        this.state.sectionLoading = false;
    }

    get section() {
        return this.state.sections[this.state.tab];
    }

    async onTab(key) {
        this.state.tab = key;
        if (!this.state.sections[key]) {
            await this._loadSection(key);
        }
    }

    async onRefresh() {
        this.state.sections = {};
        await this._loadData();
        await this._loadSection(this.state.tab);
    }

    async onCompanyChange(ev) {
        const value = ev.target.value;
        this.state.selectedCompanyId = value ? parseInt(value, 10) : null;
        await this.onRefresh();
    }

    // --- Navigation -------------------------------------------------------
    openRecords(model, name, domain = [], views = ["list", "form"], context = {}) {
        this.action.doAction({
            type: "ir.actions.act_window",
            name,
            res_model: model,
            domain,
            context,
            views: views.map((v) => [false, v]),
            target: "current",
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

    openFormSource(key, label) {
        this.openRecords("crm.lead", label, [["dental_form_source", "=", key]], ["list", "kanban", "form"],
            { active_test: false });
    }

    openPipeline() {
        this.action.doAction("dentistclinic.action_dental_crm_pipeline");
    }

    openStaleLeads() {
        const s = this.section.stale;
        this.openRecords("crm.lead", "Bekleyen yeni talepler", [["stage_id", "=", s.stage_id]], ["list", "form"]);
    }

    openStuckLeads() {
        this.openRecords("crm.lead", "Takılan fırsatlar", [["stage_id.is_won", "=", false]], ["list", "kanban", "form"]);
    }

    openAppointments() {
        this.action.doAction("dentistclinic.action_dental_appointment");
    }

    openTreatmentPlans() {
        this.action.doAction("dentistclinic.action_dental_treatment_plan");
    }

    openLabOrders() {
        this.action.doAction("dentistclinic.action_dental_lab_order");
    }

    openConsultations() {
        this.action.doAction("dentistclinic.action_dental_online_consultation");
    }

    // --- Formatting -------------------------------------------------------
    fmtHours(h) {
        if (h === null || h === undefined) {
            return "–";
        }
        if (h < 1) {
            return `${Math.round(h * 60)} dk`;
        }
        if (h < 48) {
            return `${h.toFixed(1).replace(".0", "")} sa`;
        }
        return `${Math.round(h / 24)} gün`;
    }

    delta(current, previous) {
        if (!previous) {
            return current ? "yeni" : "";
        }
        const pct = Math.round(((current - previous) * 100) / previous);
        return `${pct > 0 ? "+" : ""}${pct}%`;
    }
}

registry.category("actions").add("dentistclinic_dashboard", DentistClinicDashboard);
