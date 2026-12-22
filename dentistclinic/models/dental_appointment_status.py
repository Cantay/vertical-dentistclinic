from odoo import api, fields, models

CORE_STATES = [
    ('draft', 'Taslak'),
    ('confirmed', 'Onaylı'),
    ('done', 'Geldi'),
    ('no_show', 'Gelmedi'),
    ('cancelled', 'İptal'),
]


class DentalAppointmentStatus(models.Model):
    """Clinic-defined appointment statuses ("Bekleme salonunda", "Tedavide",
    "Ödeme bekliyor"...). Each one maps to a core state, which reminders,
    reports, booking and conflict checks keep using."""
    _name = 'dental.appointment.status'
    _description = 'Randevu Durumu'
    _order = 'sequence, id'

    name = fields.Char(string='Durum', required=True, translate=True)
    sequence = fields.Integer(string='Sıra', default=10)
    color = fields.Char(string='Renk', default='#1d4f91', help='Takvimde kullanılacak renk (#RRGGBB).')
    icon = fields.Char(string='İkon', default='fa-calendar-check-o', help='Font Awesome 4 ikon adı, örn. fa-clock-o')
    core_state = fields.Selection(CORE_STATES, string='Temel Durum', required=True, default='confirmed',
                                  help='Hatırlatma, rapor ve çakışma kontrolü bu temel durumu kullanır.')
    is_default = fields.Boolean(string='Temel Durumun Varsayılanı',
                                help='Randevu bu temel duruma geçtiğinde otomatik seçilen durum.')
    marks_arrival = fields.Boolean(string='Hasta Geldi Saatini Kaydet',
                                   help='Bu duruma geçildiğinde varış saati kaydedilir (gecikme raporu için).')
    active = fields.Boolean(default=True)

    @api.model
    def _default_for_state(self, state):
        statuses = self.search([('core_state', '=', state)])
        return statuses.filtered('is_default')[:1] or statuses[:1]
