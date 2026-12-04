"""Read-only historical proof of one completed native V8 reservation.

The original APPROVED state and execution instant come from immutable event
rows. This module does not revive an expired session, reuse its approval as
current authority, call Calendar, or modify any record. A returned origin is
only a past fact. Briefings and booking changes require their own current
authority, fresh Calendar GET and durable one-attempt journal.

The injected store is a trusted owner-connection capability. The entire proof
is read in one REPEATABLE READ, READ ONLY transaction. Disabled is the default
and performs no I/O. Failures return None without leaking private exceptions.
"""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import hmac
import json
import re

from nexus_integrado.nexus_adaptacao.calendar_write_candidate import WriteIntent
from .v6_private_pilot_config import SoloPilotConfig
from .v8_session_evidence import verify_booking_evidence
from .v8_session_flow import direct_booking, direct_digest, instant, selected_option
from .v8_session_presentation import resolve_presentation
from .v8_session_protocol import build_message, inspect_incoming, sender_digest
from .v8_session_store import (V8SessionStore, _hash, _presentations_for_messages,
                               _uncertain, _validate_binding, _validate_state)


_REF = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}\Z')
_WAMID = re.compile(r'wamid\.[A-Za-z0-9._:+/=-]{1,490}\Z')
_EVENT_COLUMNS = ('event_ref,event_kind,from_revision,to_revision,'
                  'inbox_event_digest,data_json,created_at')
_EVENT_FIELDS = ('event_ref', 'event_kind', 'from_revision', 'to_revision',
                 'inbox_event_digest', 'data', 'created_at')
_MESSAGE_FIELDS = ('message_key', 'session_revision', 'generation', 'phase',
                   'payload', 'actions', 'expires_at', 'state', 'provider_id', 'attempted_at')
_BOOKING_FIELDS = ('status', 'run_id', 'operation_ref', 'event_id', 'verified_at')
_PROOF_STEPS = (
    ('selection_event_digest', 'ACTION_SELECT', 'OFFERED', 'SELECTED'),
    ('confirmation_event_digest', 'ACTION_CONFIRM', 'SELECTED', 'AWAITING_PROFESSIONAL'),
    ('professional_event_digest', 'ACTION_APPROVE', 'AWAITING_PROFESSIONAL', 'APPROVED'),
)


def _is_direct(session):
    """Direct booking (owner option A): the professional slot holds a derived marker, not an event."""
    state = session['state']
    return (direct_booking(session) and state.get('professional_event_digest')
            == direct_digest(state['confirmation_event_digest']))


_DIRECT_STEPS = (
    ('selection_event_digest', 'ACTION_SELECT', 'OFFERED', 'SELECTED'),
    ('confirmation_event_digest', 'ACTION_CONFIRM', 'SELECTED', 'APPROVED'),
)
_EPOCH_STEPS = ('PROVISION_ATTEMPTED', 'PREPARED', 'START_ATTEMPTED',
                'RUNNING', 'EXECUTE_ATTEMPTED', 'STOP_ATTEMPTED', 'CLOSED')


@dataclass(frozen=True)
class BookingOrigin:
    """Immutable result of trusted historical verification, never send authority.

    Do not deserialize or construct this object from an inbound message. All
    dates are aware UTC datetimes; ``answers`` is an immutable key/value tuple.
    ``booked_revision`` identifies the original BOOKING_RESULT, independent of
    later status replies. No raw envelope, signature, token or credential is
    exposed. Professional and patient timestamps are independently signed facts.
    """
    origin_sha256: str
    session_id: str = field(repr=False)
    clinic_id: str = field(repr=False)
    sender_digest: str = field(repr=False)
    binding_hash: str = field(repr=False)
    professional_id: str = field(repr=False)
    unit_id: str = field(repr=False)
    calendar_id: str = field(repr=False)
    event_id: str = field(repr=False)
    booking_id: str = field(repr=False)
    run_id: str = field(repr=False)
    operation_ref: str = field(repr=False)
    slot_id: str = field(repr=False)
    generation: int
    booked_revision: int
    starts_at: datetime = field(repr=False)
    ends_at: datetime = field(repr=False)
    answers: tuple = field(repr=False)
    patient_sender: str = field(repr=False)
    professional_sender: str = field(repr=False)
    phone_id: str = field(repr=False)
    claimed_at: datetime = field(repr=False)
    verified_at: datetime = field(repr=False)
    professional_event_at: datetime = field(repr=False)
    patient_confirmation_at: datetime = field(repr=False)
    selection_event_digest: str = field(repr=False)
    confirmation_event_digest: str = field(repr=False)
    professional_event_digest: str = field(repr=False)
    patient_notice_id: str = field(repr=False)
    patient_notice_at: datetime = field(repr=False)


