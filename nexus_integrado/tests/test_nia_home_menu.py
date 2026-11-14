"""Approved four-action menu: real dialogue/parser/sender, mocked external I/O."""
import copy
import json
import unittest
from unittest.mock import Mock,patch

from nexus_adaptacao import nia_home_menu as home
from nexus_adaptacao import family_pilot_pg as pilot
from nexus_adaptacao import family_pilot_buttons as buttons
from nexus_adaptacao import family_pilot_send_once as sender
from test_family_pilot_offer_snapshot import Cursor,KEY,TTL


class HomePresentationTests(unittest.TestCase):
    def test_four_approved_options_in_native_list(self):
        payload=home.build_home_menu()
        rows=payload['interactive']['action']['sections'][0]['rows']
        self.assertEqual([r['title'] for r in rows],['Agendar consulta','Remarcar consulta','Cancelar consulta','Outras informações'])
        self.assertEqual(payload['interactive']['type'],'list')
        self.assertEqual(len(rows),4);self.assertTrue(all(len(r['title'])<=24 for r in rows))
        self.assertLessEqual(len(payload['interactive']['action']['button']),20)
        self.assertLessEqual(len(payload['interactive']['body']['text']),1024)
        home.validate_home_menu(payload)

    def test_only_exact_payload_and_approved_copy_are_accepted(self):
        for field in ('id','title'):
            payload=home.build_home_menu();payload['interactive']['action']['sections'][0]['rows'][0][field]='other'
            with self.assertRaises(ValueError):home.validate_home_menu(payload)
        for mutate in (lambda p:p.update(to='other'),lambda p:p['interactive'].update(color='turquoise'),lambda p:p['interactive']['action']['sections'][0]['rows'].pop(),lambda p:p['interactive']['body'].update(text='Consulta confirmada')):
            payload=home.build_home_menu();mutate(payload)
            with self.assertRaises(ValueError):home.validate_home_menu(payload)
        with self.assertRaises(ValueError):home.build_home_menu('Texto arbitrario')

    def test_home_does_not_weaken_slot_validator_or_disabled_delivery(self):
        payload=home.build_home_menu()
        with self.assertRaises(ValueError):buttons.validate_slot_payload(payload)
        for interactive,enabled in ((False,True),(True,False)):
            with self.assertRaises(PermissionError):buttons.build_prepared_reply_payload('5511900000002',home.WELCOME,payload,interactive=interactive,home_menu_enabled=enabled)
        found=buttons.build_prepared_reply_payload('5511900000002',home.WELCOME,payload,interactive=True,home_menu_enabled=True)
        self.assertEqual(found['interactive']['action'],payload['interactive']['action'])
        with self.assertRaises(ValueError):buttons.build_prepared_reply_payload('5511900000002',home.INFORMATION,payload,interactive=True,home_menu_enabled=True)

    def test_row_id_only_never_button_caption_or_copied_token(self):
        self.assertEqual(home.action_for('NXH1.agendar','list_reply'),'agendar')
        for kind in ('text','button','button_reply'):
            self.assertIsNone(home.action_for('NXH1.agendar',kind))
        self.assertIsNone(home.action_for('Agendar consulta','list_reply'))
        self.assertIsNone(home.action_for('NXH1.delete-all','list_reply'))
        self.assertEqual(home.action_for('AGENDAR CONSULTA','text'),'agendar')


