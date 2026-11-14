"""Offline acceptance: real sender continuation, persisted proof and no I/O."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import time
import unittest
from unittest.mock import Mock, patch

from nexus_adaptacao import family_recorded_audio as f
from nexus_adaptacao import family_pilot_send_once as sender
from nexus_adaptacao import nia_audio as audio
from nexus_adaptacao import operator_whatsapp_send as operator
import test_private_read_controls_pg as pg

NOW = datetime(2026,11,14,7,tzinfo=timezone.utc)
PATIENT = '5511900000002'
OWNER = '5511900000001'
EVENT = 'a'*64


def environment():
    return {f.FLAG:'1','NEXUS_META_FAMILY_PILOT_ENABLED':'1',
        'NEXUS_META_FAMILY_PILOT_SEND_ENABLED':'1','NEXUS_META_FAMILY_SEND_APPROVED':'1',
        'NEXUS_FAMILY_SEND_ALLOWED_ROLE':'PAI','NEXUS_META_ALLOWED_TEST_SENDER':OWNER,
        'NEXUS_META_TEST_PHONE_NUMBER_ID':audio.PHONE,'NEXUS_META_EVENT_DIGEST_KEY':'k'*40,
        'NEXUS_META_ACCESS_TOKEN':'fixture-token-'+'x'*40,'NEXUS_META_GRAPH_VERSION':'v23.0',
        'NEXUS_META_POSTGRES_DSN':'postgresql://fixture:fixture@127.0.0.1/fixture'}


class Cursor:
    def __init__(self):
        self.role='PAI';self.consent=True;self.stage='visit';self.enabled=True
        self.event=EVENT;self.seen=NOW;self.channel_end=NOW+timedelta(hours=23)
        self.reply='E primeira consulta (1) ou retorno (2)?';self.delivery='accepted'
        self.window=(NOW-timedelta(minutes=1),NOW+timedelta(minutes=10))
        self.now=NOW;self.ref=True;self.queries=[]
    def execute(self,sql,args=()):
        self.queries.append((sql,args));self.sql=sql
        if sql.startswith('SELECT role,consent_confirmed'):self.row=(self.role,self.consent)
        elif "SELECT current_user='nexus_pilot_runtime_v1'" in sql:self.row=(True,)
        elif sql.startswith('SELECT role FROM'):self.row=(self.role,)
        elif sql.startswith('SELECT stage'):self.row=(self.stage,)
        elif sql.startswith('SELECT audio_enabled'):self.row=(self.enabled,self.event,self.seen,self.channel_end)
        elif sql.startswith('SELECT e.reply_text'):self.row=(self.reply,self.delivery) if self.ref else None
        elif sql.startswith('SELECT opens_at'):self.row=self.window
        elif sql.startswith('SELECT clock_timestamp()'):self.row=(self.now,)
    def fetchone(self):return self.row
    def __enter__(self):return self
    def __exit__(self,*args):pass


class PreferenceTests(unittest.TestCase):
    def test_only_exact_current_text_can_change_audio_preference(self):
        for text in ('SO TEXTO','SÓ TEXTO'):
            self.assertIs(f.preference_command(text,'text'),False)
        for text in ('AUDIO E TEXTO','ÁUDIO E TEXTO'):
            self.assertIs(f.preference_command(text,'text'),True)
        for body,kind in (('talvez audio','text'),('AUDIO E TEXTO','button_reply'),('PARAR','text')):
            self.assertIsNone(f.preference_command(body,kind))

    def test_ordinary_message_defaults_disabled_and_reconsent_resets_opt_in(self):
        cur=Cursor()
        f.observe_message(cur,clinic='nexus-piloto',contact='c'*64,event=EVENT)
        sql,args=cur.queries[-1]
        self.assertIn('ON CONFLICT',sql);self.assertIs(args[2],False)
        self.assertIsNone(args[-1]);self.assertNotIn('CREATE ',sql)
        f.observe_message(cur,clinic='nexus-piloto',contact='c'*64,event=EVENT,preference=True)
        self.assertIs(cur.queries[-1][1][2],True)
        f.observe_message(cur,clinic='nexus-piloto',contact='c'*64,event=EVENT,reset=True)
        self.assertIs(cur.queries[-1][1][-1],False)

    def test_channel_clock_comes_from_signed_message_timestamp(self):
        def envelope(value):return json.dumps({'entry':[{'changes':[{'value':{'messages':[{'timestamp':value}]}}]}]}).encode()
        self.assertEqual(f.source_timestamp(envelope('1794639600')),1794639600)
        for value in ('not-a-date',True,1794639600,'9'*30):self.assertIsNone(f.source_timestamp(envelope(value)))
        self.assertIsNone(f.source_timestamp(b'{}'))

    def test_exact_question_copy_and_stage_only_no_success_or_voice_invitation(self):
        self.assertEqual(f.select_question('visit','E primeira consulta (1) ou retorno (2)?'),(3,'awaiting_visit_type'))
        self.assertEqual(f.select_question('exams','Vai apresentar exames? 1. Sim; 2. Nao; 3. Nao sei.'),(4,'awaiting_exam_information'))
        for stage,text in (('booked','Sua consulta foi confirmada'),('motive','Me responda por audio'),('confirm','Solicitar reserva?'),('exams','E primeira consulta (1) ou retorno (2)?')):
            self.assertIsNone(f.select_question(stage,text))


class ProtectedProofTests(unittest.TestCase):
    def config(self):return f._config(environment(),'nexus-piloto',PATIENT)[0]
    def check(self,cur):return f._current(cur,self.config(),'c'*64,EVENT,('PAI',))

    def test_proof_uses_latest_committed_reply_consent_preference_window_and_locks(self):
        cur=Cursor();choice,deadline,now=self.check(cur)
        self.assertEqual(choice,(3,'awaiting_visit_type'));self.assertEqual(deadline,NOW+timedelta(seconds=60))
        self.assertEqual(now,NOW)
        self.assertIn('FOR UPDATE',cur.queries[0][0]);self.assertIn('FOR SHARE',cur.queries[1][0])
        self.assertIn('nexus_family_reply_refs',cur.queries[3][0])

    def test_stop_text_only_stale_turn_and_uncommitted_text_all_block(self):
        for field,value in (('consent',False),('enabled',False),('stage','stopped'),
                ('stage','booked'),('event','b'*64),('delivery','unknown'),('ref',False),
                ('role','MEDICO'),('seen',NOW-timedelta(seconds=61)),
                ('channel_end',None),('channel_end',NOW-timedelta(seconds=1)),
                ('channel_end',NOW+timedelta(days=2)),('seen',NOW+timedelta(seconds=1)),
                ('window',(NOW-timedelta(minutes=1),NOW-timedelta(seconds=1)))):
            with self.subTest(field=field,value=value):
                cur=Cursor();setattr(cur,field,value)
                with self.assertRaises(audio.AudioRejected):self.check(cur)

    def test_owner_exclusion_role_pin_and_flags_cannot_be_bypassed(self):
        with self.assertRaises(audio.AudioRejected):f._config(environment(),'nexus-piloto',OWNER)
        for field,value in ((f.FLAG,'0'),('NEXUS_META_FAMILY_SEND_APPROVED','0'),('NEXUS_FAMILY_SEND_ALLOWED_ROLE','ESPOSA'),('NEXUS_META_TEST_PHONE_NUMBER_ID','12345678')):
            env=environment();env[field]=value
            with self.assertRaises(audio.AudioRejected):f._config(env,'nexus-piloto',PATIENT)

    def test_audio_disabled_has_no_db_catalog_or_transport_activity(self):
        with patch.object(f,'_config',side_effect=AssertionError('must not configure')):
            self.assertEqual(f.send_after_text_once({},clinic_id='nexus-piloto',sender=PATIENT,event_digest=EVENT),{'state':'disabled','external_attempts_this_call':0})

    def test_known_missing_ledger_privileges_block_before_media_or_network(self):
        cur=Cursor();con=Mock();con.cursor.return_value=cur
        con.__enter__=Mock(return_value=con);con.__exit__=Mock(return_value=False)
        from nexus_adaptacao import google_service_scram_pg as service
        with patch.object(service,'connect_service',return_value=con),patch.object(f,'_preflight',side_effect=audio.AudioRejected('blocked')),patch.object(audio.MediaRegistry,'lookup') as media,patch.object(audio.MetaAudioTransport,'send_audio') as wire:
            result=f.send_after_text_once(environment(),clinic_id='nexus-piloto',sender=PATIENT,event_digest=EVENT)
            media.assert_not_called();wire.assert_not_called()
        self.assertEqual(result['state'],'audio_unconfirmed_text_preserved');self.assertFalse(result['retry_allowed'])

    def test_real_audio_sender_runs_inside_held_proof_and_existing_idempotent_ledger(self):
        cur=Cursor();held=[];claims=[];sends=[]
        class Con:
            def cursor(self):return cur
            def __enter__(self):held.append(True);return self
            def __exit__(self,*args):held.pop()
        def claim(config,request,recipient,payload):
            self.assertTrue(held);self.assertEqual(request,'nia-'+EVENT)
            if request in claims:return False
            claims.append(request);return True
        def transmit(self_wire,recipient,media):
            self.assertTrue(held);sends.append((recipient,media))
            return audio.GraphResult('accepted','wamid.audio-fixture')
        from nexus_adaptacao import google_service_scram_pg as service
        result={'provider_accepted':True,'result_persisted':True,'state':'accepted'}
        with patch.object(service,'connect_service',return_value=Con()), \
                patch.object(audio.MediaRegistry,'lookup',return_value='12345678'), \
                patch.object(audio.MetaAudioTransport,'send_audio',new=transmit), \
                patch.object(operator,'_claim',side_effect=claim), \
                patch.object(operator,'_complete_attempt',return_value=result), \
                patch.object(operator,'status',return_value=result):
            one=f.send_after_text_once(environment(),clinic_id='nexus-piloto',sender=PATIENT,event_digest=EVENT)
            two=f.send_after_text_once(environment(),clinic_id='nexus-piloto',sender=PATIENT,event_digest=EVENT)
        self.assertTrue(one['provider_accepted']);self.assertEqual(len(sends),1)
        self.assertEqual(two['external_attempts_this_call'],0);self.assertEqual(held,[])

    def test_audio_error_never_returns_a_new_text_or_retry_instruction(self):
        with patch.object(f,'_config',side_effect=RuntimeError('PRIVATE')):
            result=f.send_after_text_once(environment(),clinic_id='nexus-piloto',sender=PATIENT,event_digest=EVENT)
        self.assertFalse(result['retry_allowed']);self.assertNotIn('PRIVATE',str(result))
        self.assertNotIn('external_attempts_this_call',result)


class IngressAndSenderTests(unittest.TestCase):
    def test_wsgi_forwards_opt_in_only_after_real_hmac_verification(self):
        from test_meta_webhook_wsgi import MetaWebhookWSGITests
        from test_family_pilot_pg import event
        from nexus_adaptacao import family_pilot_pg as pilot
        raw=event(sender_id=PATIENT,text='AUDIO E TEXTO')
        env=environment() | {'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({'nexus-piloto':audio.PHONE}),
            'NEXUS_META_FAMILY_PILOT_SEND_ENABLED':'0'}
        durable={'new':False,'reply':None,'kind':'message','ack_authorized':True}
        with patch.object(pilot,'ingest_pilot_message',return_value=durable) as ingest:
            status,_,_=MetaWebhookWSGITests().call(method='POST',raw=raw,overrides=env)
            self.assertEqual(status,'200 OK');self.assertIs(ingest.call_args.kwargs['audio_preferences_enabled'],True)
        with patch.object(f,'record_verified_audio_status') as receipts,patch.object(pilot,'ingest_pilot_message') as ingest:
            status,_,_=MetaWebhookWSGITests().call(method='POST',raw=raw,overrides=env,
                headers={'HTTP_X_HUB_SIGNATURE_256':'sha256='+'0'*64})
            self.assertEqual(status,'403 Forbidden');receipts.assert_not_called();ingest.assert_not_called()

    def test_wsgi_does_not_ack_an_uncommitted_audio_receipt(self):
        from test_meta_webhook_wsgi import MetaWebhookWSGITests
        from test_family_pilot_pg import event
        env=environment() | {'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({'nexus-piloto':audio.PHONE})}
        with patch.object(f,'record_verified_audio_status',side_effect=RuntimeError('PRIVATE')):
            status,_,body=MetaWebhookWSGITests().call(method='POST',raw=event(sender_id=PATIENT,status='delivered'),overrides=env)
        self.assertEqual(status,'503 Service Unavailable');self.assertNotIn(b'PRIVATE',body)

    def test_ingest_preference_is_committed_with_event_without_calendar_or_ddl(self):
        from nexus_adaptacao import family_pilot_pg as pilot
        from test_family_pilot_pg import event,offline_service_connection
        from test_family_pilot_no_runtime_ddl import Cursor as IngressCursor,Connection
        for command,expected in (('SO TEXTO',False),('AUDIO E TEXTO',True)):
            cur=IngressCursor();con=Connection(cur)
            with offline_service_connection(Mock(return_value=con)),patch.object(pilot,'_patient_turn',side_effect=AssertionError('must not advance questionnaire')),patch.object(f,'observe_message') as observe:
                result=pilot.ingest_pilot_message(event(text=command),clinic_id='nexus-piloto',
                    digest_key=b'k'*40,test_phone_number_id=audio.PHONE,
                    dsn='postgresql://offline.invalid/fixture',audio_preferences_enabled=True)
            self.assertTrue(con.committed);self.assertEqual(result['reply'],f.preference_reply(expected))
            self.assertIs(observe.call_args.kwargs['preference'],expected)
            self.assertFalse(any(sql.lstrip().startswith(('CREATE','GRANT','ALTER')) for sql in cur.calls))

    def test_duplicate_preference_and_stop_do_not_touch_audio_schema(self):
        from nexus_adaptacao import family_pilot_pg as pilot
        from test_family_pilot_pg import event,offline_service_connection
        from test_family_pilot_no_runtime_ddl import Cursor as IngressCursor,Connection
        class Duplicate(IngressCursor):
            def execute(self,sql,args=()):
                super().execute(sql,args)
                if 'SELECT reply_text FROM nexus_family_pilot_events' in sql:self.result=('already processed',)
        for cur,command in ((Duplicate(),'AUDIO E TEXTO'),(IngressCursor(),'PARAR')):
            with offline_service_connection(Mock(return_value=Connection(cur))),patch.object(f,'observe_message') as observe:
                result=pilot.ingest_pilot_message(event(text=command),clinic_id='nexus-piloto',
                    digest_key=b'k'*40,test_phone_number_id=audio.PHONE,
                    dsn='postgresql://offline.invalid/fixture',audio_preferences_enabled=True)
                observe.assert_not_called()
            if command=='PARAR':
                self.assertIsNone(result['reply']);self.assertTrue(any('SET consent_confirmed=FALSE' in sql for sql in cur.calls))
            else:self.assertFalse(result['new'])

    def test_existing_text_sender_calls_audio_only_after_accepted_result_commit(self):
        from test_family_pilot_interactive_bound import SenderTests,RECIPIENT
        from test_family_pilot_pg import offline_service_connection
        for accepted,flag,should_call in ((True,'1',True),(True,'0',False),(False,'1',False)):
            cur,connect,env,commits=SenderTests().fixture(None);env[f.FLAG]=flag
            response=Mock();response.status=200;response.read.return_value=(b'{"messages":[{"id":"wamid.fixture-audio-text"}]}' if accepted else b'{}')
            response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False)
            network=Mock();network.open.return_value=response
            def followup(*args,**kwargs):
                self.assertEqual(commits,[True,True]);raise RuntimeError('PRIVATE')
            with offline_service_connection(connect),patch.object(sender.urllib.request,'build_opener',return_value=network),patch('nexus_adaptacao.family_pilot_receipts.bind_accepted_reply',return_value={'delivery_confirmed':False}),patch.object(f,'send_after_text_once',side_effect=followup) as follow:
                result=sender.send_prepared_reply_once(env,clinic_id='nexus-piloto',sender=RECIPIENT,event_digest=EVENT)
            self.assertEqual(follow.called,should_call);self.assertEqual(result['meta_accepted'],accepted)
            self.assertEqual(network.open.call_count,1);self.assertNotIn('PRIVATE',str(result))
            self.assertFalse(result['retry_allowed'])

    def test_recorded_receipts_require_signed_ingress_then_exact_family_recipient(self):
        from test_family_pilot_pg import event
        from nexus_adaptacao import google_service_scram_pg as service
        cur=Cursor();con=Mock();con.cursor.return_value=cur
        con.__enter__=Mock(return_value=con);con.__exit__=Mock(return_value=False)
        with patch.object(service,'connect_service',return_value=con),patch.object(operator,'_store_operator_receipts',return_value=True) as retain:
            self.assertTrue(f.record_verified_audio_status(event(sender_id=PATIENT,status='delivered'),'nexus-piloto',environment()))
            params=retain.call_args.args
            self.assertEqual(params[0]['recipient'],PATIENT);self.assertEqual(params[2][0][1],'delivered')
            self.assertNotIn(PATIENT,str(params[2]))
        with patch.object(service,'connect_service',side_effect=AssertionError('no owner DB read')):
            self.assertFalse(f.record_verified_audio_status(event(sender_id=OWNER,status='read'),'nexus-piloto',environment()))


@unittest.skipIf(pg.BIN is None,'Requires embedded PostgreSQL')
class RealLeaseTests(unittest.TestCase):
    setUp=pg.ControlsPostgresTests.setUp
    run_sql=pg.ControlsPostgresTests.run_sql

    def test_actual_queries_serialize_stop_and_latest_turn_through_audio_scope(self):
        import psycopg
        from nexus_adaptacao import family_contacts_pg as contacts,family_pilot_pg as pilot
        self.run_sql('SET SESSION AUTHORIZATION nexus_inbox_teste;\n'+contacts._SCHEMA.replace('\n',' ')+';\n'+pilot._SESSION_SQL.replace('\n',' ')+';\n'+pilot._EVENTS_SQL.replace('\n',' ')+';\n'+f.SCHEMA_SQL.replace('\n',' ')+'\n'+
            'CREATE TABLE public.nexus_family_reply_refs(clinic_id TEXT,event_digest TEXT);\n'+
            'CREATE TABLE public.nexus_family_pilot_window(clinic_id TEXT,opens_at TIMESTAMPTZ,closes_at TIMESTAMPTZ);\n')
        sock=Path(self.temp.name)/'sock';sock.mkdir()
        start=subprocess.run([str(pg.BIN/'pg_ctl'),'-D',str(self.data),'-l',str(Path(self.temp.name)/'server.log'),'-o',f'-h "" -k {sock} -p 6543','-w','start'],capture_output=True,text=True,timeout=15)
        start_log=(Path(self.temp.name)/'server.log').read_text()
        if start.returncode and 'Operation not permitted' in start_log:
            self.skipTest('Host forbids listening sockets; concurrent PostgreSQL lease not validated')
        self.assertEqual(start.returncode,0,start.stderr+start_log)
        self.addCleanup(lambda:subprocess.run([str(pg.BIN/'pg_ctl'),'-D',str(self.data),'-m','immediate','-w','stop'],capture_output=True,timeout=15))
        def connect():return psycopg.connect(host=str(sock),port=6543,dbname='nexus_whatsapp_inbox_teste',user='nexus_inbox_teste',connect_timeout=5)
        config=f._config(environment(),'nexus-piloto',PATIENT)[0]
        contact=operator._digest(config,'family_contact','nexus-piloto',PATIENT)
        with connect() as con,con.cursor() as cur:
            cur.execute("INSERT INTO public.nexus_family_pilot_contacts(clinic_id,role,contact_digest,consent_confirmed) VALUES('nexus-piloto','PAI',%s,TRUE)",(contact,))
            cur.execute("INSERT INTO public.nexus_family_pilot_sessions(clinic_id,contact_digest,stage) VALUES('nexus-piloto',%s,'visit')",(contact,))
            cur.execute("INSERT INTO public.nexus_family_pilot_events(clinic_id,event_digest,sender_digest,reply_text,delivery_state) VALUES('nexus-piloto',%s,%s,%s,'accepted')",(EVENT,contact,'E primeira consulta (1) ou retorno (2)?'))
            cur.execute("INSERT INTO public.nexus_family_reply_refs VALUES('nexus-piloto',%s)",(EVENT,))
            cur.execute("INSERT INTO public.nexus_family_pilot_window VALUES('nexus-piloto',clock_timestamp()-interval '1 minute',clock_timestamp()+interval '10 minutes')")
            f.observe_message(cur,clinic='nexus-piloto',contact=contact,event=EVENT,timestamp=int(time.time()),preference=True)
        with connect() as lease,lease.cursor() as cur:
            choice,_,_=f._current(cur,config,contact,EVENT,('PAI',));self.assertEqual(choice[0],3)
            with connect() as other,other.cursor() as stop:
                stop.execute("SET lock_timeout='100ms'")
                with self.assertRaises(psycopg.errors.LockNotAvailable):
                    stop.execute("UPDATE public.nexus_family_pilot_contacts SET consent_confirmed=FALSE WHERE contact_digest=%s",(contact,))
                other.rollback()
        with connect() as con,con.cursor() as cur:
            f.observe_message(cur,clinic='nexus-piloto',contact=contact,event='b'*64,timestamp=int(time.time()))
        with connect() as con,con.cursor() as cur:
            with self.assertRaises(audio.AudioRejected):f._current(cur,config,contact,EVENT,('PAI',))


@unittest.skipIf(pg.BIN is None,'Requires embedded PostgreSQL')
class PreferenceSchemaTests(unittest.TestCase):
    setUp=pg.ControlsPostgresTests.setUp
    run_sql=pg.ControlsPostgresTests.run_sql

    def test_actual_schema_requires_enrolled_contact_and_never_defaults_to_opt_in(self):
        from nexus_adaptacao import family_contacts_pg as contacts
        self.run_sql('SET SESSION AUTHORIZATION nexus_inbox_teste;\n'+contacts._SCHEMA.replace('\n',' ')+';\n'+f.SCHEMA_SQL.replace('\n',' ')+'\n')
        self.run_sql("INSERT INTO public.nexus_family_pilot_contacts(clinic_id,role,contact_digest) VALUES('nexus-piloto','PAI',repeat('c',64));\nINSERT INTO public.nexus_family_audio_preferences_v1(clinic_id,contact_digest,last_event_digest) VALUES('nexus-piloto',repeat('c',64),repeat('a',64));\n")
        self.run_sql("DO $$ BEGIN IF (SELECT audio_enabled FROM public.nexus_family_audio_preferences_v1 LIMIT 1) IS DISTINCT FROM FALSE THEN RAISE EXCEPTION 'Unexpected opt-in'; END IF; BEGIN INSERT INTO public.nexus_family_audio_preferences_v1(clinic_id,contact_digest,last_event_digest) VALUES('nexus-piloto',repeat('d',64),repeat('a',64)); RAISE EXCEPTION USING ERRCODE='XX001'; EXCEPTION WHEN foreign_key_violation THEN NULL; END; END $$;\n")
        self.run_sql("SET SESSION AUTHORIZATION nexus_pilot_runtime_v1;\nDO $$ BEGIN BEGIN UPDATE public.nexus_family_audio_preferences_v1 SET audio_enabled=TRUE; RAISE EXCEPTION USING ERRCODE='XX001'; EXCEPTION WHEN insufficient_privilege THEN NULL; END; END $$;\n")

    def test_actual_upsert_preserves_text_choice_and_reset_without_ddl(self):
        from psycopg import sql
        from nexus_adaptacao import family_contacts_pg as contacts
        self.run_sql('SET SESSION AUTHORIZATION nexus_inbox_teste;\n'+contacts._SCHEMA.replace('\n',' ')+';\n'+f.SCHEMA_SQL.replace('\n',' ')+'\n')
        self.run_sql("INSERT INTO public.nexus_family_pilot_contacts(clinic_id,role,contact_digest) VALUES('nexus-piloto','PAI',repeat('c',64));\n")
        for preference,reset,expected in ((None,False,False),(True,False,True),(None,False,True),(False,False,False),(True,False,True),(None,True,False)):
            cur=Cursor();f.observe_message(cur,clinic='nexus-piloto',contact='c'*64,event=EVENT,timestamp=int(time.time()),preference=preference,reset=reset)
            statement,args=cur.queries[-1];parts=statement.split('%s')
            rendered=parts[0]+''.join(sql.Literal(arg).as_string(None)+part for arg,part in zip(args,parts[1:]))
            self.run_sql(rendered+';\n')
            self.run_sql("DO $$ BEGIN IF (SELECT audio_enabled FROM public.nexus_family_audio_preferences_v1 LIMIT 1) IS DISTINCT FROM "+('TRUE' if expected else 'FALSE')+" THEN RAISE EXCEPTION 'Preference differs'; END IF; END $$;\n")


if __name__=='__main__':unittest.main()
