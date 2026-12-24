from datetime import timedelta

import pytz
from markupsafe import escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class DentalOnlineConsultation(models.Model):
    _name = 'dental.online.consultation'
    _description = 'Ön Görüşme ve Online Diş Hekimi Görüşme Talebi'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'requested_start desc, id desc'

    name = fields.Char(required=True, default=lambda self: _('New online consultation'), copy=False)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    patient_id = fields.Many2one('res.partner', required=True, index=True)
    request_type = fields.Selection([
        ('preliminary', 'Ön Görüşme'),
        ('doctor', 'Online Doktor Görüşmesi'),
    ], string='Görüşme Türü', required=True, default='doctor', tracking=True)
    doctor_id = fields.Many2one('hr.employee', domain=[('is_dentist', '=', True)])
    requested_start = fields.Datetime(required=True, index=True, string='Requested time')
    requested_stop = fields.Datetime(compute='_compute_requested_stop', store=True)
    timezone = fields.Char(default='Europe/Istanbul', required=True)
    preferred_language = fields.Selection([
        ('en', 'English'), ('tr', 'Türkçe'), ('ru', 'Русский'),
        ('de', 'Deutsch'), ('nl', 'Nederlands'), ('fr', 'Français'), ('uk', 'Українська'),
    ], required=True, default='en')
    country_id = fields.Many2one('res.country')
    phone = fields.Char(required=True)
    email = fields.Char(required=True)
    notes = fields.Text()
    state = fields.Selection([
        ('pending', 'Pending review'), ('confirmed', 'Confirmed'),
        ('done', 'Completed'), ('cancelled', 'Cancelled'),
    ], required=True, default='pending', tracking=True, index=True)
    appointment_id = fields.Many2one('dental.appointment', readonly=True, copy=False)
    meeting_url = fields.Char(readonly=True, copy=False)
    attachment_ids = fields.Many2many('ir.attachment', string='Patient files', copy=False)
    crm_lead_id = fields.Many2one('crm.lead', string='CRM Kaydı', readonly=True, copy=False, index='btree_not_null')

    @api.depends('requested_start')
    def _compute_requested_stop(self):
        for rec in self:
            rec.requested_stop = rec.requested_start + timedelta(hours=1) if rec.requested_start else False

    @api.constrains('doctor_id', 'company_id')
    def _check_doctor_company(self):
        for rec in self:
            if rec.doctor_id and (not rec.doctor_id.is_dentist or rec.doctor_id.company_id != rec.company_id):
                raise ValidationError(_('The dentist must belong to this clinic.'))

    def action_confirm(self):
        for rec in self:
            if rec.state != 'pending':
                raise UserError(_('Only pending requests can be confirmed.'))
            if rec.request_type == 'preliminary':
                rec.write({'state': 'confirmed'})
                rec._send_confirmation()
                continue
            if not rec.doctor_id:
                raise UserError(_('Assign a dentist before confirming.'))
            self.env.cr.execute('SELECT id FROM hr_employee WHERE id = %s FOR UPDATE', [rec.doctor_id.id])
            if rec.doctor_id._dental_slot_is_taken(rec.requested_start, rec.requested_stop):
                raise UserError(_('This dentist already has an appointment at the requested time.'))
            appointment = self.env['dental.appointment'].create({
                'patient_id': rec.patient_id.id,
                'doctor_id': rec.doctor_id.id,
                'company_id': rec.company_id.id,
                'start_datetime': rec.requested_start,
                'stop_datetime': rec.requested_stop,
                'appointment_type': 'examination',
                'state': 'confirmed',
                'source': 'website',
                'notes': _('Online video consultation request #%s') % rec.id,
            })
            event = appointment.calendar_event_id
            event._set_discuss_videocall_location()
            event.write({'privacy': 'private', 'name': _('Online consultation: %s') % rec.patient_id.name})
            rec.write({'appointment_id': appointment.id, 'meeting_url': event.videocall_location,
                       'state': 'confirmed'})
            rec._send_confirmation()

    def _send_confirmation(self):
        self.ensure_one()
        if not self.email or (self.request_type == 'doctor' and not self.meeting_url):
            return
        local_time = pytz.utc.localize(self.requested_start).astimezone(
            pytz.timezone(self.timezone)).strftime('%d %B %Y, %H:%M')
        if self.request_type == 'preliminary':
            body = _(
                'Your preliminary conversation is confirmed for %s (%s). '
                'Our team will contact you by phone or WhatsApp. '
                'This conversation is for information only and does not replace diagnosis or treatment.'
            ) % (local_time, self.timezone)
            subject = _('Your preliminary conversation')
        else:
            body = _(
                'Your online dental consultation is confirmed for %s (%s). '
                'Join using this link: %s'
            ) % (local_time, self.timezone, self.meeting_url)
            subject = _('Your online dental consultation')
        self.env['mail.mail'].sudo().create({
            'subject': subject,
            'email_to': self.email,
            'body_html': '<p>%s</p>' % escape(body),
            'auto_delete': False,
        })
        self.message_post(body=_('Confirmation email queued for %s.') % self.email)

    def action_cancel(self):
        for rec in self:
            if rec.appointment_id and rec.appointment_id.state != 'cancelled':
                rec.appointment_id.action_cancel()
                if rec.appointment_id.calendar_event_id:
                    rec.appointment_id.calendar_event_id.show_as = 'free'
            rec.state = 'cancelled'

    def action_done(self):
        for rec in self:
            if rec.appointment_id and rec.appointment_id.state == 'confirmed':
                rec.appointment_id.action_done()
            rec.state = 'done'
