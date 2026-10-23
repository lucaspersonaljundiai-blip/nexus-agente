"""Unwired synthetic-only journal for Calendar rescheduling/cancellation.

Trusted callers supply patient confirmation, authorization and provider-side
availability checks through CalendarWriteCandidate. This module never creates
grants, connections, schemas, credentials, messages or network transports.
The fixture's confirmed booking snapshot must come from a reviewed adapter.
Pending/unknown changes retain both old and proposed intervals. Recovery is
read-only; no lease expiry or automatic write retry is implemented here.
"""
from dataclasses import dataclass
from datetime import datetime
import json
import hashlib
import re

from nexus_adaptacao.calendar_write_candidate import WriteIntent, WriteOutcome

SCHEMA_SQL = '''
CREATE SCHEMA morpheus_changes_v1;
CREATE TABLE morpheus_changes_v1.bookings (
 clinic TEXT NOT NULL, booking TEXT NOT NULL, calendar TEXT NOT NULL,
 professional TEXT NOT NULL, unit TEXT NOT NULL, event TEXT NOT NULL,
 starts TIMESTAMPTZ NOT NULL, ends TIMESTAMPTZ NOT NULL, etag TEXT NOT NULL,
 active BOOLEAN NOT NULL DEFAULT TRUE, pending TEXT,
 revision BIGINT NOT NULL DEFAULT 0 CHECK(revision>=0),
 PRIMARY KEY(clinic,booking), CHECK(ends>starts));
CREATE TABLE morpheus_changes_v1.operations (
 clinic TEXT NOT NULL, operation_id TEXT NOT NULL, booking TEXT NOT NULL,
 calendar TEXT NOT NULL, professional TEXT NOT NULL, unit TEXT NOT NULL,
 operation TEXT NOT NULL CHECK(operation IN ('reschedule','cancel')),
 fingerprint TEXT NOT NULL, starts TIMESTAMPTZ NOT NULL, ends TIMESTAMPTZ NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('claimed','unknown','applied','conflict','rejected')),
 PRIMARY KEY(clinic,operation_id),
 FOREIGN KEY(clinic,booking) REFERENCES morpheus_changes_v1.bookings(clinic,booking));
CREATE TABLE morpheus_changes_v1.applied_events (
 clinic TEXT NOT NULL, operation_id TEXT NOT NULL, booking TEXT NOT NULL,
 revision BIGINT NOT NULL CHECK(revision>0), event TEXT NOT NULL,
 resulting_etag TEXT,
 PRIMARY KEY(clinic,operation_id), UNIQUE(clinic,booking,revision),
 FOREIGN KEY(clinic,operation_id) REFERENCES morpheus_changes_v1.operations(clinic,operation_id),
 FOREIGN KEY(clinic,booking) REFERENCES morpheus_changes_v1.bookings(clinic,booking));
'''

_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z')
_ETAG = re.compile(r'"[\x21\x23-\x7e]{1,200}"\Z')


@dataclass(frozen=True)
class ChangeResult:
    state: str
    durable: bool = False

    @property
    def may_notify(self):
        return self.state == 'applied' and self.durable


@dataclass(frozen=True)
class AppliedChange:
    """Committed current result, not permission to send or proof of delivery.

    event_key is stable across readers/restarts for downstream deduplication.
    The caller must still revalidate the current revision and authorization
    when claiming a send. Reading this event does not claim or consume it.
    """
    intent: WriteIntent
    revision: int
    resulting_etag: str | None

    @property
    def event_key(self):
        identity = ('morpheus-change-event-v1', self.intent.clinic_id,
                    self.intent.operation_id, self.intent.fingerprint)
        return hashlib.sha256(json.dumps(identity, separators=(',', ':')).encode()).hexdigest()


def validate(i):
    if type(i) is not WriteIntent or i.operation not in ('reschedule', 'cancel'):
        raise ValueError('Only explicit change intents accepted')
    if any(type(v) is not str or not _ID.fullmatch(v) for v in
           (i.clinic_id,i.booking_id,i.operation_id,i.professional_id,i.unit_id)):
        raise ValueError('Invalid identifier')
    if (type(i.calendar_id) is not str or not 1<=len(i.calendar_id)<=250 or
        i.calendar_id.lower() in ('primary','default','personal','principal') or
        any(ord(c)<33 or ord(c)>126 for c in i.calendar_id)):
        raise ValueError('Explicit calendar required')
    if (any(not isinstance(v,datetime) or v.tzinfo is None or v.utcoffset() is None
            for v in (i.start,i.end)) or not 0<(i.end-i.start).total_seconds()<=86400 or
        type(i.expected_etag) is not str or not _ETAG.fullmatch(i.expected_etag)):
        raise ValueError('Exact version and valid interval required')