def _require(condition):
    if condition is not True:
        raise ValueError('Historical booking evidence unavailable')


def _events(rows):
    _require(all(len(row) == len(_EVENT_FIELDS) for row in rows))
    result = [dict(zip(_EVENT_FIELDS, row)) for row in rows]
    _require(len({row['event_ref'] for row in result}) == len(result))
    for row in result:
        _require(type(row['event_ref']) is str and _REF.fullmatch(row['event_ref']) is not None
                 and type(row['from_revision']) is int and row['from_revision'] >= 0
                 and type(row['to_revision']) is int and row['to_revision'] >= row['from_revision']
                 and type(row['data']) is dict)
        row['created_at'] = instant(row['created_at'])
    return result


def _transition(event):
    """Verify the actual immutable transition document, without inventing one."""
    data = event['data']
    _require(set(data) == {'request_sha256', 'from_phase', 'phase', 'generation', 'state'}
             and type(data['generation']) is int and data['generation'] > 0
             and event['to_revision'] == event['from_revision'] + 1)
    _validate_state(data['state'], data['phase'])
    expected = _hash(dict(revision=event['from_revision'], phase=data['phase'],
        generation=data['generation'], state=data['state'], event_kind=event['event_kind'],
        inbox=event['inbox_event_digest']))
    _require(type(data['request_sha256']) is str
             and hmac.compare_digest(expected, data['request_sha256']))
    return data


class _SameReadTransaction:
    """Reuse the outer immutable read snapshot for the existing verifier."""
    def __init__(self, cursor):
        self.cursor = cursor

    @contextmanager
    def owner_transaction(self):
        yield self.cursor


def _session(cur, session_id, digest_key):
    session = V8SessionStore._session(cur, session_id)
    _require(type(session) is dict and session['session_id'] == session_id
             and session['phase'] == 'BOOKED' and session['self_review_approved'] is True
             and type(session['generation']) is int and session['generation'] > 0
             and type(session['revision']) is int and session['revision'] >= 2
             and type(session['audio_enabled']) is bool
             and type(session['answers']) is dict and bool(session['answers'])
             and all(type(key) is str and type(value) is str
                     for key, value in session['answers'].items()))
    _validate_binding(session['binding'])
    _validate_state(session['state'], 'BOOKED')
    _require(all(session[key] == session['binding'][key] for key in session['binding'])
             and session['sender_digest'] == sender_digest(digest_key=digest_key,
                 clinic_id=session['clinic_id'], sender=session['patient_sender'])
             and instant(session['expires_at']) - instant(session['confirmed_at']) == timedelta(hours=24))
    immutable = {key: deepcopy(session[key]) for key in ('session_id', 'binding', 'answers',
        'audio_enabled', 'confirmed_at', 'expires_at', 'self_review_approved')}
    _require(type(session['binding_hash']) is str
             and hmac.compare_digest(session['binding_hash'], _hash(immutable)))
    return session


