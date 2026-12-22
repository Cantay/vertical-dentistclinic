import re
from datetime import timedelta
from urllib.parse import quote

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError

WAITING_MODE = 'dental_waiting'
NOTIFY_COOLDOWN = timedelta(minutes=3)

WAITING_TEXT = {
    'tr': (
        'Hoş geldiniz. Hekiminiz randevu saatinde sizi bu sayfadan arayacak; '
        'arama geldiğinde ekranınızda zil çalacak. Lütfen bu sayfayı açık tutun. '
        'Beklerken buradan bize yazabilir, fotoğraf veya röntgen gönderebilirsiniz.'
    ),
    'en': (
        'Welcome. Your dentist will call you on this page at your appointment time; '
        'you will hear a ringtone when the call comes in. Please keep this page open. '
        'While you wait, you can write to us here and send photos or X-rays.'
    ),
}

CALL_TEXT = {
    'tr': 'Ant Modern Dental: Hekiminiz sizi görüntülü görüşmeye çağırıyor. Katılmak için: %s',
    'en': 'Ant Modern Dental: Your dentist is calling you for your video consultation. Join here: %s',
}


def _lang_key(lang):
    return 'tr' if (lang or '').startswith('tr') else 'en'


class DiscussChannel(models.Model):
    _inherit = 'discuss.channel'

    default_display_mode = fields.Selection(
        selection_add=[(WAITING_MODE, 'Bekleme odası')],
        ondelete={WAITING_MODE: 'set null'},
    )

    def _find_or_create_persona_for_channel(self, guest_name, timezone, country_code, post_joined_message=True):
        if self.default_display_mode == WAITING_MODE:
            event = self.env['calendar.event'].sudo().search([('videocall_channel_id', '=', self.id)], limit=1)
            appointment = self.env['dental.appointment'].sudo().search(
                [('calendar_event_id', '=', event.id)], limit=1) if event else False
            if appointment and appointment.patient_id.name:
                guest_name = appointment.patient_id.name
        return super()._find_or_create_persona_for_channel(
            guest_name, timezone, country_code, post_joined_message=post_joined_message)


class CalendarEvent(models.Model):
    _inherit = 'calendar.event'

    def _create_videocall_channel_id(self, name, partner_ids):
        channel = super()._create_videocall_channel_id(name, partner_ids)
        appointment = self.env['dental.appointment'].sudo().search(
            [('calendar_event_id', '=', self.id)], limit=1)
        if appointment:
            appointment._dental_setup_waiting_room(channel)
        return channel


class DentalAppointment(models.Model):
    _inherit = 'dental.appointment'

    dental_videocall_url = fields.Char(
        related='calendar_event_id.videocall_location', string='Görüntülü görüşme bağlantısı')
    videocall_notified_at = fields.Datetime('Görüşme çağrısı gönderildi', readonly=True, copy=False)

    def _dental_patient_lang(self):
        consultation = self.env['dental.online.consultation'].sudo().search(
            [('appointment_id', '=', self.id)], limit=1)
        return _lang_key(consultation.preferred_language if consultation else self.patient_id.lang)

    def _dental_setup_waiting_room(self, channel):
        self.ensure_one()
        channel = channel.sudo()
        if channel.default_display_mode == WAITING_MODE:
            return
        channel.default_display_mode = WAITING_MODE
        channel.message_post(
            body=WAITING_TEXT[self._dental_patient_lang()],
            author_id=self.company_id.partner_id.id,
            message_type='comment',
            subtype_xmlid='mail.mt_comment',
        )

    def _dental_videocall_channel(self):
        self.ensure_one()
        event = self.calendar_event_id.sudo()
        if not event:
            raise UserError(_('Bu randevunun takvim kaydı yok; görüntülü görüşme açılamıyor.'))
        if not event.videocall_location or event.videocall_source != 'discuss':
            event._set_discuss_videocall_location()
        if not event.videocall_channel_id:
            event._create_videocall_channel()
        channel = event.videocall_channel_id
        self._dental_setup_waiting_room(channel)
        partner = self.env.user.partner_id
        if partner not in channel.channel_member_ids.partner_id:
            channel._add_members(partners=partner, post_joined_message=False)
        return event, channel

    def _dental_patient_online(self, channel):
        guests = channel.sudo().channel_member_ids.guest_id
        if not guests:
            return False
        return bool(self.env['bus.presence'].sudo().search_count([
            ('guest_id', 'in', guests.ids),
            ('status', 'in', ('online', 'away')),
        ]))

    def _dental_call_contact(self, consultation=None):
        partner = self.patient_id
        phone = partner.mobile or partner.phone or (consultation.phone if consultation else False)
        email = partner.email or (consultation.email if consultation else False)
        return phone, email

    @staticmethod
    def _dental_wa_number(phone):
        digits = re.sub(r'\D', '', phone or '')
        if digits.startswith('00'):
            digits = digits[2:]
        elif digits.startswith('0'):
            digits = '90' + digits[1:]
        return digits

    def _dental_notify_call(self, event, consultation=None):
        self.ensure_one()
        url = event.videocall_location
        body = CALL_TEXT[self._dental_patient_lang()] % url
        phone, email = self._dental_call_contact(consultation)
        wa_number = self._dental_wa_number(phone)
        wa_url = 'https://wa.me/%s?text=%s' % (wa_number, quote(body)) if wa_number else False
        now = fields.Datetime.now()
        if self.videocall_notified_at and now - self.videocall_notified_at < NOTIFY_COOLDOWN:
            return [], wa_url, True
        sent = []
        if phone:
            if self.patient_id.mobile or self.patient_id.phone:
                self._message_sms(body, partner_ids=self.patient_id.ids)
            else:
                self._message_sms(body, sms_numbers=[phone])
            sent.append('SMS')
        if email:
            self.env['mail.mail'].sudo().create({
                'subject': 'Ant Modern Dental',
                'email_to': email,
                'body_html': Markup('<p>%s</p>') % escape(body),
                'auto_delete': False,
            }).send()
            sent.append(_('e-posta'))
        self.videocall_notified_at = now
        self.message_post(body=_('Hasta görüntülü görüşmeye çağrıldı (%s).') % (', '.join(sent) or _('kanal yok')))
        return sent, wa_url, False

    def action_call_patient(self, consultation=None):
        self.ensure_one()
        event, channel = self._dental_videocall_channel()
        online = self._dental_patient_online(channel)
        sent, wa_url, skipped = ([], False, False)
        if not online:
            sent, wa_url, skipped = self._dental_notify_call(event, consultation)
        return {
            'type': 'ir.actions.client',
            'tag': 'dentistclinic.call_patient',
            'params': {
                'channel_id': channel.id,
                'patient': self.patient_id.name,
                'patient_online': online,
                'notified': sent,
                'notify_skipped': skipped,
                'wa_url': wa_url,
            },
        }


class DentalOnlineConsultation(models.Model):
    _inherit = 'dental.online.consultation'

    def action_call_patient(self):
        self.ensure_one()
        if self.request_type != 'doctor' or not self.appointment_id:
            raise UserError(_('Önce görüşmeyi onaylayıp bağlantı oluşturun.'))
        return self.appointment_id.action_call_patient(consultation=self)
