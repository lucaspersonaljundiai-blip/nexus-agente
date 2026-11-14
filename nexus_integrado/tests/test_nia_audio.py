"""Audio authorization and actual durable claims; only provider HTTP is fake."""
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from nexus_adaptacao import nia_audio as audio
from nexus_adaptacao import operator_whatsapp_send as sender
import test_operator_whatsapp_send as ledger
import test_private_read_controls_pg as pg
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts'))
import private_nia_audio_pilot as pilot


def fixture_catalog():
    rows=[]
    for n in range(1,31):
        rows.append(dict(number=n,clip_id='nia_'+chr(96+n%26+1)*2+'_v1',
            sha256=hashlib.sha256(b'fixture-mp3').hexdigest(),file=f'audios/{n:02d}_fixture.mp3',
            size_bytes=11,required_state_conditions=['safe_state'],
            delivery_mode='text_only_reference' if n==27 else
                'requires_explicit_final_ack_policy' if n==18 else 'audio_and_text_when_authorized',
            expected_script='Fala fictícia.'))
    for n,c in enumerate(rows): c['clip_id']='nia_'+('a'*(n+1))+'_v1'
    return dict(clip_count=30,clips=rows)


class CatalogTests(unittest.TestCase):
    def catalog(self,data=None):
        raw=json.dumps(data or fixture_catalog()).encode()
        return audio.Catalog(raw,expected_sha256=hashlib.sha256(raw).hexdigest())

    def test_pinned_catalog_rejects_mutation_duplicate_or_missing_clip(self):
        raw=json.dumps(fixture_catalog()).encode()
        with self.assertRaises(audio.AudioRejected):audio.Catalog(raw+b' ',expected_sha256=hashlib.sha256(raw).hexdigest())
        for data in (dict(clip_count=30,clips=fixture_catalog()['clips'][:-1]),
                dict(clip_count=30,clips=[fixture_catalog()['clips'][0]]*30)):
            with self.assertRaises(audio.AudioRejected):self.catalog(data)

    def test_bytes_must_match_pinned_content_and_cannot_escape_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'audios').mkdir()
            p=root/'audios/01_fixture.mp3';p.write_bytes(b'fixture-mp3')
            c=self.catalog()
            self.assertEqual(c.bytes_for(root,1),b'fixture-mp3')
            p.write_bytes(b'wrong-bytes')
            with self.assertRaises(audio.AudioRejected):c.bytes_for(root,1)
            p.unlink();p.symlink_to(root/'outside.mp3');(root/'outside.mp3').write_bytes(b'fixture-mp3')
            with self.assertRaises(audio.AudioRejected):c.bytes_for(root,1)
        data=fixture_catalog();data['clips'][0]['file']='../outside.mp3'
        with self.assertRaises(audio.AudioRejected):self.catalog(data)

    def test_consent_stop_text_only_and_deadline_fail_closed(self):
        c=self.catalog();now=datetime.now(timezone.utc)
        s=audio.AudioState('5511900000001',c.clip(1).clip_id,'a'*64,now+timedelta(minutes=5),
            True,True,False,True,frozenset({'safe_state','paired_text_accepted'}))
        def check(clip,state):return audio.check_state(clip,state,recipient=s.recipient,source_event=s.source_event,now=now)
        self.assertTrue(check(c.clip(1),s))
        for change in (dict(consent=False),dict(audio_enabled=False),dict(stopped=True),
                dict(channel_window_open=False),dict(facts=frozenset()),
                dict(expires_at=now+timedelta(seconds=30)),dict(recipient='5511900000002')):
            with self.subTest(change=change),self.assertRaises(audio.AudioRejected):check(c.clip(1),replace(s,**change))
        for n in (18,27):
            with self.assertRaises(audio.AudioRejected):check(c.clip(n),replace(s,clip_id=c.clip(n).clip_id))

    def test_does_not_invite_voice_input_before_transcription_integration(self):
        c=self.catalog();now=datetime.now(timezone.utc);clip=c.clip(2)
        s=audio.AudioState('5511900000001',clip.clip_id,'a'*64,now+timedelta(minutes=5),
            True,True,False,True,frozenset({'safe_state','paired_text_accepted'}))
        with self.assertRaises(audio.AudioRejected):audio.check_state(clip,s,recipient=s.recipient,source_event=s.source_event,now=now)
        s=replace(s,facts=s.facts|{'patient_audio_input_ready'})
        self.assertTrue(audio.check_state(clip,s,recipient=s.recipient,source_event=s.source_event,now=now))

    def test_all_actual_assets_match_catalog_and_original_owner_archive(self):
        catalog=audio.approved_catalog()
        obj=object.__new__(pilot.PrivateAudioPilot)
        with obj.archive() as z:
            for n in range(1,31):
                clip=catalog.clip(n);raw=z.read('NIA_30_audios/'+clip.file)
                self.assertEqual(len(raw),clip.size)
                self.assertEqual(hashlib.sha256(raw).hexdigest(),clip.sha256)

    def test_success_recordings_require_every_real_backend_condition(self):
        catalog=audio.approved_catalog();now=datetime.now(timezone.utc)
        for n in (9,12,14,17,22,24,26):
            clip=catalog.clip(n)
            facts=frozenset(clip.conditions)|{'paired_text_accepted'}
            state=audio.AudioState('5511900000001',clip.clip_id,'a'*64,
                now+timedelta(minutes=5),True,True,False,True,facts)
            self.assertTrue(audio.check_state(clip,state,recipient=state.recipient,source_event=state.source_event,now=now))
            for missing in facts:
                with self.subTest(clip=n,missing=missing),self.assertRaises(audio.AudioRejected):
                    audio.check_state(clip,replace(state,facts=facts-{missing}),recipient=state.recipient,source_event=state.source_event,now=now)


class DurableAudioTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=str(Path(self.temp.name)/'ledger.sqlite')
        self.config=dict(clinic='test',phone=audio.PHONE,recipient='5511900000001',
            key=b'fixture-key'*4,version='v99.0',meta_token='x'*64,audio_enabled=True)
        with sqlite3.connect(self.path) as db:
            for ddl in sender._SCHEMA:db.execute(ddl)
            db.execute('CREATE TABLE nexus_nia_audio_assets_v1(phone_id TEXT,clip_id TEXT,asset_sha256 TEXT,asset_size INTEGER,state TEXT,media_id TEXT,error_code INTEGER,attempted_at TEXT,updated_at TEXT,PRIMARY KEY(phone_id,clip_id))')
        self.patcher=patch.object(sender,'_connect',self.connect);self.patcher.start();self.addCleanup(self.patcher.stop)
        self.clip=audio.Clip(1,'nia_welcome_v1',hashlib.sha256(b'fixture-mp3').hexdigest(),
            'audios/01_welcome.mp3',11,('safe_state',),'audio_and_text_when_authorized','Olá!')
        self.now=datetime.now(timezone.utc)
        self.state=audio.AudioState(self.config['recipient'],self.clip.clip_id,'a'*64,
            self.now+timedelta(minutes=10),True,True,False,True,frozenset({'safe_state','paired_text_accepted'}))

    @contextmanager
    def connect(self,*args):
        db=sqlite3.connect(self.path,timeout=5)
        class Cursor(ledger.Cursor):
            def execute(self,sql,args=()):
                super().execute(sql.replace('public.nexus_nia_audio_assets_v1','nexus_nia_audio_assets_v1'),args)
        class Connection(ledger.Connection):
            def cursor(self):return Cursor(self.connection)
        try:yield Connection(db);db.commit()
        except BaseException:db.rollback();raise
        finally:db.close()

    def send(self,wire,**kw):
        args=dict(clip=self.clip,media_id='12345678',source_event='a'*64,
            state_loader=lambda:self.state,wire=wire,clock=lambda:self.now,
            request_id='audio-fixture-001',enabled=True)
        args.update(kw)
        return audio.send_recorded_audio_once(self.config,**args)

    def test_send_claim_is_committed_before_http_and_replay_never_resends(self):
        owner=self
        class Wire:
            calls=0
            def send_audio(self,to,media):
                with sqlite3.connect(owner.path) as db:
                    owner.assertEqual(db.execute('SELECT state FROM nexus_operator_whatsapp_attempts').fetchone(),('attempted',))
                self.calls+=1
                return audio.GraphResult('accepted','wamid.audio_fixture')
        wire=Wire();first=self.send(wire);again=self.send(wire)
        self.assertTrue(first['provider_accepted']);self.assertFalse(first['delivery_confirmed'])
        self.assertEqual(again['external_attempts_this_call'],0);self.assertEqual(wire.calls,1)
        with self.assertRaises(sender.SendError):self.send(wire,media_id='87654321')
        self.assertEqual(wire.calls,1)

    def test_unknown_provider_result_stays_consumed(self):
        class Wire:
            calls=0
            def send_audio(self,*args):self.calls+=1;return audio.GraphResult('unknown')
        wire=Wire();self.assertEqual(self.send(wire)['state'],'unknown');self.send(wire)
        self.assertEqual(wire.calls,1)

    def test_expired_authority_after_claim_never_calls_provider_or_unlocks(self):
        from unittest.mock import Mock
        wire=Mock();states=iter((self.state,replace(self.state,stopped=True)))
        with self.assertRaises(audio.AudioRejected):self.send(wire,state_loader=lambda:next(states))
        wire.send_audio.assert_not_called()
        with sqlite3.connect(self.path) as db:self.assertEqual(db.execute('SELECT state FROM nexus_operator_whatsapp_attempts').fetchone(),('attempted',))

    def test_claim_commit_uncertainty_prevents_any_http(self):
        from unittest.mock import Mock
        wire=Mock()
        with patch.object(sender,'_claim',side_effect=OSError),self.assertRaises(OSError):self.send(wire)
        wire.send_audio.assert_not_called()

    def test_receipt_sink_failure_never_retries_a_send(self):
        from unittest.mock import Mock
        wire=Mock();wire.send_audio.return_value=audio.GraphResult('accepted','wamid.audio_fixture')
        sink=Mock(side_effect=OSError)
        with self.assertRaises(OSError):self.send(wire,private_receipt_sink=sink)
        self.send(wire)
        self.assertEqual(wire.send_audio.call_count,1)

    def test_audio_receipts_reuse_exact_existing_operator_correlation(self):
        from unittest.mock import Mock
        wire=Mock();wire.send_audio.return_value=audio.GraphResult('accepted','wamid.audio_fixture')
        self.send(wire)
        recipient_digest=sender._digest(self.config,'operator-recipient','test',self.config['recipient'])
        provider_digest=sender._digest(self.config,'operator-provider','test',audio.PHONE,recipient_digest,'wamid.audio_fixture')
        sender._store_operator_receipts(self.config,recipient_digest,[(provider_digest,'delivered',None)],batch=False,other_items=False)
        self.assertTrue(sender.status(self.config,'audio-fixture-001')['delivery_confirmed'])

    def test_upload_claim_committed_before_network_and_never_retried(self):
        owner=self
        class Wire:
            calls=0
            def upload_mp3(self,data):
                with sqlite3.connect(owner.path) as db:owner.assertEqual(db.execute('SELECT state FROM nexus_nia_audio_assets_v1').fetchone(),('attempted',))
                self.calls+=1;return audio.GraphResult('accepted','12345678')
        registry=audio.MediaRegistry(self.connect);wire=Wire()
        self.assertEqual(registry.upload_once(self.clip,b'fixture-mp3',wire,guard=lambda:True)['state'],'ready')
        self.assertEqual(registry.upload_once(self.clip,b'fixture-mp3',wire,guard=lambda:True)['external_attempts'],0)
        self.assertEqual(wire.calls,1)

    def test_corrupt_audio_fails_before_claim_or_upload(self):
        from unittest.mock import Mock
        wire=Mock();registry=audio.MediaRegistry(self.connect)
        with self.assertRaises(audio.AudioRejected):registry.upload_once(self.clip,b'wrong-bytes',wire,guard=lambda:True)
        wire.upload_mp3.assert_not_called()
        with sqlite3.connect(self.path) as db:self.assertEqual(db.execute('SELECT count(*) FROM nexus_nia_audio_assets_v1').fetchone(),(0,))