class HomeDialogueTests(unittest.TestCase):
    def setUp(self):
        self.cur=Cursor();self.plan={};self.key=('fixture-clinic','fixture-contact')
    def turn(self,text,kind='text',enabled=True,**kwargs):
        return pilot._patient_turn(self.cur,*self.key,text,input_kind=kind,
            offer_ttl_seconds=TTL,digest_key=KEY,reply_plan=self.plan,
            home_menu_enabled=enabled,**kwargs)
    def start(self):
        self.assertEqual(self.turn('NEXUS PILOTO'),home.WELCOME)
        self.assertEqual(self.cur.sessions[self.key]['stage'],'main_menu')
        self.assertFalse(self.cur.bookings)

    def test_start_and_agendar_advance_only_to_existing_questionnaire(self):
        self.start();home.validate_home_menu(self.plan)
        reply=self.turn('NXH1.agendar','list_reply')
        self.assertIn('Motivo da consulta',reply)
        self.assertEqual(self.cur.sessions[self.key]['stage'],'motive')
        self.assertFalse(self.cur.bookings);self.assertEqual(self.plan,{})

    def test_remarcar_cancelar_without_booked_session_do_not_invent_a_booking(self):
        for action in ('remarcar','cancelar'):
            self.start();before=copy.deepcopy(self.cur.sessions)
            self.assertEqual(self.turn('NXH1.'+action,'list_reply'),home.BOOKING_REQUIRED)
            self.assertEqual(self.cur.sessions,before);self.assertFalse(self.cur.bookings)
            home.validate_home_menu(self.plan)

    def test_other_information_is_exact_and_does_not_change_session(self):
        self.start();before=copy.deepcopy(self.cur.sessions)
        self.assertEqual(self.turn('NXH1.informacoes','list_reply'),home.INFORMATION)
        self.assertEqual(self.cur.sessions,before);self.assertFalse(self.cur.bookings)

    def test_old_navigation_cannot_answer_question_or_confirm_a_slot(self):
        self.start();self.turn('NXH1.agendar','list_reply')
        before=copy.deepcopy(self.cur.sessions)
        self.assertIn('menu nao e o atual',self.turn('NXH1.cancelar','list_reply'))
        self.assertEqual(self.cur.sessions,before);self.assertFalse(self.cur.bookings)

    def test_copied_token_or_wrong_interaction_does_not_start_booking(self):
        self.start()
        for kind in ('text','button','button_reply'):
            self.assertIn('menu nao e o atual',self.turn('NXH1.agendar',kind))
            self.assertEqual(self.cur.sessions[self.key]['stage'],'main_menu')

    def test_disabled_feature_preserves_legacy_and_saved_main_menu_can_recover(self):
        self.assertIn('Motivo da consulta',self.turn('NEXUS PILOTO',enabled=False))
        self.start()
        self.assertIn('Para comecar',self.turn('qualquer coisa',enabled=False))
        self.assertIn('Motivo da consulta',self.turn('NEXUS PILOTO',enabled=False))
        self.assertEqual(self.cur.sessions[self.key]['stage'],'motive')

    def test_opening_menu_on_booked_session_preserves_original_and_pending_data(self):
        self.start();self.cur.sessions[self.key].update(stage='booked',selected_slot='original',offer_snapshot='protected-original')
        before=copy.deepcopy(self.cur.sessions)
        self.turn('MENU');self.assertEqual(self.cur.sessions,before)
        self.assertIn('Ja existe',self.turn('NXH1.agendar','list_reply'))
        self.assertEqual(self.cur.sessions,before)

    def test_change_selection_routes_only_to_existing_protected_prompt(self):
        for action,command in (('cancelar','CANCELAR'),('remarcar','REMARCAR')):
            self.cur=Cursor()
            self.start();self.cur.sessions[self.key]['stage']='booked'
            adapter=Mock();adapter.turn.return_value='Confirmacao separada exigida'
            reply=self.turn('NXH1.'+action,'list_reply',_cancel=adapter,
                enforce_window=True,capture_confirmation=True,_confirmation_event_digest='a'*64)
            self.assertEqual(reply,'Confirmacao separada exigida')
            self.assertEqual(adapter.turn.call_args.kwargs['text'],command)
            self.assertEqual(adapter.turn.call_args.kwargs['input_kind'],'text')
            self.assertEqual(adapter.turn.call_args.kwargs['event_digest'],'a'*64)
            self.assertFalse(self.cur.bookings)

    def test_stop_is_available_from_home(self):
        self.start();self.turn('PARAR')
        self.assertEqual(self.cur.sessions[self.key]['stage'],'stopped')

    def test_closed_test_window_does_not_start_menu_or_questionnaire(self):
        from datetime import timedelta
        self.cur.window=(self.cur.now-timedelta(minutes=10),self.cur.now-timedelta(minutes=1))
        reply=self.turn('NEXUS PILOTO',enforce_window=True)
        self.assertNotEqual(reply,home.WELCOME);self.assertFalse(self.cur.sessions)
        self.assertFalse(self.plan);self.assertFalse(self.cur.bookings)


