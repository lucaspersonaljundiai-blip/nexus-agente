"""Offline browser bridge contracts with typed real custody classes and fake DB edges."""
import base64
import json
import unittest
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
from unittest.mock import Mock,patch
from nexus_adaptacao import google_service_config_approval_ui as ui
from nexus_adaptacao.google_approved_service_config_pg import GoogleApprovedServiceConfigStore
from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
from nexus_adaptacao.google_oauth_operator_session import GoogleOAuthOperatorSessionResolver
from nexus_adaptacao.google_service_config_admin_pg import PostgresServiceConfigAdminReader
NOW=datetime(2026,10,29,14,tzinfo=timezone.utc)
ORIGIN='https://nexus.example.invalid'
class Keys:
    def active(self):return 'fixture',b'k'*32
    def get(self,k):return b'k'*32
class Tests(unittest.TestCase):
    def setUp(self):
        self.env={ui.ENABLE_SETTING:'1',ui.DSN_SETTING:f'postgresql://{ui.ROLE}:fixture@{ui.HOST}/{ui.DB}',
            'NEXUS_GOOGLE_BINDINGS_JSON':json.dumps([['nexus-piloto-admin','nexus-piloto',ui.CALENDAR,'123']]),
            'NEXUS_GOOGLE_ORIGIN':ORIGIN,'NEXUS_GOOGLE_ENCRYPTION_KEY_B64':base64.b64encode(b'k'*32).decode(),
            'NEXUS_GOOGLE_INDEX_KEY_B64':base64.b64encode(b'i'*32).decode(),
            ui.PROPOSAL_SETTING:json.dumps({'effective_from':NOW.isoformat(),'slot_start':(NOW+timedelta(hours=1)).isoformat(),'valid_until':(NOW+timedelta(hours=2)).isoformat()})}
        self.binding=tuple(json.loads(self.env['NEXUS_GOOGLE_BINDINGS_JSON'])[0])
        self.content=ui.proposal_content(self.env[ui.PROPOSAL_SETTING])
        self.connect=Mock(side_effect=AssertionError('No database'))
        store=PostgresOperatorLoginStore(self.connect,EnvelopeCipher(Keys()),index_key=b'i'*32)
        resolver=GoogleOAuthOperatorSessionResolver(origin=ORIGIN,load_session_by_digest=store.load_session_by_digest,clock=lambda:NOW)
        reader=PostgresServiceConfigAdminReader(session_store=store,resolve_operator=resolver,clock=lambda:NOW,enabled=True)
        self.store=GoogleApprovedServiceConfigStore(administrative_reader=reader,enabled=True)
        self.context=OperatorContext('s'*48,*self.binding,'c'*48,NOW+timedelta(minutes=15))
        self.authority=SimpleNamespace(valid_until=NOW+timedelta(minutes=15))
        self.auth=patch.object(self.store,'_authority',return_value=(self.context,self.authority,{},b'x'*32)).start()
        self.approve=patch.object(self.store,'approve',return_value=SimpleNamespace(revision=7)).start()
        self.addCleanup(patch.stopall)
        self.guard=Mock()
        self.app=ui.ServiceConfigApprovalUI(store=self.store,origin=ORIGIN,binding=self.binding,content=self.content,guard=self.guard,enabled=True)
    def call(self,path=ui.PAGE,method='GET',**changes):
        env={'PATH_INFO':path,'REQUEST_METHOD':method,'wsgi.url_scheme':'https','HTTP_HOST':'nexus.example.invalid',
            'HTTP_ORIGIN':ORIGIN,'HTTP_X_NEXUS_CONFIG_PROPOSAL':self.app._proposal_digest,'CONTENT_LENGTH':'0','QUERY_STRING':'','HTTP_COOKIE':'synthetic-not-used'}|changes
        out={};body=b''.join(self.app(env,lambda status,headers:out.update(status=int(status[:3]),headers=dict(headers))))
        return out,body,env
    def test_page_explicit_proposal_no_approval_or_db(self):
        out,body,_=self.call();self.assertEqual(out['status'],200)
        for value in ('15 minutos','consulta-piloto','profissional-piloto','unidade-piloto','não cria eventos'):
            self.assertIn(value.encode(),body)
        self.assertIn(b'2026-10-29T12:00:00-03:00',body)
        self.assertIn("script-src 'self'",out['headers']['Content-Security-Policy'])
        self.approve.assert_not_called();self.connect.assert_not_called()
    def test_session_requires_custom_header_and_current_role(self):
        self.assertEqual(self.call(ui.PAGE+'/session','POST')[0]['status'],403)
        out,body,_=self.call(ui.PAGE+'/session','POST',HTTP_X_NEXUS_CONFIG_UI='1')
        self.assertEqual(out['status'],200);self.assertEqual(json.loads(body),{'csrf_token':self.context.csrf_token})
        self.auth.side_effect=PermissionError('SECRET')
        out,body,_=self.call(ui.PAGE+'/session','POST',HTTP_X_NEXUS_CONFIG_UI='1')
        self.assertEqual(out['status'],503);self.assertNotIn(b'SECRET',body);self.approve.assert_not_called()
    def test_approve_passes_original_environ_fixed_content_first_only(self):
        out,body,e=self.call(ui.PAGE+'/approve','POST',HTTP_X_CSRF_TOKEN=self.context.csrf_token)
        self.assertEqual(out['status'],200);self.approve.assert_called_once_with(e,self.content,expected_current_revision=None)
        self.assertEqual(json.loads(body),{'approval_acknowledged':True,'revision':7,'event_created':False,'pilot_started':False})
    def test_csrf_origin_query_body_method_rejected_before_approve(self):
        for changes in ({},{'HTTP_X_CSRF_TOKEN':'foreign'},{'HTTP_ORIGIN':None},
                        {'HTTP_ORIGIN':'https://foreign.invalid'},{'QUERY_STRING':'role=admin'},
                        {'CONTENT_LENGTH':'2'},{'HTTP_TRANSFER_ENCODING':'chunked'}):
            self.assertNotEqual(self.call(ui.PAGE+'/approve','POST',**changes)[0]['status'],200)
        self.assertEqual(self.call(ui.PAGE+'/approve','GET')[0]['status'],405)
        self.approve.assert_not_called()
    def test_foreign_or_expired_session_never_approves(self):
        from dataclasses import replace
        for c in (replace(self.context,operator_id='foreign'),replace(self.context,expires_at=NOW)):
            self.auth.return_value=(c,self.authority,{},b'x'*32)
            self.assertEqual(self.call(ui.PAGE+'/approve','POST',HTTP_X_CSRF_TOKEN=c.csrf_token)[0]['status'],503)
        self.approve.assert_not_called()
    def test_unknown_approval_outcome_sanitized_no_retry(self):
        self.approve.side_effect=RuntimeError('SECRET cookie token SQL')
        out,body,_=self.call(ui.PAGE+'/approve','POST',HTTP_X_CSRF_TOKEN=self.context.csrf_token)
        self.assertEqual(out['status'],503);self.assertNotIn(b'SECRET',body);self.approve.assert_called_once()
        self.assertTrue(json.loads(body)['reconciliation_required'])
    def test_output_error_never_replays_approval(self):
        e=self.call(ui.PAGE+'/script')[2]|{'PATH_INFO':ui.PAGE+'/approve','REQUEST_METHOD':'POST','HTTP_X_CSRF_TOKEN':self.context.csrf_token}
        with self.assertRaises(BrokenPipeError):self.app(e,Mock(side_effect=BrokenPipeError()))
        self.approve.assert_called_once()
    def test_guard_failure_denies_before_database_or_approval(self):
        self.guard.side_effect=PermissionError('SECRET')
        self.assertEqual(self.call(ui.PAGE+'/approve','POST',HTTP_X_CSRF_TOKEN=self.context.csrf_token)[0]['status'],503)
        self.auth.assert_not_called();self.approve.assert_not_called()
    def test_script_inert_until_click_no_secret_url_or_storage(self):
        out,body,_=self.call(ui.PAGE+'/script');self.assertEqual(out['status'],200)
        text=body.decode();self.assertLess(text.index('button.onclick='),text.index('fetch('))
        for banned in ('localStorage','sessionStorage','document.cookie','window.location','setInterval','setTimeout'):
            self.assertNotIn(banned,text)
    def test_old_browser_proposal_cannot_approve_new_server_content(self):
        out,body,_=self.call(ui.PAGE+'/approve','POST',HTTP_X_CSRF_TOKEN=self.context.csrf_token,
                            HTTP_X_NEXUS_CONFIG_PROPOSAL='0'*64)
        self.assertEqual(out['status'],409);self.approve.assert_not_called();self.auth.assert_not_called()
        self.assertIn(b'configuration_proposal_changed',body)
    def test_configuration_strict_dedicated_custody_and_proposal(self):
        dsn,origin,binding,content=ui.configuration(self.env);self.assertEqual(binding,self.binding)
        for change in ({ui.DSN_SETTING:f'postgresql://owner@{ui.HOST}/{ui.DB}'},
                       {ui.DSN_SETTING:f'postgresql://{ui.ROLE}@other.invalid/{ui.DB}'},
                       {ui.PROPOSAL_SETTING:'{"slot_start":"bad"}'},
                       {'NEXUS_GOOGLE_BINDINGS_JSON':json.dumps([['foreign','nexus-piloto',ui.CALENDAR,'123']])}):
            with self.assertRaises(Exception):ui.configuration(self.env|change)
        del self.env[ui.DSN_SETTING];self.env['NEXUS_META_POSTGRES_DSN']=dsn
        with self.assertRaises(Exception):ui.configuration(self.env)
    def test_default_off_factory_no_io(self):
        self.env.pop(ui.ENABLE_SETTING)
        guard=Mock(side_effect=AssertionError('No setup'))
        app=ui.build_service_config_approval_application(self.env,guard=guard)
        out={};body=b''.join(app({},lambda s,h:out.update(status=s)))
        self.assertTrue(out['status'].startswith('503'));guard.assert_not_called()
    def test_real_factory_typed_wiring_and_lazy_dedicated_connector(self):
        with patch('nexus_adaptacao.google_service_scram_pg.connect_service') as connect:
            app=ui.build_service_config_approval_application(self.env,guard=self.guard)
            self.assertIs(type(app._store),GoogleApprovedServiceConfigStore)
            connect.assert_not_called()
            app._store._store._connect()
            self.assertEqual(connect.call_args.args,(self.env[ui.DSN_SETTING],))
            self.assertEqual(connect.call_args.kwargs['sslmode'],'require')
            self.assertFalse(connect.call_args.kwargs['autocommit'])
    def test_proposal_rejects_naive_or_inadequate_capacity(self):
        raw=json.loads(self.env[ui.PROPOSAL_SETTING]);raw['slot_start']='2026-10-29T15:00:00'
        with self.assertRaises(ValueError):ui.proposal_content(json.dumps(raw))
        raw=json.loads(self.env[ui.PROPOSAL_SETTING]);raw['valid_until']=raw['slot_start']
        with self.assertRaises(ValueError):ui.proposal_content(json.dumps(raw))