class TransportTests(unittest.TestCase):
    def config(self):return dict(phone=audio.PHONE,version='v99.0',meta_token='fixture-'+('x'*64),recipient='5511900000001')

    def test_default_off_other_phone_and_arbitrary_media_urls_rejected(self):
        with self.assertRaises(audio.AudioRejected):audio.MetaAudioTransport(self.config())
        with self.assertRaises(audio.AudioRejected):audio.MetaAudioTransport(dict(self.config(),phone='99999999'),enabled=True)
        wire=audio.MetaAudioTransport(self.config(),enabled=True)
        with patch.object(wire,'_post') as post:
            for media in ('https://evil.test/audio.mp3','abc','1234','12345?token=x'):
                with self.assertRaises(audio.AudioRejected):wire.send_audio(self.config()['recipient'],media)
            with self.assertRaises(audio.AudioRejected):wire.send_audio('5511900000002','12345678')
            post.assert_not_called()

    def test_upload_multipart_and_message_body_are_separate_exact_requests(self):
        wire=audio.MetaAudioTransport(self.config(),enabled=True)
        with patch.object(wire,'_post',return_value=audio.GraphResult('accepted','12345678')) as post:
            wire.upload_mp3(b'fixture-mp3')
            args,kw=post.call_args
            self.assertEqual(args[0],'media');self.assertTrue(kw['upload'])
            self.assertIn(b'name="messaging_product"\r\n\r\nwhatsapp',args[1])
            self.assertIn(b'Content-Type: audio/mpeg',args[1]);self.assertIn(b'fixture-mp3',args[1])
            wire.send_audio(self.config()['recipient'],'12345678')
            args,kw=post.call_args
            self.assertEqual(args[0],'messages');self.assertFalse(kw['upload'])
            self.assertEqual(json.loads(args[1])['audio'],{'id':'12345678'})
            self.assertNotIn('link',json.loads(args[1])['audio'])

    def test_provider_expiration_and_ambiguous_network_remain_distinct(self):
        from unittest.mock import MagicMock
        wire=audio.MetaAudioTransport(self.config(),enabled=True)
        con=MagicMock();response=con.getresponse.return_value
        response.status=400;response.read.return_value=b'{"error":{"code":190,"message":"PRIVATE"}}'
        with patch.object(audio.http.client,'HTTPSConnection',return_value=con):
            result=wire.send_audio(self.config()['recipient'],'12345678')
        self.assertEqual((result.state,result.error_code),('rejected',190));self.assertNotIn('PRIVATE',repr(result))
        with patch.object(audio.http.client,'HTTPSConnection',side_effect=TimeoutError):
            self.assertEqual(wire.send_audio(self.config()['recipient'],'12345678').state,'unknown')


