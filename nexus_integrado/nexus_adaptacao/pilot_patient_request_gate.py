"""OFFLINE consumer boundary for a reviewed patient's change of booking.

No webhook, identity proof, real sender, clinical identity lookup or message send.
The host supplies a TRUSTED receipt resolver and explicitly issues a challenge
after independent review of booking authority. Tests use fabricated receipts.
Matching fields, a token, or this dataclass alone DO NOT authenticate a patient.

This pilot gate reuses AdvanceBridge/CancelBridge journals and holds. Its table
records authorization consumption only, atomically with local staging. It does
not replace the real ingress/request/confirmation custody owned by the host.
Legacy internal bridge entry points remain trusted and are not made public.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
import hashlib
import json
import secrets
import sqlite3
from typing import Callable

from .advance_bridge import AdvanceBridge
from .cancel_bridge import CancelBridge
from .durable_agenda import DurableAgenda
from .operational_safety import assert_running_in_transaction
from .rules import _ensure_aware


class PatientRequestRejected(PermissionError):
    """No authorization may be inferred from this request."""


@dataclass(frozen=True)
class PatientActionReceipt:
    """Output of independent trusted custody, NOT a client request schema.

    The resolver must bind current sender (not quoted context.from), destination,
    exact offered selection, explicit action and immutable ingress receipt.
    It must enforce its own authenticity, freshness, revocation and ACL rules.
    """
    receipt_ref: str
    clinic_id: str
    channel_ref: str
    contact_ref: str
    source_message_ref: str
    challenge_token: str
    operation: str
    booking_id: str
    offer_id: str | None
    target_slot_id: str | None
    acting_for: str
    action: str
    received_at: datetime


@dataclass(frozen=True)
class PilotChangeChallenge:
    token: str
    request_id: str
    operation: str
    booking_id: str
    offer_id: str | None
    target_slot_id: str | None
    expires_at: datetime
    demo_only: bool = True


def _canonical(value):
    def encode(item):
        if isinstance(item, datetime):
            _ensure_aware(item)
            return item.isoformat()
        if isinstance(item, (set, frozenset)):
            return sorted(item)
        raise TypeError('Unsupported authorization value')
    return json.dumps(value, sort_keys=True, separators=(',', ':'), default=encode,
                      allow_nan=False)


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _identifier(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise PatientRequestRejected('Invalid opaque reference')


class PilotPatientRequestGate:
    """Explicit opt-in, mock-only boundary; never infer booking authority by phone.

    `issue_after_review` is for trusted host code AFTER independent verification,
    not an endpoint for arbitrary booking/contact IDs. `stage` accepts only a
    receipt reference; all identity and action fields come from the resolver.
    """

    def __init__(self, path, clinic_id, saga, *, resolve_receipt: Callable,
                 enabled: bool = False):
        if enabled is not True or not callable(resolve_receipt):
            raise PatientRequestRejected('Pilot request gate requires explicit host opt-in')
        self.advance = AdvanceBridge(path, clinic_id, saga)
        self.cancel = CancelBridge(path, clinic_id, saga)
        self.path, self.clinic = self.advance.path, self.advance.clinic
        self.resolve_receipt = resolve_receipt
        agenda = self._agenda()
        with agenda.lock:
            agenda.lock.db.execute('''CREATE TABLE IF NOT EXISTS pilot_patient_change_grants (
                clinic_id TEXT NOT NULL, token_hash TEXT NOT NULL,
                request_id TEXT NOT NULL, contact_ref TEXT NOT NULL,
                channel_ref TEXT NOT NULL, patient_token TEXT NOT NULL,
                booking_id TEXT NOT NULL, operation TEXT NOT NULL
                    CHECK(operation IN ('reschedule','cancel')),
                offer_id TEXT, target_slot_id TEXT,
                booking_fingerprint TEXT NOT NULL, issued_at TEXT NOT NULL,
                expires_at TEXT NOT NULL, review_ref TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('pending','used','revoked')),
                receipt_ref TEXT, receipt_fingerprint TEXT, source_message_ref TEXT,
                PRIMARY KEY(clinic_id,token_hash), UNIQUE(clinic_id,request_id),
                UNIQUE(clinic_id,receipt_ref),
                UNIQUE(clinic_id,channel_ref,source_message_ref))''')

    def _agenda(self):
        return DurableAgenda.open(self.path, self.clinic)

    def _row(self, agenda, token):
        cursor = agenda.lock.db.execute('''SELECT * FROM pilot_patient_change_grants
            WHERE clinic_id=? AND token_hash=?''', (self.clinic, _digest(token)))
        row = cursor.fetchone()
        if row is None:
            raise PatientRequestRejected('Change authorization unavailable')
        return dict(zip((column[0] for column in cursor.description), row))

    def _booking_fingerprint(self, agenda, booking_id):
        booking = agenda.bookings.get(booking_id)
        if not booking or booking.status != 'confirmed':
            raise PatientRequestRejected('Verified active booking required')
        origin, slot_id = self.advance._origin_command(agenda, booking_id)
        if slot_id != booking.slot_id:
            raise PatientRequestRejected('Booking binding changed')
        return _digest(_canonical({
            'booking': asdict(booking), 'slot': asdict(agenda.slots[booking.slot_id]),
            'service': asdict(agenda.services[booking.service_id]),
            'origin': self.advance.saga._serialize(origin),
        }))

    def issue_after_review(self, *, booking_id, patient_token, channel_ref, contact_ref,
                           review_ref, operation, now, target_slot_id=None,
                           ttl_minutes=20):
        """Host-only issuance after review; review_ref is a trace, not its proof.

        No proxy/third-party issuance, no patient lookup by contact and no real
        delivery. Return the token once; only its digest is stored locally.
        """
        _ensure_aware(now)
        for value in (booking_id, patient_token, channel_ref, contact_ref, review_ref):
            _identifier(value)
        if operation not in ('reschedule', 'cancel'):
            raise PatientRequestRejected('Unsupported patient operation')
        if type(ttl_minutes) is not int or not 1 <= ttl_minutes <= 20:
            raise PatientRequestRejected('Invalid challenge lifetime')
        if operation == 'reschedule':
            _identifier(target_slot_id)
        elif target_slot_id is not None:
            raise PatientRequestRejected('Cancellation cannot select a new slot')
        token, request_id = secrets.token_urlsafe(32), 'patient-' + secrets.token_hex(20)
        expires = now + timedelta(minutes=ttl_minutes)
        agenda = self._agenda()
        with agenda.lock:
            assert_running_in_transaction(agenda)
            booking = agenda.bookings.get(booking_id)
            if not booking or booking.patient_token != patient_token:
                raise PatientRequestRejected('Reviewed patient and booking differ')
            profile = agenda.patients.get(patient_token)
            if not profile or not profile.contact_authorized:
                raise PatientRequestRejected('Contact permission unavailable')
            fingerprint = self._booking_fingerprint(agenda, booking_id)
            offer_id = None
            if operation == 'reschedule':
                offer = agenda.create_offer(
                    patient_token, now=now, ttl_minutes=ttl_minutes,
                    require_slot_id=target_slot_id, initiator='patient', single_slot=True)
                if not offer or offer.original_booking_id != booking_id:
                    raise PatientRequestRejected('No eligible requested offer')
                offer_id = offer.offer_id
                expires = min(expires, offer.expires_at)
            agenda.lock.db.execute('''INSERT INTO pilot_patient_change_grants
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,'pending',NULL,NULL,NULL)''',
                (self.clinic, _digest(token), request_id, contact_ref, channel_ref,
                 patient_token, booking_id, operation, offer_id, target_slot_id,
                 fingerprint, now.isoformat(), expires.isoformat(), review_ref))
        return PilotChangeChallenge(token, request_id, operation, booking_id,
                                    offer_id, target_slot_id, expires)

    def revoke(self, token):
        """Host-only revocation before acceptance; never undo a committed change."""
        _identifier(token)
        agenda = self._agenda()
        with agenda.lock:
            row = self._row(agenda, token)
            if row['status'] == 'used':
                raise PatientRequestRejected('Already accepted; requires separate reconciliation')
            agenda.lock.db.execute('''UPDATE pilot_patient_change_grants SET status='revoked'
                WHERE clinic_id=? AND token_hash=?''', (self.clinic, _digest(token)))

    def stage(self, receipt_ref, *, now):
        """Resolve custody, then atomically consume authorization + stage ONE change.

        Returns pending_external, never a final patient-facing confirmation.
        This method does not call a provider write or send any message.
        """
        _identifier(receipt_ref)
        _ensure_aware(now)
        try:
            receipt = self.resolve_receipt(receipt_ref)
        except Exception:
            raise PatientRequestRejected('Trusted receipt unavailable') from None
        if type(receipt) is not PatientActionReceipt or receipt.receipt_ref != receipt_ref:
            raise PatientRequestRejected('Trusted receipt unavailable')
        for value in (receipt.clinic_id, receipt.channel_ref, receipt.contact_ref,
                      receipt.source_message_ref, receipt.challenge_token, receipt.booking_id):
            _identifier(value)
        _ensure_aware(receipt.received_at)
        if (receipt.clinic_id != self.clinic or receipt.acting_for != 'self'
                or receipt.action != 'explicit_confirm'):
            raise PatientRequestRejected('Explicit authorized self-request required')
        receipt_fingerprint = _digest(_canonical(asdict(receipt)))
        agenda = self._agenda()
        with agenda.lock:
            grant = self._row(agenda, receipt.challenge_token)

        def authorize(current, *, replay):
            row = self._row(current, receipt.challenge_token)
            for field in ('clinic_id', 'channel_ref', 'contact_ref', 'booking_id',
                          'operation', 'offer_id', 'target_slot_id'):
                if row[field] != getattr(receipt, field):
                    raise PatientRequestRejected('Receipt does not match reviewed change')
            if row['status'] == 'used':
                if (not replay or row['receipt_ref'] != receipt_ref
                        or row['receipt_fingerprint'] != receipt_fingerprint):
                    raise PatientRequestRejected('Authorization already consumed')
                return  # Exact replay can inspect its own committed request after expiry.
            if row['status'] != 'pending' or replay:
                raise PatientRequestRejected('Authorization is not available for this request')
            if not (datetime.fromisoformat(row['issued_at']) <= receipt.received_at <= now
                    < datetime.fromisoformat(row['expires_at'])):
                raise PatientRequestRejected('Authorization expired or receipt out of sequence')
            profile = current.patients.get(row['patient_token'])
            if not profile or not profile.contact_authorized:
                raise PatientRequestRejected('Contact permission revoked')
            if self._booking_fingerprint(current, row['booking_id']) != row['booking_fingerprint']:
                raise PatientRequestRejected('Booking changed after independent review')
            if row['operation'] == 'reschedule':
                offer = current.offers.get(row['offer_id'])
                if (not offer or offer.initiator != 'patient'
                        or offer.patient_token != row['patient_token']):
                    raise PatientRequestRejected('Patient-requested offer required')
            try:
                current.lock.db.execute('''UPDATE pilot_patient_change_grants
                    SET status='used',receipt_ref=?,receipt_fingerprint=?,source_message_ref=?
                    WHERE clinic_id=? AND token_hash=?''',
                    (receipt_ref, receipt_fingerprint, receipt.source_message_ref,
                     self.clinic, _digest(receipt.challenge_token)))
            except sqlite3.IntegrityError:
                raise PatientRequestRejected('Ingress receipt or message already consumed') from None

        if grant['operation'] == 'reschedule':
            return self.advance.stage(grant['offer_id'], grant['target_slot_id'],
                                      grant['request_id'], now=now, _authorize=authorize)
        return self.cancel.stage(grant['booking_id'], grant['request_id'],
                                 now=now, _authorize=authorize)
