"""Healthcare intake on the CRM lead: patient profile, treatment request,
medical pre-information (KVKK special-category data) and travel plan.

Medical fields are limited to clinic staff (group_dentistclinic_user); sales
users without that group do not see or read them.
"""
from odoo import api, fields, models

MEDICAL_GROUP = 'dentistclinic.group_dentistclinic_user'

# field -> label used in the risk banner
MEDICAL_RISK_FLAGS = [
    ('dental_med_anticoagulant', 'Kan sulandırıcı'),
    ('dental_med_bisphosphonate', 'Bifosfonat / kemik ilacı'),
    ('dental_med_cardiac', 'Kalp-damar hastalığı'),
    ('dental_med_diabetes', 'Diyabet'),
    ('dental_med_pregnant', 'Gebelik / emzirme'),
    ('dental_med_radiotherapy', 'Baş-boyun radyoterapisi'),
    ('dental_med_infectious', 'Bulaşıcı hastalık'),
]


class CrmLead(models.Model):
    _inherit = 'crm.lead'

    # --- Hasta profili ---
    dental_birth_date = fields.Date(string='Doğum Tarihi')
    dental_age = fields.Integer(string='Yaş', compute='_compute_dental_age')
    dental_gender = fields.Selection([
        ('female', 'Kadın'),
        ('male', 'Erkek'),
        ('other', 'Diğer'),
        ('undisclosed', 'Belirtmek istemiyor'),
    ], string='Cinsiyet')
    dental_nationality_id = fields.Many2one('res.country', string='Uyruk')
    dental_contact_channel = fields.Selection([
        ('whatsapp', 'WhatsApp'),
        ('phone', 'Telefon'),
        ('email', 'E-posta'),
        ('video', 'Görüntülü görüşme'),
    ], string='Tercih Edilen İletişim')
    dental_contact_time = fields.Char(string='Uygun İletişim Saati', help='Örn. hafta içi 18:00 sonrası (hasta saatiyle).')
    dental_is_returning = fields.Boolean(string='Daha Önce Kliniğe Geldi')

    # --- Tedavi talebi ---
    dental_treatment_ids = fields.Many2many(
        'product.template', 'crm_lead_dental_treatment_rel', 'lead_id', 'product_tmpl_id',
        string='İlgilenilen Tedaviler', domain=[('dental_is_procedure', '=', True)])
    dental_complaint = fields.Text(string='Şikayet / Talep Özeti')
    dental_urgency = fields.Selection([
        ('routine', 'Planlı'),
        ('soon', 'Yakın zamanda'),
        ('urgent', 'Acil (ağrı / şişlik)'),
    ], string='Aciliyet', default='routine', tracking=True)
    dental_pain_level = fields.Selection([
        ('0', 'Yok'),
        ('1', 'Hafif'),
        ('2', 'Orta'),
        ('3', 'Şiddetli'),
    ], string='Ağrı Düzeyi')
    dental_missing_teeth = fields.Char(string='Eksik Dişler', help='Örn. üst çene tamamen dişsiz, 36-37 eksik.')
    dental_prosthesis_status = fields.Selection([
        ('none', 'Protez yok'),
        ('removable', 'Hareketli protez'),
        ('fixed', 'Köprü / kron'),
        ('implant', 'Mevcut implant'),
    ], string='Mevcut Protez')
    dental_previous_treatment = fields.Text(string='Önceki Tedaviler')
    dental_imaging = fields.Selection([
        ('none', 'Görüntü yok'),
        ('photos', 'Sadece fotoğraf'),
        ('panoramic', 'Panoramik röntgen'),
        ('cbct', '3D tomografi (CBCT)'),
    ], string='Görüntüleme', tracking=True)
    dental_imaging_date = fields.Date(string='Görüntüleme Tarihi')
    dental_budget = fields.Char(string='Bütçe Beklentisi')
    dental_insurance = fields.Char(string='Sigorta / Kurum')
    dental_decision_factors = fields.Text(string='Karar Kriterleri', help='Fiyat, süre, hekim, garanti… hastanın önceliği.')

    # --- Tıbbi ön bilgi (özel nitelikli kişisel veri) ---
    dental_med_diabetes = fields.Boolean(string='Diyabet', groups=MEDICAL_GROUP)
    dental_med_cardiac = fields.Boolean(string='Kalp-Damar Hastalığı / Hipertansiyon', groups=MEDICAL_GROUP)
    dental_med_anticoagulant = fields.Boolean(string='Kan Sulandırıcı Kullanıyor', groups=MEDICAL_GROUP)
    dental_med_bisphosphonate = fields.Boolean(string='Bifosfonat / Osteoporoz İlacı', groups=MEDICAL_GROUP)
    dental_med_radiotherapy = fields.Boolean(string='Baş-Boyun Radyoterapisi', groups=MEDICAL_GROUP)
    dental_med_infectious = fields.Boolean(string='Bulaşıcı Hastalık (Hepatit, HIV…)', groups=MEDICAL_GROUP)
    dental_med_pregnant = fields.Boolean(string='Gebelik / Emzirme', groups=MEDICAL_GROUP)
    dental_med_smoker = fields.Boolean(string='Sigara Kullanıyor', groups=MEDICAL_GROUP)
    dental_med_bruxism = fields.Boolean(string='Diş Sıkma / Gıcırdatma', groups=MEDICAL_GROUP)
    dental_med_anxiety = fields.Boolean(string='Diş Hekimi Kaygısı', groups=MEDICAL_GROUP)
    dental_allergies = fields.Text(string='Alerjiler', groups=MEDICAL_GROUP)
    dental_medications = fields.Text(string='Kullandığı İlaçlar', groups=MEDICAL_GROUP)
    dental_medical_notes = fields.Text(string='Diğer Sağlık Notları', groups=MEDICAL_GROUP)
    dental_medical_risk = fields.Char(
        string='Tıbbi Uyarı', compute='_compute_dental_medical_risk', groups=MEDICAL_GROUP)

    # --- KVKK / onam ---
    dental_kvkk_consent = fields.Boolean(string='KVKK Aydınlatma Onayı', tracking=True)
    dental_health_data_consent = fields.Boolean(
        string='Sağlık Verisi Açık Rızası', tracking=True,
        help='Sağlık bilgilerinin değerlendirme amacıyla işlenmesine açık rıza (KVKK md. 6).')
    dental_consent_date = fields.Datetime(string='Onam Tarihi', readonly=True)
    dental_marketing_consent = fields.Boolean(string='Ticari İleti İzni (İYS)')

    # --- Seyahat planı ---
    dental_travel_from = fields.Date(string='Gelmek İstediği Tarih')
    dental_travel_to = fields.Date(string='Dönüş Tarihi')
    dental_travel_flexible = fields.Boolean(string='Tarihler Esnek')
    dental_departure_city = fields.Char(string='Geleceği Şehir')
    dental_companions = fields.Integer(string='Refakatçi Sayısı')
    dental_needs_accommodation = fields.Boolean(string='Konaklama Gerekiyor')
    dental_needs_transfer = fields.Boolean(string='Havalimanı Transferi')
    dental_needs_translator = fields.Boolean(string='Tercüman Gerekiyor')
    dental_travel_notes = fields.Text(string='Seyahat Notları')

    @api.depends('dental_birth_date')
    def _compute_dental_age(self):
        today = fields.Date.context_today(self)
        for lead in self:
            born = lead.dental_birth_date
            lead.dental_age = (
                today.year - born.year - ((today.month, today.day) < (born.month, born.day))) if born else 0

    @api.depends(*[name for name, _label in MEDICAL_RISK_FLAGS])
    def _compute_dental_medical_risk(self):
        for lead in self:
            lead.dental_medical_risk = ', '.join(
                label for name, label in MEDICAL_RISK_FLAGS if lead[name]) or False

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('dental_kvkk_consent') or vals.get('dental_health_data_consent'):
                vals.setdefault('dental_consent_date', fields.Datetime.now())
        return super().create(vals_list)

    def write(self, vals):
        if (vals.get('dental_kvkk_consent') or vals.get('dental_health_data_consent')) and 'dental_consent_date' not in vals:
            vals = dict(vals, dental_consent_date=fields.Datetime.now())
        return super().write(vals)

    def _dental_patient_values(self):
        """Lead intake -> patient card values (only what the patient card stores)."""
        self.ensure_one()
        values = {
            'birth_date': self.dental_birth_date,
            'nationality_id': self.dental_nationality_id.id,
        }
        lead = self.sudo()
        if lead.dental_allergies:
            values['allergies'] = lead.dental_allergies
        anamnesis = [label for name, label in MEDICAL_RISK_FLAGS if lead[name]]
        if lead.dental_med_smoker:
            anamnesis.append('Sigara')
        if lead.dental_med_bruxism:
            anamnesis.append('Bruksizm')
        lines = []
        if anamnesis:
            lines.append(', '.join(anamnesis))
        if lead.dental_medications:
            lines.append('İlaçlar: %s' % lead.dental_medications)
        if lead.dental_medical_notes:
            lines.append(lead.dental_medical_notes)
        if lines:
            values['anamnesis'] = '\n'.join(lines)
        return {key: value for key, value in values.items() if value}

    def action_create_treatment_plan(self):
        action = super().action_create_treatment_plan()
        for lead in self.filtered('partner_id'):
            partner = lead.partner_id
            # Fill only empty fields: the patient card stays the reference once edited.
            values = {key: value for key, value in lead._dental_patient_values().items() if not partner[key]}
            if values:
                partner.sudo().write(values)
        return action
