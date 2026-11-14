"""Lifecycle boundary with a typed host and mocked worker/timer; no threads/I/O."""
import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'nexus_integrado'))
from types import SimpleNamespace as NS
from unittest.mock import MagicMock,patch
from threading import Lock
from datetime import datetime,timedelta,timezone
from nexus_adaptacao import operator_supervisor_control as control
from nexus_adaptacao.google_oauth_backend_http import OperatorContext
class Lifecycle(unittest.TestCase):
    def setup_case(self,duration=300,opened=False):
        now=datetime(2030,1,1,12,tzinfo=timezone.utc)
        context=OperatorContext('S'*43,'operator','clinic','calendar','123','C'*43,now+timedelta(hours=3))
        env={'HTTP_COOKIE':'__Host-nexus_operator_session='+'T'*43}
        app=object.__new__(control.OperatorSupervisorControl)
        app._lock=Lock();app._closed=False;app._host=None;app._starting=False;app._runtime=object();app._two_hour_profile=True
        app._clock=lambda:now;app._resolver=lambda e:context;app._watch_session=MagicMock();app._expiry=None;app._watch=None
        candidate=NS(_authority=NS(_context=context,_reader=NS(_resolve=app._resolver)),_snapshot=NS(_environ=dict(env)),_supervised_owner=object())
        host=object.__new__(control.SupervisedHost);host._runtime=app._runtime;host._worker=NS(_composition=NS(_adapter=NS(_candidate=candidate)));host.start=MagicMock();host.stop=MagicMock(return_value=True)
        deadline=now+timedelta(seconds=duration+(0 if opened else 1))
        app._builder=MagicMock(return_value=host);app._builder.duration_seconds=duration;app._builder.two_hour_deadline.return_value=deadline
        return app,host,context,env,candidate
    def test_short_timer_retires_host_and_drops_session_reference(self):
        app,host,context,env,candidate=self.setup_case()
        with patch.object(control,'Timer') as timer:
            app._start(env,context)
            self.assertEqual(timer.call_args.args[0],301)
            self.assertIs(app._host,host);timer.return_value.start.assert_called_once()
            self.assertTrue(app._retire(host))
            self.assertIsNone(app._host);self.assertIsNone(candidate._authority._context);self.assertEqual(candidate._snapshot._environ,{})
            host.stop.assert_called_once_with(timeout=.1)
    def test_start_at_or_after_open_refused(self):
        app,host,context,env,candidate=self.setup_case(opened=True)
        with patch.object(control,'Timer') as timer,self.assertRaises(ValueError):app._start(env,context)
        timer.assert_not_called();self.assertIsNone(app._host)
    def test_legacy_twohour_timer_preserved(self):
        app,host,context,env,candidate=self.setup_case(7200)
        with patch.object(control,'Timer') as timer:app._start(env,context)
        self.assertEqual(timer.call_args.args[0],7201)
    def test_changed_session_after_host_start_refused(self):
        app,host,context,env,candidate=self.setup_case();host.start.side_effect=lambda:setattr(app,'_resolver',lambda e:None)
        with patch.object(control,'Timer') as timer,self.assertRaises(ValueError):app._start(env,context)
        timer.assert_not_called();self.assertIsNone(app._host)
if __name__=='__main__':unittest.main()
