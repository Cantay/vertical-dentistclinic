from odoo import http
from odoo.http import request


class DentistClinicFeedback(http.Controller):

    def _feedback(self, token):
        if not token or len(token) < 16:
            return None
        return request.env['dental.feedback'].sudo().search([('access_token', '=', token)], limit=1) or None

    def _lang(self, feedback):
        lang = (feedback.patient_id.lang or 'en_US') if feedback else 'en_US'
        return 'tr' if lang.startswith('tr') else 'en'

    @http.route('/dentistclinic/feedback/<string:token>', type='http', auth='public', website=True, sitemap=False)
    def feedback_page(self, token, **kwargs):
        feedback = self._feedback(token)
        if not feedback:
            raise request.not_found()
        return request.render('dentistclinic.portal_feedback_page', {
            'feedback': feedback, 'tr': self._lang(feedback) == 'tr', 'preset': kwargs.get('score'),
        })

    @http.route('/dentistclinic/feedback/<string:token>/submit', type='http', auth='public', website=True,
                methods=['POST'], sitemap=False)
    def feedback_submit(self, token, score=None, comment=None, **kwargs):
        feedback = self._feedback(token)
        if not feedback:
            raise request.not_found()
        if feedback.state != 'answered' and score in ('1', '2', '3', '4', '5'):
            feedback._answer(int(score), (comment or '')[:2000])
        return request.redirect('/dentistclinic/feedback/%s' % token)
