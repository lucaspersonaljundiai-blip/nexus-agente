"""Host dispatch with real runtime/journal and fake encrypted-receipt boundary.
Not a test of production cipher, DB ACL or delegation authentication.
"""
from pathlib import Path
import sys,sqlite3,unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT),str(ROOT/'nexus_integrado'),str(ROOT/'nexus_integrado/tests')]
import test_runtime_chain as chain
from family_host import run_once,build_runtime_factory


class HostTests(unittest.TestCase):
    def setUp(self):
        self.f=chain.RuntimeChain();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.runtime=self.f.runtime;self.db=self.f.f
        self.sender='5'*12
        from nexus_adaptacao.family_pilot_pg import _digest
        # Bound sender in this fixture must match the actual journal binding.
        self.receipt={'contact_digest':self.db.contact,'event':{'kind':'message','sender':self.sender}}
        self.runtime.provider.authority=SimpleNamespace(_open=Mock(return_value=self.receipt))
        self.factory=lambda:self.runtime

    def test_existing_calendar_dispatch_without_free_recipient(self):
        result=run_once(runtime_factory=self.factory,event_digest=self.db.event)
        self.assertEqual('applied',result['calendar'].state)
        self.assertEqual(['GET','POST'],self.db.calls)
        self.runtime.provider.authority._open.assert_called_once()
        with self.assertRaises(TypeError):
            run_once(runtime_factory=self.factory,event_digest=self.db.event,sender='untrusted')

    def test_prompt_uses_committed_receipt_and_existing_sender(self):
        with sqlite3.connect(self.db.store.path) as db:
            db.execute('DELETE FROM nexus_family_calendar_writes')
            db.execute("UPDATE nexus_family_pilot_events SET delivery_state='queued',reply_text='fictional prompt'")
        self.runtime.sender_environment={'fixture':'never-real'}
        def send(env,**kw):
            self.assertEqual(self.sender,kw['sender']);self.assertEqual(self.db.event,kw['event_digest'])
            self.assertEqual(('queued','fictional prompt'),self.db.outbox())
            return {'simulated':True}
        with patch('nexus_adaptacao.family_pilot_send_once.send_prepared_reply_once',side_effect=send) as sender:
            self.assertEqual({'simulated':True},run_once(runtime_factory=self.factory,event_digest=self.db.event,send=True)['delivery'])
            sender.assert_called_once()
        self.assertEqual([],self.db.calls)

    def test_receipt_mismatch_prevents_dispatch_and_send(self):
        self.receipt['contact_digest']='c'*64
        with patch('nexus_adaptacao.family_pilot_send_once.send_prepared_reply_once') as sender:
            with self.assertRaises(PermissionError):run_once(runtime_factory=self.factory,event_digest=self.db.event,send=True)
            sender.assert_not_called()
        self.assertEqual([],self.db.calls)

    def test_disabled_factory_has_no_io(self):
        scope=dict(sponsor_operator_id='operator',clinic_id='clinic',calendar_id='calendar',
            google_account='account',service_id='service',professional_id='professional',unit_id='unit',credential_ref='ref')
        connect=Mock(side_effect=AssertionError('No DB'))
        factory=build_runtime_factory(connect=connect,cipher=object(),index_key=b'x'*32,clock=Mock(),
            app_secret=b'y'*32,clinic_phone_ids={'clinic':'12345'},routing_revision='v1',
            read_scope=scope,write_scope=scope,pins=dict(expected_source_ref='source',expected_revision=1,expected_config_digest='a'*64),
            ingest_options={'clinic_id':'clinic'},max_age_seconds=120)
        with self.assertRaises(PermissionError):factory()
        connect.assert_not_called()


if __name__=='__main__':unittest.main()
