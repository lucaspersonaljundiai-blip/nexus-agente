"""Actual signature/resolver/producer composition; transactional DBAPI double."""
import copy,hmac,hashlib,unittest
from contextlib import contextmanager
from datetime import timedelta
from types import SimpleNamespace as NS
from unittest.mock import patch
import test_patient_history_report_pg as f
from nexus_adaptacao import patient_history_ingest_pg as m
from nexus_adaptacao.family_calendar_pilot_composition import FamilyCalendarPilotComposition
from nexus_adaptacao.family_calendar_write_pg import FamilyCalendarWritePG

class Cursor(f.Cursor):
    def __init__(self):
        super().__init__();self.events={};self.valid=True;self.choices=[('patient','appointment')]
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def fetchmany(self,n):return self.result[:n]
    def execute(self,sql,args=()):
        super().execute(sql,args)
        if sql.startswith('SELECT t.fields'):
            self.result=(['motivo_informado'],'identity','a'*64,'verifier','reviewed_external_identity','consent',1,self.now+timedelta(hours=1),self.valid,True,True,True,True,True,True)
        elif sql.startswith('SELECT patient_ref,appointment_ref'):self.result=self.choices
        elif sql.startswith('SELECT reply_text'):self.result=self.events.get(args[1])
        elif sql.startswith('INSERT INTO nexus_family_pilot_events'):self.events[args[1]]=('',None,'none')
        elif sql.startswith('SELECT entry_ref'):self.result=(next(iter(self.rows)),) if self.rows else None
class Tests(unittest.TestCase):
    def setUp(self):
        self.c=Cursor();self.commits=0;self.lose_ack=False
        @contextmanager
        def connect():
            before=copy.deepcopy((self.c.rows,self.c.events))
            try:yield NS(autocommit=False,cursor=lambda:self.c)
            except Exception:self.c.rows,self.c.events=before;raise
            self.commits+=1
            if self.lose_ack:raise OSError('synthetic lost commit ACK')
        p=NS(connect=connect,_config=lambda *a:(NS(clinic_id='clinic',practitioner=NS(professional_id='professional')),None,None))
        self.ing=m.PatientHistoryIngestPG(provider=p,clinic='clinic',professional='professional',still_active=lambda:True,enabled=True)
        self.comp=FamilyCalendarPilotComposition(calendar_provider=lambda:None,calendar_adapter=object.__new__(FamilyCalendarWritePG),enabled=True)
        self.comp._history_reports=self.ing
        self.addCleanup(patch.stopall);patch.object(m,'phase',return_value='open').start()
    def run_report(self,body='RELATO motivo_informado: relato sintetico',signature=None):
        raw=f.Tests().raw(body)
        return self.comp.ingest(raw,signature=signature or 'sha256='+hmac.new(f.SECRET,raw,hashlib.sha256).hexdigest(),app_secret=f.SECRET,clinic_id='clinic',digest_key=f.KEY,test_phone_number_id=f.PHONE,dsn='unused',offer_ttl_seconds=300)
    def test_composed_ingest_commit_and_idempotence(self):
        self.assertTrue(self.run_report()['new']);self.assertFalse(self.run_report()['new'])
        self.assertEqual((len(self.c.rows),len(self.c.events),self.commits),(1,1,2))
        self.assertIsNone(self.run_report()['reply'])
    def test_changed_content_rolls_back_and_never_overwrites(self):
        self.run_report();before=copy.deepcopy(self.c.rows)
        with self.assertRaises(m.report.ReportUnavailable):self.run_report('RELATO motivo_informado: diferente')
        self.assertEqual(self.c.rows,before)
    def test_missing_ambiguous_revoked_and_inconsistent_identity(self):
        for choices,valid in (([],True),([('patient','appointment'),('other','another')],True),([('patient','appointment')],False)):
            self.c.choices=choices;self.c.valid=valid
            with self.assertRaises(m.report.ReportUnavailable):self.run_report()
            self.assertFalse(self.c.rows);self.assertFalse(self.c.events)
        self.c.choices=[('patient','appointment')];self.c.valid=True;self.c.consent=False
        with self.assertRaises(m.report.ReportUnavailable):self.run_report()
        self.assertFalse(self.c.events)
    def test_bad_signature_and_commit_uncertainty_no_false_ack(self):
        with self.assertRaises(Exception):self.run_report(signature='sha256='+'0'*64)
        self.assertFalse(self.c.calls)
        self.lose_ack=True
        with self.assertRaises(OSError):self.run_report()
        self.lose_ack=False;self.assertFalse(self.run_report()['new']);self.assertEqual(len(self.c.rows),1)

class WSGITests(unittest.TestCase):
    def test_long_report_signature_forwarded_and_no_handoff_or_send(self):
        import test_family_supervised_host as host_fixture
        from unittest.mock import Mock
        fhost=host_fixture.Tests();fhost.setUp();self.addCleanup(fhost.doCleanups)
        host_fixture.hooks.post_worker_init(fhost.worker)
        reports=NS(ingest=Mock(return_value=dict(_private_history_report=True,new=True,reply=None)))
        fhost.host._worker._composition._history_reports=reports
        raw=f.Tests().raw('RELATO motivo_informado: '+'s'*400)
        # The same configured phone is used in both synthetic fixture hosts.
        out,response=fhost.receive(raw)
        self.assertEqual(out['status'],'200 OK');self.assertEqual(b''.join(response),b'ok')
        self.assertTrue(reports.ingest.call_args.kwargs['signature'].startswith('sha256='))
        self.assertIsInstance(reports.ingest.call_args.kwargs['app_secret'],bytes)
        self.assertFalse(fhost.send_count)