def _booking_events(cur, session, claim, now):
    cur.execute('SELECT ' + _EVENT_COLUMNS + ' FROM nexus_v7_test.v8_session_events '
        "WHERE session_id=%s AND event_kind IN ('BOOKING_CLAIMED','BOOKING_RESULT','BOOKING_RECONCILED') "
        'ORDER BY created_at,event_ref LIMIT 4', (session['session_id'],))
    events = _events(cur.fetchall())
    kinds = [event['event_kind'] for event in events]
    _require(kinds in (['BOOKING_CLAIMED','BOOKING_RESULT'],
                      ['BOOKING_CLAIMED','BOOKING_RESULT','BOOKING_RECONCILED']))
    begun, finished = events[0],events[-1]
    interim = events[1] if len(events)==3 else None
    original_claim = dict(claim, status='CLAIMED', event_id=None, verified_at=None)
    _require(begun['data'] == {'claim': original_claim}
             and begun['inbox_event_digest'] is None and finished['inbox_event_digest'] is None
             and begun['to_revision'] == begun['from_revision'] + 1
             and finished['to_revision'] == finished['from_revision'] + 1
             and finished['to_revision'] <= session['revision']
             and instant(claim['claimed_at']) <= begun['created_at']
             <= instant(claim['verified_at']) <= finished['created_at'] <= now)
    if interim is None:
        _require(finished['data']=={'claim':claim} and finished['from_revision']==begun['to_revision'])
    else:
        proof=finished['data'].get('readback')
        _require(set(finished['data'])=={'claim','readback'} and finished['data']['claim']==claim
                 and type(proof) is dict and set(proof)=={'google_event_id','intent_sha256','etag_sha256','stop_status'}
                 and proof['google_event_id']==claim['event_id']
                 and type(proof['intent_sha256']) is str and re.fullmatch(r'[0-9a-f]{64}',proof['intent_sha256']) is not None
                 and type(proof['etag_sha256']) is str and re.fullmatch(r'[0-9a-f]{64}',proof['etag_sha256']) is not None
                 and proof['stop_status']=='V7_RUN_CLOSED_CREATE_DISABLED'
                 and interim['data']=={'claim':dict(original_claim,status='UNKNOWN')}
                 and interim['inbox_event_digest'] is None
                 and interim['from_revision']==begun['to_revision']
                 and interim['to_revision']==interim['from_revision']+1
                 and interim['to_revision']<=finished['from_revision']
                 and begun['created_at']<=interim['created_at']<=instant(claim['verified_at']))
    cur.execute('SELECT ' + _EVENT_COLUMNS + ' FROM nexus_v7_test.v8_session_events '
        'WHERE session_id=%s AND to_revision=%s AND from_revision<to_revision '
        'ORDER BY created_at,event_ref LIMIT 2', (session['session_id'], begun['from_revision']))
    predecessors = _events(cur.fetchall())
    _require(len(predecessors) == 1)
    predecessor = predecessors[0]
    data = _transition(predecessor)
    _require(data['phase'] == 'APPROVED' and data['generation'] == claim['generation']
             and data['state']['booking'] is None
             and predecessor['created_at'] <= instant(claim['claimed_at']))
    historical = deepcopy(session)
    # The current row's last-update timestamp is not the historical approval
    # time. Do not relabel it or fabricate an earlier value for the verifier.
    historical.pop('updated_at', None)
    historical.update(phase='APPROVED', revision=predecessor['to_revision'],
                      generation=data['generation'], state=deepcopy(data['state']))
    historical['last_user_at'] = historical['state'].get('last_user_at')
    proof = _hash(dict(binding_hash=historical['binding_hash'],
        generation=historical['generation'], state=historical['state']))
    _require(type(claim['approval_sha256']) is str
             and hmac.compare_digest(proof, claim['approval_sha256']))
    for key in ('options', 'offer_expires_at', 'selected_slot', 'selection_event_digest',
                'confirmation_event_digest', 'professional_event_digest',
                'professional_expires_at', 'professional_decision'):
        _require(session['state'].get(key) == historical['state'].get(key))
    return historical, begun, finished, interim


