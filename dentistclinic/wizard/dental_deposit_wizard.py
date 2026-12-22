from urllib.parse import quote

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class DentalDepositWizard(models.TransientModel):
    """Ask the patient for a deposit: a posted customer invoice for the
    deposit amount whose portal page takes the online payment."""
    _name = 'dental.deposit.wizard'
    _description = 'Randevu Kaporası İste'

    appointment_id = fields.Many2one('dental.appointment', required=True, readonly=True)
    patient_id = fields.Many2one(related='appointment_id.patient_id')
    amount = fields.Monetary(string='Kapora Tutarı', required=True, currency_field='currency_id')
    currency_id = fields.Many2one('res.currency', string='Para Birimi', required=True)
    step = fields.Selection([('amount', 'Tutar'), ('link', 'Bağlantı')], default='amount')
    payment_url = fields.Char(string='Ödeme Bağlantısı', readonly=True)
    whatsapp_url = fields.Char(readonly=True)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        appointment = self.env['dental.appointment'].browse(res.get('appointment_id') or self.env.context.get('default_appointment_id'))
        company = appointment.company_id or self.env.company
        plan_currency = appointment.treatment_plan_id.currency_id
        res.setdefault('currency_id', (plan_currency or company.currency_id).id)
        res.setdefault('amount', appointment.deposit_amount or company.dentistclinic_deposit_amount or 0.0)
        return res

    def action_create(self):
        self.ensure_one()
        appointment = self.appointment_id
        if self.amount <= 0:
            raise UserError(_('Kapora tutarı sıfırdan büyük olmalı.'))
        if appointment.deposit_state == 'paid':
            raise UserError(_('Bu randevunun kaporası zaten ödendi.'))
        product = self.env.ref('dentistclinic.product_dental_deposit')
        local = fields.Datetime.context_timestamp(self, appointment.start_datetime)
        old = appointment.deposit_move_id
        if old and old.state == 'posted' and old.payment_state == 'not_paid':
            old.button_draft()
            old.button_cancel()
        move = self.env['account.move'].create({
            'move_type': 'out_invoice',
            'partner_id': appointment.patient_id.id,
            'currency_id': self.currency_id.id,
            'invoice_origin': appointment.name,
            'ref': _('Randevu kaporası %s', local.strftime('%d.%m.%Y %H:%M')),
            'invoice_line_ids': [(0, 0, {
                'product_id': product.id,
                'name': _('Randevu kaporası: %(date)s · %(doctor)s', date=local.strftime('%d.%m.%Y %H:%M'),
                          doctor=appointment.doctor_id.name or ''),
                'quantity': 1,
                'price_unit': self.amount,
                'tax_ids': [(6, 0, [])],
            })],
        })
        move.action_post()
        appointment.write({'deposit_move_id': move.id, 'deposit_amount': self.amount,
                           'deposit_currency_id': self.currency_id.id})
        url = move.get_base_url() + move.get_portal_url()
        phone = ''.join(ch for ch in (appointment.patient_id.mobile or appointment.patient_id.phone or '') if ch.isdigit())
        if phone.startswith('00'):
            phone = phone[2:]
        elif phone.startswith('0'):
            phone = '90' + phone[1:]
        text = _('Merhaba %(name)s, %(date)s randevunuz için kapora ödeme bağlantınız: %(url)s',
                 name=appointment.patient_id.name, date=local.strftime('%d.%m.%Y %H:%M'), url=url)
        self.write({
            'step': 'link',
            'payment_url': url,
            'whatsapp_url': 'https://wa.me/%s?text=%s' % (phone, quote(text)),
        })
        appointment.message_post(body=_('Kapora istendi: %(amount)s %(cur)s — %(url)s',
                                        amount=self.amount, cur=self.currency_id.name, url=url),
                                 subtype_xmlid='mail.mt_note')
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
            'name': _('Kapora bağlantısı'),
        }
