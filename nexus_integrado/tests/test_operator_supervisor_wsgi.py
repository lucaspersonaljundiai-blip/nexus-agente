"""Offline composition; real repo classes, synthetic certs/DB boundaries only."""
import base64
import importlib
import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch
from nexus_adaptacao import operator_supervisor_wsgi as w
from nexus_adaptacao.google_oauth_operator_session import GoogleOAuthOperatorSessionResolver, COOKIE_NAME
from nexus_adaptacao.google_oauth_backend_http import OperatorContext


class Tests(unittest.TestCase):
    def setUp(self):
        self.env = {'NEXUS_GOOGLE_OAUTH_ENABLED':'1', w.ENABLE_SETTING:'1',
            w.SERVICE_SETTING:'service', 'NEXUS_GOOGLE_CLIENT_ID':'fixture.apps.googleusercontent.com',
            'NEXUS_GOOGLE_CLIENT_SECRET':'synthetic-secret',
            'NEXUS_GOOGLE_ORIGIN':'https://fixture.invalid',
            'NEXUS_GOOGLE_BINDINGS_JSON':json.dumps([['operator','clinic','calendar@fixture.invalid','subject']]),
            'NEXUS_GOOGLE_ENCRYPTION_KEY_B64':base64.b64encode(b'k'*32).decode(),
            'NEXUS_GOOGLE_INDEX_KEY_B64':base64.b64encode(b'i'*32).decode(),
            w.DSN_SETTING:'postgresql://nexus_pilot_runtime_v1:synthetic@fixture.invalid/db'}
        self.connect = Mock(side_effect=RuntimeError('synthetic DB unavailable'))
        self.certs = Mock(side_effect=lambda now: ({'test':'synthetic-certificate-'*4},now+timedelta(minutes=5)))
        self.page = Mock(side_effect=AssertionError('no provider'))
        self.transport = Mock(return_value=Mock(return_value='synthetic'))
        self.app = w.OperatorSupervisorApplication(self.env, cert_fetch=self.certs,
            connect=self.connect, page_loader=self.page, transport_factory=self.transport)
        self.worker = SimpleNamespace(wsgi=self.app,cfg=SimpleNamespace(workers=1,threads=2,preload_app=False))
        from gunicorn_meta_lab_conf import post_worker_init
        post_worker_init(self.worker)
        self.addCleanup(self.app.close)
        self.request = {'REQUEST_METHOD':'GET','PATH_INFO':'/not-a-route',
            'wsgi.url_scheme':'https','HTTP_HOST':'fixture.invalid'}

    def call(self, **changes):
        output = {}
        body = b''.join(self.app(self.request|changes,
            lambda status,headers:output.update(status=status,headers=dict(headers))))
        return output, body

    def test_construction_import_and_default_off_no_io(self):
        self.certs.assert_not_called();self.connect.assert_not_called()
        with patch('socket.create_connection',side_effect=AssertionError('network')):
            importlib.reload(w)
        self.env.pop(w.ENABLE_SETTING)
        self.assertEqual(self.call()[0]['status'],'503 Service Unavailable')
        self.certs.assert_not_called();self.connect.assert_not_called()

    def test_concrete_custody_is_shared_exactly_without_connecting(self):
        self.assertEqual(self.call()[0]['status'],'404 Not Found')
        control = self.app._control
        b = control._builder
        oauth = control._runtime._apps[0]
        self.assertIs(b._reader._resolve,control._resolver)
        self.assertIs(b._cipher,oauth.vault._cipher)
        self.assertIs(b._connect,oauth.vault._connect)
        self.assertIs(b._policies._db._connect,b._connect)
        self.assertIs(b._vault._db._connect,b._connect)
        self.assertIs(b._policies._cipher,b._cipher)
        self.assertIs(b._vault._cipher,b._cipher)
        self.assertEqual(b._index,oauth.vault._index_key)
        self.assertIsNone(control._host)
        self.connect.assert_not_called();self.page.assert_not_called()
        self.transport.assert_not_called()

    def test_missing_session_cannot_start(self):
        out,body=self.call(PATH_INFO='/operator/pilot/supervisor/start',REQUEST_METHOD='POST',
            HTTP_ORIGIN='https://fixture.invalid',HTTP_X_CSRF_TOKEN='not-a-session')
        self.assertEqual(out['status'],'403 Forbidden')
        self.assertIsNone(self.app._control._host)
        self.connect.assert_not_called()

    def test_legacy_dsn_never_fallback_and_bad_roles_rejected_before_fetch(self):
        for dsn in (None,'postgresql://admin:synthetic@fixture.invalid/db',
                    'postgresql://nexus_pilot_runtime_v1:synthetic@fixture.invalid/db?user=admin'):
            self.env[w.DSN_SETTING]=dsn
            self.env['NEXUS_META_POSTGRES_DSN']='postgresql://admin@fixture.invalid/db'
            self.assertEqual(self.call()[0]['status'],'503 Service Unavailable')
        self.certs.assert_not_called();self.connect.assert_not_called()

    def test_https_host_and_worker_guards_before_fetch(self):
        for changes in ({'HTTP_HOST':'foreign.invalid'},{'wsgi.url_scheme':'http'}):
            self.assertEqual(self.call(**changes)[0]['status'],'503 Service Unavailable')
        self.certs.assert_not_called()
        for cfg in (SimpleNamespace(workers=2,threads=2),SimpleNamespace(workers=1,threads=1),
                    SimpleNamespace(workers=1,threads=2,preload_app=True)):
            with self.assertRaises(PermissionError):
                self.app.initialize_worker(SimpleNamespace(cfg=cfg))

    def test_changed_config_invalidates_old_db_and_provider_capabilities(self):
        self.call();old=self.app._control;b=old._builder
        send=b._transport(object())
        self.env[w.SERVICE_SETTING]='new-service'
        with self.assertRaises(PermissionError):b._connect()
        with self.assertRaises(PermissionError):b._reader._page('url',{})
        with self.assertRaises(PermissionError):send(object())
        self.assertEqual(self.call()[0]['status'],'404 Not Found')
        self.assertTrue(old._closed)
        self.assertIsNot(self.app._control,old)
        self.connect.assert_not_called()
        self.transport.return_value.assert_not_called()

    def test_authenticated_page_has_buttons_not_auto_start_or_token_copy(self):
        self.call()
        now=datetime.now(timezone.utc)
        context=OperatorContext('s'*43,'operator','clinic','calendar@fixture.invalid','subject','c'*43,now+timedelta(minutes=3))
        with patch.object(GoogleOAuthOperatorSessionResolver,'__call__',return_value=context):
            out,body=self.call(PATH_INFO=w.PAGE,HTTP_COOKIE=COOKIE_NAME+'='+'a'*43)
        self.assertEqual(out['status'],'200 OK')
        self.assertIn(b'data-action="start"',body);self.assertIn(b'data-action="stop"',body)
        self.assertIn(b'c'*43,body)
        self.assertEqual(out['headers']['Cache-Control'],'no-store')
        self.assertIn("frame-ancestors 'none'",out['headers']['Content-Security-Policy'])
        self.assertIsNone(self.app._control._host)
        self.assertEqual(self.call(PATH_INFO=w.PAGE)[0]['status'],'403 Forbidden')

    def test_configuration_change_during_cert_fetch_leaves_no_mount(self):
        def changed(now):
            self.env[w.SERVICE_SETTING]='different'
            return {'test':'synthetic-certificate-'*4},now+timedelta(minutes=5)
        self.app._cert_fetch=changed
        self.assertEqual(self.call()[0]['status'],'503 Service Unavailable')
        self.assertIsNone(self.app._control)
        self.connect.assert_not_called()

    def test_enrollment_paths_do_not_gain_legacy_or_independent_custody(self):
        self.env['NEXUS_GOOGLE_ENROLLMENT_ENABLED']='1'
        self.env['NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED']='1'
        self.env['NEXUS_META_POSTGRES_DSN']='postgresql://admin@fixture.invalid/db'
        out,_=self.call(PATH_INFO='/operator/identify')
        self.assertEqual(out['status'],'503 Service Unavailable')
        runtime=self.app._control._runtime
        self.assertNotIn('NEXUS_META_POSTGRES_DSN',runtime.env)
        self.assertNotIn('NEXUS_GOOGLE_ENROLLMENT_ENABLED',runtime.env)
        self.connect.assert_not_called()

    def test_write_enrollment_preserves_gate_with_guarded_restricted_connection(self):
        self.env['NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED']='1'
        self.env['NEXUS_META_POSTGRES_DSN']='postgresql://admin@fixture.invalid/db'
        self.call()
        runtime=self.app._control._runtime
        self.assertEqual(runtime.env['NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED'],'1')
        self.assertNotIn('NEXUS_META_POSTGRES_DSN',runtime.env)
        self.assertEqual(runtime._dsn_setting,w.DSN_SETTING)
        self.assertIs(runtime._write_connect,self.app._control._builder._connect)
        self.assertIsNone(self.app._control._host)
        self.env['NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED']='0'
        with self.assertRaises(PermissionError):runtime._write_connect()
        self.connect.assert_not_called();self.page.assert_not_called();self.transport.assert_not_called()
    def test_write_default_off_no_start_no_database_or_provider(self):
        out,_=self.call(PATH_INFO='/operator/calendar/write')
        self.assertEqual(out['status'],'503 Service Unavailable')
        self.assertIsNone(self.app._control._host)
        self.connect.assert_not_called();self.page.assert_not_called();self.transport.assert_not_called()

    def test_config_approval_default_off_no_db_or_start(self):
        out,_=self.call(PATH_INFO='/operator/pilot/config')
        self.assertEqual(out['status'],'503 Service Unavailable')
        self.assertIsNone(self.app._control._host)
        self.connect.assert_not_called();self.page.assert_not_called();self.transport.assert_not_called()
    def test_dedicated_approver_secret_not_in_ordinary_runtime(self):
        self.env['NEXUS_SERVICE_CONFIG_APPROVER_POSTGRES_DSN']='postgresql://approver:SECRET@fixture.invalid/db'
        self.call()
        runtime=self.app._control._runtime
        self.assertNotIn('NEXUS_SERVICE_CONFIG_APPROVER_POSTGRES_DSN',runtime.env)
        with patch('nexus_adaptacao.google_service_config_approval_ui.build_service_config_approval_application') as factory:
            runtime._config_approval_factory()
            config=factory.call_args.args[0]
            self.assertEqual(config['NEXUS_SERVICE_CONFIG_APPROVER_POSTGRES_DSN'],self.env['NEXUS_SERVICE_CONFIG_APPROVER_POSTGRES_DSN'])
            self.assertNotIn('NEXUS_META_POSTGRES_DSN',config)
            guard=factory.call_args.kwargs['guard']
            self.env['NEXUS_SERVICE_CONFIG_APPROVAL_ENABLED']='1'
            with self.assertRaises(PermissionError):guard()
        self.connect.assert_not_called()

    def test_default_connection_is_existing_scram_connector(self):
        self.app._connect=None
        with patch('nexus_adaptacao.google_service_scram_pg.connect_service') as connector:
            self.call()
            self.app._control._builder._connect()
            self.assertEqual(connector.call_args.args,(self.env[w.DSN_SETTING],))
            self.assertEqual(connector.call_args.kwargs['sslmode'],'require')
            self.assertFalse(connector.call_args.kwargs['autocommit'])

    def test_page_rejects_non_get_query_and_foreign_origin(self):
        for change in ({'REQUEST_METHOD':'POST'},{'QUERY_STRING':'token=synthetic'},
                       {'HTTP_HOST':'foreign.invalid'},{'wsgi.url_scheme':'http'}):
            self.assertIn(self.call(PATH_INFO=w.PAGE,**change)[0]['status'],
                          ('403 Forbidden','503 Service Unavailable'))
        self.assertIsNone(self.app._control._host)

    def test_missing_config_and_cert_failure_have_no_sensitive_response(self):
        self.env.pop(w.SERVICE_SETTING)
        out,body=self.call()
        self.assertEqual(out['status'],'503 Service Unavailable')
        self.certs.assert_not_called()
        self.env[w.SERVICE_SETTING]='service'
        self.app._cert_fetch=Mock(side_effect=RuntimeError('private-synthetic-value'))
        out,body=self.call()
        self.assertEqual(out['status'],'503 Service Unavailable')
        self.assertNotIn(b'private-synthetic-value',body)
        self.assertIsNone(self.app._control)

    def test_health_is_local_liveness_without_configuration_or_session(self):
        self.env.clear()
        out,body=self.call(PATH_INFO='/healthz', **{'wsgi.url_scheme':'http','HTTP_HOST':'localhost'})
        self.assertEqual(out['status'],'200 OK')
        self.assertEqual(json.loads(body),{'alive':True,'production_ready':False})
        self.assertEqual(self.call(PATH_INFO='/healthz',REQUEST_METHOD='POST')[0]['status'],
                         '405 Method Not Allowed')
        self.certs.assert_not_called();self.connect.assert_not_called()
        self.page.assert_not_called();self.transport.assert_not_called()
        self.assertIsNone(self.app._control)

    def test_webhook_is_unavailable_before_supervised_start(self):
        for method in ('GET','POST'):
            self.assertEqual(self.call(PATH_INFO='/webhooks/whatsapp',REQUEST_METHOD=method)[0]['status'],
                             '503 Service Unavailable')
        self.assertIsNone(self.app._control._host)
        self.connect.assert_not_called()

    def test_worker_exit_disables_mount(self):
        self.call();control=self.app._control
        from gunicorn_meta_lab_conf import worker_exit
        worker_exit(None,self.worker)
        self.assertTrue(control._closed)
        self.assertEqual(self.call()[0]['status'],'503 Service Unavailable')

if __name__=='__main__':unittest.main()
