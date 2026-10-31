"""Actual top-level WSGI wrapper with durable SQLite gate, no real provider."""
import unittest
from unittest.mock import patch
import test_operator_supervisor_wsgi as original
from test_pilot_refresh_fence import Database
from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence

class Tests(unittest.TestCase):
    setUp=original.Tests.setUp
    call=original.Tests.call
    def attach(self):
        self.assertEqual(self.call()[0]['status'],'404 Not Found')
        db=Database();args=dict(group_id=b'g'*32,clinic_id='clinic',run_id='run',enabled=True)
        gate=PostgresPilotRefreshFence(connect=lambda:db.connect('runtime'),principal='runtime',**args)
        private=PostgresPilotRefreshFence(connect=lambda:db.connect('private'),principal='private',mode='maintenance',**args)
        self.app._admission=gate
        return gate,private
    def test_all_nonhealth_routes_denied_while_fenced(self):
        gate,private=self.attach();private.pause('a'*64)
        for path in ('/operator/google/events','/operator/pilot','/webhooks/whatsapp','/operator/pilot/supervisor/start','/operator/google/login'):
            with self.subTest(path=path):
                out,body=self.call(PATH_INFO=path)
                self.assertEqual(out['status'],'503 Service Unavailable');self.assertIn(b'pilot_fenced',body)
        self.assertEqual(self.call(PATH_INFO='/healthz')[0]['status'],'200 OK')
        self.page.assert_not_called();self.transport.assert_not_called()
    def test_response_close_inside_active_lease(self):
        gate,private=self.attach();seen=[]
        class Response:
            def __iter__(self):
                seen.append(private.snapshot()['inflight']);yield b'ok'
            def close(self):seen.append(private.snapshot()['inflight'])
        def dispatch(env,respond):
            seen.append(private.snapshot()['inflight']);respond('200 OK',[]);return Response()
        with patch.object(type(self.app._control),'__call__',side_effect=dispatch):
            self.assertEqual(self.call()[1],b'ok')
        self.assertEqual(seen,[1,1,1]);self.assertEqual(private.snapshot()['inflight'],0)
