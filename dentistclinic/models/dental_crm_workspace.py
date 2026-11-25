"""Data for the CRM workspace client action (Diş Kliniği › CRM Takibi).

Read-only helpers on top of crm.lead; every query runs with the user's own
access rights. Priority stars are shown as temperature labels:
0 = cold, 1 = warm, 2 = hot, 3 = first priority (no new database column).
"""
import re
from datetime import datetime, time, timedelta

from markupsafe import Markup

from odoo import api, fields, models
from odoo.tools import html2plaintext
from odoo.tools.misc import format_amount

from .crm_lead import DENTAL_FORM_SOURCES

PRIORITY_LABELS = {
    '3': ('first', 'İlk öncelik', 'fa-bolt'),
    '2': ('hot', 'Sıcak', 'fa-fire'),
    '1': ('warm', 'Ilık', 'fa-sun-o'),
    '0': ('cold', 'Soğuk', 'fa-snowflake-o'),
}
FILTERS = {
    'mine': lambda self, today: [('user_id', '=', self.env.uid)],
    'first': lambda self, today: [('priority', '=', '3')],
    'hot': lambda self, today: [('priority', '=', '2')],
    'warm': lambda self, today: [('priority', '=', '1')],
    'cold': lambda self, today: [('priority', 'in', ('0', False))],
    'overdue': lambda self, today: [('activity_date_deadline', '<', today)],
    'today': lambda self, today: [('activity_date_deadline', '=', today)],
    'no_activity': lambda self, today: [('activity_ids', '=', False)],
    'unassigned': lambda self, today: [('user_id', '=', False)],
    'this_month': lambda self, today: [('create_date', '>=', datetime.combine(today.replace(day=1), time.min))],
    'web': lambda self, today: [('dental_form_source', '!=', False)],
    'tourism': lambda self, today: [('is_health_tourism', '=', True)],
}
SHOW = {
    'open': [('active', '=', True), ('stage_id.is_won', '=', False)],
    'won': [('active', '=', True), ('stage_id.is_won', '=', True)],
    'lost': [('active', '=', False), ('probability', '=', 0)],
    'all': [],
}
LEAD_LIMIT = 300


