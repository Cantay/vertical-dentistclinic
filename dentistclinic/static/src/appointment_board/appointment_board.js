/** @odoo-module **/

import { Component, onMounted, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { deserializeDateTime, serializeDateTime } from "@web/core/l10n/dates";

const { DateTime } = luxon;

/**
 * Randevu Takvimi — a day board with one column per dentist (and a week view),
 * a month picker and dentist filters. Cards open the appointment form; an empty
 * slot opens a new appointment for that dentist and time; open appointments can
 * be dragged to another time or dentist.
 */

const COLORS = ["#0f8a7e", "#2f6fd0", "#9b3fb5", "#c4701c", "#d0406a", "#4c8a2b", "#5b5bd6", "#8a5a3c", "#0e7490", "#a16207"];
const TYPE_LABELS = { examination: "Muayene", control: "Kontrol", treatment: "Tedavi", emergency: "Acil" };
const STATE_INFO = {
    draft: { label: "Taslak", icon: "fa-calendar-o" },
    confirmed: { label: "Onaylı", icon: "fa-calendar-check-o" },
    done: { label: "Geldi", icon: "fa-check-circle" },
    no_show: { label: "Gelmedi", icon: "fa-user-times" },
    cancelled: { label: "İptal", icon: "fa-ban" },
};
const MOVABLE = ["draft", "confirmed"];
const SLOT_MIN = 30; // one grid row
const SNAP_MIN = 15;
const WEEKDAYS = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"];

export class AppointmentBoard extends Component {
    static template = "dentistclinic.AppointmentBoard";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        const today = DateTime.local().startOf("day");
        this.state = useState({
            loading: true,
            mode: "day",
            date: today,
            month: today.startOf("month"),
            doctors: [],
            rooms: [],
            hidden: [], // doctor ids switched off in the sidebar
            appointments: [],
            monthDays: {}, // ISO date -> count
            query: "",
            showCancelled: false,
            now: DateTime.local(),
            drag: null, // {id, dx, dy, column, minutes}
        });
        this.dragData = null;
        this.onPointerMove = (ev) => this._onPointerMove(ev);
        this.onPointerUp = (ev) => this._onPointerUp(ev);

        onWillStart(async () => {
            await this.loadDoctors();
            await this.loadRooms();
            await this.load();
            this.state.loading = false;
        });
        onMounted(() => {
            this.timer = setInterval(() => (this.state.now = DateTime.local()), 60000);
            document.addEventListener("pointermove", this.onPointerMove);
            document.addEventListener("pointerup", this.onPointerUp);
        });
        onWillUnmount(() => {
            clearInterval(this.timer);
            document.removeEventListener("pointermove", this.onPointerMove);
            document.removeEventListener("pointerup", this.onPointerUp);
        });
    }

    // ------------------------------------------------------------------
    // Data
    // ------------------------------------------------------------------

    async loadDoctors() {
        let rows;
        try {
            rows = await this.orm.searchRead("hr.employee", [["is_dentist", "=", true]],
                ["name", "dental_title", "dental_specialty"], { order: "dental_website_sequence, name" });
        } catch {
            // No HR read access: the quick price setup lists the dentists too.
            const setup = await this.orm.call("dental.quick.price", "get_setup", []);
            rows = setup.doctors.map((d) => ({ id: d.id, name: d.name }));
        }
        this.state.doctors = rows.map((d, index) => ({
            id: d.id,
            name: d.name,
            specialty: d.dental_specialty || "",
            color: COLORS[index % COLORS.length],
            avatar: `/web/image/hr.employee.public/${d.id}/avatar_128`,
        }));
    }

    async loadRooms() {
        try {
            const rows = await this.orm.searchRead("dental.room", [], ["name", "color", "room_type"], { order: "sequence, name" });
            this.state.rooms = rows.map((r) => ({ id: r.id, name: r.name, color: r.color || "#1d4f91" }));
            const statuses = await this.orm.searchRead("dental.appointment.status", [["is_default", "=", true]], ["id"]);
            this.defaultStatusIds = new Set(statuses.map((s) => s.id));
        } catch {
            this.state.rooms = [];
            this.defaultStatusIds = new Set();
        }
    }

    room(id) {
        return this.state.rooms.find((r) => r.id === id);
    }

    get range() {
        if (this.state.mode === "week") {
            const start = this.state.date.startOf("week");
            return { start, end: start.plus({ days: 7 }) };
        }
        return { start: this.state.date, end: this.state.date.plus({ days: 1 }) };
    }

    async load() {
        const { start, end } = this.range;
        const rows = await this.orm.searchRead("dental.appointment", [
            ["start_datetime", ">=", serializeDateTime(start)],
            ["start_datetime", "<", serializeDateTime(end)],
        ], ["patient_id", "doctor_id", "start_datetime", "stop_datetime", "appointment_type", "state", "treatment_plan_id", "room_id", "status_id", "status_color", "package_id", "deposit_state"],
        { order: "start_datetime" });
        const lines = rows.length ? await this.orm.searchRead("dental.treatment.line",
            [["appointment_id", "in", rows.map((r) => r.id)]], ["appointment_id", "procedure_id", "tooth_number"]) : [];
        const byAppointment = {};
        for (const line of lines) {
            (byAppointment[line.appointment_id[0]] ||= []).push(line);
        }
        this.state.appointments = rows.map((row) => {
            const startDt = deserializeDateTime(row.start_datetime);
            const stopDt = row.stop_datetime ? deserializeDateTime(row.stop_datetime) : startDt.plus({ minutes: 30 });
            const procedures = [...new Set((byAppointment[row.id] || []).map((l) => l.procedure_id && l.procedure_id[1]).filter(Boolean))];
            const teeth = (byAppointment[row.id] || []).map((l) => l.tooth_number).filter(Boolean);
            return {
                id: row.id,
                patientId: row.patient_id && row.patient_id[0],
                patient: (row.patient_id && row.patient_id[1]) || "",
                doctorId: row.doctor_id && row.doctor_id[0],
                roomId: (row.room_id && row.room_id[0]) || false,
                room: (row.room_id && row.room_id[1]) || "",
                status: (row.status_id && row.status_id[1]) || "",
                // Only clinic-specific steps get a pill; the core state is already shown by the card style.
                customStatus: Boolean(row.status_id && !this.defaultStatusIds?.has(row.status_id[0])),
                statusColor: row.status_color || "",
                packaged: Boolean(row.package_id),
                deposit: row.deposit_state || "none",
                start: startDt,
                stop: stopDt > startDt ? stopDt : startDt.plus({ minutes: 30 }),
                type: row.appointment_type,
                state: row.state,
                label: procedures.length
                    ? procedures[0] + (procedures.length > 1 ? ` +${procedures.length - 1}` : "")
                    : TYPE_LABELS[row.appointment_type] || "Randevu",
                detail: procedures.join(", ") + (teeth.length ? ` · Diş ${teeth.join(", ")}` : ""),
            };
        });
        await this.loadMonth();
    }

    async loadMonth() {
        const start = this.state.month;
        const end = start.plus({ months: 1 });
        const rows = await this.orm.searchRead("dental.appointment", [
            ["start_datetime", ">=", serializeDateTime(start)],
            ["start_datetime", "<", serializeDateTime(end)],
            ["state", "!=", "cancelled"],
        ], ["start_datetime", "doctor_id"], { limit: 3000 });
        const days = {};
        for (const row of rows) {
            if (row.doctor_id && this.state.hidden.includes(row.doctor_id[0])) {
                continue;
            }
            const key = deserializeDateTime(row.start_datetime).toISODate();
            days[key] = (days[key] || 0) + 1;
        }
        this.state.monthDays = days;
    }

    // ------------------------------------------------------------------
    // Navigation
    // ------------------------------------------------------------------

    async setMode(mode) {
        if (mode !== this.state.mode) {
            this.state.mode = mode;
            await this.load();
        }
    }

    async shift(step) {
        this.state.date = this.state.date.plus(this.state.mode === "week" ? { weeks: step } : { days: step });
        this.state.month = this.state.date.startOf("month");
        await this.load();
    }

    async goToday() {
        this.state.date = DateTime.local().startOf("day");
        this.state.month = this.state.date.startOf("month");
        await this.load();
    }

    async pickDay(day) {
        this.state.date = day;
        this.state.month = day.startOf("month");
        await this.load();
    }

    async shiftMonth(step) {
        this.state.month = this.state.month.plus({ months: step });
        await this.loadMonth();
    }

    get title() {
        if (this.state.mode === "week") {
            const { start, end } = this.range;
            const last = end.minus({ days: 1 });
            return `${start.toFormat("d", { locale: "tr" })} – ${last.toFormat("d LLLL yyyy", { locale: "tr" })}`;
        }
        return this.state.date.setLocale("tr").toFormat("d LLLL yyyy cccc");
    }

    get isToday() {
        return this.state.date.hasSame(DateTime.local(), "day");
    }

    get monthLabel() {
        return this.state.month.setLocale("tr").toFormat("LLLL yyyy");
    }

    get weekdays() {
        return WEEKDAYS;
    }

    get monthCells() {
        const first = this.state.month;
        const cells = [];
        for (let i = 1; i < first.weekday; i++) {
            cells.push({ key: `e${i}`, empty: true });
        }
        for (let d = 0; d < first.daysInMonth; d++) {
            const day = first.plus({ days: d });
            const iso = day.toISODate();
            const inRange = this.state.mode === "week"
                ? day >= this.range.start && day < this.range.end
                : day.hasSame(this.state.date, "day");
            cells.push({
                key: iso, day, label: day.day, count: this.state.monthDays[iso] || 0,
                selected: inRange, today: day.hasSame(DateTime.local(), "day"),
            });
        }
        return cells;
    }

    // ------------------------------------------------------------------
    // Grid
    // ------------------------------------------------------------------

    get visibleDoctors() {
        return this.state.doctors.filter((d) => !this.state.hidden.includes(d.id));
    }

    doctor(id) {
        return this.state.doctors.find((d) => d.id === id);
    }

    get shownAppointments() {
        return this.state.appointments.filter((a) =>
            (this.state.showCancelled || a.state !== "cancelled")
            && (!a.doctorId || !this.state.hidden.includes(a.doctorId)));
    }

    /** Grid hours: 08:00–19:00, widened to fit any appointment of the range. */
    get hours() {
        let first = 8;
        let last = 19;
        for (const a of this.shownAppointments) {
            first = Math.min(first, a.start.hour);
            last = Math.max(last, a.stop.hour + (a.stop.minute ? 1 : 0));
        }
        return { first, last: Math.min(last, 24) };
    }

    get rows() {
        const { first, last } = this.hours;
        const rows = [];
        for (let m = first * 60; m < last * 60; m += SLOT_MIN) {
            rows.push({ minutes: m, label: m % 60 === 0 ? `${String(m / 60).padStart(2, "0")}:00` : `${String(Math.floor(m / 60)).padStart(2, "0")}:30`, half: m % 60 !== 0 });
        }
        return rows;
    }

    /** Columns: dentists in the day view, days in the week view. */
    get columns() {
        if (this.state.mode === "week") {
            const { start } = this.range;
            return Array.from({ length: 7 }, (_, i) => {
                const day = start.plus({ days: i });
                const items = this.shownAppointments.filter((a) => a.start.hasSame(day, "day"));
                return {
                    key: day.toISODate(), day, doctorId: null,
                    title: day.setLocale("tr").toFormat("ccc d"), subtitle: day.setLocale("tr").toFormat("LLLL"),
                    today: day.hasSame(DateTime.local(), "day"), count: items.length, cards: this.layout(items),
                };
            });
        }
        if (this.state.mode === "rooms") {
            const cols = this.state.rooms.map((r) => {
                const items = this.shownAppointments.filter((a) => a.roomId === r.id);
                return { key: `r${r.id}`, day: this.state.date, doctorId: null, roomId: r.id, room: r, count: items.length, cards: this.layout(items) };
            });
            const unassigned = this.shownAppointments.filter((a) => !a.roomId);
            if (unassigned.length || !cols.length) {
                cols.push({ key: "r0", day: this.state.date, doctorId: null, roomId: false,
                    room: { id: 0, name: "Oda atanmamış", color: "#9ca3af" }, count: unassigned.length, cards: this.layout(unassigned) });
            }
            return cols;
        }
        return this.visibleDoctors.map((d) => {
            const items = this.shownAppointments.filter((a) => a.doctorId === d.id);
            return { key: `d${d.id}`, day: this.state.date, doctorId: d.id, doctor: d, count: items.length, cards: this.layout(items) };
        });
    }

    /** Side-by-side lanes for overlapping appointments in one column. */
    layout(items) {
        const sorted = [...items].sort((a, b) => a.start - b.start || b.stop - a.stop);
        const cards = [];
        let cluster = [];
        let clusterEnd = null;
        const flush = () => {
            const lanes = [];
            const laneOf = new Map();
            for (const item of cluster) {
                let lane = lanes.findIndex((end) => end <= item.start);
                if (lane < 0) {
                    lane = lanes.length;
                    lanes.push(item.stop);
                } else {
                    lanes[lane] = item.stop;
                }
                laneOf.set(item.id, lane);
            }
            for (const item of cluster) {
                cards.push({ ...item, lane: laneOf.get(item.id), lanes: lanes.length });
            }
            cluster = [];
        };
        for (const item of sorted) {
            if (clusterEnd && item.start >= clusterEnd) {
                flush();
                clusterEnd = null;
            }
            cluster.push(item);
            clusterEnd = clusterEnd && clusterEnd > item.stop ? clusterEnd : item.stop;
        }
        flush();
        return cards;
    }

    /** Grid columns: a day column gets wider when appointments overlap. */
    get gridStyle() {
        const cols = this.columns;
        const widths = cols.map((c) => {
            const lanes = c.cards.reduce((max, card) => Math.max(max, card.lanes), 1);
            return `minmax(${Math.max(11.5, lanes * 6.5)}rem, ${lanes}fr)`;
        });
        return `grid-template-columns: 4.2rem ${widths.join(" ")};`;
    }

    minutesOf(dt) {
        return dt.hour * 60 + dt.minute;
    }

    cardStyle(card) {
        const firstMin = this.hours.first * 60;
        const top = (this.minutesOf(card.start) - firstMin) / SLOT_MIN;
        const height = Math.max((card.stop - card.start) / 60000 / SLOT_MIN, 0.75);
        const color = this.doctor(card.doctorId)?.color || "#6c757d";
        const width = 100 / card.lanes;
        let style = `--row:${top};--rows:${height};--c:${color};${card.statusColor ? `--s:${card.statusColor};` : ""}left:calc(${width * card.lane}% + 4px);width:calc(${width}% - 8px);`;
        const drag = this.state.drag;
        if (drag && drag.id === card.id) {
            style += `transform:translate(${drag.dx}px, ${drag.dy}px);`;
        }
        return style;
    }

    cardClass(card) {
        const q = this.state.query.trim().toLocaleLowerCase("tr");
        return [
            "o_apb_card", `is-${card.state}`,
            card.stop - card.start <= 30 * 60000 ? "is-short" : "",
            card.stop - card.start <= 60 * 60000 ? "is-compact" : "",
            q && !card.patient.toLocaleLowerCase("tr").includes(q) ? "is-dim" : "",
            this.state.drag?.id === card.id ? "is-dragging" : "",
            MOVABLE.includes(card.state) ? "is-movable" : "",
        ].join(" ");
    }

    shortName(name) {
        const parts = (name || "").trim().split(/\s+/);
        return parts.length > 1 ? `${parts[0]} ${parts[parts.length - 1][0]}.` : parts[0] || "";
    }

    timeRange(card) {
        return `${card.start.toFormat("HH:mm")} – ${card.stop.toFormat("HH:mm")}`;
    }

    stateInfo(state) {
        return STATE_INFO[state] || STATE_INFO.draft;
    }

    cardTitle(card) {
        const doctor = this.doctor(card.doctorId);
        return [
            card.patient,
            `${this.timeRange(card)} · ${this.stateInfo(card.state).label}`,
            card.detail || TYPE_LABELS[card.type] || "",
            this.state.mode !== "day" && doctor ? doctor.name : "",
            card.room ? `Oda: ${card.room}` : "",
            card.status ? `Durum: ${card.status}` : "",
            card.packaged ? "Paket seansı" : "",
            card.deposit === "paid" ? "Kapora ödendi" : card.deposit === "requested" ? "Kapora bekleniyor" : "",
        ].filter(Boolean).join("\n");
    }

    get nowStyle() {
        const now = this.state.now;
        const { first, last } = this.hours;
        const minutes = this.minutesOf(now);
        if (minutes < first * 60 || minutes >= last * 60) {
            return null;
        }
        return `--row:${(minutes - first * 60) / SLOT_MIN}`;
    }

    showNowIn(column) {
        return this.nowStyle && column.day.hasSame(this.state.now, "day");
    }

    toggleDoctor(id) {
        const index = this.state.hidden.indexOf(id);
        if (index >= 0) {
            this.state.hidden.splice(index, 1);
        } else {
            this.state.hidden.push(id);
        }
        this.loadMonth();
    }

    get stats() {
        const items = this.shownAppointments;
        return {
            total: items.length,
            confirmed: items.filter((a) => a.state === "confirmed").length,
            done: items.filter((a) => a.state === "done").length,
            draft: items.filter((a) => a.state === "draft").length,
        };
    }

    // ------------------------------------------------------------------
    // Open / create
    // ------------------------------------------------------------------

    openAppointment(card) {
        if (this.justDragged) {
            return;
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "dental.appointment",
            res_id: card.id,
            views: [[false, "form"]],
            target: "new",
        }, { onClose: () => this.load() });
    }

    newAppointment(doctorId = null, start = null, roomId = null) {
        const context = {};
        if (roomId) {
            context.default_room_id = roomId;
        }
        if (doctorId) {
            context.default_doctor_id = doctorId;
        }
        if (start) {
            context.default_start_datetime = serializeDateTime(start);
            context.default_stop_datetime = serializeDateTime(start.plus({ minutes: SLOT_MIN }));
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "dental.appointment",
            views: [[false, "form"]],
            target: "new",
            context,
        }, { onClose: () => this.load() });
    }

    onColumnClick(ev, column) {
        if (ev.target.closest(".o_apb_card") || this.justDragged) {
            return;
        }
        const rect = ev.currentTarget.getBoundingClientRect();
        const slotPx = rect.height / this.rows.length;
        const index = Math.floor((ev.clientY - rect.top) / slotPx);
        const start = column.day.startOf("day").plus({ minutes: this.hours.first * 60 + index * SLOT_MIN });
        this.newAppointment(column.doctorId, start, column.roomId || null);
    }

    openList() {
        this.action.doAction("dentistclinic.action_dental_appointment");
    }

    // ------------------------------------------------------------------
    // Drag to reschedule (draft / confirmed only)
    // ------------------------------------------------------------------

    onCardPointerDown(ev, card) {
        if (ev.button !== 0 || !MOVABLE.includes(card.state)) {
            return;
        }
        this.dragData = { card, x: ev.clientX, y: ev.clientY, active: false };
    }

    _onPointerMove(ev) {
        const data = this.dragData;
        if (!data) {
            return;
        }
        const dx = ev.clientX - data.x;
        const dy = ev.clientY - data.y;
        if (!data.active && Math.hypot(dx, dy) < 8) {
            return;
        }
        data.active = true;
        const body = document.querySelector(".o_apb_col-body");
        const slotPx = body ? body.getBoundingClientRect().height / this.rows.length : 36;
        const snapPx = slotPx * SNAP_MIN / SLOT_MIN;
        const snappedDy = Math.round(dy / snapPx) * snapPx;
        this.state.drag = { id: data.card.id, dx, dy: snappedDy };
        data.minutes = Math.round(dy / snapPx) * SNAP_MIN;
        const under = document.elementsFromPoint(ev.clientX, ev.clientY).find((el) => el.dataset?.apbColumn);
        data.column = under ? under.dataset.apbColumn : null;
    }

    async _onPointerUp() {
        const data = this.dragData;
        this.dragData = null;
        if (!data || !data.active) {
            this.state.drag = null;
            return;
        }
        this.justDragged = true;
        setTimeout(() => (this.justDragged = false), 50);
        const card = data.card;
        const column = this.columns.find((c) => c.key === data.column);
        this.state.drag = null;
        if (!column) {
            return;
        }
        const duration = card.stop.diff(card.start);
        let start = card.start.plus({ minutes: data.minutes || 0 });
        if (this.state.mode === "week") { // week view: the column is a day
            start = column.day.startOf("day").plus({ minutes: this.minutesOf(start) });
        }
        const doctorId = column.doctorId ?? card.doctorId;
        const roomId = this.state.mode === "rooms" ? column.roomId : card.roomId;
        if (start.equals(card.start) && doctorId === card.doctorId && roomId === card.roomId) {
            return;
        }
        try {
            await this.orm.write("dental.appointment", [card.id], {
                start_datetime: serializeDateTime(start),
                stop_datetime: serializeDateTime(start.plus(duration)),
                doctor_id: doctorId,
                room_id: roomId || false,
            });
            const doctor = this.doctor(doctorId);
            this.notification.add(`${card.patient}: ${start.setLocale("tr").toFormat("d LLL HH:mm")}${doctor ? " · " + doctor.name : ""}`,
                { type: "success", title: "Randevu taşındı" });
        } finally { // an overlap is refused by the server, which shows its own message
            await this.load();
        }
    }
}

registry.category("actions").add("dentistclinic.appointment_board", AppointmentBoard);
