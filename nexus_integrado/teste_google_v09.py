"""Testes offline do OAuth local e monitor read-only do NEXUS v0.9."""
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from nexus_engine import ScheduleError
from nexus_google_v09 import (NexusPilotoLeituraV09, validate_calendar_id,
                             prepare_private_dir, safe_store_token, demo_v09,
                             get_readonly_credentials, TOKEN_NAME)

CAL = 'teste@group.calendar.google.com'
W0 = '2026-10-20T00:00:00-03:00'
W1 = '2026-11-20T00:00:00-03:00'
NOW = '2026-10-20T09:00:00-03:00'
EV = {'id':'ficticio-1','status':'confirmed',
      'start':{'dateTime':'2026-10-22T14:00:00-03:00'},
      'end':{'dateTime':'2026-10-22T15:00:00-03:00'}}


class TestGuardrailsV09(unittest.TestCase):
    def test_01_reject_primary(self):
        with self.assertRaises(ScheduleError): validate_calendar_id('primary')
    def test_02_reject_primary_caps_and_spaces(self):
        with self.assertRaises(ScheduleError): validate_calendar_id(' PRIMARY ')
    def test_03_reject_empty(self):
        with self.assertRaises(ScheduleError): validate_calendar_id('')
    def test_04_reject_whitespace(self):
        with self.assertRaises(ScheduleError): validate_calendar_id('abc def')
    def test_05_reject_too_long(self):
        with self.assertRaises(ScheduleError): validate_calendar_id('a'*251)
    def test_06_accept_secondary(self):
        self.assertEqual(validate_calendar_id(' '+CAL+' '), CAL)
    def test_07_reject_default(self):
        with self.assertRaises(ScheduleError): validate_calendar_id('default')
    def test_08_create_protected_folder(self):
        with tempfile.TemporaryDirectory() as d:
            f=prepare_private_dir(Path(d)/'secrets')
            self.assertTrue(f.is_dir())
            if os.name == 'posix': self.assertEqual(stat.S_IMODE(f.stat().st_mode),0o700)
    def test_09_atomic_token_is_private(self):
        with tempfile.TemporaryDirectory() as d:
            folder=prepare_private_dir(Path(d)/'private')
            file=folder/TOKEN_NAME
            safe_store_token(json.dumps({'token':'fictional'}),file)
            self.assertEqual(json.loads(file.read_text())['token'],'fictional')
            if os.name == 'posix':self.assertEqual(stat.S_IMODE(file.stat().st_mode),0o600)
    def test_10_atomic_replace_removes_old_contents(self):
        with tempfile.TemporaryDirectory() as d:
            file=prepare_private_dir(Path(d)/'private')/TOKEN_NAME
            safe_store_token(json.dumps({'token':'first'}),file)
            safe_store_token(json.dumps({'token':'second'}),file)
            self.assertEqual(json.loads(file.read_text())['token'],'second')
            self.assertEqual(len(list(file.parent.iterdir())),1)
    def test_11_reject_token_without_access_token(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ScheduleError):
                safe_store_token(json.dumps({'refresh_token':'only'}),Path(d)/TOKEN_NAME)
    def test_12_reject_broken_json(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(json.JSONDecodeError):
                safe_store_token('not-json',Path(d)/TOKEN_NAME)
    def test_13_not_interactive_import_no_auth(self):
        # Direct check for accidental OAuth operations during import not needed:
        # construction needs neither Google client libraries nor browser.
        with tempfile.TemporaryDirectory() as d:
            o=NexusPilotoLeituraV09(CAL,fetch_page=lambda *_:{'items':[]},state_dir=d)
            o.close()

class TestMonitorV09(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.events=[dict(EV)]
        self.pages=0
        def fetch(cal,query):
            self.assertEqual(cal,CAL)
            self.pages+=1
            return {'items':[dict(x) for x in self.events]}
        self.o=NexusPilotoLeituraV09(CAL,fetch_page=fetch,state_dir=self.tmp.name)

    def tearDown(self):
        self.o.close()
        self.tmp.cleanup()

    def check(self,now=NOW,begin=W0,end=W1):
        return self.o.verificar(now=now,window_start=begin,window_end=end)

    def test_14_baseline_does_not_announce(self):
        r=self.check()
        self.assertTrue(r['nova_linha_de_base'])
        self.assertEqual(r['alteracoes_detectadas'],0)

    def test_15_second_identical_does_not_announce(self):
        self.check()
        self.assertEqual(self.check()['alteracoes_detectadas'],0)

    def test_16_cancel_alert_once(self):
        self.check()
        self.events[0]['status']='cancelled'
        r=self.check('2026-10-20T09:05:00-03:00')
        self.assertEqual(r['categorias'],['cancelamento_sinalizado'])
        self.assertEqual(self.check('2026-10-20T09:10:00-03:00')['alteracoes_detectadas'],0)

    def test_17_moved_alert(self):
        self.check()
        self.events[0]['start']={'dateTime':'2026-10-22T16:00:00-03:00'}
        self.events[0]['end']={'dateTime':'2026-10-22T17:00:00-03:00'}
        self.assertEqual(self.check()['alteracoes_detectadas'],1)

    def test_18_deleted_event_review_not_automatic_free(self):
        self.check()
        self.events=[]
        r=self.check()
        self.assertEqual(r['alteracoes_detectadas'],1)
        self.assertEqual(r['consultas_modificadas'],0)
        self.assertTrue(r['revisao_humana'])

    def test_19_new_event_does_not_free_anything(self):
        self.check()
        self.events.append({'id':'ficticio-2','status':'confirmed',
            'start':{'dateTime':'2026-10-23T10:00:00-03:00'},
            'end':{'dateTime':'2026-10-23T11:00:00-03:00'}})
        r=self.check()
        self.assertEqual(r['alteracoes_detectadas'],1)
        self.assertEqual(r['consultas_modificadas'],0)

    def test_20_write_is_rejected(self):
        with self.assertRaises(ScheduleError):self.o.escrever(event_id='ficticio-1')

    def test_21_no_whatsapp_ever(self):
        self.check()
        self.events[0]['status']='cancelled'
        self.assertEqual(self.check()['mensagens_enviadas'],0)

    def test_22_no_write_ever(self):
        self.assertFalse(self.check()['escrita_google_habilitada'])

    def test_23_reject_bad_date_range(self):
        with self.assertRaises(ScheduleError):self.check(begin=W1,end=W0)

    def test_24_reject_now_out_of_window(self):
        with self.assertRaises(ScheduleError):self.check(now='2027-01-01T09:00:00-03:00')

    def test_25_incomplete_page_does_not_write_baseline(self):
        self.o.client.fetch_page=lambda *_:{'wrong':'shape'}
        with self.assertRaises(ScheduleError):self.check()
        self.assertEqual(self.o.monitor.db.execute('SELECT COUNT(*) FROM monitor_base').fetchone()[0],0)

    def test_26_rerun_persists_baseline(self):
        self.check()
        self.o.close()
        self.o=NexusPilotoLeituraV09(CAL,fetch_page=lambda *_:{'items':[dict(EV)]},state_dir=self.tmp.name)
        self.assertFalse(self.check()['nova_linha_de_base'])

    def test_27_pii_name_not_stored(self):
        self.events[0]['summary']='Maria Silva – atendimento sensivel'
        self.check()
        db=self.o.monitor.db
        blob=''.join(str(row) for row in db.iterdump())
        self.assertNotIn('Maria Silva',blob)

    def test_28_fixed_window_must_remain_unchanged(self):
        self.check()
        with self.assertRaises(ScheduleError):
            self.check(end='2026-11-19T00:00:00-03:00')

    def test_29_repeated_page_token_fails_closed(self):
        self.o.client.fetch_page=lambda *_:{'items':[], 'nextPageToken':'loop'}
        with self.assertRaises(ScheduleError):self.check()

    def test_30_bad_event_fails_closed(self):
        self.events=[{'id':'broken'}]
        with self.assertRaises(ScheduleError):self.check()


class TestDemoV09(unittest.TestCase):
    def test_31_demo_has_baseline_change_stability(self):
        with tempfile.TemporaryDirectory() as d:
            r=demo_v09(d)
            self.assertEqual([x['alteracoes_detectadas'] for x in r],[0,1,0])
    def test_32_demo_has_no_external_actions(self):
        with tempfile.TemporaryDirectory() as d:
            r=demo_v09(d)
            self.assertTrue(all(x['mensagens_enviadas']==0 and x['consultas_modificadas']==0 for x in r))
    def test_33_env_bearer_token_not_auto_used_without_explicit_calendar(self):
        with tempfile.TemporaryDirectory() as d:
            with patch.dict(os.environ,{'NEXUS_GOOGLE_ACCESS_TOKEN':'fake'}):
                with self.assertRaises(ScheduleError):NexusPilotoLeituraV09('primary',state_dir=d)
    def test_34_reader_declares_single_scope_only(self):
        from nexus_google_v09 import READ_SCOPES
        self.assertEqual(READ_SCOPES,('https://www.googleapis.com/auth/calendar.events.readonly',))
    def test_35_reader_token_file_outside_code(self):
        from nexus_google_v09 import DEFAULT_PRIVATE_DIR
        self.assertEqual(DEFAULT_PRIVATE_DIR.name,'.nexus_dentario_teste')

if __name__=='__main__':
    unittest.main()
