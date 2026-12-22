from odoo import fields, models


class DentalRoom(models.Model):
    """A treatment room, chair (ünit) or device room. Appointments booked in a
    room cannot overlap, the same way a dentist cannot be double booked."""
    _name = 'dental.room'
    _description = 'Diş Kliniği Oda / Koltuk'
    _order = 'sequence, name'

    name = fields.Char(string='Ad', required=True, translate=True)
    code = fields.Char(string='Kısa Kod')
    room_type = fields.Selection([
        ('chair', 'Koltuk / Ünit'),
        ('room', 'Muayene Odası'),
        ('surgery', 'Cerrahi Oda'),
        ('imaging', 'Görüntüleme'),
    ], string='Tür', default='chair', required=True)
    color = fields.Char(string='Renk', default='#1d4f91', help='Takvimde kullanılacak renk (#RRGGBB).')
    sequence = fields.Integer(string='Sıra', default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', string='Klinik/Şube', default=lambda self: self.env.company)
    note = fields.Text(string='Not')
    appointment_ids = fields.One2many('dental.appointment', 'room_id', string='Randevular')