class ChangeStore:
    def __init__(self, connect, clinic, *, mode):
        if mode!='synthetic-only' or not callable(connect) or not _ID.fullmatch(clinic):
            raise ValueError('Dedicated synthetic dependencies required')
        self.connect,self.clinic=connect,clinic

    def _scope(self,i):
        validate(i)
        if i.clinic_id!=self.clinic: raise ValueError('Clinic mismatch')
        return (i.clinic_id,i.calendar_id,i.professional_id,i.unit_id)

    def scope_lock_key(self, i):
        return json.dumps(('morpheus-changes-v1',*self._scope(i)),separators=(',',':'))

    def _lock(self,db,i):
        # Scope lock serializes overlap checks and release of both reservations.
        db.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',
                   (self.scope_lock_key(i),))

    def claim(self,i):
        scope=self._scope(i)
        with self.connect() as db:
            self._lock(db,i)
            row=db.execute('''SELECT calendar,professional,unit,event,starts,ends,etag,active,pending
                FROM morpheus_changes_v1.bookings WHERE clinic=%s AND booking=%s FOR UPDATE''',
                (self.clinic,i.booking_id)).fetchone()
            if (not row or row[:4]!=(i.calendar_id,i.professional_id,i.unit_id,i.event_id) or
                row[6]!=i.expected_etag or row[7] is not True or row[8] is not None):
                return False
            if i.operation=='cancel' and row[4:6]!=(i.start,i.end): return False
            if i.operation=='reschedule':
                occupied=db.execute('''SELECT 1 FROM morpheus_changes_v1.bookings
                    WHERE (clinic,calendar,professional,unit)=(%s,%s,%s,%s)
                    AND booking<>%s AND active AND starts<%s AND ends>%s
                    UNION ALL SELECT 1 FROM morpheus_changes_v1.operations
                    WHERE (clinic,calendar,professional,unit)=(%s,%s,%s,%s)
                    AND booking<>%s AND state IN ('claimed','unknown')
                    AND operation='reschedule' AND starts<%s AND ends>%s LIMIT 1''',
                    (*scope,i.booking_id,i.end,i.start,*scope,i.booking_id,i.end,i.start)).fetchone()
                if occupied: return False
            inserted=db.execute('''INSERT INTO morpheus_changes_v1.operations
                (clinic,operation_id,booking,calendar,professional,unit,operation,fingerprint,starts,ends,state)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'claimed')
                ON CONFLICT DO NOTHING RETURNING operation_id''',
                (self.clinic,i.operation_id,i.booking_id,i.calendar_id,i.professional_id,
                 i.unit_id,i.operation,i.fingerprint,i.start,i.end)).fetchone()
            if not inserted: return False
            db.execute('UPDATE morpheus_changes_v1.bookings SET pending=%s WHERE clinic=%s AND booking=%s',
                       (i.operation_id,self.clinic,i.booking_id))
            db.commit()
        return True

    def pending(self,i):
        self._scope(i)
        with self.connect() as db:
            row=db.execute('''SELECT 1 FROM morpheus_changes_v1.operations o
                JOIN morpheus_changes_v1.bookings b ON (b.clinic,b.booking)=(o.clinic,o.booking)
                WHERE o.clinic=%s AND o.operation_id=%s AND o.booking=%s AND o.fingerprint=%s
                AND o.state IN ('claimed','unknown') AND b.pending=o.operation_id AND b.active''',
                (self.clinic,i.operation_id,i.booking_id,i.fingerprint)).fetchone()
        return row is not None

    def finish(self,i,outcome):
        self._scope(i)
        if (type(outcome) is not WriteOutcome or outcome.event_id!=i.event_id or
            outcome.state not in ('applied','conflict','rejected','unknown') or
            (outcome.state=='applied' and i.operation=='reschedule' and
             (type(outcome.etag) is not str or not _ETAG.fullmatch(outcome.etag)))):
            return False
        with self.connect() as db:
            self._lock(db,i)
            row=db.execute('''SELECT o.state FROM morpheus_changes_v1.operations o
                JOIN morpheus_changes_v1.bookings b ON (b.clinic,b.booking)=(o.clinic,o.booking)
                WHERE o.clinic=%s AND o.operation_id=%s AND o.booking=%s AND o.fingerprint=%s
                AND o.state IN ('claimed','unknown') AND b.pending=o.operation_id AND b.active
                FOR UPDATE OF o,b''', (self.clinic,i.operation_id,i.booking_id,i.fingerprint)).fetchone()
            if not row: return False
            db.execute('UPDATE morpheus_changes_v1.operations SET state=%s WHERE clinic=%s AND operation_id=%s',
                       (outcome.state,self.clinic,i.operation_id))
            if outcome.state=='applied':
                if i.operation=='reschedule':
                    updated = db.execute('''UPDATE morpheus_changes_v1.bookings
                        SET starts=%s,ends=%s,etag=%s,pending=NULL,revision=revision+1
                        WHERE clinic=%s AND booking=%s RETURNING revision''',
                        (i.start,i.end,outcome.etag,self.clinic,i.booking_id)).fetchone()
                else:
                    updated = db.execute('''UPDATE morpheus_changes_v1.bookings
                        SET active=FALSE,pending=NULL,revision=revision+1
                        WHERE clinic=%s AND booking=%s RETURNING revision''',
                        (self.clinic,i.booking_id)).fetchone()
                # No ON CONFLICT suppression: a missing/inconsistent event must
                # roll back the applied state and booking update together.
                db.execute('''INSERT INTO morpheus_changes_v1.applied_events
                    (clinic,operation_id,booking,revision,event,resulting_etag)
                    VALUES (%s,%s,%s,%s,%s,%s)''',
                    (self.clinic,i.operation_id,i.booking_id,updated[0],i.event_id,
                     outcome.etag if i.operation=='reschedule' else None))
            elif outcome.state in ('conflict','rejected'):
                db.execute('UPDATE morpheus_changes_v1.bookings SET pending=NULL WHERE clinic=%s AND booking=%s',
                           (self.clinic,i.booking_id))
            db.commit()
        return True


    def applied_event(self, i):
        """Read a committed current outbox event after an uncertain final ACK.

        Uses no provider call and no mutation. Pending/newer changes suppress
        earlier results; historical outbox rows remain available to an audit.
        A later transaction can supersede this snapshot before a future send.
        """
        self._scope(i)
        with self.connect() as db:
            row = db.execute('''SELECT e.revision,e.resulting_etag
                FROM morpheus_changes_v1.applied_events e
                JOIN morpheus_changes_v1.operations o
                  ON (o.clinic,o.operation_id,o.booking)=(e.clinic,e.operation_id,e.booking)
                JOIN morpheus_changes_v1.bookings b
                  ON (b.clinic,b.booking,b.revision)=(e.clinic,e.booking,e.revision)
                WHERE e.clinic=%s AND e.operation_id=%s AND e.booking=%s
                  AND o.fingerprint=%s AND e.event=%s AND o.state='applied'
                  AND b.pending IS NULL
                  AND ((o.operation='reschedule' AND b.active)
                    OR (o.operation='cancel' AND NOT b.active))''',
                (self.clinic,i.operation_id,i.booking_id,i.fingerprint,i.event_id)).fetchone()
        return AppliedChange(i, row[0], row[1]) if row else None


def change_booking(intent, store, writer, *, recovery=False):
    """Only an acknowledged final DB commit permits a patient notification.

    Caller must not retry writes after unknown claim/finalization acknowledgments.
    Recovery accepts the same immutable intent and invokes only reconcile().
    """
    try:
        eligible=store.pending(intent) if recovery else store.claim(intent)
    except Exception:
        return ChangeResult('unknown')
    if not eligible: return ChangeResult('conflict')
    try:
        outcome=writer.reconcile(intent) if recovery else writer.attempt(intent)
        if (type(outcome) is WriteOutcome and
            ((recovery and outcome.state!='applied') or
             (outcome.state=='conflict' and outcome.reason=='event_mismatch'))):
            # An ambiguous earlier mutation is not undone by a later mismatch.
            outcome=WriteOutcome('unknown','recovery_needs_review',intent.event_id)
    except Exception:
        outcome=WriteOutcome('unknown','provider_unavailable',intent.event_id)
    try:
        committed=store.finish(intent,outcome)
    except Exception:
        committed=False
    if not committed: return ChangeResult('unknown')
    return ChangeResult(outcome.state,True)
