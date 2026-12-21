/** @odoo-module **/

import { Component, onMounted, onWillStart, onWillUnmount, useRef, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { user } from "@web/core/user";
import { PERMANENT, PRIMARY, toothInfo } from "../odontogram/odontogram_field";

/**
 * Hızlı Fiyat — a till-like quote screen.
 *
 * Teeth are selected on a mini chart; tapping a procedure tile adds one line
 * per selected tooth (or one line for procedures that are not per tooth).
 * The ticket is priced in the chosen currency (fixed tourist prices or the
 * converted TRY price), checked against the user's discount limit, then
 * turned into a treatment plan, booked into a free slot and shared
 * (WhatsApp text, PDF, or a full-screen presentation for the patient).
 */

let lineSeq = 0;

// Category icons by keyword (Font Awesome 4); unknown categories get a generic icon.
const CATEGORY_ICONS = [
    [/teşhis|muayene|röntgen|tani|tanı/, "fa-stethoscope"],
    [/koruyucu|önleyici|profilaksi/, "fa-shield"],
    [/cerrahi|çekim/, "fa-scissors"],
    [/implant/, "fa-thumb-tack"],
    [/protez|protetik|kron|köprü/, "fa-cubes"],
    [/endodonti|kanal/, "fa-crosshairs"],
    [/restoratif|dolgu/, "fa-wrench"],
    [/estetik|beyazlatma|gülüş/, "fa-star-o"],
    [/periodont|diş eti/, "fa-leaf"],
    [/ortodonti|tel|plak/, "fa-sliders"],
    [/pedodonti|çocuk|süt/, "fa-child"],
];

function toUtcString(date) {
    return date.toISOString().slice(0, 10);
}

export class QuickPrice extends Component {
    static template = "dentistclinic.QuickPrice";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.searchRef = useRef("search");
        this.state = useState({
            loading: true,
            setup: null,
            catalog: { categories: [], procedures: [], currency: null },
            currencyId: null,
            category: "all",
            query: "",
            dentition: "permanent",
            selected: [],
            lines: [],
            globalDiscount: 0,
            patient: null,
            patientQuery: "",
            patientResults: [],
            newPatient: null,
            plan: null,
            step: "quote", // quote | book | done
            doctorId: null,
            day: toUtcString(new Date(Date.now() + 86400000)),
            slots: [],
            slotsLoading: false,
            booking: null,
            presenting: false,
            busy: false,
            lead: null, // CRM record the quote is prepared for
            quotes: [], // latest version of each quote of that record
            revise: null, // {id, label}: saving creates the next version of this quote
            sort: null, // {field: "name"|"price", dir: 1|-1}
            history: [], // teeth (FDI strings) with applied treatments of the patient
            recent: null, // procedure id just added (row flash)
        });
        this.drag = null; // {add: bool} while a pointer drag selects teeth
        this.onPointerUp = () => (this.drag = null);
        this.onKeydown = (ev) => this._onKeydown(ev);

        onWillStart(async () => {
            const setup = await this.orm.call("dental.quick.price", "get_setup", []);
            this.state.setup = setup;
            const companyCurrency = setup.currencies.find((c) => c.name === setup.company_currency) || setup.currencies[0];
            this.state.currencyId = companyCurrency?.id;
            this.state.doctorId = setup.doctors[0]?.id || null;
            await this.loadCatalog();
            const params = this.props.action?.params || {};
            const patientId = params.patient_id || this.props.action?.context?.default_patient_id;
            if (patientId) {
                this.state.patient = await this.orm.call("dental.quick.price", "get_patient", [patientId]);
                await this.loadHistory();
            }
            if (params.lead_id) {
                await this.loadLead(params.lead_id);
            }
            if (params.plan_id) {
                await this.loadQuote(params.plan_id);
            }
            this.state.loading = false;
        });
        onMounted(() => {
            document.addEventListener("keydown", this.onKeydown);
            document.addEventListener("pointerup", this.onPointerUp);
        });
        onWillUnmount(() => {
            document.removeEventListener("keydown", this.onKeydown);
            document.removeEventListener("pointerup", this.onPointerUp);
        });
    }

    // ------------------------------------------------------------------
    // Catalogue / currency
    // ------------------------------------------------------------------

    async loadCatalog() {
        this.state.catalog = await this.orm.call("dental.quick.price", "get_catalog", [this.state.currencyId]);
        // Reprice the ticket in the new currency.
        const prices = new Map(this.state.catalog.procedures.map((p) => [p.id, p]));
        for (const line of this.state.lines) {
            const procedure = prices.get(line.procedureId);
            if (procedure) {
                line.price = procedure.price;
                line.converted = procedure.converted;
            }
        }
    }

    async setCurrency(id) {
        if (id === this.state.currencyId || this.state.plan) {
            return;
        }
        this.state.currencyId = id;
        await this.loadCatalog();
    }

    get currency() {
        return this.state.catalog.currency || { name: "TRY", decimals: 2 };
    }

    money(amount) {
        try {
            return new Intl.NumberFormat(document.documentElement.lang || "tr-TR", {
                style: "currency",
                currency: this.currency.name,
                minimumFractionDigits: this.currency.decimals,
                maximumFractionDigits: this.currency.decimals,
            }).format(amount || 0);
        } catch {
            return `${(amount || 0).toFixed(2)} ${this.currency.name}`;
        }
    }

    get selectedDentition() {
        const kinds = new Set(this.state.selected.map((n) => (Math.floor(n / 10) >= 5 ? "primary" : "permanent")));
        return kinds.size === 1 ? [...kinds][0] : kinds.size ? "mixed" : null;
    }

    get visibleProcedures() {
        const q = this.state.query.trim().toLocaleLowerCase("tr");
        const list = this.state.catalog.procedures.filter((p) =>
            (this.state.category === "all" || p.category_id === this.state.category)
            && (!q || p.name.toLocaleLowerCase("tr").includes(q)));
        const sort = this.state.sort;
        if (sort) {
            list.sort((a, b) => sort.field === "price"
                ? ((a.price || 0) - (b.price || 0)) * sort.dir
                : a.name.localeCompare(b.name, "tr") * sort.dir);
        }
        return list;
    }

    /** Cycle a column: ascending -> descending -> catalogue order. */
    toggleSort(field) {
        const sort = this.state.sort;
        if (!sort || sort.field !== field) {
            this.state.sort = { field, dir: 1 };
        } else if (sort.dir === 1) {
            this.state.sort = { field, dir: -1 };
        } else {
            this.state.sort = null;
        }
    }

    sortIcon(field) {
        const sort = this.state.sort;
        if (!sort || sort.field !== field) {
            return "fa-sort o_qp__sort-idle";
        }
        return sort.dir === 1 ? "fa-sort-asc" : "fa-sort-desc";
    }

    categoryIcon(category) {
        const name = (category?.name || "").toLocaleLowerCase("tr");
        return (CATEGORY_ICONS.find(([re]) => re.test(name)) || [null, "fa-circle-o"])[1];
    }

    categoryCount(categoryId) {
        return this.state.catalog.procedures.filter((p) => p.category_id === categoryId).length;
    }

    procedureIcon(procedureId) {
        const procedure = this.state.catalog.procedures.find((p) => p.id === procedureId);
        const category = procedure && this.state.catalog.categories.find((c) => c.id === procedure.category_id);
        return this.categoryIcon(category);
    }

    procedureAllowed(procedure) {
        const kind = this.selectedDentition;
        if (!kind || procedure.dentition === "all") {
            return true;
        }
        return kind !== "mixed" && procedure.dentition === kind;
    }

    // ------------------------------------------------------------------
    // Mini chart
    // ------------------------------------------------------------------

    get arches() {
        return this.state.dentition === "primary" ? PRIMARY : PERMANENT;
    }

    tooth(number) {
        return toothInfo(number);
    }

    toothClass(number) {
        const key = String(number);
        return [
            "o_qp_tooth",
            this.state.selected.includes(number) ? "is-selected" : "",
            this.state.lines.some((l) => l.tooth === key) ? "is-used" : "",
            this.state.history.includes(key) ? "is-treated" : "",
        ].join(" ");
    }

    toothTitle(number) {
        const key = String(number);
        const parts = [toothInfo(number).label];
        const planned = this.state.lines.filter((l) => l.tooth === key).map((l) => l.name);
        if (planned.length) {
            parts.push(`Bu teklifte: ${planned.join(", ")}`);
        }
        if (this.state.history.includes(key)) {
            parts.push("Daha önce tedavi görmüş");
        }
        return parts.join("\n");
    }

    get selectedLabel() {
        return [...this.state.selected].sort((a, b) => a - b).join(", ");
    }

    setToothSelected(number, add) {
        const index = this.state.selected.indexOf(number);
        if (add && index < 0) {
            this.state.selected.push(number);
        } else if (!add && index >= 0) {
            this.state.selected.splice(index, 1);
        }
    }

    toggleTooth(number) {
        if (!this.state.plan) {
            this.setToothSelected(number, !this.state.selected.includes(number));
        }
    }

    /** Press on a tooth toggles it; dragging over other teeth applies the same change. */
    onToothPointerDown(ev, number) {
        if (this.state.plan || ev.button !== 0) {
            return;
        }
        ev.preventDefault();
        ev.currentTarget.releasePointerCapture?.(ev.pointerId); // let pointerenter fire on the next teeth
        const add = !this.state.selected.includes(number);
        this.drag = { add };
        this.setToothSelected(number, add);
    }

    onToothPointerEnter(number) {
        if (this.drag && !this.state.plan) {
            this.setToothSelected(number, this.drag.add);
        }
    }

    onToothKeydown(ev, number) {
        if (ev.key === "Enter" || ev.key === " ") {
            ev.preventDefault();
            this.toggleTooth(number);
        }
    }

    selectArch(which) {
        if (this.state.plan) {
            return;
        }
        const arches = this.arches;
        const teeth = which === "upper" ? arches.upper.flat()
            : which === "lower" ? arches.lower.flat()
                : [...arches.upper.flat(), ...arches.lower.flat()];
        const allSelected = teeth.every((n) => this.state.selected.includes(n));
        for (const number of teeth) {
            this.setToothSelected(number, !allSelected);
        }
    }

    setDentition(value) {
        this.state.dentition = value;
        this.state.selected = [];
    }

    clearSelection() {
        this.state.selected = [];
    }

    // ------------------------------------------------------------------
    // Ticket
    // ------------------------------------------------------------------

    addProcedure(procedure) {
        if (this.state.plan) {
            this.notification.add("Bu teklif plana aktarıldı. Değişiklik için yeni teklif başlatın.", { type: "warning" });
            return;
        }
        if (!this.procedureAllowed(procedure)) {
            this.notification.add(
                procedure.dentition === "primary" ? "Bu işlem süt dişleri içindir." : "Bu işlem daimi dişler içindir.",
                { type: "warning" });
            return;
        }
        const teeth = procedure.per_tooth ? [...this.state.selected].sort((a, b) => a - b) : [];
        if (procedure.per_tooth && !teeth.length) {
            this.notification.add(`"${procedure.name}" diş bazında uygulanır: önce şemadan diş seçin.`, { type: "info" });
            return;
        }
        for (const tooth of teeth.length ? teeth : [null]) {
            this.state.lines.push({
                key: ++lineSeq,
                procedureId: procedure.id,
                name: procedure.name,
                tooth: tooth ? String(tooth) : "",
                price: procedure.price,
                converted: procedure.converted,
                discount: 0,
                duration: procedure.duration || 0.5,
            });
        }
        if (procedure.per_tooth) {
            this.state.selected = [];
        }
        this.state.recent = procedure.id;
        clearTimeout(this.recentTimer);
        this.recentTimer = setTimeout(() => (this.state.recent = null), 700);
    }

    /** Ticket lines of the same procedure, price and discount shown as one item. */
    get groups() {
        const groups = new Map();
        for (const line of this.state.lines) {
            const key = `${line.procedureId}|${line.price}|${line.discount}`;
            let group = groups.get(key);
            if (!group) {
                group = {
                    key, procedureId: line.procedureId, name: line.name, icon: this.procedureIcon(line.procedureId),
                    discount: line.discount, converted: line.converted, lines: [], teeth: [], base: 0, total: 0,
                };
                groups.set(key, group);
            }
            group.lines.push(line);
            if (line.tooth) {
                group.teeth.push({ key: line.key, tooth: line.tooth });
            }
            group.base += line.price;
            group.total += this.lineTotal(line);
        }
        for (const group of groups.values()) {
            group.teeth.sort((a, b) => Number(a.tooth) - Number(b.tooth));
        }
        return [...groups.values()];
    }

    setGroupDiscount(group, value) {
        for (const line of group.lines) {
            this.setLineDiscount(line, value);
        }
    }

    removeGroup(group) {
        if (this.state.plan) {
            return;
        }
        const keys = new Set(group.lines.map((l) => l.key));
        this.state.lines = this.state.lines.filter((l) => !keys.has(l.key));
    }

    removeLine(key) {
        if (this.state.plan) {
            return;
        }
        const index = this.state.lines.findIndex((l) => l.key === key);
        if (index >= 0) {
            this.state.lines.splice(index, 1);
        }
    }

    setLineDiscount(line, value) {
        line.discount = Math.min(Math.max(parseFloat(value) || 0, 0), 100);
    }

    setGlobalDiscount(value) {
        this.state.globalDiscount = Math.min(Math.max(parseFloat(value) || 0, 0), 100);
    }

    isPrimaryTooth(tooth) {
        return parseInt(tooth, 10) >= 50;
    }

    lineTotal(line) {
        return line.price * (1 - line.discount / 100);
    }

    get subtotal() {
        return this.state.lines.reduce((sum, line) => sum + this.lineTotal(line), 0);
    }

    get globalDiscountAmount() {
        return this.subtotal * this.state.globalDiscount / 100;
    }

    get total() {
        return this.subtotal - this.globalDiscountAmount;
    }

    get totalDuration() {
        return this.state.lines.reduce((sum, line) => sum + (line.duration || 0), 0);
    }

    get durationLabel() {
        const minutes = Math.round(this.totalDuration * 60);
        return minutes >= 60 ? `${Math.floor(minutes / 60)} sa ${minutes % 60 ? `${minutes % 60} dk` : ""}`.trim() : `${minutes} dk`;
    }

    get maxDiscount() {
        return this.state.setup?.max_discount ?? 0;
    }

    get discountError() {
        const limit = this.maxDiscount;
        if ([this.state.globalDiscount, ...this.state.lines.map((l) => l.discount)].some((d) => d > limit + 1e-6)) {
            return `En fazla %${limit} indirim yapabilirsiniz; daha yüksek indirim için yönetici gerekir.`;
        }
        return "";
    }

    get hasConverted() {
        return this.state.lines.some((l) => l.converted);
    }

    get canSubmit() {
        return this.state.lines.length && (this.state.patient || this.state.lead) && !this.discountError && !this.state.busy;
    }

    // ------------------------------------------------------------------
    // CRM record / quote versions
    // ------------------------------------------------------------------

    async loadLead(leadId) {
        const data = await this.orm.call("dental.quick.price", "get_lead", [leadId]);
        if (!data) {
            return;
        }
        this.state.lead = data.lead;
        this.state.quotes = data.quotes;
        if (data.patient && !this.state.patient) {
            this.state.patient = data.patient;
            await this.loadHistory();
        }
    }

    /** Load a saved quote into the ticket; saving it creates the next version. */
    async loadQuote(planId) {
        const ticket = await this.orm.call("dental.quick.price", "get_plan_ticket", [planId]);
        if (ticket.currency_id && ticket.currency_id !== this.state.currencyId) {
            this.state.currencyId = ticket.currency_id;
            await this.loadCatalog();
        }
        const converted = new Map(this.state.catalog.procedures.map((p) => [p.id, p.converted]));
        Object.assign(this.state, {
            lines: ticket.lines.map((line) => ({
                key: ++lineSeq,
                procedureId: line.procedure_id,
                name: line.name,
                tooth: line.tooth,
                price: line.price,
                converted: converted.get(line.procedure_id) || false,
                discount: line.discount,
                duration: line.duration,
            })),
            globalDiscount: ticket.global_discount || 0,
            doctorId: ticket.doctor_id || this.state.doctorId,
            dentition: ticket.dentition === "primary" ? "primary" : "permanent",
            selected: [], plan: null, step: "quote", booking: null,
            revise: ticket.revisable ? { id: ticket.id, label: ticket.label } : null,
        });
        if (!ticket.revisable) {
            this.notification.add(`${ticket.label} onaylanmış; kaydedince yeni numaralı bir teklif oluşur.`, { type: "info" });
        }
    }

    async onQuoteChange(ev) {
        const planId = parseInt(ev.target.value);
        if (planId) {
            await this.loadQuote(planId);
        } else {
            this.newTicket();
        }
    }

    backToLead() {
        if (this.state.lead) {
            this.action.doAction({
                type: "ir.actions.act_window",
                res_model: "crm.lead",
                res_id: this.state.lead.id,
                views: [[false, "form"]],
            });
        }
    }

    newTicket() {
        Object.assign(this.state, {
            lines: [], selected: [], globalDiscount: 0, plan: null, step: "quote",
            slots: [], booking: null, presenting: false, revise: null,
        });
    }

    // ------------------------------------------------------------------
    // Patient
    // ------------------------------------------------------------------

    async onPatientInput(ev) {
        const query = ev.target.value;
        this.state.patientQuery = query;
        if (query.trim().length < 2) {
            this.state.patientResults = [];
            return;
        }
        const results = await this.orm.call("dental.quick.price", "search_patients", [query]);
        if (this.state.patientQuery === query) {
            this.state.patientResults = results;
        }
    }

    pickPatient(patient) {
        this.state.patient = patient;
        this.state.patientQuery = "";
        this.state.patientResults = [];
        this.state.newPatient = null;
        this.loadHistory();
    }

    clearPatient() {
        if (!this.state.plan) {
            this.state.patient = null;
            this.state.history = [];
        }
    }

    /** Teeth with applied (done or invoiced) treatments, shown grey on the chart. */
    async loadHistory() {
        const patientId = this.state.patient?.id;
        if (!patientId) {
            this.state.history = [];
            return;
        }
        try {
            const rows = await this.orm.searchRead("dental.treatment.line",
                [["patient_id", "=", patientId], ["state", "in", ["done", "invoiced"]], ["tooth_number", "!=", false]],
                ["tooth_number"]);
            if (this.state.patient?.id === patientId) {
                this.state.history = [...new Set(rows.map((r) => String(r.tooth_number).trim()))];
            }
        } catch {
            this.state.history = []; // no read access: the chart simply shows no history
        }
    }

    startNewPatient() {
        const query = this.state.patientQuery.trim();
        const looksLikePhone = /^[+\d\s()-]{5,}$/.test(query);
        this.state.newPatient = { name: looksLikePhone ? "" : query, phone: looksLikePhone ? query : "" };
        this.state.patientResults = [];
    }

    async saveNewPatient() {
        const { name, phone } = this.state.newPatient || {};
        if (!(name || "").trim()) {
            this.notification.add("Hasta adını yazın.", { type: "warning" });
            return;
        }
        const patient = await this.orm.call("dental.quick.price", "create_patient", [name, phone]);
        this.pickPatient(patient);
        this.notification.add(`${patient.name} hasta olarak eklendi.`, { type: "success" });
    }

    // ------------------------------------------------------------------
    // Plan / sharing / booking
    // ------------------------------------------------------------------

    async ensurePlan() {
        if (this.state.plan) {
            return this.state.plan;
        }
        if (!this.state.patient && !this.state.lead) {
            this.notification.add("Önce hastayı seçin ya da yeni hasta ekleyin.", { type: "warning" });
            return null;
        }
        if (this.discountError) {
            this.notification.add(this.discountError, { type: "danger" });
            return null;
        }
        this.state.busy = true;
        try {
            this.state.plan = await this.orm.call("dental.quick.price", "create_plan", [{
                patient_id: this.state.patient?.id || false,
                lead_id: this.state.lead?.id || false,
                revise_plan_id: this.state.revise?.id || false,
                currency_id: this.state.currencyId,
                global_discount: this.state.globalDiscount,
                doctor_id: this.state.doctorId,
                dentition: this.state.lines.some((l) => l.tooth && Number(l.tooth) >= 50)
                    ? (this.state.lines.some((l) => l.tooth && Number(l.tooth) < 50) ? "mixed" : "primary")
                    : "permanent",
                lines: this.state.lines.map((l) => ({
                    procedure_id: l.procedureId,
                    tooth_number: l.tooth,
                    price_unit: l.price,
                    discount: l.discount,
                    duration: l.duration,
                })),
            }]);
            this.notification.add(
                this.state.revise ? `Teklifin yeni sürümü kaydedildi: ${this.state.plan.name}` : `Tedavi planı ${this.state.plan.name} oluşturuldu.`,
                { type: "success" });
            if (this.state.lead) {
                await this.loadLead(this.state.lead.id);
            }
            return this.state.plan;
        } finally {
            this.state.busy = false;
        }
    }

    /** Save the quote (or its new version) and stay on the screen to send it. */
    async saveQuote() {
        await this.ensurePlan();
    }

    async sendWhatsapp() {
        const plan = await this.ensurePlan();
        if (!plan) {
            return;
        }
        const share = await this.orm.call("dental.quick.price", "get_share", [plan.id]);
        if (!share.has_phone) {
            this.notification.add("Hastanın telefonu yok: WhatsApp'ta alıcıyı seçmeniz gerekecek.", { type: "warning" });
        }
        window.open(share.whatsapp_url, "_blank", "noopener");
    }

    async openPdf() {
        const plan = await this.ensurePlan();
        if (plan) {
            const share = await this.orm.call("dental.quick.price", "get_share", [plan.id]);
            window.open(share.report_url, "_blank", "noopener");
        }
    }

    async openPlan() {
        const plan = await this.ensurePlan();
        if (plan) {
            this.action.doAction({
                type: "ir.actions.act_window",
                res_model: "dental.treatment.plan",
                res_id: plan.id,
                views: [[false, "form"]],
            });
        }
    }

    async startBooking() {
        const plan = await this.ensurePlan();
        if (!plan) {
            return;
        }
        if (!this.state.doctorId) {
            this.notification.add("Tanımlı hekim yok.", { type: "warning" });
            return;
        }
        this.state.step = "book";
        await this.loadSlots();
    }

    async loadSlots() {
        if (!this.state.doctorId || !this.state.day) {
            this.state.slots = [];
            return;
        }
        this.state.slotsLoading = true;
        try {
            this.state.slots = await this.orm.call("dental.quick.price", "get_slots",
                [this.state.doctorId, this.state.day, this.totalDuration]);
        } finally {
            this.state.slotsLoading = false;
        }
    }

    async setDoctor(ev) {
        this.state.doctorId = parseInt(ev.target.value) || null;
        await this.loadSlots();
    }

    async setDay(ev) {
        this.state.day = ev.target.value;
        await this.loadSlots();
    }

    async shiftDay(days) {
        const date = new Date(`${this.state.day}T12:00:00`);
        date.setDate(date.getDate() + days);
        this.state.day = toUtcString(date);
        await this.loadSlots();
    }

    get dayLabel() {
        try {
            return new Date(`${this.state.day}T12:00:00`).toLocaleDateString(document.documentElement.lang || "tr-TR",
                { weekday: "long", day: "numeric", month: "long" });
        } catch {
            return this.state.day;
        }
    }

    async book(slot) {
        this.state.busy = true;
        try {
            this.state.booking = await this.orm.call("dental.quick.price", "book_first_session",
                [this.state.plan.id, this.state.doctorId, slot.start]);
            this.state.step = "done";
        } catch (error) {
            await this.loadSlots();
            throw error;
        } finally {
            this.state.busy = false;
        }
    }

    openAppointment() {
        if (this.state.booking?.appointment_id) {
            this.action.doAction({
                type: "ir.actions.act_window",
                res_model: "dental.appointment",
                res_id: this.state.booking.appointment_id,
                views: [[false, "form"]],
            });
        }
    }

    present(open = true) {
        this.state.presenting = open && this.state.lines.length > 0;
    }

    _onKeydown(ev) {
        if (ev.key === "Escape") {
            if (this.state.presenting) {
                this.state.presenting = false;
            } else if (this.state.step === "book") {
                this.state.step = "quote";
            } else if (!["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) {
                this.state.selected = [];
            }
        } else if (ev.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) {
            ev.preventDefault();
            this.searchRef.el?.focus();
        }
    }

    onSearchKeydown(ev) {
        if (ev.key === "Enter") {
            const first = this.visibleProcedures.find((p) => this.procedureAllowed(p));
            if (first) {
                this.addProcedure(first);
            }
        }
    }
}

registry.category("actions").add("dentistclinic.quick_price", QuickPrice);

// ----------------------------------------------------------------------
// Systray button
// ----------------------------------------------------------------------

export class QuickPriceSystray extends Component {
    static template = "dentistclinic.QuickPriceSystray";
    static props = {};

    setup() {
        this.action = useService("action");
        this.state = useState({ allowed: false });
        onWillStart(async () => {
            this.state.allowed = await user.hasGroup("dentistclinic.group_dentistclinic_user");
        });
    }

    open() {
        this.action.doAction({
            type: "ir.actions.client",
            tag: "dentistclinic.quick_price",
            name: "Hızlı Fiyat",
        });
    }
}

registry.category("systray").add("dentistclinic.quick_price", { Component: QuickPriceSystray }, { sequence: 40 });
