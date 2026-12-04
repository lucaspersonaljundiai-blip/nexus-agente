"""Fresh-intake storage boundaries; synthetic fixtures and no provider I/O.

PostgreSQL cases are opt-in and refuse every database except v7_disposable.
Run them serially: their test setup truncates that disposable schema only.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch

from scripts.v8_intake_protocol import (
    build_message, initial_state, inspect_incoming, transition, verify_reply,
)
from scripts.v8_intake_store import (
    CALENDAR, CLINIC, V8IntakeStore, _binding, _context, _immutable, _state, _transition,
    _format_evidence, _protocol, _snapshot_row,
)
from scripts.v8_intake_worker import apply_input, verify_intake_evidence
from scripts.v8_session_image import IMAGE_SHA
from scripts.v8_session_protocol import sender_digest
from scripts.v8_session_store import (
    SessionStoreUnavailable, V8SessionStore, _Denied, _hash,
    initial_state as session_initial_state,
)


ROOT = Path(__file__).resolve().parents[1]
DSN = os.environ.get('NEXUS_V7_DISPOSABLE_TEST_DSN')
RUNTIME_DSN = os.environ.get('NEXUS_V7_DISPOSABLE_RUNTIME_DSN')
NOW = datetime(2026, 11, 20, 15, 0, tzinfo=timezone.utc)
KEY = b'private-intake-store-digest-key-32'
SECRET = b'private-intake-store-meta-secret-32'
PATIENT = '5511995814886'
PHONE = '1368227223044885'
INTAKE = 'v8s-disposable-fresh-intake'
BINDING = dict(clinic_id=CLINIC, calendar_id=CALENDAR, patient_sender=PATIENT,
    professional_sender=PATIENT, phone_id=PHONE, professional_id='disposable-professional',
    unit_id='disposable-unit', sender_digest=sender_digest(digest_key=KEY, clinic_id=CLINIC, sender=PATIENT))


def iso(at):
    return at.isoformat(timespec='microseconds').replace('+00:00', 'Z')


def digest(label):
    return hashlib.sha256(label.encode()).hexdigest()


def presentation(at=NOW):
    return dict(version=1, asset_sha256=IMAGE_SHA, media_id='123456789012345',
                expires_at=iso(at + timedelta(days=20)))


def snapshot(stage='MOTIVE'):
    state = initial_state()
    state['stage'] = stage
    if stage != 'WAIT_USER':
        state['last_user_at'] = iso(NOW - timedelta(seconds=10))
    if stage in ('VISIT', 'REVIEW_VISIT', 'EXAMS', 'REVIEW_EXAMS', 'EXAM_KIND',
                 'REVIEW_EXAM_KIND', 'FINAL_REVIEW', 'COMPLETE'):
        state['answers']['motive'] = 'avaliacao_ficticia'
    if stage in ('EXAMS', 'REVIEW_EXAMS', 'EXAM_KIND', 'REVIEW_EXAM_KIND', 'FINAL_REVIEW', 'COMPLETE'):
        state['answers']['visit'] = 'primeira_consulta'
    if stage in ('EXAM_KIND', 'REVIEW_EXAM_KIND', 'FINAL_REVIEW', 'COMPLETE'):
        state['answers']['exams'] = 'sim'
    if stage in ('FINAL_REVIEW', 'COMPLETE'):
        state['answers']['exam_kind'] = 'radiografia_ficticia'
    if stage.startswith('REVIEW_'):
        state['pending_choice'] = '1'
    if stage == 'COMPLETE':
        state.update(completion_event_digest=digest('final'), confirmed_at=state['last_user_at'])
    value = dict(intake_id=INTAKE, **BINDING, binding=deepcopy(BINDING),
        request_ref='approved-disposable-new-test', self_review_approved=True,
        created_at=(NOW - timedelta(hours=1)).isoformat(),
        expires_at=(NOW + timedelta(hours=20)).isoformat(), updated_at=NOW.isoformat(),
        revision=0 if stage == 'WAIT_USER' else 10 if stage == 'COMPLETE' else 1, state=state)
    value['binding_hash'] = _hash(_immutable(value))
    return value


class Cursor:
    def __init__(self, steps=()):
        self.steps = list(steps)
        self.queries = []
        self.rows = []
        self.rowcount = 1

    def __enter__(self): return self
    def __exit__(self, *args): return False

    def execute(self, sql, args=()):
        self.queries.append((sql, args))
        if not self.steps:
            raise AssertionError('Unexpected SQL: ' + sql)
        expected, result = self.steps.pop(0)
        if expected not in sql:
            raise AssertionError('SQL did not match expected step: ' + expected)
        if isinstance(result, Exception):
            raise result
        self.rows = list(result)

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def fetchall(self):
        rows, self.rows = self.rows, []
        return rows


class Connection:
    autocommit = False

    def __init__(self, cursor, *, commit_fails=False):
        self.cur = cursor
        self.commit_fails = commit_fails
        self.commits = self.rollbacks = self.closes = 0

    def cursor(self): return self.cur
    def __enter__(self): return self
    def __exit__(self, kind, value, traceback):
        if kind is None: self.commit()
        else: self.rollback()
        return False
    def commit(self):
        self.commits += 1
        if self.commit_fails: raise OSError('Synthetic acknowledgement loss')
    def rollback(self): self.rollbacks += 1
    def close(self): self.closes += 1


def store_for(cur=None, *, commit_fails=False):
    conn = Connection(cur or Cursor(), commit_fails=commit_fails)
    return V8IntakeStore(lambda: conn, current_authority=lambda: True, enabled=True), conn


class FreshIntakeStorePureTests(unittest.TestCase):
    def test_disabled_or_revoked_authority_never_opens_a_connection(self):
        for enabled, authority in ((False, True), (True, False)):
            with self.subTest(enabled=enabled, authority=authority):
                store = V8IntakeStore(lambda: self.fail('Unexpected connection'),
                    current_authority=lambda: authority, enabled=enabled)
                result = store.prepare_once(INTAKE, binding=BINDING, request_ref='approved-request',
                    expires_at=iso(NOW + timedelta(hours=1)), self_review_approved=True)
                self.assertEqual(result['status'], 'DENIED')
                with self.assertRaises(SessionStoreUnavailable): store.snapshot(INTAKE)

    def test_fresh_binding_stays_on_exact_original_solo_and_isolated_calendar(self):
        _binding(BINDING)
        for change in ({'clinic_id': 'another-clinic'}, {'calendar_id': 'another-isolated-calendar'},
                       {'calendar_id': 'primary'}, {'patient_sender': '5511000000000'},
                       {'professional_sender': '5511000000000'}, {'phone_id': 'other'},
                       {'sender_digest': 'not-a-digest'}, {'extra': 'field'}):
            with self.subTest(change=change), self.assertRaises(_Denied):
                _binding(dict(BINDING, **change))

    def test_complete_state_cannot_rewind_and_confirmation_must_be_its_own_inbox_event(self):
        before = snapshot('FINAL_REVIEW')
        after = deepcopy(before['state'])
        after.update(stage='COMPLETE', last_user_at=iso(NOW), confirmed_at=iso(NOW),
                     completion_event_digest=digest('final'))
        self.assertTrue(_transition(before, after, digest('final'), NOW))
        with self.assertRaises(_Denied): _transition(before, after, digest('other'), NOW)
        complete = snapshot('COMPLETE')
        self.assertFalse(_transition(complete, complete['state'], None, NOW + timedelta(days=3)))
        with self.assertRaises(_Denied): _transition(complete, initial_state(), digest('reset'), NOW)

    def test_stage_jump_and_unconfirmed_answer_replacement_are_denied(self):
        current = snapshot('MOTIVE')
        skipped = snapshot('VISIT')['state']
        with self.assertRaises(_Denied): _transition(current, skipped, digest('skip'), NOW)
        current = snapshot('REVIEW_MOTIVE')
        after = snapshot('VISIT')['state']
        after['last_user_at'] = iso(NOW)
        self.assertTrue(_transition(current, after, digest('valid'), NOW))
        after['answers']['motive'] = 'limpeza_ficticia'
        with self.assertRaises(_Denied): _transition(current, after, digest('replace'), NOW)

    def test_canonical_complete_state_rejects_extra_copied_session_fields(self):
        state = snapshot('COMPLETE')['state']
        _state(state)
        for field in ('offers', 'booking', 'professional_approval', 'legacy_run_id'):
            with self.subTest(field=field), self.assertRaises(_Denied):
                _state(dict(state, **{field: 'old-value'}))

    def test_status_observation_consumes_inbox_without_changing_prompt_revision(self):
        current = snapshot()
        event = digest('delivery-observation')
        cur = Cursor([
            ('SELECT data_json', []), ('SELECT event_ref', []),
            ('SELECT event_digest', [(event,)]), ('INSERT INTO nexus_v7_test.v8_intake_events', []),
        ])
        store, conn = store_for(cur)
        with patch.object(store, '_intake', return_value=current), patch.object(store, '_now', return_value=NOW):
            result = store.commit_state(INTAKE, expected_revision=current['revision'],
                state=deepcopy(current['state']), event_ref='status:synthetic', event_kind='STATUS',
                inbox_event_digest=event)
        self.assertEqual(result['status'], 'COMMITTED')
        self.assertEqual(result['intake']['revision'], current['revision'])
        self.assertEqual(conn.commits, 1)
        self.assertFalse(any(sql.startswith('UPDATE') for sql, _ in cur.queries))
        self.assertEqual(cur.queries[-1][1][3:5], (current['revision'], current['revision']))
        self.assertEqual(_context(result['intake']), _context(current))
        self.assertFalse(cur.steps)

    def test_transition_and_consumed_inbox_event_commit_atomically_at_one_revision(self):
        current = snapshot()
        state = deepcopy(current['state'])
        state.update(stage='REVIEW_MOTIVE', pending_choice='1', last_user_at=iso(NOW))
        after = deepcopy(current)
        after.update(revision=current['revision'] + 1, state=state)
        event = digest('answer')
        cur = Cursor([
            ('SELECT data_json', []), ('SELECT event_ref', []), ('SELECT event_digest', [(event,)]),
            ('UPDATE nexus_v7_test.v8_intake_states', []),
            ('INSERT INTO nexus_v7_test.v8_intake_events', []),
        ])
        store, conn = store_for(cur)
        with patch.object(store, '_intake', side_effect=[current, after]), patch.object(store, '_now', return_value=NOW):
            result = store.commit_state(INTAKE, expected_revision=current['revision'], state=state,
                event_ref='input:answer', inbox_event_digest=event)
        self.assertEqual(result['status'], 'COMMITTED')
        self.assertEqual(conn.commits, 1)
        self.assertEqual(result['intake'], after)
        self.assertEqual(cur.queries[-1][1][3:5], (1, 2))
        self.assertEqual(json.loads(cur.queries[-1][1][-1])['state'], state)

    def test_stale_cas_does_not_write_any_transition(self):
        current = snapshot()
        cur = Cursor([('SELECT data_json', [])])
        store, conn = store_for(cur)
        with patch.object(store, '_intake', return_value=current):
            result = store.commit_state(INTAKE, expected_revision=0, state=current['state'],
                                        event_ref='input:stale')
        self.assertEqual(result['status'], 'CONFLICT')
        self.assertEqual(conn.commits, 0)
        self.assertEqual(len(cur.queries), 1)

    def test_unknown_commit_is_returned_once_and_never_retried(self):
        current = snapshot()
        cur = Cursor([('SELECT data_json', []), ('INSERT INTO nexus_v7_test.v8_intake_events', [])])
        store, conn = store_for(cur, commit_fails=True)
        with patch.object(store, '_intake', return_value=current), patch.object(store, '_now', return_value=NOW):
            result = store.commit_state(INTAKE, expected_revision=current['revision'],
                state=current['state'], event_ref='status:commit-ack-loss', event_kind='STATUS')
        self.assertEqual(result, {'status': 'COMMIT_UNKNOWN_NO_RETRY'})
        self.assertEqual(conn.commits, 1)
        self.assertEqual(conn.closes, 1)

    def test_every_fresh_plan_requires_the_approved_image_and_immutable_seal(self):
        current = snapshot()
        for changes in ({'presentation': None, 'presentation_hmac': None},
                        {'presentation_hmac': 'wrong'},
                        {'payload': {'messaging_product': 'whatsapp', 'to': PATIENT,
                                     'type': 'text', 'text': {'body': 'No image'}}}):
            with self.subTest(changes=tuple(changes)):
                plan = build_message(current, digest_key=KEY, recipient=PATIENT, presentation=presentation())
                plan.update(changes)
                store, conn = store_for()
                with patch.object(store, '_intake', return_value=current):
                    result = store.plan_message(INTAKE, expected_revision=current['revision'], **plan)
                self.assertEqual(result['status'], 'DENIED')
                self.assertEqual(conn.commits, 0)

    def test_attempted_or_uncertain_receipt_is_never_claimed_again(self):
        for state in ('ATTEMPTED', 'ACCEPTED', 'REJECTED', 'UNKNOWN'):
            with self.subTest(state=state):
                store, conn = store_for()
                receipt = dict(message_key='intake:prompt', state=state)
                with patch.object(store, '_intake', return_value=snapshot()), \
                        patch.object(store, '_message', return_value=receipt):
                    result = store.claim_message_once(INTAKE, 'intake:prompt', expected_revision=1)
                self.assertEqual(result['status'], 'ALREADY_CLAIMED')
                self.assertEqual(conn.commits, 0)
                self.assertFalse(conn.cur.queries)

    def test_receipt_finishing_is_idempotent_but_cannot_turn_unknown_into_accepted(self):
        store, conn = store_for()
        with patch.object(store, '_intake', return_value=snapshot()), \
                patch.object(store, '_message', return_value={'state': 'UNKNOWN', 'provider_id': None}):
            same = store.finish_message_once(INTAKE, 'intake:prompt', outcome='UNKNOWN')
            changed = store.finish_message_once(INTAKE, 'intake:prompt', outcome='ACCEPTED', provider_id='wamid.new')
        self.assertEqual(same['status'], 'ALREADY_RECORDED')
        self.assertEqual(changed['status'], 'CONFLICT')
        self.assertEqual(conn.commits, 0)

    def test_receiver_receipt_read_never_requires_owner_presentation_history(self):
        row = ('intake:prompt', 1, 'MOTIVE', 'a' * 64, {}, [], 'b' * 64, NOW,
               'ACCEPTED', 'wamid.fixture', NOW, NOW, NOW)
        cur = Cursor([('FROM nexus_v7_test.v8_intake_outbox', [row]),
                      ('FROM nexus_v7_test.v8_intake_outbox', [row]),
                      ('FROM nexus_v7_test.v8_intake_events', PermissionError('Owner-only journal'))])
        store, _ = store_for(cur)
        with patch.object(store, '_read', side_effect=lambda read: read(cur)):
            receipt = store.list_messages(INTAKE)[0]
            self.assertEqual(receipt['provider_id'], 'wamid.fixture')
            self.assertNotIn('presentation', receipt)
            with self.assertRaises(PermissionError): store.list_messages(INTAKE, with_presentation=True)

    def test_authenticated_status_routes_old_and_new_receipts_without_ambiguity(self):
        for rows, expected in (([], None), ([('SESSION', 'old-booked')], {'kind': 'SESSION', 'id': 'old-booked'}),
                               ([('INTAKE', INTAKE)], {'kind': 'INTAKE', 'id': INTAKE})):
            cur = Cursor([('UNION ALL', rows)])
            store, _ = store_for(cur)
            result = store.receipt_route('wamid.fixture', clinic_id=CLINIC,
                sender_digest=BINDING['sender_digest'], phone_id=PHONE)
            self.assertEqual(result, expected)
        store, _ = store_for(Cursor([('UNION ALL', [('SESSION', 'old'), ('INTAKE', INTAKE)])]))
        with self.assertRaises(SessionStoreUnavailable):
            store.receipt_route('wamid.fixture', clinic_id=CLINIC,
                sender_digest=BINDING['sender_digest'], phone_id=PHONE)

    def test_intake_and_full_session_share_the_identical_leadership_lock(self):
        cur = Cursor([('pg_try_advisory_lock', [(True,)]), ('pg_advisory_unlock', [(True,)])])
        store, conn = store_for(cur)
        with store.leadership(INTAKE) as acquired:
            self.assertTrue(acquired)
        self.assertEqual([args for _, args in cur.queries], [('v8-session:' + INTAKE,)] * 2)
        self.assertEqual(conn.commits, 2)

    def promotion_fixture(self):
        current = snapshot('COMPLETE')
        final = current['state']['completion_event_digest']
        evidence = dict(inbox=[dict(event_digest=final, raw=b'synthetic', signature='sha256=' + 'a' * 64)],
            events=[dict(inbox_event_digest=final, from_revision=9, to_revision=10,
                data=dict(from_stage='FINAL_REVIEW', stage='COMPLETE', state=deepcopy(current['state'])))],
            messages=[dict(message_key='intake:final', intake_revision=9, stage='FINAL_REVIEW',
                state='ACCEPTED', provider_id='wamid.final-summary', completed_at=iso(NOW))])
        return current, evidence

    def test_promotion_requires_literal_true_verification_before_any_session_insert(self):
        for decision in (False, None, 'True', 1):
            current, evidence = self.promotion_fixture()
            store, conn = store_for()
            with self.subTest(decision=decision), patch.object(store, '_intake', return_value=current), \
                    patch.object(store, '_evidence', return_value=evidence):
                result = store.promote_once(INTAKE, verify=lambda *_: decision)
            self.assertEqual(result['status'], 'DENIED')
            self.assertEqual(result['reason'], 'completion_verification_failed')
            self.assertFalse(conn.cur.queries)

    def test_promotion_needs_real_final_summary_and_never_copies_old_lineage(self):
        current, evidence = self.promotion_fixture()
        evidence['messages'][0]['state'] = 'UNKNOWN'
        store, _ = store_for()
        with patch.object(store, '_intake', return_value=current), patch.object(store, '_evidence', return_value=evidence):
            result = store.promote_once(INTAKE, verify=lambda *_: self.fail('Must reject before verifier'))
        self.assertEqual(result.get('reason'), 'accepted_final_summary_required')
        current, evidence = self.promotion_fixture()
        cur = Cursor([('INSERT INTO nexus_v7_test.v8_session_sessions', []),
            ('INSERT INTO nexus_v7_test.v8_session_events', []),
            ('INSERT INTO nexus_v7_test.v8_intake_events', [])])
        store, conn = store_for(cur)
        expected = dict(session_id=INTAKE, phase='NEEDS_OFFER', generation=0, revision=0)
        def verify(copy, data):
            # The verifier cannot accidentally mutate the authority being inserted.
            copy['state']['answers']['motive'] = 'limpeza_ficticia'
            data['messages'].clear()
            return True
        with patch.object(store, '_intake', return_value=current), \
                patch.object(store, '_evidence', return_value=evidence), \
                patch.object(store, '_now', return_value=NOW), \
                patch.object(V8SessionStore, '_session', side_effect=[None, expected]):
            result = store.promote_once(INTAKE, verify=verify)
        self.assertEqual(result, {'status': 'PROMOTED', 'session': expected})
        self.assertEqual(conn.commits, 1)
        sql, args = cur.queries[0]
        self.assertIn('NULL,NULL,NULL,NULL,NULL', sql)
        self.assertIn("'NEEDS_OFFER',0,0", sql)
        self.assertIn("'FRESH_INTAKE'", sql)
        self.assertEqual(json.loads(args[5]), current['state']['answers'])
        fresh_state = session_initial_state()
        fresh_state['last_user_at'] = current['state']['confirmed_at']
        self.assertEqual(json.loads(args[-2]), fresh_state)
        self.assertNotEqual(args[-3], current['binding_hash'])


def mode_snapshot(stage='MODE', *, mode='audio'):
    value = snapshot(stage)
    value['protocol_version'] = 2
    value['state'].update(protocol_version=2, mode=None if stage in ('WAIT_USER', 'MODE') else mode)
    value['binding_hash'] = _hash(_immutable(value))
    return value


def mode_promotion_fixture(mode='audio'):
    current, evidence = FreshIntakeStorePureTests().promotion_fixture()
    current['protocol_version'] = 2
    current['state'].update(protocol_version=2, mode=mode)
    current['binding_hash'] = _hash(_immutable(current))
    current['revision'] += 1
    final = evidence['events'][0]
    final.update(from_revision=current['revision'] - 1, to_revision=current['revision'])
    final['data']['state'] = deepcopy(current['state'])
    evidence['messages'][0]['intake_revision'] = current['revision'] - 1
    mode_event = digest('selected-' + mode)
    evidence['inbox'].append(dict(event_digest=mode_event))
    evidence['events'].append(dict(event_kind='ACTION_' + mode.upper(),
        from_revision=1, to_revision=2, inbox_event_digest=mode_event,
        data=dict(from_stage='MODE', stage='MOTIVE', state=mode_snapshot('MOTIVE', mode=mode)['state'])))
    evidence['messages'].append(dict(message_key='intake:mode', stage='MODE', intake_revision=1,
        state='ACCEPTED', provider_id='wamid.format-prompt', completed_at=iso(NOW - timedelta(minutes=2))))
    evidence.update(voice=[], audio=[])
    return current, evidence


class FreshIntakeFormatStorePureTests(unittest.TestCase):
    def test_version1_immutable_hash_and_snapshot_shape_are_preserved(self):
        current = snapshot('WAIT_USER')
        self.assertEqual(_hash(_immutable(current)),
            '4d92ccc565a5a543abad89eba42dc0fff73e36e5d90d688f281438f58dcd748f')
        self.assertNotIn('protocol_version', _immutable(current))
        row = (INTAKE, CLINIC, BINDING['sender_digest'], CALENDAR, BINDING,
            current['binding_hash'], current['request_ref'], True,
            NOW - timedelta(hours=1), NOW + timedelta(hours=20), 0,
            deepcopy(current['state']), NOW, 1)
        actual = _snapshot_row(row)
        self.assertNotIn('protocol_version', actual)
        self.assertEqual(_hash(_immutable(actual)), current['binding_hash'])
        self.assertEqual(actual['state'], current['state'])

    def test_version2_has_an_explicit_immutable_identity_and_matching_state(self):
        current = mode_snapshot('WAIT_USER')
        self.assertEqual(_protocol(current), 2)
        self.assertEqual(_immutable(current)['protocol_version'], 2)
        self.assertNotEqual(current['binding_hash'], snapshot('WAIT_USER')['binding_hash'])
        for changed in (dict(current, protocol_version=1), dict(current, protocol_version=True),
                        dict(current, state=initial_state())):
            with self.subTest(changed=changed.get('protocol_version')), self.assertRaises(_Denied):
                _immutable(changed)

    def test_preparation_refuses_invalid_versions_and_does_not_relabel_an_existing_intake(self):
        for version in (None, True, 1.0, 0, 3, '2'):
            store, conn = store_for()
            result = store.prepare_once(INTAKE, binding=BINDING, request_ref='approved-request',
                expires_at=iso(NOW + timedelta(hours=1)), self_review_approved=True,
                protocol_version=version)
            self.assertEqual(result.get('reason'), 'invalid_intake_protocol')
            self.assertFalse(conn.cur.queries)
        current = snapshot('WAIT_USER')
        for version, expected in ((1, 'ALREADY_PREPARED'), (2, 'CONFLICT')):
            cur = Cursor([('pg_advisory_xact_lock', [])])
            store, conn = store_for(cur)
            with patch.object(store, '_intake', return_value=current):
                result = store.prepare_once(INTAKE, binding=BINDING, request_ref=current['request_ref'],
                    expires_at=current['expires_at'], self_review_approved=True, protocol_version=version)
            self.assertEqual(result['status'], expected)
            self.assertEqual(conn.commits, 0)

    def test_version2_start_cannot_skip_the_format_question(self):
        before = mode_snapshot('WAIT_USER')
        after = mode_snapshot('MODE')['state']
        after['last_user_at'] = iso(NOW)
        self.assertTrue(_transition(before, after, digest('start-mode'), NOW))
        with self.assertRaises(_Denied):
            _transition(before, mode_snapshot('MOTIVE')['state'], digest('skip-mode'), NOW)

    def test_selected_format_is_preserved_by_every_later_transition(self):
        before = mode_snapshot('MODE')
        for mode in ('text', 'audio'):
            after = mode_snapshot('MOTIVE', mode=mode)['state']
            self.assertTrue(_transition(before, after, digest('select-' + mode), NOW))
            review = mode_snapshot('REVIEW_MOTIVE', mode=mode)['state']
            self.assertTrue(_transition(mode_snapshot('MOTIVE', mode=mode), review, digest('answer'), NOW))
            review['mode'] = 'audio' if mode == 'text' else 'text'
            with self.assertRaises(_Denied):
                _transition(mode_snapshot('MOTIVE', mode=mode), review, digest('change-mode'), NOW)
        corrected = mode_snapshot('MOTIVE')['state']
        self.assertTrue(_transition(mode_snapshot('FINAL_REVIEW'), corrected, digest('correct'), NOW))
        self.assertEqual(corrected['mode'], 'audio')

    def test_existing_state_cannot_upgrade_or_downgrade_protocol(self):
        with self.assertRaises(_Denied):
            _transition(snapshot('WAIT_USER'), mode_snapshot('MODE')['state'], digest('upgrade'), NOW)
        with self.assertRaises(_Denied):
            _transition(mode_snapshot('MOTIVE'), snapshot('REVIEW_MOTIVE')['state'], digest('downgrade'), NOW)

    def test_version2_promotion_requires_its_own_format_prompt_and_input(self):
        current, evidence = mode_promotion_fixture()
        _format_evidence(current, evidence)
        for mutate in (
            lambda e: e['events'].pop(),
            lambda e: e['messages'].pop(),
            lambda e: e['inbox'].pop(),
            lambda e: e['events'][-1].update(event_kind='ACTION_TEXT'),
            lambda e: e['messages'][-1].update(state='UNKNOWN'),
            lambda e: e['events'].append(deepcopy(e['events'][-1])),
        ):
            changed = deepcopy(evidence)
            mutate(changed)
            with self.assertRaises(_Denied): _format_evidence(current, changed)

    def test_version2_promotion_persists_the_selected_boolean_only_after_verification(self):
        for mode, selected in (('audio', True), ('text', False)):
            current, evidence = mode_promotion_fixture(mode)
            cur = Cursor([('INSERT INTO nexus_v7_test.v8_session_sessions', []),
                ('INSERT INTO nexus_v7_test.v8_session_events', []),
                ('INSERT INTO nexus_v7_test.v8_intake_events', [])])
            store, conn = store_for(cur)
            expected = dict(session_id=INTAKE, audio_enabled=selected)
            with patch.object(store, '_intake', return_value=current), \
                    patch.object(store, '_evidence', return_value=evidence), \
                    patch.object(store, '_now', return_value=NOW), \
                    patch.object(V8SessionStore, '_session', side_effect=[None, expected]):
                result = store.promote_once(INTAKE, verify=lambda *_: True)
            self.assertEqual(result, {'status': 'PROMOTED', 'session': expected})
            self.assertIs(cur.queries[0][1][6], selected)
            self.assertEqual(conn.commits, 1)

    def test_version2_uncertain_audio_prevents_promotion_before_any_verifier_or_write(self):
        current, evidence = mode_promotion_fixture()
        evidence['audio'] = [dict(state='UNKNOWN')]
        store, conn = store_for()
        with patch.object(store, '_intake', return_value=current), \
                patch.object(store, '_evidence', return_value=evidence):
            result = store.promote_once(INTAKE, verify=lambda *_: self.fail('Must stop before verification'))
        self.assertEqual(result.get('reason'), 'intake_audio_transport_unreconciled')
        self.assertFalse(conn.cur.queries)


@unittest.skipUnless(DSN, 'Disposable PostgreSQL DSN not configured')
class FreshIntakeStorePgTests(unittest.TestCase):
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
                    'v8_resume.sql', 'v8_durable_session.sql', 'v8_fresh_intake.sql',
                    'v8_intake_mode.sql'):
                conn.execute((ROOT / 'migrations' / filename).read_text())

    def connect(self, runtime=False):
        conn = self.psycopg.connect((RUNTIME_DSN or DSN) if runtime else DSN, autocommit=False,
            options='-c statement_timeout=5000 -c lock_timeout=3000')
        if conn.execute('SELECT current_database()').fetchone() != ('v7_disposable',):
            conn.close()
            raise RuntimeError('Refusing non-disposable database')
        if runtime: conn.execute('SET ROLE nexus_v6_runtime')
        conn.commit()
        return conn

    def sql(self, statement, args=(), *, runtime=False):
        with self.connect(runtime) as conn:
            cursor = conn.execute(statement, args)
            return cursor.fetchall() if cursor.description else []

    def now(self): return self.sql('SELECT clock_timestamp()')[0][0]

    def setUp(self):
        self.sql('TRUNCATE nexus_v7_test.v8_intake_states,nexus_v6_test.runs CASCADE')
        self.store = V8IntakeStore(self.connect, current_authority=lambda: True, enabled=True)
        self.expires_at = iso(self.now() + timedelta(hours=20))

    def prepare(self, intake_id=INTAKE, request_ref='approved-new-disposable-test'):
        return self.store.prepare_once(intake_id, binding=deepcopy(BINDING), request_ref=request_ref,
                                      expires_at=self.expires_at, self_review_approved=True)

    def signed(self, message, at):
        raw = json.dumps(dict(object='whatsapp_business_account', entry=[dict(changes=[dict(field='messages',
            value=dict(messaging_product='whatsapp', metadata=dict(phone_number_id=PHONE), messages=[message]))])])).encode()
        signature = 'sha256=' + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
        event = inspect_incoming(raw, signature, app_secret=SECRET, digest_key=KEY,
            clinic_id=CLINIC, phone_id=PHONE, sender=PATIENT, now=at)
        return raw, signature, event

    def input(self, current, *, choice=None):
        at = self.now()
        if current['state']['stage'] == 'WAIT_USER':
            # Meta timestamps have whole-second precision. The first authentic
            # greeting must fall after preparation, without inventing a future
            # timestamp or weakening the production evidence checks.
            created = datetime.fromisoformat(current['created_at'])
            remaining = (created.replace(microsecond=0) + timedelta(seconds=1) - at).total_seconds()
            if remaining > 0:
                time.sleep(min(1.05, remaining + 0.005))
            at = self.now()
            self.assertGreaterEqual(at.replace(microsecond=0), created)
        message = dict(id='wamid.input.' + str(current['revision']),
            **{'from': PATIENT}, timestamp=str(int(at.timestamp())))
        if current['state']['stage'] == 'WAIT_USER':
            message.update(type='text', text=dict(body='agendar'))
        else:
            plan = build_message(current, digest_key=KEY, recipient=PATIENT, presentation=presentation(at))
            self.assertEqual(self.store.plan_message(INTAKE, expected_revision=current['revision'], **plan)['status'], 'PLANNED')
            self.assertEqual(self.store.claim_message_once(INTAKE, plan['message_key'],
                expected_revision=current['revision'])['status'], 'CLAIMED')
            provider = 'wamid.prompt.' + str(current['revision'])
            receipt = self.store.finish_message_once(INTAKE, plan['message_key'], outcome='ACCEPTED', provider_id=provider)
            self.assertEqual(receipt['status'], 'RECORDED')
            action = next(a for a in plan['actions'] if a['choice'] == choice)
            at = self.now()
            message['timestamp'] = str(int(at.timestamp()))
            message.update(type='interactive', context=dict(id=provider), interactive=dict(type='button_reply',
                button_reply=dict(id=action['token'], title='Synthetic fixture')))
        raw, signature, event = self.signed(message, at)
        self.assertEqual(self.store.enqueue_raw(INTAKE, raw=raw, signature=signature,
            event_digest=event['event_digest'])['status'], 'ENQUEUED')
        if choice is not None:
            self.assertEqual(verify_reply(event, receipt['message'], current, digest_key=KEY, now=at), choice)
        state, label = apply_input(current,
            dict(event_digest=event['event_digest'], raw=raw, signature=signature),
            [receipt['message']] if choice is not None else [],
            app_secret=SECRET, digest_key=KEY, now=at)
        self.assertEqual(state, transition(current, event, choice=choice, now=at))
        result = self.store.commit_state(INTAKE, expected_revision=current['revision'], state=state,
            event_ref='input:' + event['event_digest'], event_kind=label, inbox_event_digest=event['event_digest'])
        self.assertEqual(result['status'], 'COMMITTED', result)
        return result['intake']

    def complete(self):
        prepared = self.prepare()
        self.assertEqual(prepared['status'], 'PREPARED', prepared)
        current = self.input(prepared['intake'])
        for choice in ('1', 'CONFIRM', '1', 'CONFIRM', '1', 'CONFIRM', '1', 'CONFIRM', 'CONFIRM'):
            current = self.input(current, choice=choice)
        self.assertEqual(current['state']['stage'], 'COMPLETE')
        return current

    def verify_complete(self, current, evidence):
        return verify_intake_evidence(current, evidence, app_secret=SECRET, digest_key=KEY,
                                      now=self.now())

    def test_preparation_is_empty_and_idempotent_and_blocks_a_second_active_solo(self):
        result = self.prepare()
        self.assertEqual(result['status'], 'PREPARED', result)
        self.assertEqual(result['intake']['state'], initial_state())
        self.assertEqual(self.store.list_messages(INTAKE), [])
        self.assertEqual(self.prepare()['status'], 'ALREADY_PREPARED')
        self.assertEqual(self.prepare(INTAKE + '-other')['status'], 'CONFLICT')
        result = self.prepare(INTAKE + '-other', 'separate-approved-request')
        self.assertEqual(result.get('reason'), 'another_fresh_intake_active')
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.v8_session_sessions'), [(0,)])

    def test_runtime_can_only_select_and_enqueue_raw_not_transition_or_promote(self):
        self.assertEqual(self.prepare()['status'], 'PREPARED')
        runtime = V8IntakeStore(lambda: self.connect(True), current_authority=lambda: True, enabled=True)
        self.assertEqual(runtime.snapshot(INTAKE)['state'], initial_state())
        event = digest('runtime-bytes')
        self.assertEqual(runtime.enqueue_raw(INTAKE, raw=b'unchanged raw bytes', signature='sha256=' + 'a' * 64,
            event_digest=event)['status'], 'ENQUEUED')
        self.assertEqual(runtime.enqueue_raw(INTAKE, raw=b'unchanged raw bytes', signature='sha256=' + 'a' * 64,
            event_digest=event)['status'], 'ALREADY_ENQUEUED')
        self.assertEqual(runtime.enqueue_raw(INTAKE, raw=b'replacement', signature='sha256=' + 'a' * 64,
            event_digest=event)['status'], 'CONFLICT')
        self.assertEqual(runtime.commit_state(INTAKE, expected_revision=0, state=initial_state(),
            event_ref='runtime:attempt', inbox_event_digest=event)['status'], 'NOT_COMMITTED')
        for table in ('v8_intake_states', 'v8_intake_inbox', 'v8_intake_events', 'v8_intake_outbox'):
            self.assertEqual(self.sql('SELECT has_table_privilege(current_user,%s,\'UPDATE\'),'
                'has_table_privilege(current_user,%s,\'DELETE\')', ('nexus_v7_test.' + table,) * 2, runtime=True), [(False, False)])
        self.assertEqual(self.sql("SELECT has_table_privilege(current_user,'nexus_v7_test.v8_intake_events','SELECT')",
            runtime=True), [(False,)])

    def test_full_signed_questionnaire_promotes_fresh_and_copies_no_old_effects(self):
        complete = self.complete()
        before = self.store.list_messages(INTAKE, with_presentation=True)
        result = self.store.promote_once(INTAKE, verify=self.verify_complete)
        self.assertEqual(result['status'], 'PROMOTED', result)
        current = result['session']
        self.assertEqual((current['phase'], current['generation'], current['revision']), ('NEEDS_OFFER', 0, 0))
        self.assertEqual(current['answers'], complete['state']['answers'])
        self.assertEqual(current['state']['last_user_at'], complete['state']['confirmed_at'])
        self.assertEqual(current['state']['options'], [])
        self.assertIsNone(current['state']['booking'])
        self.assertEqual(self.sql('SELECT origin_kind,fresh_intake_id,source_run_id,carried_run_id,'
            'source_revision,source_state_sha256,carried_state_sha256 FROM nexus_v7_test.v8_session_sessions'),
            [('FRESH_INTAKE', INTAKE, None, None, None, None, None)])
        self.assertEqual(V8SessionStore(self.connect, current_authority=lambda: True, enabled=True).list_messages(INTAKE), [])
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.v8_session_booking_claims'), [(0,)])
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.v8_session_inbox'), [(0,)])
        self.assertEqual(self.store.promote_once(INTAKE, verify=self.verify_complete)['status'], 'ALREADY_PROMOTED')
        self.assertEqual(self.store.list_messages(INTAKE, with_presentation=True), before)

    def test_new_solo_preserves_exact_old_booked_session_legacy_rows_and_receipts(self):
        from tests import test_v8_session_store as legacy
        fixture = legacy.SessionPgTests('test_confirmed_booking_has_persisted_receipt_and_no_second_claim')
        fixture.psycopg = self.psycopg
        with patch.multiple(legacy, CLINIC=CLINIC, CALENDAR=CALENDAR,
                            DIGEST=BINDING['sender_digest'], BINDING=deepcopy(BINDING)):
            fixture.setUp()
            fixture.approved()
            self.assertEqual(fixture.booking_epoch()['status'], 'CLAIMED')
            self.assertEqual(fixture.claim_booking()['status'], 'CLAIMED')
            booked = fixture.store().finish_booking_once(legacy.SESSION, outcome='CONFIRMED',
                provider_id='synthetic-original-booking', event_ref='original-booked-result')
            self.assertEqual(booked['session']['phase'], 'BOOKED')
            self.assertEqual(fixture.plan()['status'], 'PLANNED')
            self.assertEqual(fixture.store().claim_message(legacy.SESSION, 'resume:0:test')['status'], 'CLAIMED')
            self.assertEqual(fixture.store().record_send(legacy.SESSION, 'resume:0:test',
                outcome='ACCEPTED', provider_id='wamid.original-booked-receipt')['status'], 'RECORDED')
            fixture.store().record_epoch(legacy.SESSION, 'epoch-booking', phase='STOP_ATTEMPTED')
            fixture.store().record_epoch(legacy.SESSION, 'epoch-booking', phase='CLOSED', outcome='STOPPED')
        old_tables = ('nexus_v6_test.runs', 'nexus_v6_test.offers', 'nexus_v6_test.bookings',
            'nexus_v7_test.conversations', 'nexus_v7_test.intake_resumptions',
            'nexus_v7_test.inbox', 'nexus_v7_test.outbox')
        old = {table: self.sql('SELECT * FROM ' + table + ' ORDER BY 1') for table in old_tables}
        session_tables = ('v8_session_sessions', 'v8_session_inbox', 'v8_session_events',
                          'v8_session_outbox', 'v8_session_booking_claims', 'v8_session_epochs')
        history = {table: self.sql('SELECT * FROM nexus_v7_test.' + table +
            ' WHERE session_id=%s ORDER BY 1,2', (legacy.SESSION,)) for table in session_tables}
        self.complete()
        promoted = self.store.promote_once(INTAKE, verify=self.verify_complete)
        self.assertEqual(promoted['status'], 'PROMOTED', promoted)
        self.assertEqual(promoted['session']['state']['options'], [])
        self.assertIsNone(promoted['session']['state']['professional_event_digest'])
        self.assertIsNone(promoted['session']['state']['booking'])
        for table in old_tables:
            self.assertEqual(self.sql('SELECT * FROM ' + table + ' ORDER BY 1'), old[table], table)
        for table in session_tables:
            self.assertEqual(self.sql('SELECT * FROM nexus_v7_test.' + table +
                ' WHERE session_id=%s ORDER BY 1,2', (legacy.SESSION,)), history[table], table)
        self.assertEqual(self.store.receipt_route('wamid.original-booked-receipt', clinic_id=CLINIC,
            sender_digest=BINDING['sender_digest'], phone_id=PHONE), {'kind': 'SESSION', 'id': legacy.SESSION})

    def test_invalid_chain_or_incomplete_intake_cannot_be_promoted(self):
        self.assertEqual(self.prepare()['status'], 'PREPARED')
        result = self.store.promote_once(INTAKE, verify=lambda *_: True)
        self.assertEqual(result.get('reason'), 'complete_fresh_intake_required')
        current = self.store.snapshot(INTAKE)
        current = self.input(current)
        for choice in ('1', 'CONFIRM', '1', 'CONFIRM', '2', 'CONFIRM', 'CONFIRM'):
            current = self.input(current, choice=choice)
        self.assertEqual(current['state']['stage'], 'COMPLETE')
        self.assertEqual(self.store.promote_once(INTAKE, verify=lambda *_: False).get('reason'), 'completion_verification_failed')
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.v8_session_sessions'), [(0,)])

    def test_database_identity_history_and_receipts_cannot_be_rewritten(self):
        complete = self.complete()
        self.assertEqual(self.store.promote_once(INTAKE, verify=self.verify_complete)['status'], 'PROMOTED')
        statements = (
            "UPDATE nexus_v7_test.v8_intake_states SET expires_at=expires_at+interval '1 hour'",
            "UPDATE nexus_v7_test.v8_intake_states SET state_json=jsonb_set(state_json,'{stage}','\"WAIT_USER\"')",
            "UPDATE nexus_v7_test.v8_intake_inbox SET raw='changed'::bytea",
            'DELETE FROM nexus_v7_test.v8_intake_events',
            "UPDATE nexus_v7_test.v8_intake_outbox SET state='PLANNED',attempted_at=NULL,completed_at=NULL,provider_id=NULL",
            "UPDATE nexus_v7_test.v8_session_sessions SET origin_kind='LEGACY_ADOPTION',fresh_intake_id=NULL",
            'UPDATE nexus_v7_test.v8_session_sessions SET source_run_id=\'copied-source\'',
        )
        for statement in statements:
            with self.subTest(statement=statement), self.assertRaises(self.psycopg.Error): self.sql(statement)
        self.assertEqual(self.store.snapshot(INTAKE), complete)

    def test_received_status_keeps_the_accepted_prompt_valid_and_once_only(self):
        current = self.input(self.prepare()['intake'])
        plan = build_message(current, digest_key=KEY, recipient=PATIENT, presentation=presentation(self.now()))
        self.assertEqual(self.store.plan_message(INTAKE, **plan)['status'], 'PLANNED')
        self.assertEqual(self.store.claim_message_once(INTAKE, plan['message_key'], expected_revision=1)['status'], 'CLAIMED')
        self.assertEqual(self.store.finish_message_once(INTAKE, plan['message_key'], outcome='ACCEPTED',
            provider_id='wamid.status-prompt')['status'], 'RECORDED')
        proof = digest('signed-status-fixture')
        self.store.enqueue_raw(INTAKE, raw=b'synthetic delivery-only bytes', signature='sha256=' + 'e' * 64, event_digest=proof)
        result = self.store.commit_state(INTAKE, expected_revision=1, state=current['state'],
            event_ref='delivery:fixture', event_kind='STATUS', inbox_event_digest=proof)
        self.assertEqual(result['status'], 'COMMITTED')
        self.assertEqual(result['intake']['revision'], 1)
        self.assertEqual(self.store.pending_inputs(INTAKE), [])
        self.assertEqual(self.store.claim_message_once(INTAKE, plan['message_key'], expected_revision=1)['status'], 'ALREADY_CLAIMED')
        self.assertEqual(self.store.receipt_route('wamid.status-prompt', clinic_id=CLINIC,
            sender_digest=BINDING['sender_digest'], phone_id=PHONE), {'kind': 'INTAKE', 'id': INTAKE})


    def test_scoped_enqueue_during_promotion_keeps_one_destination_and_no_orphan(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from unittest.mock import patch
        with patch.dict(os.environ,{'NEXUS_V8_MULTI_PATIENT':'YES'}):
            complete=self.complete()
            with self.psycopg.connect(DSN,autocommit=True) as conn:
                self.assertEqual(conn.execute('SELECT current_database()').fetchone(),('v7_disposable',))
                conn.execute((ROOT/'migrations'/'v8_multi_unrouted.sql').read_text())
            scope={k:BINDING[k] for k in ('clinic_id','calendar_id','phone_id','sender_digest')}
            def restricted():
                conn=self.connect(True)
                conn.execute("SET application_name='nexus-v8-handoff-test'")
                conn.commit()
                return conn
            runtime=V8IntakeStore(restricted,current_authority=lambda:True,enabled=True)
            at=self.now()
            raw,sig,event=self.signed(dict(id='wamid.handoff.new',timestamp=str(int(at.timestamp())),
                **{'from':PATIENT},type='text',text={'body':'horarios'}),at)
            entered,release,attempting=Event(),Event(),Event()
            def verify(snapshot,evidence):
                self.assertTrue(self.verify_complete(snapshot,evidence))
                entered.set()
                self.assertTrue(release.wait(5))
                return True
            def receive():
                attempting.set()
                return runtime.enqueue_raw(INTAKE,raw=raw,signature=sig,event_digest=event['event_digest'],
                                           history_scope=scope,mailbox_guard=True)
            with ThreadPoolExecutor(max_workers=2) as pool:
                promotion=pool.submit(self.store.promote_once,INTAKE,verify=verify)
                try:
                    self.assertTrue(entered.wait(5))
                    ingress=pool.submit(receive)
                    self.assertTrue(attempting.wait(5))
                    # Verify PostgreSQL itself saw the competing transaction
                    # waiting for the advisory lock, not merely two threads.
                    until=time.monotonic()+2
                    blocked=False
                    while time.monotonic()<until:
                        blocked=self.sql("SELECT EXISTS(SELECT 1 FROM pg_stat_activity WHERE "
                            "application_name='nexus-v8-handoff-test' AND wait_event_type='Lock' "
                            "AND lower(wait_event)='advisory')")==[(True,)]
                        if blocked:break
                        time.sleep(0.02)
                    self.assertTrue(blocked,'receiver must actually wait on the handoff lock')
                finally:
                    release.set()
                self.assertEqual(promotion.result(timeout=10)['status'],'PROMOTED')
                self.assertEqual(ingress.result(timeout=10)['status'],'ENQUEUED')
            self.assertEqual(self.sql('SELECT raw,signature FROM nexus_v7_test.v8_session_inbox WHERE event_digest=%s',
                                      (event['event_digest'],)),[(raw,sig)])
            self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.v8_intake_inbox WHERE event_digest=%s',
                                      (event['event_digest'],)),[(0,)])
            self.assertEqual(receive()['status'],'ALREADY_ENQUEUED')
            self.assertEqual(self.store.snapshot(INTAKE),complete)
            print('V8_HANDOFF promoted=1 session_receipt=1 orphan=0 replay=0')

    def test_promotion_waits_for_pending_scoped_input_instead_of_abandoning_it(self):
        from unittest.mock import patch
        with patch.dict(os.environ,{'NEXUS_V8_MULTI_PATIENT':'YES'}):
            complete=self.complete()
            at=self.now()
            raw,sig,event=self.signed(dict(id='wamid.handoff.before',timestamp=str(int(at.timestamp())),
                **{'from':PATIENT},type='text',text={'body':'horarios'}),at)
            self.assertEqual(self.store.enqueue_raw(INTAKE,raw=raw,signature=sig,event_digest=event['event_digest'])['status'],'ENQUEUED')
            result=self.store.promote_once(INTAKE,verify=lambda *_:self.fail('must not promote with pending bytes'))
            self.assertEqual(result['status'],'WAIT_PENDING_INPUTS')
            self.assertEqual(self.store.pending_inputs(INTAKE)[0]['raw'],raw)
            self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.v8_session_sessions'),[(0,)])
            state,label=apply_input(complete,self.store.pending_inputs(INTAKE)[0],
                self.store.list_messages(INTAKE,with_presentation=True),app_secret=SECRET,digest_key=KEY,now=self.now())
            self.assertEqual(self.store.commit_state(INTAKE,expected_revision=complete['revision'],state=state,
                event_ref='input:'+event['event_digest'],event_kind=label,inbox_event_digest=event['event_digest'])['status'],'COMMITTED')
            self.assertEqual(self.store.promote_once(INTAKE,verify=self.verify_complete)['status'],'PROMOTED')
            print('V8_HANDOFF pending=preserved consumed=1 promoted=1')


    def test_late_signed_delivery_after_promotion_is_audited_without_session_replay(self):
        from scripts.v8_message_review import MessageReview
        from scripts.v8_multi_ingress import V8MultiIngress
        with patch.dict(os.environ,{'NEXUS_V8_MULTI_PATIENT':'YES'}):
            complete=self.complete()
            with self.psycopg.connect(DSN,autocommit=True) as conn:
                self.assertEqual(conn.execute('SELECT current_database()').fetchone(),('v7_disposable',))
                conn.execute((ROOT/'migrations'/'v8_multi_unrouted.sql').read_text())
            promoted=self.store.promote_once(INTAKE,verify=self.verify_complete)
            self.assertEqual(promoted['status'],'PROMOTED')
            messages=self.store.list_messages(INTAKE,with_presentation=True)
            summary=next(m for m in messages if m['stage']=='FINAL_REVIEW')
            at=self.now()
            raw=json.dumps(dict(object='whatsapp_business_account',entry=[dict(changes=[dict(field='messages',
                value=dict(messaging_product='whatsapp',metadata=dict(phone_number_id=PHONE),
                    statuses=[dict(id=summary['provider_id'],recipient_id=PATIENT,status='delivered',
                                   timestamp=str(int(at.timestamp())))]))])])).encode()
            sig='sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest()
            runtime=V8IntakeStore(lambda:self.connect(True),current_authority=lambda:True,enabled=True)
            session=V8SessionStore(lambda:self.connect(True),current_authority=lambda:True,enabled=True)
            receiver=V8MultiIngress(store=session,intake_store=runtime,app_secret=SECRET,digest_key=KEY,
                base_binding={k:BINDING[k] for k in ('clinic_id','calendar_id','professional_sender','phone_id')})
            self.assertEqual(receiver.receive(raw,sig),'ENQUEUED')
            self.assertEqual(receiver.receive(raw,sig),'ALREADY_ENQUEUED')
            owner=V8SessionStore(self.connect,current_authority=lambda:True,enabled=True)
            scope={k:BINDING[k] for k in ('clinic_id','calendar_id','phone_id')}
            review=MessageReview(owner,scope)
            self.assertEqual(review.audit_expired_intakes(),1)
            self.assertEqual(review.audit_expired_intakes(),0)
            self.assertEqual(self.sql("SELECT r.reason,i.raw,i.signature FROM nexus_v7_test.v8_expired_intake_review r "
                "JOIN nexus_v7_test.v8_intake_inbox i USING(intake_id,event_digest) WHERE r.intake_id=%s",(INTAKE,)),
                [('PROMOTED_INTAKE_UNCONSUMED',raw,sig)])
            self.assertEqual(owner.pending_inputs(INTAKE),[])
            self.assertEqual(owner.snapshot(INTAKE),promoted['session'])
            self.assertEqual(self.store.snapshot(INTAKE),complete)
            print('V8_LATE_RECEIPT audit=1 raw_preserved=1 session_replay=0')


if __name__ == '__main__':
    unittest.main()