def _epoch(cur, historical, claim, begun, finished, now, interim=None):
    slot = selected_option(historical)
    state = historical['state']
    identity = _hash([historical['session_id'], historical['binding_hash'], historical['generation'],
        slot, state['selection_event_digest'], state['confirmation_event_digest'], state['professional_event_digest']])
    epoch_id = 'v8epoch-' + identity[:32]
    _require(claim['run_id'] == 'nia-v6-v7-epoch-' + identity[:24]
             and claim['operation_ref'] == 'v8book-' + identity[:32]
             and begun['event_ref'] == _hash([epoch_id, 'booking_claim'])
             and finished['event_ref'] == _hash([epoch_id, 'booking_reconciled' if interim is not None else 'booking_verified']))
    if interim is not None:
        _require(interim['event_ref']==_hash([epoch_id,'booking_unknown']))
    cur.execute('SELECT epoch_id,purpose,phase,config_json,policy_revision,outcome_json,created_at,updated_at '
        'FROM nexus_v7_test.v8_session_epochs WHERE session_id=%s ORDER BY created_at,epoch_id LIMIT 129',
        (historical['session_id'],))
    rows = cur.fetchall()
    _require(1 <= len(rows) <= 128 and all(len(row) == 8 for row in rows)
             and len({row[0] for row in rows}) == len(rows)
             and all(row[2] == 'CLOSED' and not _uncertain(row[5]) for row in rows))
    booking = [row for row in rows if row[1] == 'BOOKING']
    _require(len(booking) == 1)
    row = booking[0]
    _, _, _, config, policy_revision, outcome, created_at, updated_at = row
    base_fields = {'run_id', 'operation_ref', 'legacy_config', 'session_binding_hash', 'selected_slot'}
    expected_event = WriteIntent(historical['clinic_id'], historical['calendar_id'], historical['professional_id'],
        historical['unit_id'], claim['run_id']+':'+claim['operation_ref'], claim['operation_ref'],
        'create', instant(slot['start']), instant(slot['end'])).event_id
    _require(row[0] == epoch_id and type(config) is dict
        and set(config) in (base_fields, base_fields | {'google_event_id'})
        and config.get('google_event_id',expected_event) == expected_event
        and (interim is None or config.get('google_event_id')==expected_event)
        and config['run_id'] == claim['run_id'] and config['operation_ref'] == claim['operation_ref']
        and config['session_binding_hash'] == historical['binding_hash'] and config['selected_slot'] == slot
        and type(policy_revision) is int and policy_revision > 0 and outcome == 'CONFIRMED'
        and instant(created_at) <= instant(claim['claimed_at'])
        and finished['created_at'] <= instant(updated_at) <= now)
    cur.execute('SELECT ' + _EVENT_COLUMNS + ' FROM nexus_v7_test.v8_session_events '
        "WHERE session_id=%s AND event_kind IN ('EPOCH_CLAIMED','EPOCH_RECORDED') "
        "AND data_json->>'epoch_id'=%s ORDER BY created_at,event_ref LIMIT 9",
        (historical['session_id'], epoch_id))
    events = _events(cur.fetchall())
    _require(len(events) == 8)
    origin = events[0]
    _require(origin['event_kind'] == 'EPOCH_CLAIMED'
             and origin['event_ref'] == 'epoch-claim:' + epoch_id
             and origin['inbox_event_digest'] is None
             and origin['from_revision'] == origin['to_revision'] == begun['from_revision']
             and origin['data'] == dict(epoch_id=epoch_id, purpose='BOOKING', config=config)
             and instant(created_at) <= origin['created_at'] <= instant(claim['claimed_at']))
    previous_phase, previous_at = 'CLAIMED', begun['created_at']
    execution_at = None
    steps = _EPOCH_STEPS if interim is None else _EPOCH_STEPS[:-1]+('HOLD',)
    for event, phase in zip(events[1:], steps):
        revision = None if phase == 'PROVISION_ATTEMPTED' else policy_revision
        final_outcome = 'CONFIRMED' if phase == 'CLOSED' else ('PENDING_RECONCILIATION' if phase=='HOLD' else None)
        wanted = dict(epoch_id=epoch_id, from_phase=previous_phase, phase=phase,
                      policy_revision=revision, outcome=final_outcome)
        terminal = finished if interim is None else interim
        expected_revision = terminal['to_revision'] if phase in ('STOP_ATTEMPTED', 'CLOSED','HOLD') else begun['to_revision']
        _require(event['event_kind'] == 'EPOCH_RECORDED' and event['data'] == wanted
                 and event['event_ref'] == 'epoch-result:' + _hash(dict(epoch_id=epoch_id,
                     phase=phase, policy_revision=revision, outcome=final_outcome))
                 and event['inbox_event_digest'] is None
                 and event['from_revision'] == event['to_revision'] == expected_revision
                 and previous_at <= event['created_at'] <= now)
        if phase == 'EXECUTE_ATTEMPTED':
            execution_at = event['created_at']
            _require(execution_at <= instant(claim['verified_at']))
        if phase == 'STOP_ATTEMPTED':
            _require(terminal['created_at'] <= event['created_at'])
        previous_phase, previous_at = phase, event['created_at']
    if interim is None:
        _require(instant(updated_at) <= events[-1]['created_at'])
    else:
        _require(events[-1]['created_at']<=instant(claim['verified_at']))
        cur.execute('SELECT '+_EVENT_COLUMNS+' FROM nexus_v7_test.v8_session_events '
                    "WHERE session_id=%s AND event_kind='EPOCH_RECONCILED' AND data_json->>'epoch_id'=%s",
                    (historical['session_id'],epoch_id))
        reconciled=_events(cur.fetchall())
        _require(len(reconciled)==1)
        event=reconciled[0]
        proof=finished['data']['readback']
        intent=WriteIntent(historical['clinic_id'],historical['calendar_id'],historical['professional_id'],
            historical['unit_id'],claim['run_id']+':'+claim['operation_ref'],claim['operation_ref'],
            'create',instant(slot['start']),instant(slot['end']))
        _require(proof['intent_sha256']==intent.fingerprint
                 and event['event_ref']==_hash([epoch_id,'epoch_reconciled'])
                 and event['data']==dict(epoch_id=epoch_id,from_phase='HOLD',phase='CLOSED',
                                         prior_outcome='PENDING_RECONCILIATION',readback=proof)
                 and event['inbox_event_digest'] is None
                 and event['from_revision']==event['to_revision']==finished['to_revision']
                 and finished['created_at']<=instant(updated_at)<=event['created_at']<=now)
    # Parse only the original stored configuration at the real EXECUTE event.
    # This is a historical check; it does not construct a runtime or grant.
    config_value = SoloPilotConfig.parse(json.dumps(config['legacy_config']), now=execution_at)
    _require((config_value.run_id, config_value.offer_ref, config_value.recipient,
              config_value.slot_id, config_value.start, config_value.end)
             == (claim['run_id'], epoch_id, historical['patient_sender'], slot['slot_id'],
                 instant(slot['start']), instant(slot['end']))
             and not config_value.additional_slots
             and config_value.opens_at <= instant(claim['claimed_at']))
    return slot, epoch_id, execution_at


