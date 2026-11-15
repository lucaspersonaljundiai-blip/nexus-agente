"""Fail-closed V6 TEST expiry and empty-run closure on private PostgreSQL.

No DDL, credentials, provider I/O or automatic deployment. All decisions are
made under PostgreSQL row locks. A used run enters HOLD, never guessed CLOSED:
an uncertain Google WRITE must be reconciled by a reviewed private worker.
"""
from contextlib import closing, contextmanager
import re

_RUN = re.compile(r"nia-v6-[a-z0-9][a-z0-9-]{4,80}\Z")


class V6LifecycleRejected(ValueError):
    """Sanitized denial: do not return SQL errors or connection details."""


class V6PgLifecycle:
    def __init__(self, connect):
        if not callable(connect):
            raise V6LifecycleRejected("Explicit private connection required")
        self._connect = connect

    @contextmanager
    def _transaction(self):
        conn = self._connect()
        if getattr(conn, "autocommit", None) is not False:
            try:
                conn.close()
            finally:
                raise V6LifecycleRejected("Transactional connection required")
        with closing(conn):
            with conn:
                with closing(conn.cursor()) as cur:
                    yield cur

    @staticmethod
    def _id(run_id):
        if type(run_id) is not str or not _RUN.fullmatch(run_id):
            raise V6LifecycleRejected("Invalid V6 run identifier")
        return run_id

    def expire_once(self, run_id):
        """Atomically disable relay when the database clock passes closes_at.

        It never waits for Calendar, and never attempts to finalize a booking.
        Prewrite checks must independently enforce closes_at as well.
        """
        self._id(run_id)
        with self._transaction() as cur:
            cur.execute("""UPDATE nexus_v6_test.runs
                    SET relay_enabled=FALSE, fence_state='HOLD'
                    WHERE run_id=%s
                      AND fence_state IN ('READY','RUNNING')
                      AND closes_at <= CLOCK_TIMESTAMP()
                    RETURNING run_id""", (run_id,))
            return cur.fetchone() is not None

    def close_empty_once(self, run_id):
        """CLOSE only a HOLD run with zero booking operations.

        The claim path holds the run's FOR UPDATE lock, so no competing
        reservation can appear after the zero-bookings decision.
        Used runs remain HOLD awaiting explicit reconciliation.
        """
        self._id(run_id)
        with self._transaction() as cur:
            cur.execute("""UPDATE nexus_v6_test.runs AS r
                    SET fence_state='CLOSED'
                    WHERE r.run_id=%s
                      AND r.fence_state='HOLD'
                      AND r.relay_enabled=FALSE
                      AND NOT EXISTS (
                          SELECT 1 FROM nexus_v6_test.bookings AS b
                          WHERE b.run_id=r.run_id
                      )
                    RETURNING r.run_id""", (run_id,))
            return cur.fetchone() is not None

    def status(self, run_id):
        """Sanitized snapshot; HOLD may include unconfirmed remote effects."""
        self._id(run_id)
        with self._transaction() as cur:
            cur.execute("""SELECT r.fence_state, r.relay_enabled,
                        COUNT(b.operation_ref),
                        COUNT(b.operation_ref) FILTER (
                           WHERE b.state IN ('WRITE_ATTEMPTED',
                                            'PENDING_RECONCILIATION'))
                        FROM nexus_v6_test.runs r
                        LEFT JOIN nexus_v6_test.bookings b ON b.run_id=r.run_id
                        WHERE r.run_id=%s
                        GROUP BY r.run_id, r.fence_state, r.relay_enabled""",
                        (run_id,))
            row = cur.fetchone()
            if row is None:
                return None
            return {
                "fence_state": row[0],
                "relay_enabled": row[1] is True,
                "booking_count": int(row[2]),
                "unresolved_operations": int(row[3]),
            }
