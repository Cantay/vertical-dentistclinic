def migrate(cr, version):
    """Give existing appointments the default status of their core state."""
    cr.execute("""
        UPDATE dental_appointment a
           SET status_id = s.id
          FROM (
                SELECT DISTINCT ON (core_state) id, core_state
                  FROM dental_appointment_status
                 WHERE active
              ORDER BY core_state, is_default DESC, sequence, id
               ) s
         WHERE a.status_id IS NULL AND a.state = s.core_state
    """)
