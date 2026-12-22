from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    dentistclinic_feedback_enabled = fields.Boolean(
        string='Randevu Sonrası Memnuniyet Anketi',
        help='Randevu "Geldi" olunca hastaya anket bağlantısı gönderilir.')
    dentistclinic_deposit_amount = fields.Monetary(
        string='Varsayılan Kapora', currency_field='currency_id')


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    dentistclinic_feedback_enabled = fields.Boolean(
        related='company_id.dentistclinic_feedback_enabled', readonly=False)
    dentistclinic_deposit_amount = fields.Monetary(
        related='company_id.dentistclinic_deposit_amount', readonly=False, currency_field='company_currency_id')
    company_currency_id = fields.Many2one(related='company_id.currency_id', string='Şirket Para Birimi')


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    dental_room_id = fields.Many2one('dental.room', string='Varsayılan Oda / Koltuk',
                                     help='Bu hekimin randevuları varsayılan olarak bu odaya yazılır.')