class DentalCrmWorkspace(models.AbstractModel):
    _name = 'dental.crm.workspace'
    _description = 'CRM Çalışma Alanı Verisi'

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _Lead(self):
        return self.env['crm.lead'].with_context(active_test=False)

    def _money(self, amount, currency=None):
        currency = currency or self.env.company.currency_id
        return format_amount(self.env, amount or 0.0, currency)

    @api.model
    def _search_domain(self, query, field):
        query = (query or '').strip()
        if not query:
            return []
        if field == 'amount':
            text = query.replace(' ', '').replace('.', '').replace(',', '.')
            match = re.fullmatch(r'(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)', text)
            if match:
                return [('expected_revenue', '>=', float(match[1])), ('expected_revenue', '<=', float(match[2]))]
            match = re.fullmatch(r'([<>]=?)?(\d+(?:\.\d+)?)', text)
            if match:
                return [('expected_revenue', match[1] or '>=', float(match[2]))]
            return [('id', '=', 0)]
        company = ['|', '|', ('partner_name', 'ilike', query), ('partner_id.commercial_partner_id.name', 'ilike', query),
                   ('name', 'ilike', query)]
        person = ['|', '|', '|', '|', ('contact_name', 'ilike', query), ('partner_id.name', 'ilike', query),
                  ('email_from', 'ilike', query), ('phone', 'ilike', query), ('mobile', 'ilike', query)]
        if field == 'company':
            return company
        if field == 'person':
            return person
        return ['|'] + company + person

    @api.model
    def _base_domain(self, params):
        today = fields.Date.context_today(self)
        domain = list(SHOW.get(params.get('show') or 'open', SHOW['open']))
        domain += self._search_domain(params.get('search'), params.get('search_field') or 'all')
        for key in params.get('filters') or []:
            if key in FILTERS:
                domain += FILTERS[key](self, today)
        if params.get('source'):
            domain.append(('dental_form_source', '=', params['source']))
        return domain

    def _activity_row(self, activity, today):
        deadline = activity.date_deadline
        state = 'overdue' if deadline < today else 'today' if deadline == today else 'planned'
        return {
            'id': activity.id,
            'res_id': activity.res_id,
            'lead': activity.res_name or '',
            'type': activity.activity_type_id.name or 'Aktivite',
            'icon': activity.activity_type_id.icon or 'fa-tasks',
            'summary': activity.summary or '',
            'date': deadline.strftime('%d.%m.%Y'),
            'days': (deadline - today).days,
            'state': state,
            'user': activity.user_id.name or '',
        }

    def _lead_card(self, lead, today, stage_colors):
        priority = PRIORITY_LABELS.get(lead.priority or '0', PRIORITY_LABELS['0'])
        activity = lead.activity_ids[:1]
        description = html2plaintext(lead.description or '').strip() if lead.description else ''
        return {
            'id': lead.id,
            'name': lead.name,
            'company': lead.partner_name or (lead.partner_id.commercial_partner_id.name
                                             if lead.partner_id.commercial_partner_id.is_company else ''),
            'person': lead.contact_name or lead.partner_id.name or '',
            'email': lead.email_from or '',
            'phone': lead.phone or lead.mobile or '',
            'amount': lead.expected_revenue,
            'amount_label': self._money(lead.expected_revenue, lead.company_currency) if lead.expected_revenue else '',
            'probability': round(lead.probability or 0),
            'priority': priority[0], 'priority_label': priority[1], 'priority_icon': priority[2],
            'priority_value': lead.priority or '0',
            'stage_id': lead.stage_id.id,
            'stage': lead.stage_id.name or '',
            'color': stage_colors.get(lead.stage_id.id, 0),
            'won': lead.active and lead.stage_id.is_won,
            'lost': not lead.active,
            'user': lead.user_id.name or '',
            'user_id': lead.user_id.id or False,
            'source': dict(DENTAL_FORM_SOURCES).get(lead.dental_form_source, ''),
            'utm_source': lead.source_id.name or '',
            'country': lead.country_id.name or '',
            'tags': [{'name': t.name, 'color': t.color} for t in lead.tag_ids[:3]],
            'tourism': lead.is_health_tourism,
            'description': description[:160],
            'activity': self._activity_row(activity, today) if activity else None,
            'created': lead.create_date.strftime('%d.%m.%Y'),
            'age_days': (fields.Datetime.now() - lead.create_date).days,
        }

    @staticmethod
    def _stage_hues(stages):
        """Categorical slot 1..8 per stage, in pipeline order (pipeline view only)."""
        return {stage.id: (index % 8) + 1 for index, stage in enumerate(stages)}

    @staticmethod
    def _stage_steps(stages):
        """Tint step 1..8 per stage, proportional to its position in the pipeline
        (first stage lightest, last stage = full brand colour)."""
        last = max(len(stages) - 1, 1)
        return {stage.id: 1 + round(7 * index / last) for index, stage in enumerate(stages)}

    # ------------------------------------------------------------------
    # Workspace
    # ------------------------------------------------------------------
    @api.model
    def get_workspace(self, params=None):
        params = params or {}
        Lead = self._Lead()
        today = fields.Date.context_today(self)
        domain = self._base_domain(params)

        stages = self.env['crm.stage'].search([], order='sequence, id')
        stage_colors = self._stage_steps(stages)
        leads = Lead.search(domain, order='priority desc, id desc', limit=LEAD_LIMIT)
        total = Lead.search_count(domain)
        cards = [self._lead_card(lead, today, stage_colors) for lead in leads]
        # Within a priority, the nearest follow-up first (deadline is not stored, so sort here).
        far = today + timedelta(days=36500)
        cards.sort(key=lambda c: (-int(c['priority_value'] or 0),
                                  (today + timedelta(days=c['activity']['days'])) if c['activity'] else far,
                                  -c['id']))

        grouped = {row[0].id: (row[1], row[2]) for row in Lead._read_group(
            domain, ['stage_id'], ['__count', 'expected_revenue:sum']) if row[0]}
        stage_hues = self._stage_hues(stages)
        stage_rows = [{
            'id': stage.id, 'name': stage.name, 'color': stage_colors[stage.id], 'won': stage.is_won,
            'hue': stage_hues[stage.id],
            'count': grouped.get(stage.id, (0, 0))[0],
            'amount_label': self._money(grouped.get(stage.id, (0, 0))[1]),
        } for stage in stages]

        base_open = SHOW['open']
        counts = {key: Lead.search_count(base_open + fn(self, today)) for key, fn in FILTERS.items()}
        source_counts = {key: count for key, count in Lead._read_group(
            base_open + [('dental_form_source', '!=', False)], ['dental_form_source'], ['__count'])}

        activities = self.env['mail.activity'].search(
            [('res_model', '=', 'crm.lead'), ('date_deadline', '<=', today + timedelta(days=14))],
            order='date_deadline asc', limit=40)
        return {
            'leads': cards,
            'total': total,
            'limit': LEAD_LIMIT,
            'stages': stage_rows,
            'kpis': self._kpis(today),
            'counts': counts,
            'sources': [{'key': k, 'label': label, 'count': source_counts.get(k, 0)} for k, label in DENTAL_FORM_SOURCES],
            'activities': [self._activity_row(a, today) for a in activities],
            'focus_id': params.get('focus_id') or (cards[0]['id'] if cards else False),
            'user_id': self.env.uid,
        }

    @api.model
    def _kpis(self, today):
        Lead = self._Lead()
        month_start = datetime.combine(today.replace(day=1), time.min)
        lookback = fields.Datetime.now() - timedelta(days=90)
        open_dom = SHOW['open']
        open_sum = Lead._read_group(open_dom, [], ['__count', 'expected_revenue:sum', 'prorated_revenue:sum'])[0]
        won_month = Lead._read_group(SHOW['won'] + [('date_closed', '>=', month_start)], [],
                                     ['__count', 'expected_revenue:sum'])[0]
        won_90 = Lead.search_count(SHOW['won'] + [('create_date', '>=', lookback)])
        lost_90 = Lead.search_count(SHOW['lost'] + [('create_date', '>=', lookback)])
        overdue = self.env['mail.activity'].search_count([('res_model', '=', 'crm.lead'), ('date_deadline', '<', today)])
        due_today = self.env['mail.activity'].search_count([('res_model', '=', 'crm.lead'), ('date_deadline', '=', today)])
        new_week = Lead.search_count([('create_date', '>=', fields.Datetime.now() - timedelta(days=7))])
        open_count, open_value, weighted = open_sum
        return {
            'pipeline': {'value': self._money(open_value), 'count': open_count},
            'weighted': {'value': self._money(weighted)},
            'won_month': {'value': self._money(won_month[1]), 'count': won_month[0]},
            'conversion': round(won_90 * 100.0 / (won_90 + lost_90), 1) if (won_90 + lost_90) else 0.0,
            'conversion_base': won_90 + lost_90,
            'avg_deal': self._money(open_value / open_count) if open_count else self._money(0),
            'overdue': overdue,
            'today': due_today,
            'new_week': new_week,
        }

    # ------------------------------------------------------------------
    # Customer 360°
    # ------------------------------------------------------------------
    @api.model
    def get_customer_360(self, lead_id):
        lead = self._Lead().browse(lead_id).exists()
        if not lead:
            return {}
        today = fields.Date.context_today(self)
        stages = self.env['crm.stage'].search([], order='sequence, id')
        stage_colors = self._stage_steps(stages)
        partner = lead.partner_id
        data = {
            'lead': self._lead_card(lead, today, stage_colors),
            'partner': None,
            'activities': [self._activity_row(a, today) for a in lead.activity_ids],
            'messages': self._messages('crm.lead', lead.id),
            'stages': [{'id': s.id, 'name': s.name, 'color': stage_colors[s.id]} for s in stages],
        }
        if not partner:
            return data
        commercial = partner.commercial_partner_id
        partners = self.env['res.partner'].with_context(active_test=False).search([('id', 'child_of', commercial.id)])
        other_leads = self._Lead().search([('partner_id', 'in', partners.ids), ('id', '!=', lead.id)], limit=10)
        data['partner'] = {
            'id': partner.id,
            'name': partner.name,
            'company': commercial.name if commercial != partner else '',
            'email': partner.email or '',
            'phone': partner.phone or partner.mobile or '',
            'city': partner.city or '',
            'country': partner.country_id.name or '',
            'lang': partner.lang or '',
            'avatar': '/web/image/res.partner/%s/avatar_128' % partner.id,
            'is_patient': bool(partner.is_dental_patient) if 'is_dental_patient' in partner._fields else False,
        }
        data['other_leads'] = [self._lead_card(l, today, stage_colors) for l in other_leads]
        data['won_total'] = self._money(sum(l.expected_revenue for l in other_leads | lead
                                            if l.active and l.stage_id.is_won))

        plans = self.env['dental.treatment.plan'].search([('patient_id', 'in', partners.ids)],
                                                         order='create_date desc', limit=8)
        plan_states = dict(plans._fields['state'].selection)
        data['plans'] = [{
            'id': p.id, 'name': p.display_name, 'state': plan_states.get(p.state, p.state), 'state_key': p.state,
            'amount': self._money(p.amount_total, p.currency_id), 'date': p.create_date.strftime('%d.%m.%Y'),
        } for p in plans]

        Appointment = self.env['dental.appointment']
        now = fields.Datetime.now()
        upcoming = Appointment.search([('patient_id', 'in', partners.ids), ('start_datetime', '>=', now),
                                       ('state', 'not in', ('cancelled',))], order='start_datetime asc', limit=3)
        appt_states = dict(Appointment._fields['state'].selection)
        data['appointments'] = {
            'upcoming': [{
                'id': a.id, 'when': fields.Datetime.context_timestamp(self, a.start_datetime).strftime('%d.%m.%Y %H:%M'),
                'doctor': a.doctor_id.name or '', 'state': appt_states.get(a.state, a.state),
            } for a in upcoming],
            'done': Appointment.search_count([('patient_id', 'in', partners.ids), ('state', '=', 'done')]),
            'no_show': Appointment.search_count([('patient_id', 'in', partners.ids), ('state', '=', 'no_show')]),
        }
        consultations = self.env['dental.online.consultation'].search(
            [('patient_id', 'in', partners.ids)], order='requested_start desc', limit=3)
        c_states = dict(consultations._fields['state'].selection)
        c_types = dict(consultations._fields['request_type'].selection)
        data['consultations'] = [{
            'id': c.id, 'type': c_types.get(c.request_type, ''), 'state': c_states.get(c.state, ''),
            'when': fields.Datetime.context_timestamp(self, c.requested_start).strftime('%d.%m.%Y %H:%M'),
        } for c in consultations]

        data['invoices'] = None
        if 'account.move' in self.env and self.env['account.move'].has_access('read'):
            moves = self.env['account.move'].search([
                ('partner_id', 'in', partners.ids), ('move_type', '=', 'out_invoice'), ('state', '=', 'posted')])
            data['invoices'] = {
                'count': len(moves),
                'total': self._money(sum(moves.mapped('amount_total_signed'))),
                'due': self._money(sum(moves.mapped('amount_residual_signed'))),
                'has_due': any(moves.mapped('amount_residual_signed')),
            }
        return data

    def _messages(self, model, res_id, limit=6):
        messages = self.env['mail.message'].search([
            ('model', '=', model), ('res_id', '=', res_id),
            ('message_type', 'in', ('comment', 'email', 'email_outgoing')),
        ], order='date desc', limit=limit)
        return [{
            'id': m.id,
            'author': m.author_id.name or '',
            'date': fields.Datetime.context_timestamp(self, m.date).strftime('%d.%m.%Y %H:%M'),
            'body': html2plaintext(m.body or Markup('')).strip()[:240],
            'note': m.subtype_id == self.env.ref('mail.mt_note', raise_if_not_found=False),
        } for m in messages if (m.body or '').strip()]
