"""The post-login mount keeps the cookie/origin and cannot dispatch pilot operations."""
import unittest
import json
from datetime import timedelta
from functools import partial
from unittest.mock import patch
from nexus_adaptacao import local_calendar_consent as mount
from test_local_pilot_preflight import google_environment, write_mapping


class LocalCalendarConsentTests(unittest.TestCase):
    def setUp(self):
        self.env = {k:v for k,v in google_environment().items() if k in mount._REQUIRED}
        self.env['NEXUS_GOOGLE_ORIGIN'] = 'https://localhost'

    def test_only_consent_and_normal_login_reach_existing_runtime_with_same_cookie(self):
        calls = []
        def runtime(e, respond):
            calls.append(e)
            respond('200 OK', [])
            return [b'fixture']
        with patch.dict('os.environ',self.env,clear=True), patch.object(mount,'GoogleIntegrationRuntime',
                return_value=runtime) as builder:
            app = mount.application_factory()
            self.assertEqual(mount.DSN_SETTING, builder.call_args.kwargs['dsn_setting'])
            self.assertIs(False, builder.call_args.kwargs['manual_read_check'])
            self.assertNotIn('read_reader_factory', builder.call_args.kwargs)
            for path in ('/operator/calendar/read/session','/operator/calendar/write/session',
                         '/oauth/google/callback','/operator/calendar/write/callback','/operator/login'):
                e = {'PATH_INFO':path,'wsgi.url_scheme':'https','HTTP_HOST':'localhost',
                     'HTTP_COOKIE':'__Host-nexus_session=fictional'}
                self.assertEqual([b'fixture'],app(e,lambda *_:None))
                self.assertIs(e,calls[-1])
            self.assertEqual(5,len(calls))
            for path in ('/operator/enroll','/operator/identify','/operator/pilot/supervisor/start',
                         '/operator/whatsapp/send','/webhooks/whatsapp','/oauth/google/start','/operator/calendar/read/check'):
                status=[]
                app(dict(e,PATH_INFO=path),lambda s,h:status.append(s))
                self.assertEqual(['404 Not Found'],status)
            for origin in ({'HTTP_HOST':'remote.invalid'},{'wsgi.url_scheme':'http'}):
                status=[]
                app(dict(e,**origin),lambda s,h:status.append(s))
                self.assertEqual(['400 Bad Request'],status)
            self.assertEqual(5,len(calls))

    def test_extra_settings_or_remote_administrative_database_are_rejected_before_io(self):
        dsn=self.env[mount.DSN_SETTING]
        with patch.object(mount,'GoogleIntegrationRuntime') as build:
            for update in ({mount.DSN_SETTING:dsn.replace('127.0.0.1','remote.invalid')},
                           {'NEXUS_GOOGLE_BINDINGS_JSON':'[["a","b","c","d"],["e","f","g","h"]]'},
                           {mount.DSN_SETTING:dsn.replace('nexus_pilot_runtime_v1','postgres')},
                           {mount.DSN_SETTING:dsn+'&hostaddr=192.0.2.1'},
                           {'NEXUS_GOOGLE_ENROLLMENT_ENABLED':'1'},{'NEXUS_OPERATOR_SUPERVISOR_ENABLED':'1'},
                           {'NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED':'1'}):
                with patch.dict('os.environ',self.env | update,clear=True),self.assertRaises(ValueError):
                    mount.application_factory()
            build.assert_not_called()

    def test_real_runtime_serves_consent_pages_and_denies_session_without_cookie(self):
        self.env.update(NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED='1',
                        NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON=json.dumps([write_mapping()]))
        def certificates(now):
            return {'fictional-cert':'x'*80}, now + timedelta(minutes=3)
        runtime = partial(mount.GoogleIntegrationRuntime, cert_fetch=certificates)
        with patch.dict('os.environ',self.env,clear=True), patch.object(mount,'GoogleIntegrationRuntime',runtime), \
             patch('socket.create_connection',side_effect=AssertionError('Network forbidden')), \
             patch('psycopg.Connection.connect',side_effect=AssertionError('Postgres forbidden')) as database:
            app = mount.application_factory()
            def request(path, method='GET', **headers):
                out={}
                env={'PATH_INFO':path,'REQUEST_METHOD':method,'wsgi.url_scheme':'https','HTTP_HOST':'localhost',
                     'HTTP_ORIGIN':'https://localhost', 'QUERY_STRING':'', **headers}
                body=b''.join(app(env,lambda status,h:out.update(status=status)))
                return out['status'],body
            status, read = request('/operator/calendar/read')
            self.assertEqual('200 OK',status)
            self.assertIn(b'id="read-consent"',read)
            self.assertNotIn(b'id="read-check"',read)
            self.assertEqual('200 OK',request('/operator/calendar/write')[0])
            self.assertEqual('401 Unauthorized',request('/operator/calendar/read/session','POST',HTTP_X_NEXUS_READ_UI='1')[0])
            self.assertEqual('401 Unauthorized',request('/operator/calendar/write/session','POST',HTTP_X_NEXUS_WRITE_UI='1')[0])
            self.assertEqual('404 Not Found',request('/operator/calendar/read/check','POST')[0])
            database.assert_not_called()
