"""Durable two-commit recovery DEMONSTRATION using two *separate* SQLite files.

Not a Google API adapter. Does not change DurableAgenda bookings, send messages,
contact patients or certify that an appointment was booked in production.

An intent is persisted before touching the external mock; replay carries the SAME
idempotency key and immutable payload. There is no cross-database atomic commit.
A mismatch transitions to review_required, preserving a blocking event lock.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import sqlite3

from .mock_calendar_writer import (SQLiteMockCalendar, CalendarWriteConflict,
                                   CalendarWriteRejected, MockWriteReceipt)
from .rules import _ensure_aware


class SagaRejected(ValueError):
    """Malformed command, reused identity, or unsafe local precondition."""


class SimulatedInterruption(RuntimeError):
    """Only used in deterministic offline crash tests."""


class MirrorDivergence(RuntimeError):
    """Mock external write happened, but the local mirror needs manual review."""


@dataclass(frozen=True)
class SagaCommand:
    clinic_id: str
    request_id: str
    operation: str
    calendar_id: str
    event_id: str
    professional_id: str
    unit_id: str
    start: datetime
    end: datetime
    expected_revision: int
    expected_event_version: int | None = None


@dataclass(frozen=True)
class SagaProgress:
    request_id: str
    status: str
    external_receipt_recorded: bool
    local_mirror_updated: bool
    review_reason: str | None = None
    simulated: bool = True
    google_written: bool = False
    messages_sent: int = 0


class CalendarSaga:
    """Separate durable local intent/mirror DB and mock external provider DB.

    Caller MUST supply trusted, tenant-scoped identity and authoritative expected
    revisions; this module deliberately exposes no HTTP endpoint or credentials.
    """

    def __init__(self, local_path, provider: SQLiteMockCalendar):
        if type(provider) is not SQLiteMockCalendar:
            raise SagaRejected('Only exact SQLiteMockCalendar is supported; no real Google writes')
        self.provider = provider
        self.path = str(Path(local_path).resolve())
        if self.path == provider.path:
            raise SagaRejected('Saga journal and simulated provider must use separate databases')
        Path(self.path).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        Path(self.path).touch(mode=0o600, exist_ok=True)
        if os.name == 'posix':
            os.chmod(self.path, 0o600)
        with closing(self._connect()) as conn, conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS saga_intents (
                clinic_id TEXT NOT NULL, request_id TEXT NOT NULL,
                fingerprint TEXT NOT NULL, command_json TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN
                 ('pending','external_applied','committed','review_required')),
                receipt_json TEXT, review_reason TEXT,
                PRIMARY KEY(clinic_id,request_id))''')
            conn.execute('''CREATE TABLE IF NOT EXISTS saga_locks (
                clinic_id TEXT NOT NULL, calendar_id TEXT NOT NULL,
                event_id TEXT NOT NULL, owner_request_id TEXT NOT NULL,
                PRIMARY KEY(clinic_id,calendar_id,event_id))''')
            conn.execute('''CREATE TABLE IF NOT EXISTS saga_mirrors (
                clinic_id TEXT NOT NULL, calendar_id TEXT NOT NULL,
                event_id TEXT NOT NULL, professional_id TEXT NOT NULL,
                unit_id TEXT NOT NULL, starts TEXT NOT NULL, ends TEXT NOT NULL,
                event_version INTEGER NOT NULL, active INTEGER NOT NULL,
                last_request_id TEXT NOT NULL,
                PRIMARY KEY(clinic_id,calendar_id,event_id))''')

    def _connect(self):
        return sqlite3.connect(self.path, timeout=20)

    @staticmethod
    def _validate(command: SagaCommand):
        if not isinstance(command, SagaCommand):
            raise SagaRejected('SagaCommand required')
        for s in (command.clinic_id, command.request_id, command.calendar_id,
                  command.event_id, command.professional_id, command.unit_id):
            if not isinstance(s, str) or not 1 <= len(s) <= 128 or not s.strip():
                raise SagaRejected('Invalid or empty identifier')
        if command.operation not in {'create','move','cancel'}:
            raise SagaRejected('Invalid operation')
        _ensure_aware(command.start)
        _ensure_aware(command.end)
        if command.start >= command.end:
            raise SagaRejected('Invalid time interval')
        if (isinstance(command.expected_revision, bool) or
            not isinstance(command.expected_revision, int) or command.expected_revision < 0):
            raise SagaRejected('Invalid revision')
        v = command.expected_event_version
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or v < 0):
            raise SagaRejected('Invalid event version')
        if (command.operation == 'create') != (v is None):
            raise SagaRejected('Expected event version required for change, forbidden for create')

    @staticmethod
    def _serialize(command: SagaCommand):
        data = asdict(command)
        data['start'] = command.start.isoformat()
        data['end'] = command.end.isoformat()
        return json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=False)

    @staticmethod
    def _deserialize(raw):
        # A fingerprint only attests bytes, not a unique interpretation.
        # Duplicated JSON keys and nonfinite constants are not commands.
        def unique_pairs(pairs):
            data={}
            for key,value in pairs:
                if key in data:
                    raise SagaRejected('Ambiguous saga command JSON')
                data[key]=value
            return data

        def bad_constant(value):
            raise SagaRejected('Invalid saga command constant')

        obj=json.loads(raw,object_pairs_hook=unique_pairs,parse_constant=bad_constant)
        if type(obj) is not dict:
            raise SagaRejected('Invalid saga command JSON')
        obj['start'] = datetime.fromisoformat(obj['start'])
        obj['end'] = datetime.fromisoformat(obj['end'])
        return SagaCommand(**obj)

    @staticmethod
    def _key(clinic_id, request_id):
        # Stable across restart and threads; scoped to both tenant and request.
        return 'nexus-saga-' + hashlib.sha256((clinic_id+'\0'+request_id).encode()).hexdigest()

    def prepare(self, command: SagaCommand):
        """Record immutable intent AND exclusive local event lock atomically."""
        self._validate(command)
        raw = self._serialize(command)
        digest = hashlib.sha256(raw.encode()).hexdigest()
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                existing = db.execute('''SELECT fingerprint FROM saga_intents
                    WHERE clinic_id=? AND request_id=?''',
                    (command.clinic_id, command.request_id)).fetchone()
                if existing:
                    if existing[0] != digest:
                        raise SagaRejected('Request ID reused with different command')
                else:
                    lock = db.execute('''SELECT owner_request_id FROM saga_locks
                        WHERE clinic_id=? AND calendar_id=? AND event_id=?''',
                        (command.clinic_id, command.calendar_id, command.event_id)).fetchone()
                    if lock:
                        raise SagaRejected('Another operation on this event is pending or under review')
                    prior = db.execute('''SELECT professional_id,unit_id,event_version,active,starts,ends
                        FROM saga_mirrors WHERE clinic_id=? AND calendar_id=? AND event_id=?''',
                        (command.clinic_id,command.calendar_id,command.event_id)).fetchone()
                    if command.operation == 'create':
                        if prior:
                            raise SagaRejected('Local mirror already exists for this event')
                    elif (not prior or not prior[3] or
                          prior[:2] != (command.professional_id, command.unit_id) or
                          prior[2] != command.expected_event_version):
                        raise SagaRejected('Missing, inactive or stale local event mirror; manual reconciliation required')
                    if command.operation == 'cancel' and (
                            prior[4] != command.start.isoformat() or
                            prior[5] != command.end.isoformat()):
                        # Catch stale/misaddressed cancellation before any
                        # provider call or durable destructive intent.
                        raise SagaRejected('Original event interval differs from cancellation')
                    db.execute('''INSERT INTO saga_locks VALUES (?,?,?,?)''',
                        (command.clinic_id,command.calendar_id,command.event_id,command.request_id))
                    db.execute('''INSERT INTO saga_intents VALUES (?,?,?,?,?,?,?)''',
                        (command.clinic_id,command.request_id,digest,raw,'pending',None,None))
                db.commit()
            except BaseException:
                db.rollback()
                raise
        return self.status(command.clinic_id, command.request_id)

    def status(self, clinic_id, request_id):
        with closing(self._connect()) as db:
            row = db.execute('''SELECT status,receipt_json,review_reason FROM saga_intents
                WHERE clinic_id=? AND request_id=?''',(clinic_id,request_id)).fetchone()
        if not row:
            raise LookupError('Saga request not found in selected clinic')
        status, receipt, reason = row
        return SagaProgress(request_id, status, receipt is not None,
                            status == 'committed', reason)

    def _mark_review_for_id(self, clinic_id, request_id, reason):
        # Fail closed even if command JSON cannot be decoded. Retain the
        # event lock and do not leak any journal/provider payload in reasons.
        with closing(self._connect()) as db, db:
            db.execute('''UPDATE saga_intents SET status='review_required',review_reason=?
                WHERE clinic_id=? AND request_id=? AND status IN ('pending','external_applied')''',
                (reason,clinic_id,request_id))

    def _mark_review(self, command, reason):
        self._mark_review_for_id(command.clinic_id,command.request_id,reason)

    @staticmethod
    def _read_receipt(raw, command):
        # The mock write receipt is durable security evidence, not arbitrary
        # JSON. Reject duplicate keys, missing/extra fields and fake success.
        def pairs_unique(pairs):
            data={}
            for key,value in pairs:
                if key in data:
                    raise MirrorDivergence('Duplicated receipt key')
                data[key]=value
            return data
        try:
            data=json.loads(raw,object_pairs_hook=pairs_unique)
            if (type(data) is not dict or
                set(data) != {'event_id','revision','event_version',
                              'simulated','google_written'} or
                data['event_id'] != command.event_id or
                type(data['revision']) is not int or
                data['revision'] != command.expected_revision+1 or
                type(data['event_version']) is not int or
                data['event_version'] != (1 if command.operation=='create'
                                        else command.expected_event_version+1) or
                data['simulated'] is not True or data['google_written'] is not False):
                raise MirrorDivergence('Invalid mock receipt')
            return MockWriteReceipt(**data)
        except (TypeError,ValueError,KeyError,AttributeError):
            raise MirrorDivergence('Invalid mock receipt') from None

    def process(self, clinic_id, request_id, *, interrupt_at=None):
        """Idempotent resumed action. A crash can happen at each fault injection point.

        No timeouts force us to assume external success or rollback: unknown
        outcomes stay pending and are replayed ONLY because the mock is idempotent.
        """
        if interrupt_at not in {None,'before_external','after_external',
                                'after_receipt','before_local_commit'}:
            raise ValueError('Unknown simulated interruption')
        with closing(self._connect()) as db:
            row = db.execute('''SELECT fingerprint,command_json,status,receipt_json FROM saga_intents
                WHERE clinic_id=? AND request_id=?''',(clinic_id,request_id)).fetchone()
        if not row:
            raise LookupError('No matching intent')
        fingerprint,raw,status,_=row
        if status in {'committed','review_required'}:
            return self.status(clinic_id,request_id)
        try:
            if (type(raw) is not str or type(fingerprint) is not str or
                hashlib.sha256(raw.encode()).hexdigest() != fingerprint):
                raise SagaRejected('Corrupted command fingerprint')
            command=self._deserialize(raw)
            self._validate(command)
            if command.clinic_id != clinic_id or command.request_id != request_id:
                raise SagaRejected('Command does not match journal identity')
        except (TypeError,ValueError,KeyError,OverflowError,UnicodeError):
            self._mark_review_for_id(clinic_id,request_id,'INVALID_SAGA_COMMAND')
            return self.status(clinic_id,request_id)
        if status == 'pending':
            if interrupt_at == 'before_external':
                raise SimulatedInterruption('Crash after intent commit, before external call')
            try:
                receipt = self.provider.change(
                    operation=command.operation,calendar_id=command.calendar_id,
                    event_id=command.event_id,professional_id=command.professional_id,
                    unit_id=command.unit_id,start=command.start,end=command.end,
                    idempotency_key=self._key(clinic_id,request_id),
                    expected_revision=command.expected_revision,
                    expected_event_version=command.expected_event_version,
                    clinic_id=command.clinic_id)
            except (CalendarWriteConflict, CalendarWriteRejected):
                self._mark_review(command,'EXTERNAL_REJECTED')
                return self.status(clinic_id,request_id)
            # Calendar commit ALREADY happened at this point in a separate file.
            if interrupt_at == 'after_external':
                raise SimulatedInterruption('Crash after external commit, before local receipt')
            with closing(self._connect()) as db, db:
                db.execute('''UPDATE saga_intents SET status='external_applied',receipt_json=?
                    WHERE clinic_id=? AND request_id=? AND status='pending' ''',
                    (json.dumps(asdict(receipt),sort_keys=True),clinic_id,request_id))
        if interrupt_at == 'after_receipt':
            raise SimulatedInterruption('Crash after local receipt but before mirror update')
        # A replay receipt proves the earlier mock commit, NOT that the event
        # remains unchanged. Re-read exact external state before a local commit.
        # This is fail-closed verification, not an atomic Google CAS guarantee:
        # a real provider may still change after this read.
        with closing(self._connect()) as check_db:
            receipt_row = check_db.execute('''SELECT receipt_json,status FROM saga_intents
                WHERE clinic_id=? AND request_id=?''',
                (clinic_id,request_id)).fetchone()
        if receipt_row[1] == 'external_applied':
            try:
                saved_receipt=self._read_receipt(receipt_row[0],command)
            except MirrorDivergence:
                self._mark_review(command,'INVALID_EXTERNAL_RECEIPT')
                return self.status(clinic_id,request_id)
            state=self.provider.event_state(command.calendar_id,command.event_id)
            expected=(command.professional_id,command.unit_id,
                      command.start.isoformat(),command.end.isoformat(),
                      saved_receipt.event_version,
                      0 if command.operation=='cancel' else 1)
            if state != expected:
                self._mark_review(command,'EXTERNAL_DRIFT_AFTER_COMMIT')
                return self.status(clinic_id,request_id)
        # Mirror update and committed marker must be ONE local transaction.
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                row = db.execute('''SELECT status,receipt_json FROM saga_intents
                    WHERE clinic_id=? AND request_id=?''',(clinic_id,request_id)).fetchone()
                if row[0] != 'external_applied':
                    db.commit()
                    return self.status(clinic_id,request_id)
                if not row[1]:
                    raise MirrorDivergence('Missing receipt')
                receipt = self._read_receipt(row[1],command)
                if row[1] != receipt_row[0]:
                    raise MirrorDivergence('Receipt changed during recovery')
                existing = db.execute('''SELECT professional_id,unit_id,event_version,active
                    FROM saga_mirrors WHERE clinic_id=? AND calendar_id=? AND event_id=?''',
                    (clinic_id,command.calendar_id,command.event_id)).fetchone()
                if command.operation == 'create':
                    if existing:
                        raise MirrorDivergence('Create mirror collision')
                    db.execute('''INSERT INTO saga_mirrors VALUES (?,?,?,?,?,?,?,?,?,?)''',
                        (clinic_id,command.calendar_id,command.event_id,command.professional_id,
                         command.unit_id,command.start.isoformat(),command.end.isoformat(),
                         receipt.event_version,1,request_id))
                else:
                    if (not existing or not existing[3] or
                        existing[:2] != (command.professional_id,command.unit_id) or
                        existing[2] != command.expected_event_version):
                        raise MirrorDivergence('Mirror changed since external mutation')
                    db.execute('''UPDATE saga_mirrors SET starts=?,ends=?,event_version=?,
                        active=?,last_request_id=? WHERE clinic_id=? AND calendar_id=? AND event_id=?''',
                        (command.start.isoformat(),command.end.isoformat(),receipt.event_version,
                         0 if command.operation=='cancel' else 1,request_id,
                         clinic_id,command.calendar_id,command.event_id))
                db.execute('''UPDATE saga_intents SET status='committed' WHERE clinic_id=? AND request_id=?''',
                           (clinic_id,request_id))
                db.execute('''DELETE FROM saga_locks WHERE clinic_id=? AND calendar_id=? AND event_id=?
                    AND owner_request_id=?''',
                    (clinic_id,command.calendar_id,command.event_id,request_id))
                if interrupt_at == 'before_local_commit':
                    raise SimulatedInterruption('Crash mid-transaction; local mirror rolled back')
                db.commit()
            except MirrorDivergence:
                db.rollback()
                self._mark_review(command,'LOCAL_MIRROR_DIVERGED')
            except BaseException:
                db.rollback()
                raise
        return self.status(clinic_id,request_id)

    def submit(self, command: SagaCommand, *, interrupt_at=None):
        self.prepare(command)
        return self.process(command.clinic_id, command.request_id,interrupt_at=interrupt_at)

    def recover(self, clinic_id, *, limit=100):
        """One manual local maintenance pass. Never a background worker."""
        if isinstance(limit,bool) or not isinstance(limit,int) or not 1 <= limit <= 1000:
            raise ValueError('Invalid batch size')
        with closing(self._connect()) as db:
            rows = db.execute('''SELECT request_id FROM saga_intents WHERE clinic_id=?
               AND status IN ('pending','external_applied') ORDER BY rowid LIMIT ?''',
               (clinic_id,limit)).fetchall()
        result=[]
        for (request_id,) in rows:
            try:
                result.append(self.process(clinic_id,request_id))
            except (sqlite3.Error, OSError):
                # An unavailable provider or DB is NOT proof of failure or success.
                result.append(self.status(clinic_id,request_id))
        return tuple(result)

    def mirror(self, clinic_id, calendar_id, event_id):
        """Debug only; mock identities must not represent actual patients."""
        with closing(self._connect()) as db:
            row = db.execute('''SELECT professional_id,unit_id,starts,ends,event_version,active
                FROM saga_mirrors WHERE clinic_id=? AND calendar_id=? AND event_id=?''',
                (clinic_id,calendar_id,event_id)).fetchone()
        return row

    def summary(self, clinic_id):
        with closing(self._connect()) as db:
            return dict(db.execute('''SELECT status,COUNT(*) FROM saga_intents WHERE clinic_id=?
                GROUP BY status''',(clinic_id,)).fetchall())
