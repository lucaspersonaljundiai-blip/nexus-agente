"""Pure current TEST service binding and direct-webhook recipient boundary."""
import hashlib,hmac,io,json,unittest
from types import SimpleNamespace
from unittest.mock import patch
from nexus_adaptacao import current_test_supervisor_wsgi as current


class CurrentSupervisor(unittest.TestCase):
    def setUp(self):
        self.env=dict(current.REQUIRED,RENDER_SERVICE_ID=current.SERVICE,
            NEXUS_GOOGLE_ENROLLMENT_HOST=current.HOST,NEXUS_GOOGLE_ENROLLMENT_PASSWORD='p'*43,
            NEXUS_SOLO_TEST_RECIPIENT='5511999999999',NEXUS_OPERATOR_PILOT_RUN_ID='fixture-run',
            NEXUS_META_APP_SECRET='s'*32,NEXUS_META_TEST_PHONE_NUMBER_ID='123456789',
            NEXUS_META_CLINIC_PHONE_IDS_JSON='{"nexus-piloto":"123456789"}')
        self.worker=SimpleNamespace(cfg=SimpleNamespace(workers=1,threads=2,preload_app=False))
    def request(self,sender='5511999999999'):
        raw=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{'messaging_product':'whatsapp','metadata':{'phone_number_id':'123456789'},'messages':[{'from':sender}]}}]}]}).encode()
        return dict(PATH_INFO=current.PATH,REQUEST_METHOD='POST',CONTENT_TYPE='application/json',CONTENT_LENGTH=str(len(raw)),HTTP_X_HUB_SIGNATURE_256='sha256='+hmac.new(b's'*32,raw,hashlib.sha256).hexdigest(),**{'wsgi.input':io.BytesIO(raw)})
    def test_exact_existing_origin_and_restricted_dsns(self):
        from psycopg.conninfo import conninfo_to_dict
        result=current.prepared_environment(self.env)
        self.assertNotIn('NEXUS_META_POSTGRES_DSN',self.env)
        for key in ('NEXUS_META_POSTGRES_DSN','NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN'):
            cfg=conninfo_to_dict(result[key]);self.assertEqual(cfg['host'],current.HOST)
            self.assertEqual(cfg['dbname'],current.DATABASE);self.assertEqual(cfg['user'],current.ROLE)
            self.assertEqual(cfg['sslmode'],'require');self.assertEqual(cfg['require_auth'],'scram-sha-256')
    def test_ten_minute_profile_keeps_exact_recipient_and_service_guards(self):
        env=self.env|{"NEXUS_OPERATOR_RUN_PROFILE":"ten-minute-v1"}
        self.assertIn("NEXUS_META_POSTGRES_DSN",current.prepared_environment(env))
        for changes in ({"RENDER_SERVICE_ID":"foreign"},{"NEXUS_OPERATOR_RUN_PROFILE":"twenty-four-hour-v1"},{"NEXUS_SOLO_TEST_RECIPIENT":""}):
            with self.subTest(changes=changes),self.assertRaises(PermissionError):
                current.prepared_environment(env|changes)

    def test_missing_or_foreign_scope_and_unsafe_modes_refused(self):
        cases=[{k:'0'} for k in current.REQUIRED]
        cases += [{'RENDER_SERVICE_ID':'foreign'},{'NEXUS_GOOGLE_ENROLLMENT_HOST':'external'},
            {'NEXUS_GOOGLE_ENROLLMENT_PASSWORD':'short'},{'NEXUS_GOOGLE_ENROLLMENT_ADMIN_DSN':'forbidden'},
            {'PILOT_DATABASE_ADMIN_DSN':'forbidden'},{'NEXUS_META_POSTGRES_DSN':'postgresql://owner@other/db'},
            {'NEXUS_GOOGLE_READ_REFRESH_ENABLED':'1'},{'NEXUS_FAMILY_CONSENT_ONLY_ENABLED':'1'},
            {'NEXUS_SOLO_TEST_RECIPIENT':''},{'NEXUS_OPERATOR_PILOT_RUN_ID':'unsafe / run'}]
        for changes in cases:
            with self.subTest(changes=changes),self.assertRaises(PermissionError):current.prepared_environment(self.env|changes)
    def test_initialization_is_inert_until_gunicorn_and_requires_fixed_worker(self):
        app=current.CurrentTestSupervisor(self.env)
        self.assertIsNone(app._inner)
        with patch.object(current,'OperatorSupervisorApplication',wraps=current.OperatorSupervisorApplication) as build:
            app.initialize_worker(self.worker)
        self.assertEqual(build.call_count,1)
        self.assertNotIn('p'*43,repr(app))
        with self.assertRaises(PermissionError):app.initialize_worker(self.worker)
        for cfg in (SimpleNamespace(workers=2,threads=2,preload_app=False),SimpleNamespace(workers=1,threads=2,preload_app=True)):
            with self.assertRaises(PermissionError):current.CurrentTestSupervisor(dict(self.env)).initialize_worker(SimpleNamespace(cfg=cfg))
    def test_direct_target_rechecks_signature_and_recipient(self):
        app=current.CurrentTestSupervisor(self.env);calls=[]
        def consumer(e,start):
            calls.append(e['wsgi.input'].read());start('200 OK',[]);return [b'ok']
        app._inner=consumer
        request=self.request();original=request['wsgi.input'].getvalue();response=[]
        self.assertEqual(b''.join(app(request,lambda s,h:response.append(s))),b'ok')
        self.assertEqual(calls,[original]);self.assertEqual(response,['200 OK'])
        for request in [self.request('5511888888888'),self.request()|{'HTTP_X_HUB_SIGNATURE_256':'sha256='+'0'*64},self.request()|{'HTTP_TRANSFER_ENCODING':'chunked'}]:
            response=[];app(request,lambda s,h:response.append(s))
            self.assertEqual(response,['403 Forbidden'])
        self.assertEqual(len(calls),1)
    def test_uninitialized_host_refuses_and_closing_delegates(self):
        app=current.CurrentTestSupervisor(self.env);response=[]
        app({'PATH_INFO':'/healthz'},lambda s,h:response.append(s))
        self.assertEqual(response,['503 Service Unavailable'])
        inner=SimpleNamespace(close=lambda:response.append('closed'));app._inner=inner
        app.close();self.assertEqual(response[-1],'closed')


if __name__=='__main__':unittest.main()
