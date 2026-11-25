import base64
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import phonenumbers

from odoo import fields, http
from odoo.http import request


TIMEZONE = ZoneInfo('Europe/Istanbul')
HOURS = (10, 11, 14, 15, 16, 17)
MAX_DAYS = 60
PHOTO_LIMIT = 5 * 1024 * 1024
XRAY_LIMIT = 20 * 1024 * 1024
MAX_PHOTOS = 10
MAX_XRAYS = 5
TOTAL_UPLOAD_LIMIT = 50 * 1024 * 1024


def _collect_uploads(files):
    """Read and validate grouped files, including fields from older cached forms."""
    groups = (
        ('document', files.getlist('files'), 10, XRAY_LIMIT),
        ('photo', files.getlist('photos') + [files.get(key) for key in ('photo_front', 'photo_right', 'photo_left')],
         MAX_PHOTOS, PHOTO_LIMIT),
        ('xray', files.getlist('xrays') + [files.get('xray')], MAX_XRAYS, XRAY_LIMIT),
    )
    uploads = []
    total_size = 0
    for group, candidates, max_count, limit in groups:
        selected = [upload for upload in candidates if upload and upload.filename]
        if len(selected) > max_count:
            raise ValueError(f'Too many {group} files. Maximum {max_count}.')
        for upload in selected:
            content = upload.read(limit + 1)
            if len(content) > limit:
                raise ValueError(f'Each file in this upload group must be no larger than {limit // (1024 * 1024)} MB.')
            total_size += len(content)
            if total_size > TOTAL_UPLOAD_LIMIT:
                raise ValueError('Total uploads cannot exceed 50 MB.')
            kind = None
            if content.startswith(b'\xff\xd8\xff'):
                kind = 'image/jpeg'
            elif content.startswith(b'\x89PNG\r\n\x1a\n'):
                kind = 'image/png'
            elif content.startswith(b'RIFF') and content[8:12] == b'WEBP':
                kind = 'image/webp'
            elif group in ('xray', 'document') and content.startswith(b'%PDF-'):
                kind = 'application/pdf'
            elif group in ('xray', 'document') and content[128:132] == b'DICM':
                kind = 'application/dicom'
            if not kind:
                raise ValueError('Upload JPEG, PNG or WebP photos; X-rays may also be PDF or DICOM.')
            filename = upload.filename.replace('\\', '/').rsplit('/', 1)[-1][:100]
            uploads.append((group, filename, content, kind))
    return uploads


