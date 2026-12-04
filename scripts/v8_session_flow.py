"""Pure V8 session transitions; provider grants and network effects stay separate.

The patient offers expire in five minutes. A confirmed request has a distinct
professional deadline, bounded by the immutable intake deadline and the exact
appointment. No old offer, professional decision or booking is manufactured.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import re


PHASES = frozenset({'NEEDS_OFFER', 'OFFERED', 'SELECTED', 'AWAITING_PROFESSIONAL',
                    'APPROVED', 'NEEDS_REOFFER', 'BOOKING', 'BOOKED', 'HOLD', 'EXPIRED'})
_DIGEST = re.compile(r'[0-9a-f]{64}\Z')
_ID = re.compile(r'[A-Za-z0-9_.:-]{1,128}\Z')
_SOLO_PATIENT = '5511995814886'
MINIMUM_NOTICE = timedelta(minutes=5)


def instant(value):
    stamp = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError('An aware timestamp is required')
    return stamp.astimezone(timezone.utc)


def _digest(value):
    return type(value) is str and _DIGEST.fullmatch(value) is not None


def multi_patient():
    return os.environ.get('NEXUS_V8_MULTI_PATIENT') == 'YES'


def _solo_identity(snapshot):
    """Solo test identity, or (multi-patient mode) any well-formed patient/professional pair."""
    patient, professional = snapshot.get('patient_sender'), snapshot.get('professional_sender')
    if type(patient) is not str or type(professional) is not str:
        return False
    if multi_patient():
        return (re.fullmatch(r'[1-9][0-9]{9,14}', patient) is not None
                and re.fullmatch(r'[1-9][0-9]{9,14}', professional) is not None)
    return patient == professional == _SOLO_PATIENT


def direct_booking(snapshot):
    """Owner decision 03/12 (option A): in multi-patient mode, with a professional number that is
    not the patient's, two distinct patient taps authorize the booking; there is no professional tap."""
    return (multi_patient() and type(snapshot.get('patient_sender')) is str
            and snapshot.get('patient_sender') != snapshot.get('professional_sender'))


def direct_digest(confirmation_event_digest):
    """Derived, non-event marker that stands in the third proof slot of a direct booking."""
    return hashlib.sha256(b'v8-direct-booking\0' + confirmation_event_digest.encode()).hexdigest()


def _new_renewal_event(state, event_digest):
    return event_digest not in tuple(state.get(key) for key in (
        'selection_event_digest', 'confirmation_event_digest', 'professional_event_digest'))


def selected_option(snapshot):
    state = snapshot['state']
    options = [x for x in state.get('options', [])
               if x.get('slot_id') == state.get('selected_slot')]
    if len(options) != 1:
        raise ValueError('One exact patient-selected interval is required')
    option = options[0]
    start, end = instant(option['start']), instant(option['end'])
    if end - start != timedelta(minutes=30):
        raise ValueError('Only the authorized thirty-minute solo test is supported')
    return option


def _live(snapshot, now):
    if (snapshot.get('phase') not in PHASES or type(snapshot.get('generation')) is not int
            or snapshot['generation'] < 0):
        raise ValueError('Invalid session')
    beginning, deadline = instant(snapshot['confirmed_at']), instant(snapshot['expires_at'])
    return beginning <= now < deadline and deadline - beginning <= timedelta(hours=24)


