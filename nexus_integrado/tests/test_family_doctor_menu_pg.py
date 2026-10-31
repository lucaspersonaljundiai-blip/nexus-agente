"""Offline scoped doctor navigation and actual ingest route; no provider/PG."""
import copy,json,unittest
from types import SimpleNamespace as NS
from unittest.mock import patch
from datetime import timedelta
import test_family_briefing_pg as fixture
import test_family_pilot_calendar_gate as gate
from test_family_pilot_offer_snapshot import KEY
from nexus_adaptacao.family_doctor_menu_pg import FamilyDoctorMenuPG,DoctorMenuBinding
from nexus_adaptacao.family_cancel_integration_pg import FamilyCancelIntegrationPG

class MenuTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.Tests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.menu=FamilyDoctorMenuPG(binding=DoctorMenuBinding('clinic','professional','d'*64),agenda=self.f.f.engine,still_active=lambda:self.f.running,enabled=True)
        self.cur=fixture.Cursor(self.f.f,self.f);self.plan={}
    def turn(self,text,kind='text',**kw):
        args=dict(clinic='clinic',contact='d'*64,text=text,input_kind=kind,digest_key=KEY,reply_plan=self.plan);args.update(kw)
        return self.menu.turn(self.cur,**args)
    def click(self,action):return self.turn(self.menu.code(KEY,action),'button_reply')
    def test_menu_reuses_contract_and_briefing_exact_three_fields(self):
        self.turn('MENU');self.assertEqual(len(self.plan['interactive']['action']['buttons']),3)
        self.click('briefing');identity=self.menu.preparer.candidates_in_transaction(self.cur)[1][0][0]
        body=self.click('booking:'+identity)
        self.assertEqual(body.splitlines(),['Motivo: avaliacao_ficticia','Consulta: Primeira consulta','Exames: Não'])
        self.assertEqual(self.plan,{})
        self.assertFalse(any(sql.lstrip().startswith(('INSERT','UPDATE','DELETE')) for sql,_ in self.cur.calls))
    def test_agenda_and_summary_reuse_existing_change_reader(self):
        with patch.object(self.menu.agenda,'doctor_view',return_value='current agenda') as view:
            for command in ('AGENDA','RESUMO'):self.assertEqual(self.turn(command),'current agenda')
            self.assertEqual(view.call_count,2)
    def test_history_and_team_do_not_bridge_or_dispatch(self):
        with patch.object(self.menu.preparer,'candidates_in_transaction') as read:
            self.assertIn('nao esta conectado',self.click('history'))
            self.assertIn('Nenhuma notificacao',self.click('team'));read.assert_not_called()
    def test_scope_consent_pause_default_off_and_foreign_token(self):
        for kw in ({'clinic':'other'},{'contact':'e'*64}):
            with self.assertRaises(PermissionError):self.turn('MENU',**kw)
        self.f.f.viewer=('MEDICO',False)
        with self.assertRaises(PermissionError):self.turn('MENU')
        self.f.f.viewer=('MEDICO',True);self.f.running=False
        with self.assertRaises(PermissionError):self.turn('MENU')
        self.f.running=True;self.menu.enabled=False
        with self.assertRaises(PermissionError):self.turn('MENU')
        self.menu.enabled=True
        wrong=NS(clinic_id='clinic',practitioner=NS(professional_id='other'))
        with patch.object(self.provider if hasattr(self,'provider') else self.menu.provider,'_config',return_value=(wrong,None,None)):
            with self.assertRaises(PermissionError):self.turn('MENU')
        other=FamilyDoctorMenuPG(binding=DoctorMenuBinding('other','professional','d'*64),agenda=self.f.f.engine,still_active=lambda:True,enabled=True)
        self.assertIn('indisponivel',self.turn(other.code(KEY,'briefing'),'button_reply'))
        self.assertIn('indisponivel',self.turn(self.menu.code(KEY,'briefing'),'text'))
    def test_changed_booking_or_patient_consent_never_uses_old_briefing(self):
        identity=self.menu.preparer.candidates_in_transaction(self.cur)[1][0][0]
        self.f.patient_consent=False
        self.assertIn('indisponivel',self.click('booking:'+identity))
        self.f.patient_consent=True;self.f.f.now=self.f.f.ref.starts_at
        self.assertIn('indisponivel',self.click('booking:'+identity))
        # Stored snapshots are never used: a changed current set invalidates token.
        with patch.object(self.menu.preparer,'candidates_in_transaction',return_value=('professional',[])):
            self.assertIn('indisponivel',self.click('booking:'+identity))

class IngestTests(unittest.TestCase):
    def setUp(self):
        self.g=gate.CalendarGateTests();self.g.setUp();self.addCleanup(self.g.doCleanups)
        original=self.g.provider
        class Provider:
            def __call__(inner,*a):return original(*a)
            def _config(inner,*a):return NS(clinic_id=self.g.clinic,practitioner=NS(professional_id='professional')),None,None
        self.provider=Provider();self.g.provider=self.provider
        class Authority:
            _binding=()
            def __call__(self,*a):return True
        self.provider._current_read_authority=Authority()
        self.agenda=object.__new__(FamilyCancelIntegrationPG);self.agenda.provider=self.provider
        self.menu=FamilyDoctorMenuPG(binding=DoctorMenuBinding(self.g.clinic,'professional',self.g.contact),agenda=self.agenda,still_active=lambda:True,enabled=True)
        self.role='MEDICO';self.consent=True
        execute=self.g.cur.execute
        self.g.cur.connection=NS(autocommit=False)
        def read(sql,args=()):
            if sql.startswith('SELECT pg_advisory_xact_lock'):
                self.g.cur.calls.append((sql,args));self.g.cur.result=[(None,)];return
            if sql.startswith('SELECT role,consent_confirmed'):
                self.g.cur.result=[(self.role,self.consent)];return
            return execute(sql,args)
        self.g.cur.execute=read
    def ingest(self,raw):return self.g.ingest(raw,cancel_adapter=self.agenda,doctor_menu=self.menu)
    def test_actual_ingest_persists_menu_once_and_patient_cannot_route(self):
        raw=self.g.raw('MENU');r=self.ingest(raw);self.assertTrue(r['new'])
        row=self.g.cur.event_rows[(self.g.clinic,r['event_digest'])];self.assertIsNotNone(row[4])
        self.assertFalse(self.ingest(raw)['new']);self.assertFalse(self.g.cur.bookings);self.assertFalse(self.g.cur.journal)
        self.role='PAI'
        with patch.object(self.menu,'turn') as turn:
            self.ingest(self.g.raw('MENU'));turn.assert_not_called()
        self.role='MEDICO';self.consent=False
        with patch.object(self.menu,'turn') as turn:
            self.ingest(self.g.raw('MENU'));turn.assert_not_called()
    def test_outbox_failure_rolls_back_and_does_not_create_booking(self):
        before=copy.deepcopy(self.g.cur.events);self.g.cur.fail_event=True
        with self.assertRaises(RuntimeError):self.ingest(self.g.raw('MENU'))
        self.assertEqual(before,self.g.cur.events);self.assertFalse(self.g.cur.bookings)
