from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models

BOOKED = ('draft', 'confirmed', 'done')


class DentalAppointmentReport(models.AbstractModel):
    """Data for the "Randevu Raporu" screen: occupancy, no-show, cancellation,
    delay, revenue and satisfaction per dentist and per room."""
    _name = 'dental.appointment.report'
    _description = 'Randevu Raporu'

    def _minutes(self, start, stop):
        return max((stop - start).total_seconds() / 60.0, 0.0)

    def _work_minutes(self, calendar, resource, start, end, tz):
        if not calendar:
            return 0.0
        intervals = calendar._work_intervals_batch(start, end, resources=resource or None, tz=tz)
        key = resource.id if resource else False
        return sum(self._minutes(a, b) for a, b, _r in intervals[key])

    @api.model
    def get_report(self, date_from, date_to):
        company = self.env.company
        tz = pytz.timezone(self.env.user.tz or company.partner_id.tz or 'Europe/Istanbul')
        day_from = fields.Date.to_date(date_from)
        day_to = fields.Date.to_date(date_to)
        start = tz.localize(datetime.combine(day_from, time.min))
        end = tz.localize(datetime.combine(day_to + timedelta(days=1), time.min))
        start_utc = start.astimezone(pytz.utc).replace(tzinfo=None)
        end_utc = end.astimezone(pytz.utc).replace(tzinfo=None)

        appointments = self.env['dental.appointment'].search([
            ('company_id', '=', company.id),
            ('start_datetime', '>=', start_utc),
            ('start_datetime', '<', end_utc),
        ])
        lines = self.env['dental.treatment.line'].search([
            ('appointment_id', 'in', appointments.ids),
            ('state', 'in', ('done', 'invoiced')),
        ])
        feedback = self.env['dental.feedback'].search([
            ('appointment_id', 'in', appointments.ids), ('state', '=', 'answered')])

        def revenue_of(line_set):
            total = 0.0
            for line in line_set:
                currency = line.currency_id or company.currency_id
                when = line.appointment_id.start_datetime.date() if line.appointment_id else fields.Date.today()
                total += currency._convert(line.price_subtotal, company.currency_id, company, when)
            return total

        def block(appts, available, extra=None):
            booked = appts.filtered(lambda a: a.state in BOOKED)
            minutes = sum(self._minutes(a.start_datetime, a.stop_datetime or a.start_datetime) for a in booked)
            done = len(appts.filtered(lambda a: a.state == 'done'))
            no_show = len(appts.filtered(lambda a: a.state == 'no_show'))
            cancelled = len(appts.filtered(lambda a: a.state == 'cancelled'))
            arrived = appts.filtered(lambda a: a.state == 'done' and a.arrival_datetime)
            late = arrived.filtered(lambda a: a.delay_minutes > 5)
            row = {
                'appointments': len(appts),
                'booked_hours': round(minutes / 60.0, 1),
                'available_hours': round(available / 60.0, 1),
                'occupancy': round(100.0 * minutes / available, 1) if available else None,
                'done': done,
                'no_show': no_show,
                'cancelled': cancelled,
                'no_show_rate': round(100.0 * no_show / (done + no_show), 1) if done + no_show else 0.0,
                'cancel_rate': round(100.0 * cancelled / len(appts), 1) if appts else 0.0,
                'late': len(late),
                'avg_delay': round(sum(late.mapped('delay_minutes')) / len(late), 0) if late else 0,
            }
            if extra:
                row.update(extra)
            return row

        doctors = []
        for doctor in self.env['hr.employee'].search([('is_dentist', '=', True), ('company_id', 'in', (company.id, False))]):
            appts = appointments.filtered(lambda a, d=doctor: a.doctor_id == d)
            calendar = doctor.resource_calendar_id or company.resource_calendar_id
            available = self._work_minutes(calendar, doctor.resource_id, start, end, tz)
            scores = feedback.filtered(lambda f, d=doctor: f.doctor_id == d).mapped('score_value')
            doctors.append(block(appts, available, {
                'id': doctor.id,
                'name': doctor.name,
                'revenue': round(revenue_of(lines.filtered(lambda l, ids=appts.ids: l.appointment_id.id in ids)), 2),
                'feedback_avg': round(sum(scores) / len(scores), 1) if scores else None,
                'feedback_count': len(scores),
            }))

        rooms = []
        company_available = self._work_minutes(company.resource_calendar_id, None, start, end, tz)
        for room in self.env['dental.room'].search([('company_id', 'in', (company.id, False))]):
            appts = appointments.filtered(lambda a, r=room: a.room_id == r)
            rooms.append(block(appts, company_available, {'id': room.id, 'name': room.name, 'color': room.color}))

        days = {}
        for appointment in appointments:
            key = fields.Datetime.context_timestamp(self, appointment.start_datetime).date().isoformat()
            day = days.setdefault(key, {'date': key, 'done': 0, 'no_show': 0, 'cancelled': 0, 'planned': 0})
            bucket = appointment.state if appointment.state in ('done', 'no_show', 'cancelled') else 'planned'
            day[bucket] += 1

        all_scores = feedback.mapped('score_value')
        total = block(appointments, sum(d['available_hours'] for d in doctors) * 60.0, {
            'revenue': round(sum(d['revenue'] for d in doctors), 2),
            'feedback_avg': round(sum(all_scores) / len(all_scores), 1) if all_scores else None,
            'feedback_count': len(all_scores),
        })
        return {
            'date_from': fields.Date.to_string(day_from),
            'date_to': fields.Date.to_string(day_to),
            'currency': {'name': company.currency_id.name, 'symbol': company.currency_id.symbol},
            'total': total,
            'doctors': doctors,
            'rooms': rooms,
            'days': [days[k] for k in sorted(days)],
            'feedback_comments': [{
                'patient': f.patient_id.name, 'doctor': f.doctor_id.name, 'score': f.score_value,
                'comment': f.comment, 'date': fields.Date.to_string(f.answered_date.date()) if f.answered_date else '',
            } for f in feedback.filtered('comment').sorted('answered_date', reverse=True)[:10]],
        }