def _action_history(cur, historical, claim, *, app_secret, digest_key, execution_at):
    state = historical['state']
    direct = _is_direct(historical)
    steps = _DIRECT_STEPS if direct else _PROOF_STEPS
    n = len(steps)
    digests = [state[field] for field, *_ in steps]
    cur.execute('SELECT ' + _EVENT_COLUMNS + ' FROM nexus_v7_test.v8_session_events '
        'WHERE session_id=%s AND inbox_event_digest=ANY(%s) ORDER BY to_revision,event_ref',
        (historical['session_id'], digests))
    rows = _events(cur.fetchall())
    _require(len(rows) == n and [row['inbox_event_digest'] for row in rows] == digests)
    previous_revision, previous_at = -1, instant(historical['confirmed_at'])
    for event, (field_name, event_kind, before, after) in zip(rows, steps):
        data = _transition(event)
        _require(event['event_kind'] == event_kind and data['from_phase'] == before
                 and data['phase'] == after and data['generation'] == historical['generation']
                 and data['state'][field_name] == state[field_name]
                 and previous_revision <= event['from_revision']
                 and event['to_revision'] <= historical['revision']
                 and previous_at <= event['created_at'] <= instant(claim['claimed_at'])
                 and event['created_at'] < instant(state['professional_expires_at'])
                 and event['created_at'] + timedelta(minutes=5) < instant(selected_option(historical)['start']))
        if field_name != 'professional_event_digest':
            _require(event['created_at'] < instant(state['offer_expires_at'])
                     and (data['state']['professional_event_digest'] == state['professional_event_digest']
                          if direct and field_name == 'confirmation_event_digest'
                          else data['state']['professional_event_digest'] is None))
        if field_name == 'selection_event_digest':
            _require(data['state']['confirmation_event_digest'] is None
                     and data['state']['professional_expires_at'] is None)
        for key in ('options', 'offer_expires_at', 'selected_slot', 'selection_event_digest'):
            _require(data['state'][key] == state[key])
        if field_name != 'selection_event_digest':
            _require(data['state']['confirmation_event_digest'] == state['confirmation_event_digest']
                     and data['state']['professional_expires_at'] == state['professional_expires_at'])
        previous_revision, previous_at = event['to_revision'], event['created_at']
    _require(verify_booking_evidence(_SameReadTransaction(cur), historical,
        app_secret=app_secret, digest_key=digest_key, now=execution_at) is True)
    cur.execute('SELECT event_digest,raw,signature FROM nexus_v7_test.v8_session_inbox '
        'WHERE session_id=%s AND event_digest=ANY(%s)', (historical['session_id'], digests))
    inbox = cur.fetchall()
    _require(len(inbox) == n and len({row[0] for row in inbox}) == n)
    times = {}
    for digest, raw, signature in inbox:
        sender = historical['professional_sender'] if digest == state['professional_event_digest'] else historical['patient_sender']
        event = inspect_incoming(bytes(raw), signature, app_secret=app_secret, digest_key=digest_key,
            clinic_id=historical['clinic_id'], phone_id=historical['phone_id'], sender=sender, now=execution_at)
        _require(event['event_digest'] == digest and digest in digests and event['kind'] == 'ACTION')
        times[digest] = instant(event['timestamp'])
    if direct:
        # No professional action exists; the derived marker carries the patient's confirmation instant.
        times[state['professional_event_digest']] = times[state['confirmation_event_digest']]
    return times


