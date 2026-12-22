from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    dental_is_package = fields.Boolean(string='Seans Paketi',
                                       help='Satıldığında hastaya belirli sayıda seans tanımlanır.')
    dental_package_sessions = fields.Integer(string='Seans Sayısı', default=1)
    dental_package_validity_days = fields.Integer(string='Geçerlilik (gün)', default=365,
                                                  help='0 = süresiz')


class DentalPatientPackage(models.Model):
    """Sessions sold as a package (e.g. 6 orthodontic check-ups, 4 whitening
    sessions). An appointment linked to the package uses one session when it
    is marked done; planned appointments are shown as reserved."""
    _name = 'dental.patient.package'
    _description = 'Hasta Seans Paketi'
    _inherit = ['mail.thread']
    _order = 'purchase_date desc, id desc'

    name = fields.Char(string='Paket No', required=True, copy=False, readonly=True, default=lambda self: _('Yeni'))
    patient_id = fields.Many2one('res.partner', string='Hasta', required=True, index=True, tracking=True)
    product_id = fields.Many2one('product.product', string='Paket', required=True,
                                 domain=[('dental_is_package', '=', True)], tracking=True)
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company, required=True)
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id, required=True)
    price = fields.Monetary(string='Satış Tutarı')
    purchase_date = fields.Date(string='Satış Tarihi', default=fields.Date.context_today, required=True)
    expiry_date = fields.Date(string='Son Kullanım', tracking=True)
    sessions_total = fields.Integer(string='Toplam Seans', required=True, default=1, tracking=True)
    sessions_used = fields.Integer(string='Kullanılan', compute='_compute_sessions', store=True)
    sessions_planned = fields.Integer(string='Planlanan', compute='_compute_sessions', store=True)
    sessions_remaining = fields.Integer(string='Kalan', compute='_compute_sessions', store=True)
    progress = fields.Float(string='Kullanım %', compute='_compute_sessions', store=True)
    appointment_ids = fields.One2many('dental.appointment', 'package_id', string='Seanslar')
    state = fields.Selection([
        ('active', 'Aktif'),
        ('completed', 'Tamamlandı'),
        ('expired', 'Süresi Doldu'),
        ('cancelled', 'İptal'),
    ], string='Durum', default='active', required=True, tracking=True)
    note = fields.Text(string='Not')

    _sql_constraints = [('sessions_positive', 'CHECK(sessions_total > 0)', 'Seans sayısı 0 olamaz.')]

    @api.depends('sessions_total', 'appointment_ids.state')
    def _compute_sessions(self):
        for package in self:
            appointments = package.appointment_ids
            used = len(appointments.filtered(lambda a: a.state in ('done', 'no_show')))
            planned = len(appointments.filtered(lambda a: a.state in ('draft', 'confirmed')))
            package.sessions_used = used
            package.sessions_planned = planned
            package.sessions_remaining = max(package.sessions_total - used - planned, 0)
            package.progress = 100.0 * used / package.sessions_total if package.sessions_total else 0.0

    @api.onchange('product_id')
    def _onchange_product_id(self):
        template = self.product_id.product_tmpl_id
        if template:
            self.sessions_total = template.dental_package_sessions or 1
            self.price = template.list_price
            if template.dental_package_validity_days:
                self.expiry_date = fields.Date.add(self.purchase_date or fields.Date.context_today(self),
                                                   days=template.dental_package_validity_days)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('Yeni')) == _('Yeni'):
                vals['name'] = self.env['ir.sequence'].next_by_code('dental.patient.package') or _('Yeni')
        packages = super().create(vals_list)
        packages._update_state()
        return packages

    def write(self, vals):
        res = super().write(vals)
        if 'state' not in vals:
            self._update_state()
        return res

    def _update_state(self):
        today = fields.Date.context_today(self)
        for package in self.filtered(lambda p: p.state in ('active', 'completed', 'expired')):
            if package.sessions_used >= package.sessions_total:
                new = 'completed'
            elif package.expiry_date and package.expiry_date < today:
                new = 'expired'
            else:
                new = 'active'
            if new != package.state:
                super(DentalPatientPackage, package).write({'state': new})

    @api.model
    def _cron_update_package_state(self):
        self.search([('state', 'in', ('active', 'completed'))])._update_state()

    def action_cancel(self):
        self.write({'state': 'cancelled'})

    def action_view_appointments(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Seanslar'),
            'res_model': 'dental.appointment',
            'view_mode': 'list,form',
            'domain': [('package_id', '=', self.id)],
            'context': {'default_package_id': self.id, 'default_patient_id': self.patient_id.id,
                        'default_appointment_type': 'treatment'},
        }


class DentalAppointment(models.Model):
    _inherit = 'dental.appointment'

    @api.constrains('package_id', 'patient_id', 'state')
    def _check_package(self):
        for appointment in self.filtered('package_id'):
            package = appointment.package_id
            if package.patient_id != appointment.patient_id:
                raise ValidationError(_('Paket %s bu hastaya ait değil.', package.name))
            booked = package.appointment_ids.filtered(lambda a: a.state != 'cancelled')
            if len(booked) > package.sessions_total:
                raise ValidationError(_('Paket %(name)s için %(n)s seans hakkı var; hepsi kullanılmış ya da planlanmış.',
                                        name=package.name, n=package.sessions_total))

    def write(self, vals):
        res = super().write(vals)
        if 'state' in vals or 'package_id' in vals:
            self.package_id._update_state()
        return res
