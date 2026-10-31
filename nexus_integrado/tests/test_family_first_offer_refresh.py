"""Focused offline questionnaire/offer path; SQLite is not PostgreSQL proof."""
from contextlib import closing
from contextlib import contextmanager
from datetime import datetime
import json,sqlite3,sys
from datetime import timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_family_calendar_provider_pg as fixture
from nexus_adaptacao import family_pilot_pg as pilot
from nexus_adaptacao import family_calendar_pilot_composition as composition
from nexus_adaptacao.family_supervised_calendar_worker import SupervisedCalendarWorker
from nexus_adaptacao.google_readonly import CalendarReadOnlyError


class Tests(unittest.TestCase):
    def test_real_ingest_rolls_back_before_read_and_deduplicates_offer(self):
        f=fixture.ProviderTests('runTest');f.setUp();self.addCleanup(f.doCleanups)
        key=b'k'*32;sender='5511888888888'
        f.contact=pilot._digest(key,'family_contact','clinic',sender)
        with closing(sqlite3.connect(f.path)) as db:
            db.executescript('''
                DROP TABLE nexus_family_pilot_sessions;
                CREATE TABLE nexus_family_pilot_sessions(clinic_id,contact_digest,stage,motive,visit_kind,
                    exams,exam_kind,selected_slot,offer_snapshot,PRIMARY KEY(clinic_id,contact_digest));
                CREATE TABLE nexus_family_pilot_contacts(clinic_id,contact_digest,role,consent_confirmed);
                CREATE TABLE nexus_family_pilot_events(clinic_id,event_digest,sender_digest,reply_text,
                    reply_payload,delivery_state,PRIMARY KEY(clinic_id,event_digest));
                CREATE TABLE nexus_family_pilot_audit(clinic_id,event_digest,role,event_kind,outcome,
                    PRIMARY KEY(clinic_id,event_digest));
                CREATE TABLE nexus_family_pilot_window(clinic_id,opens_at,closes_at);
            ''')
            db.execute('INSERT INTO nexus_family_pilot_contacts VALUES(?,?,?,?)',('clinic',f.contact,'PAI',False))
            db.execute('INSERT INTO nexus_family_pilot_window VALUES(?,?,?)',('clinic',
                (f.now-timedelta(seconds=1)).isoformat(),(f.now+timedelta(minutes=4)).isoformat()))
            db.commit()
        rollbacks=[]
        class Cursor:
            def __init__(self,db):self.cur=db.cursor();self.sql=''
            def __enter__(self):return self
            def __exit__(self,*a):self.close()
            def close(self):self.cur.close()
            def execute(self,sql,args=()):
                self.sql=sql
                if sql=='SELECT CLOCK_TIMESTAMP()':return
                self.cur.execute(sql.replace(' FOR UPDATE','').replace(' FOR SHARE','')
                    .replace('%s','?').replace('::jsonb',''),args)
            def fetchone(self):
                if self.sql=='SELECT CLOCK_TIMESTAMP()':return (f.now,)
                row=self.cur.fetchone()
                if row and 'SELECT role,consent_confirmed' in self.sql:return (row[0],bool(row[1]))
                if row and 'SELECT opens_at,closes_at' in self.sql:return tuple(datetime.fromisoformat(x) for x in row)
                return row
        @contextmanager
        def connect(*args,**kwargs):
            with closing(sqlite3.connect(f.path)) as db:
                f.active+=1
                try:
                    with db:yield SimpleNamespace(cursor=lambda:Cursor(db))
                except BaseException:
                    rollbacks.append(True);raise
                finally:f.active-=1
        f.connect=connect;f.provider.connect=connect
        from nexus_adaptacao.family_calendar_write_pg import FamilyCalendarWritePG
        adapter=FamilyCalendarWritePG.__new__(FamilyCalendarWritePG);adapter._enabled=True
        app=composition.FamilyCalendarPilotComposition(calendar_provider=f.provider,calendar_adapter=adapter,enabled=True)
        worker=SupervisedCalendarWorker.__new__(SupervisedCalendarWorker)
        worker._provider=f.provider;worker._authority=SimpleNamespace(_binding=('operator','clinic'))
        app._offer_refresh=lambda clinic:worker.refresh_before_offer(clinic_id=clinic,still_active=lambda:True)
        def raw(text,identity):return json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{
            'value':{'metadata':{'phone_number_id':pilot.TEST_NUMBER},'messages':[{'from':sender,
            'id':identity,'type':'text','text':{'body':text}}]}}]}]}).encode()
        def turn(text,identity):return app.ingest(raw(text,identity),clinic_id='clinic',digest_key=key,
            test_phone_number_id=pilot.TEST_NUMBER,dsn='postgresql://fixture',offer_ttl_seconds=60)
        def persisted():
            with closing(sqlite3.connect(f.path)) as db:
                return tuple(db.execute('SELECT * FROM '+t+' ORDER BY 1,2').fetchall() for t in (
                    'nexus_family_pilot_contacts','nexus_family_pilot_sessions',
                    'nexus_family_pilot_events','nexus_family_pilot_audit'))
        # Only SQL transport/schema-custody are synthetic. Ingest, parser, consent,
        # questionnaire, session writes, event/audit writes and dedup are real.
        with patch.dict(sys.modules,{'nexus_adaptacao.google_service_scram_pg':SimpleNamespace(connect_service=connect)}), \
             patch.object(pilot,'require_runtime_schema'):
            for text,identity in [('ACEITO','fixture-consent'),('1','fixture-motive'),('1','fixture-visit')]:
                self.assertTrue(turn(text,identity)['new'])
            before=persisted();self.assertEqual(before[0][0][3],1)
            self.assertEqual(before[1][0][2],'exams')
            reader=f.provider.reader
            def checked_read(*args):
                self.assertEqual(f.active,0);self.assertFalse(f.locked)
                self.assertEqual(len(rollbacks),1)
                self.assertEqual(persisted(),before) # unchanged consent/session/events/audit
                return reader(*args)
            f.provider.reader=checked_read
            result=turn('2','fixture-final-answer')
            self.assertTrue(result['new']);self.assertIn('agenda aprovada',result['reply'])
            after=persisted()
            self.assertEqual(after[0],before[0]);self.assertEqual(after[1][0][2],'slots')
            self.assertEqual(len(after[2]),len(before[2])+1);self.assertEqual(len(after[3]),len(before[3])+1)
            replay=turn('2','fixture-final-answer')
            self.assertFalse(replay['new']);self.assertIsNone(replay['reply'])
            self.assertEqual(persisted(),after);self.assertEqual(f.reader_calls,1)

    def setup_flow(self):
        f=fixture.ProviderTests('runTest');f.setUp();self.addCleanup(f.doCleanups)
        session=dict(stage='idle',motive=None,visit_kind=None,exams=None,exam_kind=None,
                     selected_slot=None,offer_snapshot=None)
        worker=SupervisedCalendarWorker.__new__(SupervisedCalendarWorker)
        worker._provider=f.provider;worker._authority=SimpleNamespace(_binding=('operator','clinic'))
        app=composition.FamilyCalendarPilotComposition.__new__(composition.FamilyCalendarPilotComposition)
        app._enabled=True;app._provider=f.provider;app._adapter=object()
        # This fixture bypasses __init__; keep optional host integrations off.
        app._cancel=None;app._doctor_menu=None;app._history_reports=None
        app._preference_enabled=False
        active=[True];calls=[]
        def refresh(clinic):
            self.assertEqual(f.active,0);self.assertFalse(f.locked)
            return worker.refresh_before_offer(clinic_id=clinic,still_active=lambda:active[0])
        app._offer_refresh=refresh
        def ingest(text,**kwargs):
            calls.append(text)
            with f.provider('clinic',f.contact) as scope,f.connect() as conn,closing(conn.cursor()) as cur:
                scope.begin(cur)
                return pilot._patient_turn(cur,'clinic',f.contact,text,enforce_window=True,
                    offer_ttl_seconds=60,digest_key=b'k'*32,reply_plan={},capture_confirmation=True,
                    _confirmation_event_digest='b'*64,_calendar=scope,_calendar_pending={})
        for target,name,value in ((pilot,'_get_session',lambda *a:dict(session)),
                                   (pilot,'_save_session',lambda cur,c,d,s:session.update(s)),
                                   (composition,'ingest_pilot_message',ingest)):
            guard=patch.object(target,name,side_effect=value);guard.start();self.addCleanup(guard.stop)
        guard=patch('nexus_adaptacao.family_pilot_window.phase',return_value='open')
        guard.start();self.addCleanup(guard.stop)
        def turn(text):return app.ingest(text,clinic_id='clinic',digest_key=b'k'*32,
            test_phone_number_id='fixture',dsn='postgresql://fixture',offer_ttl_seconds=60)
        for text in ('NEXUS PILOTO','1','1'):turn(text)
        self.assertEqual(session['stage'],'exams');self.assertEqual(f.reader_calls,0)
        return f,session,turn,calls,active

    def test_clean_and_expired_evidence_questionnaire_first_offer(self):
        f,session,turn,calls,active=self.setup_flow()
        result=turn('2')
        self.assertIn('agenda aprovada',result);self.assertEqual(session['stage'],'slots')
        self.assertIsNotNone(session['offer_snapshot']);self.assertEqual(f.reader_calls,1)
        self.assertEqual(calls.count('2'),2)  # rolled-back turn + single replay
        # Waiting past evidence TTL must refresh at offer time, not only START.
        f.now+=timedelta(seconds=f.config.max_age_seconds+1)
        result=turn('NEXUS PILOTO');turn('1');turn('1');result=turn('2')
        self.assertIn('agenda aprovada',result);self.assertEqual(f.reader_calls,2)

    def test_read_failure_or_inactive_host_never_produces_offer(self):
        f,session,turn,calls,active=self.setup_flow();f.read_error=True
        with self.assertRaises(CalendarReadOnlyError):turn('2')
        self.assertEqual(session['stage'],'exams');self.assertIsNone(session['offer_snapshot'])
        self.assertEqual(calls.count('2'),1);self.assertEqual(f.reader_calls,1)
        f.read_error=False;active[0]=False
        with self.assertRaises(PermissionError):turn('2')
        self.assertIsNone(session['offer_snapshot']);self.assertEqual(f.reader_calls,1)


if __name__=='__main__':unittest.main()
