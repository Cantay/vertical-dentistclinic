"""Dashboard tabs beyond the clinic overview: leads, funnel, revenue, health
tourism, online consultations and clinic efficiency.

Each tab is loaded on demand through ``get_dashboard_section``. Amounts are
converted to the company currency and returned both as numbers and as
formatted strings so the client does no currency maths.
"""
from collections import defaultdict
from datetime import datetime, time, timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.tools.misc import format_amount

from .crm_lead import DENTAL_FORM_SOURCES

STALE_NEW_HOURS = 24
STUCK_DAYS = 14
LOOKBACK_DAYS = 90


class DentalDashboard(models.AbstractModel):
    _inherit = 'dental.dashboard'

    # ------------------------------------------------------------------
    # Entry point
    # ------------------------------------------------------------------
    @api.model
    def get_dashboard_section(self, section, company_id=None):
        method = {
            'leads': self._section_leads,
            'funnel': self._section_funnel,
            'revenue': self._section_revenue,
            'tourism': self._section_tourism,
            'consultations': self._section_consultations,
            'efficiency': self._section_efficiency,
        }.get(section)
        if not method:
            return {}
        company = self.env['res.company'].browse(company_id) if company_id else self.env.company
        ctx = self._dash_context(company_id, company)
        try:
            return method(ctx)
        except AccessError:
            return {'forbidden': True}

    @api.model
    def _dash_context(self, company_id, company):
        now = fields.Datetime.now()
        today = fields.Date.context_today(self)
        month_start = today.replace(day=1)
        prev_month_start = (month_start - timedelta(days=1)).replace(day=1)
        return {
            'company': company,
            'currency': company.currency_id,
            'cdom': [('company_id', '=', company_id)] if company_id else [],
            'now': now,
            'today': today,
            'month_start': month_start,
            'month_start_dt': datetime.combine(month_start, time.min),
            'prev_month_start_dt': datetime.combine(prev_month_start, time.min),
            'lookback_dt': now - timedelta(days=LOOKBACK_DAYS),
        }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _money(self, ctx, amount):
        return {'value': round(amount or 0.0, 2), 'label': format_amount(self.env, amount or 0.0, ctx['currency'])}

    def _convert(self, ctx, amount, currency, date=None):
        if not amount:
            return 0.0
        if not currency or currency == ctx['currency']:
            return amount
        return currency._convert(amount, ctx['currency'], ctx['company'], date or ctx['today'])

    @staticmethod
    def _pct(part, whole):
        return round(part * 100.0 / whole, 1) if whole else 0.0

    @staticmethod
    def _bars(rows, key='count'):
        """Add a 0-100 'width' to each row relative to the largest value."""
        top = max((r[key] for r in rows), default=0) or 1
        for r in rows:
            r['width'] = round(r[key] * 100.0 / top, 1)
        return rows

    def _leads(self):
        return self.env['crm.lead'].with_context(active_test=False)

    @staticmethod
    def _lead_outcome(lead):
        if not lead.active:
            return 'lost'
        if lead.stage_id.is_won:
            return 'won'
        return 'open'

    def _lead_row(self, lead, ctx):
        age = ctx['now'] - lead.create_date
        return {
            'id': lead.id,
            'name': lead.name,
            'stage': lead.stage_id.name or '',
            'source': dict(DENTAL_FORM_SOURCES).get(lead.dental_form_source, lead.source_id.name or ''),
            'age_hours': int(age.total_seconds() // 3600),
            'age_days': age.days,
            'user': lead.user_id.name or '',
        }

    # ------------------------------------------------------------------
    # Leads & forms
    # ------------------------------------------------------------------
    def _section_leads(self, ctx):
        Lead = self._leads()
        base = ctx['cdom'] + [('dental_form_source', '!=', False)]

        def by_source(domain):
            return {src: count for src, count in Lead._read_group(domain, ['dental_form_source'], ['__count'])}

        this_month = by_source(base + [('create_date', '>=', ctx['month_start_dt'])])
        prev_month = by_source(base + [('create_date', '>=', ctx['prev_month_start_dt']),
                                       ('create_date', '<', ctx['month_start_dt'])])
        recent = Lead.search(base + [('create_date', '>=', ctx['lookback_dt'])])
        outcome = defaultdict(lambda: {'total': 0, 'won': 0, 'lost': 0})
        for lead in recent:
            row = outcome[lead.dental_form_source]
            row['total'] += 1
            res = self._lead_outcome(lead)
            if res != 'open':
                row[res] += 1

        sources = []
        for key, label in DENTAL_FORM_SOURCES:
            o = outcome[key]
            sources.append({
                'key': key, 'label': label,
                'count': this_month.get(key, 0), 'prev': prev_month.get(key, 0),
                'total_90': o['total'], 'won_90': o['won'],
                'conversion': self._pct(o['won'], o['total']),
            })
        self._bars(sources)

        # First response: first stage change or first message by an internal user.
        response_hours = self._first_response_hours(recent)
        hours = sorted(response_hours.values())
        within_24 = sum(1 for h in hours if h <= 24)

        # New requests still untouched after STALE_NEW_HOURS.
        first_stage = self.env['crm.stage'].search([], order='sequence, id', limit=1)
        stale = Lead.with_context(active_test=True).search(ctx['cdom'] + [
            ('stage_id', '=', first_stage.id),
            ('create_date', '<', ctx['now'] - timedelta(hours=STALE_NEW_HOURS)),
        ], order='create_date asc')

        # Marketing: budget, cost per lead / won patient, campaign sources.
        month_leads = Lead.search_count(ctx['cdom'] + [('create_date', '>=', ctx['month_start_dt'])])
        month_won = Lead.search_count(ctx['cdom'] + [('active', '=', True), ('stage_id.is_won', '=', True),
                                                     ('date_closed', '>=', ctx['month_start_dt'])])
        try:
            budget = float(self.env['ir.config_parameter'].sudo().get_param('dentistclinic.marketing_budget') or 0.0)
        except ValueError:
            budget = 0.0
        form_sources = [self.env['crm.lead']._dental_form_utm_source(k) for k, _l in DENTAL_FORM_SOURCES]
        form_source_ids = [s.id for s in form_sources if s]
        utm_rows = [
            {'label': source.name, 'count': count}
            for source, count in Lead._read_group(
                ctx['cdom'] + [('create_date', '>=', ctx['lookback_dt']), ('source_id', '!=', False),
                               ('source_id', 'not in', form_source_ids)],
                ['source_id'], ['__count'], order='__count desc', limit=8)
        ]
        campaign_rows = [
            {'label': campaign.name, 'count': count}
            for campaign, count in Lead._read_group(
                ctx['cdom'] + [('create_date', '>=', ctx['lookback_dt']), ('campaign_id', '!=', False)],
                ['campaign_id'], ['__count'], order='__count desc', limit=8)
        ]
        return {
            'sources': sources,
            'month_total': sum(this_month.values()),
            'prev_total': sum(prev_month.values()),
            'response': {
                'measured': len(hours),
                'avg_hours': round(sum(hours) / len(hours), 1) if hours else None,
                'median_hours': hours[len(hours) // 2] if hours else None,
                'within_24_pct': self._pct(within_24, len(hours)),
            },
            'stale': {
                'count': len(stale),
                'hours': STALE_NEW_HOURS,
                'stage_id': first_stage.id,
                'rows': [self._lead_row(lead, ctx) for lead in stale[:8]],
            },
            'marketing': {
                'budget': self._money(ctx, budget),
                'has_budget': bool(budget),
                'month_leads': month_leads,
                'month_won': month_won,
                'cost_per_lead': self._money(ctx, budget / month_leads) if budget and month_leads else None,
                'cost_per_won': self._money(ctx, budget / month_won) if budget and month_won else None,
                'utm_sources': self._bars(utm_rows),
                'campaigns': self._bars(campaign_rows),
            },
            'lookback_days': LOOKBACK_DAYS,
        }

    def _first_response_hours(self, leads):
        if not leads:
            return {}
        created = {lead.id: lead.create_date for lead in leads}
        first = {}
        stage_field = self.env['ir.model.fields']._get('crm.lead', 'stage_id')
        trackings = self.env['mail.tracking.value'].sudo()._read_group(
            [('field_id', '=', stage_field.id), ('mail_message_id.model', '=', 'crm.lead'),
             ('mail_message_id.res_id', 'in', list(created))],
            ['mail_message_id'], ['create_date:min'])
        for message, when in trackings:
            first[message.res_id] = min(first.get(message.res_id, when), when)
        internal_partners = self.env['res.users'].sudo().search([('share', '=', False)]).partner_id.ids
        messages = self.env['mail.message'].sudo()._read_group(
            [('model', '=', 'crm.lead'), ('res_id', 'in', list(created)),
             ('message_type', 'in', ('comment', 'email', 'email_outgoing')),
             ('author_id', 'in', internal_partners)],
            ['res_id'], ['create_date:min'])
        for res_id, when in messages:
            first[res_id] = min(first.get(res_id, when), when)
        hours = {}
        for lead_id, when in first.items():
            delta = (when - created[lead_id]).total_seconds() / 3600
            if delta > 0.02:  # ignore events written together with the lead
                hours[lead_id] = round(delta, 1)
        return hours

    # ------------------------------------------------------------------
    # Sales funnel
    # ------------------------------------------------------------------
    def _section_funnel(self, ctx):
        Lead = self._leads()
        stages = self.env['crm.stage'].search([], order='sequence, id')
        leads = Lead.search(ctx['cdom'] + [('create_date', '>=', ctx['lookback_dt']), ('type', '=', 'opportunity')])
        seq = {stage.id: stage.sequence for stage in stages}
        funnel, prev_reached = [], None
        for stage in stages:
            reached = sum(1 for lead in leads if seq.get(lead.stage_id.id, -1) >= stage.sequence)
            open_now = Lead.with_context(active_test=True).search_count(ctx['cdom'] + [('stage_id', '=', stage.id)])
            funnel.append({
                'id': stage.id, 'label': stage.name, 'count': reached, 'open_now': open_now,
                'step_rate': self._pct(reached, prev_reached) if prev_reached is not None else None,
            })
            prev_reached = reached
        self._bars(funnel)

        lost_rows = [
            {'label': reason.name if reason else 'Neden belirtilmemiş', 'count': count}
            for reason, count in Lead._read_group(
                ctx['cdom'] + [('active', '=', False), ('probability', '=', 0),
                               ('create_date', '>=', ctx['lookback_dt'])],
                ['lost_reason_id'], ['__count'], order='__count desc')
        ]
        stuck = Lead.with_context(active_test=True).search(ctx['cdom'] + [
            ('stage_id.is_won', '=', False),
            ('date_last_stage_update', '<', ctx['now'] - timedelta(days=STUCK_DAYS)),
        ], order='date_last_stage_update asc')
        stuck_by_stage = defaultdict(int)
        for lead in stuck:
            stuck_by_stage[lead.stage_id.name or '-'] += 1

        per_user = defaultdict(lambda: {'total': 0, 'open': 0, 'won': 0, 'lost': 0})
        for lead in leads:
            row = per_user[lead.user_id.name or 'Atanmamış']
            row['total'] += 1
            row[self._lead_outcome(lead)] += 1
        users = sorted(
            ({'label': name, **row, 'win_rate': self._pct(row['won'], row['won'] + row['lost'])}
             for name, row in per_user.items()),
            key=lambda r: -r['total'])
        return {
            'stages': funnel,
            'total': len(leads),
            'lost_reasons': self._bars(lost_rows),
            'stuck': {
                'count': len(stuck), 'days': STUCK_DAYS,
                'by_stage': self._bars([{'label': k, 'count': v} for k, v in stuck_by_stage.items()]),
                'rows': [dict(self._lead_row(lead, ctx), idle_days=(ctx['now'] - lead.date_last_stage_update).days)
                         for lead in stuck[:8]],
            },
            'users': users,
            'lookback_days': LOOKBACK_DAYS,
        }

    # ------------------------------------------------------------------
    # Revenue & quotes
    # ------------------------------------------------------------------
    def _plan_amount(self, ctx, plans):
        return sum(self._convert(ctx, plan.amount_total, plan.currency_id) for plan in plans)

    def _section_revenue(self, ctx):
        Plan = self.env['dental.treatment.plan']
        sent = Plan.search(ctx['cdom'] + [('create_date', '>=', ctx['month_start_dt']), ('state', '!=', 'cancelled')])
        confirmed = Plan.search(ctx['cdom'] + [('confirmed_date', '>=', ctx['month_start'])])
        expected = Plan.search(ctx['cdom'] + [('state', 'in', ('confirmed', 'in_progress'))])
        year_plans = Plan.search(ctx['cdom'] + [('state', '!=', 'cancelled'),
                                                ('create_date', '>=', ctx['now'] - timedelta(days=365))])
        avg_plan = self._plan_amount(ctx, year_plans) / len(year_plans) if year_plans else 0.0

        by_type = defaultdict(lambda: {'lines': 0, 'amount': 0.0})
        for line in year_plans.line_ids:
            label = line.procedure_id.categ_id.name or 'Diğer'
            by_type[label]['lines'] += 1
            by_type[label]['amount'] += self._convert(ctx, line.price_subtotal, line.currency_id)
        types = sorted((
            {'label': label, 'lines': row['lines'], 'count': row['amount'],
             'total': self._money(ctx, row['amount']), 'avg': self._money(ctx, row['amount'] / row['lines'])}
            for label, row in by_type.items() if row['lines']), key=lambda r: -r['count'])[:10]

        collections = None
        if 'account.move' in self.env:
            Move = self.env['account.move']
            inv_dom = ctx['cdom'] + [('move_type', '=', 'out_invoice'), ('state', '=', 'posted')]
            month = Move.search(inv_dom + [('invoice_date', '>=', ctx['month_start'])])
            invoiced = sum(month.mapped('amount_total_signed'))
            open_moves = Move.search(inv_dom + [('payment_state', 'not in', ('paid', 'in_payment', 'reversed'))])
            collections = {
                'invoiced': self._money(ctx, invoiced),
                'paid': self._money(ctx, invoiced - sum(month.mapped('amount_residual_signed'))),
                'paid_pct': self._pct(invoiced - sum(month.mapped('amount_residual_signed')), invoiced),
                'outstanding': self._money(ctx, sum(open_moves.mapped('amount_residual_signed'))),
                'outstanding_count': len(open_moves),
            }
        return {
            'sent': {'count': len(sent), 'amount': self._money(ctx, self._plan_amount(ctx, sent))},
            'confirmed': {'count': len(confirmed), 'amount': self._money(ctx, self._plan_amount(ctx, confirmed))},
            'expected': {'count': len(expected), 'amount': self._money(ctx, self._plan_amount(ctx, expected))},
            'avg_plan': self._money(ctx, avg_plan),
            'avg_plan_count': len(year_plans),
            'by_type': self._bars(types),
            'collections': collections,
            'currency': ctx['currency'].name,
        }

    # ------------------------------------------------------------------
    # Health tourism
    # ------------------------------------------------------------------
    def _section_tourism(self, ctx):
        Lead = self._leads()
        lead_countries = [
            {'label': country.name, 'count': count}
            for country, count in Lead._read_group(
                ctx['cdom'] + [('create_date', '>=', ctx['lookback_dt']), ('country_id', '!=', False)],
                ['country_id'], ['__count'], order='__count desc', limit=10)
        ]
        plans = self.env['dental.treatment.plan'].search(ctx['cdom'] + [
            ('state', '!=', 'cancelled'), ('create_date', '>=', ctx['now'] - timedelta(days=365))])
        patient_countries = defaultdict(set)
        for plan in plans:
            if plan.patient_id.country_id:
                patient_countries[plan.patient_id.country_id.name].add(plan.patient_id.id)
        patients = sorted(({'label': k, 'count': len(v)} for k, v in patient_countries.items()),
                          key=lambda r: -r['count'])[:10]

        arrivals = self.env['dental.travel.info'].search(ctx['cdom'] + [
            ('arrival_date', '>=', ctx['now']), ('arrival_date', '<', ctx['now'] + timedelta(days=14))],
            order='arrival_date asc')
        arrival_rows = [{
            'id': t.id,
            'patient': t.patient_id.name,
            'country': t.patient_id.country_id.name or '',
            'arrival': fields.Datetime.context_timestamp(self, t.arrival_date).strftime('%d.%m %H:%M'),
            'hotel': t.hotel_name or '',
            'transfer': t.needs_transfer,
            'translator': t.needs_translator,
        } for t in arrivals]

        events = self.env['dental.event'].search(ctx['cdom'] + [
            ('state', '!=', 'cancelled'), ('date_end', '>=', ctx['now'] - timedelta(days=180))],
            order='date_begin desc', limit=10)
        event_rows = []
        for event in events:
            requests = event.request_ids
            attended = requests.filtered(lambda r: r.state == 'attended')
            converted = requests.filtered(lambda r: r.crm_lead_id and r.crm_lead_id.active and r.crm_lead_id.stage_id.is_won)
            event_rows.append({
                'id': event.id, 'label': event.name,
                'date': fields.Datetime.context_timestamp(self, event.date_begin).strftime('%d.%m.%Y'),
                'city': event.city or '', 'requests': len(requests), 'attended': len(attended),
                'converted': len(converted), 'conversion': self._pct(len(converted), len(requests)),
            })

        agencies = defaultdict(lambda: {'patients': set(), 'revenue': 0.0, 'commission': 0.0, 'pending': 0.0})
        for com in self.env['dental.commission'].search(ctx['cdom']):
            row = agencies[com.agency_id.name or '-']
            row['patients'].add(com.patient_id.id)
            date = com.invoice_id.invoice_date
            row['revenue'] += self._convert(ctx, com.invoice_amount, com.currency_id, date)
            row['commission'] += self._convert(ctx, com.amount, com.currency_id, date)
            if com.state != 'paid':
                row['pending'] += self._convert(ctx, com.amount, com.currency_id, date)
        agency_rows = sorted(({
            'label': name, 'patients': len(row['patients']), 'count': row['revenue'],
            'revenue': self._money(ctx, row['revenue']), 'commission': self._money(ctx, row['commission']),
            'pending': self._money(ctx, row['pending']),
        } for name, row in agencies.items()), key=lambda r: -r['count'])
        return {
            'lead_countries': self._bars(lead_countries),
            'patient_countries': self._bars(patients),
            'arrivals': arrival_rows,
            'events': event_rows,
            'agencies': self._bars(agency_rows),
            'lookback_days': LOOKBACK_DAYS,
        }

    # ------------------------------------------------------------------
    # Online consultations
    # ------------------------------------------------------------------
    def _section_consultations(self, ctx):
        Consultation = self.env['dental.online.consultation']
        pending = Consultation.search_count(ctx['cdom'] + [('state', '=', 'pending')])
        upcoming = Consultation.search(ctx['cdom'] + [
            ('state', 'in', ('pending', 'confirmed')),
            ('requested_start', '>=', ctx['now']), ('requested_start', '<', ctx['now'] + timedelta(days=7))],
            order='requested_start asc')
        types = dict(Consultation._fields['request_type'].selection)
        langs = dict(Consultation._fields['preferred_language'].selection)
        states = dict(Consultation._fields['state'].selection)
        upcoming_rows = [{
            'id': c.id, 'patient': c.patient_id.name,
            'when': fields.Datetime.context_timestamp(self, c.requested_start).strftime('%d.%m %H:%M'),
            'type': types.get(c.request_type, ''), 'language': langs.get(c.preferred_language, ''),
            'state': states.get(c.state, ''), 'pending': c.state == 'pending',
            'doctor': c.doctor_id.name or '',
        } for c in upcoming]

        done = Consultation.search(ctx['cdom'] + [('state', '=', 'done'),
                                                  ('requested_start', '>=', ctx['now'] - timedelta(days=180))])
        Plan = self.env['dental.treatment.plan']
        converted = sum(1 for c in done if Plan.search_count([
            ('patient_id', '=', c.patient_id.id), ('state', '!=', 'cancelled'),
            ('create_date', '>=', c.requested_start)], limit=1))
        recent = ctx['cdom'] + [('create_date', '>=', ctx['lookback_dt'])]
        by_type = [{'label': types.get(k, k), 'count': n}
                   for k, n in Consultation._read_group(recent, ['request_type'], ['__count'], order='__count desc')]
        by_lang = [{'label': langs.get(k, k), 'count': n}
                   for k, n in Consultation._read_group(recent, ['preferred_language'], ['__count'], order='__count desc')]
        return {
            'pending': pending,
            'upcoming': upcoming_rows,
            'done_180': len(done),
            'converted': converted,
            'conversion': self._pct(converted, len(done)),
            'by_type': self._bars(by_type),
            'by_language': self._bars(by_lang),
            'lookback_days': LOOKBACK_DAYS,
        }

    # ------------------------------------------------------------------
    # Clinic efficiency
    # ------------------------------------------------------------------
    def _section_efficiency(self, ctx):
        Appointment = self.env['dental.appointment']
        company = ctx['company']
        duration = company.dentistclinic_slot_duration or 30
        doctors = self.env['hr.employee'].search([
            ('is_dentist', '=', True), ('dental_online_booking', '=', True),
            ('company_id', '=', company.id)], order='name')
        days = [ctx['today'] + timedelta(days=i) for i in range(7)]
        occupancy = []
        for doctor in doctors:
            free = sum(len(doctor._dental_get_available_slots(day, duration)) for day in days)
            booked = Appointment.search_count([
                ('doctor_id', '=', doctor.id), ('state', 'not in', ('cancelled', 'no_show')),
                ('start_datetime', '>=', datetime.combine(days[0], time.min)),
                ('start_datetime', '<', datetime.combine(days[-1] + timedelta(days=1), time.min))])
            occupancy.append({'label': doctor.name, 'booked': booked, 'free': free,
                              'count': self._pct(booked, booked + free)})
        for row in occupancy:
            row['width'] = row['count']

        weeks = []
        week_start = ctx['today'] - timedelta(days=ctx['today'].weekday())
        for i in range(7, -1, -1):
            start = datetime.combine(week_start - timedelta(weeks=i), time.min)
            end = start + timedelta(weeks=1)
            dom = ctx['cdom'] + [('start_datetime', '>=', start), ('start_datetime', '<', end)]
            attended = Appointment.search_count(dom + [('state', 'in', ('done', 'no_show'))])
            no_show = Appointment.search_count(dom + [('state', '=', 'no_show')])
            weeks.append({'label': start.strftime('%d.%m'), 'total': attended, 'no_show': no_show,
                          'count': self._pct(no_show, attended)})
        top = max((w['count'] for w in weeks), default=0) or 1
        for w in weeks:
            w['height'] = round(w['count'] * 100.0 / top, 1)

        reminders = []
        base = ctx['cdom'] + [('state', 'in', ('done', 'no_show')), ('start_datetime', '>=', ctx['lookback_dt'])]
        for flag, label in ((True, 'Hatırlatma gönderilen'), (False, 'Hatırlatma gönderilmeyen')):
            total = Appointment.search_count(base + [('reminder_sent', '=', flag)])
            no_show = Appointment.search_count(base + [('reminder_sent', '=', flag), ('state', '=', 'no_show')])
            reminders.append({'label': label, 'total': total, 'no_show': no_show, 'count': self._pct(no_show, total)})
        self._bars(reminders)
        return {
            'occupancy': occupancy,
            'occupancy_days': len(days),
            'slot_duration': duration,
            'weeks': weeks,
            'reminders': reminders,
            'lookback_days': LOOKBACK_DAYS,
        }
