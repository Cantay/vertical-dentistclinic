"""Quote versions for treatment plans, and the CRM side of the quick price screen.

A revised quote keeps its number: every version shares the plan code
(``name``) and carries a version number shown at the end (``TP0012 · V2``).
Older open versions are marked as superseded, never deleted, so the history
of what was offered stays on the CRM record.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

OPEN_QUOTE_STATES = ('quote', 'draft')


class DentalTreatmentPlan(models.Model):
    _inherit = 'dental.treatment.plan'

    quote_root_id = fields.Many2one(
        'dental.treatment.plan', string='İlk Sürüm', index=True, copy=False, readonly=True,
        help='Aynı teklif numarasını taşıyan sürümlerin ilki.')
    quote_version = fields.Integer(string='Sürüm', default=1, copy=False, readonly=True)
    quote_superseded = fields.Boolean(
        string='Eski Sürüm', copy=False, readonly=True, tracking=True,
        help='Bu teklifin daha yeni bir sürümü var.')
    quote_version_count = fields.Integer(string='Sürüm Sayısı', compute='_compute_quote_version_count')

    @api.depends('name', 'quote_version', 'quote_root_id')
    def _compute_display_name(self):
        for plan in self:
            plan.display_name = ('%s · V%d' % (plan.name, plan.quote_version)) if plan.quote_root_id else plan.name

    def _compute_quote_version_count(self):
        roots = self.quote_root_id
        counts = dict(self._read_group(
            [('quote_root_id', 'in', roots.ids)], ['quote_root_id'], ['__count'])) if roots else {}
        for plan in self:
            plan.quote_version_count = counts.get(plan.quote_root_id, 1) if plan.quote_root_id else 1

    def _dental_quote_family(self):
        self.ensure_one()
        if not self.quote_root_id:
            return self
        return self.search([('quote_root_id', '=', self.quote_root_id.id)], order='quote_version')

    def _dental_next_version_vals(self):
        """Values for a new version of this quote: same number, next version."""
        self.ensure_one()
        root = self.quote_root_id or self
        if not root.quote_root_id:
            root.quote_root_id = root
        family = root._dental_quote_family()
        return {
            'name': root.name,
            'quote_root_id': root.id,
            'quote_version': max(family.mapped('quote_version') or [1]) + 1,
            'crm_lead_id': self.crm_lead_id.id,
            'is_remote_quote': self.is_remote_quote,
        }

    def _dental_supersede_older_versions(self):
        """Mark the open older versions of the same quote as superseded."""
        for plan in self.filtered('quote_root_id'):
            older = plan._dental_quote_family().filtered(
                lambda p: p.id != plan.id and p.quote_version < plan.quote_version
                and p.state in OPEN_QUOTE_STATES and not p.quote_superseded)
            if older:
                older.write({'quote_superseded': True})
                for old in older:
                    old.message_post(body=_('Bu teklifin yeni sürümü oluşturuldu: %s', plan.display_name))

    def action_view_quote_versions(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Teklif Sürümleri · %s', self.name),
            'res_model': 'dental.treatment.plan',
            'view_mode': 'list,form',
            'domain': [('id', 'in', self._dental_quote_family().ids)],
            'context': {'create': False},
        }

    def action_open_quick_price_revision(self):
        """Open the quick price screen with this quote loaded, to save a new version."""
        self.ensure_one()
        return {
            'type': 'ir.actions.client',
            'tag': 'dentistclinic.quick_price',
            'name': _('Hızlı Teklif'),
            'params': {
                'patient_id': self.patient_id.id,
                'lead_id': self.crm_lead_id.id,
                'plan_id': self.id,
            },
        }

    def action_create_sale_order(self):
        order = super().action_create_sale_order()
        for plan in self:
            if plan.crm_lead_id and plan.sale_order_id and 'opportunity_id' in plan.sale_order_id._fields \
                    and not plan.sale_order_id.opportunity_id:
                plan.sale_order_id.opportunity_id = plan.crm_lead_id
        return order


class DentalQuickPrice(models.AbstractModel):
    _inherit = 'dental.quick.price'

    # ------------------------------------------------------------------
    # CRM context
    # ------------------------------------------------------------------

    @api.model
    def get_lead(self, lead_id):
        lead = self.env['crm.lead'].browse(lead_id).exists()
        if not lead:
            return False
        return {
            'lead': {
                'id': lead.id,
                'name': lead.name,
                'contact_name': lead.contact_name or lead.partner_name or '',
                'phone': lead.phone or lead.mobile or '',
            },
            'patient': self._patient_card(lead.partner_id) if lead.partner_id else False,
            'quotes': self._lead_quotes(lead),
        }

    def _lead_quotes(self, lead):
        """Latest version of every quote of the lead (newest first)."""
        plans = self.env['dental.treatment.plan'].search([('crm_lead_id', '=', lead.id)], order='id desc')
        latest = {}
        for plan in plans:
            key = plan.quote_root_id.id or plan.id
            if key not in latest or plan.quote_version > latest[key].quote_version:
                latest[key] = plan
        state_labels = dict(plans._fields['state']._description_selection(self.env))
        return [{
            'id': plan.id,
            'name': plan.name,
            'label': plan.display_name,
            'version': plan.quote_version,
            'versions': plan.quote_version_count,
            'total': plan.amount_total,
            'currency': plan.currency_id.name,
            'state': plan.state,
            'state_label': state_labels.get(plan.state, plan.state),
            'revisable': plan.state in OPEN_QUOTE_STATES,
            'date': fields.Date.to_string(plan.create_date.date()),
        } for plan in sorted(latest.values(), key=lambda p: p.id, reverse=True)]

    @api.model
    def get_plan_ticket(self, plan_id):
        """A saved quote as quick price ticket lines (to revise it)."""
        plan = self.env['dental.treatment.plan'].browse(plan_id).exists()
        if not plan:
            raise UserError(_('Teklif bulunamadı.'))
        return {
            'id': plan.id,
            'label': plan.display_name,
            'currency_id': plan.currency_id.id,
            'global_discount': plan.global_discount,
            'doctor_id': plan.doctor_id.id,
            'dentition': plan.dentition,
            'revisable': plan.state in OPEN_QUOTE_STATES,
            'lines': [{
                'procedure_id': line.procedure_id.id,
                'name': line.procedure_id.product_tmpl_id.name or line.procedure_id.display_name,
                'tooth': line.tooth_number or '',
                'price': line.price_unit,
                'discount': line.discount,
                'duration': line.duration or 0.5,
            } for line in plan.line_ids.filtered('procedure_id')],
        }

    # ------------------------------------------------------------------
    # Ticket -> plan (with CRM link and versions)
    # ------------------------------------------------------------------

    def _lead_patient(self, lead):
        return lead._dental_ensure_patient()
        lead.partner_id = self.env['res.partner'].create({
            'name': lead.contact_name or lead.partner_name or lead.name,
            'email': lead.email_from,
            'phone': lead.phone,
            'mobile': lead.mobile,
            'country_id': lead.country_id.id,
            'is_dental_patient': True,
            'is_company': False,
            'referring_agency_id': lead.agency_id.id,
        })
        return lead.partner_id

    def _plan_extra_vals(self, ticket):
        values = super()._plan_extra_vals(ticket)
        base = self.env['dental.treatment.plan'].browse(ticket.get('revise_plan_id') or 0).exists()
        if base:
            # Same quote number, next version (no new sequence number is used).
            values.update(base._dental_next_version_vals())
        if ticket.get('lead_id'):
            # A quote prepared for a CRM record is a preliminary quote until the patient accepts it.
            values.update({'crm_lead_id': ticket['lead_id'], 'is_remote_quote': True, 'state': 'quote'})
        return values

    @api.model
    def create_plan(self, ticket):
        ticket = dict(ticket)
        lead = self.env['crm.lead'].browse(ticket.get('lead_id') or 0).exists()
        base = self.env['dental.treatment.plan'].browse(ticket.get('revise_plan_id') or 0).exists()
        if base and base.state not in OPEN_QUOTE_STATES:
            raise UserError(_('Onaylanmış bir plan revize edilemez; yeni teklif oluşturun.'))
        ticket['lead_id'] = lead.id or base.crm_lead_id.id or False
        lead = lead or base.crm_lead_id
        if lead and not ticket.get('patient_id'):
            ticket['patient_id'] = self._lead_patient(lead).id
        card = super().create_plan(ticket)
        plan = self.env['dental.treatment.plan'].browse(card['id'])
        if base:
            plan._dental_supersede_older_versions()
        if lead:
            lead._dental_mark_quote_sent(plan)
        return self._plan_card(plan)

    def _plan_card(self, plan):
        card = super()._plan_card(plan)
        card.update({'name': plan.display_name, 'version': plan.quote_version})
        return card


class CrmLead(models.Model):
    _inherit = 'crm.lead'

    dental_quote_count = fields.Integer(compute='_compute_dental_history_counts')
    dental_plan_count = fields.Integer(compute='_compute_dental_history_counts')
    dental_sale_count = fields.Integer(compute='_compute_dental_history_counts')
    dental_invoice_count = fields.Integer(compute='_compute_dental_history_counts')
    # Kept for databases upgraded from 18.0.4.20.0, whose stored lead form still
    # references them while the module views are reloaded.
    dental_treatment_plan_count = fields.Integer(compute='_compute_dental_history_counts')

    # Domains behind the button box (one place, used by counts and actions).
    def _dental_quote_domain(self):
        return [('crm_lead_id', '=', self.id), ('state', 'in', OPEN_QUOTE_STATES)]

    def _dental_plan_domain(self):
        if self.partner_id:
            return ['|', ('crm_lead_id', '=', self.id), ('patient_id', '=', self.partner_id.id)]
        return [('crm_lead_id', '=', self.id)]

    def _dental_sale_domain(self):
        partner = self.partner_id.commercial_partner_id
        domain = [('opportunity_id', '=', self.id)] if 'opportunity_id' in self.env['sale.order']._fields else []
        if partner:
            domain = (['|'] + domain if domain else []) + [('partner_id', 'child_of', partner.id)]
        return (domain or [('id', '=', 0)]) + [('state', '!=', 'cancel')]

    def _dental_invoice_domain(self):
        partner = self.partner_id.commercial_partner_id
        if not partner:
            return [('id', '=', 0)]
        return [('partner_id', 'child_of', partner.id),
                ('move_type', 'in', ('out_invoice', 'out_refund')), ('state', '!=', 'cancel')]

    @api.depends('partner_id', 'treatment_plan_ids', 'treatment_plan_ids.state')
    def _compute_dental_history_counts(self):
        Plan = self.env['dental.treatment.plan']
        Sale = self.env['sale.order']
        Move = self.env['account.move']
        can_sale = Sale.has_access('read')
        can_move = Move.has_access('read')
        for lead in self:
            if not lead.id:
                lead.dental_quote_count = lead.dental_plan_count = 0
                lead.dental_sale_count = lead.dental_invoice_count = lead.dental_treatment_plan_count = 0
                continue
            # Superseded versions are history, not open quotes.
            lead.dental_quote_count = Plan.search_count(lead._dental_quote_domain() + [('quote_superseded', '=', False)])
            lead.dental_plan_count = Plan.search_count(lead._dental_plan_domain() + [('quote_superseded', '=', False)])
            lead.dental_sale_count = Sale.search_count(lead._dental_sale_domain()) if can_sale else 0
            lead.dental_invoice_count = Move.search_count(lead._dental_invoice_domain()) if can_move else 0
            lead.dental_treatment_plan_count = lead.dental_plan_count

    def _dental_mark_quote_sent(self, plan):
        stage = self.env.ref('dentistclinic.crm_stage_health_tourism_quote_sent', raise_if_not_found=False)
        for lead in self:
            if stage and (not lead.stage_id or lead.stage_id.sequence < stage.sequence):
                lead.stage_id = stage
            lead.message_post(body=_('Teklif hazırlandı: %(plan)s · %(total)s %(currency)s',
                                     plan=plan.display_name, total=f'{plan.amount_total:,.2f}',
                                     currency=plan.currency_id.name))

    def action_dental_quick_quote(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.client',
            'tag': 'dentistclinic.quick_price',
            'name': _('Hızlı Teklif'),
            'params': {'lead_id': self.id, 'patient_id': self.partner_id.id},
        }

    def _dental_window(self, name, model, domain, context=None, views='list,form'):
        return {
            'type': 'ir.actions.act_window',
            'name': name,
            'res_model': model,
            'view_mode': views,
            'domain': domain,
            'context': context or {},
        }

    def action_view_dental_quotes(self):
        self.ensure_one()
        # Every version, newest number first; the list shows which one is current.
        return self._dental_window(
            _('Teklifler'), 'dental.treatment.plan', [('crm_lead_id', '=', self.id)],
            {'create': False})

    def action_view_dental_plans(self):
        self.ensure_one()
        return self._dental_window(
            _('Tedavi Planları'), 'dental.treatment.plan',
            self._dental_plan_domain() + [('quote_superseded', '=', False)],
            {'default_crm_lead_id': self.id, 'default_patient_id': self.partner_id.id})

    def action_view_dental_treatment_plans(self):
        """Old name of action_view_dental_plans (see dental_treatment_plan_count)."""
        return self.action_view_dental_plans()

    def action_view_dental_sales(self):
        self.ensure_one()
        return self._dental_window(_('Satışlar'), 'sale.order', self._dental_sale_domain(), {'create': False})

    def action_view_dental_invoices(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('account.action_move_out_invoice_type')
        action.update({'domain': self._dental_invoice_domain(), 'context': {'create': False}})
        return action
