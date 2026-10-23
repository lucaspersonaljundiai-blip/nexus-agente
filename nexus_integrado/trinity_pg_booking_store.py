"""Opt-in PostgreSQL booking claim store for synthetic pilot integration.

No connection is opened here. Caller injects a dedicated psycopg-compatible
connection factory for an isolated test database with the migration applied.
One transaction per method. The UNIQUE slot constraint serializes contenders.
Do not use in production without security review, tenant authorization, leases,
reconciliation and a recovery worker.
"""
from trinity_booking_boundary import Outcome

class PostgresBookingStore:
    def __init__(self, connection_factory, clinic_id):
        if not callable(connection_factory) or not isinstance(clinic_id, str) or not clinic_id:
            raise ValueError("trusted connection factory and clinic required")
        self.connection_factory = connection_factory
        self.clinic_id = clinic_id

    def claim(self, booking_id, slot_key):
        if not booking_id or not slot_key:
            raise ValueError("booking and slot required")
        with self.connection_factory() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """INSERT INTO trinity_test_booking_claim
                       (clinic_id, booking_id, slot_key, state)
                       VALUES (%s, %s, %s, 'claimed')
                       ON CONFLICT DO NOTHING RETURNING booking_id""",
                    (self.clinic_id, booking_id, slot_key))
                row = cursor.fetchone()
            connection.commit()
            return row is not None

    def finalize(self, booking_id, state, event_id):
        if state not in ("applied", "conflict", "rejected", "unknown"):
            return False
        if state == "applied" and not event_id:
            return False
        with self.connection_factory() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """UPDATE trinity_test_booking_claim
                       SET state = %s, event_id = %s, updated_at = now()
                       WHERE clinic_id = %s AND booking_id = %s
                         AND state = 'claimed'
                       RETURNING booking_id""",
                    (state, event_id, self.clinic_id, booking_id))
                row = cursor.fetchone()
            connection.commit()
            return row is not None

    def read(self, booking_id):
        with self.connection_factory() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """SELECT state, event_id FROM trinity_test_booking_claim
                       WHERE clinic_id = %s AND booking_id = %s""",
                    (self.clinic_id, booking_id))
                row = cursor.fetchone()
            return Outcome(row[0], booking_id, row[1]) if row else None
