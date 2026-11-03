import unittest, json, time
from threading import Event, Thread
from unittest.mock import patch
from nexus_adaptacao.family_reserved_queue import ReservedQueue,QueueUnavailable
import test_family_supervised_host as fixture

class QueueTests(unittest.TestCase):
    def queued(self,q,task,cleanup=lambda:None):
        t=q.reserve();q.publish(t,task,cleanup);q.release(t);return q.take()
    def test_dequeued_and_running_hold_capacity(self):
        q=ReservedQueue(capacity=1,enabled=True);begun=Event();release=Event();clean=[]
        def task():begun.set();release.wait(2)
        run=self.queued(q,task,lambda:clean.append(1))
        with self.assertRaises(QueueUnavailable):q.reserve()
        thread=Thread(target=run);thread.start();self.assertTrue(begun.wait(1))
        try:
            with self.assertRaises(QueueUnavailable):q.reserve()
        finally:release.set();thread.join(2)
        self.assertEqual(clean,[1]);self.assertEqual(q._running,{})
        t=q.reserve();q.cancel(t)
        with self.assertRaises(QueueUnavailable):run()
    def test_cleanup_holds_capacity_and_failure_releases(self):
        q=ReservedQueue(capacity=1,enabled=True)
        def cleanup():
            with self.assertRaises(QueueUnavailable):q.reserve()
            raise RuntimeError('cleanup failed')
        run=self.queued(q,lambda:None,cleanup)
        with self.assertRaises(RuntimeError):run()
        self.assertEqual(q._running,{})
        t=q.reserve();q.cancel(t)
    def test_task_failure_releases_capacity_once(self):
        q=ReservedQueue(capacity=1,enabled=True);clean=[]
        def task():raise RuntimeError('task failed')
        run=self.queued(q,task,lambda:clean.append(1))
        with self.assertRaises(RuntimeError):run()
        self.assertEqual(clean,[1]);t=q.reserve();q.cancel(t)
    def test_stop_before_execution_cleans_and_prevents_call(self):
        q=ReservedQueue(capacity=1,enabled=True);calls=[];clean=[]
        run=self.queued(q,lambda:calls.append(1),lambda:clean.append(1))
        q.shutdown();q.shutdown()
        with self.assertRaises(QueueUnavailable):run()
        self.assertEqual(calls,[]);self.assertEqual(clean,[1]);self.assertEqual(q._running,{})
    def test_stop_during_execution_is_bounded_then_cleans(self):
        q=ReservedQueue(capacity=1,enabled=True);begun=Event();release=Event();clean=[]
        def task():begun.set();release.wait(2)
        run=self.queued(q,task,lambda:clean.append(1));thread=Thread(target=run);thread.start()
        self.assertTrue(begun.wait(1))
        try:
            q.shutdown();self.assertEqual(clean,[])
            with self.assertRaises(QueueUnavailable):q.reserve()
            self.assertEqual(len(q._running),1)
        finally:release.set();thread.join(2)
        self.assertEqual(clean,[1]);self.assertEqual(q._running,{})
    def test_single_flight_overrides_large_queue_without_changing_default(self):
        q=ReservedQueue(capacity=32,enabled=True,single_flight=True);first=q.reserve()
        with self.assertRaises(QueueUnavailable):q.reserve()
        q.cancel(first)
        normal=ReservedQueue(capacity=2,enabled=True)
        a=normal.reserve();b=normal.reserve();normal.cancel(a);normal.cancel(b)
    def test_admission_failure_still_cleans_and_releases(self):
        class Admission:
            def current_generation(self):return 1
            def operation(self,**kwargs):raise RuntimeError('denied')
        q=ReservedQueue(capacity=1,enabled=True,admission=Admission());clean=[];calls=[]
        run=self.queued(q,lambda:calls.append(1),lambda:clean.append(1))
        with self.assertRaises(RuntimeError):run()
        self.assertEqual(calls,[]);self.assertEqual(clean,[1]);self.assertEqual(q._running,{})
    def test_shutdown_cleans_all_waiting_even_if_one_cleanup_fails(self):
        q=ReservedQueue(capacity=2,enabled=True);clean=[]
        def fail():clean.append(1);raise RuntimeError('cleanup failed')
        a=q.reserve();q.publish(a,lambda:None,fail)
        b=q.reserve();q.publish(b,lambda:None,lambda:clean.append(2))
        with self.assertRaises(RuntimeError):q.shutdown()
        self.assertEqual(clean,[1,2]);self.assertEqual(q._published,{})

class SignedIngressTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.Tests('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
    def test_second_contact_rejected_before_ingest_then_retry_enters(self):
        f=self.f;begun=Event();release=Event();done=Event()
        original=f.host._worker.run_once
        def paused(**kwargs):
            begun.set();release.wait(3)
            return original(**kwargs)
        # A distinct, synthetic second contact. Its downstream ingestion is a
        # probe: this test proves admission ordering, not a second booking.
        second=fixture.event(identity='wamid.second.synthetic',sender_id='5511000000002')
        if isinstance(second,str):second=second.encode()
        composition=f.host._worker._composition;ingest=composition.ingest;seen=[]
        def checked(raw,**kwargs):
            seen.append(raw)
            if raw==second:return {'new':False,'kind':'message','reply':None}
            return ingest(raw,**kwargs)
        # Final cleanup marks the real first task fully done, not merely sent.
        with patch.object(f.host._worker,'run_once',side_effect=paused),patch.object(composition,'ingest',side_effect=checked):
            fixture.hooks.post_worker_init(f.worker)
            out,response=f.receive();self.assertEqual(out['status'],'200 OK');self.assertEqual(b''.join(response),b'ok')
            self.assertTrue(begun.wait(1))
            try:
                out,response=f.receive(second)
                self.assertEqual(out['status'],'503 Service Unavailable');self.assertEqual(b''.join(response),b'reconciliation_required')
                self.assertNotIn(second,seen)
            finally:release.set()
            self.assertTrue(f.send.wait(2))
            deadline=time.monotonic()+2
            while time.monotonic()<deadline:
                with f.host._queue._lock:running=bool(f.host._queue._running)
                if not running:break
                time.sleep(.001)
            self.assertFalse(running)
            out,response=f.receive(second);self.assertEqual(out['status'],'200 OK');self.assertEqual(b''.join(response),b'ok')
            self.assertEqual(seen.count(second),1)
            self.assertTrue(f.host.stop(timeout=2));self.assertEqual(f.f.calls.count('POST'),1);self.assertEqual(f.send_count,[1])
            out,response=f.receive(second);self.assertEqual(out['status'],'503 Service Unavailable')
            self.assertEqual(seen.count(second),1)
