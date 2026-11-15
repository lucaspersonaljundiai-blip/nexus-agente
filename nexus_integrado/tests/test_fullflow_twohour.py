"""Local composed run boundaries; scripted DBAPI, no network/provider credentials."""
import json
import unittest
from datetime import timedelta
from unittest.mock import patch
import test_family_cancel_integration_pg as original
import test_operator_supervisor_wsgi as wsgi_fixture
from nexus_adaptacao import operator_supervisor_wsgi as w

class RunTests(unittest.TestCase):
    setUp=original.Tests.setUp
    connect=original.Tests.connect
    turn=original.Tests.turn
    confirm_cancel=original.Tests.confirm_cancel
    run_cancel=original.Tests.run_cancel
    def enable_run(self, remaining=60):
        self.engine.run_window_required=True
        self.window=dict(duration_seconds=7200,run_id='approved-run',
            opens_at=self.now-timedelta(seconds=7200-remaining),
            closes_at=self.now+timedelta(seconds=remaining))
        self.source_at=self.now-timedelta(seconds=1)
        self.addCleanup(patch.stopall)
        patch('nexus_adaptacao.family_pilot_window.locked_current_window',
              side_effect=lambda cur,clinic:self.window|{'database_now':self.now}).start()
        execute=original.Cursor.execute
        def sql(cur,statement,args=()):
            if statement.startswith('SELECT recorded_at FROM nexus_family_pilot_events'):
                cur.result=(self.source_at,)
            else:execute(cur,statement,args)
        patch.object(original.Cursor,'execute',sql).start()
    def test_confirmation_expires_at_run_close_not_two_hours(self):
        self.enable_run();self.turn('CANCELAR')
        self.assertEqual(self.confirm[2],self.window['closes_at'])
        self.assertEqual(json.loads(self.confirm[1])['run']['run_id'],'approved-run')
    def test_early_confirmation_keeps_five_minute_limit(self):
        self.enable_run(600);self.turn('CANCELAR')
        self.assertEqual(self.confirm[2],self.now+timedelta(minutes=5))
    def test_old_create_evidence_cannot_change_in_new_run(self):
        self.enable_run();self.source_at=self.window['opens_at']-timedelta(microseconds=1)
        with self.assertRaises(PermissionError):self.turn('CANCELAR')
        self.assertIsNone(self.confirm);self.assertEqual(self.http,[])
    def test_old_button_rejected_after_run_replacement(self):
        self.enable_run();_,plan,_=self.turn('CANCELAR')
        button=plan['interactive']['action']['buttons'][0]['reply']['id']
        self.window['run_id']='another-approved-run'
        with self.assertRaises(PermissionError):self.turn(button,'button_reply')
        self.assertIsNone(self.confirm[3]);self.assertEqual(self.http,[])
    def test_closed_run_rejected_before_claim_and_provider(self):
        self.enable_run();self.confirm_cancel();self.now=self.window['closes_at']
        with self.assertRaises(PermissionError):self.run_cancel()
        self.assertEqual(self.op,{});self.assertEqual(self.http,[])
    def test_new_run_rejected_after_queue_before_execution(self):
        self.enable_run();self.confirm_cancel();self.window['run_id']='new-run'
        with self.assertRaises(PermissionError):self.run_cancel()
        self.assertEqual(self.op,{});self.assertEqual(self.http,[])
    def test_open_current_run_completes_existing_cancel_path(self):
        self.enable_run();self.confirm_cancel()
        self.assertEqual(self.run_cancel().state,'applied');self.assertEqual(self.http,['GET','DELETE'])

class ProfileTests(unittest.TestCase):
    setUp=wsgi_fixture.Tests.setUp
    call=wsgi_fixture.Tests.call
    def test_changes_default_off(self):
        self.assertEqual(self.call()[0]['status'],'404 Not Found')
        self.assertFalse(self.app._control._builder._changes['cancel_enabled'])
        self.assertFalse(self.app._control._builder._changes['reschedule_enabled'])
    def test_changes_without_durable_custody_never_mount(self):
        for setting in (w.CANCEL_SETTING,w.RESCHEDULE_SETTING):
            self.env[setting]='1'
            self.assertEqual(self.call()[0]['status'],'503 Service Unavailable')
            self.env.pop(setting)
        self.connect.assert_not_called();self.transport.assert_not_called()
    def test_noncanonical_boolean_never_enables_changes(self):
        for value in (True,'true','yes',1):
            self.env[w.CANCEL_SETTING]=value
            self.assertEqual(self.call()[0]['status'],'503 Service Unavailable')
        self.connect.assert_not_called()

class OperationPreflightTests(unittest.TestCase):
    def test_real_repository_operation_flags_differ_but_same_revision_is_valid(self):
        from dataclasses import replace
        import test_family_operator_write_factory as write_fixture
        import test_twohour_integration as coverage_fixture
        f=write_fixture.Tests();f.setUp();self.addCleanup(f.doCleanups)
        c=coverage_fixture.CoverageTests();c.setUp();self.addCleanup(c.doCleanups)
        create,credential=f.factory.check_ready()
        f.policy.append(True);f.factory._cancel_enabled=True;f.factory._reschedule_enabled=True
        cancel,cc=f.factory.check_ready(operation='cancel')
        reschedule,rc=f.factory.check_ready(operation='reschedule')
        self.assertFalse(create.cancel_authorized);self.assertTrue(cancel.cancel_authorized)
        self.assertTrue(reschedule.reschedule_authorized)
        policies={k:replace(p,valid_until=c.end+timedelta(seconds=31))
                  for k,p in [('create',create),('cancel',cancel),('reschedule',reschedule)]}
        def readiness(operation='create', *, require_execution=True):
            self.assertFalse(require_execution)
            return policies[operation],c.write_token
        c.candidate.check_ready=readiness
        c.builder._changes=dict(cancel_enabled=True,reschedule_enabled=True)
        self.assertEqual(c.check(),c.end)
        policies['reschedule']=replace(policies['reschedule'],revision=reschedule.revision+1)
        with self.assertRaises(PermissionError):c.check()

    def test_delete_rechecks_run_after_last_custody_read(self):
        from dataclasses import replace
        from types import SimpleNamespace
        import test_family_operator_write_factory as write_fixture
        from nexus_adaptacao.calendar_write_candidate import HttpRequest
        f=write_fixture.Tests();f.setUp();self.addCleanup(f.doCleanups)
        f.policy.append(True);f.factory._cancel_enabled=True
        binding=replace(f.binding,intent=replace(f.binding.intent,operation='cancel',expected_etag='"etag"'))
        allowed=[True];calls=[]
        f.factory._transport=lambda grant:lambda request:calls.append(request.method)
        current=f.factory._current
        def final_custody(binding):
            value=current(binding);allowed[0]=False;return value
        candidate=f.factory(binding,lambda intent:allowed[0])
        f.factory._current=final_custody
        with self.assertRaises(PermissionError):
            candidate.transport(SimpleNamespace(method='DELETE'))
        self.assertEqual(calls,[])
