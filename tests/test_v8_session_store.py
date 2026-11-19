"""Private-session storage tests; no WhatsApp, Calendar or live-run effects.

The PostgreSQL cases accept ONLY v7_disposable. Run them serially with the other
database suites: their synthetic legacy fixtures truncate the disposable schema.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
from threading import Barrier
import unittest
from unittest.mock import patch

from scripts.v7_conversation import Conversation, to_dict
from scripts.v8_private_resume import resumed_conversation, source_state_sha256
from scripts.v8_session_flow import action_transition, offer_transition
from scripts.v8_session_protocol import build_message, inspect_incoming, sender_digest
from scripts.v8_session_presentation import presentation_event_ref, resolve_presentation
from tests.test_v8_session_presentation import PRESENTATION
from scripts.v8_session_store import (
    V8SessionStore, SessionStoreUnavailable, _Denied, _context, _hash,
    _no_credentials, _time, _validate_binding, _validate_state, initial_state,
)


ROOT = Path(__file__).resolve().parents[1]
DSN = os.environ.get('NEXUS_V7_DISPOSABLE_TEST_DSN')
RUNTIME_DSN = os.environ.get('NEXUS_V7_DISPOSABLE_RUNTIME_DSN')
SESSION = 'v8s-disposable-session'
SOURCE = 'nia-v6-v7-v8-session-source'
CARRIED = 'nia-v6-v7-v8-session-carried'
CLINIC = 'v8-session-disposable'
CALENDAR = 'v8-session-isolated-calendar'
KEY = b'synthetic-session-storage-key-32'
DIGEST = sender_digest(digest_key=KEY, clinic_id=CLINIC, sender='5511995814886')
BINDING = dict(clinic_id=CLINIC, sender_digest=DIGEST, calendar_id=CALENDAR,
    patient_sender='5511995814886', professional_sender='5511995814886',
    phone_id='1368227223044885', professional_id='synthetic-professional', unit_id='synthetic-unit')
ANSWERS = (('motive', 'avaliacao_ficticia'), ('visit', 'primeira_consulta'),
           ('exams', 'sim'), ('exam_kind', 'radiografia_ficticia'))
BOOKING_RUN = 'nia-v6-v7-epoch-' + 'a' * 24
OPERATION = 'v8book-synthetic-operation'


def digest(label):
    return hashlib.sha256(label.encode()).hexdigest()


def original():
    return Conversation(stage='ready', phase='text', revision=21, audio_enabled=False,
        answers=ANSWERS, greeting_digest='c' * 64, opening_audio_first=True)


class SessionPureTests(unittest.TestCase):
    def test_state_and_signed_protocol_utc_formats_are_accepted_exactly(self):
        self.assertEqual(_time('2026-11-19T15:00:00+00:00'), _time('2026-11-19T15:00:00.000000Z'))
        self.assertEqual(_time('2026-11-19T15:00:00.123456+00:00'), _time('2026-11-19T15:00:00.123456Z'))
        for value in ('2026-11-19T15:00:00', '2026-11-19T12:00:00-03:00',
                      '2026-11-19 15:00:00+00:00', '2026-11-19T15:00:00Z'):
            with self.subTest(value=value), self.assertRaises(_Denied): _time(value)

    def test_disabled_and_missing_authority_never_open_a_connection(self):
        for enabled, authority in ((False, True), (True, False)):
            store = V8SessionStore(lambda: self.fail('unexpected connection'),
                current_authority=lambda: authority, enabled=enabled)
            self.assertEqual(store.claim_message(SESSION, 'message')['status'], 'DENIED')
            with self.assertRaises(SessionStoreUnavailable):
                store.snapshot(SESSION)

    def test_receipt_read_defaults_to_legacy_and_owner_metadata_never_falls_back(self):
        now = datetime.now(timezone.utc)
        payload = {'type':'image','image':{'id':PRESENTATION['media_id'],'caption':'Synthetic fixture'}}
        row = ('resume:0:test',0,0,'NEEDS_OFFER','a'*64,payload,[],'b'*64,None,
               'ACCEPTED','wamid.synthetic',now,now,now)
        class ReceiverCursor:
            def __init__(self): self.queries=[]
            def execute(self, sql, args):
                self.queries.append(sql)
                if 'v8_session_events' in sql:
                    raise PermissionError('Owner-only history unavailable to receiver')
            def fetchall(self): return [row]
        cur = ReceiverCursor()
        store = V8SessionStore(lambda: self.fail('unexpected connection'),
            current_authority=lambda:True,enabled=True)
        with patch.object(store,'_read',side_effect=lambda read:read(cur)):
            receipts = store.list_messages(SESSION)
            self.assertEqual(receipts[0]['payload'],payload)
            self.assertNotIn('presentation',receipts[0])
            self.assertNotIn('presentation_hmac',receipts[0])
            self.assertEqual(len(cur.queries),1)
            self.assertIn('v8_session_outbox',cur.queries[0])
            with self.assertRaises(PermissionError):
                store.list_messages(SESSION,with_presentation=True)
            self.assertIn('v8_session_events',cur.queries[-1])

    def test_identity_is_exact_positive_and_the_explicit_solo_test(self):
        _validate_binding(dict(BINDING))
        for change in ({'calendar_id': 'primary'}, {'professional_sender': ''},
                       {'patient_sender': '5511000000000'}, {'phone_id': ''},
                       {'sender_digest': 'not-a-digest'}, {'unexpected': 'field'}):
            with self.subTest(change=tuple(change)), self.assertRaises(_Denied):
                _validate_binding(dict(BINDING, **change))

    def test_state_requires_aware_canonical_intervals_and_distinct_role_proofs(self):
        state = initial_state()
        now = datetime.now(timezone.utc).replace(microsecond=0)
        state.update(options=[dict(slot_id='slot-1', start=now.isoformat(),
            end=(now + timedelta(minutes=30)).isoformat())], offer_expires_at=now.isoformat())
        _validate_state(state, 'OFFERED')
        for mutation in ('naive', 'duration', 'duplicate', 'same-proof', 'missing-field'):
            changed = deepcopy(state)
            if mutation == 'naive': changed['options'][0]['start'] = '2026-11-19T17:00:00'
            if mutation == 'duration': changed['options'][0]['end'] = (now + timedelta(minutes=15)).isoformat()
            if mutation == 'duplicate': changed['options'].append(deepcopy(changed['options'][0]))
            if mutation == 'same-proof':
                changed.update(selection_event_digest='e' * 64, confirmation_event_digest='e' * 64)
            if mutation == 'missing-field': del changed['last_user_at']
            with self.subTest(mutation=mutation), self.assertRaises(_Denied):
                _validate_state(changed, 'OFFERED')

    def test_message_context_ignores_transport_bookkeeping_but_pins_selection(self):
        snapshot = dict(phase='NEEDS_OFFER', generation=0, state=initial_state())
        expected = _context(snapshot)
        snapshot['state'].update(last_user_at='2026-11-19T15:00:00+00:00', transport_note='checked')
        self.assertEqual(_context(snapshot), expected)
        snapshot['state']['selected_slot'] = 'another-slot'
        self.assertNotEqual(_context(snapshot), expected)

    def test_epoch_journal_rejects_nested_credentials_but_accepts_envelope_hash(self):
        _no_credentials(dict(credential_version='a' * 64,
            credential_expires_at='2026-11-19T15:00:00+00:00', status='ELIGIBLE'))
        for name in ('access_token', 'dsn', 'app_secret', 'password'):
            with self.subTest(name=name), self.assertRaises(_Denied):
                _no_credentials({'nested': [{name: 'never-persist-this'}]})


@unittest.skipUnless(DSN, 'Disposable PostgreSQL DSN not configured')
class SessionPgTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.psycopg = psycopg
        with psycopg.connect(DSN, autocommit=True) as conn:
            if conn.execute('SELECT current_database()').fetchone() != ('v7_disposable',):
                raise RuntimeError('Refusing non-disposable database')
            if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname='nexus_v6_runtime'").fetchone():
                conn.execute('CREATE ROLE nexus_v6_runtime NOLOGIN')
            for filename in ('v6_independent_test_schema.sql', 'v7_conversation.sql',
                    'v8_solo_audio_delivery.sql', 'v8_solo_medical_approval.sql',
                    'v8_resume.sql', 'v8_durable_session.sql'):
                conn.execute((ROOT / 'migrations' / filename).read_text())

    def connect(self):
        conn = self.psycopg.connect(DSN, autocommit=False,
            options='-c statement_timeout=5000 -c lock_timeout=3000')
        if conn.execute('SELECT current_database()').fetchone() != ('v7_disposable',):
            conn.close()
            raise RuntimeError('Refusing non-disposable owner database')
        conn.commit()
        return conn

    def runtime_connect(self):
        conn = self.psycopg.connect(RUNTIME_DSN or DSN, autocommit=False,
            options='-c statement_timeout=5000 -c lock_timeout=3000')
        if conn.execute('SELECT current_database()').fetchone() != ('v7_disposable',):
            conn.close()
            raise RuntimeError('Refusing non-disposable receiver database')
        conn.execute('SET ROLE nexus_v6_runtime')
        conn.commit()
        return conn

    def sql(self, statement, args=()):
        with self.connect() as conn:
            cur = conn.execute(statement, args)
            return cur.fetchall() if cur.description else []

    def now(self):
        return self.sql('SELECT clock_timestamp()')[0][0]

    def setUp(self):
        self.sql('TRUNCATE nexus_v6_test.runs CASCADE')
        self.allowed = True
        self.confirmed_at = self.now() - timedelta(hours=2)
        self.original_doc = to_dict(original())
        self.carried_doc = to_dict(resumed_conversation(self.original_doc))
        for run, center in ((SOURCE, self.confirmed_at), (CARRIED, self.now() - timedelta(minutes=30))):
            self.sql('INSERT INTO nexus_v6_test.runs (run_id,clinic_id,calendar_id,opens_at,closes_at,'
                'authority_until,fence_state,relay_enabled,consent_current,calendar_exclusive) '
                "VALUES(%s,%s,%s,%s,%s,%s,'CLOSED',FALSE,TRUE,TRUE)",
                (run, CLINIC, CALENDAR, center - timedelta(minutes=10),
                 center + timedelta(minutes=10), center + timedelta(minutes=15)))
            self.sql('INSERT INTO nexus_v7_test.conversations '
                '(run_id,clinic_id,sender_digest,state_json) VALUES(%s,%s,%s,%s::jsonb)',
                (run, CLINIC, DIGEST, json.dumps(self.original_doc if run == SOURCE else self.carried_doc)))
        for revision, stage, kind, provider, delivery in (
                (1, 'welcome', 'audio', 'wamid.synthetic-opening', 'DELIVERED'),
                (19, 'review_exam_kind', 'text', 'wamid.synthetic-final', None)):
            self.sql('INSERT INTO nexus_v7_test.outbox (run_id,clinic_id,sender_digest,revision,stage,kind,'
                'payload_digest,state,provider_id,claimed_at,completed_at,delivery_state) '
                "VALUES(%s,%s,%s,%s,%s,%s,%s,'ACCEPTED',%s,%s,%s,%s)",
                (SOURCE, CLINIC, DIGEST, revision, stage, kind, 'e' * 64,
                 provider, self.confirmed_at - timedelta(minutes=1), self.confirmed_at, delivery))
        self.sql('INSERT INTO nexus_v7_test.inbox '
            '(run_id,clinic_id,sender_digest,event_digest,prompt_revision,choice,created_at) '
            "VALUES(%s,%s,%s,%s,19,'1',%s)", (SOURCE, CLINIC, DIGEST, 'f' * 64, self.confirmed_at))
        self.sql('INSERT INTO nexus_v7_test.intake_resumptions (target_run_id,source_run_id,clinic_id,'
            'sender_digest,calendar_id,source_revision,source_state_sha256,target_state_sha256,transferred_at) '
            "VALUES(%s,%s,%s,%s,%s,21,%s,%s,clock_timestamp()-interval '30 minutes')",
            (CARRIED, SOURCE, CLINIC, DIGEST, CALENDAR,
             source_state_sha256(self.original_doc), _hash(self.carried_doc)))
        self.sql('INSERT INTO nexus_v6_test.offers '
            '(run_id,clinic_id,sender_digest,offer_ref,expires_at,options_json) '
            "VALUES(%s,%s,%s,'expired-old-offer',clock_timestamp()-interval '10 minutes','[]')",
            (CARRIED, CLINIC, DIGEST))

    def store(self, connect=None, authority=None):
        return V8SessionStore(connect or self.connect,
            current_authority=authority or (lambda: self.allowed), enabled=True)

    def adopt(self, session_id=SESSION, **changes):
        args = dict(source_run_id=SOURCE, carried_run_id=CARRIED,
            expected_source_revision=21, expected_source_sha256=source_state_sha256(self.original_doc),
            binding=dict(BINDING), self_review_approved=True)
        args.update(changes)
        return self.store().adopt_legacy_once(session_id, **args)

    def session(self):
        return self.store().snapshot(SESSION)

    def inbox(self, label):
        value = digest(label)
        result = self.store().enqueue_raw(SESSION, raw=json.dumps({'synthetic': label}).encode(),
            signature='sha256=' + 'a' * 64, event_digest=value)
        self.assertIn(result['status'], ('ENQUEUED', 'ALREADY_ENQUEUED'))
        return value

    def commit(self, transition, event_ref, inbox=None, snapshot=None):
        snap = snapshot or self.session()
        return self.store().commit_transition(SESSION, expected_revision=snap['revision'],
            event_ref=event_ref, inbox_event_digest=inbox, **transition)

    def ready(self):
        self.assertEqual(self.adopt()['status'], 'ADOPTED')
        snap = self.session()
        state = deepcopy(snap['state']); state['last_user_at'] = self.now().isoformat()
        event = self.inbox('real-fresh-user-fixture')
        result = self.commit(dict(phase=snap['phase'], generation=0, state=state), 'window', event)
        self.assertEqual(result['status'], 'COMMITTED')
        return self.session()

    def offer(self):
        snapshot = self.session()
        now = self.now()
        start = (now + timedelta(hours=2)).replace(second=0, microsecond=0)
        slots = [dict(slot_id='synthetic-slot-' + str(i), start=(start + timedelta(minutes=30*i)).isoformat(),
            end=(start + timedelta(minutes=30*(i+1))).isoformat()) for i in range(3)]
        result = self.commit(offer_transition(snapshot, slots, checked_at=now, now=now),
                             'offer-' + str(snapshot['generation'] + 1))
        self.assertEqual(result['status'], 'COMMITTED', result)
        return self.session()

    def patient_action(self, action, label, *, role='PATIENT', choice=None):
        snapshot = self.session(); event = self.inbox(label); now = self.now()
        result = self.commit(action_transition(snapshot, role=role, action=action,
            event_digest=event, choice=choice, occurred_at=now, now=now), label, event)
        self.assertEqual(result['status'], 'COMMITTED', result)
        return self.session()

    def approved(self):
        self.ready(); self.offer()
        self.patient_action('SELECT', 'select', choice='synthetic-slot-0')
        self.patient_action('CONFIRM', 'confirm')
        return self.patient_action('APPROVE', 'professional', role='PROFESSIONAL_TEST')

    def booking_epoch(self, snapshot=None, **changes):
        snapshot = snapshot or self.session()
        selected = next(o for o in snapshot['state']['options'] if o['slot_id'] == snapshot['state']['selected_slot'])
        config = dict(run_id=BOOKING_RUN, operation_ref=OPERATION,
                      session_binding_hash=snapshot['binding_hash'], selected_slot=selected)
        config.update(changes)
        return self.store().claim_epoch(SESSION, epoch_id='epoch-booking', purpose='BOOKING', config=config)

    def claim_booking(self, **changes):
        args = dict(expected_revision=self.session()['revision'], booking_run_id=BOOKING_RUN,
                    operation_ref=OPERATION, event_ref='claim-booking')
        args.update(changes)
        return self.store().claim_booking_once(SESSION, **args)

    def plan(self, key='resume:0:test'):
        return self.store().plan_message(SESSION, message_key=key,
            payload=dict(messaging_product='whatsapp', to=BINDING['patient_sender'],
                         type='text', text={'body': 'Synthetic local storage test'}), actions=[])

    def concurrent(self, function, count=4):
        barrier = Barrier(count)
        def call(index):
            barrier.wait(timeout=10)
            return function(index)
        with ThreadPoolExecutor(max_workers=count) as pool:
            return list(pool.map(call, range(count)))

    def test_adoption_preserves_original_lineage_answers_and_original_24_hour_deadline(self):
        legacy = {}
        for table in ('nexus_v6_test.runs', 'nexus_v7_test.conversations',
                      'nexus_v7_test.intake_resumptions', 'nexus_v6_test.offers',
                      'nexus_v7_test.inbox', 'nexus_v7_test.outbox'):
            legacy[table] = self.sql('SELECT * FROM ' + table + ' ORDER BY 1')
        result = self.adopt()
        self.assertEqual(result['status'], 'ADOPTED')
        snap = result['session']
        self.assertEqual(snap['answers'], dict(ANSWERS))
        self.assertFalse(snap['audio_enabled'])
        self.assertEqual(datetime.fromisoformat(snap['confirmed_at']), self.confirmed_at)
        self.assertEqual(datetime.fromisoformat(snap['expires_at']), self.confirmed_at + timedelta(hours=24))
        self.assertEqual((snap['phase'], snap['generation'], snap['revision']), ('NEEDS_OFFER', 0, 0))
        self.assertEqual(snap['state'], initial_state())
        for table, before in legacy.items():
            self.assertEqual(self.sql('SELECT * FROM ' + table + ' ORDER BY 1'), before)
        for table in ('outbox', 'booking_claims', 'epochs'):
            self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.v8_session_' + table), [(0,)])

    def test_adoption_is_single_even_with_concurrent_different_session_ids(self):
        results = self.concurrent(lambda i: self.adopt('v8s-race-' + str(i)))
        self.assertEqual([r['status'] for r in results].count('ADOPTED'), 1)
        self.assertEqual([r['status'] for r in results].count('CONFLICT'), 3)
        winner = next(r['session']['session_id'] for r in results if r['status'] == 'ADOPTED')
        self.assertEqual(self.adopt(winner)['status'], 'ALREADY_ADOPTED')
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.v8_session_sessions'), [(1,)])

    def test_adoption_requires_exact_descriptor_binding_and_explicit_optin(self):
        for change in ({'expected_source_revision': 20}, {'expected_source_sha256': '0' * 64},
                       {'self_review_approved': False}, {'binding': dict(BINDING, calendar_id='different-calendar')}):
            with self.subTest(change=tuple(change)):
                self.assertEqual(self.adopt(**change)['status'], 'DENIED')
                self.assertIsNone(self.session())

    def test_adoption_requires_real_opening_and_final_confirmation_receipts(self):
        self.sql("UPDATE nexus_v7_test.outbox SET delivery_state=NULL WHERE revision=1")
        self.assertEqual(self.adopt()['reason'], 'legacy_opening_unverified')
        self.sql("UPDATE nexus_v7_test.outbox SET delivery_state='DELIVERED' WHERE revision=1")
        self.sql('DELETE FROM nexus_v7_test.inbox')
        self.assertEqual(self.adopt()['reason'], 'legacy_intake_expired_or_unverified')
        self.assertIsNone(self.session())

    def test_adoption_does_not_extend_expired_intake(self):
        self.sql("UPDATE nexus_v7_test.inbox SET created_at=clock_timestamp()-interval '25 hours'")
        self.assertEqual(self.adopt()['reason'], 'legacy_intake_expired_or_unverified')
        self.assertIsNone(self.session())

    def test_adoption_refuses_unknown_legacy_send_active_lease_or_booking(self):
        self.sql("UPDATE nexus_v7_test.outbox SET state='UNKNOWN',provider_id=NULL WHERE revision=19")
        self.assertEqual(self.adopt()['status'], 'DENIED')
        self.sql("UPDATE nexus_v7_test.outbox SET state='ACCEPTED',provider_id='wamid.synthetic-final' WHERE revision=19")
        self.sql("INSERT INTO nexus_v6_test.leases(run_id,lease_ref,state) VALUES(%s,'synthetic-lease','ACTIVE')", (CARRIED,))
        self.assertEqual(self.adopt()['reason'], 'legacy_effects_not_reconciled')
        self.sql("UPDATE nexus_v6_test.leases SET state='RELEASED',released_at=clock_timestamp()")
        self.sql('INSERT INTO nexus_v6_test.bookings(run_id,clinic_id,calendar_id,operation_ref,slot_id,state) '
                 "VALUES(%s,%s,%s,'old-operation','old-slot','PENDING_RECONCILIATION')", (CARRIED, CLINIC, CALENDAR))
        self.assertEqual(self.adopt()['reason'], 'legacy_effects_not_reconciled')
        self.assertIsNone(self.session())

    def test_cas_race_commits_one_revision_and_exact_event_replay_is_idempotent(self):
        self.ready(); snap = self.session()
        state = deepcopy(snap['state']); state['reason'] = 'synthetic-review'
        transition = dict(phase=snap['phase'], generation=snap['generation'], state=state)
        results = self.concurrent(lambda i: self.commit(transition, 'race-' + str(i), snapshot=snap))
        self.assertEqual([r['status'] for r in results].count('COMMITTED'), 1)
        self.assertEqual([r['status'] for r in results].count('CONFLICT'), 3)
        winner = next(i for i, r in enumerate(results) if r['status'] == 'COMMITTED')
        self.assertEqual(self.commit(transition, 'race-' + str(winner), snapshot=snap)['status'], 'ALREADY_COMMITTED')
        changed = deepcopy(transition); changed['state']['reason'] = 'changed'
        self.assertEqual(self.commit(changed, 'race-' + str(winner), snapshot=snap)['status'], 'CONFLICT')
        self.assertEqual(self.session()['revision'], snap['revision'] + 1)

    def test_raw_inbox_is_idempotent_immutable_and_consumed_by_one_transition(self):
        self.ready(); event = self.inbox('packet')
        self.assertEqual(self.store().enqueue_raw(SESSION, raw=b'different', signature='sha256=' + 'a' * 64,
                                                 event_digest=event)['status'], 'CONFLICT')
        snap = self.session(); transition = dict(phase=snap['phase'], generation=snap['generation'], state=snap['state'])
        self.assertEqual(self.commit(transition, 'process-packet', event)['status'], 'COMMITTED')
        self.assertEqual(self.commit(transition, 'another-ref', event)['status'], 'CONFLICT')
        self.assertEqual(self.store().pending_inputs(SESSION), [])
        for statement in ("UPDATE nexus_v7_test.v8_session_inbox SET raw='changed'::bytea",
                          'DELETE FROM nexus_v7_test.v8_session_events'):
            with self.assertRaises(self.psycopg.errors.CheckViolation): self.sql(statement)

    def test_explicit_change_and_renewal_preserve_intake_and_reset_only_new_offer(self):
        self.ready(); initial = self.session(); self.offer()
        self.patient_action('SELECT', 'first-select', choice='synthetic-slot-0')
        changed = self.patient_action('CHANGE', 'patient-change')
        self.assertEqual(changed['phase'], 'NEEDS_OFFER')
        self.assertEqual(changed['state']['selected_slot'], 'synthetic-slot-0')
        renewed = self.offer()
        self.assertEqual(renewed['generation'], 2)
        self.assertIsNone(renewed['state']['selected_slot'])
        self.patient_action('SELECT', 'second-select', choice='synthetic-slot-1')
        self.patient_action('CONFIRM', 'second-confirm')
        self.patient_action('CHANGE', 'professional-change', role='PROFESSIONAL_TEST')
        self.offer()
        snap = self.session(); state = deepcopy(snap['state']); state['reason'] = 'OFFER_EXPIRED'
        self.assertEqual(self.commit(dict(phase='NEEDS_REOFFER', generation=3, state=state), 'expired')['status'], 'COMMITTED')
        self.patient_action('RENEW', 'renew')
        latest = self.offer()
        self.assertEqual(latest['generation'], 4)
        for field in ('answers', 'confirmed_at', 'expires_at', 'binding_hash'):
            self.assertEqual(latest[field], initial[field])

    def test_renewal_cannot_be_implicit_or_reuse_prior_authentication(self):
        self.ready(); self.offer(); self.patient_action('SELECT', 'select', choice='synthetic-slot-0')
        snapshot = self.session()
        result = self.commit(dict(phase='NEEDS_OFFER', generation=1, state=snapshot['state']), 'implicit-renewal')
        self.assertEqual(result['reason'], 'authenticated_renewal_required')
        state = deepcopy(snapshot['state']); state['renewal_event_digest'] = state['selection_event_digest']
        self.assertEqual(self.commit(dict(phase='NEEDS_OFFER', generation=1, state=state), 'reuse')['status'], 'DENIED')

    def test_changed_offer_and_proof_without_its_raw_inbox_are_denied(self):
        self.ready(); self.offer(); snap = self.session()
        state = deepcopy(snap['state']); state['options'][0]['slot_id'] = 'replacement'
        self.assertEqual(self.commit(dict(phase='OFFERED', generation=1, state=state), 'replace')['reason'],
                         'offer_snapshot_is_immutable')
        state = deepcopy(snap['state']); state.update(selected_slot='synthetic-slot-0', selection_event_digest='9' * 64)
        self.assertEqual(self.commit(dict(phase='SELECTED', generation=1, state=state), 'no-inbox')['reason'],
                         'inbox_evidence_required')
        self.assertEqual(self.session(), snap)

    def test_professional_deadline_survives_old_patient_offer_expiration(self):
        self.ready(); self.offer(); self.patient_action('SELECT', 'select', choice='synthetic-slot-0')
        pending = self.patient_action('CONFIRM', 'confirm')
        state = deepcopy(pending['state'])
        state['offer_expires_at'] = (self.now() - timedelta(minutes=1)).isoformat()
        # Advance the old offer clock in this synthetic persisted fixture. The
        # professional deadline remains the previously confirmed request value.
        self.sql('UPDATE nexus_v7_test.v8_session_sessions SET state_json=%s::jsonb WHERE session_id=%s',
                 (json.dumps(state), SESSION))
        approved = self.patient_action('APPROVE', 'professional', role='PROFESSIONAL_TEST')
        self.assertEqual(approved['phase'], 'APPROVED')
        self.assertEqual(approved['state']['professional_expires_at'], pending['state']['professional_expires_at'])

    def test_planned_message_survives_restart_but_requires_real_user_window(self):
        self.assertEqual(self.adopt()['status'], 'ADOPTED')
        self.assertEqual(self.plan()['status'], 'PLANNED')
        self.assertEqual(self.store().claim_message(SESSION, 'resume:0:test')['reason'], 'whatsapp_window_unverified')
        snap = self.session(); state = deepcopy(snap['state']); state['last_user_at'] = self.now().isoformat()
        self.assertEqual(self.commit(dict(phase='NEEDS_OFFER', generation=0, state=state), 'fresh', self.inbox('fresh'))['status'], 'COMMITTED')
        results = self.concurrent(lambda _: self.store().claim_message(SESSION, 'resume:0:test'))
        self.assertEqual([r['status'] for r in results].count('CLAIMED'), 1)
        self.assertEqual([r['status'] for r in results].count('ALREADY_CLAIMED'), 3)
        self.assertEqual(self.store().list_messages(SESSION)[0]['state'], 'ATTEMPTED')

    def test_commit_ack_loss_does_not_authorize_post_or_retry_a_claim(self):
        self.ready(); self.plan()
        owner_connect = self.connect
        class LoseCommitAck:
            def __init__(self): self.connection = owner_connect()
            def __getattr__(self, name): return getattr(self.connection, name)
            def commit(self):
                self.connection.commit()
                raise OSError('synthetic acknowledgment loss')
        result = self.store(connect=LoseCommitAck).claim_message(SESSION, 'resume:0:test')
        self.assertEqual(result, {'status': 'COMMIT_UNKNOWN_NO_RETRY'})
        self.assertEqual(self.store().claim_message(SESSION, 'resume:0:test')['status'], 'ALREADY_CLAIMED')
        self.assertEqual(self.store().list_messages(SESSION)[0]['state'], 'ATTEMPTED')

    def test_real_protocol_offer_is_planned_and_claimed_without_rewriting_signed_metadata(self):
        self.assertEqual(self.adopt()['status'], 'ADOPTED')
        now, secret = self.now(), b'synthetic-meta-signature-secret32'
        raw = json.dumps({'object': 'whatsapp_business_account', 'entry': [{'changes': [{
            'field': 'messages', 'value': {'messaging_product': 'whatsapp',
                'metadata': {'phone_number_id': BINDING['phone_id']}, 'messages': [{
                    'id': 'wamid.synthetic-user', 'from': BINDING['patient_sender'],
                    'timestamp': str(int(now.timestamp())), 'type': 'text', 'text': {'body': 'continuar'}}]}}]}]}).encode()
        signature = 'sha256=' + hmac.new(secret, raw, hashlib.sha256).hexdigest()
        event = inspect_incoming(raw, signature, app_secret=secret, digest_key=KEY, clinic_id=CLINIC,
            phone_id=BINDING['phone_id'], sender=BINDING['patient_sender'], now=now)
        self.assertEqual(event['kind'], 'RENEW')
        self.assertEqual(self.store().enqueue_raw(SESSION, raw=raw, signature=signature,
            event_digest=event['event_digest'])['status'], 'ENQUEUED')
        state = self.session()['state']; state['last_user_at'] = event['timestamp'].isoformat()
        self.assertEqual(self.commit(dict(phase='NEEDS_OFFER', generation=0, state=state),
            'verified-user-window', event['event_digest'])['status'], 'COMMITTED')
        snapshot = self.offer()
        plan = build_message(snapshot, 'offer', KEY, BINDING['patient_sender'])
        self.assertTrue(plan['expires_at'].endswith('Z'))
        self.assertEqual(len(plan['actions']), 3)
        planned = self.store().plan_message(SESSION, **plan, expected_revision=snapshot['revision'])
        self.assertEqual(planned['status'], 'PLANNED', planned)
        self.assertEqual(planned['message']['payload'], plan['payload'])
        self.assertEqual(planned['message']['actions'], plan['actions'])
        claimed = self.store().claim_message(SESSION, plan['message_key'])
        self.assertEqual(claimed['status'], 'CLAIMED', claimed)
        self.assertEqual(claimed['message']['actions'], plan['actions'])
        self.assertEqual(self.store().record_send(SESSION, plan['message_key'], outcome='ACCEPTED',
            provider_id='wamid.synthetic-protocol')['status'], 'RECORDED')
        self.assertEqual(self.store().claim_message(SESSION, plan['message_key'])['status'], 'ALREADY_CLAIMED')

    def image_plan(self):
        self.ready(); snapshot = self.offer()
        descriptor = {**PRESENTATION, 'expires_at':
            (self.now() + timedelta(days=29)).isoformat(timespec='microseconds').replace('+00:00', 'Z')}
        return snapshot, build_message(snapshot, 'offer', KEY, BINDING['patient_sender'],
                                       presentation=descriptor)

    def test_image_presentation_and_outbox_commit_together_and_replay_one_immutable_event(self):
        snapshot, plan = self.image_plan()
        planned = self.store().plan_message(SESSION, **plan, expected_revision=snapshot['revision'])
        self.assertEqual(planned['status'], 'PLANNED', planned)
        reference = presentation_event_ref(plan['message_key'])
        rows = self.sql('SELECT event_kind,from_revision,to_revision,inbox_event_digest,data_json '
            'FROM nexus_v7_test.v8_session_events WHERE session_id=%s AND event_ref=%s', (SESSION, reference))
        self.assertEqual(len(rows), 1)
        kind, before, after, inbox, data = rows[0]
        self.assertEqual((kind,before,after,inbox),
            ('MESSAGE_PRESENTATION',snapshot['revision'],snapshot['revision'],None))
        self.assertEqual(data, {name: plan[name] for name in
            ('message_key','presentation','presentation_hmac')})
        restarted = self.store().list_messages(SESSION,with_presentation=True)[0]
        self.assertEqual(restarted, planned['message'])
        self.assertEqual(resolve_presentation(restarted, session_id=SESSION, digest_key=KEY), plan['presentation'])
        replay = self.store().plan_message(SESSION, **plan, expected_revision=snapshot['revision'])
        self.assertEqual(replay['status'], 'ALREADY_PLANNED', replay)
        self.assertEqual(replay['message'], restarted)
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.v8_session_events '
            'WHERE session_id=%s AND event_ref=%s', (SESSION,reference)), [(1,)])
        self.assertEqual(self.store().claim_message(SESSION,plan['message_key'])['status'],'CLAIMED')
        self.assertEqual(self.store().record_send(SESSION,plan['message_key'],outcome='ACCEPTED',
            provider_id='wamid.synthetic-image')['status'],'RECORDED')
        self.assertEqual(resolve_presentation(self.store().list_messages(SESSION,with_presentation=True)[0],
            session_id=SESSION,digest_key=KEY),plan['presentation'])

    def test_failed_presentation_event_rolls_back_new_outbox_intent(self):
        snapshot, plan = self.image_plan()
        with patch.object(V8SessionStore, '_event', side_effect=RuntimeError('synthetic event write failure')):
            result = self.store().plan_message(SESSION, **plan, expected_revision=snapshot['revision'])
        self.assertEqual(result['status'], 'NOT_COMMITTED', result)
        self.assertEqual(self.store().list_messages(SESSION,with_presentation=True), [])
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.v8_session_events '
            'WHERE session_id=%s AND event_ref=%s',
            (SESSION,presentation_event_ref(plan['message_key']))), [(0,)])
        self.assertEqual(self.session(),snapshot)

    def test_existing_legacy_planned_intent_cannot_be_replaced_by_image_or_new_seal(self):
        snapshot, media = self.image_plan()
        legacy = build_message(snapshot,'offer',KEY,BINDING['patient_sender'])
        original = self.store().plan_message(SESSION,**legacy,expected_revision=snapshot['revision'])
        self.assertEqual(original['status'],'PLANNED',original)
        conflict = self.store().plan_message(SESSION,**media,expected_revision=snapshot['revision'])
        self.assertEqual(conflict['status'],'CONFLICT',conflict)
        self.assertEqual(conflict['message'],original['message'])
        self.assertEqual(self.store().list_messages(SESSION,with_presentation=True),[original['message']])
        self.assertNotIn('presentation',original['message'])
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.v8_session_events '
            'WHERE session_id=%s AND event_ref=%s',
            (SESSION,presentation_event_ref(legacy['message_key']))),[(0,)])
        self.assertEqual(self.store().plan_message(SESSION,**legacy,
            expected_revision=snapshot['revision'])['status'],'ALREADY_PLANNED')

    def test_unknown_delivery_is_permanent_and_receipt_cannot_be_fabricated_before_claim(self):
        self.ready(); self.plan()
        self.assertEqual(self.store().record_send(SESSION, 'resume:0:test', outcome='ACCEPTED',
            provider_id='wamid.synthetic-receipt')['status'], 'CONFLICT')
        self.assertEqual(self.store().claim_message(SESSION, 'resume:0:test')['status'], 'CLAIMED')
        self.assertEqual(self.store().record_send(SESSION, 'resume:0:test', outcome='UNKNOWN')['status'], 'RECORDED')
        self.assertEqual(self.store().claim_message(SESSION, 'resume:0:test')['status'], 'ALREADY_CLAIMED')
        self.assertEqual(self.store().record_send(SESSION, 'resume:0:test', outcome='ACCEPTED',
            provider_id='wamid.synthetic-receipt')['status'], 'CONFLICT')

    def test_stale_message_context_and_foreign_recipient_never_claim(self):
        self.ready(); self.plan(); self.offer()
        self.assertEqual(self.store().claim_message(SESSION, 'resume:0:test')['reason'], 'message_context_replaced')
        result = self.store().plan_message(SESSION, message_key='wrong-recipient',
            payload=dict(messaging_product='whatsapp', to='5511000000000'), actions=[])
        self.assertEqual(result['reason'], 'recipient_mismatch')

    def test_authority_loss_before_commit_rolls_back_without_a_send_attempt(self):
        self.ready(); self.plan()
        checks = iter((True, False))
        result = self.store(authority=lambda: next(checks)).claim_message(SESSION, 'resume:0:test')
        self.assertEqual(result['status'], 'DENIED')
        self.assertEqual(self.store().list_messages(SESSION)[0]['state'], 'PLANNED')

    def test_booking_requires_matching_durable_epoch_and_one_global_claim(self):
        snapshot = self.approved()
        self.assertEqual(self.claim_booking()['reason'], 'booking_epoch_binding_required')
        self.assertEqual(self.booking_epoch(snapshot)['status'], 'CLAIMED')
        results = self.concurrent(lambda _: self.claim_booking(expected_revision=snapshot['revision']))
        self.assertEqual([r['status'] for r in results].count('CLAIMED'), 1)
        self.assertEqual([r['status'] for r in results].count('ALREADY_CLAIMED'), 3)
        self.assertEqual(self.session()['phase'], 'BOOKING')
        another = self.claim_booking(booking_run_id='nia-v6-v7-epoch-' + 'b' * 24)
        self.assertEqual(another['status'], 'ALREADY_CLAIMED')
        self.assertEqual(another['claim']['run_id'], BOOKING_RUN)
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v6_test.bookings'), [(0,)])

    def test_unknown_booking_holds_the_session_and_cannot_be_rewound(self):
        self.approved(); self.booking_epoch(); self.assertEqual(self.claim_booking()['status'], 'CLAIMED')
        result = self.store().finish_booking_once(SESSION, outcome='PENDING_RECONCILIATION', event_ref='unknown')
        self.assertEqual((result['status'], result['session']['phase'], result['claim']['status']),
                         ('RECORDED', 'HOLD', 'UNKNOWN'))
        snap = self.session(); state = deepcopy(snap['state']); state['booking'] = None
        self.assertEqual(self.commit(dict(phase='NEEDS_OFFER', generation=1, state=state), 'rewind')['status'], 'DENIED')
        self.assertEqual(self.store().finish_booking_once(SESSION, outcome='CONFIRMED',
            provider_id='synthetic-calendar-event', event_ref='pretend-confirmed')['status'], 'CONFLICT')
        self.assertEqual(self.claim_booking()['status'], 'ALREADY_CLAIMED')

    def test_confirmed_booking_has_persisted_receipt_and_no_second_claim(self):
        self.approved(); self.booking_epoch(); self.claim_booking()
        args = dict(outcome='CONFIRMED', provider_id='synthetic-calendar-event', event_ref='verified-result')
        result = self.store().finish_booking_once(SESSION, **args)
        self.assertEqual((result['status'], result['session']['phase']), ('RECORDED', 'BOOKED'))
        self.assertEqual(result['session']['state']['booking']['event_id'], 'synthetic-calendar-event')
        self.assertIsNotNone(result['claim']['verified_at'])
        self.assertEqual(self.store().finish_booking_once(SESSION, **args)['status'], 'ALREADY_RECORDED')
        self.assertEqual(self.claim_booking()['status'], 'ALREADY_CLAIMED')

    def test_epoch_uncertainty_is_sticky_after_cleanup_and_no_reprovision_occurs(self):
        self.ready()
        args = dict(epoch_id='refresh-one', purpose='REFRESH', config={'credential_version': 'a' * 64})
        self.assertEqual(self.store().claim_epoch(SESSION, **args)['status'], 'CLAIMED')
        self.assertEqual(self.store().claim_epoch(SESSION, **args)['status'], 'ALREADY_CLAIMED')
        self.assertEqual(self.store().record_epoch(SESSION, 'refresh-one', phase='REFRESH_ATTEMPTED')['status'], 'RECORDED')
        self.store().record_epoch(SESSION, 'refresh-one', phase='HOLD', outcome='UNKNOWN')
        self.store().record_epoch(SESSION, 'refresh-one', phase='STOP_ATTEMPTED')
        self.store().record_epoch(SESSION, 'refresh-one', phase='CLOSED', outcome='STOPPED')
        result = self.store().claim_epoch(SESSION, epoch_id='refresh-two', purpose='REFRESH', config={})
        self.assertEqual(result['reason'], 'previous_epoch_requires_review')
        self.assertIn('UNKNOWN', json.dumps(self.store().list_epochs(SESSION)[0]['outcome']))

    def test_epoch_policy_receipt_is_pinned_and_execution_order_cannot_be_skipped(self):
        self.ready(); self.store().claim_epoch(SESSION, epoch_id='booking-one', purpose='BOOKING', config={})
        self.assertEqual(self.store().record_epoch(SESSION, 'booking-one', phase='RUNNING')['status'], 'DENIED')
        self.store().record_epoch(SESSION, 'booking-one', phase='PROVISION_ATTEMPTED')
        self.assertEqual(self.store().record_epoch(SESSION, 'booking-one', phase='PREPARED', policy_revision=7)['status'], 'RECORDED')
        self.assertEqual(self.store().record_epoch(SESSION, 'booking-one', phase='START_ATTEMPTED', policy_revision=8)['reason'],
                         'epoch_receipt_changed')
        self.assertEqual(self.store().list_epochs(SESSION)[0]['phase'], 'PREPARED')

    def test_database_trigger_protects_questionnaire_and_lifetime_even_from_owner_update(self):
        self.ready()
        for statement in ("UPDATE nexus_v7_test.v8_session_sessions SET answers_json='{}'",
                          "UPDATE nexus_v7_test.v8_session_sessions SET confirmed_at=confirmed_at+interval '1 hour',expires_at=expires_at+interval '1 hour'",
                          'UPDATE nexus_v7_test.v8_session_sessions SET generation=-1'):
            with self.assertRaises(self.psycopg.errors.CheckViolation): self.sql(statement)

    def test_receiver_can_read_and_append_only_and_has_no_effect_authority(self):
        self.ready()
        offered = self.offer()
        plan = build_message(offered,'offer',KEY,BINDING['patient_sender'],presentation=PRESENTATION)
        recorded = self.store().plan_message(SESSION,**plan,expected_revision=offered['revision'])
        self.assertEqual(recorded['status'],'PLANNED',recorded)
        receiver = self.store(connect=self.runtime_connect)
        self.assertEqual(receiver.snapshot(SESSION)['session_id'], SESSION)
        receipts = receiver.list_messages(SESSION)
        self.assertEqual(len(receipts),1)
        self.assertEqual(receipts[0]['payload'],plan['payload'])
        self.assertNotIn('presentation',receipts[0])
        self.assertNotIn('presentation_hmac',receipts[0])
        with self.assertRaises(SessionStoreUnavailable):
            receiver.list_messages(SESSION,with_presentation=True)
        self.assertEqual(receiver.enqueue_raw(SESSION, raw=b'{"synthetic":"receiver"}',
            signature='sha256=' + '1' * 64, event_digest=digest('receiver'))['status'], 'ENQUEUED')
        for table in ('sessions', 'outbox', 'events', 'booking_claims', 'epochs'):
            self.assertEqual(self.sql('SELECT has_table_privilege(\'nexus_v6_runtime\',%s,\'INSERT\'),'
                'has_table_privilege(\'nexus_v6_runtime\',%s,\'UPDATE\'),'
                'has_table_privilege(\'nexus_v6_runtime\',%s,\'DELETE\')',
                ('nexus_v7_test.v8_session_' + table,) * 3), [(False, False, False)])
        with self.runtime_connect() as conn, self.assertRaises(self.psycopg.errors.InsufficientPrivilege):
            conn.execute('DELETE FROM nexus_v7_test.v8_session_inbox WHERE session_id=%s', (SESSION,))

    def test_session_leader_lock_is_exclusive_and_released_on_exit(self):
        self.ready()
        with self.store().leader_lock(SESSION) as first:
            self.assertTrue(first)
            with self.store().leader_lock(SESSION) as second: self.assertFalse(second)
        with self.store().leader_lock(SESSION) as following: self.assertTrue(following)


if __name__ == '__main__':
    unittest.main()
