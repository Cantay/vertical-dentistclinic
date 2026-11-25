"""Fill the new "Form data" tab of existing website-form leads from their description."""
from odoo import SUPERUSER_ID, api
from odoo.tools import html2plaintext


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Lead = env['crm.lead'].with_context(active_test=False)
    for lead in Lead.search([('dental_form_source', '!=', False), ('dental_form_data', '=', False)]):
        items = []
        for line in html2plaintext(lead.description or '').splitlines():
            line = line.strip()
            if not line or set(line) <= {'_', '-'}:
                continue
            label, sep, value = line.partition(':')
            items.append((label.strip(), value.strip()) if sep and value.strip() and len(label) < 60 else ('Not', line))
        items += [('Ad soyad', lead.contact_name), ('Telefon', lead.phone), ('E-posta', lead.email_from)]
        items.append(('Kayıt', 'Eski kayıt: açıklama alanından aktarıldı'))
        lead.dental_form_data = Lead._dental_form_data_html(
            lead.dental_form_source, items, lead.dental_form_page, submitted=lead.create_date)
