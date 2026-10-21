"""Privacy-preserving consistency inspection for the LOCAL NEXUS pilot.

This is a read-only diagnostic, NOT a clinical validation, billing audit, or
Google Calendar guarantee. No patient IDs, names, diagnosis or dates are returned.
The caller must authenticate as an operator/admin and must not expose results
on a public endpoint.
"""
from __future__ import annotations

from collections import Counter
from datetime import timedelta

from .durable_agenda import DurableAgenda
from .rules import _overlap


class LocalIntegrityError(RuntimeError):
    """Local scheduling state needs an operator review before confirmation."""


def inspect_agenda(agenda: DurableAgenda) -> dict:
    """Inspect a single clinic atomically and report aggregate issue codes."""
    if not isinstance(agenda, DurableAgenda):
        raise TypeError('Durable local agenda required')
    with agenda.lock:
        errors = Counter()
        active = [b for b in agenda.bookings.values() if b.status != 'cancelled']
        patient_counts = Counter(b.patient_token for b in active)
        errors['duplicate_active_patient'] += sum(x-1 for x in patient_counts.values() if x > 1)
        slot_counts = Counter(b.slot_id for b in active)
        errors['duplicate_active_slot'] += sum(x-1 for x in slot_counts.values() if x > 1)
        appointments = []
        for booking in active:
            profile = agenda.patients.get(booking.patient_token)
            slot = agenda.slots.get(booking.slot_id)
            service = agenda.services.get(booking.service_id)
            if profile is None or slot is None or service is None:
                errors['broken_booking_reference'] += 1
                continue
            if (profile.service_id != booking.service_id or
                    slot.service_id != booking.service_id or
                    slot.professional_id not in agenda.practitioners):
                errors['booking_service_mismatch'] += 1
                continue
            if slot.status != 'available':
                errors['booked_slot_now_blocked'] += 1
            if not service.required_resources.issubset(slot.resource_ids):
                errors['booking_resources_missing'] += 1
            if slot.start + timedelta(minutes=service.duration_minutes + service.buffer_after_minutes) > slot.end:
                errors['booking_slot_too_short'] += 1
            appointments.append(agenda._as_appointment(booking))
        # Quadratic only in active bookings, run explicitly by operator rather
        # than on every user click. Detect shared professional/resource overlap.
        for i, a in enumerate(appointments):
            for b in appointments[i+1:]:
                if not _overlap(a.start-timedelta(minutes=a.buffer_before_minutes),
                                a.end+timedelta(minutes=a.buffer_after_minutes),
                                b.start-timedelta(minutes=b.buffer_before_minutes),
                                b.end+timedelta(minutes=b.buffer_after_minutes)):
                    continue
                if a.professional_id == b.professional_id:
                    errors['professional_overlap'] += 1
                if a.unit_id == b.unit_id and a.resource_ids.intersection(b.resource_ids):
                    errors['resource_overlap'] += 1
        # Um bloqueio externo pode surgir APÓS uma marcação local (ex.:
        # edição no Google por terceiro). Não tratar a colisão como vaga livre.
        # Também sinaliza eventos espelhados sem vínculo verificado; resolver
        # reconciliação antes de ligar escrita real no calendário.
        for local in appointments:
            for external in agenda.external_blockers.values():
                if external.status == 'cancelled':
                    continue
                if not _overlap(
                    local.start-timedelta(minutes=local.buffer_before_minutes),
                    local.end+timedelta(minutes=local.buffer_after_minutes),
                    external.start-timedelta(minutes=external.buffer_before_minutes),
                    external.end+timedelta(minutes=external.buffer_after_minutes)):
                    continue
                if local.professional_id == external.professional_id:
                    errors['external_professional_overlap'] += 1
                if (local.unit_id == external.unit_id and
                        local.resource_ids.intersection(external.resource_ids)):
                    errors['external_resource_overlap'] += 1
        db = agenda.lock.db
        has_cascade = db.execute('''SELECT 1 FROM sqlite_master
            WHERE type='table' AND name='cascade_jobs' ''').fetchone() is not None
        jobs_count=0
        if has_cascade:
            jobs=db.execute('''SELECT slot_id,status,offer_id FROM cascade_jobs
                WHERE clinic_id=?''',(agenda.lock.clinic_id,)).fetchall()
            jobs_count=len(jobs)
            for slot_id, status, offer_id in jobs:
                if slot_id not in agenda.slots:
                    errors['cascade_vacancy_missing'] += 1
                if status == 'prepared':
                    offer=agenda.offers.get(offer_id)
                    if offer is None or offer.status not in ('pending','awaiting_external') or slot_id not in offer.option_ids:
                        errors['cascade_pending_offer_invalid'] += 1
        # Internal provisional holds are never cleared by external refresh.
        # They must correspond to a pending or disputed staged request.
        has_bridge = db.execute('''SELECT 1 FROM sqlite_master WHERE
            type='table' AND name='booking_bridge' ''').fetchone() is not None
        bridge_rows = []
        if has_bridge:
            bridge_rows = db.execute('''SELECT request_id,offer_id,patient_token,
                slot_id,status FROM booking_bridge WHERE clinic_id=?''',
                (agenda.lock.clinic_id,)).fetchall()
        has_advance = db.execute("""SELECT 1 FROM sqlite_master WHERE
            type='table' AND name='advance_bridge' """).fetchone() is not None
        advance_rows=[]
        if has_advance:
            advance_rows=db.execute("""SELECT request_id,offer_id,booking_id,patient_token,
                from_slot,to_slot,status FROM advance_bridge WHERE clinic_id=?""",
                (agenda.lock.clinic_id,)).fetchall()
        import hashlib
        held_ids = set()
        for request_id,offer_id,patient_token,slot_id,status in bridge_rows:
            expected='bridge-'+hashlib.sha256((agenda.lock.clinic_id+'\0'+request_id).encode()).hexdigest()[:48]
            if status in ('pending_external','review_required'):
                held_ids.add(expected)
                hold=agenda.internal_holds.get(expected)
                slot=agenda.slots.get(slot_id)
                if (hold is None or slot is None or hold.patient_token!=patient_token or
                    hold.professional_id!=slot.professional_id or hold.unit_id!=slot.unit_id):
                    errors['bridge_pending_hold_missing_or_changed'] += 1
                if status == 'pending_external':
                    offer=agenda.offers.get(offer_id)
                    if offer is None or offer.status!='awaiting_external':
                        errors['bridge_pending_offer_invalid'] += 1
            elif expected in agenda.internal_holds:
                errors['bridge_committed_hold_not_released'] += 1
        for request_id,offer_id,booking_id,patient_token,from_slot,to_slot,status in advance_rows:
            expected='advance-'+hashlib.sha256((agenda.lock.clinic_id+'\0'+request_id).encode()).hexdigest()[:48]
            if status in ('pending_external','review_required'):
                held_ids.add(expected)
                hold=agenda.internal_holds.get(expected)
                slot=agenda.slots.get(to_slot)
                booking=agenda.bookings.get(booking_id)
                if (hold is None or slot is None or booking is None or
                    hold.patient_token!=patient_token or booking.patient_token!=patient_token or
                    booking.slot_id!=from_slot or hold.start!=slot.start or
                    hold.professional_id!=slot.professional_id or hold.unit_id!=slot.unit_id):
                    errors['advance_pending_hold_missing_or_changed'] += 1
                if status == 'pending_external':
                    offer=agenda.offers.get(offer_id)
                    if (offer is None or offer.status!='awaiting_external' or
                        offer.original_booking_id!=booking_id):
                        errors['advance_pending_offer_invalid'] += 1
            elif expected in agenda.internal_holds:
                errors['advance_committed_hold_not_released'] += 1
        # Protected cancellations must keep the original booking occupied
        # until the external cancellation and local journal both commit.
        has_cancellation = db.execute("""SELECT 1 FROM sqlite_master WHERE
            type='table' AND name='cancel_bridge' """).fetchone() is not None
        cancelled_rows=[]
        if has_cancellation:
            cancelled_rows=db.execute("""SELECT booking_id,patient_token,slot_id,status
                FROM cancel_bridge WHERE clinic_id=?""",
                (agenda.lock.clinic_id,)).fetchall()
            in_progress=set()
            for booking_id,patient_token,slot_id,status in cancelled_rows:
                booking=agenda.bookings.get(booking_id)
                if status in ('pending_external','review_required'):
                    in_progress.add(booking_id)
                    if (booking is None or booking.status!='pending_cancel' or
                        booking.patient_token!=patient_token or booking.slot_id!=slot_id):
                        errors['cancel_pending_booking_missing_or_changed']+=1
                elif status=='confirmed':
                    if (booking is None or booking.status!='cancelled' or
                        booking.patient_token!=patient_token or booking.slot_id!=slot_id):
                        errors['cancel_confirmed_booking_inconsistent']+=1
            for booking in agenda.bookings.values():
                if booking.status=='pending_cancel' and booking.booking_id not in in_progress:
                    errors['cancel_pending_without_request']+=1

        for hold_id in agenda.internal_holds:
            if hold_id not in held_ids:
                errors['bridge_orphan_hold'] += 1
        holds=list(agenda.internal_holds.values())
        for idx, held in enumerate(holds):
            for active_appt in appointments:
                if (_overlap(held.start,held.end,active_appt.start,active_appt.end) and
                        held.professional_id == active_appt.professional_id):
                    errors['bridge_hold_conflicts_booking'] += 1
            for other in holds[idx+1:]:
                if (held.professional_id==other.professional_id and
                        _overlap(held.start,held.end,other.start,other.end)):
                    errors['bridge_duplicate_holds'] += 1
        has_outbox = db.execute('''SELECT 1 FROM sqlite_master
            WHERE type='table' AND name='cascade_outbox' ''').fetchone() is not None
        outbox_count=0
        if has_outbox:
            rows=db.execute('''SELECT offer_id,status,claim_token,lease_until
                FROM cascade_outbox WHERE clinic_id=?''', (agenda.lock.clinic_id,)).fetchall()
            outbox_count=len(rows)
            for offer_id, status, token, until in rows:
                if status not in ('queued','leased','handed_off','obsolete','dead_letter',
                                  'review_required','discarded_after_pause'):
                    errors['outbox_unknown_status'] += 1
                if status in ('review_required','discarded_after_pause') and (token is not None or until is not None):
                    errors['outbox_review_still_leased'] += 1
                if status == 'leased' and (not token or not until):
                    errors['outbox_lease_missing'] += 1
                if status == 'queued' and (token is not None or until is not None):
                    errors['outbox_queued_with_lease'] += 1
                if status in ('queued','leased') and offer_id not in agenda.offers:
                    errors['outbox_offer_missing'] += 1
        issues = {key: value for key, value in sorted(errors.items()) if value}
        return {
            'status': 'attention_required' if issues else 'consistent_local_state',
            'issues': issues,
            'active_bookings': len(active),
            'vacancies_tracked': jobs_count,
            'outbox_entries': outbox_count,
            'staged_requests': len(bridge_rows),
            'cancellation_requests': len(cancelled_rows),
            'scope': 'single_clinic_local_sqlite',
            'checks_external_google': False,
            'demo_only': True,
            'google_written': False,
            'messages_sent': 0,
        }
