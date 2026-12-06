"""Owner-controlled, fresh solo intake journals and verified V8 promotion.

Importing this module performs no I/O. Preparation creates only an empty intake;
the receiver can append raw envelopes but cannot advance it. The owner verifies
the complete signed conversation before promotion. Existing sessions, legacy
lineage, offers, approvals, messages and bookings are never copied or reset.
"""
import os
import re
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
import hashlib

from .v8_intake_protocol import allows_text_context, initial_state, validate_state
from .v8_session_image import validate_presentation
from .v8_session_presentation import presentation_event_ref
from .v8_session_store import (
    V8SessionStore, _Denied, _SIGNATURE, _WAMID, _digest, _hash, _iso, _json,
    _ref, _require, _time, _validate_binding, initial_state as session_initial_state,
)


CLINIC = 'nexus-piloto'
CALENDAR = '8f76086ae1974753d6c94bf59ecabca654c39f3196b64e194dd9740afe7ceda1@group.calendar.google.com'
_INTAKE_COLUMNS = ('intake_id,clinic_id,sender_digest,calendar_id,binding_json,binding_hash,'
    'request_ref,self_review_approved,created_at,expires_at,revision,state_json,updated_at,protocol_version')
_OUTBOX_COLUMNS = ('message_key,intake_revision,stage,context_sha256,payload_json,actions_json,'
    'payload_sha256,expires_at,state,provider_id,created_at,attempted_at,completed_at')
_AUDIO_COLUMNS = ('scope,message_key,intake_revision,stage,purpose,context_sha256,descriptor_json,'
    'payload_json,payload_sha256,expires_at,state,provider_id,created_at,attempted_at,completed_at')
_NEXT = {
    'WAIT_USER': {'MOTIVE'},
    'MOTIVE': {'REVIEW_MOTIVE'},
    'REVIEW_MOTIVE': {'MOTIVE', 'VISIT'},
    'VISIT': {'REVIEW_VISIT'},
    'REVIEW_VISIT': {'VISIT', 'EXAMS'},
    'EXAMS': {'REVIEW_EXAMS'},
    'REVIEW_EXAMS': {'EXAMS', 'EXAM_KIND', 'FINAL_REVIEW'},
    'EXAM_KIND': {'REVIEW_EXAM_KIND'},
    'REVIEW_EXAM_KIND': {'EXAM_KIND', 'FINAL_REVIEW'},
    'FINAL_REVIEW': {'MOTIVE', 'COMPLETE'},
    'COMPLETE': set(),
}
_CHOICES = {
    'motive': {'1': 'avaliacao_ficticia', '2': 'limpeza_ficticia', '3': 'revisao_ficticia'},
    'visit': {'1': 'primeira_consulta', '2': 'retorno'},
    'exams': {'1': 'sim', '2': 'nao', '3': 'nao_sei'},
    'exam_kind': {'1': 'radiografia_ficticia', '2': 'tomografia_ficticia', '3': 'outro_exame_ficticio'},
}


def _protocol(snapshot):
    """Bind the state format to its immutable owner-prepared version."""
    version = snapshot.get('protocol_version', 1)
    _require(type(version) is int and version in (1, 2), 'invalid_intake_protocol')
    state = snapshot.get('state')
    if state is not None:
        _require(type(state) is dict, 'invalid_intake_state')
        if version == 1:
            _require('protocol_version' not in state and 'mode' not in state,
                     'intake_protocol_mismatch')
        else:
            _require(type(state.get('protocol_version')) is int
                and state['protocol_version'] == version and 'mode' in state,
                'intake_protocol_mismatch')
    return version


def _binding(binding):
    _validate_binding(binding)
    _require(binding['clinic_id'] == CLINIC and binding['calendar_id'] == CALENDAR,
             'original_isolated_solo_binding_required')


def _state(value):
    try:
        canonical = validate_state(deepcopy(value))
    except Exception:
        raise _Denied('invalid_intake_state') from None
    _require(canonical == value, 'canonical_intake_state_required')
    _json(value)


def _snapshot_row(row):
    if row is None:
        return None
    value = dict(zip(('intake_id', 'clinic_id', 'sender_digest', 'calendar_id', 'binding',
        'binding_hash', 'request_ref', 'self_review_approved', 'created_at', 'expires_at',
        'revision', 'state', 'updated_at', 'protocol_version'), row))
    version = _protocol(value)
    if version == 1:
        # Legacy snapshots and all historical message hashes stay byte-exact.
        value.pop('protocol_version')
    for key in ('created_at', 'expires_at', 'updated_at'):
        value[key] = _iso(value[key])
    for key in ('patient_sender', 'professional_sender', 'phone_id', 'professional_id', 'unit_id'):
        value[key] = value['binding'][key]
    return value


def _message_row(row):
    if row is None:
        return None
    value = dict(zip(('message_key', 'intake_revision', 'stage', 'context_sha256', 'payload',
        'actions', 'payload_sha256', 'expires_at', 'state', 'provider_id',
        'created_at', 'attempted_at', 'completed_at'), row))
    for key in ('expires_at', 'created_at', 'attempted_at', 'completed_at'):
        value[key] = _iso(value[key])
    value['revision'] = value['intake_revision']
    return value


def _audio_message_row(row):
    if row is None:
        return None
    value = dict(zip(('scope', 'message_key', 'intake_revision', 'stage', 'purpose', 'context_sha256',
        'descriptor', 'payload', 'payload_sha256', 'expires_at', 'state', 'provider_id',
        'created_at', 'attempted_at', 'completed_at'), row))
    for key in ('expires_at', 'created_at', 'attempted_at', 'completed_at'):
        value[key] = _iso(value[key])
    return value


def _context(snapshot):
    return _hash(dict(intake_id=snapshot['intake_id'], binding_hash=snapshot['binding_hash'],
                      revision=snapshot['revision'], state=snapshot['state']))


def _immutable(snapshot):
    version = _protocol(snapshot)
    value = dict(domain='nexus-v8-fresh-intake-v1', intake_id=snapshot['intake_id'],
        binding=snapshot['binding'], request_ref=snapshot['request_ref'],
        created_at=snapshot['created_at'], expires_at=snapshot['expires_at'], self_review_approved=True)
    if version == 2:
        value.update(domain='nexus-v8-fresh-intake-v2', protocol_version=version)
    return value