def _notice(cur, session, finished, claim, *, digest_key, now):
    semantic = build_message(session, 'confirmed', digest_key, session['patient_sender'])
    cur.execute('SELECT message_key,session_revision,generation,phase,payload_json,actions_json,'
        'expires_at,state,provider_id,attempted_at FROM nexus_v7_test.v8_session_outbox '
        'WHERE session_id=%s AND message_key=ANY(%s)', (session['session_id'], [semantic['message_key']]))
    rows = cur.fetchall()
    _require(len(rows) == 1 and len(rows[0]) == len(_MESSAGE_FIELDS))
    receipt = dict(zip(_MESSAGE_FIELDS, rows[0]))
    _presentations_for_messages(cur, session['session_id'], [receipt])
    presentation = resolve_presentation(receipt, session_id=session['session_id'], digest_key=digest_key)
    planned = build_message(session, 'confirmed', digest_key, session['patient_sender'], presentation=presentation)
    _require(receipt['state'] == 'ACCEPTED' and type(receipt['provider_id']) is str
             and _WAMID.fullmatch(receipt['provider_id']) is not None
             and type(receipt['session_revision']) is int
             and finished['to_revision'] <= receipt['session_revision'] <= session['revision']
             and receipt['generation'] == session['generation'] and receipt['phase'] == 'BOOKED'
             and all(receipt[key] == planned[key] for key in ('message_key', 'payload', 'actions', 'expires_at'))
             and instant(claim['verified_at']) <= instant(receipt['attempted_at']) <= now)
    return receipt


