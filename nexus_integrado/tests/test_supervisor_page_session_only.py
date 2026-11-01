"""Real session resolver/store/AES; scripted DB metadata, never live DB/provider."""
import base64
from dataclasses import asdict, replace
from datetime import datetime,timedelta,timezone
import hashlib
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from nexus_adaptacao import operator_supervisor_wsgi as w
from nexus_adaptacao.google_integration_runtime import build_storage_dependencies
from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
from nexus_adaptacao.google_oauth_operator_session import AuthenticatedOperatorSession,COOKIE_NAME
from nexus_adaptacao.google_oauth_backend_http import OperatorContext


class SessionDB:
    autocommit=False
    def __init__(self,fixture):self.f=fixture;self.row=None;self.queries=[];self.commits=0
    def cursor(self):return self
    def execute(self,sql,args=()):
        self.queries.append(sql)
        if sql.startswith('SELECT s.subject_hash'):
            assert 'p.active=TRUE' in sql and 'JOIN nexus_operator_v1.principals' in sql
            self.row=self.f.row if args==(self.f.digest,) and self.f.active else None
            if self.f.during_lookup:self.f.during_lookup()
        elif sql=='SELECT clock_timestamp()':self.row=(self.f.dbnow,)
        else:raise AssertionError('No other SQL allowed')
    def fetchone(self):return self.row
    def commit(self):self.commits+=1
    def rollback(self):pass
    def close(self):pass