def request_fingerprint(snapshot):
    """The confirmed choice and both roles; independent of an execution epoch."""
    state = snapshot['state']
    document = [snapshot['session_id'], snapshot['clinic_id'], snapshot['sender_digest'],
                snapshot['calendar_id'], snapshot['binding_hash'], snapshot['generation'],
                snapshot.get('patient_sender'), snapshot.get('professional_sender'),
                selected_option(snapshot), state.get('selection_event_digest'),
                state.get('confirmation_event_digest'), state.get('professional_event_digest'),
                state.get('professional_expires_at')]
    return hashlib.sha256(json.dumps(document, sort_keys=True,
        separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def approval_is_current(snapshot, *, now):
    try:
        now = instant(now)
        if (not _live(snapshot, now) or snapshot['phase'] not in ('APPROVED', 'BOOKING')
                or snapshot.get('self_review_approved') is not True
                or not _solo_identity(snapshot)):
            return False
        state = snapshot['state']
        proofs = [state.get(k) for k in ('selection_event_digest',
                  'confirmation_event_digest', 'professional_event_digest')]
        selected = selected_option(snapshot)
        return (all(_digest(x) for x in proofs) and len(set(proofs)) == 3
                and state.get('professional_decision') == 'APPROVE'
                and now < instant(state['professional_expires_at'])
                <= min(instant(snapshot['expires_at']), instant(selected['start']) - MINIMUM_NOTICE)
                and now + MINIMUM_NOTICE < instant(selected['start']))
    except (ValueError, TypeError, KeyError):
        return False


def booking_authority(current, expected, request, *, now):
    """Fresh persisted request plus the one global session booking claim."""
    try:
        claim = current['state']['booking']
        return (approval_is_current(current, now=now)
                and current['phase'] == 'BOOKING'
                and request_fingerprint(current) == request_fingerprint(expected)
                and claim['status'] == 'CLAIMED'
                and (claim['run_id'], current['clinic_id'], claim['operation_ref'],
                     current['state']['selected_slot'])
                == (request.run_id, request.clinic_id, request.operation_ref, request.slot_id))
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


def _result(snapshot, phase, state, *, generation=None):
    return {'phase': phase, 'generation': snapshot['generation'] if generation is None else generation,
            'state': state}


def time_transition(snapshot, *, now):
    now = instant(now)
    phase, state = snapshot['phase'], deepcopy(snapshot['state'])
    if phase in ('BOOKING', 'BOOKED', 'HOLD', 'EXPIRED'):
        return None
    if not _live(snapshot, now):
        state['reason'] = 'INTAKE_EXPIRED'
        return _result(snapshot, 'EXPIRED', state)
    if phase in ('OFFERED', 'SELECTED') and now >= instant(state['offer_expires_at']):
        state['reason'] = 'OFFER_EXPIRED'
        return _result(snapshot, 'NEEDS_REOFFER', state)
    if (phase in ('AWAITING_PROFESSIONAL', 'APPROVED')
            and now >= instant(state['professional_expires_at'])):
        state['reason'] = 'REVIEW_EXPIRED'
        return _result(snapshot, 'NEEDS_REOFFER', state)
    return None


def offer_transition(snapshot, slots, *, checked_at, now):
    """Accept only newly read candidates supplied by the trusted calendar adapter."""
    now, checked_at = instant(now), instant(checked_at)
    if (not _live(snapshot, now) or not _solo_identity(snapshot) or snapshot['phase'] != 'NEEDS_OFFER'
            or snapshot['state'].get('booking') is not None
            or not checked_at <= now <= checked_at + timedelta(seconds=30)
            or type(slots) is not list or not 1 <= len(slots) <= 3):
        raise PermissionError('A current unbooked request and fresh availability are required')
    options = []
    for slot in slots:
        if type(slot) is not dict or set(slot) != {'slot_id', 'start', 'end'}:
            raise ValueError('Canonical test interval required')
        if not isinstance(slot['slot_id'], str) or not _ID.fullmatch(slot['slot_id']):
            raise ValueError('Invalid interval identity')
        start, end = instant(slot['start']), instant(slot['end'])
        if (not now + MINIMUM_NOTICE < start < end <= now + timedelta(days=2)
                or end - start != timedelta(minutes=30) or start.second or start.microsecond):
            raise ValueError('Invalid current test interval')
        options.append({'slot_id': slot['slot_id'], 'start': start.isoformat(), 'end': end.isoformat()})
    if (len({s['slot_id'] for s in options}) != len(options)
            or len({s['start'] for s in options}) != len(options)):
        raise ValueError('Distinct intervals required')
    options.sort(key=lambda item: item['start'])
    state = deepcopy(snapshot['state'])
    for key in ('selection_event_digest', 'confirmation_event_digest', 'professional_event_digest',
                'professional_decision', 'professional_expires_at', 'selected_slot', 'reason'):
        # These keys belong to the durable state's schema. A new generation
        # clears prior proofs without deleting the required nullable fields.
        state[key] = None
    state.pop('waitlist_change_id',None)
    state.pop('calendar_recovery_pending', None)
    state.pop('offer_after_calendar_recovery', None)
    state.update(options=options, offer_expires_at=min(now + timedelta(minutes=5),
        instant(snapshot['expires_at'])).isoformat(), availability_checked_at=checked_at.isoformat())
    return _result(snapshot, 'OFFERED', state, generation=snapshot['generation'] + 1)


def action_transition(snapshot, *, role, action, event_digest, choice=None,
                      occurred_at, now):
    """Called only after independently verifying Meta signature and scoped token.

    Authentication is not replaced by this reducer. The caller must compare the
    persisted prompt to a freshly rendered current prompt before calling here.
    """
    now, occurred_at = instant(now), instant(occurred_at)
    if (not _live(snapshot, now) or not _solo_identity(snapshot) or not _digest(event_digest)
            or occurred_at > now + timedelta(seconds=30)
            or occurred_at <= now - timedelta(hours=24)
            or snapshot['state'].get('booking') is not None):
        raise PermissionError('Current unbooked session and authenticated event required')
    state, phase = deepcopy(snapshot['state']), snapshot['phase']
    previous = state.get('last_user_at')
    state['last_user_at'] = max(occurred_at, instant(previous) if previous else occurred_at).isoformat()
    if role == 'PATIENT' and action == 'RENEW' and phase == 'NEEDS_REOFFER':
        if not _new_renewal_event(state, event_digest):
            raise PermissionError('A new authenticated renewal event is required')
        state['renewal_event_digest'] = event_digest
        return _result(snapshot, 'NEEDS_OFFER', state)
    if role == 'PATIENT' and action == 'SELECT' and phase == 'OFFERED':
        if now >= instant(state['offer_expires_at']):
            raise PermissionError('The offer expired; a new choice is required')
        matches = [s for s in state['options'] if s['slot_id'] == choice]
        if len(matches) != 1 or now + MINIMUM_NOTICE >= instant(matches[0]['start']):
            raise PermissionError('Current offered interval required')
        state.update(selected_slot=choice, selection_event_digest=event_digest)
        return _result(snapshot, 'SELECTED', state)
    if role == 'PATIENT' and action == 'CONFIRM' and phase == 'SELECTED':
        option = selected_option(snapshot)
        if (now >= instant(state['offer_expires_at'])
                or event_digest == state.get('selection_event_digest')):
            raise PermissionError('A distinct, timely second patient action is required')
        deadline = min(instant(snapshot['expires_at']), instant(option['start']) - MINIMUM_NOTICE)
        if now >= deadline:
            raise PermissionError('The professional review window has ended')
        state.update(confirmation_event_digest=event_digest,
                     professional_expires_at=deadline.isoformat())
        if direct_booking(snapshot):
            state.update(professional_event_digest=direct_digest(event_digest), professional_decision='APPROVE')
            return _result(snapshot, 'APPROVED', state)
        return _result(snapshot, 'AWAITING_PROFESSIONAL', state)
    if (role == 'PATIENT' and action == 'CHANGE' and phase == 'SELECTED'
            or role == 'PROFESSIONAL_TEST' and action == 'CHANGE' and phase == 'AWAITING_PROFESSIONAL'):
        if (not _new_renewal_event(state, event_digest)
                or role == 'PATIENT' and now >= instant(state['offer_expires_at'])):
            raise PermissionError('A distinct, timely request for another time is required')
        if role == 'PROFESSIONAL_TEST' and (
                snapshot.get('self_review_approved') is not True
                or now >= instant(state['professional_expires_at'])):
            raise PermissionError('Current explicitly approved professional-test role required')
        state.update(renewal_event_digest=event_digest, reason='NEW_TIME_REQUESTED')
        return _result(snapshot, 'NEEDS_OFFER', state)
    if role == 'PROFESSIONAL_TEST' and action == 'APPROVE' and phase == 'AWAITING_PROFESSIONAL':
        if (snapshot.get('self_review_approved') is not True
                or now >= instant(state['professional_expires_at'])
                or event_digest in (state.get('selection_event_digest'), state.get('confirmation_event_digest'))):
            raise PermissionError('Distinct professional-test acceptance is required')
        state.update(professional_event_digest=event_digest, professional_decision='APPROVE')
        return _result(snapshot, 'APPROVED', state)
    raise PermissionError('The action is not valid for this role and current phase')
