"""Real supervisor watcher plus durable gate; SQLite is not PG lock evidence."""
import unittest
from unittest.mock import patch
import test_operator_supervisor_control as original
from test_pilot_refresh_fence import Database
from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence

class Tests(unittest.TestCase):
    setUp=original.Tests.setUp
    call=original.Tests.call
    def gate(self):
        db=Database()
        args=dict(group_id=b'g'*32,clinic_id='clinic',run_id='run',enabled=True)
        runtime=PostgresPilotRefreshFence(connect=lambda:db.connect('runtime'),principal='runtime',**args)
        private=PostgresPilotRefreshFence(connect=lambda:db.connect('private'),principal='private',mode='maintenance',**args)
        return db,runtime,private
    def test_pause_before_watch_admission_defers_without_config_and_revocation_still_retires(self):
        from dataclasses import replace
        self.assertEqual(self.call()['status'],'200 OK');self.control._watch.cancel()
        db,gate,private=self.gate();self.control._admission=gate
        private.pause('a'*64)
        with patch.object(self.host._worker._provider,'_config') as config:
            self.control._watch_session(self.host,self.context)
            config.assert_not_called();self.assertIs(self.control._host,self.host)
            self.control._watch.cancel()
            self.f.f.a.record=replace(self.f.f.a.record,revoked=True)
            self.control._watch_session(self.host,self.context)
            self.assertIsNone(self.control._host)
    def test_watch_config_holds_lease_and_pause_cannot_drain(self):
        self.assertEqual(self.call()['status'],'200 OK');self.control._watch.cancel()
        db,gate,private=self.gate();self.control._admission=gate
        def config(*args):
            self.assertEqual(private.snapshot()['inflight'],1)
            private.pause('a'*64)
            with self.assertRaises(Exception):private.acknowledge_drained('a'*64)
        with patch.object(self.host._worker._provider,'_config',side_effect=config):
            self.control._watch_session(self.host,self.context)
        self.assertIs(self.control._host,self.host);self.control._watch.cancel()
        self.assertEqual(private.acknowledge_drained('a'*64)['state'],'DRAINED')
    def test_start_reuses_current_lease(self):
        db,gate,private=self.gate();self.control._admission=gate
        with gate.operation(kind='request'):
            self.assertEqual(self.call()['status'],'200 OK')
            self.assertEqual(private.snapshot()['inflight'],1)
        self.control._watch.cancel()
    def test_config_failure_after_acquired_lease_retires_and_retains_ambiguous_operation(self):
        self.assertEqual(self.call()['status'],'200 OK');self.control._watch.cancel()
        db,gate,private=self.gate();self.control._admission=gate
        with patch.object(self.host._worker._provider,'_config',side_effect=RuntimeError()):
            self.control._watch_session(self.host,self.context)
        self.assertIsNone(self.control._host)
        self.assertEqual(private.snapshot()['inflight'],1)
