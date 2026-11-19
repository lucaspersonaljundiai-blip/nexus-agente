"""Pure transfer checks and real PostgreSQL atomicity/authority tests.

PostgreSQL tests refuse every database except v7_disposable. All WhatsApp and
Calendar effects are absent; fixtures represent already persisted source data.
Do not run this suite concurrently with other suites truncating the same DB.
"""
from dataclasses import replace
import json
import os
from pathlib import Path
from threading import Barrier, Thread
import unittest

from scripts.v7_conversation import Conversation, from_dict, to_dict
from scripts.v8_private_resume import (
    ResumeDenied, ResumeSource, V8PrivateResume, inspect_resume_source,
    resumed_conversation, source_state_sha256,
)


ROOT = Path(__file__).resolve().parents[1]
DSN = os.environ.get('NEXUS_V7_DISPOSABLE_TEST_DSN')
RUNTIME_DSN = os.environ.get('NEXUS_V7_DISPOSABLE_RUNTIME_DSN')
SOURCE = 'nia-v6-v7-v8-resume-source'
TARGET = 'nia-v6-v7-v8-resume-target'
CLINIC = 'v8-resume-disposable'
CALENDAR = 'v8-resume-test-calendar'
DIGEST = 'b' * 64
ANSWERS = (('motive', 'avaliacao_ficticia'), ('visit', 'primeira_consulta'),
           ('exams', 'sim'), ('exam_kind', 'radiografia_ficticia'))


def completed(**kwargs):
    return replace(Conversation(stage='ready', phase='text', revision=21,
                                audio_enabled=False, answers=ANSWERS,
                                greeting_digest='c' * 64, opening_audio_first=True),
                   **kwargs)


class ResumeStateTests(unittest.TestCase):
    def test_complete_answers_and_mode_survive_but_no_capability_is_copied(self):
        for voice in (False, True):
            original = completed(audio_enabled=voice, last_voice_digest='d' * 64)
            before = to_dict(original)
            result = resumed_conversation(before)
            self.assertEqual(result.answers, ANSWERS)
            self.assertIs(result.audio_enabled, voice)
            self.assertEqual((result.stage, result.phase, result.revision), ('ready', 'text', 0))
            self.assertIsNone(result.greeting_digest)
            self.assertIsNone(result.last_voice_digest)
            self.assertIsNone(result.voice_reply)
            self.assertIsNone(result.prompt_revision)
            self.assertIsNone(result.deferred_choice)
            self.assertFalse(result.voice_retry)
            self.assertFalse(result.skip_opening_audio)
            self.assertTrue(result.opening_audio_first)
            self.assertEqual(from_dict(to_dict(result)), result)
            self.assertEqual(to_dict(original), before)

    def test_answer_completeness_and_confirmed_terminal_state_are_required(self):
        invalid = (
            completed(answers=ANSWERS[:3]),
            completed(answers=ANSWERS[::-1]),
            completed(answers=ANSWERS + (ANSWERS[0],)),
            completed(answers=(ANSWERS[0], ANSWERS[1], ('exams', 'nao'), ANSWERS[3])),
            completed(stage='review_exam_kind', deferred_choice='1'),
            completed(greeting_digest=None),
            completed(skip_opening_audio=True),
            completed(voice_retry=True),
            completed(prompt_revision=19),
            completed(deferred_choice='1'),
        )
        for state in invalid:
            with self.subTest(state=state), self.assertRaises((ResumeDenied, ValueError)):
                resumed_conversation(to_dict(state))

    def test_no_exam_branch_remains_complete_without_invented_exam_kind(self):
        answers = (ANSWERS[0], ANSWERS[1], ('exams', 'nao_sei'))
        self.assertEqual(resumed_conversation(to_dict(completed(answers=answers))).answers, answers)

    def test_descriptor_hash_detects_answer_and_mode_changes(self):
        state = completed()
        original = source_state_sha256(to_dict(state))
        changed = replace(state, answers=(('motive', 'limpeza_ficticia'), *ANSWERS[1:]))
        self.assertNotEqual(original, source_state_sha256(to_dict(changed)))
        self.assertNotEqual(original, source_state_sha256(to_dict(replace(state, audio_enabled=True))))
        raw = to_dict(state)
        self.assertEqual(original, source_state_sha256(dict(reversed(list(raw.items())))))

    def test_descriptor_and_binding_validation_precede_connection_use(self):
        for args in ((SOURCE, True, 'a' * 64), (SOURCE, 0, 'a' * 64),
                     ('old-v6', 21, 'a' * 64), (SOURCE, 21, 'not-a-hash')):
            with self.subTest(args=args), self.assertRaises(ValueError):
                ResumeSource(*args)
        with self.assertRaises(ValueError):
            V8PrivateResume(lambda: self.fail('connected'), run_id=TARGET,
                            clinic_id=CLINIC, sender_digest=DIGEST, calendar_id='primary',
                            current_authority=lambda: True, enabled=True)