@unittest.skipIf(pg.BIN is None,'Requires embedded PostgreSQL')
class AudioSchemaPostgresTests(unittest.TestCase):
    setUp=pg.ControlsPostgresTests.setUp
    run_sql=pg.ControlsPostgresTests.run_sql

    def test_exact_schema_blocks_invalid_ready_row_and_runtime_mutation(self):
        self.run_sql('SET SESSION AUTHORIZATION nexus_inbox_teste;\n'+audio.ASSET_SCHEMA_SQL.replace('\n',' ')+'\n')
        self.run_sql("DO $$ BEGIN BEGIN INSERT INTO public.nexus_nia_audio_assets_v1 VALUES('1368227223044885','clip',repeat('a',64),10,'ready',NULL,NULL,now(),now()); RAISE EXCEPTION USING ERRCODE='XX001'; EXCEPTION WHEN check_violation THEN NULL; END; END $$;\n")
        self.run_sql("SET SESSION AUTHORIZATION nexus_pilot_runtime_v1;\nDO $$ BEGIN BEGIN SELECT * FROM public.nexus_nia_audio_assets_v1; RAISE EXCEPTION USING ERRCODE='XX001'; EXCEPTION WHEN insufficient_privilege THEN NULL; END; END $$;\n")

    def test_private_grant_deadline_and_identity_are_immutable_and_retain_history(self):
        self.run_sql('SET SESSION AUTHORIZATION nexus_inbox_teste;\n'+pilot.RUN_DDL.replace('\n',' ')+'\n')
        self.run_sql("SET SESSION AUTHORIZATION nexus_inbox_teste;\nINSERT INTO public.nexus_nia_audio_private_runs_v1(run_id,approval,recipient_digest,source_event,catalog_sha256,opens_at,closes_at,state) VALUES('test','approval','digest','event','catalog',now(),now()+interval '20 minutes','prepared');\n")
        for statement in ("UPDATE public.nexus_nia_audio_private_runs_v1 SET closes_at=closes_at+interval '1 minute'",
                "UPDATE public.nexus_nia_audio_private_runs_v1 SET state='audio_accepted'",
                'DELETE FROM public.nexus_nia_audio_private_runs_v1',
                'TRUNCATE public.nexus_nia_audio_private_runs_v1'):
            self.run_sql("DO $$ BEGIN BEGIN "+statement+"; RAISE EXCEPTION USING ERRCODE='XX001'; EXCEPTION WHEN raise_exception THEN NULL; END; END $$;\n")

    def test_private_operator_schema_uses_public_with_catalog_first_search_path(self):
        self.run_sql('SET SESSION AUTHORIZATION nexus_inbox_teste; SET search_path=pg_catalog,public;\n'+';\n'.join(ddl.replace('\n',' ') for ddl in pilot.OPERATOR_SCHEMA)+';\n')
        self.run_sql("DO $$ BEGIN IF to_regclass('public.nexus_operator_whatsapp_attempts') IS NULL OR to_regclass('public.nexus_operator_whatsapp_receipts') IS NULL OR to_regclass('pg_catalog.nexus_operator_whatsapp_attempts') IS NOT NULL THEN RAISE EXCEPTION 'Wrong schema'; END IF; END $$;\n")


if __name__=='__main__':unittest.main()