def _transition(current, state, inbox_event_digest, at, *, event_kind=None):
    """Require a single fresh answer/review edge, without granting authenticity."""
    _state(state)
    old = current['state']
    _state(old)
    version = _protocol(current)
    _protocol(dict(protocol_version=version, state=state))
    if state == old:
        return False
    _require(_digest(inbox_event_digest), 'signed_inbox_evidence_required')
    next_stages = ({'MODE'} if version == 2 and old['stage'] == 'WAIT_USER'
                   else {'MOTIVE'} if version == 2 and old['stage'] == 'MODE'
                   else _NEXT.get(old['stage'], set()))
    context_only = event_kind in ('TEXT_CONTEXT', 'TEXT_CONTEXT_V1', 'TEXT_CONTEXT_V2')
    if context_only:
        _require(allows_text_context(old) and (version == 1) == (event_kind == 'TEXT_CONTEXT_V1')
            and state.get('conversation') is not None
            and state['conversation']['event_digest'] == inbox_event_digest
            and state['conversation']['reply'] is not None
            and {k: v for k, v in state.items() if k not in ('conversation', 'last_user_at')}
                == {k: v for k, v in old.items() if k not in ('conversation', 'last_user_at')},
            'context_cannot_change_questionnaire')
    else:
        _require(state['stage'] in next_stages, 'intake_stage_transition_denied')
        previous = deepcopy(old.get('conversation'))
        if previous is not None:
            previous['reply'] = None
        _require(state.get('conversation') == previous, 'context_requires_signed_text')
    if version == 2:
        if old['stage'] == 'MODE':
            _require(old['mode'] is None and state['mode'] in ('text', 'audio'),
                     'explicit_format_choice_required')
        else:
            _require(state['mode'] == old['mode'], 'chosen_format_is_immutable')
    _require(at < _time(current['expires_at']), 'intake_expired')
    last = state['last_user_at']
    _require(last is not None and _time(current['created_at']) - timedelta(seconds=30)
             <= _time(last) <= at + timedelta(seconds=30)
             and _time(last) < _time(current['expires_at'])
             and (old['last_user_at'] is None or _time(last) >= _time(old['last_user_at'])),
             'fresh_user_timestamp_required')
    expected_answers = deepcopy(old['answers'])
    old_stage, stage = old['stage'], state['stage']
    if context_only:
        pass
    elif old_stage == 'FINAL_REVIEW' and stage == 'MOTIVE':
        expected_answers = {}
    elif old_stage.startswith('REVIEW_') and stage != old_stage.removeprefix('REVIEW_'):
        field = old_stage.removeprefix('REVIEW_').lower()
        _require(old['pending_choice'] in _CHOICES[field], 'review_choice_required')
        expected_answers[field] = _CHOICES[field][old['pending_choice']]
    _require(state['answers'] == expected_answers, 'confirmed_answers_cannot_be_replaced')
    if stage == 'COMPLETE':
        _require(old_stage == 'FINAL_REVIEW' and state['completion_event_digest'] == inbox_event_digest
                 and state['confirmed_at'] == state['last_user_at'], 'fresh_final_confirmation_required')
    else:
        _require(state['completion_event_digest'] is None and state['confirmed_at'] is None,
                 'premature_completion_evidence')
    return True


def _format_evidence(current, evidence):
    """Require a real mode-prompt lineage before the owner's complete replay."""
    if _protocol(current) == 1:
        return
    mode = current['state']['mode']
    _require(mode in ('text', 'audio'), 'explicit_format_choice_required')
    choices = [event for event in evidence['events']
        if event['data'].get('from_stage') == 'MODE'
        and event['data'].get('stage') == 'MOTIVE']
    prompts = [message for message in evidence['messages']
        if message['stage'] == 'MODE' and message['intake_revision'] == 1]
    _require(len(choices) == 1 and len(prompts) == 1, 'fresh_format_choice_evidence_required')
    choice, prompt = choices[0], prompts[0]
    picked = choice['data'].get('state', {})
    _require(choice.get('event_kind') == ('ACTION_AUDIO' if mode == 'audio' else 'ACTION_TEXT')
        and choice['from_revision'] == 1 and choice['to_revision'] == 2
        and picked.get('protocol_version') == 2 and picked.get('stage') == 'MOTIVE'
        and picked.get('mode') == mode and _digest(choice.get('inbox_event_digest'))
        and any(item['event_digest'] == choice['inbox_event_digest'] for item in evidence['inbox'])
        and prompt['state'] == 'ACCEPTED' and prompt['provider_id'] is not None
        and prompt['completed_at'] is not None, 'fresh_format_choice_evidence_required')


