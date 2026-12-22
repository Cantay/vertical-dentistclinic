/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
const { DateTime } = luxon;

export class AppointmentReport extends Component {
    static template = "dentistclinic.AppointmentReport";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        const today = DateTime.local();
        this.state = useState({
            preset: "month",
            from: today.startOf("month").toISODate(),
            to: today.endOf("month").toISODate(),
            data: null,
            loading: true,
        });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.loading = true;
        this.state.data = await this.orm.call("dental.appointment.report", "get_report", [this.state.from, this.state.to]);
        this.state.loading = false;
    }

    setPreset(preset) {
        const t = DateTime.local();
        const ranges = {
            week: [t.startOf("week"), t.endOf("week")],
            month: [t.startOf("month"), t.endOf("month")],
            last_month: [t.minus({ months: 1 }).startOf("month"), t.minus({ months: 1 }).endOf("month")],
            quarter: [t.startOf("quarter"), t.endOf("quarter")],
        };
        this.state.preset = preset;
        [this.state.from, this.state.to] = ranges[preset].map((d) => d.toISODate());
        this.load();
    }

    onDate(field, ev) {
        if (!ev.target.value) {
            return;
        }
        this.state.preset = "custom";
        this.state[field] = ev.target.value;
        if (this.state.from <= this.state.to) {
            this.load();
        }
    }

    money(value) {
        const cur = this.state.data?.currency || {};
        return `${(value || 0).toLocaleString("tr-TR", { maximumFractionDigits: 0 })} ${cur.symbol || ""}`;
    }

    pct(value) {
        return value === null || value === undefined ? "–" : `%${value.toLocaleString("tr-TR")}`;
    }

    occClass(value) {
        if (value === null || value === undefined) {
            return "";
        }
        return value >= 75 ? "is-high" : value >= 40 ? "is-mid" : "is-low";
    }

    get maxDay() {
        const days = this.state.data?.days || [];
        return Math.max(1, ...days.map((d) => d.done + d.no_show + d.cancelled + d.planned));
    }

    barStyle(day, key) {
        return `height:${(100 * day[key]) / this.maxDay}%`;
    }

    dayLabel(iso) {
        return DateTime.fromISO(iso).toFormat("dd.MM");
    }

    openAppointments(domainExtra = []) {
        const start = DateTime.fromISO(this.state.from).startOf("day").toUTC().toFormat("yyyy-MM-dd HH:mm:ss");
        const end = DateTime.fromISO(this.state.to).plus({ days: 1 }).startOf("day").toUTC().toFormat("yyyy-MM-dd HH:mm:ss");
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "Randevular",
            res_model: "dental.appointment",
            views: [[false, "list"], [false, "form"]],
            domain: [["start_datetime", ">=", start], ["start_datetime", "<", end], ...domainExtra],
        });
    }
}

registry.category("actions").add("dentistclinic.appointment_report", AppointmentReport);