class ExistingSenderTests(unittest.TestCase):
    def test_ingest_persists_exact_home_plan_with_same_committed_event(self):
        from test_family_pilot_pg import event,offline_service_connection
        from test_family_pilot_no_runtime_ddl import Cursor as IngressCursor,Connection
        cur=IngressCursor();con=Connection(cur)
        with offline_service_connection(Mock(return_value=con)):
            result=pilot.ingest_pilot_message(event(),clinic_id='nexus-piloto',digest_key=KEY,
                test_phone_number_id=pilot.TEST_NUMBER,dsn='postgresql://offline.invalid/fixture',
                offer_ttl_seconds=TTL,home_menu_enabled=True)
        self.assertTrue(con.committed);self.assertEqual(result['reply'],home.WELCOME)
        # This fixture records SQL strings; verify the exact payload through
        # an independent execute recorder without replacing the real ingest.
        cur=IngressCursor();con=Connection(cur);seen=[];original=cur.execute
        def record(sql,args=()):seen.append((sql,args));return original(sql,args)
        cur.execute=record
        with offline_service_connection(Mock(return_value=con)):
            pilot.ingest_pilot_message(event(),clinic_id='nexus-piloto',digest_key=KEY,
                test_phone_number_id=pilot.TEST_NUMBER,dsn='postgresql://offline.invalid/fixture',
                offer_ttl_seconds=TTL,home_menu_enabled=True)
        args=next(args for sql,args in seen if 'INSERT INTO nexus_family_pilot_events' in sql)
        self.assertEqual(args[3],home.WELCOME);self.assertEqual(json.loads(args[4]),home.build_home_menu())
        self.assertEqual(args[5],'queued');self.assertTrue(con.committed)

    def test_wsgi_forwards_home_gate_after_signature_check(self):
        from test_meta_webhook_wsgi import MetaWebhookWSGITests
        from test_family_pilot_pg import event
        raw=event()
        env={home.FLAG:'1','NEXUS_META_FAMILY_PILOT_ENABLED':'1',
            'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({'nexus-piloto':pilot.TEST_NUMBER}),
            'NEXUS_META_TEST_PHONE_NUMBER_ID':pilot.TEST_NUMBER}
        durable={'new':False,'reply':None,'kind':'message','ack_authorized':True}
        with patch.object(pilot,'ingest_pilot_message',return_value=durable) as ingest:
            status,_,_=MetaWebhookWSGITests().call(method='POST',raw=raw,overrides=env)
            self.assertEqual(status,'200 OK');self.assertIs(ingest.call_args.kwargs['home_menu_enabled'],True)
        with patch.object(pilot,'ingest_pilot_message') as ingest:
            status,_,_=MetaWebhookWSGITests().call(method='POST',raw=raw,overrides=env,
                headers={'HTTP_X_HUB_SIGNATURE_256':'sha256='+'0'*64})
            self.assertEqual(status,'403 Forbidden');ingest.assert_not_called()

    def test_native_list_is_validated_before_claim_and_sent_once(self):
        from test_family_pilot_interactive_bound import SenderTests,RECIPIENT
        from test_family_pilot_pg import offline_service_connection
        payload=home.build_home_menu()
        cur,connect,env,commits=SenderTests().fixture(payload)
        env[home.FLAG]='1';network=Mock()
        def attempt(req,**kwargs):
            self.assertEqual(commits,[True]);sent=json.loads(req.data)
            self.assertEqual(sent['type'],'interactive');self.assertEqual(sent['interactive']['type'],'list')
            self.assertEqual(sent['interactive']['action'],payload['interactive']['action'])
            raise OSError('offline uncertain result')
        network.open.side_effect=attempt
        with offline_service_connection(connect),patch.object(sender.urllib.request,'build_opener',return_value=network):
            result=sender.send_prepared_reply_once(env,clinic_id='nexus-piloto',sender=RECIPIENT,event_digest='a'*64)
        self.assertEqual(network.open.call_count,1);self.assertFalse(result['retry_allowed'])
        self.assertFalse(result['meta_accepted'])

    def test_disabled_home_payload_is_not_claimed_or_downgraded_to_text(self):
        from test_family_pilot_interactive_bound import SenderTests,RECIPIENT
        from test_family_pilot_pg import offline_service_connection
        cur,connect,env,commits=SenderTests().fixture(home.build_home_menu())
        with offline_service_connection(connect),patch.object(sender.urllib.request,'build_opener') as network:
            with self.assertRaises(PermissionError):sender.send_prepared_reply_once(env,clinic_id='nexus-piloto',sender=RECIPIENT,event_digest='a'*64)
            network.assert_not_called()
        self.assertFalse(any("SET delivery_state='attempted'" in str(call) for call in cur.execute.call_args_list))