class GrantLockTests(unittest.TestCase):
    def test_definer_lock_still_checks_exact_encrypted_current_grant(self):
        from nexus_adaptacao.google_service_config_admin_pg import CurrentServiceConfigApprovalAuthority,_BINDING_FIELDS,_PURPOSE,_PERMISSION
        raw=PostgresOperatorLoginStore(lambda:None,EnvelopeCipher(Keys()),index_key=b'i'*32)
        fields=dict(issuer='https://accounts.google.com',subject='123',operator_id='nexus-piloto-admin',clinic_id='nexus-piloto',calendar_id=ui.CALENDAR,service_id='consulta-piloto',professional_id='profissional-piloto',unit_id='unidade-piloto')
        authority=CurrentServiceConfigApprovalAuthority(**fields,grant_ref='fixture',revision=1,valid_from=NOW-timedelta(minutes=1),valid_until=NOW+timedelta(minutes=15))
        locator=raw._index(_PURPOSE,[fields[k] for k in _BINDING_FIELDS])
        envelope=raw._seal(_PURPOSE,locator,dict(fields,grant_ref='fixture',permission=_PERMISSION))
        row=(1,authority.valid_from,NOW+timedelta(hours=1),True,False,False,*envelope)
        store=object.__new__(GoogleApprovedServiceConfigStore);store._store=raw;store._grant_lock_function=True
        cur=Mock();cur.fetchone.side_effect=[('read committed',),row]
        with patch.object(raw,'_now',return_value=NOW):self.assertEqual(store._lock_grant(cur,authority,NOW),NOW)
        self.assertEqual(cur.execute.call_args.args,('SELECT * FROM nexus_service_config_admin_v1.lock_grant_for_approval(%s)',(locator,)))
        for bad in ((2,*row[1:]),(*row[:3],False,*row[4:])):
            cur.fetchone.side_effect=[('read committed',),bad]
            with patch.object(raw,'_now',return_value=NOW),self.assertRaises(ValueError):store._lock_grant(cur,authority,NOW)
    def test_lock_function_is_opt_in_not_arbitrary_sql(self):
        reader=object.__new__(PostgresServiceConfigAdminReader)
        reader._store=Mock();reader._clock=Mock()
        with self.assertRaises(ValueError):GoogleApprovedServiceConfigStore(administrative_reader=reader,grant_lock_function='caller SQL')
        self.assertFalse(GoogleApprovedServiceConfigStore(administrative_reader=reader)._grant_lock_function)

if __name__=='__main__':unittest.main()
