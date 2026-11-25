import logging
from datetime import datetime, time, timedelta
from urllib.parse import urlparse

import pytz
from markupsafe import Markup, escape

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)

# Website forms that feed the CRM. Each key has a matching utm.source record
# (data/crm_form_source_data.xml: utm_source_form_<key>).
DENTAL_FORM_SOURCES = [
    ('online_consultation', 'Online Görüşme Formu'),
    ('booking', 'Online Randevu Formu'),
    ('event_request', 'Dental Event Başvurusu'),
    ('quick_assessment', 'Hızlı Değerlendirme Formu'),
    ('assessment', 'Ön Değerlendirme Formu'),
    ('contact', 'İletişim Formu'),
    ('website_form', 'Diğer Web Formu'),
]


class CrmLead(models.Model):
    _inherit = 'crm.lead'

    dental_form_source = fields.Selection(
        DENTAL_FORM_SOURCES, string='Form Kaynağı', index=True, tracking=True,
        help='Bu kaydı oluşturan web sitesi formu.')
    dental_form_page = fields.Char(string='Form Sayfası', help='Formun gönderildiği sayfa.')
    dental_form_data = fields.Html(
        string='Form Verisi', readonly=True, copy=False, sanitize=True,
        help='Web formunda gönderilen alanların tamamı ve gönderim bilgileri.')

    dental_consultation_id = fields.Many2one(
        'dental.online.consultation', string='Online Görüşme', compute='_compute_dental_consultation')
    dental_consultation_needs_doctor = fields.Boolean(compute='_compute_dental_consultation')
    dental_consultation_info = fields.Char(compute='_compute_dental_consultation')

    is_health_tourism = fields.Boolean(string='Sağlık Turizmi Fırsatı')
    treatment_plan_ids = fields.One2many(
        'dental.treatment.plan', 'crm_lead_id', string='Tedavi Planları')
    agency_id = fields.Many2one(
        'res.partner', string='Acente',
        domain=[('is_health_tourism_agency', '=', True)])

    def action_create_treatment_plan(self):
        self.ensure_one()
        if self.treatment_plan_ids:
            plan = self.treatment_plan_ids[0]
        else:
            if not self.partner_id:
                self.partner_id = self.env['res.partner'].create({
                    'name': self.contact_name or self.partner_name or self.name,
                    'email': self.email_from,
                    'phone': self.phone,
                    'is_dental_patient': True,
                    'is_company': False,
                    'referring_agency_id': self.agency_id.id,
                })
            plan = self.env['dental.treatment.plan'].create({
                'patient_id': self.partner_id.id,
                'state': 'quote',
                'is_remote_quote': True,
                'crm_lead_id': self.id,
            })
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'dental.treatment.plan',
            'res_id': plan.id,
            'view_mode': 'form',
            'target': 'current',
        }

    # --- Website form leads ---

    @api.model
    def _dental_form_utm_source(self, form_source):
        return self.env.ref('dentistclinic.utm_source_form_%s' % form_source, raise_if_not_found=False)

    @api.model
    def _dental_has_utm_cookie(self, field_name):
        from odoo.http import request
        if not request:
            return False
        cookies = {field: cookie for _param, field, cookie in self.env['utm.mixin'].tracking_fields()}
        return bool(cookie_name := cookies.get(field_name)) and bool(request.cookies.get(cookie_name))

    @api.model
    def _dental_lead_type(self, team):
        if team:
            return 'lead' if team.use_leads else 'opportunity'
        use_leads = self.env.ref('crm.group_use_lead', raise_if_not_found=False)
        user_group = self.env.ref('base.group_user')
        return 'lead' if use_leads and use_leads in user_group.trans_implied_ids else 'opportunity'

    @api.model
    def _dental_form_data_html(self, form_source, items, page=None, submitted=None):
        """HTML table of a form submission: submitted fields, then submission details.

        ``items`` is a list of (label, value); empty values are skipped.
        """
        from odoo.http import request

        def rows(pairs):
            return Markup('').join(
                Markup('<tr><th style="width:34%%;">%s</th><td>%s</td></tr>') % (
                    label, Markup('<br/>').join(escape(line) for line in str(value).splitlines()))
                for label, value in pairs if value not in (None, False, ''))

        meta = [
            ('Form', dict(DENTAL_FORM_SOURCES).get(form_source, form_source)),
            ('Sayfa', urlparse(page).path if page else ''),
            ('Gönderim zamanı (UTC)', fields.Datetime.to_string(submitted or fields.Datetime.now())),
        ]
        if request and not submitted:
            meta += [
                ('Site dili', getattr(request, 'lang', None) and request.lang.code),
                ('Önceki sayfa', request.httprequest.referrer),
                ('Tarayıcı dili', request.httprequest.headers.get('Accept-Language', '').split(',')[0]),
            ]
        return Markup(
            '<table class="table table-sm table-borderless o_dental_form_data"><tbody>%s'
            '<tr><td colspan="2" class="pt-3 text-muted small fw-bold">GÖNDERİM BİLGİLERİ</td></tr>%s</tbody></table>'
        ) % (rows(items or []), rows(meta))

    @api.model
    def _dental_create_form_lead(self, form_source, vals, website=None, page=None, form_data=None, attachments=None):
        """Create the CRM record for a website form submission.

        ``form_data``: list of (label, value) as submitted, stored on the lead.
        ``attachments``: ir.attachment records (patient files) copied onto the lead.
        Never breaks the form: on error the submission is kept and the
        failure is logged, so a patient request is not lost.
        """
        Lead = self.sudo()
        vals = dict(vals)
        vals['dental_form_data'] = self._dental_form_data_html(form_source, form_data, page)
        team_id = vals.get('team_id')
        if not team_id and website and 'crm_default_team_id' in website._fields:
            team_id = website.crm_default_team_id.id
        if not vals.get('user_id') and website and 'crm_default_user_id' in website._fields:
            vals['user_id'] = website.crm_default_user_id.id or False
        team = self.env['crm.team'].sudo().browse(team_id).exists() if team_id else self.env['crm.team']
        vals.update({
            'team_id': team.id or False,
            'type': vals.get('type') or self._dental_lead_type(team),
            'dental_form_source': form_source,
            'dental_form_page': (urlparse(page).path if page else '')[:200] or False,
        })
        # Campaign traffic (?utm_source=...) is stored by Odoo in cookies and
        # filled in by utm.mixin.default_get when the field is left out; only
        # fall back to the form's own UTM source/medium for direct visits.
        if not self._dental_has_utm_cookie('source_id'):
            source = self._dental_form_utm_source(form_source)
            vals.setdefault('source_id', source.id if source else False)
        if not self._dental_has_utm_cookie('medium_id'):
            vals.setdefault('medium_id', self.env['utm.medium'].sudo()._fetch_or_create_utm_medium('website').id)
        try:
            with self.env.cr.savepoint():
                lead = Lead.create(vals)
                if attachments:
                    copies = attachments.sudo().copy({'res_model': 'crm.lead', 'res_id': lead.id})
                    lead.message_post(
                        body=Markup('Web formundan gelen dosyalar (%s)') % len(copies),
                        attachment_ids=copies.ids, message_type='comment', subtype_xmlid='mail.mt_note')
                return lead
        except Exception:
            _logger.exception('Dental website form (%s): CRM lead could not be created.', form_source)
            return Lead.browse()

    def _dental_form_records(self):
        """Form submissions (consultation / appointment / event request) behind this lead."""
        self.ensure_one()
        for model in ('dental.online.consultation', 'dental.appointment', 'dental.event.request'):
            records = self.env[model].search([('crm_lead_id', '=', self.id)], limit=1)
            if records:
                return records
        return None

    def _compute_dental_consultation(self):
        Consultation = self.env['dental.online.consultation']
        consultations = Consultation.search([('crm_lead_id', 'in', self.ids)], order='id desc') if self.ids else Consultation
        by_lead = {}
        for consultation in consultations:
            by_lead.setdefault(consultation.crm_lead_id.id, consultation)
        for lead in self:
            consultation = by_lead.get(lead.id, Consultation)
            lead.dental_consultation_id = consultation
            # A doctor consultation cannot be confirmed (meeting link) without a dentist.
            lead.dental_consultation_needs_doctor = bool(
                consultation and consultation.request_type == 'doctor'
                and consultation.state == 'pending' and not consultation.doctor_id)
            info = ''
            if consultation:
                start = fields.Datetime.context_timestamp(lead, consultation.requested_start)
                info = '%s · %s' % (
                    dict(consultation._fields['request_type']._description_selection(self.env)).get(consultation.request_type),
                    start.strftime('%d.%m.%Y %H:%M'))
                if consultation.doctor_id:
                    info += ' · %s' % consultation.doctor_id.name
            lead.dental_consultation_info = info

    def _dental_ensure_patient(self):
        """The lead's patient card, created from the lead's contact details if missing."""
        self.ensure_one()
        if not self.partner_id:
            self.partner_id = self.env['res.partner'].create({
                'name': self.contact_name or self.partner_name or self.name,
                'email': self.email_from,
                'phone': self.phone,
                'mobile': self.mobile,
                'country_id': self.country_id.id,
                'is_dental_patient': True,
                'is_company': False,
                'referring_agency_id': self.agency_id.id,
            })
        return self.partner_id

    def action_dental_plan_consultation(self):
        """New online video consultation for a lead that did not come from that form.

        Opens a pre-filled request; the user picks the time and dentist, saves,
        then confirms it from the request (meeting link + e-mail to the patient).
        """
        self.ensure_one()
        patient = self._dental_ensure_patient()
        consultation = self.env['dental.online.consultation']
        languages = dict(consultation._fields['preferred_language']._description_selection(self.env))
        lang = (self.lang_id.code or patient.lang or 'en')[:2]
        tz = pytz.timezone('Europe/Istanbul')
        tomorrow = fields.Date.context_today(self) + timedelta(days=1)
        start = tz.localize(datetime.combine(tomorrow, time(10, 0))).astimezone(pytz.utc).replace(tzinfo=None)
        return {
            'type': 'ir.actions.act_window',
            'name': _('Görüntülü Görüşme Planla'),
            'res_model': 'dental.online.consultation',
            'view_mode': 'form',
            'target': 'current',
            'context': {
                'default_name': '%s · %s' % (_('Online doctor consultation'), patient.name),
                'default_patient_id': patient.id,
                'default_request_type': 'doctor',
                'default_phone': self.phone or self.mobile or patient.mobile or patient.phone or False,
                'default_email': self.email_from or patient.email or False,
                'default_country_id': (self.country_id or patient.country_id).id or False,
                'default_preferred_language': lang if lang in languages else 'en',
                'default_requested_start': fields.Datetime.to_string(start),
                'default_timezone': 'Europe/Istanbul',
                'default_company_id': (self.company_id or self.env.company).id,
                'default_crm_lead_id': self.id,
            },
        }

    def action_open_dental_consultation(self):
        """Open the online consultation request (assign the dentist, confirm, meeting link)."""
        self.ensure_one()
        if not self.dental_consultation_id:
            return False
        return {
            'type': 'ir.actions.act_window',
            'name': self.dental_consultation_id.name,
            'res_model': 'dental.online.consultation',
            'res_id': self.dental_consultation_id.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_open_dental_form_record(self):
        record = self._dental_form_records()
        if not record:
            return False
        return {
            'type': 'ir.actions.act_window',
            'res_model': record._name,
            'res_id': record.id,
            'view_mode': 'form',
            'target': 'current',
        }


# One dental pipeline shared by every sales team (website leads, health
# tourism): xmlid -> (sequence, en_US, tr_TR, is_won). Odoo's default stages are
# merged into it (see _dental_setup_pipeline) and then removed.
DENTAL_PIPELINE = [
    ('crm_stage_health_tourism_lead', 1, 'New request', 'Yeni Talep', False),
    ('crm_stage_contacted', 2, 'Contacted', 'İletişime Geçildi', False),
    ('crm_stage_health_tourism_evaluation', 3, 'Pre-assessment', 'Ön Değerlendirme', False),
    ('crm_stage_health_tourism_quote_sent', 4, 'Quote sent', 'Teklif Gönderildi', False),
    ('crm_stage_health_tourism_approved', 5, 'Approved', 'Onaylandı', False),
    ('crm_stage_health_tourism_travel_planned', 6, 'Travel planned', 'Seyahat Planlandı', False),
    ('crm_stage_health_tourism_in_clinic', 7, 'In clinic', 'Klinikte', False),
    ('crm_stage_health_tourism_completed', 8, 'Completed', 'Tamamlandı', True),
]
# Odoo default stage -> dental stage its records move to.
DEFAULT_STAGE_MAP = {
    'crm.stage_lead1': 'crm_stage_health_tourism_lead',
    'crm.stage_lead2': 'crm_stage_contacted',
    'crm.stage_lead3': 'crm_stage_health_tourism_quote_sent',
    'crm.stage_lead4': 'crm_stage_health_tourism_completed',
}


class CrmStage(models.Model):
    _inherit = 'crm.stage'

    @api.model
    def _dental_setup_pipeline(self):
        """Make the dental stages the only pipeline, for all teams.

        Idempotent: safe on install (data file) and from migrations.
        """
        Stage = self.sudo().with_context(active_test=False)
        IMD = self.env['ir.model.data'].sudo()
        tr_active = bool(self.env['res.lang'].sudo()._lang_get('tr_TR'))
        stages = {}
        for xmlid, seq, en, tr, won in DENTAL_PIPELINE:
            stage = self.env.ref('dentistclinic.%s' % xmlid, raise_if_not_found=False)
            vals = {'sequence': seq, 'is_won': won, 'team_id': False, 'fold': False}
            if not stage:
                stage = Stage.with_context(lang='en_US').create(dict(vals, name=en))
                IMD.create({'module': 'dentistclinic', 'name': xmlid, 'model': 'crm.stage',
                            'res_id': stage.id, 'noupdate': True})
            else:
                stage.with_context(lang='en_US').write(dict(vals, name=en))
            if tr_active:
                stage.with_context(lang='tr_TR').write({'name': tr})
            stages[xmlid] = stage
        Lead = self.env['crm.lead'].sudo().with_context(active_test=False)
        for old_xmlid, new_xmlid in DEFAULT_STAGE_MAP.items():
            old = self.env.ref(old_xmlid, raise_if_not_found=False)
            if not old or old == stages[new_xmlid]:
                continue
            leads = Lead.search([('stage_id', '=', old.id)])
            if leads:
                leads.write({'stage_id': stages[new_xmlid].id})
            _logger.info('Dental pipeline: %s lead(s) moved from "%s" to "%s"; stage removed.',
                         len(leads), old.name, stages[new_xmlid].name)
            old.unlink()
        return True