class PendingCalendarNavigationTests(unittest.TestCase):
    def fixture(self):
        import test_family_pilot_calendar_gate as calendar_fixture
        g=calendar_fixture.CalendarGateTests();g.setUp()
        self.addCleanup(g.doCleanups)
        return g

    def test_confirm_menu_preserves_selected_snapshot_and_old_confirmation_stages_once(self):
        for command in ('MENU','NEXUS PILOTO','REINICIAR'):
            with self.subTest(command=command):
                g=self.fixture();offer=g.select()
                before=copy.deepcopy(g.cur.sessions[g.key])
                result=g.ingest(g.raw(command),home_menu_enabled=True)
                self.assertEqual(result['reply'],home.PENDING)
                self.assertEqual(g.cur.sessions[g.key],before)
                self.assertFalse(g.cur.journal);self.assertFalse(g.cur.bookings)
                raw=g.raw(pilot._offer_code(offer,g.template.slot_id,'confirm',KEY),'button_reply')
                confirmed=g.ingest(raw,home_menu_enabled=True)
                self.assertIsNone(confirmed['reply']);self.assertEqual(len(g.cur.journal),1)
                self.assertFalse(g.ingest(raw,home_menu_enabled=True)['new'])
                self.assertEqual(len(g.cur.journal),1)

    def test_menu_does_not_extend_confirmation_ttl_or_apply_an_expired_choice(self):
        from datetime import timedelta
        g=self.fixture();offer=g.select()
        before=copy.deepcopy(g.cur.sessions[g.key])
        g.ingest(g.raw('MENU'),home_menu_enabled=True)
        self.assertEqual(g.cur.sessions[g.key],before)
        g.cur.now+=timedelta(seconds=TTL+1)
        result=g.ingest(g.raw(pilot._offer_code(offer,g.template.slot_id,'confirm',KEY),'button_reply'),home_menu_enabled=True)
        self.assertIn('venceu',result['reply']);self.assertFalse(g.cur.journal)
        self.assertFalse(g.cur.bookings);self.assertEqual(g.cur.sessions[g.key]['stage'],'slots')

    def test_slot_offer_is_preserved_when_menu_opens_before_selection(self):
        g=self.fixture();g.ingest(g.raw('2'))
        before=copy.deepcopy(g.cur.sessions[g.key])
        self.assertEqual(before['stage'],'slots');self.assertIsNotNone(before['offer_snapshot'])
        result=g.ingest(g.raw('MENU'),home_menu_enabled=True)
        self.assertEqual(result['reply'],home.PENDING);self.assertEqual(g.cur.sessions[g.key],before)
        self.assertFalse(g.cur.journal);self.assertFalse(g.cur.bookings)


if __name__=='__main__':unittest.main()