class OnlineConsultationController(http.Controller):
    def _start(self, day, hour):
        local = datetime.combine(day, datetime.min.time()).replace(hour=hour, tzinfo=TIMEZONE)
        return local.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)

    def _valid_day(self, value):
        try:
            day = datetime.strptime(value, '%Y-%m-%d').date()
        except (ValueError, TypeError):
            return None
        today = datetime.now(TIMEZONE).date()
        return day if today <= day <= today + timedelta(days=MAX_DAYS) and day.weekday() != 6 else None

    @http.route('/dentistclinic/online-consultation/slots', type='http', auth='public',
                methods=['GET'], website=True, sitemap=False)
    def slots(self, date=None, request_type='doctor', **kwargs):
        day = self._valid_day(date)
        if not day:
            return request.make_json_response({'success': False, 'error': 'Choose a date within the next 60 days, Monday to Saturday.'})
        if request_type not in ('preliminary', 'doctor'):
            return request.make_json_response({'success': False, 'error': 'Choose a valid conversation type.'}, status=400)
        env = request.env(su=True)
        company = request.website.company_id
        now = fields.Datetime.now() + timedelta(hours=24)
        starts = [self._start(day, hour) for hour in HOURS]
        taken = env['dental.online.consultation'].search([
            ('company_id', '=', company.id), ('state', 'in', ('pending', 'confirmed')),
            ('request_type', '=', request_type),
            ('requested_start', 'in', starts),
        ]).mapped('requested_start')
        return request.make_json_response({
            'success': True, 'timezone': 'Europe/Istanbul',
            'slots': [{'start': fields.Datetime.to_string(start), 'label': f'{hour:02d}:00'}
                      for hour, start in zip(HOURS, starts) if start >= now and start not in taken],
        })

    @http.route('/dentistclinic/online-consultation/submit', type='http', auth='public',
                methods=['POST'], website=True, csrf=True, sitemap=False)
    def submit(self, **post):
        def fail(message):
            return request.make_json_response({'success': False, 'error': message}, status=400)

        if post.get('website_url'):
            return fail('Unable to process this request.')
        name = (post.get('name') or '').strip()[:140]
        phone = (post.get('phone') or '').strip()[:40]
        email = (post.get('email') or '').strip()[:140]
        country = post.get('country_id')
        language = post.get('preferred_language')
        request_type = (post.get('request_type') or 'doctor').strip()
        day = self._valid_day(post.get('date'))
        try:
            hour = int(post.get('hour'))
            country_id = int(country)
        except (TypeError, ValueError):
            return fail('Please check the date, time and country.')
        if not name or not phone or '@' not in email or not post.get('privacy_consent'):
            return fail('Complete all required fields and accept the privacy notice.')
        try:
            parsed_phone = phonenumbers.parse(phone, None)
        except phonenumbers.NumberParseException:
            return fail('Enter a valid phone number with country code.')
        if not phonenumbers.is_possible_number(parsed_phone):
            return fail('Enter a valid phone number with country code.')
        phone = phonenumbers.format_number(parsed_phone, phonenumbers.PhoneNumberFormat.E164)
        if language not in ('en', 'tr', 'ru', 'de', 'nl'):
            return fail('Choose a consultation language.')
        if request_type not in ('preliminary', 'doctor'):
            return fail('Choose a valid conversation type.')
        if not day or hour not in HOURS:
            return fail('Choose an available date and time.')
        start = self._start(day, hour)
        if start < fields.Datetime.now() + timedelta(hours=24):
            return fail('Choose a time at least 24 hours from now.')
        env = request.env(su=True)
        company = request.website.company_id
        country_rec = env['res.country'].browse(country_id).exists()
        if not country_rec:
            return fail('Choose a valid country.')

        try:
            uploads = _collect_uploads(request.httprequest.files)
        except ValueError as error:
            return fail(str(error))
        # Serialize requests for this clinic so two patients cannot take one slot.
        env.cr.execute('SELECT id FROM res_company WHERE id = %s FOR UPDATE', [company.id])
        existing = env['dental.online.consultation'].search_count([
            ('company_id', '=', company.id), ('requested_start', '=', start),
            ('request_type', '=', request_type),
            ('state', 'in', ('pending', 'confirmed')),
        ])
        if existing:
            return fail('This time has just been taken. Please choose another time.')
        partner = env['res.partner'].search([
            ('company_id', 'in', [False, company.id]),
            ('email', '=ilike', email), ('is_dental_patient', '=', True),
        ], limit=1)
        if not partner:
            partner = env['res.partner'].create({
                'name': name, 'phone': phone, 'mobile': phone, 'email': email,
                'country_id': country_id, 'company_id': company.id,
                'is_dental_patient': True, 'is_company': False,
            })
        consultation = env['dental.online.consultation'].create({
            'name': f'{"Preliminary conversation" if request_type == "preliminary" else "Online doctor consultation"} · {name}',
            'company_id': company.id, 'request_type': request_type,
            'patient_id': partner.id, 'phone': phone, 'email': email,
            'country_id': country_id, 'preferred_language': language,
            'requested_start': start, 'timezone': 'Europe/Istanbul',
            'notes': (post.get('notes') or '').strip()[:2000],
        })
        for key, filename, content, kind in uploads:
            attachment = env['ir.attachment'].create({
                'name': f'{key}: {filename}', 'type': 'binary',
                'datas': base64.b64encode(content), 'mimetype': kind,
                'res_model': consultation._name, 'res_id': consultation.id,
                'public': False,
            })
            consultation.attachment_ids = [(4, attachment.id)]
        consultation.crm_lead_id = env['crm.lead']._dental_create_form_lead('online_consultation', {
            'name': consultation.name,
            'partner_id': partner.id,
            'contact_name': name,
            'email_from': email,
            'phone': phone,
            'country_id': country_id,
            'company_id': company.id,
            'description': '\n'.join(filter(None, [
                'Online görüşme talebi: %s' % dict(consultation._fields['request_type'].selection).get(request_type),
                'İstenen zaman (GMT+3): %s %02d:00' % (day, hour),
                'Dil: %s' % language,
                'Yüklenen dosya: %s' % len(uploads) if uploads else '',
                consultation.notes,
            ])),
            'dental_kvkk_consent': bool(post.get('privacy_consent')),
        }, website=request.website, page='/online-consultation', form_data=[
            ('Görüşme türü', dict(consultation._fields['request_type'].selection).get(request_type)),
            ('Ad soyad', name),
            ('Telefon', phone),
            ('E-posta', email),
            ('Ülke', country_rec.name),
            ('Görüşme dili', dict(consultation._fields['preferred_language'].selection).get(language, language)),
            ('İstenen zaman (GMT+3)', '%s %02d:00' % (day, hour)),
            ('Yüklenen dosyalar', ', '.join(filename for _key, filename, _content, _kind in uploads)),
            ('Not', consultation.notes),
            ('Gizlilik onayı', 'Evet' if post.get('privacy_consent') else 'Hayır'),
        ], attachments=consultation.attachment_ids)
        return request.make_json_response({
            'success': True, 'reference': consultation.id,
            'message': 'Your request has been received. Our team will review it and confirm your appointment by email.',
        })
