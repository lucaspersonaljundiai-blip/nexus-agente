"""Fail-closed V6 TEST expiry and verified closure on private PostgreSQL.

No DDL, credentials, provider I/O or automatic deployment. All decisions are
made under PostgreSQL row locks. An expired run enters HOLD. Only empty or fully confirmed runs can close;
any uncertain Google WRITE must be reconciled by a reviewed private worker.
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
        """Close a held, operation-free run with no active provider leases.

        Lock the run first, then read bookings and leases in fresh statements.
        This shares the run's FOR UPDATE lock with the reservation path.
        Never close a used run, including one whose Google result is unknown.
        """
        self._id(run_id)
        with self._transaction() as cur:
            cur.execute("""SELECT fence_state, relay_enabled
                        FROM nexus_v6_test.runs WHERE run_id=%s FOR UPDATE""",
                        (run_id,))
            row = cur.fetchone()
            if row != ("HOLD", False):
                return False
            cur.execute("""SELECT 1 FROM nexus_v6_test.bookings
                        WHERE run_id=%s LIMIT 1""", (run_id,))
            if cur.fetchone() is not None:
                return False
            cur.execute("""SELECT 1 FROM nexus_v6_test.leases
                        WHERE run_id=%s AND state='ACTIVE' LIMIT 1""",
                        (run_id,))
            if cur.fetchone() is not None:
                return False
            cur.execute("""SELECT 1 FROM nexus_v6_test.outbound_attempts
                        WHERE run_id=%s LIMIT 1""", (run_id,))
            if cur.fetchone() is not None:
                return False
            cur.execute("""UPDATE nexus_v6_test.runs
                        SET fence_state='CLOSED'
                        WHERE run_id=%s AND fence_state='HOLD'
                          AND relay_enabled=FALSE
                        RETURNING run_id""", (run_id,))
            return cur.fetchone() is not None

    def close_resolved_once(self, run_id):
        """Close a held run with only durably CONFIRMED bookings and no leases.

        Confirmed receipts and event binding must have been independently
        validated by the trusted private Calendar adapter before persistence.
        This routine NEVER treats ATTEMPTED, CLAIMED or UNKNOWN as resolved.
        It does not delete appointments or contact Google.
        """
        self._id(run_id)
        with self._transaction() as cur:
            cur.execute("""SELECT fence_state, relay_enabled
                        FROM nexus_v6_test.runs WHERE run_id=%s FOR UPDATE""",
                        (run_id,))
            if cur.fetchone() != ("HOLD", False):
                return False
            cur.execute("""SELECT 1 FROM nexus_v6_test.leases
                        WHERE run_id=%s AND state='ACTIVE' LIMIT 1""",
                        (run_id,))
            if cur.fetchone() is not None:
                return False
            cur.execute("""SELECT 1 FROM nexus_v6_test.bookings
                        WHERE run_id=%s AND (
                            state<>'CONFIRMED' OR event_id IS NULL
                            OR BTRIM(event_id) = '')
                        LIMIT 1""", (run_id,))
            if cur.fetchone() is not None:
                return False
            # A missing/unknown Meta receipt must remain held for private
            # reconciliation, just like an uncertain Google CREATE.
            cur.execute("""SELECT 1 FROM nexus_v6_test.outbound_attempts
                        WHERE run_id=%s AND state IN ('ATTEMPTED','UNKNOWN')
                        LIMIT 1""", (run_id,))
            if cur.fetchone() is not None:
                return False
            cur.execute("""UPDATE nexus_v6_test.runs
                        SET fence_state='CLOSED'
                        WHERE run_id=%s AND fence_state='HOLD'
                          AND relay_enabled=FALSE
                        RETURNING run_id""", (run_id,))
            return cur.fetchone() is not None

    def sweep_expired_once(self, *, max_runs=50):
        """One bounded private watchdog pass, without provider calls.

        Caller must schedule repeated invocations INSIDE its authorized
        private environment. An expired run with unresolved operations remains
        on HOLD. Fully confirmed runs may close without deleting receipts.
        """
        if type(max_runs) is not int or not 1 <= max_runs <= 100:
            raise V6LifecycleRejected("Invalid watchdog batch size")
        with self._transaction() as cur:
            cur.execute("""SELECT run_id, fence_state, relay_enabled
                        FROM nexus_v6_test.runs
                        WHERE closes_at <= CLOCK_TIMESTAMP()
                          AND fence_state IN ('READY','RUNNING','HOLD')
                        ORDER BY closes_at, run_id
                        LIMIT %s FOR UPDATE SKIP LOCKED""", (max_runs,))
            rows = cur.fetchall()
            held = closed_empty = closed_confirmed = used = 0
            for run_id, state, relay in rows:
                if state != "HOLD" or relay is not False:
                    cur.execute("""UPDATE nexus_v6_test.runs
                                SET fence_state='HOLD', relay_enabled=FALSE
                                WHERE run_id=%s AND fence_state <> 'CLOSED'""",
                                (run_id,))
                    held += 1
                cur.execute("""SELECT COUNT(*), COUNT(*) FILTER
                            (WHERE state<>'CONFIRMED' OR event_id IS NULL
                            OR BTRIM(event_id) = '')
                            FROM nexus_v6_test.bookings
                            WHERE run_id=%s""", (run_id,))
                booking_count, unresolved_count = cur.fetchone()
                unresolved_exists = unresolved_count > 0
                cur.execute("""SELECT 1 FROM nexus_v6_test.leases
                            WHERE run_id=%s AND state='ACTIVE' LIMIT 1""",
                            (run_id,))
                lease_exists = cur.fetchone() is not None
                cur.execute("""SELECT 1 FROM nexus_v6_test.outbound_attempts
                            WHERE run_id=%s AND state IN
                                ('ATTEMPTED','UNKNOWN') LIMIT 1""",
                            (run_id,))
                outbound_unresolved = cur.fetchone() is not None
                if unresolved_exists or lease_exists or outbound_unresolved:
                    used += 1
                    continue
                cur.execute("""UPDATE nexus_v6_test.runs
                            SET fence_state='CLOSED'
                            WHERE run_id=%s AND fence_state='HOLD'
                              AND relay_enabled=FALSE RETURNING run_id""",
                            (run_id,))
                if cur.fetchone() is not None:
                    if booking_count:
                        closed_confirmed += 1
                    else:
                        closed_empty += 1
            return {"scanned": len(rows), "held": held,
                    "closed_empty": closed_empty,
                    "closed_confirmed": closed_confirmed,
                    "held_used_or_leased": used}

    def status(self, run_id):
        """Sanitized snapshot; HOLD may include unconfirmed remote effects."""
        self._id(run_id)
        with self._transaction() as cur:
            cur.execute("""SELECT r.fence_state, r.relay_enabled,
                        COUNT(b.operation_ref),
                        COUNT(b.operation_ref) FILTER (
                           WHERE b.state <> 'CONFIRMED'
                              OR b.event_id IS NULL
                              OR BTRIM(b.event_id) = '')
                        FROM nexus_v6_test.runs r
                        LEFT JOIN nexus_v6_test.bookings b ON b.run_id=r.run_id
                        WHERE r.run_id=%s
                        GROUP BY r.run_id, r.fence_state, r.relay_enabled""",
                        (run_id,))
            row = cur.fetchone()
            if row is None:
                return None
            cur.execute("""SELECT COUNT(*), COUNT(*) FILTER
                (WHERE state IN ('ATTEMPTED','UNKNOWN'))
                FROM nexus_v6_test.outbound_attempts
                WHERE run_id=%s""", (run_id,))
            outbound_total, outbound_unresolved = cur.fetchone()
            return {
                "fence_state": row[0],
                "relay_enabled": row[1] is True,
                "booking_count": int(row[2]),
                "unresolved_operations": int(row[3]),
                "outbound_attempts": int(outbound_total),
                "outbound_unresolved": int(outbound_unresolved),
            }
