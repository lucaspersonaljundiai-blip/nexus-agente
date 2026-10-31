"""SQL contract doubles; no actual PostgreSQL, grants or clinical source."""
import unittest
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace as NS
from nexus_adaptacao.scoped_history_pg import ScopedHistoryPG,UNAVAILABLE
from nexus_adaptacao.family_doctor_menu_pg import DoctorMenuBinding
from nexus_adaptacao import scoped_history_read as c

class Cursor:
    connection=NS(autocommit=False)
    def __init__(self):
        self.now=datetime(2026,10,31,tzinfo=timezone.utc);self.calls=[];self.revoked=False;self.missing=False;self.foreign=False;self.version=1
    def execute(self,sql,args=()):
        self.calls.append((sql,args));self.rows=[]
        if sql=='SHOW transaction_isolation':self.rows=[('read committed',)]
        elif sql=='SELECT CLOCK_TIMESTAMP()':self.rows=[(self.now,)]
        elif 'to_regclass' in sql:
            if self.missing:raise RuntimeError('synthetic missing schema')
            self.rows=[('p','a','h','e')]
        elif sql.startswith('SELECT a.patient_ref'):
            assert args==('clinic','professional','d'*64,c.PURPOSE)
            self.rows=[('patient',['motivo_informado'],self.version,'assign','consent','appointment',self.now-timedelta(days=1))]
        elif sql.startswith('SELECT a.fields'):
            assert args==('clinic','professional','d'*64,'patient',c.PURPOSE)
            self.rows=[(['motivo_informado'],'assign','consent',self.version,self.now-timedelta(days=2),self.now+timedelta(days=1),True,not self.revoked,True,'association','MEDICO',True,True)]
        elif sql.startswith('SELECT h.appointment_ref'):
            assert args==('clinic','professional','patient');self.rows=[('appointment',)]
        elif sql.startswith('SELECT e.clinic_id'):
            assert args==('clinic','professional','patient',['appointment'],['motivo_informado'],'d'*64,6)
            self.rows=[('other' if self.foreign else 'clinic','professional','patient','appointment','entry','motivo_informado','relato sintetico','paciente',self.now-timedelta(days=1))]
    def fetchone(self):return self.rows[0] if self.rows else None
    def fetchmany(self,n):return self.rows[:n]

class Tests(unittest.TestCase):
    def setUp(self):
        self.cur=Cursor();self.pg=ScopedHistoryPG(binding=DoctorMenuBinding('clinic','professional','d'*64),still_active=lambda:True,enabled=True)
        self.plan={};self.code=lambda a:'NXS1.'+__import__('hashlib').sha256(a.encode()).hexdigest()
    def turn(self,text='',listing=True):return self.pg.turn(self.cur,text=text,listing=listing,code=self.code,reply_plan=self.plan)
    def token(self):return self.code('history:'+self.pg._choices(self.cur)[0][0])
    def test_selection_reauthorizes_repeat_and_labels_origin_without_internal_data(self):
        self.assertIn('Escolha',self.turn());token=self.token()
        a=self.turn(token,False);b=self.turn(token,False);self.assertEqual(a,b)
        self.assertIn('Relato de paciente',a);self.assertIn('relato sintetico',a)
        for hidden in ('assign','consent','entry','patient_ref','audit'):self.assertNotIn(hidden,a)
        self.assertTrue(any('FOR SHARE OF a,p,d,c' in sql for sql,_ in self.cur.calls))
        self.assertFalse(any(sql.startswith(('INSERT','UPDATE','DELETE','COMMIT')) for sql,_ in self.cur.calls))
    def test_revocation_revision_foreign_scope_and_missing_schema_fail_closed(self):
        token=self.token();self.cur.revoked=True;self.assertEqual(self.turn(token,False),UNAVAILABLE)
        self.cur.revoked=False;self.cur.version=2;self.assertEqual(self.turn(token,False),UNAVAILABLE)
        self.cur.version=1;self.cur.foreign=True;self.assertEqual(self.turn(token,False),UNAVAILABLE)
        self.cur.foreign=False;self.cur.missing=True;self.assertEqual(self.turn(),UNAVAILABLE)
        self.assertIn(('ROLLBACK TO SAVEPOINT nexus_history_read',()),self.cur.calls)
    def test_purpose_identity_field_scope_and_disabled_adapter(self):
        request=c.HistoryRequest(c.HistoryScope('other','professional','d'*64,'patient'),frozenset(['motivo_informado']))
        with self.assertRaises(c.HistoryUnavailable):self.pg.authorize(self.cur,request)
        request=c.HistoryRequest(c.HistoryScope('clinic','professional','d'*64,'patient','audit'),frozenset(['motivo_informado']))
        with self.assertRaises(c.HistoryUnavailable):self.pg.authorize(self.cur,request)
        self.pg.enabled=False;self.assertEqual(self.turn(),UNAVAILABLE)
    def test_menu_routes_history_only_when_adapter_explicitly_mounted(self):
        import test_family_doctor_menu_pg as menu_fixture
        f=menu_fixture.MenuTests();f.setUp();self.addCleanup(f.doCleanups)
        f.menu._history=self.pg
        # Actual menu authorization still executes; only its existing fixture
        # cursor switches to this SQL source inside the injected adapter call.
        original=self.pg.turn
        self.pg.turn=lambda cur,**kw:original(self.cur,**kw)
        self.assertIn('Escolha',f.click('history'))
        token=self.pg._choices(self.cur)[0][0]
        from unittest.mock import patch
        with patch.object(f.menu.preparer,'candidates_in_transaction',side_effect=AssertionError('History must not use current briefing')):
            self.assertIn('Relato de paciente',f.click('history:'+token))