def load_booking_origin(store, session_id, *, app_secret, digest_key, now, enabled=False):
    """Return a verified historical origin or None; never authorize a new effect.

    Closed or expired original grants are expected. The proof is checked at
    the recorded execution instant, whereas ``now`` only bounds persisted facts
    against the present. No timestamp, snapshot, receipt or row is rewritten.
    """
    if enabled is not True:
        return None
    try:
        _require(type(session_id) is str and _REF.fullmatch(session_id) is not None
                 and type(app_secret) is bytes and len(app_secret) >= 32
                 and type(digest_key) is bytes and 32 <= len(digest_key) <= 8192)
        now = instant(now)
        with store.owner_transaction() as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            session = _session(cur, session_id, digest_key)
            claim = V8SessionStore._booking(cur, session_id)
            _require(type(claim) is dict and claim['status'] == 'CONFIRMED'
                     and claim['generation'] == session['generation']
                     and session['state']['booking'] == {key: claim[key] for key in _BOOKING_FIELDS})
            historical, begun, finished, interim = _booking_events(cur, session, claim, now)
            slot, epoch_id, execution_at = _epoch(cur, historical, claim, begun, finished, now, interim)
            proof_times = _action_history(cur, historical, claim, app_secret=app_secret,
                digest_key=digest_key, execution_at=execution_at)
            intent = WriteIntent(session['clinic_id'], session['calendar_id'], session['professional_id'],
                session['unit_id'], claim['run_id'] + ':' + claim['operation_ref'], claim['operation_ref'],
                'create', instant(slot['start']), instant(slot['end']))
            _require(claim['event_id'] == intent.event_id)
            notice = _notice(cur, session, finished, claim, digest_key=digest_key, now=now)
            state = historical['state']
            document = dict(domain='nexus-v8-completed-booking-origin-v1', session_id=session_id,
                binding_hash=session['binding_hash'], generation=claim['generation'], claim=claim,
                booked_revision=finished['to_revision'], epoch_id=epoch_id,
                execution_at=execution_at.isoformat(), slot=slot,
                selection_event_digest=state['selection_event_digest'],
                confirmation_event_digest=state['confirmation_event_digest'],
                professional_event_digest=state['professional_event_digest'],
                patient_notice_id=notice['provider_id'], patient_notice_at=instant(notice['attempted_at']).isoformat())
            result = BookingOrigin(origin_sha256=_hash(document), session_id=session_id,
                clinic_id=session['clinic_id'], sender_digest=session['sender_digest'], binding_hash=session['binding_hash'],
                professional_id=session['professional_id'], unit_id=session['unit_id'], calendar_id=session['calendar_id'],
                event_id=claim['event_id'], booking_id=intent.booking_id, run_id=claim['run_id'],
                operation_ref=claim['operation_ref'], slot_id=slot['slot_id'], generation=claim['generation'],
                booked_revision=finished['to_revision'], starts_at=instant(slot['start']), ends_at=instant(slot['end']),
                answers=tuple(sorted(session['answers'].items())), patient_sender=session['patient_sender'],
                professional_sender=session['professional_sender'], phone_id=session['phone_id'],
                claimed_at=instant(claim['claimed_at']), verified_at=instant(claim['verified_at']),
                professional_event_at=proof_times[state['professional_event_digest']],
                patient_confirmation_at=proof_times[state['confirmation_event_digest']],
                selection_event_digest=state['selection_event_digest'], confirmation_event_digest=state['confirmation_event_digest'],
                professional_event_digest=state['professional_event_digest'], patient_notice_id=notice['provider_id'],
                patient_notice_at=instant(notice['attempted_at']))
        return result
    except Exception:
        return None