class Tests(unittest.TestCase):
    def setUp(self):
        self.now=datetime.now(timezone.utc);self.dbnow=self.now;self.active=True;self.during_lookup=None
        self.env={w.ENABLE_SETTING:'1',w.DSN_SETTING:'postgresql://nexus_pilot_runtime_v1:fixture@fixture.invalid/db',
            'NEXUS_GOOGLE_ORIGIN':'https://fixture.invalid',
            'NEXUS_GOOGLE_ENCRYPTION_KEY_B64':base64.b64encode(b'k'*32).decode(),
            'NEXUS_GOOGLE_INDEX_KEY_B64':base64.b64encode(b'i'*32).decode()}
        # Deliberately no CLIENT_SECRET, certificates, service, READ/WRITE policies,
        # profile, run or config. Existing authenticated sessions need none of these.
        self.db=SessionDB(self);self.connect=Mock(return_value=self.db)
        self.deps=build_storage_dependencies(self.env,connect=self.connect,dsn=self.env[w.DSN_SETTING])
        self.store=PostgresOperatorLoginStore(self.connect,self.deps.cipher,index_key=self.deps.index_key)
        self.digest=hashlib.sha256(b'nexus-operator-session-v1\0'+b'a'*43).digest()
        self.context=OperatorContext('s'*43,'operator','clinic','calendar@fixture.invalid','subject','c'*43,self.now+timedelta(minutes=5))
        self.record=AuthenticatedOperatorSession(self.context,self.now-timedelta(minutes=1),False,True)
        self.subject=self.store._index('subject',['https://accounts.google.com','subject'])
        self.principal=dict(issuer='https://accounts.google.com',subject='subject',operator_id='operator',
            clinic_id='clinic',calendar_id='calendar@fixture.invalid',google_link_authorized=True)
        self.seal()
        self.forbidden=Mock(side_effect=AssertionError('No provider or certificate request'))
        self.app=w.OperatorSupervisorApplication(self.env,connect=self.connect,cert_fetch=self.forbidden,
            flow_factory=self.forbidden,page_loader=self.forbidden,transport_factory=self.forbidden)
        self.app.initialize_worker(SimpleNamespace(cfg=SimpleNamespace(workers=1,threads=2,preload_app=False)))
        self.addCleanup(self.app.close)
        self.request={'PATH_INFO':w.PAGE,'REQUEST_METHOD':'GET','wsgi.url_scheme':'https',
            'HTTP_HOST':'fixture.invalid','HTTP_COOKIE':COOKIE_NAME+'='+'a'*43}
    def seal(self,revoked=False):
        self.row=(self.subject,self.context.expires_at,revoked,
            *self.store._seal('operator-session',self.digest,asdict(self.record)),
            *self.store._seal('operator-principal',self.subject,self.principal))
    def call(self,**kw):
        result={};body=b''.join(self.app(self.request|kw,lambda status,headers:result.update(status=status,headers=dict(headers))))
        self.forbidden.assert_not_called();return result,body
    def test_authenticated_get_without_composition_prereqs_real_session(self):
        with patch.object(self.app,'_compose',side_effect=AssertionError('Full composition forbidden')):
            out,body=self.call()
        self.assertEqual(out['status'],'200 OK');self.assertIn('não verificados'.encode(),body)
        self.assertIn(b'c'*43,body);self.assertIsNone(self.app._control);self.assertIsNone(self.app._admission)
        self.assertEqual(len(self.db.queries),2);self.assertEqual(self.db.commits,1)
        self.assertEqual(out['headers']['Cache-Control'],'no-store')
        self.assertIn("frame-ancestors 'none'",out['headers']['Content-Security-Policy'])
    def test_off_page_authenticated_disabled_and_no_javascript(self):
        self.env[w.ENABLE_SETTING]='0';out,body=self.call()
        self.assertEqual(out['status'],'200 OK');self.assertEqual(body.count(b' disabled'),2)
        self.assertNotIn(b'<script>',body);self.assertIn(b'Supervisor desabilitado',body)
        self.assertEqual(self.call(PATH_INFO=w.PAGE+'/start',REQUEST_METHOD='POST')[0]['status'],'503 Service Unavailable')
        self.assertEqual(self.call(PATH_INFO='/webhooks/whatsapp',REQUEST_METHOD='POST')[0]['status'],'503 Service Unavailable')
    def test_revoked_expired_inactive_and_foreign_principal(self):
        original=self.row
        for case in ('revoked','expired','inactive','foreign'):
            with self.subTest(case=case):
                self.row=original;self.dbnow=self.now;self.active=True
                if case=='revoked':self.seal(revoked=True)
                if case=='expired':self.dbnow=self.context.expires_at
                if case=='inactive':self.active=False
                if case=='foreign':self.principal['clinic_id']='foreign';self.seal()
                self.assertEqual(self.call()[0]['status'],'403 Forbidden')
    def test_no_cached_auth_after_success_then_revocation(self):
        self.assertEqual(self.call()[0]['status'],'200 OK');self.seal(revoked=True)
        self.assertEqual(self.call()[0]['status'],'403 Forbidden');self.assertEqual(self.connect.call_count,2)
    def test_bad_cookie_host_http_query_denied(self):
        for kw in ({'HTTP_COOKIE':COOKIE_NAME+'='+'b'*43},{'HTTP_COOKIE':COOKIE_NAME+'='+'a'*43+'; x=y; x=z'},
                   {'HTTP_COOKIE':''},{'HTTP_HOST':'foreign.invalid'},{'wsgi.url_scheme':'http'},
                   {'QUERY_STRING':'token=ignored'}):
            with self.subTest(kw=tuple(kw)):
                self.assertEqual(self.call(**kw)[0]['status'],'403 Forbidden')
    def test_lifecycle_closed_pid_worker_denied_before_db(self):
        self.app.close();self.assertEqual(self.call()[0]['status'],'503 Service Unavailable');self.connect.assert_not_called()
    def test_configuration_drift_during_real_lookup_denies_response(self):
        self.during_lookup=lambda:self.env.update(NEXUS_OPERATOR_PILOT_RUN_ID='changed')
        self.assertEqual(self.call()[0]['status'],'403 Forbidden')
    def test_expiry_during_lookup_real_resolver_denies(self):
        instants=iter((self.now,self.context.expires_at))
        deps=SimpleNamespace(connect=self.deps.connect,cipher=self.deps.cipher,
            index_key=self.deps.index_key,clock=lambda:next(instants))
        with patch('nexus_adaptacao.google_integration_runtime.build_storage_dependencies',return_value=deps):
            self.assertEqual(self.call()[0]['status'],'403 Forbidden')
    def test_existing_control_unchanged_then_retired_on_config_drift(self):
        old=Mock();self.app._control=old;self.app._fingerprint=self.app._snapshot()[1]
        self.assertEqual(self.call()[0]['status'],'200 OK');old.close.assert_not_called()
        self.env['NEXUS_CHANGED']='1';self.assertEqual(self.call()[0]['status'],'200 OK')
        old.close.assert_called_once();self.assertIsNone(self.app._control)
    def test_refresh_fence_not_entered_for_page_but_not_bypassed_for_other_route(self):
        admission=Mock();admission.operation.side_effect=PermissionError('fixture fenced')
        control=Mock();self.app._control=control;self.app._admission=admission
        self.app._fingerprint=self.app._snapshot()[1]
        self.assertEqual(self.call()[0]['status'],'200 OK');admission.operation.assert_not_called()
        self.assertEqual(self.call(PATH_INFO=w.PAGE+'/start',REQUEST_METHOD='POST')[0]['status'],'503 Service Unavailable')
        admission.operation.assert_called_once();control.assert_not_called()
    def test_bad_runtime_role_never_falls_back_to_meta_admin(self):
        self.env[w.DSN_SETTING]='postgresql://admin:fixture@fixture.invalid/db'
        self.env['NEXUS_META_POSTGRES_DSN']='postgresql://nexus_pilot_runtime_v1:fixture@fixture.invalid/db'
        self.assertEqual(self.call()[0]['status'],'503 Service Unavailable');self.connect.assert_not_called()

if __name__=='__main__':unittest.main()
