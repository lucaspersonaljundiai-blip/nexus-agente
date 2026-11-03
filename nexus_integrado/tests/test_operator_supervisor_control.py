"""Authenticated supervisor control with synthetic session/DB only.

A test-only builder returns the already composed concrete supervisor. There is
no production builder, real DB, provider, credential or authorization here.
"""
import json,unittest,hmac,hashlib,io
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch
import test_family_supervised_host as fixture
from nexus_adaptacao.operator_supervisor_control import OperatorSupervisorControl,START,STOP

class Tests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.Tests('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.host=self.f.host;self.runtime=self.host._runtime
        self.origin='https://fixture.invalid';self.runtime.env['NEXUS_GOOGLE_ORIGIN']=self.origin
        self.resolver=self.f.f.a.resolver;self.context=self.f.f.a.context
        self.seen=[]
        def builder(environ,context):
            self.seen.append((dict(environ),context));return self.host
        self.control=OperatorSupervisorControl(runtime=self.runtime,resolver=self.resolver,origin=self.origin,
            clock=lambda:self.f.f.f.now,host_builder=builder,enabled=True)
        self.addCleanup(self.control.close)
        from gunicorn_meta_lab_conf import post_worker_init
        from types import SimpleNamespace
        post_worker_init(SimpleNamespace(wsgi=self.control,cfg=SimpleNamespace(workers=1,threads=2)))
        self.env=self.f.f.a.env|{'REQUEST_METHOD':'POST','PATH_INFO':START,'HTTP_ORIGIN':self.origin,
            'CONTENT_LENGTH':'0','QUERY_STRING':'','HTTP_X_CSRF_TOKEN':self.context.csrf_token,
            'HTTP_COOKIE':self.f.f.a.env['HTTP_COOKIE']+'; unrelated=fixture-value',
            'HTTP_AUTHORIZATION':'unrelated-never-retain','UNTRUSTED_EXTRA':'never-retain'}
    def call(self,**changes):
        out={};body=b''.join(self.control(self.env|changes,lambda status,headers:out.update(status=status)))
        out['body']=json.loads(body);return out
    def test_authenticated_start_and_stop_minimizes_request_memory(self):
        self.assertIsNone(self.host._thread);self.assertIsNone(self.control._watch)
        out=self.call();self.assertEqual(out['status'],'200 OK');self.assertTrue(out['body']['supervisor_active'])
        self.assertEqual(set(self.seen[0][0]),{'wsgi.url_scheme','HTTP_HOST','HTTP_COOKIE'})
        self.assertNotIn('unrelated',self.seen[0][0]['HTTP_COOKIE'])
        snap=self.host._worker._composition._adapter._candidate._snapshot._environ
        self.assertEqual(set(snap),{'wsgi.url_scheme','HTTP_HOST','HTTP_COOKIE'})
        self.assertNotIn('fixture-value',repr(snap));self.assertNotIn(self.context.csrf_token,repr(self.control))
        result=self.call(PATH_INFO=STOP)
        self.assertEqual(result['body'],{'supervisor_active':False,'shutdown_complete':True})
        self.assertEqual(snap,{});self.assertIsNone(self.control._host)
        self.assertIsNone(self.host._worker._authority._context)
    def test_bad_origin_csrf_and_session_never_start(self):
        for change in ({'HTTP_ORIGIN':'https://foreign.invalid'},{'HTTP_X_CSRF_TOKEN':'wrong'},
                       {'HTTP_COOKIE':''},{'REQUEST_METHOD':'GET'},{'QUERY_STRING':'a=b'},
                       {'CONTENT_LENGTH':'1'},{'HTTP_TRANSFER_ENCODING':'chunked'}):
            with self.subTest(change=change):self.assertEqual(self.call(**change)['status'],'403 Forbidden')
        self.assertEqual(self.seen,[]);self.assertIsNone(self.host._thread)
    def test_missing_builder_fails_closed(self):
        control=OperatorSupervisorControl(runtime=self.runtime,resolver=self.resolver,origin=self.origin,
            clock=lambda:self.f.f.f.now,enabled=True)
        from gunicorn_meta_lab_conf import post_worker_init
        from types import SimpleNamespace
        post_worker_init(SimpleNamespace(wsgi=control,cfg=SimpleNamespace(workers=1,threads=2)))
        result={};body=b''.join(control(self.env,lambda status,headers:result.update(status=status)))
        self.assertEqual(result['status'],'503 Service Unavailable');self.assertNotIn(self.context.csrf_token,body.decode())
        self.assertIsNone(self.host._thread);control.close()
    def test_revocation_drops_supervisor_and_session_references(self):
        self.assertEqual(self.call()['status'],'200 OK');snap=self.host._worker._composition._adapter._candidate._snapshot._environ
        watcher=self.control._watch
        self.f.f.a.record=replace(self.f.f.a.record,revoked=True)
        watcher.join(timeout=6)
        self.assertIsNone(self.control._host);self.assertEqual(snap,{})
        self.assertIsNone(self.host._worker._authority._context)
        self.assertEqual(self.call()['status'],'403 Forbidden')
    def test_expiry_drops_supervisor_and_session_references(self):
        self.control._clock=lambda:self.context.expires_at-timedelta(milliseconds=100)
        self.assertEqual(self.call()['status'],'200 OK');snap=self.host._worker._composition._adapter._candidate._snapshot._environ
        expiry=self.control._expiry;expiry.join(timeout=2)
        self.assertIsNone(self.control._host);self.assertEqual(snap,{})
        self.f.f.f.now=self.context.expires_at
        self.assertEqual(self.call()['status'],'403 Forbidden')
    def test_worker_exit_and_wrong_process_fail_closed(self):
        self.assertEqual(self.call()['status'],'200 OK')
        from gunicorn_meta_lab_conf import worker_exit
        worker=type('Worker',(),{'wsgi':self.control})()
        worker_exit(None,worker);self.assertIsNone(self.control._host)
        self.assertEqual(self.call()['status'],'503 Service Unavailable')
    def test_worker_hook_requires_single_worker_two_threads_and_no_preload(self):
        from gunicorn_meta_lab_conf import post_worker_init
        from types import SimpleNamespace
        worker=SimpleNamespace(wsgi=self.control,cfg=SimpleNamespace(workers=1,threads=2))
        post_worker_init(worker)
        for workers,threads in ((2,2),(1,1),(1,3)):
            worker.cfg=SimpleNamespace(workers=workers,threads=threads)
            with self.assertRaises(PermissionError):post_worker_init(worker)
        worker.cfg=SimpleNamespace(workers=1,threads=2)
        with patch('nexus_adaptacao.operator_supervisor_control.os.getpid',return_value=-1):
            with self.assertRaises(PermissionError):post_worker_init(worker)
        self.assertIsNone(self.host._thread)
    def test_default_off_and_unbound_builder_are_rejected(self):
        with self.assertRaises(ValueError):OperatorSupervisorControl(runtime=self.runtime,resolver=self.resolver,origin=self.origin,clock=lambda:self.f.f.f.now)
        with self.assertRaises(ValueError):OperatorSupervisorControl(runtime=self.runtime,resolver=self.resolver,origin='https://foreign.invalid',clock=lambda:self.f.f.f.now,enabled=True)
    def test_authenticated_control_mounts_real_supervisor_for_webhook(self):
        self.assertEqual(self.call()['status'],'200 OK')
        raw=self.f.raw;result={}
        request={'PATH_INFO':'/webhooks/whatsapp','REQUEST_METHOD':'POST','QUERY_STRING':'',
            'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw),
            'HTTP_X_HUB_SIGNATURE_256':'sha256='+hmac.new(fixture.ephemeral.SECRET,raw,hashlib.sha256).hexdigest()}
        response=self.control(request,lambda status,headers:result.update(status=status))
        self.assertEqual(result['status'],'200 OK');self.assertEqual(b''.join(response),b'ok')
        self.assertTrue(self.f.send.wait(2));self.assertEqual(self.f.f.calls.count('POST'),1)
        self.assertTrue(self.host.stop(timeout=2));self.assertEqual(self.f.send_count,[1])
    def test_foreign_reply_clinic_rejected_before_catalog_lookup(self):
        from nexus_adaptacao.family_pilot_receipts import require_reply_privileges
        with self.f.f.connect() as conn:
            with conn.cursor() as cur:
                with patch.object(cur,'execute',side_effect=AssertionError('catalog must not be queried')) as execute:
                    with self.assertRaises(PermissionError):require_reply_privileges(cur,clinic_id='foreign')
                    execute.assert_not_called()
        self.assertEqual(self.f.send_count,[])

    def test_reply_privilege_denial_blocks_synthetic_meta_transport(self):
        from threading import Event
        from nexus_adaptacao import family_pilot_receipts
        self.f.f.reply_privileges=False
        rejected=Event();original=family_pilot_receipts.require_reply_privileges
        def observe(*args,**kwargs):
            try:return original(*args,**kwargs)
            except PermissionError:rejected.set();raise
        with patch.object(family_pilot_receipts,'require_reply_privileges',side_effect=observe):
            self.assertEqual(self.call()['status'],'200 OK')
            raw=self.f.raw;result={}
            request={'PATH_INFO':'/webhooks/whatsapp','REQUEST_METHOD':'POST','QUERY_STRING':'',
                'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw),
                'HTTP_X_HUB_SIGNATURE_256':'sha256='+hmac.new(fixture.ephemeral.SECRET,raw,hashlib.sha256).hexdigest()}
            response=self.control(request,lambda status,headers:result.update(status=status))
            self.assertEqual(result['status'],'200 OK');self.assertEqual(b''.join(response),b'ok')
            self.assertTrue(rejected.wait(2));self.assertTrue(self.host.stop(timeout=2))
            self.assertEqual(self.f.send_count,[])

    def test_two_hour_preflight_rejects_invalid_window_without_starting_host(self):
        # Synthetic only: rejected authority/window must never start a consumer.
        from datetime import datetime,timezone
        from types import SimpleNamespace
        from unittest.mock import patch
        class Builder:
            def __call__(inner, environ, context):
                return self.host
            def two_hour_deadline(inner, environ, context, host):
                raise PermissionError('synthetic invalid window')
        control=OperatorSupervisorControl(runtime=self.runtime,resolver=self.resolver,origin=self.origin,
            clock=lambda:self.f.f.f.now,host_builder=Builder(),enabled=True,two_hour_profile=True)
        self.addCleanup(control.close)
        control.initialize_worker(SimpleNamespace(cfg=SimpleNamespace(workers=1,threads=2)))
        with patch.object(self.host,'start') as start:
            response={}
            result=b''.join(control(self.env,lambda status,headers:response.update(status=status)))
            self.assertEqual(response['status'],'503 Service Unavailable')
            self.assertIn(b'supervisor_unavailable',result)
            start.assert_not_called()
            self.assertIsNone(control._host)

    def test_two_hour_crossing_opening_after_start_never_mounts(self):
        # The post-start clock recheck is an independent protection against
        # crossing the opening boundary during a slow local initialization.
        from datetime import timedelta
        from types import SimpleNamespace
        from unittest.mock import patch
        # A valid profile requires the two-hour window to end before the
        # authenticated context expires; only the injected startup clock
        # advances across the opening boundary.
        deadline=self.context.expires_at-timedelta(seconds=31)
        opening=deadline-timedelta(seconds=7200)
        class Builder:
            def __call__(inner, environ, context):
                return self.host
            def two_hour_deadline(inner, environ, context, host):
                return deadline
        readings=iter((opening-timedelta(milliseconds=100),opening+timedelta(milliseconds=100)))
        control=OperatorSupervisorControl(runtime=self.runtime,resolver=self.resolver,origin=self.origin,
            clock=lambda:next(readings),host_builder=Builder(),enabled=True,two_hour_profile=True)
        self.addCleanup(control.close)
        control.initialize_worker(SimpleNamespace(cfg=SimpleNamespace(workers=1,threads=2)))
        # No provider call: simulate startup and ensure rejected host is not mounted.
        with patch.object(self.host,'start') as start,patch.object(self.host,'stop',return_value=True):
            response={}
            result=b''.join(control(self.env,lambda status,headers:response.update(status=status)))
            self.assertEqual(response['status'],'503 Service Unavailable')
            self.assertIn(b'supervisor_unavailable',result)
            start.assert_called_once()
            self.assertIsNone(control._host)

    def test_context_drift_before_activation_is_rejected(self):
        different=replace(self.context,operator_id='foreign')
        self.f.f.a.record=replace(self.f.f.a.record,context=different)
        self.env['HTTP_X_CSRF_TOKEN']=different.csrf_token
        self.assertEqual(self.call()['status'],'503 Service Unavailable')
        self.assertIsNone(self.control._host);self.assertIsNone(self.host._thread)

if __name__=='__main__':unittest.main()
