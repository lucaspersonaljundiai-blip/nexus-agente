"""Real durable ledger/registry transactions; provider transport alone is fake."""
from contextlib import contextmanager
import hashlib
import base64
import sqlite3
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock,patch
from nexus_adaptacao import nia_welcome_image as image
from nexus_adaptacao import nia_audio as audio
from nexus_adaptacao import operator_whatsapp_send as operator
from nexus_adaptacao import family_recorded_audio as recorded
from nexus_adaptacao.nia_home_menu import WELCOME
import test_operator_whatsapp_send as ledger
from test_family_recorded_audio import Cursor as ProofCursor,environment,NOW,EVENT,PATIENT


class Images(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=str(Path(self.temp.name)/'ledger.sqlite')
        self.config=dict(clinic='test',phone=audio.PHONE,recipient='5511900000001',
            key=b'fixture-key'*4,version='v99.0',meta_token='x'*64)
        with sqlite3.connect(self.path) as db:
            for ddl in operator._SCHEMA:db.execute(ddl)
            db.execute('CREATE TABLE nexus_nia_image_assets_v1(phone_id TEXT,clip_id TEXT,asset_sha256 TEXT,asset_size INTEGER,state TEXT,media_id TEXT,error_code INTEGER,attempted_at TEXT,updated_at TEXT,PRIMARY KEY(phone_id,clip_id))')
        p=patch.object(operator,'_connect',self.connect);p.start();self.addCleanup(p.stop)

    @contextmanager
    def connect(self,*args):
        db=sqlite3.connect(self.path)
        class Cursor(ledger.Cursor):
            def execute(self,sql,args=()):
                sql=sql.replace('public.nexus_nia_image_assets_v1','nexus_nia_image_assets_v1')
                sql=sql.replace("updated_at>CURRENT_TIMESTAMP-INTERVAL '24 hours'",'1')
                super().execute(sql,args)
        class Connection(ledger.Connection):
            def cursor(self):return Cursor(self.connection)
        try:yield Connection(db);db.commit()
        except BaseException:db.rollback();raise
        finally:db.close()

    def send(self,wire,guard=lambda:True):
        return image.send_image_once(self.config,media_id='12345678',event='a'*64,guard=guard,wire=wire)

    def test_shipped_image_bytes_match_the_owner_approved_pin(self):
        root=Path(__file__).resolve().parents[2]/'private_assets'
        data=base64.b64decode(b''.join((root/f'nia_welcome_image_20261114.b64.part{i:02d}').read_bytes().strip() for i in range(1,33)),validate=True)
        self.assertEqual(len(data),image.SIZE)
        self.assertEqual(hashlib.sha256(data).hexdigest(),image.SHA256)

    def test_send_claim_commits_before_http_and_replay_does_not_send(self):
        def provider(*args):
            with sqlite3.connect(self.path) as db:self.assertEqual(db.execute('SELECT state FROM nexus_operator_whatsapp_attempts').fetchone(),('attempted',))
            return audio.GraphResult('accepted','wamid.image_fixture')
        wire=Mock();wire.send_image.side_effect=provider
        self.assertTrue(self.send(wire)['provider_accepted'])
        self.assertEqual(self.send(wire)['external_attempts_this_call'],0)
        self.assertEqual(wire.send_image.call_count,1)

    def test_unknown_result_is_consumed_and_guard_revocation_after_claim_blocks_http(self):
        wire=Mock();wire.send_image.return_value=audio.GraphResult('unknown')
        self.assertEqual(self.send(wire)['state'],'unknown');self.send(wire)
        self.assertEqual(wire.send_image.call_count,1)
        with sqlite3.connect(self.path) as db:db.execute('DELETE FROM nexus_operator_whatsapp_attempts')
        guard=Mock(side_effect=[True,False]);wire.reset_mock()
        with self.assertRaises(audio.AudioRejected):self.send(wire,guard)
        wire.send_image.assert_not_called()
        with sqlite3.connect(self.path) as db:self.assertEqual(db.execute('SELECT state FROM nexus_operator_whatsapp_attempts').fetchone(),('attempted',))

    def test_registry_upload_is_claimed_once_and_unknown_never_retried(self):
        data=b'fixture-png';registry=image.ImageRegistry(self.connect);wire=Mock()
        def provider(*args):
            with sqlite3.connect(self.path) as db:self.assertEqual(db.execute('SELECT state FROM nexus_nia_image_assets_v1').fetchone(),('attempted',))
            return audio.GraphResult('unknown')
        wire.upload_png.side_effect=provider
        with patch.object(image,'SIZE',len(data)),patch.object(image,'SHA256',hashlib.sha256(data).hexdigest()):
            self.assertEqual(registry.upload_once(data,wire,guard=lambda:True)['state'],'unknown')
            with self.assertRaises(audio.AudioRejected):registry.upload_once(data,wire,guard=lambda:True)
        self.assertEqual(wire.upload_png.call_count,1)

    def test_welcome_requires_exact_current_persisted_reply_and_audio_opt_in(self):
        cfg=recorded._config(environment(),'nexus-piloto',PATIENT)[0]
        cur=ProofCursor();cur.stage='main_menu';cur.reply=WELCOME
        self.assertEqual(recorded._current(cur,cfg,'c'*64,EVENT,('PAI',))[0],(1,'new_conversation'))
        for field,value in (('enabled',False),('consent',False),('event','b'*64),('delivery','unknown')):
            cur=ProofCursor();cur.stage='main_menu';cur.reply=WELCOME;setattr(cur,field,value)
            with self.assertRaises(audio.AudioRejected):recorded._current(cur,cfg,'c'*64,EVENT,('PAI',))
        self.assertIsNone(recorded.select_question('booked',WELCOME))

    def test_default_off_and_bad_image_bytes_make_no_provider_request(self):
        self.assertEqual(image.send_after_text_once({},clinic_id='foreign',sender='bad',event_digest='bad')['state'],'disabled')
        wire=image.MetaImageTransport(self.config,enabled=True)
        with patch.object(wire,'_post') as post,self.assertRaises(audio.AudioRejected):wire.upload_png(b'not-the-approved-image')
        post.assert_not_called()


if __name__=='__main__':unittest.main()
