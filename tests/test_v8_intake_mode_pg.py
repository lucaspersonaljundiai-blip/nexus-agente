"""Versioned storage/SQL gates, only on the named disposable PostgreSQL DB.

All inputs, provider identifiers and voice proofs are synthetic fixtures. These
tests exercise storage constraints, not actual audio delivery or recognition.
The owner verifier stub in the promotion case is intentional: independent
cryptographic/audio replay is exercised by the worker/evidence suite.
"""
from copy import deepcopy
import json
import unittest

from scripts.v8_intake_protocol import initial_state
from scripts.v8_intake_store import V8IntakeStore
from tests import test_v8_intake_store as fixture
from tests.test_v8_intake_store import (
    BINDING, DSN, INTAKE, PHONE, CLINIC, ROOT,
    digest,
)


@unittest.skipUnless(DSN, 'Disposable PostgreSQL DSN not configured')
class FreshIntakeModePgTests(unittest.TestCase):
    setUpClass = classmethod(fixture.FreshIntakeStorePgTests.setUpClass.__func__)
    connect = fixture.FreshIntakeStorePgTests.connect
    sql = fixture.FreshIntakeStorePgTests.sql
    now = fixture.FreshIntakeStorePgTests.now
    setUp = fixture.FreshIntakeStorePgTests.setUp
    signed = fixture.FreshIntakeStorePgTests.signed
    input = fixture.FreshIntakeStorePgTests.input

    def prepare(self, *, version=2):
        return self.store.prepare_once(INTAKE, binding=deepcopy(BINDING),
            request_ref='approved-format-disposable-test', expires_at=self.expires_at,
            self_review_approved=True, protocol_version=version)

    def complete(self, mode='AUDIO'):
        prepared = self.prepare()
        self.assertEqual(prepared['status'], 'PREPARED', prepared)
        current = self.input(prepared['intake'])
        self.assertEqual(current['state']['stage'], 'MODE')
        for choice in (mode, '1', 'CONFIRM', '1', 'CONFIRM', '2', 'CONFIRM', 'CONFIRM'):
            current = self.input(current, choice=choice)
        self.assertEqual(current['state']['stage'], 'COMPLETE')
        return current

    def test_new_version_requires_mode_and_preserves_the_selected_format(self):
        prepared = self.prepare()
        self.assertEqual(prepared['status'], 'PREPARED', prepared)
        self.assertEqual(prepared['intake']['protocol_version'], 2)
        self.assertEqual(prepared['intake']['state'], initial_state(protocol_version=2))
        self.assertEqual(self.prepare(version=1)['status'], 'CONFLICT')
        current = self.input(prepared['intake'])
        self.assertEqual(current['state']['stage'], 'MODE')
        current = self.input(current, choice='AUDIO')
        self.assertEqual((current['state']['stage'], current['state']['mode']), ('MOTIVE', 'audio'))
        for statement in (
            'UPDATE nexus_v7_test.v8_intake_states SET protocol_version=1',
            "UPDATE nexus_v7_test.v8_intake_states SET revision=revision+1,"
                "state_json=jsonb_set(state_json,'{mode}','\"text\"')",
            "UPDATE nexus_v7_test.v8_intake_states SET revision=revision+1,"
                "state_json=jsonb_set(state_json,'{protocol_version}','1')",
        ):
            with self.subTest(statement=statement), self.assertRaises(self.psycopg.Error):
                self.sql(statement)
        self.assertEqual(self.store.snapshot(INTAKE), current)

    def test_migration_reapplication_preserves_legacy_and_versioned_state(self):
        for version in (1, 2):
            with self.subTest(version=version):
                if version == 2:
                    self.setUp()
                prepared = self.prepare(version=version)
                self.assertEqual(prepared['status'], 'PREPARED', prepared)
                before = self.store.snapshot(INTAKE)
                with self.connect() as conn:
                    conn.execute((ROOT / 'migrations' / 'v8_intake_mode.sql').read_text())
                after = self.store.snapshot(INTAKE)
                self.assertEqual(after, before)
                if version == 1:
                    self.assertNotIn('protocol_version', after)
                    self.assertEqual(after['state'], initial_state())

    def test_owner_promotion_persists_audio_choice_without_rewriting_complete_intake(self):
        complete = self.complete('AUDIO')
        before = self.store.list_messages(INTAKE, with_presentation=True)
        result = self.store.promote_once(INTAKE, verify=lambda *_: True)
        self.assertEqual(result['status'], 'PROMOTED', result)
        self.assertIs(result['session']['audio_enabled'], True)
        self.assertEqual(result['session']['answers'], complete['state']['answers'])
        self.assertEqual(self.store.snapshot(INTAKE), complete)
        self.assertEqual(self.store.list_messages(INTAKE, with_presentation=True), before)
        self.assertEqual(self.store.promote_once(INTAKE, verify=lambda *_: True)['status'], 'ALREADY_PROMOTED')
        with self.assertRaises(self.psycopg.Error):
            self.sql('UPDATE nexus_v7_test.v8_session_sessions SET audio_enabled=FALSE')

    def test_owner_promotion_keeps_text_choice_false(self):
        complete = self.complete('TEXT')
        result = self.store.promote_once(INTAKE, verify=lambda *_: True)
        self.assertEqual(result['status'], 'PROMOTED', result)
        self.assertIs(result['session']['audio_enabled'], False)
        self.assertEqual(self.store.snapshot(INTAKE), complete)

    def test_voice_proof_is_owner_only_immutable_and_references_an_inbox_event(self):
        self.assertEqual(self.prepare()['status'], 'PREPARED')
        event = digest('voice-disposable-fixture')
        self.assertEqual(self.store.enqueue_raw(INTAKE, raw=b'synthetic audio envelope',
            signature='sha256=' + 'b' * 64, event_digest=event)['status'], 'ENQUEUED')
        self.sql('INSERT INTO nexus_v7_test.v8_intake_voice '
            '(intake_id,event_digest,proof_json,proof_hmac) VALUES(%s,%s,%s::jsonb,%s)',
            (INTAKE, event, json.dumps({'fixture': True}), 'a' * 64))
        for statement in (
            "UPDATE nexus_v7_test.v8_intake_voice SET proof_json='{}'::jsonb",
            'DELETE FROM nexus_v7_test.v8_intake_voice',
        ):
            with self.subTest(statement=statement), self.assertRaises(self.psycopg.Error):
                self.sql(statement)
        with self.assertRaises(self.psycopg.Error):
            self.sql('SELECT proof_json FROM nexus_v7_test.v8_intake_voice', runtime=True)
        with self.assertRaises(self.psycopg.Error):
            self.sql('INSERT INTO nexus_v7_test.v8_intake_voice '
                '(intake_id,event_digest,proof_json,proof_hmac) VALUES(%s,%s,%s::jsonb,%s)',
                (INTAKE, digest('missing-envelope'), '{}', 'a' * 64))

    def test_audio_receipts_are_single_attempt_and_route_both_parent_scopes(self):
        self.complete('AUDIO')
        self.assertEqual(self.store.promote_once(INTAKE, verify=lambda *_: True)['status'], 'PROMOTED')
        for scope, stage, purpose in (('INTAKE', 'MODE', 'OPENING'), ('SESSION', 'RESUME', 'PROMPT')):
            key = 'audio:disposable-' + scope.lower()
            provider = 'wamid.disposable-audio-' + scope.lower()
            self.sql('INSERT INTO nexus_v7_test.v8_intake_audio_outbox '
                '(intake_id,scope,message_key,intake_revision,stage,purpose,context_sha256,'
                'descriptor_json,payload_json,payload_sha256,expires_at) '
                'VALUES(%s,%s,%s,1,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s)',
                (INTAKE, scope, key, stage, purpose, digest(scope),
                 '{}', '{}', digest(key), self.expires_at))
            self.sql("UPDATE nexus_v7_test.v8_intake_audio_outbox SET state='ATTEMPTED',"
                'attempted_at=clock_timestamp() WHERE intake_id=%s AND scope=%s AND message_key=%s',
                (INTAKE, scope, key))
            self.sql("UPDATE nexus_v7_test.v8_intake_audio_outbox SET state='ACCEPTED',"
                'provider_id=%s,completed_at=clock_timestamp() '
                'WHERE intake_id=%s AND scope=%s AND message_key=%s', (provider, INTAKE, scope, key))
            runtime = V8IntakeStore(lambda: self.connect(True), current_authority=lambda: True, enabled=True)
            self.assertEqual(runtime.receipt_route(provider, clinic_id=CLINIC,
                sender_digest=BINDING['sender_digest'], phone_id=PHONE), {'kind': scope, 'id': INTAKE})
            with self.assertRaises(self.psycopg.Error):
                self.sql("UPDATE nexus_v7_test.v8_intake_audio_outbox SET state='ATTEMPTED' "
                    'WHERE intake_id=%s AND scope=%s AND message_key=%s', (INTAKE, scope, key))
        self.assertEqual(self.sql("SELECT has_table_privilege(current_user,"
            "'nexus_v7_test.v8_intake_audio_outbox','INSERT'),has_table_privilege(current_user,"
            "'nexus_v7_test.v8_intake_audio_outbox','UPDATE')", runtime=True), [(False, False)])


    def test_audio_ack_recovery_retries_only_local_receipt_and_waits_delivery(self):
        from datetime import timedelta
        from types import SimpleNamespace
        from unittest.mock import patch
        from scripts.v8_intake_audio import STATIC_AUDIO_ASSETS, validate_descriptor
        from scripts.v8_intake_media import MediaJournal,IntakeMediaCoordinator
        current=self.input(self.prepare()['intake'])
        self.assertEqual(current['state']['stage'],'MODE')
        _,sha,size=STATIC_AUDIO_ASSETS['MODE']
        asset=dict(version=1,stage='MODE',asset_sha256=sha,asset_size=size,
                   media_id='9988776655443322',expires_at=(self.now()+timedelta(days=20)).isoformat())
        asset=validate_descriptor(asset)
        journal=MediaJournal(self.store)
        sent,completed=[],[]
        def send(*args,**kwargs):
            sent.append(1)
            return SimpleNamespace(state='ACCEPTED',provider_id='wamid.synthetic.audioack')
        media=IntakeMediaCoordinator(journal=journal,audio_authority=SimpleNamespace(resolve=lambda *a,**kw:asset),
            transport=SimpleNamespace(send_audio_once=send),binding=BINDING,
            app_secret=fixture.SECRET,digest_key=fixture.KEY,clock=self.now)
        real=journal.finish
        def finish(*args,**kwargs):
            completed.append(kwargs['provider_id'])
            if len(completed)==1:
                return {'status':'COMMIT_UNKNOWN_NO_RETRY'}
            return real(*args,**kwargs)
        with self.store.leadership(INTAKE) as acquired:
            self.assertTrue(acquired)
            with patch.object(journal,'finish',side_effect=finish):
                self.assertEqual(media.before_prompt(current),'WAIT_AUDIO_DELIVERY')
            self.assertEqual(media.before_prompt(current),'WAIT_AUDIO_DELIVERY')
        self.assertEqual(sent,[1])
        self.assertEqual(completed,['wamid.synthetic.audioack']*2)
        self.assertEqual([(m['state'],m['provider_id']) for m in journal.messages(INTAKE)],
                         [('ACCEPTED','wamid.synthetic.audioack')])
        print('V8_AUDIO_ACK local_completion=2 provider_sends=1 wait_delivery=1')


if __name__ == '__main__':
    unittest.main()
