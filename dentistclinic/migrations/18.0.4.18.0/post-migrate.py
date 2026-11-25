"""One dental CRM pipeline for all teams.

Health tourism stages become shared (no team), "Contacted" is added, and
Odoo's default stages (New / Qualified / Proposition / Won) are merged into
the dental stages and removed. Existing leads keep their position.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['crm.stage']._dental_setup_pipeline()
