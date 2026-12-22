from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

# States that occupy a dentist or a room.
BLOCKING_STATES = ('draft', 'confirmed', 'done')
TYPE_LABELS = {'examination': 'Muayene', 'control': 'Kontrol', 'treatment': 'Tedavi', 'emergency': 'Acil'}


class DentalAppointment(models.Model):
    _inherit = 'dental.appointment'

    room_id = fields.Many2one('dental.room', string='Oda / Koltuk', index='btree_not_null',
                              domain="[('company_id', 'in', (company_id, False))]")
    status_id = fields.Many2one('dental.appointment.status', string='Randevu Durumu', index='btree_not_null',
                                tracking=True, copy=False)
    status_color = fields.Char(related='status_id.color', string='Durum Rengi')
    arrival_datetime = fields.Datetime(string='Varış Saati', copy=False)
    delay_minutes = fields.Integer(string='Gecikme (dk)', compute='_compute_delay_minutes', store=True)
    package_id = fields.Many2one('dental.patient.package', string='Paket', index='btree_not_null',
                                 domain="[('patient_id', '=', patient_id), ('state', '=', 'active')]")
    deposit_amount = fields.Monetary(string='Kapora', currency_field='deposit_currency_id', copy=False)
    deposit_currency_id = fields.Many2one('res.currency', string='Kapora Para Birimi', copy=False,
                                          default=lambda self: self.env.company.currency_id)
    deposit_move_id = fields.Many2one('account.move', string='Kapora Faturası', copy=False, readonly=True)
    deposit_state = fields.Selection([
        ('none', 'Yok'),
        ('requested', 'Bekleniyor'),
        ('paid', 'Ödendi'),
    ], string='Kapora Durumu', compute='_compute_deposit_state')
    deposit_url = fields.Char(string='Ödeme Bağlantısı', compute='_compute_deposit_state')
    feedback_ids = fields.One2many('dental.feedback', 'appointment_id', string='Memnuniyet')
    feedback_score = fields.Integer(string='Memnuniyet Puanı', compute='_compute_feedback_score')

    # ------------------------------------------------------------------
    # Computes
    # ------------------------------------------------------------------

    @api.depends('arrival_datetime', 'start_datetime')
    def _compute_delay_minutes(self):
        for appointment in self:
            if appointment.arrival_datetime and appointment.start_datetime:
                delta = (appointment.arrival_datetime - appointment.start_datetime).total_seconds() / 60
                appointment.delay_minutes = max(int(round(delta)), 0)
            else:
                appointment.delay_minutes = 0

    @api.depends('deposit_move_id', 'deposit_move_id.payment_state', 'deposit_move_id.state')
    def _compute_deposit_state(self):
        for appointment in self:
            move = appointment.deposit_move_id
            if not move or move.state == 'cancel':
                appointment.deposit_state = 'none'
                appointment.deposit_url = False
            else:
                paid = move.payment_state in ('paid', 'in_payment')
                appointment.deposit_state = 'paid' if paid else 'requested'
                appointment.deposit_url = False if paid else move.get_base_url() + move.get_portal_url()

    @api.depends('feedback_ids.score', 'feedback_ids.state')
    def _compute_feedback_score(self):
        for appointment in self:
            answered = appointment.feedback_ids.filtered(lambda f: f.state == 'answered')
            appointment.feedback_score = int(answered[:1].score or 0) if answered else 0

    # ------------------------------------------------------------------
    # Conflicts: a dentist or a room cannot hold two appointments at once
    # ------------------------------------------------------------------

    @api.constrains('doctor_id', 'room_id', 'start_datetime', 'stop_datetime', 'state')
    def _check_dental_overlap(self):
        if self.env.context.get('dental_skip_overlap_check'):
            return
        for appointment in self:
            # Only planned appointments are checked: marking a past one done or
            # no-show must not fail because of an old overlap.
            if appointment.state not in ('draft', 'confirmed') or not appointment.start_datetime:
                continue
            stop = appointment.stop_datetime or appointment.start_datetime
            if stop <= appointment.start_datetime:
                continue
            base = [
                ('id', '!=', appointment.id),
                ('state', 'in', BLOCKING_STATES),
                ('start_datetime', '<', stop),
                ('stop_datetime', '>', appointment.start_datetime),
            ]
            for field, label in (('doctor_id', _('Hekim')), ('room_id', _('Oda'))):
                resource = appointment[field]
                if not resource:
                    continue
                clash = self.sudo().search(base + [(field, '=', resource.id)], limit=1)
                if clash:
                    tz = self.env.user.tz or appointment.company_id.partner_id.tz or "Europe/Istanbul"
                    local = fields.Datetime.context_timestamp(self.with_context(tz=tz), clash.start_datetime)
                    raise ValidationError(_(
                        '%(label)s %(name)s bu saatte dolu: %(patient)s, %(time)s.',
                        label=label, name=resource.display_name, patient=clash.patient_id.name,
                        time=local.strftime('%d.%m.%Y %H:%M')))

    @api.onchange('doctor_id')
    def _onchange_doctor_room(self):
        if self.doctor_id.dental_room_id and not self.room_id:
            self.room_id = self.doctor_id.dental_room_id

    # ------------------------------------------------------------------
    # Status <-> core state
    # ------------------------------------------------------------------

    def _status_vals(self, vals, current_state=None):
        """Keep status_id and state in step; returns the vals to write."""
        Status = self.env['dental.appointment.status']
        vals = dict(vals)
        if vals.get('status_id'):
            status = Status.browse(vals['status_id'])
            vals['state'] = status.core_state
            if status.marks_arrival and 'arrival_datetime' not in vals:
                vals['arrival_datetime'] = fields.Datetime.now()
        elif 'state' in vals or current_state is None:
            status = Status._default_for_state(vals.get('state') or current_state or 'draft')
            if status:
                vals['status_id'] = status.id
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        vals_list = [self._status_vals(vals) for vals in vals_list]
        appointments = super().create(vals_list)
        appointments.filtered(lambda a: a.state == 'done')._dental_after_done()
        return appointments

    def write(self, vals):
        if vals.get('status_id') or 'state' in vals:
            vals = self._status_vals(vals, current_state=vals.get('state') or 'draft')
        was_done = self.filtered(lambda a: a.state == 'done')
        res = super().write(vals)
        if vals.get('state') == 'done':
            (self - was_done)._dental_after_done()
        if any(f in vals for f in ('room_id', 'appointment_type', 'status_id', 'notes')):
            for appointment in self:
                appointment._sync_calendar_event()
        return res

    def _dental_after_done(self):
        for appointment in self:
            if not appointment.arrival_datetime:
                appointment.with_context(dental_skip_overlap_check=True).arrival_datetime = fields.Datetime.now()
            if appointment.company_id.dentistclinic_feedback_enabled:
                self.env['dental.feedback']._request_for(appointment)

    # ------------------------------------------------------------------
    # Calendar: the dentist owns the event, so it syncs to the dentist's
    # Google Calendar (google_calendar). The patient is not an attendee, so
    # Google never sends the patient an invitation.
    # ------------------------------------------------------------------

    def _sync_calendar_event(self):
        self.ensure_one()
        doctor_user = self.doctor_id.user_id
        parts = [TYPE_LABELS.get(self.appointment_type, ''), self.room_id.name or '']
        event_vals = {
            'name': '%s · %s' % (self.patient_id.name or _('Randevu'), ' · '.join(p for p in parts if p)),
            'start': self.start_datetime,
            'stop': self.stop_datetime or self.start_datetime,
            'partner_ids': [(6, 0, doctor_user.partner_id.ids)],
            'location': self.room_id.name or False,
            'description': self.notes or False,
            'privacy': 'private',
        }
        if doctor_user:
            event_vals['user_id'] = doctor_user.id
        Event = self.env['calendar.event'].sudo().with_context(no_mail_to_attendees=True)
        if self.calendar_event_id:
            self.calendar_event_id.sudo().with_context(no_mail_to_attendees=True).write(event_vals)
        else:
            self.calendar_event_id = Event.create(event_vals)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def action_request_deposit(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Kapora iste'),
            'res_model': 'dental.deposit.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_appointment_id': self.id},
        }

    def action_open_deposit(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'account.move',
            'res_id': self.deposit_move_id.id,
            'view_mode': 'form',
        }

    def action_mark_arrived(self):
        status = self.env['dental.appointment.status'].search([('marks_arrival', '=', True)], limit=1)
        for appointment in self:
            if status:
                appointment.status_id = status
            elif not appointment.arrival_datetime:
                appointment.arrival_datetime = fields.Datetime.now()