class V8IntakeStore(V8SessionStore):
    """Shares connection/uncertainty handling, never a legacy session mutation."""

    @staticmethod
    def _intake(cur, intake_id, *, locked=False):
        _require(_ref(intake_id))
        cur.execute('SELECT ' + _INTAKE_COLUMNS + ' FROM nexus_v7_test.v8_intake_states '
                    'WHERE intake_id=%s' + (' FOR UPDATE' if locked else ''), (intake_id,))
        return _snapshot_row(cur.fetchone())

    def latest_for_sender(self, *, clinic_id, sender_digest, calendar_id):
        """Newest still-open intake id of this exact sender (read-only); None if none."""
        def read(cur):
            _require(_ref(clinic_id) and _digest(sender_digest) and type(calendar_id) is str)
            cur.execute('SELECT i.intake_id FROM nexus_v7_test.v8_intake_states i '
                'WHERE (i.clinic_id,i.sender_digest,i.calendar_id)=(%s,%s,%s) AND i.expires_at>clock_timestamp() '
                "AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_sessions s WHERE s.fresh_intake_id=i.intake_id) "
                'ORDER BY i.created_at DESC,i.intake_id DESC LIMIT 1', (clinic_id, sender_digest, calendar_id))
            row = cur.fetchone()
            return None if row is None else row[0]
        return self._read(read)

    def snapshot(self, intake_id):
        return self._read(lambda cur: self._intake(cur, intake_id))

    @contextmanager
    def leadership(self, intake_id):
        # The future full session has the exact same id and advisory lock.
        # The composite worker releases this before entering normal V8 tick.
        with self.leader_lock(intake_id) as acquired:
            yield acquired

    @staticmethod
    def _event(cur, intake_id, event_ref, event_kind, before, after, data, inbox=None):
        _require(_ref(event_ref) and _ref(event_kind), 'invalid_event_reference')
        if inbox is not None:
            _require(_digest(inbox), 'invalid_inbox_reference')
        cur.execute('INSERT INTO nexus_v7_test.v8_intake_events '
            '(intake_id,event_ref,event_kind,from_revision,to_revision,inbox_event_digest,data_json) '
            'VALUES(%s,%s,%s,%s,%s,%s,%s::jsonb)',
            (intake_id, event_ref, event_kind, before, after, inbox, _json(data)))

    def prepare_once(self, intake_id, *, binding, request_ref, expires_at,
                     self_review_approved, protocol_version=1, opened_by_message_at=None):
        def action(cur):
            _require(_ref(intake_id) and _ref(request_ref), 'explicit_request_reference_required')
            _require(type(protocol_version) is int and protocol_version in (1, 2),
                     'invalid_intake_protocol')
            _binding(binding)
            _require(self_review_approved is True, 'explicit_self_review_optin_required')
            deadline = _time(expires_at)
            # One logical solo intake may be active for this exact sender.
            guard = _hash({k: binding[k] for k in ('clinic_id', 'sender_digest', 'calendar_id', 'phone_id')})
            cur.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',
                        ('v8-intake-prepare:' + guard,))
            current = self._intake(cur, intake_id, locked=True)
            if current is not None:
                exact = (current['binding'] == binding and current['request_ref'] == request_ref
                    and _time(current['expires_at']) == deadline and current['self_review_approved'] is True
                    and _protocol(current) == protocol_version)
                return {'status': 'ALREADY_PREPARED' if exact else 'CONFLICT', 'intake': current}, False
            cur.execute('SELECT intake_id FROM nexus_v7_test.v8_intake_states WHERE request_ref=%s',
                        (request_ref,))
            if cur.fetchone() is not None:
                return {'status': 'CONFLICT'}, False
            cur.execute('SELECT session_id FROM nexus_v7_test.v8_session_sessions WHERE session_id=%s', (intake_id,))
            if cur.fetchone() is not None:
                return {'status': 'CONFLICT'}, False
            at = self._now(cur)
            created = at
            if opened_by_message_at is not None:
                # Multi-patient auto-open: the intake starts at the instant of the signed message that
                # opened it, so that message itself is not older than the intake it began. Bounded to
                # the last sixty minutes of database time and never in the future.
                _require(os.environ.get('NEXUS_V8_MULTI_PATIENT') == 'YES', 'multi_patient_required')
                created = _time(opened_by_message_at)
                _require(at - timedelta(minutes=60) <= created <= at, 'opening_message_time_invalid')
            _require(created < deadline <= created + timedelta(hours=24) and at < deadline, 'intake_deadline_invalid')
            scope = (binding['clinic_id'], binding['sender_digest'], binding['calendar_id'])
            cur.execute('SELECT EXISTS(SELECT 1 FROM nexus_v7_test.v8_intake_states i '
                'WHERE (i.clinic_id,i.sender_digest,i.calendar_id)=(%s,%s,%s) AND i.expires_at>%s '
                "AND (i.state_json->>'stage'<>'COMPLETE' OR NOT EXISTS(SELECT 1 "
                'FROM nexus_v7_test.v8_session_sessions s WHERE s.fresh_intake_id=i.intake_id '
                "AND s.phase IN ('BOOKED','HOLD','EXPIRED'))))", (*scope, at))
            _require(cur.fetchone() == (False,), 'another_fresh_intake_active')
            cur.execute('SELECT EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_sessions '
                'WHERE (clinic_id,sender_digest,calendar_id)=(%s,%s,%s) AND expires_at>%s '
                "AND phase NOT IN ('BOOKED','HOLD','EXPIRED'))", (*scope, at))
            _require(cur.fetchone() == (False,), 'another_durable_session_active')
            # A previous uncertain provider effect must be reconciled even if
            # its business window has expired or its coordinator is on HOLD.
            cur.execute('SELECT EXISTS(SELECT 1 FROM nexus_v7_test.v8_intake_outbox o '
                'JOIN nexus_v7_test.v8_intake_states i USING (intake_id) '
                'WHERE (i.clinic_id,i.sender_digest,i.calendar_id)=(%s,%s,%s) '
                "AND o.state IN ('ATTEMPTED','UNKNOWN')) OR EXISTS(SELECT 1 "
                'FROM nexus_v7_test.v8_session_outbox o JOIN nexus_v7_test.v8_session_sessions s USING (session_id) '
                'WHERE (s.clinic_id,s.sender_digest,s.calendar_id)=(%s,%s,%s) '
                "AND o.state IN ('ATTEMPTED','UNKNOWN')) OR EXISTS(SELECT 1 "
                'FROM nexus_v7_test.v8_intake_audio_outbox o '
                'JOIN nexus_v7_test.v8_intake_states i USING (intake_id) '
                'WHERE (i.clinic_id,i.sender_digest,i.calendar_id)=(%s,%s,%s) '
                "AND o.state IN ('ATTEMPTED','UNKNOWN')) OR EXISTS(SELECT 1 "
                'FROM nexus_v7_test.v8_session_booking_claims b JOIN nexus_v7_test.v8_session_sessions s USING (session_id) '
                'WHERE (s.clinic_id,s.sender_digest,s.calendar_id)=(%s,%s,%s) '
                "AND b.status IN ('CLAIMED','UNKNOWN'))", (*scope, *scope, *scope, *scope))
            _require(cur.fetchone() == (False,), 'previous_effect_unreconciled')
            snapshot = dict(intake_id=intake_id, binding=binding, request_ref=request_ref,
                created_at=_iso(created), expires_at=_iso(deadline), self_review_approved=True)
            if protocol_version == 2:
                snapshot['protocol_version'] = protocol_version
            state = initial_state(protocol_version=protocol_version)
            _state(state)
            cur.execute('INSERT INTO nexus_v7_test.v8_intake_states '
                '(intake_id,clinic_id,sender_digest,calendar_id,binding_json,binding_hash,request_ref,'
                'self_review_approved,created_at,expires_at,revision,state_json,protocol_version) '
                'VALUES(%s,%s,%s,%s,%s::jsonb,%s,%s,TRUE,%s,%s,0,%s::jsonb,%s)',
                (intake_id, binding['clinic_id'], binding['sender_digest'], binding['calendar_id'],
                 _json(binding), _hash(_immutable(snapshot)), request_ref, created, deadline,
                 _json(state), protocol_version))
            self._event(cur, intake_id, 'prepared:' + _hash(request_ref), 'PREPARED', 0, 0,
                dict(request_ref=request_ref, binding_hash=_hash(_immutable(snapshot)), state=state))
            return {'status': 'PREPARED', 'intake': self._intake(cur, intake_id)}, True
        return self._write(action)

    def enqueue_raw(self, intake_id, *, raw, signature, event_digest, history_scope=None, mailbox_guard=False,
                    historical_status=False):
        """Append bytes only; neither a parsed choice nor a supplied stage is accepted."""
        def action(cur):
            _require(type(raw) is bytes and 0 < len(raw) <= 32768 and _digest(event_digest)
                and type(signature) is str and _SIGNATURE.fullmatch(signature) is not None,
                'invalid_envelope')
            target=self._intake(cur, intake_id)
            _require(target is not None, 'intake_unavailable')
            if history_scope is not None:
                from .v8_message_history import routed_receipt
                _require(set(history_scope)=={'clinic_id','calendar_id','phone_id','sender_digest'}
                         and all(target[k]==v for k,v in history_scope.items()),'history_scope_mismatch')
                cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",('v8-message:'+event_digest,))
                previous=routed_receipt(cur,raw=raw,signature=signature,event_digest=event_digest,**history_scope)
                if previous['status']!='NOT_FOUND':
                    return previous,False
                # Owner routing may consume an exact mailbox receipt, but
                # neither role may route a conflicting envelope with that ID.
                from .v8_message_history import mailbox_receipt
                mailbox=mailbox_receipt(cur,event_digest=event_digest,raw=raw,**history_scope)
                if mailbox=='CONFLICT':
                    return {'status':'CONFLICT'},False
                if mailbox_guard and mailbox=='MATCH':
                    return {'status':'ALREADY_ENQUEUED'},False
                # Serialize the final route decision with intake promotion.
                # Historical delivery callbacks belong to their original
                # prompt; ordinary new inputs belong to the promoted session.
                cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",('v8-intake-handoff:'+intake_id,))
                cur.execute("SELECT session_id FROM nexus_v7_test.v8_session_sessions WHERE fresh_intake_id=%s",
                            (intake_id,))
                adopted=cur.fetchone()
                if adopted is not None and not historical_status:
                    session=V8SessionStore._session(cur,adopted[0])
                    _require(session is not None and adopted[0]==intake_id
                        and session['binding']==target['binding']
                        and all(session[k]==v for k,v in history_scope.items())
                        and session['self_review_approved'] is True,'handoff_scope_mismatch')
                    if session['phase']=='EXPIRED' or _time(session['expires_at'])<=self._now(cur):
                        return {'status':'NOT_COMMITTED'},False
                    cur.execute("INSERT INTO nexus_v7_test.v8_session_inbox "
                                "(session_id,event_digest,raw,signature,raw_sha256) VALUES(%s,%s,%s,%s,%s) "
                                "ON CONFLICT DO NOTHING RETURNING event_digest",
                                (intake_id,event_digest,raw,signature,hashlib.sha256(raw).hexdigest()))
                    if cur.fetchone() is not None:
                        return {'status':'ENQUEUED','event_digest':event_digest},True
                    return routed_receipt(cur,raw=raw,signature=signature,event_digest=event_digest,**history_scope),False
                if adopted is None and _time(target['expires_at'])<=self._now(cur) and not historical_status:
                    return {'status':'NOT_COMMITTED'},False
            digest = hashlib.sha256(raw).hexdigest()
            cur.execute('INSERT INTO nexus_v7_test.v8_intake_inbox '
                '(intake_id,event_digest,raw,signature,raw_sha256) VALUES(%s,%s,%s,%s,%s) '
                'ON CONFLICT DO NOTHING RETURNING event_digest', (intake_id, event_digest, raw, signature, digest))
            if cur.fetchone() is not None:
                return {'status': 'ENQUEUED', 'event_digest': event_digest}, True
            cur.execute('SELECT raw_sha256,signature FROM nexus_v7_test.v8_intake_inbox '
                        'WHERE intake_id=%s AND event_digest=%s', (intake_id, event_digest))
            return {'status': 'ALREADY_ENQUEUED' if cur.fetchone() == (digest, signature) else 'CONFLICT'}, False
        return self._write(action)

    def enqueue_unrouted(self, *, clinic_id, sender_digest, phone_id, raw, signature, event_digest, message_at, calendar_id=None):
        """Receiver side: append one signed first message of a sender with no attendance. INSERT only."""
        def action(cur):
            _require(type(raw) is bytes and 0 < len(raw) <= 32768 and _digest(event_digest)
                and _digest(sender_digest) and type(signature) is str and _SIGNATURE.fullmatch(signature) is not None
                and type(clinic_id) is str and type(phone_id) is str,
                'invalid_envelope')
            _require(message_at is not None, 'invalid_envelope')
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",('v8-message:'+event_digest,))
            if calendar_id is not None:
                from .v8_message_history import routed_receipt,mailbox_receipt
                scope=dict(clinic_id=clinic_id,calendar_id=calendar_id,sender_digest=sender_digest,phone_id=phone_id)
                previous=routed_receipt(cur,event_digest=event_digest,raw=raw,signature=signature,**scope)
                if previous['status']!='NOT_FOUND':
                    return previous,False
                mailbox=mailbox_receipt(cur,event_digest=event_digest,raw=raw,**scope)
                if mailbox!='NOT_FOUND':
                    return {'status':'ALREADY_ENQUEUED' if mailbox=='MATCH' else 'CONFLICT'},False
            cur.execute('INSERT INTO nexus_v7_test.v8_multi_unrouted_receipts(event_digest,raw_sha256) '
                        'VALUES(%s,%s) ON CONFLICT DO NOTHING', (event_digest,hashlib.sha256(raw).hexdigest()))
            if cur.rowcount == 0:
                return {'status':'ALREADY_ENQUEUED'}, False
            cur.execute('INSERT INTO nexus_v7_test.v8_multi_unrouted_inbox '
                '(event_digest,clinic_id,sender_digest,phone_id,raw_body,signature,message_at) '
                'VALUES(%s,%s,%s,%s,%s,%s,%s)',
                (event_digest, clinic_id, sender_digest, phone_id, raw, signature, message_at))
            return {'status': 'ENQUEUED' if cur.rowcount == 1 else 'ALREADY_ENQUEUED'}, cur.rowcount == 1
        return self._write(action)

    def pending_inputs(self, intake_id, limit=50):
        def read(cur):
            _require(_ref(intake_id) and type(limit) is int and 1 <= limit <= 100)
            cur.execute('SELECT i.event_digest,i.raw,i.signature,i.created_at '
                'FROM nexus_v7_test.v8_intake_inbox i WHERE i.intake_id=%s AND NOT EXISTS('
                'SELECT 1 FROM nexus_v7_test.v8_intake_events e WHERE e.intake_id=i.intake_id '
                'AND e.inbox_event_digest=i.event_digest) ORDER BY i.created_at,i.event_digest LIMIT %s', (intake_id, limit))
            return [dict(event_digest=r[0], raw=bytes(r[1]), signature=r[2], created_at=_iso(r[3]))
                    for r in cur.fetchall()]
        return self._read(read)

    def list_inbox(self, intake_id):
        """Read immutable envelopes for owner-side media delivery verification."""
        def read(cur):
            _require(_ref(intake_id))
            cur.execute('SELECT event_digest,raw,signature,raw_sha256,created_at '
                'FROM nexus_v7_test.v8_intake_inbox WHERE intake_id=%s '
                'ORDER BY created_at,event_digest', (intake_id,))
            return [dict(event_digest=r[0], raw=bytes(r[1]), signature=r[2],
                raw_sha256=r[3], created_at=_iso(r[4])) for r in cur.fetchall()]
        return self._read(read)

    def commit_state(self, intake_id, *, expected_revision, state, event_ref,
                     event_kind='TRANSITION', inbox_event_digest=None):
        def action(cur):
            _require(type(expected_revision) is int and expected_revision >= 0
                     and _ref(event_ref) and _ref(event_kind), 'invalid_transition')
            _state(state)
            fingerprint = _hash(dict(revision=expected_revision, state=state,
                event_kind=event_kind, inbox=inbox_event_digest))
            current = self._intake(cur, intake_id, locked=True)
            _require(current is not None, 'intake_unavailable')
            cur.execute('SELECT data_json FROM nexus_v7_test.v8_intake_events '
                        'WHERE intake_id=%s AND event_ref=%s', (intake_id, event_ref))
            replay = cur.fetchone()
            if replay is not None:
                return {'status': 'ALREADY_COMMITTED' if replay[0].get('request_sha256') == fingerprint else 'CONFLICT',
                        'intake': current}, False
            if inbox_event_digest is not None:
                _require(_digest(inbox_event_digest), 'invalid_inbox_reference')
                cur.execute('SELECT event_ref FROM nexus_v7_test.v8_intake_events '
                    'WHERE intake_id=%s AND inbox_event_digest=%s', (intake_id, inbox_event_digest))
                if cur.fetchone() is not None:
                    return {'status': 'CONFLICT', 'intake': current}, False
                cur.execute('SELECT event_digest FROM nexus_v7_test.v8_intake_inbox '
                    'WHERE intake_id=%s AND event_digest=%s FOR SHARE', (intake_id, inbox_event_digest))
                _require(cur.fetchone() == (inbox_event_digest,), 'inbox_evidence_missing')
            if current['revision'] != expected_revision:
                return {'status': 'CONFLICT', 'intake': current}, False
            changed = _transition(current, state, inbox_event_digest, self._now(cur), event_kind=event_kind)
            revision = expected_revision + int(changed)
            if changed:
                cur.execute('UPDATE nexus_v7_test.v8_intake_states SET revision=%s,state_json=%s::jsonb,'
                    'updated_at=clock_timestamp() WHERE intake_id=%s AND revision=%s',
                    (revision, _json(state), intake_id, expected_revision))
                _require(cur.rowcount == 1, 'revision_conflict')
            self._event(cur, intake_id, event_ref, event_kind, expected_revision, revision,
                dict(request_sha256=fingerprint, from_stage=current['state']['stage'],
                     stage=state['stage'], state=state), inbox_event_digest)
            return {'status': 'COMMITTED', 'intake': self._intake(cur, intake_id)}, True
        return self._write(action)

    @staticmethod
    def _presentations(cur, intake_id, messages):
        if not messages:
            return messages
        expected = {presentation_event_ref(m['message_key']): m for m in messages}
        _require(len(expected) == len(messages), 'ambiguous_message_identity')
        cur.execute('SELECT event_ref,event_kind,data_json FROM nexus_v7_test.v8_intake_events '
                    'WHERE intake_id=%s AND event_ref=ANY(%s)', (intake_id, list(expected)))
        seen = set()
        for reference, kind, data in cur.fetchall():
            _require(reference in expected and reference not in seen
                and kind == 'MESSAGE_PRESENTATION' and type(data) is dict
                and set(data) == {'message_key', 'presentation', 'presentation_hmac'},
                'presentation_record_invalid')
            message = expected[reference]
            _require(data['message_key'] == message['message_key'] and _digest(data['presentation_hmac'])
                and validate_presentation(data['presentation']) == data['presentation'],
                'presentation_binding_invalid')
            message.update(presentation=data['presentation'], presentation_hmac=data['presentation_hmac'])
            seen.add(reference)
        _require(seen == set(expected), 'fresh_message_presentation_required')
        return messages

    def list_messages(self, intake_id, *, with_presentation=False):
        def read(cur):
            _require(_ref(intake_id) and type(with_presentation) is bool)
            cur.execute('SELECT ' + _OUTBOX_COLUMNS + ' FROM nexus_v7_test.v8_intake_outbox '
                        'WHERE intake_id=%s ORDER BY created_at,message_key', (intake_id,))
            messages = [_message_row(r) for r in cur.fetchall()]
            return self._presentations(cur, intake_id, messages) if with_presentation else messages
        return self._read(read)

    @classmethod
    def _message(cls, cur, intake_id, message_key, *, locked=False):
        cur.execute('SELECT ' + _OUTBOX_COLUMNS + ' FROM nexus_v7_test.v8_intake_outbox '
            'WHERE intake_id=%s AND message_key=%s' + (' FOR UPDATE' if locked else ''), (intake_id, message_key))
        message = _message_row(cur.fetchone())
        if message is not None:
            cls._presentations(cur, intake_id, [message])
        return message

    def plan_message(self, intake_id, *, message_key, payload, actions,
                     expected_revision=None, expires_at=None, presentation=None, presentation_hmac=None):
        def action(cur):
            _require(_ref(message_key) and type(payload) is dict and type(actions) is list
                     and len(actions) <= 3, 'invalid_message_plan')
            _json(payload, 32768); _json(actions, 32768)
            current = self._intake(cur, intake_id, locked=True)
            _require(current is not None, 'intake_unavailable')
            if expected_revision is not None and (type(expected_revision) is not int
                    or expected_revision != current['revision']):
                return {'status': 'CONFLICT'}, False
            _require(current['state']['stage'] not in ('WAIT_USER', 'COMPLETE'), 'active_intake_prompt_required')
            _require(payload.get('messaging_product') == 'whatsapp'
                     and payload.get('to') == current['patient_sender'], 'recipient_mismatch')
            _require(type(presentation) is dict and _digest(presentation_hmac)
                     and validate_presentation(presentation) == presentation, 'fresh_image_presentation_required')
            media = presentation['media_id']
            image = payload.get('image') if payload.get('type') == 'image' else (
                payload.get('interactive', {}).get('header', {}).get('image')
                if payload.get('type') == 'interactive' else None)
            _require(type(image) is dict and image.get('id') == media, 'approved_image_required')
            for item in actions:
                _require(type(item) is dict and item.get('intake_id') == intake_id
                    and item.get('clinic_id') == current['clinic_id']
                    and item.get('sender_digest') == current['sender_digest']
                    and item.get('binding_hash') == current['binding_hash']
                    and item.get('revision') == current['revision']
                    and item.get('stage') == current['state']['stage']
                    and item.get('message_key') == message_key, 'action_binding_mismatch')
                _require(_time(item['expires_at']) <= _time(current['expires_at']), 'action_deadline_invalid')
            deadline = _time(expires_at) if expires_at is not None else None
            _require(deadline is not None and deadline <= _time(current['expires_at']), 'message_deadline_invalid')
            intent = dict(payload=payload, actions=actions, expires_at=expires_at,
                presentation=presentation, presentation_hmac=presentation_hmac)
            fingerprint = _hash(intent)
            existing = self._message(cur, intake_id, message_key)
            if existing is not None:
                return {'status': 'ALREADY_PLANNED' if existing['payload_sha256'] == fingerprint else 'CONFLICT',
                        'message': existing}, False
            cur.execute('SELECT message_key FROM nexus_v7_test.v8_intake_outbox '
                'WHERE intake_id=%s AND intake_revision=%s AND stage=%s',
                (intake_id, current['revision'], current['state']['stage']))
            if cur.fetchone() is not None:
                return {'status': 'CONFLICT'}, False
            _require(self._now(cur) < deadline, 'message_expired')
            cur.execute('INSERT INTO nexus_v7_test.v8_intake_outbox '
                '(intake_id,message_key,intake_revision,stage,context_sha256,payload_json,actions_json,'
                'payload_sha256,expires_at) VALUES(%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s)',
                (intake_id, message_key, current['revision'], current['state']['stage'],
                 _context(current), _json(payload), _json(actions), fingerprint, deadline))
            self._event(cur, intake_id, presentation_event_ref(message_key), 'MESSAGE_PRESENTATION',
                current['revision'], current['revision'], dict(message_key=message_key,
                    presentation=presentation, presentation_hmac=presentation_hmac))
            return {'status': 'PLANNED', 'message': self._message(cur, intake_id, message_key)}, True
        return self._write(action)

    def claim_message_once(self, intake_id, message_key, *, expected_revision=None):
        def action(cur):
            _require(_ref(message_key))
            current = self._intake(cur, intake_id, locked=True)
            _require(current is not None, 'intake_unavailable')
            message = self._message(cur, intake_id, message_key, locked=True)
            _require(message is not None, 'message_unavailable')
            if message['state'] != 'PLANNED':
                return {'status': 'ALREADY_CLAIMED', 'message': message}, False
            if expected_revision is not None and (type(expected_revision) is not int
                    or current['revision'] != expected_revision):
                return {'status': 'CONFLICT'}, False
            at = self._now(cur)
            _require(message['intake_revision'] == current['revision']
                and message['context_sha256'] == _context(current), 'message_context_replaced')
            _require(current['state']['last_user_at'] is not None
                and at < _time(current['state']['last_user_at']) + timedelta(hours=24),
                'whatsapp_window_unverified')
            _require(at < _time(current['expires_at']) and message['expires_at'] is not None
                and at < _time(message['expires_at']), 'message_expired')
            for item in message['actions']:
                _require(at < _time(item['expires_at']), 'action_expired')
            cur.execute("UPDATE nexus_v7_test.v8_intake_outbox SET state='ATTEMPTED',attempted_at=clock_timestamp() "
                "WHERE intake_id=%s AND message_key=%s AND state='PLANNED'", (intake_id, message_key))
            _require(cur.rowcount == 1, 'message_claim_conflict')
            return {'status': 'CLAIMED', 'message': self._message(cur, intake_id, message_key)}, True
        return self._write(action)

    def finish_message_once(self, intake_id, message_key, *, outcome, provider_id=None):
        def action(cur):
            result = outcome.upper() if type(outcome) is str else None
            _require(result in ('ACCEPTED', 'REJECTED', 'UNKNOWN'), 'invalid_send_outcome')
            _require((result == 'ACCEPTED' and type(provider_id) is str and _WAMID.fullmatch(provider_id) is not None)
                or (result != 'ACCEPTED' and provider_id is None), 'invalid_provider_receipt')
            _require(self._intake(cur, intake_id, locked=True) is not None, 'intake_unavailable')
            message = self._message(cur, intake_id, message_key, locked=True)
            _require(message is not None, 'message_unavailable')
            if message['state'] != 'ATTEMPTED':
                exact = message['state'] == result and message['provider_id'] == provider_id
                return {'status': 'ALREADY_RECORDED' if exact else 'CONFLICT', 'message': message}, False
            cur.execute('UPDATE nexus_v7_test.v8_intake_outbox SET state=%s,provider_id=%s,'
                "completed_at=clock_timestamp() WHERE intake_id=%s AND message_key=%s AND state='ATTEMPTED'",
                (result, provider_id, intake_id, message_key))
            _require(cur.rowcount == 1, 'message_receipt_conflict')
            return {'status': 'RECORDED', 'message': self._message(cur, intake_id, message_key)}, True
        return self._write(action)

    def receipt_route(self, provider_id, *, clinic_id, sender_digest, phone_id):
        """Resolve authenticated delivery callbacks without relabeling old history."""
        def read(cur):
            _require(type(provider_id) is str and _WAMID.fullmatch(provider_id) is not None
                and clinic_id == CLINIC and _digest(sender_digest)
                and (phone_id == '1368227223044885' or (os.environ.get('NEXUS_V8_MULTI_PATIENT') == 'YES'
                     and re.fullmatch(r'[0-9]{8,20}', phone_id) is not None)), 'invalid_receipt_scope')
            scope = (provider_id, clinic_id, sender_digest, phone_id)
            cur.execute("SELECT 'INTAKE',i.intake_id FROM nexus_v7_test.v8_intake_outbox o "
                'JOIN nexus_v7_test.v8_intake_states i USING (intake_id) '
                'WHERE o.provider_id=%s AND i.clinic_id=%s AND i.sender_digest=%s '
                "AND i.binding_json->>'phone_id'=%s AND o.state='ACCEPTED' "
                "UNION ALL SELECT 'SESSION',s.session_id FROM nexus_v7_test.v8_session_outbox o "
                'JOIN nexus_v7_test.v8_session_sessions s USING (session_id) '
                'WHERE o.provider_id=%s AND s.clinic_id=%s AND s.sender_digest=%s '
                "AND s.binding_json->>'phone_id'=%s AND o.state='ACCEPTED' "
                "UNION ALL SELECT o.scope,i.intake_id FROM nexus_v7_test.v8_intake_audio_outbox o "
                'JOIN nexus_v7_test.v8_intake_states i USING (intake_id) '
                'WHERE o.provider_id=%s AND i.clinic_id=%s AND i.sender_digest=%s '
                "AND i.binding_json->>'phone_id'=%s AND o.state='ACCEPTED'", (*scope, *scope, *scope))
            rows = cur.fetchall()
            _require(len(rows) <= 1, 'ambiguous_provider_receipt')
            return None if not rows else dict(kind=rows[0][0], id=rows[0][1])
        return self._read(read)

    @classmethod
    def _evidence(cls, cur, intake_id, *, protocol_version=1):
        cur.execute('SELECT event_digest,raw,signature,raw_sha256,created_at '
            'FROM nexus_v7_test.v8_intake_inbox WHERE intake_id=%s ORDER BY created_at,event_digest FOR SHARE', (intake_id,))
        inbox = [dict(event_digest=r[0], raw=bytes(r[1]), signature=r[2], raw_sha256=r[3], created_at=_iso(r[4]))
                 for r in cur.fetchall()]
        cur.execute('SELECT event_ref,event_kind,from_revision,to_revision,inbox_event_digest,data_json,created_at '
            'FROM nexus_v7_test.v8_intake_events WHERE intake_id=%s ORDER BY created_at,event_ref FOR SHARE', (intake_id,))
        events = [dict(event_ref=r[0], event_kind=r[1], from_revision=r[2], to_revision=r[3],
            inbox_event_digest=r[4], data=r[5], created_at=_iso(r[6])) for r in cur.fetchall()]
        cur.execute('SELECT ' + _OUTBOX_COLUMNS + ' FROM nexus_v7_test.v8_intake_outbox '
                    'WHERE intake_id=%s ORDER BY created_at,message_key FOR SHARE', (intake_id,))
        messages = cls._presentations(cur, intake_id, [_message_row(r) for r in cur.fetchall()])
        evidence = dict(inbox=inbox, events=events, messages=messages)
        if protocol_version == 2:
            cur.execute('SELECT event_digest,proof_json,proof_hmac,created_at '
                'FROM nexus_v7_test.v8_intake_voice WHERE intake_id=%s '
                'ORDER BY created_at,event_digest FOR SHARE', (intake_id,))
            evidence['voice'] = [dict(event_digest=r[0], proof=r[1], proof_hmac=r[2], created_at=_iso(r[3]))
                                 for r in cur.fetchall()]
            cur.execute('SELECT ' + _AUDIO_COLUMNS + ' FROM nexus_v7_test.v8_intake_audio_outbox '
                "WHERE intake_id=%s AND scope='INTAKE' ORDER BY created_at,message_key FOR SHARE", (intake_id,))
            evidence['audio'] = [_audio_message_row(row) for row in cur.fetchall()]
        return evidence

    def promote_once(self, intake_id, *, verify):
        """Promote only a cryptographically verified, locked COMPLETE conversation.

        The injected owner verifier receives ``(snapshot, evidence)``. Evidence
        includes exact raw inbox bytes, immutable events and sealed receipts. It
        must independently replay and authenticate the entire chain and return
        the literal True. No provider/Google request belongs in this transaction.
        """
        def action(cur):
            _require(callable(verify), 'completion_verifier_required')
            multi=os.environ.get('NEXUS_V8_MULTI_PATIENT')=='YES'
            if multi:
                cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",('v8-intake-handoff:'+intake_id,))
            current = self._intake(cur, intake_id, locked=True)
            _require(current is not None, 'intake_unavailable')
            _binding(current['binding']); _state(current['state'])
            _require(current['self_review_approved'] is True
                and current['binding_hash'] == _hash(_immutable(current)), 'intake_identity_mismatch')
            state = current['state']
            _require(state['stage'] == 'COMPLETE' and current['revision'] > 0,
                     'complete_fresh_intake_required')
            evidence = self._evidence(cur, intake_id, protocol_version=_protocol(current))
            if multi:
                cur.execute("SELECT 1 FROM nexus_v7_test.v8_session_sessions WHERE fresh_intake_id=%s",(intake_id,))
                if cur.fetchone() is None:
                    consumed={e['inbox_event_digest'] for e in evidence['events']}
                    if any(i['event_digest'] not in consumed for i in evidence['inbox']):
                        return {'status':'WAIT_PENDING_INPUTS'},False
            final = [e for e in evidence['events'] if e['inbox_event_digest'] == state['completion_event_digest']]
            _require(len(final) == 1 and final[0]['from_revision'] == current['revision'] - 1
                and final[0]['to_revision'] == current['revision']
                and final[0]['data'].get('from_stage') == 'FINAL_REVIEW'
                and final[0]['data'].get('stage') == 'COMPLETE'
                and final[0]['data'].get('state') == state
                and any(i['event_digest'] == state['completion_event_digest'] for i in evidence['inbox']),
                'fresh_final_inbox_evidence_required')
            summary = [m for m in evidence['messages'] if m['stage'] == 'FINAL_REVIEW'
                       and m['intake_revision'] == current['revision'] - 1]
            _require(len(summary) == 1 and summary[0]['state'] == 'ACCEPTED'
                and summary[0]['provider_id'] is not None and summary[0]['completed_at'] is not None,
                'accepted_final_summary_required')
            _require(not any(m['state'] in ('ATTEMPTED', 'UNKNOWN') for m in evidence['messages']),
                     'intake_transport_unreconciled')
            if _protocol(current) == 2:
                _require(type(evidence.get('voice')) is list and type(evidence.get('audio')) is list,
                         'versioned_media_evidence_required')
                _require(not any(m['state'] in ('ATTEMPTED', 'UNKNOWN') for m in evidence['audio']),
                         'intake_audio_transport_unreconciled')
            _format_evidence(current, evidence)
            _require(verify(deepcopy(current), deepcopy(evidence)) is True, 'completion_verification_failed')
            _require(self._intake(cur, intake_id, locked=True) == current, 'intake_changed_during_verification')
            confirmed = _time(state['confirmed_at'])
            _require(state['confirmed_at'] == state['last_user_at']
                and _time(current['created_at']) - timedelta(seconds=30) <= confirmed < _time(current['expires_at']),
                'fresh_confirmation_timestamp_invalid')
            expires = confirmed + timedelta(hours=24)
            binding = current['binding']
            audio = _protocol(current) == 2 and state['mode'] == 'audio'
            immutable = dict(session_id=intake_id, binding=binding, answers=state['answers'],
                audio_enabled=audio, confirmed_at=_iso(confirmed), expires_at=_iso(expires), self_review_approved=True)
            existing = V8SessionStore._session(cur, intake_id, locked=True)
            if existing is not None:
                cur.execute('SELECT origin_kind,fresh_intake_id FROM nexus_v7_test.v8_session_sessions '
                            'WHERE session_id=%s', (intake_id,))
                _require(cur.fetchone() == ('FRESH_INTAKE', intake_id)
                    and existing['binding_hash'] == _hash(immutable)
                    and all(existing[k] == v for k, v in immutable.items()), 'promotion_identity_conflict')
                return {'status': 'ALREADY_PROMOTED', 'session': existing}, False
            at = self._now(cur)
            _require(confirmed <= at + timedelta(seconds=30) and at < expires, 'confirmed_intake_expired')
            fresh_state = session_initial_state()
            fresh_state['last_user_at'] = state['confirmed_at']
            cur.execute('INSERT INTO nexus_v7_test.v8_session_sessions '
                '(session_id,clinic_id,sender_digest,calendar_id,binding_json,answers_json,audio_enabled,'
                'confirmed_at,expires_at,self_review_approved,binding_hash,source_run_id,carried_run_id,'
                'source_revision,source_state_sha256,carried_state_sha256,phase,generation,revision,state_json,'
                'origin_kind,fresh_intake_id) '
                "VALUES(%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s,%s,TRUE,%s,NULL,NULL,NULL,NULL,NULL,"
                "'NEEDS_OFFER',0,0,%s::jsonb,'FRESH_INTAKE',%s)",
                (intake_id, binding['clinic_id'], binding['sender_digest'], binding['calendar_id'],
                 _json(binding), _json(state['answers']), audio, confirmed, expires, _hash(immutable),
                 _json(fresh_state), intake_id))
            proof = dict(intake_id=intake_id, intake_revision=current['revision'],
                intake_binding_hash=current['binding_hash'], intake_state_sha256=_hash(state),
                completion_event_digest=state['completion_event_digest'],
                summary_message_key=summary[0]['message_key'], summary_provider_id=summary[0]['provider_id'])
            # This is a new-session provenance event, never an old inbox copy.
            V8SessionStore._event(cur, intake_id, 'fresh:' + _hash(intake_id), 'FRESH_INTAKE_PROMOTED',
                                 0, 0, proof)
            self._event(cur, intake_id, 'promoted:' + _hash(intake_id), 'PROMOTED',
                        current['revision'], current['revision'], proof)
            return {'status': 'PROMOTED', 'session': V8SessionStore._session(cur, intake_id)}, True
        return self._write(action)
