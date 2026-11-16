"""Private V6 TEST START/STOP controller; no public route and no provider I/O.

START requires an already provisioned READY run and independently injected
current operator approval; the database must already attest test-calendar
consent and exclusivity. A missing/expired/revoked fact fails closed.
This does not obtain OAuth, provision a DB, authorize Meta or create patients.
"""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
import re

_RUN = re.compile(r"nia-v6-[a-z0-9][a-z0-9-]{4,80}\Z")
_CLINIC = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_CALENDAR = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]{2,250}\Z")


class V6RunController:
    def __init__(self, connect, *, run_id, clinic_id, calendar_id,
                 operator_start_authority, operator_stop_authority):
        if (not callable(connect)
                or type(run_id) is not str or not _RUN.fullmatch(run_id)
                or type(clinic_id) is not str or not _CLINIC.fullmatch(clinic_id)
                or type(calendar_id) is not str or not _CALENDAR.fullmatch(calendar_id)
                or calendar_id.lower() in ("primary", "default", "principal", "personal")
                or not callable(operator_start_authority)
                or not callable(operator_stop_authority)):
            raise PermissionError("Private V6 controller not configured")
        self._connect = connect
        self._binding = (run_id, clinic_id, calendar_id)
        self._start_authority = operator_start_authority
        self._stop_authority = operator_stop_authority

    @contextmanager
    def _tx(self):
        conn = self._connect()
        if getattr(conn, "autocommit", None) is not False:
            try:
                conn.close()
            finally:
                raise PermissionError("Transactional V6 database required")
        with closing(conn):
            with conn:
                with closing(conn.cursor()) as cur:
                    yield cur

    def _locked(self, cur):
        cur.execute("""SELECT opens_at, closes_at, authority_until,
                              fence_state, relay_enabled, consent_current,
                              calendar_exclusive, CLOCK_TIMESTAMP()
                       FROM nexus_v6_test.runs
                       WHERE run_id=%s AND clinic_id=%s AND calendar_id=%s
                       FOR UPDATE""", self._binding)
        return cur.fetchone()

    def start_once(self):
        """Only READY -> RUNNING; no new run is silently created.

        Private runtime must have verified the Google/Meta/operator bindings
        *before* invoking the controller. This is not a login or consent API.
        """
        try:
            if self._start_authority(self._binding) is not True:
                return "DENIED"
            with self._tx() as cur:
                row = self._locked(cur)
                if row is None:
                    return "DENIED"
                opens, closes, authority, state, relay, consent, exclusive, now = row
                if (any(type(t) is not datetime or t.tzinfo is None
                        or t.utcoffset() is None
                        for t in (opens, closes, authority, now))
                        or not opens <= now < closes <= authority
                        # The operational test window is finite. A broad
                        # administrator/OAuth consent horizon must not
                        # accidentally extend the test to 24 hours.
                        or closes - opens > timedelta(hours=1)
                        or authority - closes > timedelta(hours=2)
                        or now + timedelta(minutes=2) >= closes
                        or consent is not True or exclusive is not True):
                    return "DENIED"
                # The first authority check can become stale before the
                # PostgreSQL run lock is obtained. Revalidate while holding
                # it, before returning ALREADY_RUNNING or changing state.
                # The injected authority must be a bounded private check;
                # never initiate provider HTTP/OAuth from this callback.
                if self._start_authority(self._binding) is not True:
                    return "DENIED"
                if state == "RUNNING" and relay is True:
                    return "ALREADY_RUNNING"
                if state != "READY" or relay is not False:
                    return "DENIED"
                # A READY run must be unused. Even a released lease, an
                # expired offer or an UNKNOWN Meta send means this run_id
                # has history and must never be rearmed. A fresh pilot uses
                # a new run_id after reconciling the old one.
                # The FOR UPDATE lock on runs also serializes new FK inserts.
                cur.execute("""SELECT EXISTS (
                      SELECT 1 FROM nexus_v6_test.bookings WHERE run_id=%s)
                    OR EXISTS (
                      SELECT 1 FROM nexus_v6_test.leases WHERE run_id=%s)
                    OR EXISTS (
                      SELECT 1 FROM nexus_v6_test.offers WHERE run_id=%s)
                    OR EXISTS (
                      SELECT 1 FROM nexus_v6_test.outbound_attempts WHERE run_id=%s)""",
                    (self._binding[0],) * 4)
                if cur.fetchone()[0] is not False:
                    return "DENIED"
                cur.execute("""UPDATE nexus_v6_test.runs
                         SET fence_state='RUNNING', relay_enabled=TRUE
                         WHERE run_id=%s AND clinic_id=%s AND calendar_id=%s
                           AND fence_state='READY' AND relay_enabled=FALSE
                         RETURNING run_id""", self._binding)
                return "STARTED" if cur.fetchone() is not None else "DENIED"
        except Exception:
            return "DENIED"

    def hold_once(self):
        """Stop admitting new writes. Does not claim external I/O has stopped."""
        try:
            if self._stop_authority(self._binding) is not True:
                return "DENIED"
            with self._tx() as cur:
                row = self._locked(cur)
                if row is None:
                    return "DENIED"
                state, relay = row[3], row[4]
                # STOP authority may also be revoked between preflight and
                # the run-row lock. Never trust the earlier snapshot.
                if self._stop_authority(self._binding) is not True:
                    return "DENIED"
                if state == "CLOSED":
                    return "ALREADY_CLOSED"
                if state == "HOLD" and relay is False:
                    return "ALREADY_HELD"
                if state not in ("READY", "RUNNING", "HOLD"):
                    return "DENIED"
                cur.execute("""UPDATE nexus_v6_test.runs
                        SET fence_state='HOLD', relay_enabled=FALSE
                        WHERE run_id=%s AND clinic_id=%s AND calendar_id=%s
                        RETURNING run_id""", self._binding)
                return "HELD" if cur.fetchone() is not None else "DENIED"
        except Exception:
            return "DENIED"
