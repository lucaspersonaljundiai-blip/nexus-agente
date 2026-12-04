"""Historical V8 proof tests: signed synthetic fixtures, no real provider/DB."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import unittest

from nexus_integrado.nexus_adaptacao.calendar_write_candidate import WriteIntent
from scripts.v8_booking_origin import BookingOrigin, load_booking_origin
from scripts.v8_session_flow import action_transition
from scripts.v8_session_presentation import presentation_event_ref, seal_presentation
from scripts.v8_session_protocol import build_message, inspect_incoming, sender_digest
from scripts.v8_session_store import _hash, initial_state
from tests.test_v8_session_presentation import PRESENTATION


KEY = b'origin-test-only-digest-key-32bytes'
SECRET = b'origin-test-only-meta-secret-32bytes'
PATIENT = '5511995814886'
PHONE = '1368227223044885'
BASE = datetime(2026, 11, 20, 14, tzinfo=timezone.utc)
SESSION = 'v8s-origin-unit-test'
_STATE_COLUMNS = ('session_id', 'clinic_id', 'sender_digest', 'calendar_id', 'binding', 'answers',
    'audio_enabled', 'confirmed_at', 'expires_at', 'self_review_approved', 'binding_hash',
    'source_run_id', 'carried_run_id', 'source_revision', 'source_state_sha256',
    'carried_state_sha256', 'phase', 'generation', 'revision', 'state', 'created_at', 'updated_at')
_CLAIM_COLUMNS = ('run_id', 'operation_ref', 'status', 'event_id', 'verified_at',
                  'generation', 'approval_sha256', 'claimed_at')
_EVENT_COLUMNS = ('event_ref', 'event_kind', 'from_revision', 'to_revision',
                  'inbox_event_digest', 'data', 'created_at')
_MESSAGE_COLUMNS = ('message_key', 'session_revision', 'generation', 'phase', 'payload', 'actions',
                    'expires_at', 'state', 'provider_id', 'attempted_at')
_EPOCH_COLUMNS = ('epoch_id', 'purpose', 'phase', 'config', 'policy_revision', 'outcome', 'created_at', 'updated_at')


def at(seconds):
    return BASE + timedelta(seconds=seconds)


def event_row(reference, kind, before, after, data, stamp, inbox=None):
    return dict(event_ref=reference, event_kind=kind, from_revision=before,
                to_revision=after, data=deepcopy(data), created_at=stamp, inbox_event_digest=inbox)


def reseal_transition(event):
    data = event['data']
    data['request_sha256'] = _hash(dict(revision=event['from_revision'], phase=data['phase'],
        generation=data['generation'], state=data['state'], event_kind=event['event_kind'],
        inbox=event['inbox_event_digest']))


class OriginStore:
    """Bound SQL fixture, including readonly transaction ordering and row shape."""
    def __init__(self):
        self.session, self.claim, self.epochs = None, None, []
        self.events, self.inbox, self.messages, self.presentations = [], {}, {}, {}
        self.reads, self.transactions = [], 0

    @contextmanager
    def owner_transaction(self):
        self.transactions += 1
        yield self

    def execute(self, sql, params=None):
        self.reads.append((sql, params))
        if sql == 'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY':
            self.rows = []
            return
        if not sql.startswith('SELECT ') or params[0] != SESSION:
            raise AssertionError('Only bounded readonly origin queries are permitted')
        if 'FROM nexus_v7_test.v8_session_sessions ' in sql:
            row = deepcopy(self.session)
            for key in ('confirmed_at', 'expires_at', 'created_at', 'updated_at'):
                row[key] = datetime.fromisoformat(row[key])
            self.rows = [tuple(row[name] for name in _STATE_COLUMNS)]
        elif 'FROM nexus_v7_test.v8_session_booking_claims ' in sql:
            row = deepcopy(self.claim)
            for key in ('claimed_at', 'verified_at'):
                if row[key] is not None:
                    row[key] = datetime.fromisoformat(row[key])
            self.rows = [tuple(row[name] for name in _CLAIM_COLUMNS)]
        elif 'FROM nexus_v7_test.v8_session_epochs ' in sql:
            self.rows = [tuple(epoch[name] for name in _EPOCH_COLUMNS) for epoch in self.epochs][:129]
        elif 'FROM nexus_v7_test.v8_session_inbox ' in sql:
            self.rows = [(digest, *self.inbox[digest]) for digest in params[1] if digest in self.inbox]
        elif 'FROM nexus_v7_test.v8_session_outbox ' in sql:
            self.rows = [tuple(self.messages[key][name] for name in _MESSAGE_COLUMNS)
                         for key in params[1] if key in self.messages]
        elif 'FROM nexus_v7_test.v8_session_events ' in sql:
            if sql.startswith('SELECT event_ref,event_kind,data_json '):
                self.rows = [(ref, 'MESSAGE_PRESENTATION', self.presentations[ref])
                             for ref in params[1] if ref in self.presentations]
                return
            values = self.events
            if "event_kind IN ('BOOKING_CLAIMED','BOOKING_RESULT','BOOKING_RECONCILED')" in sql:
                values = [event for event in values if event['event_kind'] in
                          ('BOOKING_CLAIMED', 'BOOKING_RESULT', 'BOOKING_RECONCILED')]
            elif "event_kind IN ('BOOKING_CLAIMED','BOOKING_RESULT')" in sql:
                values = [event for event in values if event['event_kind'] in ('BOOKING_CLAIMED', 'BOOKING_RESULT')]
            elif 'to_revision=%s AND from_revision<to_revision' in sql:
                values = [event for event in values if event['to_revision'] == params[1]
                          and event['from_revision'] < event['to_revision']]
            elif "event_kind='EPOCH_RECONCILED'" in sql and "data_json->>'epoch_id'=%s" in sql:
                values = [event for event in values if event['event_kind'] == 'EPOCH_RECONCILED'
                          and event['data'].get('epoch_id') == params[1]]
            elif "data_json->>'epoch_id'=%s" in sql:
                values = [event for event in values if event['event_kind'] in ('EPOCH_CLAIMED', 'EPOCH_RECORDED')
                          and event['data'].get('epoch_id') == params[1]]
            elif 'inbox_event_digest=ANY(%s)' in sql:
                values = [event for event in values if event['inbox_event_digest'] in params[1]]
                values = sorted(values, key=lambda row: (row['to_revision'], row['event_ref']))
            else:
                raise AssertionError('Unrecognized event query')
            if 'ORDER BY created_at,event_ref' in sql:
                values = sorted(values, key=lambda row: (row['created_at'], row['event_ref']))
            if 'LIMIT ' in sql:
                values = values[:int(sql.rsplit('LIMIT ', 1)[1])]
            self.rows = [tuple(event[name] for name in _EVENT_COLUMNS) for event in values]
        else:
            raise AssertionError('Unexpected evidence query')

    def fetchall(self):
        return deepcopy(self.rows)

    def fetchone(self):
        return deepcopy(self.rows[0]) if self.rows else None


def historical_fixture():
    """A synthetic native V8 history using the production signing/reducer code."""
    store = OriginStore()
    binding = dict(clinic_id='origin-ci', calendar_id='isolated-origin-ci-calendar',
        sender_digest=sender_digest(digest_key=KEY, clinic_id='origin-ci', sender=PATIENT),
        patient_sender=PATIENT, professional_sender=PATIENT, phone_id=PHONE,
        professional_id='origin-professional', unit_id='origin-unit')
    immutable = dict(session_id=SESSION, binding=binding,
        answers=dict(motive='avaliacao_ficticia', visit='primeira_consulta', exams='sim',
                     exam_kind='radiografia_ficticia'), audio_enabled=False,
        confirmed_at=at(-3600).isoformat(), expires_at=at(82800).isoformat(), self_review_approved=True)
    session = dict(immutable, **binding, binding_hash=_hash(immutable), phase='OFFERED',
        generation=1, revision=1, state=initial_state(), source_run_id=None, carried_run_id=None,
        source_revision=None, source_state_sha256=None, carried_state_sha256=None,
        created_at=at(-1800).isoformat(), updated_at=at(0).isoformat())
    session['state'].update(options=[dict(slot_id='origin-slot', start=at(7200).isoformat(), end=at(9000).isoformat())],
                            offer_expires_at=at(300).isoformat())
    for index, (kind, action, role, delay) in enumerate((
        ('offer', 'SELECT', 'PATIENT', 10), ('patient_review', 'CONFIRM', 'PATIENT', 20),
        ('professional_review', 'APPROVE', 'PROFESSIONAL_TEST', 30))):
        plan = build_message(session, kind, KEY, PATIENT)
        choice = next(item for item in plan['actions'] if item['action'] == action)
        provider = 'wamid.origin.prompt' + str(index)
        store.messages[plan['message_key']] = dict(deepcopy(plan), state='ACCEPTED', provider_id=provider,
            attempted_at=at(delay-5), generation=session['generation'], phase=session['phase'],
            session_revision=session['revision'])
        event = dict(id='wamid.origin.action'+str(index), type='interactive', timestamp=str(int(at(delay).timestamp())),
            context={'id': provider}, interactive={'type': 'button_reply',
            'button_reply': {'id': choice['token'], 'title': 'Untrusted title'}}, **{'from': PATIENT})
        raw = json.dumps({'object': 'whatsapp_business_account', 'entry': [{'changes': [{'field': 'messages',
            'value': {'messaging_product': 'whatsapp', 'metadata': {'phone_number_id': PHONE}, 'messages': [event]}}]}]}).encode()
        signature = 'sha256=' + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
        parsed = inspect_incoming(raw, signature, app_secret=SECRET, digest_key=KEY,
            clinic_id=binding['clinic_id'], phone_id=PHONE, sender=PATIENT, now=at(delay+1))
        digest = parsed['event_digest']
        store.inbox[digest] = (raw, signature)
        transition = action_transition(session, role=role, action=action, event_digest=digest,
            choice=choice['choice'], occurred_at=at(delay), now=at(delay+1))
        data = dict(from_phase=session['phase'], phase=transition['phase'], generation=transition['generation'],
                    state=deepcopy(transition['state']))
        journal = event_row('input:'+digest, 'ACTION_'+action, session['revision'], session['revision']+1,
                            data, at(delay+1), digest)
        reseal_transition(journal)
        store.events.append(journal)
        session.update(transition, revision=session['revision']+1, updated_at=at(delay+1).isoformat())
    approved = deepcopy(session)
    slot = session['state']['options'][0]
    state = session['state']
    identity = _hash([SESSION, session['binding_hash'], session['generation'], slot,
        state['selection_event_digest'], state['confirmation_event_digest'], state['professional_event_digest']])
    epoch_id, run_id, operation_ref = 'v8epoch-'+identity[:32], 'nia-v6-v7-epoch-'+identity[:24], 'v8book-'+identity[:32]
    intent = WriteIntent(binding['clinic_id'], binding['calendar_id'], binding['professional_id'], binding['unit_id'],
        run_id+':'+operation_ref, operation_ref, 'create', at(7200), at(9000))
    claim = dict(run_id=run_id, operation_ref=operation_ref, status='CONFIRMED', event_id=intent.event_id,
        verified_at=at(58).isoformat(), generation=1,
        approval_sha256=_hash(dict(binding_hash=session['binding_hash'], generation=1, state=session['state'])),
        claimed_at=at(40).isoformat())
    config = dict(run_id=run_id, operation_ref=operation_ref, session_binding_hash=session['binding_hash'],
        selected_slot=deepcopy(slot), legacy_config=dict(run_id=run_id, offer_ref=epoch_id, recipient=PATIENT,
            service_id='solo-test', slot_id=slot['slot_id'], start=slot['start'], end=slot['end'],
            opens_at=at(35).isoformat(), closes_at=at(635).isoformat(), authority_until=at(665).isoformat(),
            calendar_summary='NEXUS — Testes'))
    store.epochs = [dict(epoch_id=epoch_id, purpose='BOOKING', phase='CLOSED', config=config,
                        policy_revision=7, outcome='CONFIRMED', created_at=at(36), updated_at=at(61.9))]
    original_claim = dict(claim, status='CLAIMED', event_id=None, verified_at=None)
    before = session['revision']
    store.events.extend([
        event_row('epoch-claim:'+epoch_id, 'EPOCH_CLAIMED', before, before,
                  dict(epoch_id=epoch_id, purpose='BOOKING', config=config), at(37)),
        event_row(_hash([epoch_id, 'booking_claim']), 'BOOKING_CLAIMED', before, before+1,
                  dict(claim=original_claim), at(41)),
        event_row(_hash([epoch_id, 'booking_verified']), 'BOOKING_RESULT', before+1, before+2,
                  dict(claim=claim), at(59)),
    ])
    previous = 'CLAIMED'
    steps = ('PROVISION_ATTEMPTED', 'PREPARED', 'START_ATTEMPTED', 'RUNNING', 'EXECUTE_ATTEMPTED', 'STOP_ATTEMPTED', 'CLOSED')
    for step, delay in zip(steps, (42, 44, 46, 48, 50, 60, 62)):
        policy_revision = None if step == 'PROVISION_ATTEMPTED' else 7
        outcome = 'CONFIRMED' if step == 'CLOSED' else None
        data = dict(epoch_id=epoch_id, from_phase=previous, phase=step,
                    policy_revision=policy_revision, outcome=outcome)
        ref = 'epoch-result:' + _hash(dict(epoch_id=epoch_id, phase=step, policy_revision=policy_revision, outcome=outcome))
        revision = before+2 if step in ('STOP_ATTEMPTED', 'CLOSED') else before+1
        store.events.append(event_row(ref, 'EPOCH_RECORDED', revision, revision, data, at(delay)))
        previous = step
    session['state']['booking'] = {key: claim[key] for key in ('status', 'run_id', 'operation_ref', 'event_id', 'verified_at')}
    session.update(phase='BOOKED', revision=before+2, updated_at=at(59).isoformat())
    plan = build_message(session, 'confirmed', KEY, PATIENT)
    store.messages[plan['message_key']] = dict(deepcopy(plan), state='ACCEPTED', provider_id='wamid.origin.confirmed',
        attempted_at=at(65), generation=1, phase='BOOKED', session_revision=session['revision'])
    store.session, store.claim = session, claim
    return store, approved


class BookingOriginTests(unittest.TestCase):
    def setUp(self):
        self.store, self.approved = historical_fixture()
        self.now = at(4*86400)

    def load(self, **overrides):
        args = dict(app_secret=SECRET, digest_key=KEY, now=self.now, enabled=True)
        args.update(overrides)
        return load_booking_origin(self.store, SESSION, **args)

    def kind(self, kind):
        return next(event for event in self.store.events if event['event_kind'] == kind)

    def message(self, kind):
        return next(receipt for key, receipt in self.store.messages.items() if key.startswith(kind+':'))

    def test_completed_history_survives_expired_original_session_without_reopening_anything(self):
        before = deepcopy((self.store.session, self.store.claim, self.store.events, self.store.epochs, self.store.messages))
        result = self.load()
        self.assertIsInstance(result, BookingOrigin)
        self.assertEqual(result.booking_id, self.store.claim['run_id']+':'+self.store.claim['operation_ref'])
        self.assertNotEqual(result.booking_id, SESSION)
        self.assertEqual((result.professional_event_at, result.patient_confirmation_at), (at(30), at(20)))
        self.assertEqual(result.patient_notice_id, 'wamid.origin.confirmed')
        self.assertEqual(result.booked_revision, 6)
        self.assertEqual(self.store.transactions, 1)
        self.assertEqual(self.store.reads[0][0], 'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        self.assertTrue(all(sql.startswith('SELECT ') for sql, _ in self.store.reads[1:]))
        self.assertEqual(before, (self.store.session, self.store.claim, self.store.events, self.store.epochs, self.store.messages))

    def test_disabled_and_invalid_input_perform_no_database_work(self):
        for value in (False, None, 'YES', 1, 0):
            self.assertIsNone(self.load(enabled=value))
        self.assertIsNone(load_booking_origin(self.store, 'bad id', app_secret=SECRET, digest_key=KEY, now=self.now, enabled=True))
        self.assertIsNone(self.load(digest_key=b'short'))
        self.assertEqual(self.store.transactions, 0)

    def test_frozen_origin_omits_private_fields_from_repr(self):
        result = self.load()
        self.assertIsNotNone(result)
        with self.assertRaises(FrozenInstanceError):
            result.event_id = 'other'
        for private in (PATIENT, PHONE, result.calendar_id, result.patient_notice_id, result.operation_ref):
            self.assertNotIn(private, repr(result))
        self.assertIsInstance(result.answers, tuple)

    def test_status_bookkeeping_does_not_change_original_identity_or_approval(self):
        original = self.load()
        self.store.session['revision'] += 3
        self.store.session['state'].update(last_user_at=at(2*86400).isoformat(), status_event_digest='f'*64)
        self.assertEqual(self.load(), original)

    def test_current_binding_or_original_answers_cannot_be_changed(self):
        for mutate in (lambda s: s.update(calendar_id='foreign-calendar'),
                       lambda s: s['binding'].update(professional_sender='5511888888888'),
                       lambda s: s['answers'].update(motive='limpeza_ficticia'),
                       lambda s: s.update(binding_hash='0'*64),
                       lambda s: s.update(generation=2),
                       lambda s: s.update(phase='HOLD'),
                       lambda s: s.update(audio_enabled=True)):
            with self.subTest(mutate=mutate):
                self.setUp(); mutate(self.store.session)
                self.assertIsNone(self.load())

    def test_confirmed_claim_and_exact_session_projection_are_required(self):
        for field, value in (('status', 'UNKNOWN'), ('generation', 9), ('event_id', 'another'),
                             ('approval_sha256', '0'*64), ('run_id', 'nia-v6-foreign'),
                             ('verified_at', None), ('operation_ref', 'wrong')):
            with self.subTest(field=field):
                self.setUp(); self.store.claim[field] = value
                self.assertIsNone(self.load())

    def test_booked_fact_requires_both_unique_original_booking_events(self):
        for case in ('missing_claim', 'missing_result', 'duplicate', 'revision_gap', 'changed_payload', 'foreign_ref'):
            with self.subTest(case=case):
                self.setUp()
                claim, result = self.kind('BOOKING_CLAIMED'), self.kind('BOOKING_RESULT')
                if case == 'missing_claim': self.store.events.remove(claim)
                if case == 'missing_result': self.store.events.remove(result)
                if case == 'duplicate': self.store.events.append(deepcopy(result))
                if case == 'revision_gap': result['from_revision'] += 1
                if case == 'changed_payload': result['data']['claim']['event_id'] = 'other'
                if case == 'foreign_ref': claim['event_ref'] = 'foreign-reference'
                self.assertIsNone(self.load())

    def test_approved_predecessor_must_be_actual_immutable_state_and_hash(self):
        for case in ('missing', 'phase', 'hash', 'state', 'booked_projection', 'future'):
            with self.subTest(case=case):
                self.setUp(); event = self.kind('ACTION_APPROVE')
                if case == 'missing': self.store.events.remove(event)
                if case == 'phase': event['data']['phase'] = 'AWAITING_PROFESSIONAL'; reseal_transition(event)
                if case == 'hash': event['data']['request_sha256'] = '0'*64
                if case == 'state': event['data']['state']['last_user_at'] = at(32).isoformat(); reseal_transition(event)
                if case == 'booked_projection': self.store.session['state']['professional_expires_at'] = at(5000).isoformat()
                if case == 'future': event['created_at'] = at(45)
                self.assertIsNone(self.load())

    def test_each_signed_action_requires_the_real_transition_row(self):
        for label in ('ACTION_SELECT', 'ACTION_CONFIRM', 'ACTION_APPROVE'):
            for case in ('missing', 'role', 'inbox', 'state'):
                with self.subTest(label=label, case=case):
                    self.setUp(); event = self.kind(label)
                    if case == 'missing': self.store.events.remove(event)
                    if case == 'role': event['event_kind'] = 'INPUT_IGNORED'; reseal_transition(event)
                    if case == 'inbox': event['inbox_event_digest'] = '0'*64; reseal_transition(event)
                    if case == 'state': event['data']['state']['selected_slot'] = 'foreign'; reseal_transition(event)
                    self.assertIsNone(self.load())

    def test_signed_envelope_tampering_or_wrong_scope_is_denied(self):
        for case in ('signature', 'bytes', 'sender', 'phone', 'event_id', 'token', 'plain_yes', 'timestamp'):
            with self.subTest(case=case):
                self.setUp(); digest = self.store.session['state']['professional_event_digest']
                raw, signature = self.store.inbox[digest]
                if case == 'signature': signature = 'sha256='+'0'*64
                elif case == 'bytes': raw += b' '
                else:
                    value = json.loads(raw)
                    body = value['entry'][0]['changes'][0]['value']; event = body['messages'][0]
                    if case == 'sender': event['from'] = '5511888888888'
                    if case == 'phone': body['metadata']['phone_number_id'] = '999999'
                    if case == 'event_id': event['id'] = 'wamid.other'
                    if case == 'token': event['interactive']['button_reply']['id'] = self.message('patient_review')['actions'][0]['token']
                    if case == 'plain_yes': event.pop('interactive'); event.update(type='text', text={'body': 'sim'})
                    if case == 'timestamp': event['timestamp'] = str(int(at(90).timestamp()))
                    raw = json.dumps(value).encode(); signature = 'sha256='+hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
                self.store.inbox[digest] = (raw, signature)
                self.assertIsNone(self.load())

    def test_prompts_need_canonical_accepted_receipts(self):
        for field, value in (('state', 'UNKNOWN'), ('state', 'ATTEMPTED'), ('provider_id', None),
                             ('attempted_at', at(40)), ('session_revision', 99), ('generation', 2), ('phase', 'BOOKED')):
            with self.subTest(field=field, value=value):
                self.setUp(); self.message('patient_review')[field] = value
                self.assertIsNone(self.load())
        self.setUp(); self.message('professional_review')['payload']['interactive']['body']['text'] += ' altered'
        self.assertIsNone(self.load())

    def test_epoch_must_be_exact_closed_known_original_execution(self):
        for field, value in (('phase', 'HOLD'), ('phase', 'EXECUTE_ATTEMPTED'), ('outcome', 'UNKNOWN'),
                             ('outcome', {'prior': 'UNKNOWN', 'cleanup': 'CONFIRMED'}),
                             ('policy_revision', None), ('purpose', 'AVAILABILITY'), ('epoch_id', 'wrong')):
            with self.subTest(field=field):
                self.setUp(); self.store.epochs[0][field] = value
                self.assertIsNone(self.load())
        self.setUp(); other = deepcopy(self.store.epochs[0]); other.update(epoch_id='another', purpose='REFRESH', phase='HOLD')
        self.store.epochs.append(other)
        self.assertIsNone(self.load())

    def test_epoch_journal_requires_stop_and_closed_without_hiding_uncertainty(self):
        for phase in ('EXECUTE_ATTEMPTED', 'STOP_ATTEMPTED', 'CLOSED'):
            with self.subTest(phase=phase):
                self.setUp()
                target = next(event for event in self.store.events if event['data'].get('phase') == phase)
                self.store.events.remove(target)
                self.assertIsNone(self.load())
        self.setUp()
        target = next(event for event in self.store.events if event['data'].get('phase') == 'CLOSED')
        target['data']['from_phase'] = 'HOLD'
        self.assertIsNone(self.load())

    def test_actual_execution_time_must_have_had_current_professional_authority(self):
        self.store.epochs[0]['config']['legacy_config']['closes_at'] = at(49).isoformat()
        self.assertIsNone(self.load())
        self.setUp()
        target = next(event for event in self.store.events if event['data'].get('phase') == 'EXECUTE_ATTEMPTED')
        target['created_at'] = at(100)
        self.assertIsNone(self.load())

    def test_consistent_late_execution_still_cannot_outlive_the_original_epoch_grant(self):
        # Keep the immutable approval, claim binding, journal order and final
        # receipt internally consistent. Only the real recorded execution has
        # slipped past the original finite grant, which must not be renewed by
        # verifying that history much later.
        self.store.claim['verified_at'] = at(658).isoformat()
        self.store.session['state']['booking']['verified_at'] = at(658).isoformat()
        self.store.session['updated_at'] = at(659).isoformat()
        result = self.kind('BOOKING_RESULT')
        result['data']['claim'] = deepcopy(self.store.claim)
        result['created_at'] = at(659)
        for event in self.store.events:
            phase = event['data'].get('phase')
            if phase in ('EXECUTE_ATTEMPTED', 'STOP_ATTEMPTED', 'CLOSED'):
                event['created_at'] += timedelta(seconds=600)
        self.store.epochs[0]['updated_at'] += timedelta(seconds=600)
        self.message('confirmed')['attempted_at'] += timedelta(seconds=600)
        self.assertIsNone(self.load())

    def test_confirmation_to_patient_is_separate_required_accepted_fact(self):
        for case in ('missing', 'unknown', 'wrong_provider', 'wrong_payload', 'before_booking', 'future', 'wrong_revision'):
            with self.subTest(case=case):
                self.setUp(); receipt = self.message('confirmed')
                if case == 'missing': self.store.messages.pop(receipt['message_key'])
                if case == 'unknown': receipt['state'] = 'UNKNOWN'
                if case == 'wrong_provider': receipt['provider_id'] = 'invalid'
                if case == 'wrong_payload': receipt['payload']['text']['body'] += ' altered'
                if case == 'before_booking': receipt['attempted_at'] = at(57)
                if case == 'future': receipt['attempted_at'] = self.now+timedelta(seconds=1)
                if case == 'wrong_revision': receipt['session_revision'] = 4
                self.assertIsNone(self.load())

    def attach_media(self, kind):
        receipt = self.message(kind)
        descriptor = {**PRESENTATION, 'expires_at': '2006-01-01T00:00:00.000000Z'}
        if receipt['payload']['type'] == 'interactive':
            receipt['payload']['interactive']['header'] = {'type': 'image', 'image': {'id': descriptor['media_id']}}
        else:
            caption = receipt['payload'].pop('text')['body']
            receipt['payload'].update(type='image', image={'id': descriptor['media_id'], 'caption': caption})
        seal = seal_presentation(SESSION, {**receipt, 'presentation': descriptor}, digest_key=KEY)
        self.store.presentations[presentation_event_ref(receipt['message_key'])] = dict(
            message_key=receipt['message_key'], presentation=descriptor, presentation_hmac=seal)

    def test_historical_nia_images_require_original_owner_seals_but_not_fresh_media(self):
        for kind in ('offer', 'patient_review', 'professional_review', 'confirmed'):
            self.attach_media(kind)
        self.assertIsInstance(self.load(), BookingOrigin)
        reference = presentation_event_ref(self.message('confirmed')['message_key'])
        self.store.presentations[reference]['presentation_hmac'] = '0'*64
        self.assertIsNone(self.load())

    def test_future_persisted_facts_and_private_exceptions_fail_closed(self):
        self.assertIsNone(self.load(now=at(64)))
        self.assertIsNone(self.load(now=datetime(2026, 11, 20)))
        class Failing:
            def owner_transaction(self):
                raise RuntimeError('secret-do-not-export')
        self.assertIsNone(load_booking_origin(Failing(), SESSION, app_secret=SECRET, digest_key=KEY, now=self.now, enabled=True))


if __name__ == '__main__':
    unittest.main()
