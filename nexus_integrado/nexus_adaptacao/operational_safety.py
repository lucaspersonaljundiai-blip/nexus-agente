"""Durable, clinic-scoped LOCAL emergency stop for the NEXUS pilot.

This is a defense-in-depth service guard, not a distributed kill switch for
external Google/WhatsApp workers. The caller must authenticate users and must
never publish the administrative controls without production hardening.
Only enumerated, non-identifying reason codes are stored (no clinical text).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256

from .durable_agenda import DurableAgenda
from .incident_review import IncidentInbox
from .integrity import inspect_agenda, LocalIntegrityError
from .rules import _ensure_aware


class OperationsPaused(LocalIntegrityError):
    """New scheduling work is suspended for the selected clinic."""


_REASONS = frozenset({'manual_pause', 'calendar_unavailable', 'integrity_issue',
                      'provider_conflict', 'operator_review'})


@dataclass(frozen=True)
class SafetyState:
    state: str
    reason: str | None
    since: str | None
    changes: int
    demo_only: bool = True
    external_workers_covered: bool = False


class OperationalSafety:
    """Persist stop/resume decisions in the SAME SQLite as the local agenda."""

    def __init__(self, db_path: str, clinic_id: str):
        if not isinstance(clinic_id, str) or not clinic_id or len(clinic_id) > 128:
            raise ValueError('Invalid clinic')
        self.path, self.clinic = str(db_path), clinic_id

    def _open(self):
        return DurableAgenda.open(self.path, self.clinic)

    @staticmethod
    def _bootstrap(db):
        db.execute('''CREATE TABLE IF NOT EXISTS operational_safety (
            clinic_id TEXT PRIMARY KEY, state TEXT NOT NULL CHECK(state IN ('running','paused')),
            reason TEXT, changed_at TEXT NOT NULL, changes INTEGER NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS operational_safety_events (
            clinic_id TEXT NOT NULL, sequence INTEGER NOT NULL, event TEXT NOT NULL,
            reason TEXT NOT NULL, changed_at TEXT NOT NULL,
            PRIMARY KEY(clinic_id,sequence))''')
        # Sticky by clinic: reconfiguring a server cannot bypass revalidation.
        db.execute('''CREATE TABLE IF NOT EXISTS operational_calendar_policy (
            clinic_id TEXT PRIMARY KEY, revalidate_on_resume INTEGER NOT NULL
            CHECK(revalidate_on_resume=1))''')

    def _read(self, db):
        self._bootstrap(db)
        row = db.execute('''SELECT state,reason,changed_at,changes
            FROM operational_safety WHERE clinic_id=?''', (self.clinic,)).fetchone()
        if row is not None and row[0] == 'paused':
            IncidentInbox._opened(db,self.clinic,row[3],row[1],row[2])
        return SafetyState(row[0], row[1], row[2], row[3]) if row else SafetyState('running',None,None,0)

    @staticmethod
    def _requires_calendar(db, clinic):
        return db.execute('''SELECT 1 FROM operational_calendar_policy
            WHERE clinic_id=?''', (clinic,)).fetchone() is not None

    def require_calendar_revalidation(self) -> None:
        """Permanently bind the clinic to calendar-validated reactivation."""
        agenda=self._open()
        with agenda.lock:
            self._bootstrap(agenda.lock.db)
            agenda.lock.db.execute('''INSERT OR IGNORE INTO operational_calendar_policy
                (clinic_id,revalidate_on_resume) VALUES (?,1)''',(self.clinic,))

    def status(self) -> dict:
        agenda=self._open()
        with agenda.lock:
            db=agenda.lock.db
            result=vars(self._read(db)).copy()
            result['calendar_revalidation_required']=self._requires_calendar(db,self.clinic)
            # Surface unresolved handoffs without revealing patient identifiers.
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cascade_outbox'").fetchone():
                held=db.execute('''SELECT COUNT(*) FROM cascade_outbox
                    WHERE clinic_id=? AND status='review_required' ''',(self.clinic,)).fetchone()[0]
            else:
                held=0
            result['held_handoff_count']=held
            # Operator visibility must cover *all* disputed calendar bridges,
            # not only WhatsApp handoffs. Aggregate counts avoid returning
            # patient identities, appointment times or clinical notes.
            review_tables=(
                ('booking_bridge','booking_review_count'),
                ('advance_bridge','advancement_review_count'),
                ('cancel_bridge','cancellation_review_count'),
            )
            review_total=0
            for table,key in review_tables:
                if db.execute('''SELECT 1 FROM sqlite_master WHERE
                    type='table' AND name=?''',(table,)).fetchone():
                    count=db.execute('SELECT COUNT(*) FROM '+table+
                        " WHERE clinic_id=? AND status='review_required'",
                        (self.clinic,)).fetchone()[0]
                else:
                    count=0
                result[key]=count
                review_total+=count
            result['calendar_review_count']=review_total
            result['admin_attention_required']=(
                held > 0 or review_total > 0 or result['state']=='paused')
            return result

    def review_queue(self, *, limit=30) -> dict:
        """Read-only, clinic-scoped triage of uncertain offline handoffs.

        Case references are deterministic opaque hashes, never the underlying
        request/offer identifiers. No patient identifiers, dates, clinical text,
        raw error reason or provider secrets are returned. Only an explicitly
        authenticated administrator may call this through SchedulingService.

        Crucially: listing a case cannot resolve it, replay a request, change
        its hold or establish that Google/WhatsApp accepted an operation.
        """
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('Invalid review queue limit')
        agenda=self._open()
        definitions=(
            ('booking_bridge','request_id','booking',
             'verify_external_create_and_local_hold'),
            ('advance_bridge','request_id','advancement',
             'verify_external_move_and_original_booking'),
            ('cancel_bridge','request_id','cancellation',
             'verify_external_cancel_before_releasing_slot'),
            ('cascade_outbox','offer_id','message_handoff',
             'verify_delivery_or_explicitly_discard'),
        )
        cases=[]
        total=0
        with agenda.lock:
            db=agenda.lock.db
            for table,id_column,kind,next_action in definitions:
                if not db.execute('''SELECT 1 FROM sqlite_master WHERE
                    type='table' AND name=?''',(table,)).fetchone():
                    continue
                count=db.execute('SELECT COUNT(*) FROM '+table+
                    " WHERE clinic_id=? AND status='review_required'",
                    (self.clinic,)).fetchone()[0]
                total+=count
                for (identifier,) in db.execute(
                        'SELECT '+id_column+' FROM '+table+
                        " WHERE clinic_id=? AND status='review_required' "
                        'ORDER BY '+id_column+' LIMIT ?', (self.clinic,limit)):
                    if type(identifier) is not str or not identifier:
                        # A broken case identity is not safe to display or
                        # reconcile using guesses; surface only a count.
                        continue
                    digest=sha256(
                        (self.clinic+'\0'+kind+'\0'+identifier).encode()
                    ).hexdigest()[:24]
                    cases.append({
                        'case_ref':'nexus-case-'+digest,
                        'kind':kind,
                        'next_action':next_action,
                        'external_outcome_verified':False,
                        'automatic_retry_allowed':False,
                        'automatic_slot_release_allowed':False,
                    })
        # The per-type limit above bounds reads; the final limit bounds the
        # response even if all four queues have hundreds of disputed rows.
        cases.sort(key=lambda item:(item['kind'],item['case_ref']))
        return {
            'count':total,
            'cases':cases[:limit],
            'more_cases':total>len(cases[:limit]),
            'resolution_requires_independent_evidence':True,
            'review_only':True,
            'demo_only':True,
            'google_written':False,
            'messages_sent':0,
        }

    def review_evidence(self, case_ref: str, *, mock_saga=None) -> dict:
        """Read-only evidence for ONE disputed offline case, never resolution.

        Only a clinic-admin through the authenticated service boundary may use
        this method. The provider outcome is ALWAYS unverified: a local saga
        journal is not evidence of present Google/WhatsApp state. The case ref
        is matched to this clinic's STILL disputed durable rows, never to
        arbitrary request IDs supplied by a caller.
        """
        import re
        from .calendar_saga import CalendarSaga
        from .rules import Appointment

        if type(case_ref) is not str or re.fullmatch(
                r'nexus-case-[0-9a-f]{24}',case_ref) is None:
            raise ValueError('Invalid opaque case reference')
        if mock_saga is not None and type(mock_saga) is not CalendarSaga:
            raise TypeError('Only an offline CalendarSaga may be inspected')
        # Table and column names are hardcoded, never user-controlled.
        definitions=(
            ('booking_bridge','request_id','booking',
             'offer_id,slot_id,patient_token'),
            ('advance_bridge','request_id','advancement',
             'offer_id,booking_id,patient_token,from_slot,to_slot'),
            ('cancel_bridge','request_id','cancellation',
             'booking_id,patient_token,slot_id'),
            ('cascade_outbox','offer_id','message_handoff',
             'claim_token,lease_until'),
        )
        found=None
        agenda=self._open()
        with agenda.lock:
            db=agenda.lock.db
            for table,identity_field,kind,extra_fields in definitions:
                if not db.execute('''SELECT 1 FROM sqlite_master WHERE
                        type='table' AND name=?''',(table,)).fetchone():
                    continue
                for row in db.execute(
                        'SELECT '+identity_field+','+extra_fields+' FROM '+table+
                        " WHERE clinic_id=? AND status='review_required'",
                        (self.clinic,)):
                    identifier,*fields=row
                    if type(identifier) is not str or not identifier:
                        continue
                    digest=sha256((self.clinic+'\0'+kind+'\0'+identifier
                                   ).encode()).hexdigest()[:24]
                    if case_ref != 'nexus-case-'+digest:
                        continue
                    if found is not None:
                        raise ValueError('Ambiguous case reference')
                    protective=False
                    if kind=='booking':
                        offer_id,slot_id,patient_token=fields
                        slot=agenda.slots.get(slot_id)
                        offer=agenda.offers.get(offer_id)
                        service=agenda.services.get(slot.service_id) if slot else None
                        hid='bridge-'+sha256((self.clinic+'\0'+identifier
                                              ).encode()).hexdigest()[:48]
                        hold=agenda.internal_holds.get(hid)
                        if slot is not None and service is not None:
                            expected=Appointment(
                                hid,patient_token,slot.professional_id,slot.unit_id,
                                slot.start,slot.start+timedelta(minutes=service.duration_minutes),
                                slot.resource_ids,service.buffer_before_minutes,
                                service.buffer_after_minutes)
                            protective=(hold==expected and offer is not None
                                and offer.patient_token==patient_token)
                    elif kind=='advancement':
                        offer_id,booking_id,patient_token,from_slot,to_slot=fields
                        booking=agenda.bookings.get(booking_id)
                        slot=agenda.slots.get(to_slot)
                        hid='advance-'+sha256((self.clinic+'\0'+identifier
                                               ).encode()).hexdigest()[:48]
                        hold=agenda.internal_holds.get(hid)
                        protective=(booking is not None and slot is not None
                            and hold is not None
                            and booking.patient_token==patient_token
                            and booking.slot_id==from_slot
                            and hold.patient_token==patient_token
                            and hold.professional_id==slot.professional_id
                            and hold.unit_id==slot.unit_id
                            and hold.start==slot.start)
                    elif kind=='cancellation':
                        booking_id,patient_token,slot_id=fields
                        booking=agenda.bookings.get(booking_id)
                        protective=(booking is not None and
                            booking.patient_token==patient_token and
                            booking.slot_id==slot_id and
                            booking.status=='pending_cancel')
                    else:
                        claim_token,lease_until=fields
                        protective=claim_token is None and lease_until is None
                    found=(kind,identifier,bool(protective))
        if found is None:
            # Do not allow probing unrelated tenants' request identifiers or
            # recovering once-resolved cases using an obsolete reference.
            raise LookupError('Disputed case unavailable')
        kind,identifier,protection=found
        journal='not_configured'
        receipt=False
        if mock_saga is not None and kind!='message_handoff':
            try:
                state=mock_saga.status(self.clinic,identifier)
            except LookupError:
                journal='absent'
            else:
                journal=state.status
                receipt=bool(state.external_receipt_recorded)
        manual_action={
            'booking':'compare_intent_receipt_provider_and_local_hold',
            'advancement':'verify_external_move_and_original_booking',
            'cancellation':'verify_external_cancel_before_releasing_slot',
            'message_handoff':'verify_delivery_before_manual_discard',
        }[kind]
        return {
            'case_ref':case_ref,
            'kind':kind,
            'local_protection_intact':protection,
            'mock_journal_status':journal,
            'mock_receipt_recorded':receipt,
            'external_outcome_verified':False,
            'independent_external_verification_required':True,
            'manual_next_action':manual_action,
            'automatic_confirmation_allowed':False,
            'automatic_retry_allowed':False,
            'automatic_slot_release_allowed':False,
            'review_only':True,
            'demo_only':True,
            'google_written':False,
            'messages_sent':0,
        }

    def history(self, *, limit=20) -> list[dict]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('Invalid history limit')
        agenda=self._open()
        with agenda.lock:
            self._bootstrap(agenda.lock.db)
            rows=agenda.lock.db.execute('''SELECT sequence,event,reason,changed_at
                FROM operational_safety_events WHERE clinic_id=? ORDER BY sequence DESC LIMIT ?''',
                (self.clinic,limit)).fetchall()
            return [dict(sequence=n,event=e,reason=r,changed_at=t) for n,e,r,t in rows]

    def _change(self, agenda, *, state, reason, now):
        _ensure_aware(now)
        db=agenda.lock.db
        previous=self._read(db)
        if previous.state == state:
            # Keep the FIRST cause of a halt; do not erase the evidence with
            # subsequent transient errors or inflate the incident count.
            return previous
        changes=previous.changes+1
        db.execute('''INSERT INTO operational_safety
            (clinic_id,state,reason,changed_at,changes) VALUES (?,?,?,?,?)
            ON CONFLICT(clinic_id) DO UPDATE SET state=excluded.state,
            reason=excluded.reason,changed_at=excluded.changed_at,changes=excluded.changes''',
            (self.clinic,state,reason,now.isoformat(),changes))
        db.execute('''INSERT INTO operational_safety_events
            (clinic_id,sequence,event,reason,changed_at) VALUES (?,?,?,?,?)''',
            (self.clinic,changes,state,reason,now.isoformat()))
        if state == 'paused':
            IncidentInbox._opened(db,self.clinic,changes,reason,now.isoformat())
            # Every leased message handoff may have been sent already; never
            # silently retry it after a clinic pause. Same SQLite transaction.
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cascade_outbox'").fetchone():
                db.execute('''UPDATE cascade_outbox SET status='review_required',
                    claim_token=NULL,lease_until=NULL,next_attempt_at=NULL,updated_at=?
                    WHERE clinic_id=? AND status='leased' ''',
                    (now.isoformat(),self.clinic))
        elif previous.state == 'paused':
            IncidentInbox._resolved(db,self.clinic,previous.changes,now.isoformat())
        return SafetyState(state,reason,now.isoformat(),changes)

    def pause(self, *, reason, now) -> dict:
        if reason not in _REASONS:
            raise ValueError('Only non-identifying operational reason codes allowed')
        agenda=self._open()
        with agenda.lock:
            state=self._change(agenda,state='paused',reason=reason,now=now)
            return vars(state).copy()

    def resume(self, *, now, review_acknowledged: bool, calendar_refresh=None) -> dict:
        if review_acknowledged is not True:
            raise ValueError('Explicit administrator review is required')
        _ensure_aware(now)
        agenda=self._open()
        with agenda.lock:
            db=agenda.lock.db
            previous=self._read(db)
            if previous.state == 'paused':
                # An acknowledgement is NOT reconciliation. A reviewed
                # booking, advancement, cancellation or WhatsApp handoff may
                # have reached an external provider with an unknown outcome.
                # Until each durable dispute is explicitly resolved, a resume
                # could permit conflicting new work. Query only this tenant
                # and refuse without exposing case or patient identifiers.
                for table in ('booking_bridge','advance_bridge',
                              'cancel_bridge','cascade_outbox'):
                    exists=db.execute('''SELECT 1 FROM sqlite_master WHERE
                        type='table' AND name=?''',(table,)).fetchone()
                    if exists and db.execute(
                            'SELECT 1 FROM '+table+
                            " WHERE clinic_id=? AND status='review_required' LIMIT 1",
                            (self.clinic,)).fetchone():
                        raise OperationsPaused(
                            'Unresolved operational dispute; manual reconciliation required')
            # Conservative upgrade safeguard: older databases might already
            # contain Google blockers but lack the new registration table.
            # Explicitly configured empty calendars still require startup
            # registration via SchedulingService.
            legacy_google = any(k.startswith('google:')
                                for k in agenda.external_blockers)
            if legacy_google and not self._requires_calendar(db,self.clinic):
                db.execute('''INSERT OR IGNORE INTO operational_calendar_policy
                    (clinic_id,revalidate_on_resume) VALUES (?,1)''' ,(self.clinic,))
            if previous.state == 'paused' and self._requires_calendar(db,self.clinic):
                # Arbitrary callbacks are not proof. Configuration is durable.
                from .google_gate import GoogleReadOnlyRefresh, RefreshSummary
                if not isinstance(calendar_refresh,GoogleReadOnlyRefresh):
                    raise OperationsPaused('Configured Google calendar revalidation required')
                try:
                    summary=calendar_refresh.for_resume(
                        agenda,now,paused_since=datetime.fromisoformat(previous.since))
                except Exception:
                    # Credentials, URLs and patient data must not leak in errors.
                    raise OperationsPaused('Fresh full calendar revalidation failed') from None
                if (not isinstance(summary,RefreshSummary) or
                        summary.calendars_checked != len(calendar_refresh.scopes) or
                        len(summary.fingerprints) != len(calendar_refresh.scopes)):
                    raise OperationsPaused('Incomplete calendar revalidation')
            if inspect_agenda(agenda)['issues']:
                raise OperationsPaused('Unresolved local integrity problems')
            state=self._change(agenda,state='running',reason='review_completed',now=now)
            return {**vars(state),'calendar_revalidation_required':
                    self._requires_calendar(db,self.clinic)}

    def held_handoffs(self, *, limit=30) -> dict:
        """Administrative review list, no patient contact details or messages."""
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('Invalid review limit')
        agenda=self._open()
        with agenda.lock:
            db=agenda.lock.db
            self._bootstrap(db)
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cascade_outbox'").fetchone():
                return {'handoffs': [], 'count': 0, 'demo_only': True, 'messages_sent': 0}
            count=db.execute('''SELECT COUNT(*) FROM cascade_outbox
                WHERE clinic_id=? AND status='review_required' ''',(self.clinic,)).fetchone()[0]
            rows=db.execute('''SELECT offer_id,attempts,updated_at FROM cascade_outbox
                WHERE clinic_id=? AND status='review_required'
                ORDER BY updated_at,offer_id LIMIT ?''',(self.clinic,limit)).fetchall()
            return {'handoffs':[dict(offer_id=i,attempts=a,held_since=stamp)
                                for i,a,stamp in rows],
                    'count':count,'demo_only':True,'messages_sent':0}

    def discard_held_handoff(self, offer_id, *, review_acknowledged, now) -> dict:
        """Manually retire an uncertain handoff; never infer non-delivery."""
        if review_acknowledged is not True or not isinstance(offer_id,str) or not offer_id or len(offer_id)>128:
            raise ValueError('Administrator acknowledgement and offer reference required')
        _ensure_aware(now)
        agenda=self._open()
        with agenda.lock:
            db=agenda.lock.db
            self._bootstrap(db)
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cascade_outbox'").fetchone():
                raise LookupError('No held handoff exists')
            row=db.execute('''SELECT status FROM cascade_outbox WHERE clinic_id=? AND offer_id=?''',
                           (self.clinic,offer_id)).fetchone()
            if row is None or row[0] not in ('review_required','discarded_after_pause'):
                raise LookupError('Held handoff not available for review')
            if row[0]=='review_required':
                db.execute('''UPDATE cascade_outbox SET status='discarded_after_pause',
                    claim_token=NULL,lease_until=NULL,next_attempt_at=NULL,updated_at=?
                    WHERE clinic_id=? AND offer_id=? AND status='review_required' ''',
                    (now.isoformat(),self.clinic,offer_id))
            return {'status':'discarded_after_pause','offer_id':offer_id,
                    'was_sent_externally':'unknown','retry_scheduled':False,
                    'messages_sent':0,'demo_only':True}

    def guard(self, *, now, check_integrity=True) -> None:
        """Inspect before service work, commit trip, then raise OUTSIDE lock.

        This prevents rolling back the trip with the rejected operation. A
        service-level guard alone cannot guarantee atomicity with external APIs.
        """
        _ensure_aware(now)
        agenda=self._open()
        with agenda.lock:
            state=self._read(agenda.lock.db)
            if state.state == 'paused':
                blocked=True
            elif check_integrity and inspect_agenda(agenda)['issues']:
                self._change(agenda,state='paused',reason='integrity_issue',now=now)
                blocked=True
            else:
                blocked=False
        if blocked:
            raise OperationsPaused('Clinic scheduling paused; administrator review required')


def assert_running_in_transaction(agenda: DurableAgenda) -> None:
    """Second guard for callers ALREADY holding agenda.lock."""
    safety=OperationalSafety(agenda.lock.path,agenda.lock.clinic_id)
    if safety._read(agenda.lock.db).state == 'paused':
        raise OperationsPaused('Clinic scheduling paused; administrator review required')
