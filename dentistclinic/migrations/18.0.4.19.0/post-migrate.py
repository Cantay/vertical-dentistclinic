"""Backfill dental.treatment.plan.confirmed_date for plans confirmed before the field existed.

Uses the first chatter tracking of the state field moving to "confirmed";
falls back to the plan's last update date when no tracking exists.
"""


def migrate(cr, version):
    cr.execute("""
        WITH first_confirm AS (
            SELECT m.res_id AS plan_id, MIN(m.date)::date AS confirmed_on
              FROM mail_tracking_value v
              JOIN mail_message m ON m.id = v.mail_message_id
              JOIN ir_model_fields f ON f.id = v.field_id
             WHERE m.model = 'dental.treatment.plan'
               AND f.model = 'dental.treatment.plan' AND f.name = 'state'
               AND v.new_value_char IN ('Onaylandı', 'Confirmed')
             GROUP BY m.res_id
        )
        UPDATE dental_treatment_plan p
           SET confirmed_date = COALESCE(fc.confirmed_on, p.write_date::date)
          FROM dental_treatment_plan p2
          LEFT JOIN first_confirm fc ON fc.plan_id = p2.id
         WHERE p.id = p2.id
           AND p.confirmed_date IS NULL
           AND p.state IN ('confirmed', 'in_progress', 'done')
    """)
