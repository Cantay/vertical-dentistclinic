from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Mevcut online görüşme kanallarını bekleme odasına çevir."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    consultations = env['dental.online.consultation'].search([
        ('appointment_id.calendar_event_id.videocall_channel_id', '!=', False),
        ('state', 'in', ('pending', 'confirmed')),
    ])
    for consultation in consultations:
        appointment = consultation.appointment_id
        appointment._dental_setup_waiting_room(appointment.calendar_event_id.videocall_channel_id)
