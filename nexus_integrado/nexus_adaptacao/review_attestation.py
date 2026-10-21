"""Operator-attested evidence checklist for MOCK NEXUS reconciliation.

Attestations are NOT independent provider verification. A full checklist cannot
confirm an appointment, reconcile a Google/WhatsApp event, release a local hold
or reactivate a clinic with unresolved review_required entries.

Never persist raw screenshots, provider payloads, patient IDs or free text.
This local SQLite-only component exposes no HTTP route by default.
"""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import re

from .durable_agenda import DurableAgenda
from .rules import _ensure_aware

_CASE = re.compile(r'^nexus-case-[a-f0-9]{24}$')
_DIGEST = re.compile(r'^[a-f0-9]{64}$')
_ACTOR = re.compile(r'^[a-f0-9]{32}$')

# Static schema: neither SQL table names nor evidence codes are client supplied.
_CASES = (
    ('booking_bridge', 'request_id', 'booking', (
        'local_hold_inspected', 'mock_journal_inspected',
        'independent_calendar_evidence_recorded')),
    ('advance_bridge', 'request_id', 'advancement', (
        'original_booking_inspected', 'target_hold_inspected',
        'independent_calendar_evidence_recorded')),
    ('cancel_bridge', 'request_id', 'cancellation', (
        'original_booking_inspected', 'independent_calendar_evidence_recorded')),
    ('cascade_outbox', 'offer_id', 'message_handoff', (
        'handoff_state_inspected', 'independent_delivery_evidence_recorded')),
)
_EXTERNAL_CODES = frozenset({
    'independent_calendar_evidence_recorded',
    'independent_delivery_evidence_recorded',
})


class ReviewAttestationLedger:
    """Append-only, tenant-scoped evidence *claims* for manual review."""

    def __init__(self, db_path, clinic_id: str):
        if type(clinic_id) is not str or not clinic_id.strip() or len(clinic_id)>128:
            raise ValueError('Invalid clinic')
        self.path,self.clinic=str(db_path),clinic_id

    def _open(self):
        return DurableAgenda.open(self.path,self.clinic)

    @staticmethod
    def _bootstrap(db):
        db.execute('''CREATE TABLE IF NOT EXISTS review_evidence_attestations (
            clinic_id TEXT NOT NULL, case_ref TEXT NOT NULL,
            check_code TEXT NOT NULL, evidence_sha256 TEXT,
            actor_digest TEXT NOT NULL, recorded_at TEXT NOT NULL,
            PRIMARY KEY(clinic_id,case_ref,check_code))''')

    def _live_case(self, db, case_ref):
        if type(case_ref) is not str or not _CASE.fullmatch(case_ref):
            raise ValueError('Invalid case reference')
        found=None
        for table,id_field,kind,checks in _CASES:
            if db.execute('''SELECT 1 FROM sqlite_master WHERE type='table'
                             AND name=?''',(table,)).fetchone() is None:
                continue
            rows=db.execute('SELECT '+id_field+' FROM '+table+
                " WHERE clinic_id=? AND status='review_required'",
                (self.clinic,))
            for (identifier,) in rows:
                if type(identifier) is not str or not identifier:
                    continue
                candidate='nexus-case-'+sha256(
                    (self.clinic+'\0'+kind+'\0'+identifier).encode()
                ).hexdigest()[:24]
                if candidate==case_ref:
                    if found is not None:
                        raise ValueError('Ambiguous case reference')
                    found=(kind,checks)
        if found is None:
            raise LookupError('Active case not found in this clinic')
        return found

    @staticmethod
    def _summary(db, clinic, case_ref, kind, required):
        rows=db.execute('''SELECT check_code,evidence_sha256,recorded_at
            FROM review_evidence_attestations
            WHERE clinic_id=? AND case_ref=? ORDER BY check_code''',
            (clinic,case_ref)).fetchall()
        codes={row[0] for row in rows}
        # A changed/invalid checklist schema never silently authorizes
        # completion. Only required, enumerated codes are meaningful.
        unexpected=bool(codes-set(required))
        present=[code for code in required if code in codes]
        missing=[code for code in required if code not in codes]
        return {
            'case_ref':case_ref,'kind':kind,
            'recorded_checks':present,
            'missing_checks':missing,
            'attestation_count':len(present),
            'checklist_recorded_complete':not missing and not unexpected,
            # These booleans deliberately remain false even if all required
            # claims are recorded; they cannot be proven by operator clicks.
            'provider_evidence_verified_by_nexus':False,
            'external_outcome_verified':False,
            'dispute_resolved':False,
            'automatic_retry_allowed':False,
            'automatic_confirmation_allowed':False,
            'automatic_slot_release_allowed':False,
            'requires_independent_manual_reconciliation':True,
            'review_only':True,'demo_only':True,
            'google_written':False,'messages_sent':0,
        }

    def status(self, case_ref: str) -> dict:
        agenda=self._open()
        with agenda.lock:
            db=agenda.lock.db
            kind,required=self._live_case(db,case_ref)
            self._bootstrap(db)
            return self._summary(db,self.clinic,case_ref,kind,required)

    def record(self, case_ref: str, check_code: str, *,
               evidence_sha256: str | None, actor_credential_id: str,
               review_acknowledged: bool, now: datetime) -> dict:
        if review_acknowledged is not True:
            raise ValueError('Explicit operator attestation required')
        _ensure_aware(now)
        if type(check_code) is not str or not re.fullmatch(r'[a-z_]{1,64}',check_code):
            raise ValueError('Invalid check code')
        if type(actor_credential_id) is not str or not _ACTOR.fullmatch(actor_credential_id):
            raise ValueError('Valid authenticated administrator required')
        if check_code in _EXTERNAL_CODES:
            if type(evidence_sha256) is not str or not _DIGEST.fullmatch(evidence_sha256):
                raise ValueError('External evidence requires a SHA-256 fingerprint')
        elif evidence_sha256 is not None:
            raise ValueError('Unexpected proof field for local inspection')
        agenda=self._open()
        with agenda.lock:
            db=agenda.lock.db
            kind,required=self._live_case(db,case_ref)
            if check_code not in required:
                raise ValueError('Check not permitted for this case type')
            self._bootstrap(db)
            actor=sha256((self.clinic+'\0'+actor_credential_id).encode()).hexdigest()
            old=db.execute('''SELECT evidence_sha256 FROM review_evidence_attestations
                WHERE clinic_id=? AND case_ref=? AND check_code=?''',
                (self.clinic,case_ref,check_code)).fetchone()
            if old is not None:
                if old[0] != evidence_sha256:
                    raise ValueError('Conflicting attestation: previous proof is immutable')
            else:
                db.execute('''INSERT INTO review_evidence_attestations
                    (clinic_id,case_ref,check_code,evidence_sha256,actor_digest,recorded_at)
                    VALUES (?,?,?,?,?,?)''',
                    (self.clinic,case_ref,check_code,evidence_sha256,
                     actor,now.isoformat()))
            return self._summary(db,self.clinic,case_ref,kind,required)
