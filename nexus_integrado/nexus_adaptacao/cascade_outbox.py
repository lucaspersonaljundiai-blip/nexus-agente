"""Durable clinic-scoped LOCAL outbox (no external message is sent).

A retry budget is opt-in for legacy compatibility, and recommended before any
transport worker is attached. Exactly-once external delivery cannot be promised;
a future provider must honor stable offer_id deduplication.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from .rules import _ensure_aware
from .pilot_contact_policy import reserve_contact
from .pilot_slot_policy import automatic_menu_allowed


@dataclass(frozen=True)
class OutboxRetryPolicy:
    """Finite attempts with exponential backoff after explicit or implicit failures."""
    max_attempts: int = 4
    base_delay_seconds: int = 15
    max_delay_seconds: int = 120

    def __post_init__(self):
        if (type(self.max_attempts) is not int or not 1 <= self.max_attempts <= 20 or
                type(self.base_delay_seconds) is not int or not 1 <= self.base_delay_seconds <= 600 or
                type(self.max_delay_seconds) is not int or
                not self.base_delay_seconds <= self.max_delay_seconds <= 3600):
            raise ValueError('Invalid bounded retry policy')

    def delay(self, attempt: int) -> int:
        return min(self.max_delay_seconds, self.base_delay_seconds * 2**min(attempt - 1, 12))


@dataclass(frozen=True)
class OutboxHandoff:
    offer_id: str
    patient_token: str
    option_ids: tuple[str, ...]
    expires_at: str
    claim_token: str
    lease_until: str
    attempts: int


class CascadeOutbox:
    def __init__(self, agenda, *, retry_policy: OutboxRetryPolicy | None = None,
                 hold_uncertain_delivery: bool = False):
        if retry_policy is not None and not isinstance(retry_policy, OutboxRetryPolicy):
            raise TypeError('Invalid retry policy')
        if type(hold_uncertain_delivery) is not bool:
            raise TypeError('Invalid uncertain delivery policy')
        self.agenda = agenda
        self.clinic = agenda.lock.clinic_id
        self.hold_uncertain_delivery = hold_uncertain_delivery
        self.retry_policy = retry_policy

    def _menu_allowed(self, offer):
        """Read current persisted strict policy before LOCAL message handoff.

        An old worker cannot dispatch a legacy automatic multi-option offer
        after the clinic has opted into one-slot invitations.
        """
        return offer is not None and automatic_menu_allowed(
            self.agenda.lock.db, self.clinic,
            initiator=offer.initiator, option_ids=offer.option_ids)

    def bootstrap(self):
        db = self.agenda.lock.db
        db.execute('''CREATE TABLE IF NOT EXISTS cascade_delivery_policy (
            clinic_id TEXT PRIMARY KEY, hold_uncertain INTEGER NOT NULL CHECK(hold_uncertain=1))''')
        if self.hold_uncertain_delivery:
            db.execute('''INSERT OR IGNORE INTO cascade_delivery_policy
                (clinic_id,hold_uncertain) VALUES (?,1)''',(self.clinic,))
        db.execute('''CREATE TABLE IF NOT EXISTS cascade_delivery_uncertainties (
            clinic_id TEXT NOT NULL, offer_id TEXT NOT NULL, cause TEXT NOT NULL,
            observed_at TEXT NOT NULL, PRIMARY KEY(clinic_id,offer_id))''')
        db.execute('''CREATE TABLE IF NOT EXISTS cascade_outbox (
            clinic_id TEXT NOT NULL, offer_id TEXT NOT NULL,
            status TEXT NOT NULL, claim_token TEXT, lease_until TEXT,
            attempts INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            next_attempt_at TEXT,
            PRIMARY KEY(clinic_id,offer_id))''')
        # Upgrade old SQLite databases in place, preserving already leased data.
        columns = {x[1] for x in db.execute('PRAGMA table_info(cascade_outbox)')}
        if 'next_attempt_at' not in columns:
            db.execute('ALTER TABLE cascade_outbox ADD COLUMN next_attempt_at TEXT')
        # A legacy cascade offer is migratable; an interactive on-screen poll
        # must NOT become an unsolicited outgoing message.
        db.execute('''INSERT OR IGNORE INTO cascade_outbox
            (clinic_id,offer_id,status,created_at,updated_at)
            SELECT j.clinic_id,j.offer_id,'queued',MIN(j.updated_at),MIN(j.updated_at)
            FROM cascade_jobs j
            JOIN cascade_offer_lineage l ON l.clinic_id=j.clinic_id
                 AND l.offer_id=j.offer_id
            WHERE j.clinic_id=? AND j.status='prepared' AND j.offer_id IS NOT NULL
            GROUP BY j.clinic_id,j.offer_id''', (self.clinic,))

    def _strict(self):
        # A strict clinic policy persists even if a restarted worker omits the flag.
        return self.agenda.lock.db.execute('''SELECT 1 FROM cascade_delivery_policy
            WHERE clinic_id=?''', (self.clinic,)).fetchone() is not None

    def _hold_uncertain(self, offer_id, *, cause, now):
        # Durable, idempotent quarantine of an ambiguous provider outcome.
        db = self.agenda.lock.db
        db.execute('''UPDATE cascade_outbox SET status='review_required',
            claim_token=NULL,lease_until=NULL,next_attempt_at=NULL,updated_at=?
            WHERE clinic_id=? AND offer_id=? AND status='leased' ''',
            (now.isoformat(),self.clinic,offer_id))
        db.execute('''INSERT OR IGNORE INTO cascade_delivery_uncertainties
            (clinic_id,offer_id,cause,observed_at) VALUES (?,?,?,?)''',
            (self.clinic,offer_id,cause,now.isoformat()))
        return 'review_required'

    def register(self, offer, *, now):
        self.agenda.lock.db.execute('''INSERT OR IGNORE INTO cascade_outbox
            (clinic_id,offer_id,status,created_at,updated_at)
            VALUES (?,?,'queued',?,?)''',
            (self.clinic, offer.offer_id, now.isoformat(), now.isoformat()))

    def _retry_or_quarantine(self, offer_id, attempts, *, now):
        """Deal safely with explicit failure or expired lease (after a crash)."""
        db = self.agenda.lock.db
        if self.retry_policy is not None and attempts >= self.retry_policy.max_attempts:
            db.execute('''UPDATE cascade_outbox SET status='dead_letter',
                claim_token=NULL,lease_until=NULL,next_attempt_at=NULL,updated_at=?
                WHERE clinic_id=? AND offer_id=?''',
                (now.isoformat(), self.clinic, offer_id))
            return 'dead_letter'
        next_at = (now + timedelta(seconds=self.retry_policy.delay(attempts))).astimezone(timezone.utc).isoformat() \
            if self.retry_policy is not None else None
        db.execute('''UPDATE cascade_outbox SET status='queued',
            claim_token=NULL,lease_until=NULL,next_attempt_at=?,updated_at=?
            WHERE clinic_id=? AND offer_id=?''',
            (next_at, now.isoformat(), self.clinic, offer_id))
        return 'retry_scheduled' if next_at is not None else 'queued_again'

    def reconcile(self, *, now):
        """Mark invalid offers obsolete; recover dropped leases with rate controls."""
        db = self.agenda.lock.db
        strict = self._strict()
        rows = db.execute('''SELECT offer_id,status,lease_until,attempts
            FROM cascade_outbox WHERE clinic_id=? AND status IN ('queued','leased')''',
            (self.clinic,)).fetchall()
        for offer_id, status, lease_until, attempts in rows:
            offer = self.agenda.offers.get(offer_id)
            still_prepared = db.execute('''SELECT 1 FROM cascade_jobs
                WHERE clinic_id=? AND offer_id=? AND status='prepared' LIMIT 1''',
                (self.clinic,offer_id)).fetchone()
            patient = self.agenda.patients.get(offer.patient_token) if offer else None
            valid = (self._menu_allowed(offer) and offer.status == 'pending' and
                     now < offer.expires_at and still_prepared is not None and
                     patient is not None and patient.contact_authorized)
            if status == 'leased' and strict and (not valid or lease_until is None or
                   datetime.fromisoformat(lease_until) <= now):
                self._hold_uncertain(offer_id,cause='lease_expired' if valid else 'offer_changed',now=now)
            elif not valid:
                db.execute('''UPDATE cascade_outbox SET status='obsolete',
                    claim_token=NULL,lease_until=NULL,next_attempt_at=NULL,updated_at=?
                    WHERE clinic_id=? AND offer_id=?''',
                    (now.isoformat(),self.clinic,offer_id))
                if offer is not None and offer.status == 'pending' and not still_prepared:
                    offer.status = 'stale'
            elif status == 'leased' and (lease_until is None or
                   datetime.fromisoformat(lease_until) <= now):
                self._retry_or_quarantine(offer_id,attempts,now=now)

    def claim(self, *, now, max_items=10, lease_seconds=120):
        """Atomically lease ready handoffs (including retry-due); no messages sent."""
        _ensure_aware(now)
        if (type(max_items) is not int or not 1 <= max_items <= 50 or
                type(lease_seconds) is not int or not 1 <= lease_seconds <= 600):
            raise ValueError('Invalid outbox lease arguments')
        self.reconcile(now=now)
        db = self.agenda.lock.db
        rows = db.execute('''SELECT offer_id,attempts FROM cascade_outbox
            WHERE clinic_id=? AND status='queued'
            AND (next_attempt_at IS NULL OR next_attempt_at <= ?)
            ORDER BY created_at,offer_id''',
            (self.clinic,now.astimezone(timezone.utc).isoformat())).fetchall()
        result=[]
        for offer_id,attempts in rows:
            if len(result) >= max_items:
                break
            offer=self.agenda.offers[offer_id]
            # Conservatively count a *potential* outgoing attempt at lease.
            # This is local SQLite only; no claim of provider delivery.
            if offer.initiator == 'nexus' and not reserve_contact(
                    db, self.clinic, offer.patient_token, offer_id, now=now):
                continue
            token=uuid4().hex
            until=min(offer.expires_at,now+timedelta(seconds=lease_seconds))
            db.execute('''UPDATE cascade_outbox SET status='leased',claim_token=?,
                lease_until=?,next_attempt_at=NULL,attempts=attempts+1,updated_at=?
                WHERE clinic_id=? AND offer_id=? AND status='queued' ''',
                (token,until.isoformat(),now.isoformat(),self.clinic,offer_id))
            result.append(OutboxHandoff(offer_id,offer.patient_token,offer.option_ids,
                                       offer.expires_at.isoformat(),token,until.isoformat(),
                                       attempts+1))
        return tuple(result)

    def preflight(self, offer_id, claim_token, *, now):
        """Momentary local approval. External workers MUST recheck immediately before sending.

        Does not perform a network send; concurrent pause after this check is
        still possible. A real provider worker needs an external fencing protocol.
        """
        _ensure_aware(now)
        if not isinstance(offer_id,str) or not offer_id or not isinstance(claim_token,str) or not claim_token:
            raise ValueError('Offer and claim token required')
        row=self.agenda.lock.db.execute('''SELECT status,claim_token,lease_until FROM cascade_outbox
            WHERE clinic_id=? AND offer_id=?''',(self.clinic,offer_id)).fetchone()
        offer=self.agenda.offers.get(offer_id)
        patient=self.agenda.patients.get(offer.patient_token) if offer else None
        still_prepared=self.agenda.lock.db.execute('''SELECT 1 FROM cascade_jobs
            WHERE clinic_id=? AND offer_id=? AND status='prepared' LIMIT 1''',
            (self.clinic,offer_id)).fetchone()
        if (row is None or row[0]!='leased' or row[1]!=claim_token or row[2] is None or
                datetime.fromisoformat(row[2])<=now or
                offer is None or offer.status!='pending' or now>=offer.expires_at or
                patient is None or not patient.contact_authorized or still_prepared is None or
                not self._menu_allowed(offer)):
            raise ValueError('Handoff not valid for dispatch')
        # Covers a legacy lease obtained immediately before clinic opt-in.
        # Reusing the same offer is idempotent; a new offer over quota fails.
        if offer.initiator == 'nexus' and not reserve_contact(
                self.agenda.lock.db, self.clinic, offer.patient_token, offer_id, now=now):
            raise ValueError('Daily contact budget exceeded')
        return {'permitted_now':True,'offer_id':offer_id,
                'authorization_expires_at':row[2], 'external_fencing_guaranteed':False,
                'messages_sent':0,'demo_only':True}

    def acknowledge(self, offer_id, claim_token, *, now):
        """Record *simulated provider handoff*, NOT delivery or read receipt."""
        _ensure_aware(now)
        if not isinstance(offer_id,str) or not offer_id or not isinstance(claim_token,str) or not claim_token:
            raise ValueError('Offer and claim token required')
        db=self.agenda.lock.db
        row=db.execute('''SELECT status,claim_token,lease_until FROM cascade_outbox
            WHERE clinic_id=? AND offer_id=?''',(self.clinic,offer_id)).fetchone()
        if row is None or row[1] != claim_token:
            raise ValueError('Unknown or superseded lease')
        if row[0] == 'handed_off':
            return {'status':'already_handed_off','offer_id':offer_id,
                    'messages_sent':0,'demo_only':True}
        offer=self.agenda.offers.get(offer_id)
        # Defend the primitive as well as the public CascadeEngine wrapper:
        # a pending offer alone is insufficient after opt-out or job invalidation.
        patient=self.agenda.patients.get(offer.patient_token) if offer else None
        still_prepared=db.execute('''SELECT 1 FROM cascade_jobs
            WHERE clinic_id=? AND offer_id=? AND status='prepared' LIMIT 1''',
            (self.clinic,offer_id)).fetchone()
        if (row[0] != 'leased' or row[2] is None or
                datetime.fromisoformat(row[2]) <= now or offer is None or
                offer.status != 'pending' or now >= offer.expires_at or
                patient is None or not patient.contact_authorized or still_prepared is None or
                not self._menu_allowed(offer)):
            raise ValueError('Expired, obsolete or inactive lease')
        # Never mark the local handoff accepted by bypassing preflight quota.
        if offer.initiator == 'nexus' and not reserve_contact(
                db, self.clinic, offer.patient_token, offer_id, now=now):
            raise ValueError('Daily contact budget exceeded')
        db.execute('''UPDATE cascade_outbox SET status='handed_off',updated_at=?
            WHERE clinic_id=? AND offer_id=?''',
            (now.isoformat(),self.clinic,offer_id))
        return {'status':'local_handoff_recorded','offer_id':offer_id,
                'messages_sent':0,'demo_only':True}

    def release(self, offer_id, claim_token, *, now):
        """Return a failed handoff with optional delay / finite retry budget."""
        _ensure_aware(now)
        db=self.agenda.lock.db
        row=db.execute('''SELECT status,claim_token,attempts FROM cascade_outbox
            WHERE clinic_id=? AND offer_id=?''',(self.clinic,offer_id)).fetchone()
        if row is None or row[:2] != ('leased',claim_token):
            raise ValueError('Unknown or superseded lease')
        if self._strict():
            status=self._hold_uncertain(offer_id,cause='ambiguous_release',now=now)
        else:
            status = self._retry_or_quarantine(offer_id,row[2],now=now)
        return {'status':status,'offer_id':offer_id,'demo_only':True}

    def stats(self):
        rows=self.agenda.lock.db.execute('''SELECT status,count(*) FROM cascade_outbox
            WHERE clinic_id=? GROUP BY status''',(self.clinic,)).fetchall()
        return {key:count for key,count in rows}
