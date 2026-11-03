import unittest,sqlite3,time
from contextlib import closing
from threading import Event
from unittest.mock import patch
import test_family_supervised_host as fixture
from diagnostic import inspect_applied_replies
from test_diagnostic import Cursor

class Tests(unittest.TestCase):
    def test_applied_expiry_diagnostic_on_current_controller_tree(self):
        f=fixture.Tests('runTest');f.setUp();self.addCleanup(f.doCleanups)
        original=f.host._worker.run_once;finished=Event()
        def delayed(**kwargs):
            result=original(**kwargs)
            self.assertEqual(result.state,'applied');self.assertTrue(result.persisted)
            self.assertTrue(result.confirmation_queued)
            f.f.f.now=f.host._handoff._entry['deadline'];finished.set()
            return result
        with patch.object(f.host._worker,'run_once',side_effect=delayed):
            fixture.hooks.post_worker_init(f.worker)
            out,response=f.receive();self.assertEqual(out['status'],'200 OK');self.assertEqual(b''.join(response),b'ok')
            self.assertTrue(finished.wait(2))
            # Observe the task's own completion BEFORE stop, so shutdown cannot
            # explain why Meta was suppressed in this expiry regression.
            until=time.monotonic()+2
            while time.monotonic()<until:
                with f.host._queue._lock:running=bool(f.host._queue._running)
                if not running:break
                time.sleep(.001)
            self.assertFalse(running)
            self.assertEqual(f.send_count,[])
            self.assertTrue(f.host._active.is_set())
            self.assertTrue(f.host.stop(timeout=2))
        self.assertEqual(f.f.calls.count('POST'),1);self.assertEqual(f.send_count,[])
        self.assertIsNone(f.host._handoff._entry);self.assertEqual(f.host._queue._running,{})
        before=list(f.f.calls)
        with closing(sqlite3.connect(f.f.f.path)) as db:
            result=inspect_applied_replies(Cursor(db),clinic_id='nexus-piloto')
        self.assertEqual(result['counts']['applied_recorded'],1)
        self.assertEqual(result['counts']['reply_queued'],1)
        self.assertEqual(result['counts']['delivery_receipt_recorded'],0)
        self.assertEqual(f.f.calls,before);self.assertFalse(result['send_performed']);self.assertFalse(result['create_performed'])
