import logging
import uuid

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)


class DentalFeedback(models.Model):
    """Patient satisfaction after an appointment: a link is sent by e-mail,
    SMS and (if a template is approved) WhatsApp; the patient answers with a
    1-5 score and an optional comment."""
    _name = 'dental.feedback'
    _description = 'Randevu Sonrası Memnuniyet'
    _order = 'requested_date desc, id desc'
    _rec_name = 'patient_id'

    appointment_id = fields.Many2one('dental.appointment', string='Randevu', required=True, ondelete='cascade', index=True)
    patient_id = fields.Many2one(related='appointment_id.patient_id', store=True, string='Hasta')
    doctor_id = fields.Many2one(related='appointment_id.doctor_id', store=True, string='Hekim')
    company_id = fields.Many2one(related='appointment_id.company_id', store=True)
    appointment_date = fields.Datetime(related='appointment_id.start_datetime', store=True, string='Randevu Tarihi')
    access_token = fields.Char(required=True, copy=False, default=lambda self: uuid.uuid4().hex, index=True)
    state = fields.Selection([('requested', 'Gönderildi'), ('answered', 'Yanıtlandı')],
                             string='Durum', default='requested', required=True)
    score = fields.Selection([('1', '1'), ('2', '2'), ('3', '3'), ('4', '4'), ('5', '5')], string='Puan')
    score_value = fields.Integer(string='Puan (sayı)', compute='_compute_score_value', store=True, aggregator='avg')
    comment = fields.Text(string='Yorum')
    requested_date = fields.Datetime(string='Gönderim', default=fields.Datetime.now)
    answered_date = fields.Datetime(string='Yanıt Tarihi')
    channels = fields.Char(string='Gönderilen Kanallar')

    _sql_constraints = [('appointment_unique', 'unique(appointment_id)', 'Bir randevu için tek anket gönderilir.')]

    @api.depends('score')
    def _compute_score_value(self):
        for feedback in self:
            feedback.score_value = int(feedback.score) if feedback.score else 0

    def get_portal_url(self):
        self.ensure_one()
        return '%s/dentistclinic/feedback/%s' % (self.get_base_url(), self.access_token)

    @api.model
    def _request_for(self, appointment):
        if self.sudo().search_count([('appointment_id', '=', appointment.id)]):
            return self.browse()
        feedback = self.sudo().create({'appointment_id': appointment.id})
        feedback._send_request()
        return feedback

    def _send_request(self):
        for feedback in self:
            sent = []
            patient = feedback.patient_id
            template = self.env.ref('dentistclinic.mail_template_feedback_request', raise_if_not_found=False)
            if template and patient.email:
                template.send_mail(feedback.id)
                sent.append('e-posta')
            sms_template = self.env.ref('dentistclinic.sms_template_feedback_request', raise_if_not_found=False)
            if sms_template and (patient.mobile or patient.phone):
                try:
                    body = sms_template._render_field('body', feedback.ids)[feedback.id]
                    feedback.appointment_id._message_sms(body, partner_ids=patient.ids)
                    sent.append('SMS')
                except Exception as exc:  # SMS credit/provider problems must not block the clinic
                    _logger.warning('Memnuniyet SMS gönderilemedi (randevu %s): %s', feedback.appointment_id.id, exc)
            if feedback.appointment_id._send_whatsapp_template('dentistclinic.whatsapp_template_feedback_request'):
                sent.append('WhatsApp')
            feedback.channels = ', '.join(sent) or _('gönderilemedi (iletişim bilgisi yok)')

    def _answer(self, score, comment):
        self.ensure_one()
        self.sudo().write({
            'score': str(score),
            'comment': (comment or '').strip() or False,
            'state': 'answered',
            'answered_date': fields.Datetime.now(),
        })
        if int(score) <= 3:
            self.appointment_id.sudo().message_post(
                body=_('Düşük memnuniyet puanı: %(score)s/5. %(comment)s', score=score, comment=comment or ''),
                subtype_xmlid='mail.mt_note')
