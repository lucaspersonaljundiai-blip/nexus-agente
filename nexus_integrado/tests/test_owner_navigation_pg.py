"""Real disposable SCRAM PostgreSQL; Meta/TLS-inspection mocked, no app DB.

The embedded binary lacks SSL. Production sslmode=require rejection is tested
against that real server; only its pg_stat_ssl Boolean is adapted for subsequent
state/transaction tests. No production code or TLS setting is weakened.
"""
import base64
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import socket
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import test_private_read_controls_pg as pg
from test_owner_navigation_pilot import OWNER,raw_event
from nexus_adaptacao import owner_navigation_pilot as pilot
from nexus_adaptacao import nia_audio as audio,operator_whatsapp_send as operator
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts'))
from private_owner_navigation import PrivateOwnerNavigation
from private_nia_audio_pilot import SERVICE


@unittest.skipIf(pg.BIN is None,'Requires embedded PostgreSQL')
class OwnerNavigationPostgresTests(unittest.TestCase):
    run_sql=pg.ControlsPostgresTests.run_sql

    def setUp(self):
        pg.ControlsPostgresTests.setUp(self)
        try:
            with socket.socket() as sock:
                sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        except PermissionError:self.skipTest('Host forbids listening sockets; run on approved test builder')
        self.run_sql("ALTER ROLE nexus_inbox_teste PASSWORD 'synthetic-test-only-password-not-a-user-secret';\n")
        (self.data/'pg_hba.conf').write_text('host all all 127.0.0.1/32 scram-sha-256\n')
        opts=f'-h 127.0.0.1 -k "" -p {port}'
        start=subprocess.run([str(pg.BIN/'pg_ctl'),'-D',str(self.data),'-l',str(Path(self.temp.name)/'server.log'),'-o',opts,'-w','start'],capture_output=True,text=True,timeout=15)
        self.assertEqual(start.returncode,0,start.stderr+(Path(self.temp.name)/'server.log').read_text())
        self.addCleanup(lambda:subprocess.run([str(pg.BIN/'pg_ctl'),'-D',str(self.data),'-m','immediate','-w','stop'],capture_output=True,timeout=15))
        from psycopg.conninfo import make_conninfo
        dsn=make_conninfo(host='127.0.0.1',port=port,dbname='nexus_whatsapp_inbox_teste',user='nexus_inbox_teste',password='synthetic-test-only-password-not-a-user-secret',sslmode='require',require_auth='scram-sha-256')
        env={'RENDER_SERVICE_ID':SERVICE,'PILOT_DATABASE_ADMIN_DSN':dsn,
            'PILOT_BROWSER_ENCRYPTION_KEY_B64':base64.b64encode(b'e'*32).decode(),
            'NEXUS_META_TEST_CLINIC_ID':'nexus-piloto','NEXUS_META_TEST_PHONE_NUMBER_ID':audio.PHONE,
            'NEXUS_META_ALLOWED_TEST_SENDER':OWNER,'NEXUS_META_GRAPH_VERSION':'v23.0',
            'NEXUS_META_ACCESS_TOKEN':'fixture-token-'+'x'*40,'NEXUS_META_EVENT_DIGEST_KEY':'k'*40,
            'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({'nexus-piloto':audio.PHONE})}
        self.private=PrivateOwnerNavigation(env);p=self.private;c=p.config
        import psycopg
        with self.assertRaises(psycopg.OperationalError):
            with p.connect():pass
        fixture_dsn=make_conninfo(dsn,sslmode='disable')
        case=self
        class Cursor:
            def __init__(self,cur):self.cur=cur;self.tls=False
            def __enter__(self):self.cur.__enter__();return self
            def __exit__(self,*a):return self.cur.__exit__(*a)
            def execute(self,sql,args=()):
                self.tls='(SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())' in sql
                return self.cur.execute(sql,args)
            def fetchone(self):
                row=self.cur.fetchone()
                if self.tls:
                    case.assertTrue(all(row[:-1]));case.assertIs(row[-1],False)
                    return (*row[:-1],True)
                return row
            def fetchall(self):return self.cur.fetchall()
            @property
            def rowcount(self):return self.cur.rowcount
        class Connection:
            def __init__(self):self.con=psycopg.connect(fixture_dsn,connect_timeout=5)
            def __enter__(self):self.con.__enter__();return self
            def __exit__(self,*a):return self.con.__exit__(*a)
            def cursor(self):return Cursor(self.con.cursor())
            def commit(self):return self.con.commit()
        p.connect=Connection;p.store.connect=Connection;p.registry=audio.MediaRegistry(Connection)
        patcher=patch.object(operator,'_connect',lambda config:Connection());patcher.start();self.addCleanup(patcher.stop)
        with p.connect() as con,con.cursor() as cur:
            cur.execute('CREATE TABLE public.nexus_meta_sandbox_events(clinic_id TEXT,event_key TEXT,kind TEXT,sender_digest TEXT,event_timestamp BIGINT,received_at BIGINT,delivery_state TEXT,fingerprint TEXT)')
            cur.execute('INSERT INTO public.nexus_meta_sandbox_events(clinic_id,event_key,kind,sender_digest,event_timestamp,received_at) VALUES(%s,%s,%s,%s,%s,%s)',('nexus-piloto','d'*64,'message',operator._digest(c,'sender',c['clinic'],OWNER),int(time.time()),int(time.time())))
            cur.execute(audio.ASSET_SCHEMA_SQL)
            for n in (1,3,4,28):
                clip=p.catalog.clip(n)
                cur.execute("INSERT INTO public.nexus_nia_audio_assets_v1 VALUES(%s,%s,%s,%s,'ready',%s,NULL,clock_timestamp(),clock_timestamp())",(audio.PHONE,clip.clip_id,clip.sha256,clip.size,str(12345678+n)))
        p.prepare_navigation(pilot.APPROVAL)

    def ingest(self,body,identity,kind='text'):
        raw=raw_event(body,kind,identity=identity)
        event=pilot.parse(raw,owner=OWNER,phone=audio.PHONE)
        return self.private.store.ingest(raw,event)

    def test_real_commit_dedup_intake_stop_and_immutable_scope_with_mock_meta(self):
        p=self.private;sent=[]
        def wire(suffix,raw,content_type,upload):
            if upload:
                self.assertEqual(suffix,'media');self.assertIn(b'image/png',raw)
                return audio.GraphResult('accepted','1234567890123')
            self.assertEqual((suffix,content_type,upload),('messages','application/json',False))
            doc=json.loads(raw);self.assertEqual(doc['to'],OWNER)
            with p.connect() as con,con.cursor() as cur:
                cur.execute("SELECT count(*) FROM public.nexus_operator_whatsapp_attempts WHERE state='attempted'")
                self.assertEqual(cur.fetchone(),(1,))
            sent.append(doc);return audio.GraphResult('accepted','wamid.owner-pg-fixture-'+str(len(sent)))
        with patch.object(p.wire,'_post',side_effect=wire):
            self.assertEqual(p.step(),'processed')
            for index,(body,kind) in enumerate((('NXH1.agendar','list_reply'),('2','text'),('1','text'),('2','text')),1):
                self.assertTrue(self.ingest(body,'wamid.owner-pg-in-'+str(index),kind)['new'])
                self.assertEqual(p.step(),'processed')
            self.assertFalse(self.ingest('2','wamid.owner-pg-in-2')['new'])
            self.assertEqual(p.step(),'waiting');self.assertEqual(len(sent),9)
            with self.assertRaises(pilot.Unavailable):self.ingest('3','wamid.owner-pg-in-2')
            self.assertTrue(self.ingest('PARAR','wamid.owner-pg-stop')['stopped'])
            with self.assertRaises(pilot.Unavailable):p.step()
            self.assertEqual(len(sent),9)
        with p.connect() as con,con.cursor() as cur:
            cur.execute('SELECT phase,reason,visit,exams,enabled FROM '+pilot.RUNS)
            self.assertEqual(cur.fetchone(),('stopped',2,1,2,False))
            cur.execute('SELECT count(*) FROM '+pilot.EVENTS+" WHERE state='accepted'")
            self.assertEqual(cur.fetchone(),(5,))
            cur.execute('SELECT count(*) FROM '+pilot.REFS);self.assertEqual(cur.fetchone(),(9,))
        import psycopg
        for sql in ('UPDATE '+pilot.RUNS+" SET closes_at=closes_at+interval '1 minute'",'UPDATE '+pilot.RUNS+' SET enabled=TRUE','DELETE FROM '+pilot.RUNS):
            with self.assertRaises(psycopg.errors.RaiseException):
                with p.connect() as con,con.cursor() as cur:cur.execute(sql)

    def test_unknown_real_attempt_is_not_replayed_or_mislabeled(self):
        p=self.private
        with patch.object(p.wire,'_post',return_value=audio.GraphResult('unknown')) as wire:
            self.assertEqual(p.step(),'unconfirmed');self.assertEqual(p.step(),'waiting')
            self.assertEqual(wire.call_count,1)
        with p.connect() as con,con.cursor() as cur:
            cur.execute('SELECT state FROM '+pilot.EVENTS);self.assertEqual(cur.fetchone(),('unknown',))
        with self.assertRaises(pilot.Busy):self.ingest('MENU','wamid.blocked-after-unknown')
        p.close()

    def test_real_queue_backpressure_and_reply_limit_keep_scope_bounded(self):
        p=self.private
        with self.assertRaises(pilot.Busy):self.ingest('MENU','wamid.queued-before-welcome')
        with p.connect() as con,con.cursor() as cur:
            cur.execute('UPDATE '+pilot.EVENTS+" SET state='canceled'")
            cur.execute('UPDATE '+pilot.RUNS+' SET version=24')
        with self.assertRaises(pilot.Unavailable):self.ingest('MENU','wamid.quota-exhausted')
        self.assertTrue(self.ingest('PARAR','wamid.stop-after-quota')['stopped'])


if __name__=='__main__':unittest.main()
