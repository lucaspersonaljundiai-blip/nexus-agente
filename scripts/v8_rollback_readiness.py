"""Read-only rollback blocker inventory, never a rollback authorization.

Use only an independently authorized owner connection after stopping all
consumers. A clean snapshot is necessary, NOT sufficient, for rollback;
provider reconciliation and code compatibility require separate evidence.
No credentials, record contents, identifiers, SQL errors or mutations emitted.
"""
from contextlib import closing

# Fixed aggregate-only queries across the entire isolated installation.
CHECKS = {
    'attendance_attempts': "SELECT count(*) FROM nexus_v7_test.v8_attendance_attempt",
    'attendance_reviews': "SELECT count(*) FROM nexus_v7_test.v8_attendance_review",
    'unclosed_runs': "SELECT count(*) FROM nexus_v6_test.runs WHERE fence_state<>'CLOSED' OR relay_enabled",
    'active_leases': "SELECT count(*) FROM nexus_v6_test.leases WHERE state='ACTIVE'",
    'uncertain_bookings': "SELECT count(*) FROM nexus_v6_test.bookings WHERE state<>'CONFIRMED'",
    'legacy_outbound': "SELECT count(*) FROM nexus_v6_test.outbound_attempts WHERE state IN ('ATTEMPTED','UNKNOWN')",
    'legacy_outbox': "SELECT count(*) FROM nexus_v7_test.outbox WHERE state IN ('ATTEMPTED','UNKNOWN')",
    'media': "SELECT count(*) FROM nexus_v7_test.media_assets WHERE state IN ('ATTEMPTED','UNKNOWN')",
    'session_epochs': "SELECT count(*) FROM nexus_v7_test.v8_session_epochs WHERE phase<>'CLOSED'",
    'session_claims': "SELECT count(*) FROM nexus_v7_test.v8_session_booking_claims WHERE status IN ('CLAIMED','UNKNOWN')",
    'session_outbox': "SELECT count(*) FROM nexus_v7_test.v8_session_outbox WHERE state IN ('PLANNED','ATTEMPTED','UNKNOWN')",
    'intake_outbox': "SELECT count(*) FROM nexus_v7_test.v8_intake_outbox WHERE state IN ('PLANNED','ATTEMPTED','UNKNOWN')",
    'native_changes': "SELECT count(*) FROM nexus_v7_test.v8_change_operations WHERE phase NOT IN ('APPLIED','REJECTED','CONFLICT','EXPIRED','ABORTED')",
    'native_pending': "SELECT count(*) FROM nexus_v7_test.v8_booking_current WHERE pending_change_id IS NOT NULL",
    'native_outbox': "SELECT count(*) FROM nexus_v7_test.v8_change_outbox WHERE state IN ('PLANNED','ATTEMPTED','UNKNOWN')",
    'live_waitlist_offers': "SELECT count(*) FROM nexus_v7_test.v8_slot_waitlist_offers WHERE expires_at>transaction_timestamp()",
    'unrouted_recovery': "SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_recovery WHERE state<>'RECOVERED' OR notice_state IN ('ATTEMPTED','UNKNOWN')",
    'legacy_unique_conflicts': "SELECT count(*) FROM (SELECT clinic_id,calendar_id,slot_id FROM nexus_v6_test.bookings GROUP BY clinic_id,calendar_id,slot_id HAVING count(*)>1) AS history",
}


def inspect(connect, *, expected_database):
    """Return fixed status and counts. Any missing schema/access is a blocker."""
    if not isinstance(expected_database, str) or not expected_database:
        return dict(status='UNAVAILABLE', rollback_authorized=False, counts={})
    try:
        with closing(connect()) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
                    cur.execute('SELECT current_database()')
                    if cur.fetchone() != (expected_database,):
                        return dict(status='WRONG_DATABASE', rollback_authorized=False, counts={})
                    counts = {}
                    for name, statement in CHECKS.items():
                        cur.execute(statement)
                        value, = cur.fetchone()
                        if type(value) is not int or value < 0:
                            raise ValueError('invalid count')
                        counts[name] = value
            finally:
                conn.rollback()
        return dict(status='BLOCKED' if any(counts.values()) else 'NO_LISTED_BLOCKERS',
                    rollback_authorized=False, counts=counts)
    except Exception:
        return dict(status='UNAVAILABLE', rollback_authorized=False, counts={})