@unittest.skipUnless(DSN, 'Disposable PostgreSQL DSN not configured')
class ResumePgTests(unittest.TestCase):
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
                             'v8_solo_audio_delivery.sql', 'v8_resume.sql'):
                conn.execute((ROOT / 'migrations' / filename).read_text())
            grants = (ROOT / 'migrations/v6_runtime_grants_template.sql').read_text()
            # The checked-in template starts with psql meta-commands; the
            # disposable harness submits only its reviewed SQL transaction.
            grants = grants[grants.index('BEGIN;'):]
            conn.execute(grants.replace(':"v6_app_role"', '"nexus_v6_runtime"'))

    def sql(self, statement, args=()):
        with self.psycopg.connect(DSN, autocommit=True) as conn:
            cur = conn.execute(statement, args)
            return cur.fetchall() if cur.description else []

    def connect(self):
        conn = self.psycopg.connect(RUNTIME_DSN or DSN, autocommit=False,
                                   options='-c statement_timeout=5000 -c lock_timeout=3000')
        if conn.execute('SELECT current_database()').fetchone() != ('v7_disposable',):
            conn.close()
            raise RuntimeError('Refusing non-disposable runtime database')
        conn.execute('SET ROLE nexus_v6_runtime')
        conn.commit()
        return conn

    def setUp(self):
        self.sql('TRUNCATE nexus_v6_test.runs CASCADE')
        self.sql('INSERT INTO nexus_v6_test.runs '
                 '(run_id,clinic_id,calendar_id,opens_at,closes_at,authority_until,'
                 'fence_state,relay_enabled,consent_current,calendar_exclusive) '
                 "VALUES(%s,%s,%s,clock_timestamp()-interval '30 minutes',"
                 "clock_timestamp()-interval '10 minutes',clock_timestamp()-interval '5 minutes',"
                 "'CLOSED',FALSE,TRUE,TRUE)", (SOURCE, CLINIC, CALENDAR))
        self.add_target(TARGET)
        self.source_state = completed()
        self.sql('INSERT INTO nexus_v7_test.conversations '
                 '(run_id,clinic_id,sender_digest,state_json) VALUES(%s,%s,%s,%s::jsonb)',
                 (SOURCE, CLINIC, DIGEST, json.dumps(to_dict(self.source_state))))
        for revision, stage, kind, provider, delivery in (
                (1, 'welcome', 'audio', 'wamid.welcome', 'DELIVERED'),
                (19, 'review_exam_kind', 'text', 'wamid.final-review', None)):
            self.sql('INSERT INTO nexus_v7_test.outbox '
                     '(run_id,clinic_id,sender_digest,revision,stage,kind,payload_digest,state,'
                     'provider_id,claimed_at,completed_at,delivery_state) '
                     "VALUES(%s,%s,%s,%s,%s,%s,%s,'ACCEPTED',%s,clock_timestamp(),clock_timestamp(),%s)",
                     (SOURCE, CLINIC, DIGEST, revision, stage, kind, 'e' * 64, provider, delivery))
        self.sql('INSERT INTO nexus_v7_test.inbox '
                 '(run_id,clinic_id,sender_digest,event_digest,prompt_revision,choice) '
                 "VALUES(%s,%s,%s,%s,19,'1')", (SOURCE, CLINIC, DIGEST, 'f' * 64))
        self.allowed = True
        self.source = self.inspect()

    def add_target(self, run_id):
        self.sql('INSERT INTO nexus_v6_test.runs '
                 '(run_id,clinic_id,calendar_id,opens_at,closes_at,authority_until,'
                 'fence_state,relay_enabled,consent_current,calendar_exclusive) '
                 "VALUES(%s,%s,%s,statement_timestamp()-interval '1 minute',"
                 "statement_timestamp()+interval '19 minutes',statement_timestamp()+interval '20 minutes',"
                 "'RUNNING',TRUE,TRUE,TRUE)", (run_id, CLINIC, CALENDAR))

    def inspect(self):
        return inspect_resume_source(self.connect, source_run_id=SOURCE, clinic_id=CLINIC,
                                     sender_digest=DIGEST, calendar_id=CALENDAR,
                                     read_authority=lambda: self.allowed)

    def store(self, **kwargs):
        options = dict(run_id=TARGET, clinic_id=CLINIC, sender_digest=DIGEST,
                       calendar_id=CALENDAR, current_authority=lambda: self.allowed, enabled=True)
        options.update(kwargs)
        return V8PrivateResume(self.connect, **options)

    def target_state(self, target=TARGET):
        rows = self.sql('SELECT state_json FROM nexus_v7_test.conversations WHERE run_id=%s', (target,))
        return from_dict(rows[0][0]) if rows else None

    def assert_empty_destination(self):
        self.assertIsNone(self.target_state())
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.intake_resumptions'), [(0,)])

    def set_source(self, state):
        self.sql('UPDATE nexus_v7_test.conversations SET state_json=%s::jsonb WHERE run_id=%s',
                 (json.dumps(to_dict(state)), SOURCE))

    def test_transfer_is_atomic_preserves_source_and_has_no_external_effect(self):
        before = self.sql('SELECT * FROM nexus_v7_test.conversations WHERE run_id=%s', (SOURCE,))
        self.assertEqual(self.store().provision_once(self.source), 'PROVISIONED')
        result = self.target_state()
        self.assertEqual(result.answers, ANSWERS)
        self.assertFalse(result.audio_enabled)
        self.assertEqual(result.revision, 0)
        self.assertIsNone(result.greeting_digest)
        self.assertEqual(self.sql('SELECT * FROM nexus_v7_test.conversations WHERE run_id=%s', (SOURCE,)), before)
        self.assertEqual(self.sql('SELECT source_run_id,source_revision,source_state_sha256 '
                                 'FROM nexus_v7_test.intake_resumptions WHERE target_run_id=%s', (TARGET,)),
                         [(SOURCE, self.source.revision, self.source.state_sha256)])
        for table in ('nexus_v7_test.outbox', 'nexus_v7_test.inbox', 'nexus_v6_test.bookings',
                      'nexus_v6_test.offers', 'nexus_v6_test.leases', 'nexus_v6_test.outbound_attempts'):
            self.assertEqual(self.sql('SELECT count(*) FROM ' + table + ' WHERE run_id=%s', (TARGET,)), [(0,)])
        self.assertEqual(self.sql('SELECT fence_state,relay_enabled FROM nexus_v6_test.runs WHERE run_id=%s',
                                 (SOURCE,)), [('CLOSED', False)])

    def test_duplicate_and_concurrent_requests_transfer_once(self):
        barrier = Barrier(5)
        results = []
        def attempt():
            barrier.wait(timeout=5)
            results.append(self.store().provision_once(self.source))
        threads = [Thread(target=attempt) for _ in range(5)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
        self.assertEqual(results.count('PROVISIONED'), 1)
        self.assertEqual(results.count('ALREADY_RESUMED'), 4)
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.intake_resumptions'), [(1,)])

    def test_expected_revision_and_hash_are_both_pinned(self):
        self.assertEqual(self.store().provision_once(replace(self.source, revision=22)), 'DENIED')
        self.assert_empty_destination()
        self.set_source(replace(self.source_state, answers=(('motive', 'limpeza_ficticia'), *ANSWERS[1:])))
        self.assertEqual(self.store().provision_once(self.source), 'DENIED')
        self.assert_empty_destination()

    def test_source_with_wrong_calendar_or_missing_recipient_cannot_transfer(self):
        self.sql('UPDATE nexus_v6_test.runs SET calendar_id=%s WHERE run_id=%s', ('foreign-calendar', SOURCE))
        self.assertEqual(self.store().provision_once(self.source), 'DENIED')
        self.assert_empty_destination()
        self.sql('UPDATE nexus_v6_test.runs SET calendar_id=%s WHERE run_id=%s', (CALENDAR, SOURCE))
        self.assertEqual(self.store(sender_digest='a' * 64).provision_once(self.source), 'DENIED')
        self.assert_empty_destination()

    def test_incomplete_greeting_or_missing_final_confirmation_denies(self):
        self.set_source(replace(self.source_state, greeting_digest=None))
        self.assertEqual(self.store().provision_once(self.source), 'DENIED')
        self.set_source(self.source_state)
        self.sql('DELETE FROM nexus_v7_test.inbox WHERE run_id=%s', (SOURCE,))
        self.assertEqual(self.store().provision_once(self.source), 'DENIED')
        self.assert_empty_destination()

    def test_voice_mode_is_preserved_and_old_voice_reference_is_not_replayed(self):
        self.set_source(replace(self.source_state, audio_enabled=True, last_voice_digest='a' * 64))
        descriptor = self.inspect()
        self.assertEqual(self.store().provision_once(descriptor), 'PROVISIONED')
        self.assertTrue(self.target_state().audio_enabled)
        self.assertIsNone(self.target_state().last_voice_digest)
        self.assertIsNone(self.target_state().voice_reply)

    def test_last_voice_digest_alone_is_not_final_confirmation_proof(self):
        self.set_source(replace(self.source_state, audio_enabled=True, last_voice_digest='a' * 64))
        self.sql('DELETE FROM nexus_v7_test.inbox WHERE run_id=%s', (SOURCE,))
        with self.assertRaises(ResumeDenied):
            self.inspect()
        descriptor = ResumeSource(SOURCE, 21, source_state_sha256(to_dict(
            replace(self.source_state, audio_enabled=True, last_voice_digest='a' * 64))))
        self.assertEqual(self.store().provision_once(descriptor), 'DENIED')
        self.assert_empty_destination()

    def test_opening_must_have_delivery_not_only_acceptance(self):
        self.sql("UPDATE nexus_v7_test.outbox SET delivery_state=NULL WHERE run_id=%s AND kind='audio'", (SOURCE,))
        self.assertEqual(self.store().provision_once(self.source), 'DENIED')
        self.assert_empty_destination()

    def test_uncertain_source_output_blocks_transfer(self):
        self.sql('INSERT INTO nexus_v7_test.outbox '
                 '(run_id,clinic_id,sender_digest,revision,stage,kind,payload_digest,state,claimed_at) '
                 "VALUES(%s,%s,%s,30,'availability_lookup','text',%s,'UNKNOWN',clock_timestamp())",
                 (SOURCE, CLINIC, DIGEST, 'a' * 64))
        self.assertEqual(self.store().provision_once(self.source), 'DENIED')
        self.assert_empty_destination()

    def test_even_confirmed_booking_or_active_lease_blocks_transfer(self):
        self.sql('INSERT INTO nexus_v6_test.bookings '
                 '(run_id,clinic_id,calendar_id,operation_ref,slot_id,state,event_id) '
                 "VALUES(%s,%s,%s,'existing-booking','slot-1','CONFIRMED','event-1')",
                 (SOURCE, CLINIC, CALENDAR))
        self.assertEqual(self.store().provision_once(self.source), 'DENIED')
        self.assert_empty_destination()
        self.sql('DELETE FROM nexus_v6_test.bookings WHERE run_id=%s', (SOURCE,))
        self.sql("INSERT INTO nexus_v6_test.leases(run_id,lease_ref,state) VALUES(%s,'active-lease','ACTIVE')", (SOURCE,))
        self.assertEqual(self.store().provision_once(self.source), 'DENIED')
        self.assert_empty_destination()

    def test_existing_offer_requires_a_different_continuation_contract(self):
        self.sql('INSERT INTO nexus_v6_test.offers '
                 '(run_id,clinic_id,sender_digest,offer_ref,expires_at,options_json) '
                 "VALUES(%s,%s,%s,'old-offer',clock_timestamp()-interval '1 minute','[]'::jsonb)",
                 (SOURCE, CLINIC, DIGEST))
        self.assertEqual(self.store().provision_once(self.source), 'DENIED')
        self.assert_empty_destination()

    def test_target_must_be_running_unused_and_have_a_complete_offer_window(self):
        self.sql("UPDATE nexus_v6_test.runs SET fence_state='READY',relay_enabled=FALSE WHERE run_id=%s", (TARGET,))
        self.assertEqual(self.store().provision_once(self.source), 'DENIED')
        self.sql("UPDATE nexus_v6_test.runs SET fence_state='RUNNING',relay_enabled=TRUE,"
                 "closes_at=clock_timestamp()+interval '5 minutes' WHERE run_id=%s", (TARGET,))
        self.assertEqual(self.store().provision_once(self.source), 'DENIED')
        self.assert_empty_destination()

    def test_existing_welcome_is_never_overwritten(self):
        welcome = to_dict(Conversation(phase='waiting', opening_audio_first=True))
        self.sql('INSERT INTO nexus_v7_test.conversations '
                 '(run_id,clinic_id,sender_digest,state_json) VALUES(%s,%s,%s,%s::jsonb)',
                 (TARGET, CLINIC, DIGEST, json.dumps(welcome)))
        self.assertEqual(self.store().provision_once(self.source), 'DENIED')
        self.assertEqual(to_dict(self.target_state()), welcome)
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.intake_resumptions'), [(0,)])

    def test_authority_expiry_rolls_back_both_inserts(self):
        checks = []
        def authority():
            checks.append(True)
            return len(checks) < 3
        self.assertEqual(self.store(current_authority=authority).provision_once(self.source), 'DENIED')
        self.assertEqual(len(checks), 3)
        self.assert_empty_destination()

    def test_lost_commit_ack_is_unknown_and_the_durable_record_prevents_duplicate(self):
        class LostAck:
            def __init__(self, conn):
                self.conn = conn
            def __getattr__(self, name):
                return getattr(self.conn, name)
            def commit(self):
                self.conn.commit()
                raise OSError('simulated lost commit acknowledgement')
        store = self.store()
        store.connect = lambda: LostAck(self.connect())
        self.assertEqual(store.provision_once(self.source), 'RESUME_COMMIT_UNKNOWN_NO_RETRY')
        self.assertIsNotNone(self.target_state())
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.intake_resumptions'), [(1,)])
        self.assertEqual(self.store().provision_once(self.source), 'ALREADY_RESUMED')
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.intake_resumptions'), [(1,)])

    def test_source_cannot_be_consumed_by_another_target_or_form_a_chain(self):
        self.assertEqual(self.store().provision_once(self.source), 'PROVISIONED')
        with self.assertRaises(ResumeDenied):
            self.inspect()
        self.sql("UPDATE nexus_v6_test.runs SET fence_state='CLOSED',relay_enabled=FALSE WHERE run_id=%s", (TARGET,))
        other = 'nia-v6-v7-v8-resume-next'
        self.add_target(other)
        self.assertEqual(self.store(run_id=other).provision_once(self.source), 'DENIED')
        self.assertIsNone(self.target_state(other))
        with self.assertRaises(ResumeDenied):
            inspect_resume_source(self.connect, source_run_id=TARGET, clinic_id=CLINIC,
                                  sender_digest=DIGEST, calendar_id=CALENDAR, read_authority=lambda: True)

    def test_provenance_is_append_only_for_runtime_role(self):
        self.assertEqual(self.store().provision_once(self.source), 'PROVISIONED')
        with self.connect() as conn, self.assertRaises(self.psycopg.errors.InsufficientPrivilege):
            conn.execute('UPDATE nexus_v7_test.intake_resumptions SET source_revision=22')
        with self.connect() as conn, self.assertRaises(self.psycopg.errors.InsufficientPrivilege):
            conn.execute('DELETE FROM nexus_v7_test.intake_resumptions')


if __name__ == '__main__':
    unittest.main()
