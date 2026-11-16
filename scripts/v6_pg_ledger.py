"""Private PostgreSQL ledger for V6 TEST only.

Uses a separately reviewed nexus_v6_test schema; does not create DDL,
discover credentials, connect at import, or call any provider. The trusted
host supplies a DB-API connection factory with autocommit=False, a pinned
run/clinic/calendar and an authenticated Google adapter.
This does NOT itself authorize Meta/Google or secure a lease over network I/O.
All provider attempts must remain guarded by the host's active private lease.
"""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
import re
import secrets

from .v6_independent_booking import Request

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_EVENT_ID = re.compile(r"[A-Za-z0-9_-]{5,255}\Z")


class V6StorageUnavailable(PermissionError):
    """Fail closed without exposing database details."""


class V6PgStore:
    def __init__(self, connect, *, run_id, clinic_id, calendar_id):
        if (not callable(connect) or
                any(type(x) is not str or not _ID.fullmatch(x)
                    for x in (run_id, clinic_id)) or
                type(calendar_id) is not str or not calendar_id
                or calendar_id.strip().lower() in
                    ("primary", "default", "principal", "personal")):
            raise V6StorageUnavailable("Trusted V6 database binding required")
        if not run_id.startswith("nia-v6-"):
            raise V6StorageUnavailable("V6 run identity required")
        self._connect = connect
        self._binding = (run_id, clinic_id, calendar_id)

    def _request(self, req):
        if (type(req) is not Request or
                any(type(x) is not str or not _ID.fullmatch(x)
                    for x in (req.run_id, req.clinic_id,
                              req.operation_ref, req.slot_id)) or
                (req.run_id, req.clinic_id) != self._binding[:2]):
            raise V6StorageUnavailable("Invalid V6 operation binding")

    @contextmanager
    def _tx(self):
        conn = self._connect()
        if getattr(conn, "autocommit", None) is not False:
            try:
                conn.close()
            finally:
                raise V6StorageUnavailable("Transactional connection required")
        with closing(conn):
            with conn:
                with closing(conn.cursor()) as cur:
                    yield cur

    def _active(self, cur, req, *, for_write=False):
        # This lock serializes run admission and local reservations. It is
        # released at commit; the host MUST also hold its private lease during
        # the external provider operation.
        cur.execute("""SELECT clinic_id, calendar_id, opens_at, closes_at,
                         authority_until, fence_state, relay_enabled,
                         consent_current, calendar_exclusive, CLOCK_TIMESTAMP()
                       FROM nexus_v6_test.runs WHERE run_id=%s FOR UPDATE""",
                    (req.run_id,))
        row = cur.fetchone()
        if not row:
            return None
        clinic, calendar, opens, closes, authority, state, relay, consent, exclusive, now = row
        if ((clinic, calendar) != self._binding[1:]
                or any(type(t) is not datetime or t.tzinfo is None
                       for t in (opens, closes, authority, now))
                or not opens <= now < closes <= authority
                or closes - opens > timedelta(hours=1)
                or authority - closes > timedelta(hours=2)
                or state != "RUNNING" or relay is not True
                or consent is not True or exclusive is not True):
            return None
        if for_write and now + timedelta(seconds=30) >= closes:
            return None
        return calendar

    @contextmanager
    def provider_lease(self, req):
        """Persist an ACTIVE provider I/O lease before any Calendar network call.

        The lease is committed before yielding and remains durable even if the
        worker crashes. No transaction is kept open across external I/O.
        Release is an explicit, idempotency-preserving transaction. A failed
        release leaves ACTIVE evidence in PostgreSQL and blocks test closure.
        """
        self._request(req)
        lease_ref = "v6-io-" + secrets.token_hex(24)
        with self._tx() as cur:
            if self._active(cur, req, for_write=True) is None:
                raise V6StorageUnavailable("Provider lease denied")
            cur.execute("""INSERT INTO nexus_v6_test.leases
                        (run_id, lease_ref, state)
                        VALUES (%s, %s, 'ACTIVE')""",
                        (req.run_id, lease_ref))
        try:
            yield lease_ref
        finally:
            with self._tx() as cur:
                cur.execute("""UPDATE nexus_v6_test.leases
                            SET state='RELEASED',
                                released_at=CLOCK_TIMESTAMP()
                            WHERE run_id=%s AND lease_ref=%s
                              AND state='ACTIVE'""",
                            (req.run_id, lease_ref))
                if cur.rowcount != 1:
                    raise V6StorageUnavailable("Provider lease release unavailable")

    def provider_lease_active_under_lock(self, req, lease_ref):
        """For a trusted Calendar prewrite hook, check the exact live lease.

        This must be invoked just before POST, not used as cached permission.
        Revocation or expiry still blocks POST even with an ACTIVE lease.
        """
        self._request(req)
        if (type(lease_ref) is not str
                or not re.fullmatch(r"v6-io-[0-9a-f]{48}", lease_ref)):
            return False
        with self._tx() as cur:
            if self._active(cur, req, for_write=True) is None:
                return False
            cur.execute("""SELECT 1 FROM nexus_v6_test.leases
                        WHERE run_id=%s AND lease_ref=%s AND state='ACTIVE'
                        LIMIT 1""", (req.run_id, lease_ref))
            return cur.fetchone() is not None

    def authorize_under_lock(self, req):
        """Read a fresh private admission snapshot; not a persistent lease."""
        self._request(req)
        with self._tx() as cur:
            return self._active(cur, req) is not None

    def claim_once(self, req):
        self._request(req)
        with self._tx() as cur:
            calendar = self._active(cur, req)
            if calendar is None:
                return "DENIED"
            cur.execute("""INSERT INTO nexus_v6_test.bookings
                        (run_id,clinic_id,calendar_id,operation_ref,slot_id,state)
                        VALUES (%s,%s,%s,%s,%s,'CLAIMED')
                        ON CONFLICT DO NOTHING RETURNING state""",
                        (req.run_id, req.clinic_id, calendar, req.operation_ref, req.slot_id))
            if cur.fetchone():
                return "CLAIMED"
            cur.execute("""SELECT slot_id,state,write_attempted_at
                         FROM nexus_v6_test.bookings
                         WHERE run_id=%s AND operation_ref=%s FOR UPDATE""",
                        (req.run_id, req.operation_ref))
            old = cur.fetchone()
            if not old or old[0] != req.slot_id:
                return "CONFLICT"
            if old[1] == "CONFIRMED":
                return "CONFIRMED"
            # Existing unattempted claim may safely try marking once; two
            # workers still race on the same conditional UPDATE below.
            if old[1] == "CLAIMED" and old[2] is None:
                return "CLAIMED"
            return "ALREADY_CLAIMED"

    def mark_write_attempt_once(self, req):
        self._request(req)
        with self._tx() as cur:
            if self._active(cur, req, for_write=True) is None:
                return False
            cur.execute("""UPDATE nexus_v6_test.bookings
                        SET state='WRITE_ATTEMPTED',
                            write_attempted_at=CLOCK_TIMESTAMP(),
                            updated_at=CLOCK_TIMESTAMP()
                        WHERE run_id=%s AND operation_ref=%s AND slot_id=%s
                          AND state='CLAIMED' AND write_attempted_at IS NULL
                        RETURNING operation_ref""",
                        (req.run_id, req.operation_ref, req.slot_id))
            return cur.fetchone() is not None

    def confirm_once(self, req, event_id):
        """Finalize a verified remote receipt, including after test expiry.

        Only caller can prove the event's operation binding. This method never
        contacts Google and never turns UNKNOWN into permission to POST again.
        """
        self._request(req)
        if type(event_id) is not str or not _EVENT_ID.fullmatch(event_id):
            return False
        with self._tx() as cur:
            cur.execute("""SELECT clinic_id,calendar_id,slot_id,state,event_id
                        FROM nexus_v6_test.bookings
                        WHERE run_id=%s AND operation_ref=%s FOR UPDATE""",
                        (req.run_id, req.operation_ref))
            row = cur.fetchone()
            if (not row or tuple(row[:3]) !=
                    (req.clinic_id, self._binding[2], req.slot_id)):
                return False
            if row[3] == "CONFIRMED":
                return row[4] == event_id
            if row[3] not in ("CLAIMED", "WRITE_ATTEMPTED",
                              "PENDING_RECONCILIATION"):
                return False
            cur.execute("""UPDATE nexus_v6_test.bookings
                        SET state='CONFIRMED',event_id=%s,
                            updated_at=CLOCK_TIMESTAMP()
                        WHERE run_id=%s AND operation_ref=%s""",
                        (event_id, req.run_id, req.operation_ref))
            return cur.rowcount == 1
